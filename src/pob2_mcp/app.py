"""pob2-mcp window: connection status, the MCP link, and Path of Building controls.

Open it from the desktop shortcut ("pob2-mcp"). While the app runs the MCP link
(``http://127.0.0.1:49572/mcp``) is served on this computer; paste it into any agent
as an MCP server. Closing the window hides it to a tray icon and the link keeps
working (a tick box in the window turns that off, then the X quits); the tray
icon's menu has Open and Exit (Exit stops the link). Settings: .state/app-settings.json.

Updates: the window checks GitHub for a newer pob2-mcp on launch and every few hours
(a tick box turns that off) and offers an Update button; it installs without a click
only when "Install updates automatically" is ticked. See :mod:`pob2_mcp.updater`.

The window is tkinter (part of Python); the tray icon is pystray.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable, Dict, Optional

from . import __version__, agents, control, importer, updater
from .live import Bridge, LiveError

SETTINGS_FILE = control.STATE_DIR / "app-settings.json"


def _load_settings() -> Dict[str, Any]:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_settings(settings: Dict[str, Any]) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


GREEN, AMBER, GREY, RED = "#2ea043", "#d69e2e", "#8c8c8c", "#cf222e"


def probe() -> Dict[str, Any]:
    """Everything the window shows, gathered off the UI thread."""
    try:
        repaired = control.auto_reinject()  # a PoB update replaced Main.lua: put the hooks back
    except Exception:  # noqa: BLE001 - shown as "not connected" below
        repaired = None
    state: Dict[str, Any] = {"running": bool(control.pob_processes()), "listening": control.port_open(),
                             "enabled": None}
    try:
        status = control.status()
        state["hooks"] = status["hooks_installed"]
        state["version"] = status["pob_version"]
    except Exception as exc:  # noqa: BLE001 - PoB not found where expected
        state["hooks"] = False
        state["version"] = None
        state["install_error"] = str(exc)
    if repaired:
        state["notice"] = repaired["message"] + "."
    if state["listening"]:
        try:
            with Bridge(timeout=3) as bridge:
                ping = bridge.ping(timeout=3)
                info = bridge.info(timeout=3)
            state["enabled"] = bool(ping.get("enabled", True))
            state["build"] = info.get("name") if info.get("open") else None
            state["bridge_running"] = ping.get("bridge")
        except LiveError as exc:
            state["error"] = str(exc)
    return state


class App:
    def __init__(self) -> None:
        self.link = agents.LinkServer()
        self.state: Dict[str, Any] = {}
        self.busy = False

        self.root = tk.Tk()
        self.root.title("pob2-mcp")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        frame = ttk.Frame(self.root, padding=12)
        frame.grid()

        # status
        ttk.Label(frame, text="Path of Building", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w")
        row = ttk.Frame(frame)
        row.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 10))
        self.dot = tk.Canvas(row, width=14, height=14, highlightthickness=0)
        self.dot.grid(row=0, column=0, padx=(0, 8))
        self.dot_id = self.dot.create_oval(2, 2, 13, 13, fill=GREY, outline="")
        self.status = ttk.Label(row, text="checking...", width=58)
        self.status.grid(row=0, column=1, sticky="w")

        # link
        ttk.Label(frame, text="MCP link for your agent", font=("Segoe UI", 10, "bold")).grid(
            row=2, column=0, sticky="w")
        self.link_var = tk.StringVar(value=self.link.url)
        entry = ttk.Entry(frame, textvariable=self.link_var, width=44, state="readonly", font=("Consolas", 10))
        entry.grid(row=3, column=0, columnspan=2, sticky="we", pady=(2, 2))
        ttk.Button(frame, text="Copy", command=self.copy_link).grid(row=3, column=2, sticky="e", padx=(8, 0))
        self.link_note = ttk.Label(frame, text="", foreground=GREY)
        self.link_note.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Button(frame, text="Add to Claude", command=lambda: self.run(self.add_to_claude)).grid(
            row=4, column=2, sticky="e", padx=(8, 0), pady=(0, 10))

        # controls
        ttk.Label(frame, text="Controls", font=("Segoe UI", 10, "bold")).grid(row=5, column=0, sticky="w")
        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 6))
        self.btn_start = ttk.Button(buttons, text="Start PoB", width=16, command=lambda: self.run(control.start))
        self.btn_restart = ttk.Button(buttons, text="Restart PoB", width=16, command=lambda: self.run(control.restart))
        self.btn_bridge = ttk.Button(buttons, text="Switch bridge off", width=16, command=lambda: self.run(self.switch_bridge))
        self.btn_inject = ttk.Button(buttons, text="Inject", width=16, command=lambda: self.run(self.inject))
        self.btn_detach = ttk.Button(buttons, text="Detach", width=16, command=lambda: self.run(control.detach))
        self.btn_version = ttk.Button(buttons, text="Check version", width=16, command=lambda: self.run(self.version))
        for index, button in enumerate((self.btn_start, self.btn_restart, self.btn_bridge,
                                        self.btn_inject, self.btn_detach, self.btn_version)):
            button.grid(row=index // 3, column=index % 3, padx=(0, 6), pady=3)
        self.message = ttk.Label(frame, text="", wraplength=470, justify="left")
        self.message.grid(row=7, column=0, columnspan=3, sticky="w", pady=(6, 0))

        self.to_tray = tk.BooleanVar(value=_load_settings().get("minimise_to_tray", True))
        ttk.Checkbutton(frame, text="Minimise to tray on close",
                        variable=self.to_tray, command=self._save_to_tray).grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Label(frame, text="The MCP link only works while pob2-mcp is running. Minimised to the tray it "
                              "keeps working; Exit (or closing with this off) turns it off.",
                  foreground=GREY, wraplength=470, justify="left").grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(2, 0))

        # updates
        settings = _load_settings()
        ttk.Label(frame, text="Updates", font=("Segoe UI", 10, "bold")).grid(
            row=10, column=0, sticky="w", pady=(12, 0))
        self.update_label = ttk.Label(frame, text=f"pob2-mcp {__version__}", wraplength=300, justify="left")
        self.update_label.grid(row=11, column=0, sticky="w", pady=(2, 0))
        self.bridge_label = ttk.Label(frame, text=control.bridge_version_text(control.bridge_file_version(), None),
                                      foreground=GREY, wraplength=300, justify="left")
        self.bridge_label.grid(row=14, column=0, columnspan=3, sticky="w", pady=(6, 0))
        update_buttons = ttk.Frame(frame)
        update_buttons.grid(row=11, column=1, columnspan=2, sticky="e", pady=(2, 0))
        self.btn_check = ttk.Button(update_buttons, text="Check now", width=12,
                                    command=lambda: self.check_updates(manual=True))
        self.btn_update = ttk.Button(update_buttons, text="Update", width=12, command=self.start_update)
        self.btn_check.grid(row=0, column=0, padx=(0, 6))
        self.btn_update.grid(row=0, column=1)
        self.btn_update.state(["disabled"])
        self.auto_check = tk.BooleanVar(value=settings.get("check_updates", True))
        self.auto_install = tk.BooleanVar(value=settings.get("install_updates", False))
        ttk.Checkbutton(frame, text="Check for updates automatically", variable=self.auto_check,
                        command=self._save_update_settings).grid(row=12, column=0, columnspan=3, sticky="w",
                                                                pady=(6, 0))
        ttk.Checkbutton(frame, text="Install updates automatically", variable=self.auto_install,
                        command=self._save_update_settings).grid(row=13, column=0, columnspan=3, sticky="w")
        self.update_info: Dict[str, Any] = {}
        self.last_check = 0.0
        self.updating = False
        self.notified_version: Optional[str] = None

        # import a build code into PoB's build folder
        ttk.Label(frame, text="Import a build", font=("Segoe UI", 10, "bold")).grid(
            row=15, column=0, sticky="w", pady=(12, 0))
        self.code_box = tk.Text(frame, width=58, height=3, wrap="char", font=("Consolas", 9))
        self.code_box.grid(row=16, column=0, columnspan=3, sticky="we", pady=(2, 4))
        catalog_row = ttk.Frame(frame)
        catalog_row.grid(row=17, column=0, columnspan=3, sticky="we")
        ttk.Label(catalog_row, text="Catalog").grid(row=0, column=0, padx=(0, 6))
        self.catalog = tk.StringVar(value=settings.get("import_catalog", ""))
        self.catalog_box = ttk.Combobox(catalog_row, textvariable=self.catalog, width=34)
        self.catalog_box.grid(row=0, column=1, sticky="we")
        self.catalog_box.bind("<FocusIn>", lambda _e: self.load_catalogs())
        self.btn_import = ttk.Button(catalog_row, text="Import", width=12, command=self.import_code)
        self.btn_import.grid(row=0, column=2, padx=(8, 0))
        ttk.Label(frame, text="Paste a share code or a link (poe.ninja, pobb.in, Maxroll...). Pick a folder of "
                              "PoB's build list or type a new name; empty saves into the build list itself.",
                  foreground=GREY, wraplength=470, justify="left").grid(
            row=18, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.import_message = ttk.Label(frame, text="", wraplength=470, justify="left")
        self.import_message.grid(row=19, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.importing = False
        self.root.after(1500, self.load_catalogs)

        self.tasks: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self.tray = self._make_tray()
        self.told_about_tray = False

        self.root.after(100, self.start_link)
        self.root.after(200, self.refresh)
        self.root.after(200, self._run_tasks)
        self.root.after(3000, self._auto_check)

    # -- tray icon ---------------------------------------------------------
    def _make_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:  # no tray: closing the window quits, as before
            return None
        self._image = lambda colour: self._dot_image(Image, ImageDraw, colour)
        icon = pystray.Icon("pob2-mcp", self._image(GREY), "pob2-mcp", menu=pystray.Menu(
            pystray.MenuItem("Open", lambda: self.tasks.put(self.show_window), default=True),
            pystray.MenuItem("Exit", lambda: self.tasks.put(self.exit)),
        ))
        icon.run_detached()
        return icon

    @staticmethod
    def _dot_image(Image, ImageDraw, colour: str):
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(image).ellipse((6, 6, 58, 58), fill=colour)
        return image

    def _run_tasks(self) -> None:
        # tray clicks arrive on pystray's thread; tkinter is only touched here
        while not self.tasks.empty():
            self.tasks.get_nowait()()
        self.root.after(200, self._run_tasks)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    # -- actions -----------------------------------------------------------
    def start_link(self) -> None:
        def work():
            # a fresh update: wait for the old copy to exit (it held the link), tidy, re-apply hooks
            note = updater.finish_update(self._reinject_after_update)
            if note:
                self.root.after(0, lambda: self.message.config(text=note, foreground=""))
            result = self.link.start()
            self.root.after(0, lambda: self.link_note.config(
                text="Paste it into your agent as an MCP server."
                if result.get("running") else result["message"],
                foreground=GREY if result.get("running") else RED))
        threading.Thread(target=work, daemon=True).start()

    def copy_link(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.link.url)
        self.message.config(text="Link copied.", foreground="")

    def add_to_claude(self) -> Dict[str, Any]:
        result = agents.add_to_claude(self.link.url)
        return {"message": result["message"] + "\nclaude.ai in the browser cannot use local links; "
                "use the Claude app or Claude Code."}

    def switch_bridge(self) -> Dict[str, Any]:
        with Bridge(timeout=5) as bridge:
            reply = bridge.request("disable" if self.state.get("enabled") else "enable")
        return {"message": "Bridge switched " + ("on." if reply.get("enabled") else
                "off: agents are refused until you switch it on again.")}

    def inject(self) -> Dict[str, Any]:
        result = control.inject()
        if result["changed"] and control.pob_processes():
            restarted = control.restart()
            return {"message": "Hooks injected. " + restarted["message"]}
        return result

    def version(self) -> Dict[str, Any]:
        info = control.version()
        text = f"Installed Path of Building {info.get('installed') or 'unknown'}"
        if info.get("latest"):
            text += f", latest {info['latest']}" + (": up to date." if info.get("up_to_date") else ": update available.")
        elif info.get("latest_error"):
            text += "; the latest version could not be checked."
        if info.get("hooks_applied_to") and info.get("hooks_applied_to") != info.get("installed"):
            text += " PoB was updated: click Inject."
        return {"message": text}

    def run(self, fn: Callable[[], Any]) -> None:
        if self.busy:
            return
        self.busy = True
        self.message.config(text="Working...", foreground=GREY)

        def work():
            try:
                result = fn()
                text = str(result.get("message") or result) if isinstance(result, dict) else str(result)
                colour = ""
            except Exception as exc:  # noqa: BLE001 - shown to the user
                text, colour = f"Failed: {exc}", RED
            self.root.after(0, lambda: self.finish(text, colour))
        threading.Thread(target=work, daemon=True).start()

    def finish(self, text: str, colour: str) -> None:
        self.busy = False
        self.message.config(text=text[:1].upper() + text[1:], foreground=colour)
        self.refresh(reschedule=False)

    # -- import ------------------------------------------------------------
    def load_catalogs(self) -> None:
        """Fill the dropdown with PoB's build folders (quietly empty when PoB is not connected)."""
        def work():
            try:
                names = importer.list_catalogs()
            except Exception:  # noqa: BLE001 - the box still accepts a typed name
                return
            self.root.after(0, lambda: self.catalog_box.config(values=names))
        threading.Thread(target=work, daemon=True).start()

    def import_code(self) -> None:
        if self.importing:
            return
        code = self.code_box.get("1.0", "end").strip()
        catalog = self.catalog.get()
        if not code:
            self.import_message.config(text="Paste a build code or a link first.", foreground=RED)
            return
        self.importing = True
        self.btn_import.state(["disabled"])
        self.import_message.config(text="Importing...", foreground=GREY)

        def work():
            try:
                result = importer.import_code(code, catalog)
                ok, text = True, result["message"]
            except Exception as exc:  # noqa: BLE001 - shown to the user
                ok, text = False, str(exc) or type(exc).__name__
            self.root.after(0, lambda: self.import_done(ok, text, code))
        threading.Thread(target=work, daemon=True).start()

    def import_done(self, ok: bool, text: str, code: str) -> None:
        self.importing = False
        self.btn_import.state(["!disabled"])
        self.import_message.config(text=text, foreground=GREEN if ok else RED)
        if ok:
            # clear the code only if the user has not pasted another since; the catalog stays
            if self.code_box.get("1.0", "end").strip() == code:
                self.code_box.delete("1.0", "end")
            settings = _load_settings()
            settings["import_catalog"] = self.catalog.get()
            _save_settings(settings)
            self.load_catalogs()

    # -- updates -----------------------------------------------------------
    def _save_update_settings(self) -> None:
        settings = _load_settings()
        settings["check_updates"] = bool(self.auto_check.get())
        settings["install_updates"] = bool(self.auto_install.get())
        _save_settings(settings)
        if self.auto_install.get() and self.update_info.get("available"):
            self.start_update()

    def _auto_check(self) -> None:
        """On launch, then every CHECK_INTERVAL while the tick box is on (one small request)."""
        if self.auto_check.get() and time.time() - self.last_check >= updater.CHECK_INTERVAL:
            self.check_updates(manual=False)
        self.root.after(10 * 60 * 1000, self._auto_check)

    def check_updates(self, manual: bool) -> None:
        if self.updating:
            return
        self.last_check = time.time()
        if manual:
            self.update_label.config(text="Checking for updates...", foreground=GREY)

        def work():
            result = updater.check()
            self.root.after(0, lambda: self.show_update(result, manual))
        threading.Thread(target=work, daemon=True).start()

    def show_update(self, result: Dict[str, Any], manual: bool) -> None:
        if self.updating:
            return
        if result.get("error"):
            if manual:  # automatic checks fail quietly (offline, rate limit)
                error = result["error"]
                self.update_label.config(text=f"pob2-mcp {__version__}. {error[:1].upper()}{error[1:]}.",
                                         foreground=GREY)
            return
        self.update_info = result
        if not result["available"]:
            self.update_label.config(text=f"pob2-mcp {__version__} is up to date.", foreground="")
            self.btn_update.state(["disabled"])
            return
        latest = result["latest"]
        if not updater.can_self_update():
            self.update_label.config(text=f"pob2-mcp {latest} is available (you have {__version__}). This copy "
                                          "runs from source: update it with git or pip.", foreground=AMBER)
            return
        self.update_label.config(text=f"pob2-mcp {latest} is available (you have {__version__}).",
                                 foreground=AMBER)
        self.btn_update.state(["!disabled"])
        if self.auto_install.get():
            self.start_update()
            return
        if self.tray is not None and self.notified_version != latest and self.root.state() == "withdrawn":
            self.notified_version = latest
            try:
                self.tray.notify(f"pob2-mcp {latest} is available. Open pob2-mcp and click Update.", "pob2-mcp")
            except Exception:  # noqa: BLE001 - notifications are optional
                pass

    def start_update(self) -> None:
        """Download, verify and swap in the new exe, then restart into it."""
        info = self.update_info
        if self.updating or self.busy or not info.get("available") or not updater.can_self_update():
            return
        self.updating = True
        self.busy = True
        self.btn_update.state(["disabled"])
        self.btn_check.state(["disabled"])
        self.update_label.config(text=f"Downloading pob2-mcp {info['latest']}...", foreground=GREY)
        exe = Path(sys.executable)

        def progress(done: int, total: int) -> None:
            self.root.after(0, lambda: self.update_label.config(
                text=f"Downloading pob2-mcp {info['latest']}... {done * 100 // total}%"))

        def work():
            try:
                new = updater.download(info["asset"], exe.with_name(exe.name + ".download"), progress)
                old = updater.install(new, exe)
            except updater.UpdateError as exc:
                text = str(exc)
                self.root.after(0, lambda: self._update_failed(text))
                return
            self.root.after(0, lambda: self._restart_into(exe, old))
        threading.Thread(target=work, daemon=True).start()

    def _update_failed(self, text: str) -> None:
        self.updating = False
        self.busy = False
        self.btn_check.state(["!disabled"])
        self.btn_update.state(["!disabled"])
        self.update_label.config(text=f"Update failed: {text}.", foreground=RED)

    def _restart_into(self, exe: Path, old: Path) -> None:
        self.update_label.config(text="Restarting pob2-mcp...", foreground=GREY)
        self.root.update_idletasks()
        self.link.stop()  # the new copy serves the link once this one is gone
        try:
            updater.relaunch(exe)
        except OSError as exc:
            try:
                updater.rollback(exe, old)
            except OSError:
                pass
            self.start_link()
            self._update_failed(f"the new version could not be started ({exc})")
            return
        if self.tray is not None:
            self.tray.stop()
        self.root.destroy()

    @staticmethod
    def _reinject_after_update() -> Optional[str]:
        """Put the hooks back after an update (unless they were detached on purpose)."""
        if not control._read_state().get("hooks"):
            return None
        result = control.inject()
        on_disk = control.bridge_file_version()
        running = None
        if control.port_open():
            try:
                with Bridge(timeout=3) as bridge:
                    running = bridge.ping(timeout=3).get("bridge")
            except LiveError:
                running = None
        if running and on_disk and running != on_disk:
            return "Click Restart PoB to load the new bridge."
        if result.get("changed") and control.pob_processes():
            return "Hooks re-applied: click Restart PoB to load them."
        return "Hooks are in place."

    # -- status ------------------------------------------------------------
    def refresh(self, reschedule: bool = True) -> None:
        def work():
            state = probe()
            self.root.after(0, lambda: self.show(state))
        threading.Thread(target=work, daemon=True).start()
        if reschedule:
            self.root.after(4000, self.refresh)

    def show(self, state: Dict[str, Any]) -> None:
        self.state = state
        if state["listening"] and state["enabled"]:
            colour = GREEN
            text = "Connected" + (f": {state['build']} is open" if state.get("build") else ", no build open")
        elif state["listening"]:
            colour, text = AMBER, "Open, but the bridge is switched off: agents are refused"
        elif state["running"]:
            colour, text = AMBER, ("Open, but not connected: click Restart PoB" if state["hooks"]
                                   else "Open, but not connected: click Inject")
        elif state.get("install_error"):
            colour, text = RED, "Path of Building (PoE2) was not found on this computer"
        else:
            colour, text = GREY, "Closed" + ("" if state["hooks"] else " (not connected yet: click Inject)")
        if state.get("version"):
            text += f"   (version {state['version']})"
        if state.get("notice"):
            self.message.config(text=state["notice"], foreground="")
        on_disk = control.bridge_file_version()
        running = state.get("bridge_running")
        self.bridge_label.config(text=control.bridge_version_text(on_disk, running),
                                 foreground=AMBER if running and on_disk and running != on_disk else GREY)
        self.dot.itemconfig(self.dot_id, fill=colour)
        self.status.config(text=text)
        if self.tray is not None:
            self.tray.icon = self._image(colour)
            self.tray.title = ("pob2-mcp: " + text)[:127]
        self.btn_start.state(["disabled"] if state["running"] else ["!disabled"])
        self.btn_restart.state(["!disabled"] if state["running"] else ["disabled"])
        self.btn_bridge.state(["!disabled"] if state["listening"] else ["disabled"])
        self.btn_bridge.config(text="Switch bridge on" if state["listening"] and not state["enabled"]
                               else "Switch bridge off")
        self.btn_detach.state(["!disabled"] if state["hooks"] else ["disabled"])

    def close(self) -> None:
        """The window's X: hide to the tray and keep the link, or quit when that is off."""
        if self.tray is None or not self.to_tray.get():
            self.exit()
            return
        self.root.withdraw()
        if not self.told_about_tray:
            self.told_about_tray = True
            try:
                self.tray.notify("pob2-mcp keeps running here and the MCP link still works. "
                                 "Right-click the icon to open it again or exit.", "pob2-mcp")
            except Exception:  # noqa: BLE001 - notifications are optional
                pass

    def _save_to_tray(self) -> None:
        settings = _load_settings()
        settings["minimise_to_tray"] = bool(self.to_tray.get())
        _save_settings(settings)

    def exit(self) -> None:
        self.link.stop()
        if self.tray is not None:
            self.tray.stop()
        self.root.destroy()

    def mainloop(self) -> None:
        self.root.mainloop()


def run() -> None:
    App().mainloop()
