"""Talk to a *running* Path of Building (PoE2) instance.

The bridge (``lua/bridge.lua``)
runs inside PoB's Lua state and serves one JSON object per line on
127.0.0.1:49571::

    -> {"id": 1, "cmd": "ping", "key": "<the text in ~/.pob2-mcp/bridge-key>"}
    <- {"id": 1, "ok": true, ...}
    -> {"id": 2, "cmd": "read"}
    <- {"id": 2, "ok": true, "xml": "<PathOfBuilding2 ...>"}

The bridge closes a connection whose first line does not carry the key.

This module is the Python side of that contract:

* :class:`Bridge` — transport.  One request in, one reply out, with every
  failure mapped onto a typed exception (see below) so a caller can never
  mistake "could not ask" for "asked and got a negative answer".
* :class:`LiveSession` — the editing flow against the open build:
  ``read -> pob2_mcp.Build -> edit -> byte-exact serialise -> write -> save``,
  with a verified backup of the build file before PoB touches the disk and a
  read-back verification of every edit afterwards.

Typed failures (never a bare ``RuntimeError``)::

    LiveError
     +- PoBNotRunningError      no PoB process, nothing listening
     +- BridgeNotLoadedError    port answers but the bridge protocol does not
     +- BridgeClosedError       PoB dropped the connection mid-request
     +- BridgeTimeoutError      bridge alive, command unanswered (busy or a dialog open)
     +- BridgeProtocolError     reply was not the documented JSON shape
     +- BridgeCommandError      PoB answered {"ok": false, "error": "..."}
     +- NoBuildOpenError        bridge alive, no build open in PoB
     |   +- BuildNotSavedError  build has never been given a file name
     +- LiveVerifyError         PoB accepted (or ignored) an edit that did not stick

"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

from .exceptions import EditError, PoB2Error
from .framepump import FramePump

__all__ = [
    "HOST",
    "PORT",
    "DEFAULT_TIMEOUT",
    "LiveError",
    "PoBNotRunningError",
    "BridgeNotLoadedError",
    "BridgeClosedError",
    "BridgeTimeoutError",
    "BridgeProtocolError",
    "BridgeCommandError",
    "NoBuildOpenError",
    "BuildNotSavedError",
    "LiveVerifyError",
    "BuildInfo",
    "PushResult",
    "Bridge",
    "LiveSession",
    "find_pob_processes",
    "wait_for_bridge",
    "backup_build_file",
]

HOST = "127.0.0.1"
PORT = 49571

#: per-request budget.  The bridge is polled from PoB's frame loop, so a reply
#: normally arrives within one frame; this is the ceiling before we call it lost.
DEFAULT_TIMEOUT = 20.0
CONNECT_TIMEOUT = 5.0
#: how long PoB may take to swap the open build after a write
SETTLE_TIMEOUT = 20.0
#: where ``backup_build_file`` puts copies before PoB writes to disk
BACKUP_DIR = Path.home() / ".pob2-mcp" / "backups"
#: the key every connection to the bridge starts with. One file per user, whichever copy of
#: pob2-mcp (exe or repo) runs; lua/bridge.lua reads the same path
KEY_FILE = Path.home() / ".pob2-mcp" / "bridge-key"
_KEY_RE = re.compile(r"[0-9a-f]{64}")


def bridge_key() -> str:
    """The key, made on first use. A damaged file is replaced."""
    for _ in range(3):
        try:
            text = KEY_FILE.read_text(encoding="ascii").strip()
            if _KEY_RE.fullmatch(text):
                return text
            KEY_FILE.unlink()
        except FileNotFoundError:
            pass
        except UnicodeDecodeError:
            KEY_FILE.unlink(missing_ok=True)
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        fresh = KEY_FILE.with_name(f"{KEY_FILE.name}.{os.getpid()}.{secrets.token_hex(4)}")
        fresh.write_text(secrets.token_hex(32), encoding="ascii")
        try:
            os.link(fresh, KEY_FILE)  # fails when another process was faster: then its key counts
        except FileExistsError:
            pass
        except OSError:  # a drive without hard links
            os.replace(fresh, KEY_FILE)
        finally:
            fresh.unlink(missing_ok=True)
    raise OSError(f"cannot write {KEY_FILE}")

EXIT_OK = 0
EXIT_BRIDGE = 1
EXIT_USAGE = 2
EXIT_NO_BUILD = 3
EXIT_EDIT = 4
EXIT_REFUSED = 5
EXIT_VERIFY = 6

#: substrings the bridge's Lua ``error()`` messages start with
_NO_BUILD_MARKERS = ("no build is open", "no build mode", "no build in pob")
_NOT_SAVED_MARKERS = ("has never been saved", "no file name", "has no file name")
_LUA_LOCATION_RE = re.compile(r"^.*?\.(?:lua|luac):\d+:\s*", re.IGNORECASE)


# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------
class LiveError(PoB2Error):
    """Base class for every failure on the live-PoB path."""

    exit_code = EXIT_BRIDGE

    def __init__(
        self,
        message: str,
        *,
        endpoint: Optional[str] = None,
        hint: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        self.endpoint = endpoint
        self.hint = hint
        self.detail = detail
        text = message
        if hint:
            text = f"{text}\n  hint: {hint}"
        super().__init__(text)


class PoBNotRunningError(LiveError):
    """Nothing is listening and no Path of Building process was found."""

    exit_code = EXIT_BRIDGE


#: the build a tool call was told must be open (`expected_build`), for every read within it
_EXPECTED: ContextVar[str] = ContextVar("pob2_mcp_expected_build", default="")


@contextmanager
def expecting(build: str) -> Iterator[None]:
    """Have every :meth:`Bridge.read` in this block refuse unless *build* (a name or path) is
    open. Empty changes nothing, so a tool called by another keeps the outer one's."""
    if not build:
        yield
        return
    token = _EXPECTED.set(build)
    try:
        yield
    finally:
        _EXPECTED.reset(token)


