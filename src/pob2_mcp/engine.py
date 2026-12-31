"""Hidden copies of Path of Building that try the optimisers' changes at the same time.

The PoB on screen has one Lua thread and draws its window between trials, so a search that
tries thousands of changes waits on it most of the time. Here several worker processes
(``engine_worker.py``) each run PoB's own, unchanged files without a window, in the LuaJIT
PoB ships with, and share the trials of one what-if session:

    with Sessions(live_bridge, open_live) as sessions:
        wi = sessions.open(xml)   # used like WhatIf

Every number is still PoB's. ``live_bridge`` is the PoB the workers are checked against: the
hidden one a tool's body works in (background.py), else the one on screen. The first session
is compared with it before a search relies on the workers, and the optimisers check their
results with its full calculation. Whenever workers cannot be used, the search runs in that
PoB instead. ``POB2_MCP_WORKERS`` sets how many workers to start (0: none).
"""

from __future__ import annotations

import ctypes
import os
import queue
import socket
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from . import control
from .live import Bridge, LiveError
from .pob_calc import PoBCalcError, PoBUnavailable
from .pob_whatif import WhatIf

#: most workers started: 8 were no faster than 6 on an 8-core PC
MAX_WORKERS = 6
#: memory one worker may need, and what is left free for everything else
WORKER_MB = 600
SPARE_MB = 2000
#: seconds a worker gets to start
START_SECONDS = 60.0
#: trials a worker takes at a time
SHARE = 5
#: relative difference that still counts as the same number (floating-point noise)
TOLERANCE = 1e-9

#: PoB's version and those of its options that change numbers, as Lua the workers run. The
#: workers do not read Settings.xml themselves: it also holds sign-in data.
_OPTIONS = """local out = {}
for _, name in ipairs({ "defaultGemQuality", "defaultItemQuality", "defaultCharLevel", "defaultItemAffixQuality",
                        "migrateAugments" }) do
  local value = main[name]
  if type(value) == "number" or type(value) == "boolean" or value == nil then
    out[#out + 1] = "main." .. name .. " = " .. (type(value) == "number" and string.format("%.17g", value) or tostring(value))
  end
end
return table.concat(out, "; ")"""
_VERSION = "return tostring(launch.versionNumber)"


class _Pipe:
    """A worker's stdin and stdout, with the socket calls ``Bridge`` makes."""

    def __init__(self, process: subprocess.Popen) -> None:
        self.process = process
        self._timeout: Optional[float] = None
        self._lines: "queue.Queue[bytes]" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for line in self.process.stdout:  # type: ignore[union-attr]
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        self._lines.put(b"")  # the worker is gone

    def settimeout(self, seconds: Optional[float]) -> None:
        self._timeout = seconds

    def sendall(self, data: bytes) -> None:
        self.process.stdin.write(data)  # type: ignore[union-attr]
        self.process.stdin.flush()  # type: ignore[union-attr]

    def recv(self, _size: int) -> bytes:
        try:
            return self._lines.get(timeout=self._timeout)
        except queue.Empty:
            raise socket.timeout() from None

    def close(self) -> None:
        self.process.kill()  # it has nothing to save
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()  # type: ignore[union-attr]
            except OSError:
                pass


def _command(pob: Path) -> List[str]:
    folders = [str(pob), str(control.BRIDGE.parent)]
    if control.FROZEN:
        return [sys.executable, "engine-worker", *folders]
    return [sys.executable, "-m", "pob2_mcp.engine_worker", *folders]


