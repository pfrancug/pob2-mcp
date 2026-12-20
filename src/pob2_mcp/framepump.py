"""Keep a minimised Path of Building answering while a bridge command waits.

The bridge is polled from PoB's frame loop. When PoB's window is minimised,
Windows hands it few messages and PoB draws a frame only every 60 to 120 ms,
so every request waits that long for its turn. A posted ``WM_MOUSEMOVE``
wakes the loop for one frame (``WM_NULL`` does not), so while a reply is
outstanding :class:`FramePump` posts one every few tens of milliseconds.

The window is found from the process that listens on the bridge port, and only
if that process is Path of Building. When PoB is visible but in the background
it is barely slowed, so it is nudged only if a reply is late. When PoB is the foreground window it runs
at full speed and is left alone, so the user's own mouse input is never mixed
with ours. The posted position is the real cursor position, so hover state
does not jump. Off Windows every call is a no-op.
"""

from __future__ import annotations

import os
import sys
import time
from typing import List, Optional

#: seconds between nudges of a minimised PoB while a reply is outstanding
INTERVAL = 0.03
#: same for a PoB that is visible but not in front (it is barely slowed)
BACKGROUND_INTERVAL = 0.1
#: seconds a found (or missing) window is trusted before looking again
_CACHE_SECONDS = 5.0
#: set to 0/false/off to turn the pump off
ENV_SWITCH = "POB2_MCP_FRAME_PUMP"

_WM_MOUSEMOVE = 0x0200
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TCP_TABLE_OWNER_PID_LISTENER = 3
_AF_INET = 2


def enabled() -> bool:
    if sys.platform != "win32":
        return False
    value = os.environ.get(ENV_SWITCH) or os.environ.get("POBLINK_FRAME_PUMP") or "1"  # old name still read
    return value.strip().lower() not in ("0", "false", "off", "no")


def _listener_pids(port: int) -> List[int]:
    """PIDs of processes listening on IPv4 TCP *port* (GetExtendedTcpTable)."""
    import ctypes
    from ctypes import wintypes

    iphlpapi = ctypes.windll.iphlpapi
    size = wintypes.DWORD(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, _AF_INET,
                                 _TCP_TABLE_OWNER_PID_LISTENER, 0)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value + 1024)
        size = wintypes.DWORD(len(buf))
        rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, _AF_INET,
                                          _TCP_TABLE_OWNER_PID_LISTENER, 0)
        if rc == 0:
            break
        if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
            return []
    else:
        return []
    count = wintypes.DWORD.from_buffer(buf, 0).value
    rows = (wintypes.DWORD * (count * 6)).from_buffer(buf, 4)
    pids = []
    for i in range(count):
        # dwState, dwLocalAddr, dwLocalPort, dwRemoteAddr, dwRemotePort, dwOwningPid
        local_port = rows[i * 6 + 2]
        local_port = ((local_port & 0xFF) << 8) | ((local_port >> 8) & 0xFF)
        if local_port == port:
            pids.append(int(rows[i * 6 + 5]))
    return pids


def _exe_name(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value)
    finally:
        kernel32.CloseHandle(handle)


def _is_pob(exe: str) -> bool:
    name = exe.lower()
    return name.startswith("path of building") and name.endswith(".exe")


def _visible_windows(pid: int) -> List[int]:
    import ctypes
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
    return found


def find_pob_window(port: int) -> Optional[int]:
    """The main window of the PoB process listening on *port*, or None."""
    for pid in _listener_pids(port):
        if _is_pob(_exe_name(pid)):
            windows = _visible_windows(pid)
            if windows:
                return windows[0]
    return None


class FramePump:
    """Posts ``WM_MOUSEMOVE`` to PoB's window while a reply is awaited."""

    def __init__(self, port: int, *, interval: float = INTERVAL) -> None:
        self.port = port
        self.interval = interval
        self.active = enabled()
        self._hwnd: Optional[int] = None
        self._looked_at = 0.0
        self._last_nudge = 0.0
        self._started = 0.0
        self.nudges = 0

    def _window(self) -> Optional[int]:
        import ctypes

        now = time.monotonic()
        if self._hwnd is not None and not ctypes.windll.user32.IsWindow(self._hwnd):
            self._hwnd, self._looked_at = None, 0.0
        if self._hwnd is None and now - self._looked_at >= _CACHE_SECONDS:
            self._looked_at = now
            try:
                self._hwnd = find_pob_window(self.port)
            except Exception:  # noqa: BLE001
                self._hwnd = None
        return self._hwnd

    def nudge(self, *, force: bool = False) -> bool:
        """Wake PoB for one frame if it is not the foreground window.

        A minimised PoB is nudged at once (*force*, at the start of a request)
        and then every *interval*. A PoB that is visible but in the background
        is barely slowed, so it is nudged only every
        *BACKGROUND_INTERVAL*, never at once. Returns whether a message was
        posted. Never raises.
        """
        if not self.active:
            return False
        now = time.monotonic()
        if force:
            self._started = now
        elif now - self._last_nudge < self.interval:
            return False
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = self._window()
            if hwnd is None:
                return False
            user32 = ctypes.windll.user32
            if not user32.IsIconic(hwnd):
                if user32.GetForegroundWindow() == hwnd:
                    return False
                if (now - self._started < BACKGROUND_INTERVAL
                        or now - self._last_nudge < BACKGROUND_INTERVAL):
                    return False
            self._last_nudge = now
            point = wintypes.POINT()
            x = y = 0
            if (user32.GetCursorPos(ctypes.byref(point))
                    and user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(point))):
                x, y = point.x, point.y
            lparam = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
            if user32.PostMessageW(wintypes.HWND(hwnd), _WM_MOUSEMOVE, 0, wintypes.LPARAM(lparam)):
                self.nudges += 1
                return True
        except Exception:  # noqa: BLE001 - a failed nudge must never break a request
            pass
        return False