class BridgeNotLoadedError(LiveError):
    """PoB is up but the bridge is not serving the protocol on our port."""

    exit_code = EXIT_BRIDGE


class BridgeClosedError(LiveError):
    """The bridge accepted the request and then closed the connection."""

    exit_code = EXIT_BRIDGE


class BridgeTimeoutError(LiveError):
    """The bridge is alive but did not answer the command in time."""

    exit_code = EXIT_BRIDGE


class BridgeProtocolError(LiveError):
    """The peer did not speak the documented line-JSON protocol."""

    exit_code = EXIT_BRIDGE


class BridgeCommandError(LiveError):
    """PoB answered the request with ``{"ok": false}``."""

    exit_code = EXIT_REFUSED

    def __init__(self, message: str, *, command: Optional[str] = None, **kwargs: Any) -> None:
        self.command = command
        super().__init__(message, **kwargs)


class NoBuildOpenError(LiveError):
    """The bridge is reachable but PoB has no build open."""

    exit_code = EXIT_NO_BUILD


class BuildNotSavedError(NoBuildOpenError):
    """The open build has no file on disk yet (PoB has never saved it)."""

    exit_code = EXIT_NO_BUILD


class LiveVerifyError(LiveError):
    """PoB accepted the command but the build does not reflect the edit."""

    exit_code = EXIT_VERIFY


# ---------------------------------------------------------------------------
# process discovery: PoB running vs. bridge not loaded
# ---------------------------------------------------------------------------
#: executable names that count as "a PoB process".  The PoE2 fork ships as
#: PathOfBuilding.exe; the community fork is PathOfBuilding-PoE2.exe.
POB_EXE_MARKERS = ("pathofbuilding", "path of building", "pob")


def _list_processes() -> Optional[List[tuple]]:
    """Return ``[(pid, exe_name), ...]`` or ``None`` if the OS can't be probed."""
    if os.name == "nt":
        return _list_processes_windows()
    return _list_processes_procfs()


def _list_processes_windows() -> Optional[List[tuple]]:
    import ctypes
    from ctypes import wintypes

    th32cs_snapprocess = 0x00000002
    invalid_handle = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if not snapshot or snapshot == invalid_handle:
        return None
    entries: List[tuple] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return entries
        while True:
            entries.append((int(entry.th32ProcessID), entry.szExeFile or ""))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return entries


def _list_processes_procfs() -> Optional[List[tuple]]:
    entries: List[tuple] = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/comm", "r", encoding="utf-8", errors="replace") as handle:
                entries.append((int(name), handle.read().strip()))
        except OSError:
            continue
    return entries


def find_pob_processes() -> Optional[List[tuple]]:
    """Running PoB processes as ``[(pid, exe), ...]``; ``None`` if unknown."""
    entries = _list_processes()
    if entries is None:
        return None
    found = []
    for pid, exe in entries:
        lowered = exe.lower()
        if any(marker in lowered for marker in POB_EXE_MARKERS):
            found.append((pid, exe))
    return found


