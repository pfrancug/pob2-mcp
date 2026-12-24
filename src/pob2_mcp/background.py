"""Tool calls that work in a hidden copy of Path of Building instead of the one on screen.

One worker (``engine.Worker``: PoB's own, unchanged files without a window) is started when a
tool first needs it and closed after 15 idle minutes. It holds the build a call is about as its
own open build:

    answer = run(body, build)    # what ``common._safe(..., build=...)`` does
    with hidden(build): ...      # the same place for a block, without going back to the screen

``build`` is "" or "open" (a copy of the build open in PoB on screen, unsaved changes
included) or a path in PoB's build folder. Within it ``current()`` gives the bridge to the
hidden PoB. One call at a time uses it; another one waits. PoB on screen is asked for the copy,
and for the commands that only it can do (``ON_SCREEN``).

Every number is still PoB's. When the hidden PoB cannot be used, a call about the open build
runs in PoB on screen and its answer says so (``slower_because``); a call about another build
gets the reason. ``POB2_MCP_WORKERS=0`` switches the hidden PoB off: calls about the open build
then run in PoB on screen as they always did.
"""

from __future__ import annotations

import atexit
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional, Tuple

from . import control
from .exceptions import PoB2Error
from .live import _EXPECTED, Bridge, BridgeCommandError, LiveError, expecting

#: the hidden PoB is closed after this long without a call
IDLE_SECONDS = 15 * 60.0
#: loading a build into it
LOAD_SECONDS = 60.0
#: after a failed start, the time before another one is tried for the same running PoB
RETRY_SECONDS = 60.0

#: commands that always go to PoB on screen: its build folder, build codes and sign-in
ON_SCREEN = ("lib_", "code_", "char_")
#: commands that change the build on screen or its bridge. A tool that means that asks PoB on
#: screen itself; sent from here they would not do what the tool thinks
REFUSED = frozenset({"write", "save", "reload", "quit", "enable", "disable"})
#: commands that may leave another build open in the hidden PoB than the one it was given: the
#: next call loads its build again
CHANGES = frozenset({"set_switch", "set_manage", "set_class", "set_loadout", "planner_import"})

#: private memory of the worker's process, in MB
_MEMORY = """local ffi = require("ffi")
pcall(ffi.cdef, [[typedef struct { unsigned long size, faults; size_t v[8]; } pob2mcp_memory;
int K32GetProcessMemoryInfo(void *process, pob2mcp_memory *out, unsigned long size); void *GetCurrentProcess(void);]])
local out = ffi.new("pob2mcp_memory")
out.size = ffi.sizeof(out)
if ffi.C.K32GetProcessMemoryInfo(ffi.C.GetCurrentProcess(), out, out.size) == 0 then return nil end
return math.floor(tonumber(out.v[6]) / 1048576)"""


#: PoB lets its memory grow to four times what it uses before it cleans up; a hidden PoB that
#: stays open does it at twice (analyze_build: 760 MB instead of 1360 MB, and no slower)
_LESS_MEMORY = 'collectgarbage("setpause", 200) return true'


class HiddenPoBError(PoB2Error):
    """The hidden PoB cannot do this, and PoB on screen must not do it instead."""


def _short(exc: BaseException) -> str:
    return str(exc).split("\n", 1)[0] or type(exc).__name__


@dataclass
class _Process:
    """The started worker, and which build it holds."""

    worker: Any
    version: str
    options: str
    #: hash of the build it holds as its open one; None: none, or a changed one
    held: Optional[str] = None
    label: Optional[str] = None
    changed: bool = False
    memory_mb: Optional[int] = None
    #: why it stopped
    why: Optional[str] = None

    def __post_init__(self) -> None:
        self.talk = threading.RLock()  # one request at a time on its pipe

    @property
    def dead(self) -> bool:
        return self.worker._sock is None

    def request(self, command: str, timeout: float, **params: Any) -> Dict[str, Any]:
        with self.talk:
            try:
                return self.worker.request(command, timeout=timeout, **params)
            except LiveError as exc:
                if self.dead and self.why is None:
                    self.why = _short(exc)
                raise

    def hold(self, place: "Place") -> None:
        """Have it hold the place's build; nothing to do when it already does."""
        with self.talk:
            if self.held == place.key:
                return
            self.held = self.label = None
            self.request("worker_load", LOAD_SECONDS, xml=place.xml, name=place.name or "Unnamed build",
                         file=place.file or "")
            self.held, self.label = place.key, place.label


