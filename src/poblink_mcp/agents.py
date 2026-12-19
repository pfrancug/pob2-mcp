"""The MCP link and the desktop shortcut.

* :class:`LinkServer` runs the MCP server over HTTP on ``127.0.0.1`` in a hidden
  child process, so any local agent can use ``http://127.0.0.1:<port>/mcp``.
* :func:`create_desktop_shortcut` makes the double-clickable "PoBLink" shortcut.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .control import FROZEN, ROOT, port_open

LINK_PORT = int(os.environ.get("POBLINK_PORT", "49572"))
LINK_URL = f"http://127.0.0.1:{LINK_PORT}/mcp"
NO_WINDOW = 0x08000000


def self_command(*args: str) -> list:
    """How to run poblink again: the exe itself, or the project's Python (no console)."""
    if FROZEN:
        return [sys.executable, *args]
    return [str(python_exe(windowed=True)), "-m", "poblink_mcp", *args]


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


def create_desktop_shortcut() -> Dict[str, Any]:
    """A "PoBLink" shortcut on the desktop that opens the PoBLink window (no console)."""
    command = self_command("app")
    target, arguments = command[0], " ".join(command[1:])
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut("
        "[Environment]::GetFolderPath('Desktop') + '\\PoBLink.lnk');"
        f"$s.TargetPath = '{target}';"
        f"$s.Arguments = '{arguments}';"
        f"$s.WorkingDirectory = '{ROOT}';"
        "$s.Description = 'PoBLink: Path of Building for AI agents';"
        "$s.Save()"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, creationflags=NO_WINDOW)
    if result.returncode != 0:
        return {"ok": False, "message": f"could not create the shortcut: {result.stderr.strip()[:200]}"}
    return {"ok": True, "message": "\"PoBLink\" shortcut is on your desktop"}