class Worker(Bridge):
    """The bridge of one hidden engine: the same requests, over the worker's pipes."""

    def __init__(self, pob: Path, timeout: float = 180.0) -> None:
        super().__init__(host="worker", port=0, timeout=timeout, frame_pump=False)
        env = dict(os.environ)
        if not control.FROZEN:
            env["PYTHONPATH"] = os.pathsep.join(
                p for p in (str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH")) if p)
        flags = 0
        if sys.platform == "win32":  # no console window, and the user's own programs go first
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        self._sock = _Pipe(subprocess.Popen(  # type: ignore[assignment]
            _command(pob), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, creationflags=flags))

    def connect(self) -> "Worker":
        if self._sock is None:
            raise LiveError("a hidden copy of Path of Building stopped", endpoint=self.endpoint)
        return self

    def _show_key(self) -> Dict[str, str]:
        return {}  # its own pipes: nobody else can write to them

    def wait_ready(self, seconds: float) -> None:
        """Until PoB's files are loaded; raises with the worker's reason when they are not."""
        import json

        try:
            hello = json.loads(self._recv_line(seconds))
        except (OSError, ValueError) as exc:
            raise LiveError(f"a hidden copy of Path of Building did not start ({type(exc).__name__})",
                            endpoint=self.endpoint) from exc
        if not hello.get("ready"):
            raise LiveError(f"a hidden copy of Path of Building did not start: {hello.get('error')}",
                            endpoint=self.endpoint)


def _free_mb() -> Optional[int]:
    if sys.platform != "win32":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e")]

    status = Status()
    status.length = ctypes.sizeof(Status)
    return int(status.free >> 20) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None


def worker_count() -> int:
    """How many workers this PC takes: half its logical processors, as far as free memory goes."""
    asked = os.environ.get("POB2_MCP_WORKERS", "").strip()
    if asked.isdigit():
        return min(int(asked), 32)
    count = min(MAX_WORKERS, (os.cpu_count() or 2) // 2)
    free = _free_mb()
    if free is not None:
        count = min(count, max(0, free - SPARE_MB) // WORKER_MB)
    return count


class Pool:
    """Started workers with the running PoB's version and options."""

    def __init__(self, count: int) -> None:
        self.workers: List[Worker] = []
        self._threads = ThreadPoolExecutor(max_workers=count)

    @classmethod
    def start(cls, count: int, options: str, version: str) -> "Pool":
        """Start `count` workers and wait until all are ready; LiveError when they cannot be used."""
        pool = cls(count)
        try:
            pob = control.pob_dir()
            for _ in range(count):
                pool.workers.append(Worker(pob))

            def prepare(worker: Worker) -> None:
                worker.wait_ready(START_SECONDS)
                if worker.eval(_VERSION) != version:
                    raise LiveError("the installed Path of Building is not the version that is running")
                worker.eval(options)

            pool.each(prepare)
            return pool
        except BaseException:
            pool.close()
            raise

    def each(self, job: Callable[[Any], Any], items: Optional[Sequence[Any]] = None) -> List[Any]:
        """`job` for every worker (or item) at the same time; the first error is raised once all are done."""
        futures = [self._threads.submit(job, item) for item in (self.workers if items is None else items)]
        errors = [f.exception() for f in futures]
        for error in errors:
            if error is not None:
                raise error
        return [f.result() for f in futures]

    def close(self) -> None:
        for worker in self.workers:
            worker.close()
        self._threads.shutdown(wait=True)

    @property
    def alive(self) -> List[Worker]:
        return [worker for worker in self.workers if worker._sock is not None]


def _same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    if set(a) != set(b):
        return False
    for key, value in a.items():
        other = b[key]
        if value == other:
            continue
        if not (isinstance(value, (int, float)) and isinstance(other, (int, float))
                and abs(value - other) <= TOLERANCE * max(1.0, abs(value), abs(other))):
            return False
    return True


class ParallelWhatIf:
    """One what-if session held by every worker of a pool: trials are shared out, changes
    are made in all of them. Has the parts of ``WhatIf`` the searches use. When the workers
    are lost or stop agreeing, a session of the PoB they are checked against (`open_live`) takes
    over, and `lost` is told why."""

    def __init__(self, xml: str, pool: Pool, open_live: Callable[[str], Any], *,
                 fields: Optional[Sequence[str]] = None, lost: Callable[[str], None] = lambda why: None) -> None:
        self.pool = pool
        self.lost = lost
        self.open_live = open_live
        self._xml = xml
        self._changes: List[Mapping[str, Any]] = []
        workers = pool.alive
        if not workers:
            raise PoBUnavailable("the hidden copies of Path of Building stopped")
        self.sessions: List[Any] = pool.each(lambda worker: WhatIf(xml, fields=fields, bridge=worker), workers)
        self.trials = 0
        if not self._agree():
            raise PoBUnavailable("the hidden copies of Path of Building do not agree on this build")

    def _agree(self) -> bool:
        return all(_same(self.sessions[0].base, other.base) for other in self.sessions[1:])

    def _take_over(self, why: str) -> None:
        """Go on in the PoB of `open_live`, from the same build with the same changes made."""
        self.lost(why)
        session = self.open_live(self._xml)
        for change in self._changes:
            session.apply(change)
        self.sessions = [session]

    # what the session is now: the same in every worker
    base = property(lambda self: self.sessions[0].base)
    points = property(lambda self: self.sessions[0].points)
    points_used = property(lambda self: self.sessions[0].points_used)
    groups = property(lambda self: self.sessions[0].groups)
    main_group = property(lambda self: self.sessions[0].main_group)
    flags = property(lambda self: self.sessions[0].flags)

    @property
    def full_dps(self) -> bool:
        return self.sessions[0].full_dps

    @full_dps.setter
    def full_dps(self, value: bool) -> None:
        for session in self.sessions:
            session.full_dps = value

    def eval(self, trials: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        """PoB's numbers for each trial, in order (see ``WhatIf.eval``)."""
        trials = list(trials)
        out: List[Any] = [None] * len(trials)
        shares: "queue.SimpleQueue[int]" = queue.SimpleQueue()
        for start in range(0, len(trials), SHARE):
            shares.put(start)

        def work(session: Any) -> None:
            while True:
                try:
                    start = shares.get_nowait()
                except queue.Empty:
                    return
                try:
                    part = session.eval(trials[start:start + SHARE])
                except PoBUnavailable:
                    shares.put(start)  # this worker is gone; another one takes its share
                    raise
                out[start:start + len(part)] = part

        while not shares.empty():
            self._each(work)
        self.trials += len(trials)
        return out

    def _each(self, job: Callable[[Any], Any]) -> None:
        """`job` in every worker's session; goes on without the workers that stopped."""
        def attempt(session: Any) -> Optional[PoBUnavailable]:
            try:
                job(session)
            except PoBUnavailable as exc:
                return exc
            return None

        lost = self.pool.each(attempt, self.sessions)
        left = [session for session, error in zip(self.sessions, lost) if error is None]
        if left:
            self.sessions = left
        else:
            self._take_over("the hidden copies of Path of Building stopped during the search")
            job(self.sessions[0])

    def apply(self, change: Mapping[str, Any]) -> Dict[str, float]:
        """Make the change in every worker's copy; returns PoB's new numbers."""
        self._each(lambda session: session.apply(change))
        self._changes.append(dict(change))
        if not self._agree():
            self._take_over("the hidden copies of Path of Building stopped agreeing during the search")
        return self.base

    def tree(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return self.sessions[0].tree(*args, **kwargs)

    def export(self) -> str:
        return self.sessions[0].export()

    def close(self) -> None:
        self.pool.each(lambda session: session.close(), self.sessions)

    def __enter__(self) -> "ParallelWhatIf":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class Sessions:
    """Opens an optimiser's what-if sessions: in workers when they calculate the build exactly
    as the PoB of `live` does, else in that PoB (``open_live``)."""

    def __init__(self, live: Any, open_live: Callable[[str], Any], *, fields: Optional[Sequence[str]] = None,
                 full_dps: bool = False) -> None:
        self.open_live = open_live
        self.fields = fields
        self.full_dps = full_dps
        #: why the search did without workers, or without them for a part, although this PC could
        #: (None: it used them throughout, or they are off)
        self.reason: Optional[str] = None
        self.pool: Optional[Pool] = None
        self._starting: Optional["Future[Pool]"] = None
        self._helper = ThreadPoolExecutor(max_workers=1)
        count = worker_count()
        if count >= 2:
            try:  # the workers start while the caller goes on; `open` waits for them
                self._starting = self._helper.submit(Pool.start, count, str(live.eval(_OPTIONS)), live.eval(_VERSION))
            except LiveError as exc:
                self.reason = str(exc)

    def open(self, xml: str) -> Any:
        if self._starting is not None:
            return self._open_first(xml)
        if self.pool is None:
            return self.open_live(xml)
        try:
            return self._open_parallel(xml)
        except (PoBCalcError, PoBUnavailable) as exc:
            self._drop(str(exc))
            return self.open_live(xml)

    def _open_parallel(self, xml: str) -> ParallelWhatIf:
        assert self.pool is not None
        session = ParallelWhatIf(xml, self.pool, self.open_live, fields=self.fields, lost=self._lost)
        session.full_dps = self.full_dps
        return session

    def _lost(self, why: str) -> None:
        self.reason = why

    def _open_first(self, xml: str) -> Any:
        """The first session, opened in the workers and with `open_live`, which must agree."""
        starting, self._starting = self._starting, None

        def both() -> ParallelWhatIf:
            self.pool = starting.result()  # type: ignore[union-attr]
            return self._open_parallel(xml)

        opening = self._helper.submit(both)
        try:
            live = self.open_live(xml)
        except BaseException:
            opening.exception()  # let it finish, so close() finds the pool
            raise
        try:
            session = opening.result()
        except (LiveError, OSError, PoBCalcError, PoBUnavailable) as exc:
            self._drop(str(exc))
            return live
        if not _same(live.base, session.base):
            self._drop("the hidden copies of Path of Building gave other numbers than the one they are checked against")
            return live
        live.close()
        return session

    def _drop(self, reason: str) -> None:
        self.reason = reason
        self.close()

    def close(self) -> None:
        if self._starting is not None:  # started, but no session was opened
            starting, self._starting = self._starting, None
            if starting.exception() is None:
                self.pool = starting.result()
        if self.pool is not None:
            self.pool.close()
            self.pool = None
        self._helper.shutdown(wait=False)

    def summary(self) -> Dict[str, Any]:
        """What an answer says about it."""
        if self.pool is not None:
            return {"hidden_copies": len(self.pool.alive), **({"slower_because": self.reason} if self.reason else {})}
        return {"hidden_copies": 0, "slower_because": self.reason} if self.reason else {}

    def __enter__(self) -> "Sessions":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


__all__ = ["Sessions", "Pool", "ParallelWhatIf", "Worker", "worker_count"]