# ---------------------------------------------------------------------------
# transport
# ---------------------------------------------------------------------------
class Bridge:
    """Line-delimited JSON client for the in-PoB bridge.

    The first request on a fresh connection performs a ``ping`` handshake so
    that "nothing is listening", "something else holds the port" and "PoB
    answered but is slow" stay distinguishable instead of collapsing into one
    generic socket error.
    """

    def __init__(
        self,
        host: str = HOST,
        port: int = PORT,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: float = CONNECT_TIMEOUT,
        *,
        autohandshake: bool = True,
        frame_pump: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.autohandshake = autohandshake
        self.server_info: Dict[str, Any] = {}
        self._sock: Optional[socket.socket] = None
        self._buf = b""
        self._next_id = 0
        self._handshaked = False
        #: which build the last ``read`` came from: PoB's number for that opening of it
        #: (``write`` is refused when another build was opened since), its name and file
        self.open_id: Optional[int] = None
        self.open_name: Optional[str] = None
        self.open_file: Optional[str] = None
        #: wakes a minimised PoB while a reply is awaited (see framepump.py)
        self.pump: Optional[FramePump] = FramePump(port) if frame_pump and host in ("127.0.0.1", "localhost") else None

    # -- lifecycle ---------------------------------------------------------
    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"

    def __enter__(self) -> "Bridge":
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self._buf = b""
        self._handshaked = False

    def _reset(self) -> None:
        """Drop a connection that is out of sync (timeout/close mid-request)."""
        self.close()

    def connect(self) -> "Bridge":
        if self._sock is not None:
            return self
        try:
            sock = socket.create_connection(
                (self.host, self.port), timeout=self.connect_timeout
            )
        except socket.timeout as exc:
            raise self._connect_failure(exc) from exc
        except OSError as exc:
            raise self._connect_failure(exc) from exc
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(self.timeout)
        self._sock = sock
        self._buf = b""
        self._handshaked = False
        return self

    def _ensure_connected(self) -> None:
        if self._sock is None:
            self.connect()

    def _connect_failure(self, exc: BaseException) -> LiveError:
        procs = find_pob_processes()
        if procs:
            running = ", ".join(f"{exe} (pid {pid})" for pid, exe in procs)
            return BridgeNotLoadedError(
                f"Path of Building is running ({running}) but nothing is listening on "
                f"{self.endpoint}: the bridge script is not loaded.",
                endpoint=self.endpoint,
                hint=(
                    "Plugin/API owns the hook — the two lines appended to PoB's "
                    "Modules/Main.lua must run at startup (see docs/plugin.md), then "
                    "restart PoB. `python -m pob2_mcp ping --wait 180` waits for it."
                ),
                detail=f"{type(exc).__name__}: {exc}",
            )
        if procs == []:
            return PoBNotRunningError(
                f"Path of Building is not running: no PoB process found and nothing is "
                f"listening on {self.endpoint}.",
                endpoint=self.endpoint,
                hint="Start Path of Building (PoE2) and open a build, then retry.",
                detail=f"{type(exc).__name__}: {exc}",
            )
        return PoBNotRunningError(
            f"cannot reach the PoB bridge on {self.endpoint}: {exc}",
            endpoint=self.endpoint,
            hint=(
                "Could not inspect the process list to tell 'PoB is closed' apart from "
                "'bridge not loaded'. Is Path of Building running with "
                "the pob2-mcp hook loaded? Run `pob2-mcp status`."
            ),
            detail=f"{type(exc).__name__}: {exc}",
        )

    # -- wire --------------------------------------------------------------
    def _recv_line(self, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        first = True
        while b"\n" not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout()
            assert self._sock is not None
            pumping = self.pump is not None and self.pump.active
            if pumping:
                self.pump.nudge(force=first)
                first = False
                remaining = min(remaining, self.pump.interval)
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                if pumping and time.monotonic() < deadline:
                    continue
                raise
            if not chunk:
                raise ConnectionResetError("peer closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line

    def _io_failure(self, exc: BaseException, command: str) -> LiveError:
        handshaked = self._handshaked
        self._reset()
        if handshaked:
            return BridgeClosedError(
                f"PoB closed the connection while handling '{command}'.",
                endpoint=self.endpoint,
                hint="PoB may have been closed or restarted mid-request; retry.",
                detail=f"{type(exc).__name__}: {exc}",
            )
        return BridgeNotLoadedError(
            f"connected to {self.endpoint} but the peer hung up instead of answering "
            f"the bridge protocol.",
            endpoint=self.endpoint,
            hint="Another program may be listening on the bridge port, or the bridge "
            "crashed while starting. Check .state/bridge.log.",
            detail=f"{type(exc).__name__}: {exc}",
        )

    def _timeout_failure(self, command: str, timeout: float) -> LiveError:
        handshaked = self._handshaked
        self._reset()
        if not handshaked:
            return BridgeNotLoadedError(
                f"{self.endpoint} accepted a TCP connection but sent no answer to "
                f"'ping' within {timeout:g}s.",
                endpoint=self.endpoint,
                hint="Something other than the PoB bridge may hold the port; the "
                "bridge itself is not loaded. Check .state/bridge-status.txt, or run `pob2-mcp inject` and restart PoB.",
            )
        return BridgeTimeoutError(
            f"PoB did not answer '{command}' within {timeout:g}s.",
            endpoint=self.endpoint,
            hint=(
                "The bridge is polled from PoB's frame loop: a modal dialog or a "
                "running calculation can delay it. Raise --timeout."
            ),
        )

    def _raise_for_error(self, text: Optional[str], command: str) -> LiveError:
        raw = (text or "").strip() or "unknown bridge error"
        message = _LUA_LOCATION_RE.sub("", raw).strip()
        lowered = message.lower()
        if any(marker in lowered for marker in _NO_BUILD_MARKERS):
            return NoBuildOpenError(
                f"PoB has no build open ({message}).",
                endpoint=self.endpoint,
                hint="Open or create a build in PoB, then retry.",
                detail=raw,
            )
        if any(marker in lowered for marker in _NOT_SAVED_MARKERS):
            return BuildNotSavedError(
                f"the open build has no file on disk yet ({message}).",
                endpoint=self.endpoint,
                hint="Save it once in PoB (Save As), then retry.",
                detail=raw,
            )
        return BridgeCommandError(
            f"PoB refused '{command}': {message}",
            command=command,
            endpoint=self.endpoint,
            detail=raw,
        )

    def _show_key(self) -> Dict[str, str]:
        try:
            return {"key": bridge_key()}
        except OSError as exc:
            self._reset()
            raise LiveError(f"the key for the connection to Path of Building cannot be read or written: {exc}",
                            endpoint=self.endpoint, hint=f"Check that {KEY_FILE.parent} is a folder you can "
                                                         "write to.") from exc

    def _exchange(self, command: str, params: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        self._ensure_connected()
        assert self._sock is not None
        self._next_id += 1
        request_id = self._next_id
        payload = {"id": request_id, "cmd": command, **params}
        if not self._handshaked:  # an older bridge ignores it
            payload.update(self._show_key())
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
        try:
            self._sock.settimeout(timeout)
            self._sock.sendall(data)
        except OSError as exc:
            raise self._io_failure(exc, command) from exc
        try:
            line = self._recv_line(timeout)
        except socket.timeout as exc:
            raise self._timeout_failure(command, timeout) from exc
        except OSError as exc:
            raise self._io_failure(exc, command) from exc

        text = line.strip()
        if not text:
            self._reset()
            raise BridgeProtocolError(
                f"empty line from the bridge while handling '{command}'.",
                endpoint=self.endpoint,
                detail=line[:200].decode("utf-8", "replace"),
            )
        try:
            reply = json.loads(text.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self._reset()
            if not self._handshaked:
                raise BridgeNotLoadedError(
                    f"{self.endpoint} answered '{command}' with something that is not "
                    f"the bridge's JSON protocol: {text[:80]!r}",
                    endpoint=self.endpoint,
                    hint="Another program is probably listening on the bridge port.",
                ) from exc
            raise BridgeProtocolError(
                f"invalid JSON from the bridge: {text[:200]!r}",
                endpoint=self.endpoint,
                detail=str(exc),
            ) from exc

        if not isinstance(reply, dict):
            self._reset()
            raise BridgeProtocolError(
                f"bridge reply was {type(reply).__name__}, expected a JSON object.",
                endpoint=self.endpoint,
                detail=text[:200].decode("utf-8", "replace"),
            )

        reply_id = reply.get("id")
        if reply_id is not None:
            try:
                if int(reply_id) != request_id:
                    raise ValueError
            except (TypeError, ValueError):
                self._reset()
                raise BridgeProtocolError(
                    f"reply id {reply_id!r} does not match request id {request_id}: "
                    "the connection is out of sync.",
                    endpoint=self.endpoint,
                )

        if not reply.get("ok", False):
            raise self._raise_for_error(reply.get("error"), command)

        self._handshaked = True
        return reply

    def request(self, command: str, *, timeout: Optional[float] = None, **params: Any) -> Dict[str, Any]:
        """Send one command and return the parsed ``ok: true`` reply."""
        budget = self.timeout if timeout is None else timeout
        if not self._handshaked and self.autohandshake and command != "ping":
            self.handshake(timeout=budget)
        return self._exchange(command, params, budget)

    def handshake(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Prove the peer is the PoB bridge; caches nothing but success."""
        budget = self.timeout if timeout is None else timeout
        if self._handshaked:
            return self.server_info
        reply = self._exchange("ping", {}, budget)
        self.server_info = {k: v for k, v in reply.items() if k not in ("id", "ok")}
        return self.server_info

    # -- commands ----------------------------------------------------------
    def ping(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("ping", timeout=timeout)

    def info(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("info", timeout=timeout)

    def read(self, *, timeout: Optional[float] = None, expect: Optional[str] = None) -> str:
        """The open build's XML. With *expect* (a build name or path) PoB refuses unless
        that build is the open one."""
        expect = expect or _EXPECTED.get() or None
        reply = self.request("read", timeout=timeout, **({"expect": expect} if expect else {}))
        xml = reply.get("xml")
        if not isinstance(xml, str) or not xml.strip():
            raise BridgeProtocolError(
                "the bridge answered 'read' without an xml payload.",
                endpoint=self.endpoint,
                detail=json.dumps({k: v for k, v in reply.items() if k != "xml"})[:300],
            )
        self.open_id = reply.get("open_id")
        self.open_name, self.open_file = reply.get("name") or None, reply.get("file") or None
        if expect and self.open_id is None:
            raise LiveError("PoB runs an older bridge that cannot check which build is open.",
                            endpoint=self.endpoint, hint="Call pob_restart to load the installed bridge.")
        return xml

    def write(self, xml: str, *, timeout: Optional[float] = None, expect: Optional[str] = None) -> Dict[str, Any]:
        """Replace the open build with *xml*; answers once PoB has loaded it. Refused when
        another build was opened since the last :meth:`read`."""
        params: Dict[str, Any] = {"xml": xml}
        if expect:
            params["expect"] = expect
        if self.open_id is not None:
            params["open_id"] = self.open_id
        reply = self.request("write", timeout=timeout, **params)
        self.open_id = reply.get("open_id")
        return reply

    def save(self, *, timeout: Optional[float] = None, expect: Optional[str] = None) -> Dict[str, Any]:
        return self.request("save", timeout=timeout, **({"expect": expect} if expect else {}))

    def eval(self, code: str, *, timeout: Optional[float] = None) -> Any:
        reply = self.request("eval", timeout=timeout, code=code)
        if "result" in reply:
            return reply["result"]
        return reply.get("value")

    def reload(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("reload", timeout=timeout)

    def quit(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("quit", timeout=timeout)


def wait_for_bridge(
    bridge: Optional[Bridge] = None,
    *,
    timeout: float = 120.0,
    interval: float = 2.0,
    probe_timeout: float = 2.0,
    on_retry: Optional[Any] = None,
) -> Bridge:
    """Poll ``ping`` until the bridge answers or *timeout* seconds pass.

    Re-raises the last typed error when the budget runs out, so the message the
    caller sees is the real reason (PoB closed / bridge not loaded / timeout).
    """
    bridge = bridge or Bridge()
    deadline = time.monotonic() + timeout
    last: Optional[LiveError] = None
    attempt = 0
    while True:
        attempt += 1
        try:
            bridge.close()
            bridge.connect()
            reply = bridge.ping(timeout=probe_timeout)
            bridge.server_info = {k: v for k, v in reply.items() if k not in ("id", "ok")}
            return bridge
        except LiveError as exc:
            last = exc
            bridge.close()
        if time.monotonic() + interval > deadline:
            assert last is not None
            raise last
        if on_retry is not None:
            on_retry(attempt, last)
        time.sleep(interval)


# ---------------------------------------------------------------------------
# state snapshots
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BuildInfo:
    """The bridge's ``info`` reply, typed."""

    open: bool
    file: Optional[str] = None
    name: Optional[str] = None
    level: Optional[int] = None
    class_name: Optional[str] = None
    ascendancy: Optional[str] = None
    dirty: bool = False
    sections: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_reply(cls, reply: Dict[str, Any]) -> "BuildInfo":
        level = reply.get("level")
        try:
            level = int(level) if level is not None else None
        except (TypeError, ValueError):
            level = None
        return cls(
            open=bool(reply.get("open")),
            file=reply.get("file"),
            name=reply.get("name"),
            level=level,
            class_name=reply.get("class"),
            ascendancy=reply.get("ascendancy"),
            dirty=bool(reply.get("dirty")),
            sections=reply.get("sections"),
            raw=dict(reply),
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "open": self.open,
            "file": self.file,
            "name": self.name,
            "level": self.level,
            "class": self.class_name,
            "ascendancy": self.ascendancy,
            "dirty": self.dirty,
            "sections": self.sections,
        }


@dataclass
class PushResult:
    """What ``LiveSession.push`` actually did, verified."""

    info_before: BuildInfo
    info_after: BuildInfo
    written_bytes: int
    applied_after_s: float
    saved: Optional[Dict[str, Any]] = None
    backup: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "before": self.info_before.as_dict(),
            "after": self.info_after.as_dict(),
            "written_bytes": self.written_bytes,
            "applied_after_s": round(self.applied_after_s, 3),
            "saved": self.saved,
            "backup": self.backup,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# backup
# ---------------------------------------------------------------------------
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_build_file(path: Any, *, backup_dir: Any = None) -> Path:
    """Copy the build file aside and prove the copy is byte-identical.

    *backup_dir* defaults to :data:`BACKUP_DIR` (resolved at call time, so the
    module attribute can be redirected).
    """
    source = Path(path)
    if not source.exists():
        raise LiveError(
            f"cannot back up {source}: file does not exist.",
            hint="PoB may be holding a build that was never saved; save it in PoB first.",
        )
    target_dir = Path(backup_dir) if backup_dir is not None else Path(BACKUP_DIR)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LiveError(f"cannot create backup directory {target_dir}: {exc}") from exc

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = target_dir / f"{source.stem}-{stamp}{source.suffix}"
    counter = 2
    while target.exists():
        target = target_dir / f"{source.stem}-{stamp}-{counter}{source.suffix}"
        counter += 1
    try:
        shutil.copy2(source, target)
    except OSError as exc:
        raise LiveError(f"cannot back up {source} to {target}: {exc}") from exc

    if target.stat().st_size != source.stat().st_size or _sha256(target) != _sha256(source):
        raise LiveError(
            f"backup {target} does not match {source}; refusing to continue.",
            hint="Disk full or file locked by another process?",
        )
    return target


# ---------------------------------------------------------------------------
# the editing session
# ---------------------------------------------------------------------------
_BUILD_TAG_RE = re.compile(r"<Build\b[^>]*>")


def _read_open_build_from_disk(path: Path) -> Dict[str, Optional[str]]:
    """Level/class as written in the build tag of a build file on disk."""
    text = path.read_text(encoding="utf-8", errors="replace")
    match = _BUILD_TAG_RE.search(text)
    if not match:
        raise LiveVerifyError(f"{path} has no <Build> tag after saving.")
    tag = match.group(0)
    level = re.search(r'\blevel="(\d+)"', tag)
    class_name = re.search(r'\bclassName="([^"]*)"', tag)
    return {
        "level": level.group(1) if level else None,
        "class": class_name.group(1) if class_name else None,
    }


class LiveSession:
    """Read, edit, write and save the build PoB has open right now."""

    def __init__(self, bridge: Optional[Bridge] = None, *, expect: Optional[str] = None) -> None:
        self.bridge = bridge or Bridge()
        #: the build (name or path) that must be the open one for a read, write or save
        self.expect = expect or None
        self._backed_up: set = set()

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "LiveSession":
        self.bridge.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.bridge.close()

    def close(self) -> None:
        self.bridge.close()

    # -- reads -------------------------------------------------------------
    def probe_info(self) -> BuildInfo:
        """``info`` without raising when no build is open."""
        return BuildInfo.from_reply(self.bridge.info())

    def info(self) -> BuildInfo:
        """``info`` that refuses to claim a build exists when none does."""
        info = self.probe_info()
        if not info.open:
            reason = info.raw.get("reason") or "PoB reports no open build"
            raise NoBuildOpenError(
                f"PoB has no build open ({reason}).",
                endpoint=self.bridge.endpoint,
                hint="Open or create a build in PoB, then retry.",
            )
        return info

    def read_xml(self) -> str:
        return self.bridge.read(expect=self.expect)

    def build(self, *, validate: bool = False):
        """Parse the live build with the pob2_mcp library (``pob2_mcp.Build``)."""
        from .api import Build

        return Build.loads(self.read_xml(), validate=validate)

    def model(self):
        """Typed, validated view of the live build."""
        return self.build().model()

    def eval(self, code: str) -> Any:
        return self.bridge.eval(code)

    def reload(self) -> Dict[str, Any]:
        return self.bridge.reload()

    # -- writes ------------------------------------------------------------
    def push(
        self,
        build: Any,
        *,
        save: bool = True,
        backup: bool = True,
        verify: bool = True,
        expect: Optional[Dict[str, Any]] = None,
        expect_fields: Sequence[str] = ("level", "class", "config_inputs"),
        settle: float = SETTLE_TIMEOUT,
        timeout: Optional[float] = None,
    ) -> PushResult:
        """Apply *build* (a ``pob2_mcp.Build`` or raw XML) to the open build.

        ``expect`` is a fingerprint (see :func:`pob2_mcp.live_edit.fingerprint`)
        whose keys named in *expect_fields* **must** show up in the live build
        after the write; anything else is reported as a note, not silently
        ignored.  A failure to apply raises :class:`LiveVerifyError`.
        """
        from .api import Build
        from .live_edit import fingerprint

        is_build = isinstance(build, Build)
        xml = build.to_xml() if is_build else str(build)
        if not xml.strip():
            raise EditError("refusing to push an empty build document")
        pushed_fp = fingerprint(build) if is_build else None
        expectations = dict(expect or {})
        if pushed_fp is not None:
            for key in ("level", "class", "ascendancy"):
                expectations.setdefault(key, pushed_fp[key])

        info_before = self.info()
        backup_path: Optional[Path] = None
        if save and backup and info_before.file:
            backup_path = self._backup_if_needed(info_before.file)

        started = time.monotonic()
        self.bridge.write(xml, timeout=timeout, expect=self.expect)
        info_after = self._wait_for_apply(
            expectations, expect_fields, deadline=started + settle, timeout=timeout
        )
        applied_after = time.monotonic() - started

        result = PushResult(
            info_before=info_before,
            info_after=info_after,
            written_bytes=len(xml.encode("utf-8")),
            applied_after_s=applied_after,
            backup=str(backup_path) if backup_path else None,
        )
        if is_build and verify:
            result.notes.extend(self._verify_live(pushed_fp, expect_fields))
        elif pushed_fp is not None and not verify:
            result.notes.append("verification skipped (--no-verify)")

        if save:
            result.saved = self.save(backup=False, timeout=timeout)
        return result

    def _wait_for_apply(
        self,
        expectations: Dict[str, Any],
        expect_fields: Sequence[str],
        *,
        deadline: float,
        timeout: Optional[float],
    ) -> BuildInfo:
        wanted = {
            key: value for key, value in expectations.items() if key in expect_fields
        }
        last: Optional[BuildInfo] = None
        while True:
            try:
                last = self.probe_info()
            except BridgeTimeoutError:
                last = None
            if last is not None and last.open and _matches_info(last, wanted):
                return last
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)
        observed = last.as_dict() if last is not None else {}
        raise LiveVerifyError(
            f"PoB accepted the write but the open build does not show it in time "
            f"(wanted {wanted}, saw { {k: observed.get(k) for k in wanted} }).",
            endpoint=self.bridge.endpoint,
            hint="The bridge may have failed to reload the document; run "
            "`python -m pob2_mcp info` and check PoB's own error dialog.",
        )

    def _verify_live(self, pushed: Dict[str, Any], expect_fields: Sequence[str]) -> List[str]:
        """Re-read the live build and compare it with what we pushed.

        Fields named in *expect_fields* must match exactly; anything else that
        PoB re-rendered is reported as a note, so normalisation is visible but
        not fatal.  Keys that only exist on PoB's side are always notes — PoB is
        allowed to add config placeholders it knows about.
        """
        from .live_edit import fingerprint

        live = fingerprint(self.build())
        strict_failures: List[str] = []
        notes: List[str] = []

        for key, expected in pushed.items():
            actual = live.get(key)
            if isinstance(expected, dict) and isinstance(actual, dict):
                for sub in expected:
                    if expected[sub] != actual.get(sub):
                        if key == "config_inputs" and sub not in actual and self._live_config(sub) == expected[sub]:
                            # PoB leaves an option at its default out of the saved XML
                            continue
                        message = (
                            f"{key}.{sub}: pushed {expected[sub]!r} but PoB reports "
                            f"{actual.get(sub)!r}"
                        )
                        if key in expect_fields:
                            strict_failures.append(message)
                        else:
                            notes.append(message)
                for extra in sorted(set(actual) - set(expected)):
                    notes.append(f"PoB added {key}.{extra}={actual[extra]!r}")
                continue
            if expected != actual:
                message = f"{key}: pushed {expected!r} but PoB reports {actual!r}"
                if key in expect_fields:
                    strict_failures.append(message)
                else:
                    notes.append(message)

        if strict_failures:
            raise LiveVerifyError(
                "the edit did not survive the round trip ("
                + "; ".join(strict_failures)
                + ").",
                endpoint=self.bridge.endpoint,
                hint="PoB loaded the document but changed or dropped the edit; "
                "the build file on disk was not saved.",
            )
        if len(notes) > 6:
            notes = notes[:6] + [f"... and {len(notes) - 6} more normalised value(s)"]
        return notes

    def _live_config(self, var: str) -> Any:
        """The value PoB's Configuration tab holds for *var* right now (None if unknown)."""
        code = "local t = main.modes.BUILD.configTab return t and t.input[%s]" % json.dumps(var)
        try:
            return self.bridge.eval(code)
        except LiveError:
            return None

    def save(self, *, backup: bool = True, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Ask PoB to write the open build to disk and verify what landed."""
        info = self.info()
        if not info.file:
            raise BuildNotSavedError(
                "the open build has no file on disk yet.",
                endpoint=self.bridge.endpoint,
                hint="Use Save As in PoB once, then retry.",
            )
        target = Path(info.file)
        existing = target.stat() if target.exists() else None
        backup_path = self._backup_if_needed(target) if backup else None

        reply = self.bridge.save(timeout=timeout, expect=self.expect)
        saved = reply.get("saved") or str(target)
        path = Path(saved)
        if not path.exists():
            raise LiveVerifyError(
                f"PoB reported a save to {path} but the file is not there.",
                endpoint=self.bridge.endpoint,
            )
        stat = path.stat()
        if existing is not None and stat.st_size == existing.st_size and stat.st_mtime == existing.st_mtime:
            raise LiveVerifyError(
                f"PoB answered 'save' but {path} was not touched "
                f"(same size and mtime as before).",
                endpoint=self.bridge.endpoint,
                hint="The build may have had no unsaved changes, or PoB failed to write.",
            )

        on_disk = _read_open_build_from_disk(path)
        notes: List[str] = []
        if info.level is not None and on_disk["level"] != str(info.level):
            raise LiveVerifyError(
                f"{path} holds level {on_disk['level']} but the live build is level "
                f"{info.level}: PoB saved something other than the open build.",
                endpoint=self.bridge.endpoint,
            )
        if info.class_name and on_disk["class"] != info.class_name:
            notes.append(
                f"class on disk is {on_disk['class']!r}, live build reports "
                f"{info.class_name!r}"
            )
        after = self.probe_info()
        if after.dirty:
            notes.append("PoB still reports unsaved changes after save")
        return {
            "saved": str(path),
            "size": stat.st_size,
            "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "level": int(on_disk["level"]) if on_disk["level"] else None,
            "class": on_disk["class"],
            "backup": str(backup_path) if backup_path else None,
            "notes": notes,
        }

    def _backup_if_needed(self, path: Any) -> Optional[Path]:
        target = Path(path)
        key = str(target.resolve()) if target.exists() else str(target)
        if key in self._backed_up:
            return None
        if not target.exists():
            return None
        made = backup_build_file(target)
        self._backed_up.add(key)
        return made


def _matches_info(info: BuildInfo, wanted: Dict[str, Any]) -> bool:
    for key, value in wanted.items():
        if key == "level" and info.level != value:
            return False
        if key == "class" and info.class_name != value:
            return False
        if key == "ascendancy" and (info.ascendancy or "None") != (value or "None"):
            return False
    return True
