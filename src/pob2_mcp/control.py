"""Control Path of Building (PoE2): inject or detach our hooks, restart it, check its version.

Our whole footprint inside PoB's install is a marked block in ``Modules/Main.lua``:

    -- >>> pob2-mcp frame hook ...                (inside main:OnFrame)
    if _G.Pob2McpFrame then pcall(_G.Pob2McpFrame) end

    -- >>> pob2-mcp bridge ...                    (before the final `return main`)
    pcall(dofile, "<repo>/lua/bridge.lua")
    pcall(dofile, "<repo>/lua/plugin/main.lua")

Nothing else in PoB's install is ever written. PoB updates replace ``Main.lua``
wholesale, so the hooks vanish on every update: :func:`inject` re-applies them to
whatever file is installed now (never restoring an old backup), :func:`status`
says whether they are there and why not, :func:`detach` strips only our lines.

Every function returns a plain dict, so the CLI, the MCP server and the window
share one implementation. Backups of ``Main.lua`` and the install state live in
``<repo>/.state/``. The user's builds (Documents/Path of Building) are never touched.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import re
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

FROZEN = bool(getattr(sys, "frozen", False))  # running as the standalone pob2-mcp.exe


def _adopt_legacy_state(old: Path, home: Path) -> None:
    """The project was called PoBLink: carry its settings, install state and Main.lua
    backups over once, so a renamed install keeps them. The old folder stays as it was."""
    source, dest = old / ".state", home / ".state"
    if not source.is_dir() or dest.exists():
        return
    try:
        shutil.copytree(source, dest)
    except OSError:
        pass


def _app_home() -> Path:
    """Where the exe keeps its Lua files and state: PoB loads the Lua from here, so it
    must outlive the exe's temporary unpack folder."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    home = base / "pob2-mcp"
    _adopt_legacy_state(base / "PoBLink", home)
    bundled = Path(getattr(sys, "_MEIPASS", "")) / "lua"
    target = home / "lua"
    if bundled.is_dir():
        for source in bundled.rglob("*.lua"):
            dest = target / source.relative_to(bundled)
            if not dest.exists() or dest.read_bytes() != source.read_bytes():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
    return home


ROOT = _app_home() if FROZEN else Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "lua" / "bridge.lua"
PLUGIN = ROOT / "lua" / "plugin" / "main.lua"
STATE_DIR = ROOT / ".state"
BACKUP_DIR = STATE_DIR / "backups"
STATE_FILE = STATE_DIR / "install-state.json"

MARKER = "-- >>> pob2-mcp bridge (added by pob2-mcp; remove with `pob2-mcp detach`)"
FRAME_MARKER = "-- >>> pob2-mcp frame hook (added by pob2-mcp; remove with `pob2-mcp detach`)"
FRAME_LINE = "\tif _G.Pob2McpFrame then pcall(_G.Pob2McpFrame) end"
# Hooks written under the project's earlier names; recognised so they get replaced.
LEGACY_MARKERS = (
    "-- >>> PoBLink bridge (added by",
    "-- >>> PoBLink frame hook (added by",
    "-- >>> PoE Builder bridge (added by",
    "-- >>> PoE Builder frame hook (added by",
    "-- >>> PoB MCP bridge (added by",
    "-- >>> PoB MCP frame hook (added by",
)
FRAME_ANCHOR = "self.screenW, self.screenH = GetVirtualScreenSize()"

EXE_NAME = "Path of Building-PoE2.exe"
DEFAULT_POB_DIR = Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)"
PORT = 49571
RELEASES_API = "https://api.github.com/repos/PathOfBuildingCommunity/PathOfBuilding-PoE2/releases/latest"


# ---------------------------------------------------------------------------
# PoB install facts
# ---------------------------------------------------------------------------


def pob_dir(explicit: Optional[str | Path] = None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("POB_DIR")
    return Path(env) if env else DEFAULT_POB_DIR


def _main_lua(directory: Path) -> Path:
    path = directory / "Modules" / "Main.lua"
    if not path.exists():
        raise FileNotFoundError(f"not a Path of Building (PoE2) install: {path} not found")
    return path


def installed_version(directory: Optional[Path] = None) -> Dict[str, Optional[str]]:
    """``{"version", "branch"}`` from PoB's ``manifest.xml`` (``None`` when unknown)."""
    path = pob_dir(directory) / "manifest.xml"
    version = branch = None
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="replace")
        start = text.find("<Version")
        if start != -1:
            for part in text[start : text.find(">", start)].split():
                if part.startswith("number="):
                    version = part.split("=", 1)[1].strip('"/')
                elif part.startswith("branch="):
                    branch = part.split("=", 1)[1].strip('"/')
    return {"version": version, "branch": branch}


