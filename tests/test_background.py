"""Tool calls in the hidden PoB: which PoB a request reaches, on which build, and what happens
when the hidden one cannot be used. With stand-ins for both (``hidden_pob`` in conftest.py), and
one real worker where PoB is installed (its files are only read)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from pob2_mcp import background, control, engine
from pob2_mcp.live import LiveError, LiveSession
from pob2_mcp.pob_calc import calculate
from pob2_mcp.pob_whatif import WhatIf
from pob2_mcp.tools import common


def _ask(command="look_x"):
    return common._request(command)


def _save(pob, path, text="saved"):
    file = pob.folder / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"<PathOfBuilding2>{text}</PathOfBuilding2>", encoding="utf-8")
    return file


def test_a_call_with_a_build_reaches_the_hidden_pob_and_others_the_one_on_screen(hidden_pob):
    assert common._safe(_ask) == {"by": "screen", "about": "Open"}
    assert hidden_pob.workers == []  # started on first use only
    assert common._safe(_ask, build="") == {"by": "hidden", "about": "Open", "build": "Open"}
    assert common._look("look_x", build="open")["by"] == "hidden"
    assert common._safe(_ask)["by"] == "screen"
    assert len(hidden_pob.workers) == 1


def test_a_saved_build_is_the_open_one_in_the_hidden_pob(hidden_pob):
    _save(hidden_pob, "Folder/Other.xml", "saved")
    answer = common._safe(lambda: {**_ask(), "xml": common._open_xml()}, build="Folder/Other")
    assert answer == {"by": "hidden", "about": "Other", "build": "Folder/Other.xml",
                      "xml": "<PathOfBuilding2>saved</PathOfBuilding2>"}


def test_every_way_a_body_asks_pob_is_routed(hidden_pob):
    hidden_pob.answers["calc"] = {"output": {"Life": 1}}
    hidden_pob.answers["wi_open"] = {"session": "1", "base": {"Life": 1}}

    def body():
        calculate("<PathOfBuilding2/>")
        common._calc("<PathOfBuilding2/>")
        with common.WhatIf("<x/>"), WhatIf("<x/>"), common.Bridge(timeout=60.0) as bridge:
            assert bridge.timeout == 60.0
            return {"xml": bridge.read(), "look": common._look("look_x")}

    answer = common._safe(body, build="")
    assert answer["look"] == {"by": "hidden", "about": "Open"} and answer["xml"] == hidden_pob.xml
    assert sorted(set(hidden_pob.on_screen)) == ["eval", "read"]  # the copy, PoB's version and options
    hidden_pob.on_screen.clear()
    common._safe(lambda: {"life": calculate("<PathOfBuilding2/>").output["Life"]})
    assert hidden_pob.on_screen == ["calc"]


def test_the_library_codes_and_sign_in_stay_with_pob_on_screen(hidden_pob):
    def body():
        return {c: common._request(c)["by"] for c in ("code_encode", "char_status")} | {
            "root": common._request("lib_list")["root"], "live": common.live_request("look_x")["by"],
            "direct": common.Bridge().request("code_site")["by"]}

    answer = common._safe(body, build="")
    assert answer["root"] == str(hidden_pob.folder)
    assert {answer[k] for k in ("code_encode", "char_status", "live", "direct")} == {"screen"}


def test_an_edit_never_goes_to_the_hidden_pob(hidden_pob):
    for command in ("write", "save", "reload"):
        assert "for PoB on screen" in common._safe(_ask, command, build="")["error"]
    with background.hidden(""):
        assert not isinstance(LiveSession().bridge, background.HiddenBridge)
    assert not {"write", "save", "reload"} & set(hidden_pob.on_screen + hidden_pob.in_hidden)


def test_an_inner_tool_keeps_the_outer_build(hidden_pob):
    _save(hidden_pob, "Other.xml")
    inner = common._safe(lambda: common._safe(_ask, build="") | {"plain": common._safe(_ask)["about"]}, build="Other")
    assert inner == {"by": "hidden", "about": "Other", "plain": "Other", "build": "Other.xml"}


def test_an_inner_tool_may_name_another_build_and_the_outer_one_comes_back(hidden_pob):
    _save(hidden_pob, "Other.xml")

    def body():
        bridge = common.Bridge()
        return {"a": _ask()["about"], "b": common._safe(_ask, build="Other"), "c": bridge.request("look_x")["about"]}

    answer = common._safe(body, build="", expected_build="Open")
    assert answer == {"a": "Open", "b": {"by": "hidden", "about": "Other", "build": "Other.xml"}, "c": "Open",
                      "build": "Open"}


def test_the_same_build_is_loaded_once_and_a_changed_one_again(hidden_pob):
    for _ in range(2):
        common._safe(_ask, build="")
    assert hidden_pob.workers[0].loaded == ["Open"]
    hidden_pob.xml = "<PathOfBuilding2>edited</PathOfBuilding2>"
    assert common._safe(lambda: {"xml": common._open_xml()}, build="")["xml"] == hidden_pob.xml
    common._safe(_ask, "set_switch", build="")  # may have changed the copy
    common._safe(_ask, build="")
    assert hidden_pob.workers[0].loaded == ["Open"] * 3


def test_expected_build_is_checked_for_the_open_build_only(hidden_pob):
    ask = lambda: {"xml": common._open_xml("Open")}  # noqa: E731
    assert common._safe(ask, build="", expected_build="Open")["xml"] == hidden_pob.xml
    assert "the open build is" in common._safe(ask, build="", expected_build="Else")["error"]
    assert 'not "Else"' in common._safe(lambda: common._open_xml("Else"), build="")["error"]
    assert "leave it out" in common._safe(ask, build="Other", expected_build="Open")["error"]
    place = background.Place(True, name="Mine", file="C:/Builds/PoE/Folder/Mine.xml")
    assert all(place.is_called(n) for n in ("mine", "Folder\\Mine.xml", "c:/builds/poe/folder/mine.xml"))
    assert not any(place.is_called(n) for n in ("ine", "Other/Mine", ""))


def test_two_calls_at_once_wait_for_each_other(hidden_pob):
    _save(hidden_pob, "Other.xml")
    inside, most, answers = [], [], {}

    def body():
        inside.append(1)
        most.append(len(inside))
        first = _ask()["about"]
        time.sleep(0.05)
        same = _ask()["about"] == first
        inside.pop()
        return {"about": first, "same": same}

    def call(build):
        answers[build] = common._safe(body, build=build)

    threads = [threading.Thread(target=call, args=(b,)) for b in ("", "Other")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert max(most) == 1 and len(hidden_pob.workers) == 1
    assert answers == {"": {"about": "Open", "same": True, "build": "Open"},
                       "Other": {"about": "Other", "same": True, "build": "Other.xml"}}


@pytest.mark.parametrize("swallowed", [False, True])
def test_when_the_hidden_pob_stops_the_open_build_is_done_again_on_screen(hidden_pob, swallowed):
    hidden_pob.dies_at = "look_x"

    def body():
        if swallowed:
            return common._look("look_x")  # an inner tool turns the failure into an answer
        return _ask()

    answer = common._safe(body, build="")
    assert answer == {"by": "screen", "about": "Open", "build": "Open",
                      "slower_because": "PoB closed the connection while handling 'look_x'."}
    hidden_pob.dies_at = None
    assert common._safe(_ask, build="")["by"] == "hidden" and len(hidden_pob.workers) == 2


def test_when_the_hidden_pob_stops_a_saved_build_gets_the_reason(hidden_pob):
    _save(hidden_pob, "Other.xml")
    hidden_pob.dies_at = "look_x"
    for body in (_ask, lambda: common._look("look_x")):
        answer = common._safe(body, build="Other")
        assert "stopped while it worked on" in answer["error"] and set(answer) == {"error"}
    assert "look_x" not in hidden_pob.on_screen


def test_the_open_build_may_not_change_while_pob_on_screen_does_the_work(hidden_pob):
    hidden_pob.no_start = "no start"

    def body():
        hidden_pob.name, hidden_pob.file = "Another", str(hidden_pob.folder / "Another.xml")
        return {"xml": common._open_xml()}

    assert 'the open build is "Another"' in common._safe(body, build="")["error"]


def test_a_worker_that_ended_while_idle_is_started_again(hidden_pob):
    common._safe(_ask, build="")
    hidden_pob.workers[0].close()
    assert common._safe(_ask, build="") == {"by": "hidden", "about": "Open", "build": "Open"}
    assert len(hidden_pob.workers) == 2


def test_something_only_pob_on_screen_can_do(hidden_pob):
    def refuse(_params):
        from pob2_mcp.live import BridgeCommandError
        if len(hidden_pob.on_screen) == 3:  # the copy, the version and the options: this is the hidden one
            raise BridgeCommandError("x: a pob2-mcp worker writes no files")
        return {}

    hidden_pob.answers["look_x"] = refuse
    answer = common._safe(_ask, build="")
    assert answer["by"] == "screen" and "writes no files" in answer["slower_because"]


def test_another_version_or_other_options_start_a_new_worker(hidden_pob):
    common._safe(_ask, build="")
    hidden_pob.version = "0.29.0"
    common._safe(_ask, build="")
    hidden_pob.options = "main.defaultGemQuality = 20"
    assert common._safe(_ask, build="")["by"] == "hidden"
    assert len(hidden_pob.workers) == 3 and [w._sock is None for w in hidden_pob.workers] == [True, True, False]


def test_an_installed_pob_of_another_version_is_not_used(hidden_pob):
    _save(hidden_pob, "Other.xml")
    hidden_pob.worker_version = "0.29.0"
    answer = common._safe(_ask, build="")
    assert answer["by"] == "screen" and "not the version that is running" in answer["slower_because"]
    assert "not the version that is running" in common._safe(_ask, build="Other")["error"]
    assert len(hidden_pob.workers) == 1 and hidden_pob.workers[0]._sock is None  # not tried again at once


def test_too_little_memory_is_a_reason(hidden_pob, monkeypatch):
    monkeypatch.setattr(engine, "worker_count", lambda: 0)
    assert "free memory" in common._safe(_ask, build="")["slower_because"]


def test_a_missing_or_broken_build_says_so(hidden_pob):
    _save(hidden_pob, "Broken.xml", "broken")
    assert 'there is no build "Nope"' in common._safe(_ask, build="Nope")["error"]
    assert 'cannot load "Broken.xml"' in common._safe(_ask, build="Broken")["error"]
    for path in ("../x", "C:/Windows/x"):
        assert "must stay inside" in common._safe(_ask, build=path)["error"]
    hidden_pob.xml = "<PathOfBuilding2>broken</PathOfBuilding2>"
    assert common._safe(_ask, build="")["slower_because"] == "PoB cannot load this build"


def test_it_can_be_switched_off(hidden_pob, monkeypatch):
    monkeypatch.setenv("POB2_MCP_WORKERS", "0")
    assert common._safe(_ask, build="") == {"by": "screen", "about": "Open"}  # exactly as without `build`
    assert hidden_pob.on_screen == ["look_x"]
    assert "switched off" in common._safe(_ask, build="Other")["error"]
    assert hidden_pob.workers == []


def test_status_and_closing_after_idle_time(hidden_pob, monkeypatch):
    off = {"running": False, "build": None, "memory_mb": None, "idle_seconds": None}
    assert background.status() == off
    monkeypatch.setattr(background, "IDLE_SECONDS", 0.3)
    seen = common._safe(lambda: {"status": background.status()}, build="")["status"]
    assert seen["running"] and seen["idle_seconds"] == 0 and seen["build"] == "Open"
    assert background.status() == {"running": True, "build": "Open", "memory_mb": 321, "idle_seconds": 0}
    deadline = time.monotonic() + 5
    while background.status()["running"] and time.monotonic() < deadline:
        time.sleep(0.05)
    assert background.status() == off and hidden_pob.workers[0]._sock is None


def test_outside_there_is_no_hidden_bridge():
    assert background.current() is None
    with pytest.raises(background.HiddenPoBError):
        background.bridge()


needs_pob = pytest.mark.skipif(sys.platform != "win32" or not (control.pob_dir() / "Launch.lua").is_file(),
                               reason="PoB is not installed")

_SERVER = """
import sys
from pob2_mcp import background, control, engine
worker = engine.Worker(control.pob_dir())
worker.wait_ready(60)
version = worker.eval(engine._VERSION)
worker.close()
background._process = background._start(version, "return 1")
background._used = background.time.monotonic()
pid = background._process.worker.eval('local f = require("ffi") f.cdef("unsigned long GetCurrentProcessId(void);") '
                                      'return tonumber(f.C.GetCurrentProcessId())')
print(int(pid), background.status()["memory_mb"], flush=True)
if sys.argv[1] == "wait":
    sys.stdin.read()
"""


@needs_pob
@pytest.mark.parametrize("end", ["exit", "killed"])
def test_a_real_worker_ends_with_the_server(end):
    import ctypes

    server = subprocess.Popen([sys.executable, "-c", _SERVER, "wait" if end == "killed" else "exit"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "POB2_MCP_WORKERS": "1",
                                   "PYTHONPATH": str(Path(background.__file__).parents[1])})
    try:
        pid, memory = server.stdout.readline().split()
        assert 50 < int(memory) < 5000
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x00100000, False, int(pid)))  # SYNCHRONIZE
        if end == "killed":
            server.kill()
        if handle:  # else it is gone already
            assert kernel.WaitForSingleObject(handle, 15000) == 0
            kernel.CloseHandle(handle)
    finally:
        server.kill()
        server.communicate()


@needs_pob
def test_a_real_worker_of_another_version_is_refused(monkeypatch):
    monkeypatch.setenv("POB2_MCP_WORKERS", "1")
    with pytest.raises(LiveError, match="not the version"):
        background._start("no such version", "return 1")
