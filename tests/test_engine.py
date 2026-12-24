"""The hidden copies of PoB the optimisers use: sharing out trials with stand-ins for the
workers, and one real worker where PoB is installed (its files are only read)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from pob2_mcp import control, engine
from pob2_mcp.live import LiveError
from pob2_mcp.pob_calc import PoBUnavailable
from pob2_mcp.pob_whatif import WhatIf

BOW = Path(__file__).resolve().parent / "live" / "builds" / "bow.xml"
OPTIONS = ("main.defaultGemQuality = 0", "0.27.0")


class FakeSession:
    """A session whose number is the sum of what was applied; `dies_after` evals it is gone."""

    def __init__(self, dies_after=None, skew=0):
        self.base = {"Life": 0}
        self.skew, self.dies_after, self.evals, self.closed = skew, dies_after, 0, False
        self.full_dps = False

    def _alive(self):
        if self.dies_after is not None and self.evals >= self.dies_after:
            raise PoBUnavailable("gone")

    def eval(self, trials):
        self._alive()
        self.evals += 1
        return [{"ok": True, "out": {"Life": self.base["Life"] + t["add"][0]}} for t in trials]

    def apply(self, change):
        self._alive()
        self.base = {"Life": self.base["Life"] + change["add"][0] + self.skew}
        return self.base

    def close(self):
        self.closed = True


class FakeLive:
    def __init__(self, version="0.27.0"):
        self.version = version

    def eval(self, code):
        return self.version if code == engine._VERSION else OPTIONS[0]


def _parallel(monkeypatch, *sessions, live=None):
    waiting, lock = list(sessions), threading.Lock()

    def open_worker(xml, **_):
        with lock:
            return waiting.pop(0)

    monkeypatch.setattr(engine, "WhatIf", open_worker)
    pool = engine.Pool(len(sessions))
    pool.workers = [type("W", (), {"_sock": 1, "close": lambda self: None})() for _ in sessions]
    return engine.ParallelWhatIf("<xml/>", pool, lambda xml: live or FakeSession())


TRIALS = [{"add": [n]} for n in range(53)]


def _lives(results):
    return [r["out"]["Life"] for r in results]


def test_results_come_back_in_the_order_of_the_trials(monkeypatch):
    sessions = [FakeSession() for _ in range(3)]
    wi = _parallel(monkeypatch, *sessions)
    assert _lives(wi.eval(TRIALS)) == list(range(53))
    assert wi.eval([]) == [] and wi.trials == 53
    assert wi.apply({"add": [100]}) == {"Life": 100}
    assert all(s.base == {"Life": 100} for s in sessions)


def test_a_worker_that_stops_loses_no_trial(monkeypatch):
    wi = _parallel(monkeypatch, FakeSession(dies_after=0), FakeSession())
    assert _lives(wi.eval(TRIALS)) == list(range(53))


def test_the_running_pob_takes_over_with_the_same_changes_when_all_workers_stop(monkeypatch):
    live = FakeSession()
    first, second = FakeSession(), FakeSession()
    wi = _parallel(monkeypatch, first, second, live=live)
    wi.apply({"add": [100]})
    first.dies_after = second.dies_after = 0
    assert _lives(wi.eval(TRIALS)) == [100 + n for n in range(53)]
    assert wi.sessions == [live]


def test_the_running_pob_takes_over_when_workers_disagree(monkeypatch):
    live = FakeSession()
    wi = _parallel(monkeypatch, FakeSession(), FakeSession(skew=1), live=live)
    assert wi.apply({"add": [7]}) == {"Life": 7}
    assert wi.sessions == [live]


def _sessions(monkeypatch, start, live_session):
    monkeypatch.setattr(engine, "worker_count", lambda: 2)
    monkeypatch.setattr(engine.Pool, "start", start)
    return engine.Sessions(FakeLive(), lambda xml: live_session)


def test_a_search_uses_the_running_pob_when_no_worker_starts(monkeypatch):
    def start(*_):
        raise LiveError("no start")

    live = FakeSession()
    with _sessions(monkeypatch, start, live) as sessions:
        assert sessions.open("<xml/>") is live
        assert sessions.summary() == {"hidden_copies": 0, "slower_because": "no start"}


def test_a_search_uses_the_running_pob_when_the_workers_give_other_numbers(monkeypatch):
    live = FakeSession()
    live.base = {"Life": 5}
    monkeypatch.setattr(engine, "WhatIf", lambda xml, **_: FakeSession())

    def start(*_):
        pool = engine.Pool(2)
        pool.workers = [type("W", (), {"_sock": 1, "close": lambda self: None})() for _ in range(2)]
        return pool

    with _sessions(monkeypatch, start, live) as sessions:
        assert sessions.open("<xml/>") is live and not live.closed
        assert "other numbers" in sessions.summary()["slower_because"]


def test_a_search_says_when_its_workers_stopped_agreeing_on_the_way(monkeypatch):
    waiting = [FakeSession(), FakeSession(skew=1)]
    monkeypatch.setattr(engine, "WhatIf", lambda xml, **_: waiting.pop())

    def start(*_):
        pool = engine.Pool(2)
        pool.workers = [type("W", (), {"_sock": 1, "close": lambda self: None})() for _ in range(2)]
        return pool

    with _sessions(monkeypatch, start, FakeSession()) as sessions:
        wi = sessions.open("<xml/>")
        assert sessions.summary() == {"hidden_copies": 2}
        wi.apply({"add": [7]})
        assert "stopped agreeing" in sessions.summary()["slower_because"]


def test_workers_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("POB2_MCP_WORKERS", "0")
    live = FakeSession()
    with engine.Sessions(FakeLive(), lambda xml: live) as sessions:
        assert sessions.open("<xml/>") is live and sessions.summary() == {}


needs_pob = pytest.mark.skipif(not (control.pob_dir() / "Launch.lua").is_file(), reason="PoB is not installed")


@needs_pob
def test_a_real_worker_calculates_and_writes_nothing():
    worker = engine.Worker(control.pob_dir())
    try:
        worker.wait_ready(engine.START_SECONDS)
        stored = json.loads((BOW.parents[1] / "expected.json").read_text(encoding="utf-8"))
        with WhatIf(BOW.read_text(encoding="utf-8"), bridge=worker, fields=["Life", "TotalEHP"]) as wi:
            if worker.eval(engine._VERSION) == stored["pob_version"]:
                expected = stored["builds"]["bow"]["output"]
                assert wi.base["Life"] == expected["Life"]
                assert wi.base["TotalEHP"] == pytest.approx(expected["TotalEHP"], rel=1e-6)
            path = wi.tree(3)["reach"][0]["path"]
            assert wi.eval([{"add": path}])[0]["ok"]
        for mode in ("w", "a", "r+", "wb"):
            assert "writes no files" in worker.eval(f'return select(2, io.open("Settings.xml", "{mode}"))')
        assert worker.eval('return tostring(os.remove("Settings.xml"))') == "nil"
    finally:
        worker.close()


@needs_pob
def test_a_worker_that_cannot_start_says_why(tmp_path):
    worker = engine.Worker(tmp_path)
    try:
        with pytest.raises(LiveError, match="did not start"):
            worker.wait_ready(engine.START_SECONDS)
    finally:
        worker.close()
