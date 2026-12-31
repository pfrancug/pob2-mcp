"""The MCP link and the desktop shortcut.

* :class:`LinkServer` runs the MCP server over HTTP on ``127.0.0.1`` in a hidden
  child process, so any local agent can use ``http://127.0.0.1:<port>/mcp``.
* :func:`create_desktop_shortcut` makes the double-clickable "pob2-mcp" shortcut.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .control import FROZEN, ROOT, port_open

LINK_PORT = int(os.environ.get("POB2_MCP_PORT") or os.environ.get("POBLINK_PORT") or "49572")
LINK_URL = f"http://127.0.0.1:{LINK_PORT}/mcp"
NO_WINDOW = 0x08000000


def self_command(*args: str) -> list:
    """How to run pob2-mcp again: the exe itself, or the project's Python (no console)."""
    if FROZEN:
        return [sys.executable, *args]
    return [str(python_exe(windowed=True)), "-m", "pob2_mcp", *args]


def python_exe(windowed: bool = False) -> Path:
    """The project's Python (pythonw for windowed use: no console)."""
    exe = Path(sys.executable)
    if windowed:
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return candidate
    else:
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return candidate
    return exe


# ---------------------------------------------------------------------------
# local link (HTTP)
# ---------------------------------------------------------------------------


class LinkServer:
    """The MCP server over HTTP on 127.0.0.1, in a hidden child process."""

    def __init__(self, port: int = LINK_PORT) -> None:
        self.port = port
        self.process: Optional[subprocess.Popen] = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def running(self) -> bool:
        return port_open(self.port)

    def start(self, wait: float = 15.0) -> Dict[str, Any]:
        if self.running():
            return {"running": True, "url": self.url, "message": f"agent link is on: {self.url}"}
        self.process = subprocess.Popen(
            self_command("serve", "--transport", "streamable-http", "--port", str(self.port)),
            cwd=str(ROOT), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.running():
                return {"running": True, "url": self.url, "message": f"agent link is on: {self.url}"}
            if self.process.poll() is not None:
                break
            time.sleep(0.25)
        return {"running": False, "message": f"the agent link did not start (is port {self.port} in use?)"}

    def stop(self) -> Dict[str, Any]:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        deadline = time.time() + 5
        while self.running() and time.time() < deadline:
            time.sleep(0.2)
        return {"running": self.running(), "message": "agent link is off"}


# ---------------------------------------------------------------------------
# desktop shortcut
# ---------------------------------------------------------------------------


def _quoted(text: Any) -> str:
    """Text as a PowerShell string: a quote in it (PowerShell also takes the curly ones) is doubled."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(text)) + "'"


def create_desktop_shortcut() -> Dict[str, Any]:
    """A "pob2-mcp" shortcut on the desktop that opens the pob2-mcp window (no console)."""
    command = self_command("app")
    target, arguments = command[0], " ".join(command[1:])
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut("
        "[Environment]::GetFolderPath('Desktop') + '\\pob2-mcp.lnk');"
        f"$s.TargetPath = {_quoted(target)};"
        f"$s.Arguments = {_quoted(arguments)};"
        f"$s.WorkingDirectory = {_quoted(ROOT)};"
        "$s.Description = 'pob2-mcp: Path of Building for AI agents';"
        "$s.Save()"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, creationflags=NO_WINDOW)
    if result.returncode != 0:
        return {"ok": False, "message": f"could not create the shortcut: {result.stderr.strip()[:200]}"}
    return {"ok": True, "message": "\"pob2-mcp\" shortcut is on your desktop"}


# --- "Add to Claude" ---------------------------------------------------------------
# claude.ai's web connectors run on Anthropic's servers and cannot reach 127.0.0.1, so
# pob2-mcp is registered with the Claude apps on this computer instead.

SERVER_NAME = "pob2-mcp"
_LEGACY_NAMES = ("pob", "poblink")  # entries written by earlier versions under another name
_LEGACY_MARKS = ("pob_mcp", "poblink_mcp", "PoBLink")  # ...recognised by what they start


def _find_claude_cli() -> Optional[Path]:
    """The Claude Code command line, on PATH or where its installers put it."""
    import glob
    import shutil

    found = shutil.which("claude")
    if found:
        return Path(found)
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    for candidate in (home / ".local" / "bin" / "claude.exe", roaming / "npm" / "claude.cmd"):
        if candidate.exists():
            return candidate
    # the copy bundled with the Claude desktop app (newest first)
    bundled = glob.glob(str(local / "Claude-Data" / "*" / "claude-code" / "*" / "*" / "claude.exe"))
    bundled += glob.glob(str(local / "AnthropicClaude" / "**" / "claude.exe"), recursive=True)
    if bundled:
        return Path(max(bundled, key=os.path.getmtime))
    return None


def _add_to_claude_code(url: str) -> Dict[str, Any]:
    cli = _find_claude_cli()
    if cli is not None:
        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([str(cli), "mcp", *args], capture_output=True, text=True,
                                  timeout=60, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        run("remove", "--scope", "user", SERVER_NAME)  # replace an older entry, if any
        run("remove", "--scope", "user", "poblink")  # and the one from before the rename
        done = run("add", "--scope", "user", "--transport", "http", SERVER_NAME, url)
        if done.returncode == 0:
            return {"ok": True, "message": "Claude Code: added (new sessions can use it)"}
        return {"ok": False, "message": "Claude Code: " + (done.stderr or done.stdout or "could not add").strip()[:200]}
    config = Path.home() / ".claude.json"
    if not config.exists():
        return {"ok": None, "message": "Claude Code: not installed"}
    try:
        def change(data: Dict[str, Any]) -> None:
            servers = data.setdefault("mcpServers", {})
            if servers.get("poblink", {}).get("url") == url:  # the same link under the old name
                servers.pop("poblink")
            servers[SERVER_NAME] = {"type": "http", "url": url}
        _update_json(config, change)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return {"ok": False, "message": f"Claude Code: could not update its settings ({exc})"}
    return {"ok": True, "message": "Claude Code: added (new sessions can use it)"}


def _desktop_configs() -> list:
    """Claude Desktop's config files (regular and Microsoft Store installs)."""
    import glob

    home = Path.home()
    roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    folders = [roaming / "Claude"]
    folders += [Path(p) for p in glob.glob(str(local / "Packages" / "Claude_*" / "LocalCache" / "Roaming" / "Claude"))]
    return [folder / "claude_desktop_config.json" for folder in folders if folder.is_dir()]


def _add_to_claude_desktop() -> Dict[str, Any]:
    configs = _desktop_configs()
    if not configs:
        return {"ok": None, "message": "Claude Desktop: not installed"}
    command = self_command("serve")
    if not FROZEN:  # the Desktop app reads stdio, so use python.exe, not pythonw
        command[0] = str(python_exe(windowed=False))
    entry = {"command": command[0], "args": command[1:]}

    def change(data: Dict[str, Any]) -> None:
        servers = data.setdefault("mcpServers", {})
        for old in _LEGACY_NAMES:  # earlier versions' entry, which no longer starts
            if any(mark in json.dumps(servers.get(old, "")) for mark in _LEGACY_MARKS):
                servers.pop(old)
        servers[SERVER_NAME] = entry

    try:
        for config in configs:
            _update_json(config, change)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return {"ok": False, "message": f"Claude Desktop: could not update its settings ({exc})"}
    return {"ok": True, "message": "Claude Desktop: added (quit and reopen Claude to load it)"}


def _update_json(path: Path, change) -> None:
    """Change a JSON settings file in place, keeping a .bak copy of the previous one."""
    data: Dict[str, Any] = {}
    if path.exists() and path.stat().st_size:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        path.with_name(path.name + ".pob2-mcp.bak").write_text(text, encoding="utf-8")
    change(data)
    tmp = path.with_name(path.name + ".pob2-mcp.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def add_to_claude(url: str = LINK_URL) -> Dict[str, Any]:
    """Register pob2-mcp with Claude Code and Claude Desktop on this computer."""
    results = [_add_to_claude_code(url), _add_to_claude_desktop()]
    added = [r for r in results if r["ok"]]
    failed = [r for r in results if r["ok"] is False]
    if not added and not failed:
        message = "No Claude app found on this computer (Claude Code or Claude Desktop)."
    else:
        message = "\n".join(r["message"] for r in results)
    return {"ok": bool(added) and not failed, "message": message, "results": results}