def latest_version(timeout: float = 5.0) -> Dict[str, Optional[str]]:
    """The newest PoB (PoE2) release on GitHub, or the reason it is unknown."""
    request = urllib.request.Request(RELEASES_API, headers={"User-Agent": "pob2-mcp",
                                                            "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").lstrip("v") or None
        return {"version": tag, "url": data.get("html_url"), "error": None}
    except Exception as exc:  # noqa: BLE001 - offline is a normal answer
        return {"version": None, "url": None, "error": f"could not ask GitHub: {exc}"}


def version(directory: Optional[Path] = None, *, check_latest: bool = True) -> Dict[str, Any]:
    """Installed PoB version, the version our hooks were applied to, and the latest release."""
    directory = pob_dir(directory)
    installed = installed_version(directory)
    state = _read_state()
    result: Dict[str, Any] = {
        "installed": installed["version"],
        "branch": installed["branch"],
        "hooks_applied_to": state.get("pob_version"),
        "update_staged": (directory / "Update" / "opFile.txt").exists(),
    }
    if result["update_staged"]:
        result["staged_update_is_only_our_hook"] = staged_update_is_only_our_hook(directory)
    if check_latest:
        latest = latest_version()
        result["latest"] = latest["version"]
        result["latest_url"] = latest["url"]
        if latest["error"]:
            result["latest_error"] = latest["error"]
        if latest["version"] and installed["version"]:
            result["up_to_date"] = _version_key(installed["version"]) >= _version_key(latest["version"])
    return result


def staged_update_is_only_our_hook(directory: Optional[Path] = None) -> bool:
    """True when PoB's staged "update" only re-downloads Main.lua at the same version.

    PoB's updater hashes every file, so our hook lines alone make it stage Main.lua.
    The bridge hides that prompt inside PoB; this answers the same question from outside.
    """
    directory = pob_dir(directory)
    try:
        ops = (directory / "Update" / "opFile.txt").read_text(encoding="utf-8", errors="replace")
        staged = (directory / "Update" / "manifest.xml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    targets = []
    for line in ops.splitlines():
        if not line.strip():
            continue
        if not line.startswith("move "):
            return False
        targets.append(line.rsplit('"', 2)[-2].replace("\\", "/"))
    files = [t for t in targets if not t.endswith("manifest.xml")]
    start = staged.find("<Version")
    tag = staged[start: staged.find(">", start)] if start != -1 else ""
    number = next((p.split("=", 1)[1].strip('"/') for p in tag.split() if p.startswith("number=")), None)
    return (len(files) == 1 and files[0].endswith("Modules/Main.lua")
            and number is not None and number == installed_version(directory)["version"])


def _version_key(text: str) -> tuple:
    return tuple(int(part) if part.isdigit() else 0 for part in text.split("."))


# ---------------------------------------------------------------------------
# hook surgery: text in, text out
# ---------------------------------------------------------------------------


def hook_lines() -> List[str]:
    return [MARKER, f'pcall(dofile, "{BRIDGE.as_posix()}")', f'pcall(dofile, "{PLUGIN.as_posix()}")']


def hook_state(text: str) -> Dict[str, bool]:
    return {
        "frame": FRAME_MARKER in text,
        "bridge": MARKER in text and BRIDGE.as_posix() in text,
        "plugin": MARKER in text and PLUGIN.as_posix() in text,
    }


def hooks_present(text: str) -> bool:
    return all(hook_state(text).values())


def strip_hooks(text: str) -> tuple[str, int]:
    """Remove our marked blocks (current and legacy names, duplicated or partial)."""
    kept: List[str] = []
    removed = 0
    mode = None  # "frame" | "load"
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        is_frame_marker = stripped == FRAME_MARKER or (stripped.startswith(LEGACY_MARKERS) and "frame" in stripped)
        is_load_marker = stripped == MARKER or (stripped.startswith(LEGACY_MARKERS) and "frame" not in stripped)
        if is_frame_marker or is_load_marker:
            mode = "frame" if is_frame_marker else "load"
            removed += 1
            continue
        if mode == "frame":
            mode = None
            if any(name in stripped for name in ("Pob2McpFrame", "PobLinkFrame", "PobMcpFrame", "PoeBuilderFrame")):
                removed += 1
                continue
        elif mode == "load":
            if stripped.startswith("pcall(dofile,"):
                removed += 1
                continue
            mode = None
        kept.append(line)
    cleaned = "".join(kept).replace("\n\n\nreturn main", "\n\nreturn main")
    return cleaned, removed


def _add_frame_hook(text: str) -> str:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if FRAME_ANCHOR in line:
            lines[index + 1 : index + 1] = [FRAME_MARKER + "\n", FRAME_LINE + "\n"]
            return "".join(lines)
    raise RuntimeError(f"PoB's Main.lua layout changed: no line containing {FRAME_ANCHOR!r}; nothing written")


def _add_load_hook(text: str) -> str:
    lines = text.splitlines(keepends=True)
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].lstrip().startswith("return main"):
            lines[index:index] = [line + "\n" for line in hook_lines()] + ["\n"]
            return "".join(lines)
    raise RuntimeError("PoB's Main.lua layout changed: no final 'return main'; nothing written")


# ---------------------------------------------------------------------------
# state and backups (<repo>/.state)
# ---------------------------------------------------------------------------


def _read_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(state: Dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _backup(path: Path) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"Main.lua.{time.strftime('%Y%m%d-%H%M%S')}.bak"
    shutil.copy2(path, target)
    return target


def _keep_pristine(pristine: str, version_label: Optional[str]) -> Path:
    """One hook-free copy of Main.lua per PoB version (refreshed when PoB changes it)."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"Main.lua.{version_label or 'unknown'}.pristine.bak"
    if not target.exists() or target.read_text(encoding="utf-8", errors="replace") != pristine:
        target.write_text(pristine, encoding="utf-8", newline="")
    return target


def _keep_version(directory: Path) -> None:
    """Keep this PoB version's data for `compare_pob_versions`; the hooks work without it."""
    from . import pob_versions  # it imports this module

    try:
        pob_versions.keep(directory)
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def port_open(port: int = PORT, timeout: float = 0.4) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def status(directory: Optional[Path] = None) -> Dict[str, Any]:
    """Are the hooks in place, is PoB running, is the bridge answering?"""
    directory = pob_dir(directory)
    path = _main_lua(directory)
    text = path.read_text(encoding="utf-8")
    installed = installed_version(directory)
    state = _read_state()
    hooks = hook_state(text)
    result: Dict[str, Any] = {
        "pob_dir": str(directory),
        "pob_version": installed["version"],
        "hooks": hooks,
        "hooks_installed": all(hooks.values()),
        "pob_running": bool(pob_processes()),
        "bridge_listening": port_open(),
    }
    if not result["hooks_installed"]:
        applied = state.get("pob_version")
        if state.get("hooks") is False and not any(hooks.values()):
            reason = "detached"
        elif any(hooks.values()) or any(marker in text for marker in LEGACY_MARKERS):
            reason = "hooks are from an older version or point to another folder"
        elif applied and installed["version"] and applied != installed["version"]:
            reason = f"PoB updated from {applied} to {installed['version']}"
        elif state.get("main_lua_sha") and state.get("main_lua_sha") != _sha(text):
            reason = "a PoB update replaced Modules/Main.lua"
        else:
            reason = "never injected"
        result["reason"] = reason + "; run `pob2-mcp inject`, then restart PoB"
    elif result["pob_running"] and not result["bridge_listening"]:
        result["reason"] = "hooks are in place but PoB has not loaded them yet; restart PoB"
    return result


def auto_reinject(directory: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """After a PoB update wiped our hooks, put them back (never after a user's detach).

    Returns None when nothing had to be done, else what happened; PoB must be
    restarted to load the hooks when it is running.
    """
    state = _read_state()
    if not state.get("hooks"):
        return None  # never injected, or detached on purpose
    current = status(directory)
    if current["hooks_installed"]:
        return None
    before = current.get("pob_version")
    result = inject(directory)
    running = bool(pob_processes())
    return {
        "reinjected": True,
        "pob_version": before,
        "restart_needed": running,
        "message": f"Path of Building {before} replaced our hooks; they are back"
                   + ("; restart PoB to connect" if running else ""),
        "inject": result,
    }


def bridge_file_version() -> Optional[str]:
    """The bridge version in lua/bridge.lua on disk (what a PoB restart would load)."""
    try:
        match = re.search(r'version\s*=\s*"([^"]+)"', BRIDGE.read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group(1) if match else None


def bridge_version_text(on_disk: Optional[str], running: Optional[str]) -> str:
    """One plain line for the window: the bridge version installed and the one PoB runs."""
    if running and on_disk and running != on_disk:
        return (f"Bridge {on_disk} installed, but PoB is running {running}: "
                "click Restart PoB to load the new one.")
    if running:
        return f"Bridge {running} (running in PoB)"
    if on_disk:
        return f"Bridge {on_disk} (PoB is not connected)"
    return "Bridge version unknown"


def inject(directory: Optional[Path] = None) -> Dict[str, Any]:
    """Add (or repair) our hooks in PoB's Modules/Main.lua. Idempotent."""
    directory = pob_dir(directory)
    path = _main_lua(directory)
    text = path.read_text(encoding="utf-8")
    stripped, removed = strip_hooks(text)
    patched = _add_load_hook(_add_frame_hook(stripped))  # raises before anything is written
    STATE_DIR.mkdir(parents=True, exist_ok=True)  # the bridge writes its status/log here
    changed = patched != text
    backup = None
    if changed:
        backup = str(_backup(path))
        path.write_text(patched, encoding="utf-8", newline="")
    installed = installed_version(directory)
    _keep_pristine(stripped, installed["version"])
    _keep_version(directory)
    state = _read_state()
    state.update({"pob_version": installed["version"], "pob_branch": installed["branch"], "hooks": True,
                  "main_lua_sha": _sha(patched), "applied_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _write_state(state)
    return {
        "changed": changed,
        "main_lua": str(path),
        "backup": backup,
        "replaced_old_hook_lines": removed,
        "restart_needed": changed,
        "message": ("hooks written; restart Path of Building to load them" if changed
                    else "hooks already in place; nothing changed"),
    }


def detach(directory: Optional[Path] = None) -> Dict[str, Any]:
    """Remove only our lines from PoB's Modules/Main.lua."""
    directory = pob_dir(directory)
    path = _main_lua(directory)
    text = path.read_text(encoding="utf-8")
    cleaned, removed = strip_hooks(text)
    backup = None
    if removed:
        backup = str(_backup(path))
        path.write_text(cleaned, encoding="utf-8", newline="")
    state = _read_state()
    state.update({"hooks": False, "removed_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _write_state(state)
    return {
        "removed_lines": removed,
        "backup": backup,
        "message": (f"removed {removed} line(s); restart Path of Building to unload the bridge" if removed
                    else "no pob2-mcp hooks found; nothing changed"),
    }


# ---------------------------------------------------------------------------
# processes
# ---------------------------------------------------------------------------


def pob_processes() -> List[int]:
    """PIDs of running Path of Building (PoE2) processes."""
    if sys.platform != "win32":
        return []
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="replace",
                         creationflags=0x08000000).stdout  # CREATE_NO_WINDOW
    pids = []
    for line in out.splitlines():
        parts = [part.strip('"') for part in line.split('","')]
        if len(parts) >= 2 and parts[0].strip('"').lower() == EXE_NAME.lower():
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def _close_windows(pid: int) -> bool:
    """Post WM_CLOSE to the process's visible windows: PoB's own close path."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: List[int] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(callback_type(callback), 0)
    for hwnd in found:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    return bool(found)


def _terminate(pid: int) -> bool:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x0001 | 0x1000, False, pid)  # TERMINATE | QUERY_LIMITED
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _wait(predicate, timeout: float, step: float = 0.25) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def start(directory: Optional[Path] = None, *, wait: float = 40.0) -> Dict[str, Any]:
    """Start PoB detached (if it is not running) and wait for the bridge."""
    directory = pob_dir(directory)
    if pob_processes():
        return {"started": False, "message": "Path of Building is already running",
                "bridge_listening": port_open()}
    exe = directory / EXE_NAME
    if not exe.exists():
        return {"started": False, "message": f"cannot start PoB: {exe} not found"}
    # Through `cmd /c start`, so PoB's parent exits at once and PoB never dies with us.
    subprocess.Popen(["cmd.exe", "/c", "start", "", "/D", str(directory), str(exe)], cwd=str(directory),
                     creationflags=0x08000000, close_fds=True).wait(timeout=15)
    listening = _wait(port_open, wait, 0.5)
    return {"started": True, "bridge_listening": listening,
            "message": "Path of Building started" + ("" if listening else
                       f"; the bridge did not answer within {wait:.0f} s (are the hooks injected?)")}


def stop(*, force: bool = False, wait: float = 10.0) -> Dict[str, Any]:
    """Ask PoB to close the way its window's close button does.

    PoB asks about unsaved changes; if it is still open after *wait* seconds it is
    left running (so no work is lost) unless *force* is set.
    """
    pids = pob_processes()
    if not pids:
        return {"stopped": True, "message": "Path of Building is not running"}
    for pid in pids:
        _close_windows(pid)
    if _wait(lambda: not pob_processes(), wait):
        _wait(lambda: not port_open(), 10)
        return {"stopped": True, "message": "Path of Building closed"}
    if not force:
        return {"stopped": False, "message": "Path of Building is still open, probably asking about unsaved "
                "changes; answer it in PoB, or call again with force=true to kill it (unsaved work is lost)"}
    for pid in pob_processes():
        _terminate(pid)
    gone = _wait(lambda: not pob_processes(), 10)
    return {"stopped": gone, "forced": True,
            "message": "Path of Building killed" if gone else "Path of Building refused to close"}


def restart(directory: Optional[Path] = None, *, force: bool = False, wait: float = 40.0) -> Dict[str, Any]:
    """Close PoB (see :func:`stop`) and start it again."""
    stopped = stop(force=force)
    if not stopped["stopped"]:
        return {"restarted": False, **stopped}
    started = start(directory, wait=wait)
    return {"restarted": started["started"], "bridge_listening": started.get("bridge_listening", False),
            "message": started["message"]}