@dataclass
class Place:
    """Where a call runs and which build it is about."""

    #: the build open on screen (or a copy of it), not one from the build folder
    is_open: bool
    #: what an answer calls the build; None when the hidden PoB is switched off
    label: Optional[str] = None
    name: Optional[str] = None
    file: Optional[str] = None
    xml: str = ""
    key: str = ""
    #: the hidden PoB; None: the call runs in PoB on screen
    process: Optional[_Process] = None
    slower_because: Optional[str] = None
    #: something the call asked for that a hidden PoB cannot do
    cannot: Optional[str] = None

    def is_called(self, want: str) -> bool:
        """Is `want` (an ``expect``) this build? As in lua/bridge.lua: its name, full path or
        path in the build folder (any end of the full path: the folder is not known here)."""
        def norm(text: Any) -> str:
            text = str(text or "").replace("\\", "/").lower()
            return (text[:-4] if text.endswith(".xml") else text).lstrip("/")

        wanted, file = norm(want), norm(self.file)
        return wanted == norm(self.name) or wanted == file or bool(wanted) and file.endswith("/" + wanted)

    def note(self, answer: Any) -> Any:
        """The answer with the build it is about and, when PoB on screen did the work, why."""
        if isinstance(answer, dict):
            if self.label:
                answer.setdefault("build", self.label)
            if self.slower_because:
                answer["slower_because"] = self.slower_because
        return answer


class HiddenBridge(Bridge):
    """The bridge to the hidden PoB for one place: used like ``Bridge``, never really closed."""

    def __init__(self, place: Place, timeout: Optional[float] = None) -> None:
        super().__init__(host="hidden", port=0, frame_pump=False, **({"timeout": timeout} if timeout else {}))
        self.place = place

    def connect(self) -> "HiddenBridge":
        return self

    def close(self) -> None:
        pass

    def handshake(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        reply = self.request("ping", timeout=timeout)
        self.server_info = {k: v for k, v in reply.items() if k not in ("id", "ok")}
        return self.server_info

    def request(self, command: str, *, timeout: Optional[float] = None, **params: Any) -> Dict[str, Any]:
        budget = self.timeout if timeout is None else timeout
        if command.startswith(ON_SCREEN):
            with Bridge(timeout=budget) as screen:
                return screen.request(command, timeout=budget, **params)
        if command in REFUSED:
            raise BridgeCommandError(f"'{command}' is for PoB on screen, not for its hidden copy", command=command)
        place, process = self.place, self.place.process
        assert process is not None
        expect = params.pop("expect", None)  # answered here: the worker does not know the build folder
        if expect and not place.is_called(expect):
            raise BridgeCommandError(f'this is about the build "{place.label}", not "{expect}"', command=command)
        with process.talk:
            process.hold(place)
            try:
                reply = process.request(command, budget, **params)
            except BridgeCommandError as exc:
                if "pob2-mcp worker" in str(exc):  # lua/headless.lua: a file, a download, ...
                    place.cannot = _short(exc)
                raise
            process.changed = process.changed or command in CHANGES
            return reply


#: where the tool call that runs now works; None: in PoB on screen, as without this module
_HERE: ContextVar[Optional[Place]] = ContextVar("pob2_mcp_place", default=None)

_lock = threading.Lock()  # held by the call that uses the hidden PoB
_process: Optional[_Process] = None
_timer: Optional[threading.Timer] = None
_used = 0.0
#: the running PoB (version, options) the last start failed for, why, and until when that counts
_failed: Optional[Tuple[Tuple[str, str], str, float]] = None


def current(timeout: Optional[float] = None) -> Optional[HiddenBridge]:
    """The bridge to the hidden PoB for the tool call that runs now; None when it works in PoB
    on screen."""
    place = _HERE.get()
    return HiddenBridge(place, timeout) if place is not None and place.process is not None else None


def bridge(timeout: Optional[float] = None) -> HiddenBridge:
    """Like ``current``, for code that must not reach PoB on screen."""
    found = current(timeout)
    if found is None:
        raise HiddenPoBError("this call does not work in the hidden copy of Path of Building")
    return found


def switched_off() -> bool:
    return os.environ.get("POB2_MCP_WORKERS", "").strip() == "0"


def saved_file(root: str, path: str) -> Path:
    """A build's file, by its path in PoB's build folder `root`; refused outside of it."""
    rel = path.replace("\\", "/").lstrip("/")
    if ".." in rel:
        raise ValueError("path must stay inside PoB's build folder")
    if not rel.lower().endswith(".xml"):
        rel += ".xml"
    file = Path(root) / rel
    if not file.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("path must stay inside PoB's build folder")
    return file


# ---------------------------------------------------------------------------
# the worker
# ---------------------------------------------------------------------------
def _stop() -> None:
    """End the worker, if there is one. It has nothing to save."""
    global _process
    process, _process = _process, None
    if process is not None:
        process.worker.close()


def close() -> None:
    """End the hidden PoB once no call uses it; the next call that needs one starts it again."""
    with _lock:
        _stop()


atexit.register(_stop)  # it also ends by itself when this process is gone: its stdin closes


def _start(version: str, options: str) -> _Process:
    from . import engine  # it imports modules that import this one

    if engine.worker_count() < 1:
        raise LiveError("this PC has too little free memory for a hidden copy of Path of Building")
    worker = engine.Worker(control.pob_dir())
    try:
        worker.wait_ready(engine.START_SECONDS)
        if worker.eval(engine._VERSION) != version:
            raise LiveError("the installed Path of Building is not the version that is running")
        worker.eval(options)
        worker.eval(_LESS_MEMORY)
    except BaseException:
        worker.close()
        raise
    return _Process(worker, version, options)


def _ready(version: str, options: str) -> _Process:
    """The hidden PoB with the running PoB's version and options, started when needed."""
    global _process, _failed
    if _process is not None:
        if (_process.version, _process.options) == (version, options):
            try:
                _process.request("ping", 10.0)
                return _process
            except LiveError:
                pass  # it ended while nobody used it
        _stop()
    if _failed is not None and _failed[0] == (version, options) and time.monotonic() < _failed[2]:
        raise LiveError(_failed[1])
    try:
        _process = _start(version, options)
    except (LiveError, OSError) as exc:
        _failed = ((version, options), _short(exc), time.monotonic() + RETRY_SECONDS)
        raise LiveError(_failed[1]) from exc
    _failed = None
    return _process


def _take() -> None:
    global _timer
    _lock.acquire()
    if _timer is not None:
        _timer.cancel()
        _timer = None


def _give() -> None:
    global _timer, _used
    if _process is not None:
        if _process.changed:
            _process.held, _process.changed = None, False
        if _process.dead:
            _stop()
    if _process is not None:
        _used = time.monotonic()
        _timer = threading.Timer(IDLE_SECONDS, _close_idle, (_used,))
        _timer.daemon = True
        _timer.start()
    _lock.release()


def _close_idle(used: float) -> None:
    with _lock:
        if _used == used:  # else a call used it after this timer was set
            _stop()


def status() -> Dict[str, Any]:
    """The hidden PoB: `running`, the `build` it holds, `memory_mb` and `idle_seconds` (0 while a
    call uses it). Never waits for a call and never starts it."""
    process = _process
    if process is None or process.dead:
        return {"running": False, "build": None, "memory_mb": None, "idle_seconds": None}
    idle = 0.0
    if _lock.acquire(blocking=False):
        try:
            idle = time.monotonic() - _used
            if process is _process:
                measured = process.worker.eval(_MEMORY, timeout=5.0)
                process.memory_mb = int(measured) if isinstance(measured, (int, float)) else None
        except LiveError:
            pass
        finally:
            _lock.release()
        if process.dead:
            return {"running": False, "build": None, "memory_mb": None, "idle_seconds": None}
    return {"running": True, "build": process.label, "memory_mb": process.memory_mb, "idle_seconds": round(idle)}


# ---------------------------------------------------------------------------
# where a call works
# ---------------------------------------------------------------------------
def _is_open(build: str) -> bool:
    return build in ("", "open")


def _open_place(screen: Bridge) -> Place:
    """A copy of the build open on screen, refused unless it is the expected one."""
    xml = screen.read()
    name, file = screen.open_name, screen.open_file
    return _keyed(Place(True, name or "Unnamed build", name, file, xml))


def _saved_place(screen: Bridge, build: str) -> Place:
    root = str(screen.request("lib_list", recursive=False)["root"])
    file = saved_file(root, build)
    if not file.is_file():
        raise FileNotFoundError(f'there is no build "{build}" in Path of Building\'s build folder; '
                                "list_builds shows them")
    label = file.resolve().relative_to(Path(root).resolve()).as_posix()
    return _keyed(Place(False, label, file.stem, str(file), file.read_text(encoding="utf-8")))


def _keyed(place: Place) -> Place:
    text = "\0".join((place.name or "", place.file or "", place.xml))
    return replace(place, key=hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest())


def _find(build: str, process: Optional[_Process]) -> Place:
    """The place for `build`, loaded in the hidden PoB (`process`: the one an outer call uses).
    For the open build it is PoB on screen when the hidden one cannot be used."""
    from . import engine

    with Bridge(timeout=LOAD_SECONDS) as screen:
        place = _open_place(screen) if _is_open(build) else _saved_place(screen, build)
        try:
            if process is None:
                process = _ready(str(screen.eval(engine._VERSION)), str(screen.eval(engine._OPTIONS)))
            process.hold(place)
        except LiveError as exc:
            if place.is_open:
                return replace(place, slower_because=_short(exc))
            if isinstance(exc, BridgeCommandError):
                raise HiddenPoBError(f'Path of Building cannot load "{place.label}": {_short(exc)}') from exc
            raise HiddenPoBError(f'the hidden copy of Path of Building, which works on "{place.label}", '
                                 f"cannot be used: {_short(exc)}") from exc
    return replace(place, process=process)


@contextmanager
def _at(place: Place) -> Iterator[Place]:
    here = _HERE.set(place)
    expected = None
    if not place.is_open:
        expected = _EXPECTED.set("")  # what must be open on screen says nothing about a saved build
    elif place.process is None and not _EXPECTED.get() and (place.file or place.name):
        # the answer names the build open now: refuse when the user opens another one meanwhile
        expected = _EXPECTED.set(place.file or place.name or "")
    try:
        yield place
    finally:
        if expected is not None:
            _EXPECTED.reset(expected)
        _HERE.reset(here)


@contextmanager
def hidden(build: str = "") -> Iterator[Place]:
    """Have the block work in the hidden PoB, with `build` as its open build. Inside another
    such block an empty `build` stays on the outer one's. Yields the place, which is in PoB on
    screen (``process`` is None) when the hidden one is off or cannot be used for the open build."""
    outer = _HERE.get()
    build = (build or "").strip()
    if outer is not None and (not build or build == "open" and outer.is_open):
        yield outer
        return
    if switched_off():
        if not _is_open(build):
            raise HiddenPoBError(f'"{build}" is not calculated in PoB on screen, and the hidden copy of Path of '
                                 "Building is switched off (POB2_MCP_WORKERS=0); open the build, or switch it on")
        with _at(Place(True)):
            yield _HERE.get()  # type: ignore[misc]
        return
    using = outer.process if outer is not None else None
    mine = using is None
    if mine:
        _take()
    try:
        place = _find(build, using)
        if mine and place.process is None:  # others may try while this one works on screen
            _give()
            mine = False
        with _at(place):
            yield place
    finally:
        if mine:
            _give()


def run(body: Callable[[], Any], build: str = "", expected_build: str = "") -> Any:
    """`body()` in the hidden PoB, on `build`. When the hidden PoB stops on the way, or cannot do
    something `body` asks for, a call about the open build is done again in PoB on screen."""
    if expected_build and not _is_open((build or "").strip()):
        raise ValueError("expected_build is about the build open in Path of Building; leave it out when build names "
                         "a saved one")
    with expecting(expected_build):
        outer = _HERE.get()
        answer, error = None, None
        with hidden(build) as place:
            if place is outer:
                return body()
            try:
                answer = body()
            except Exception as exc:  # noqa: BLE001 - raised again below, unless PoB on screen can do it
                error = exc
        stopped = place.process.why or "it stopped" if place.process is not None and place.process.dead else None
        if place.is_open and (stopped or place.cannot):
            place = replace(place, process=None, slower_because=stopped or place.cannot)
            with _at(place):
                return place.note(body())
        if stopped:
            raise HiddenPoBError(f'the hidden copy of Path of Building stopped while it worked on "{place.label}" '
                                 f"({stopped}); try again") from error
        if error is not None:
            raise error
        return place.note(answer)


__all__ = ["hidden", "run", "bridge", "current", "status", "close", "saved_file", "switched_off", "Place",
           "HiddenBridge", "HiddenPoBError"]
