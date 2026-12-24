"""The compare tools work in the hidden PoB, on the open build or a saved one, and two saved
builds are compared without reading the open one. With the stand-ins of ``hidden_pob``."""

from __future__ import annotations

import pytest

from conftest import MINIMAL_XML
from pob2_mcp.tools import compare

#: the builds differ in their level, so their XML says which one was read
OPEN = MINIMAL_XML
FIRST = MINIMAL_XML.replace('level="90"', 'level="91"')
SECOND = MINIMAL_XML.replace('level="90"', 'level="92"')


@pytest.fixture
def pob(hidden_pob):
    hidden_pob.xml = OPEN
    (hidden_pob.folder / "First.xml").write_text(FIRST, encoding="utf-8")
    (hidden_pob.folder / "Second.xml").write_text(SECOND, encoding="utf-8")

    def calc(params):
        level = int(params["xml"].split('level="')[1].split('"')[0])
        return {"output": {"Life": level * 10}}

    hidden_pob.answers["calc"] = calc
    hidden_pob.answers["wi_open"] = {"session": "1", "base": {"Life": 900}}
    hidden_pob.answers["wi_eval"] = {"results": [{"ok": True, "out": {"Life": 1000}}]}
    hidden_pob.answers["power_report"] = {"changes": []}
    return hidden_pob


def _screen_commands(pob):
    return set(pob.on_screen) - {"eval", "lib_list"}  # PoB's version and options, the folder


CALLS = {
    "compare_changes": lambda **kw: compare.compare_changes([{"type": "level", "value": 95}], **kw),
    "compare_options": lambda **kw: compare.compare_options({"x": [{"type": "level", "value": 95}]}, **kw),
    "evaluate_many": lambda **kw: compare.evaluate_many([{"mods": ["+100 to maximum Life"]}], **kw),
    "compare_power": lambda **kw: compare.compare_power("Second", **kw),
}


@pytest.mark.parametrize("name", CALLS)
def test_a_tool_works_on_the_open_build_in_the_hidden_pob(pob, name):
    answer = CALLS[name]()
    assert "error" not in answer, answer
    assert answer["build"] == "Open" and "slower_because" not in answer
    assert _screen_commands(pob) == {"read"}
    assert pob.in_hidden[0] == "worker_load"


@pytest.mark.parametrize("name", CALLS)
def test_a_tool_works_on_a_saved_build_without_reading_the_open_one(pob, name):
    answer = CALLS[name](build="First")
    assert "error" not in answer, answer
    assert answer["build"] == "First.xml"
    assert _screen_commands(pob) == set()
    assert pob.workers[0].build["xml"] == FIRST


@pytest.mark.parametrize("name", CALLS)
def test_expected_build_is_only_for_the_open_build(pob, name):
    assert "expected_build" in CALLS[name](build="First", expected_build="Open")["error"]
    assert "error" not in CALLS[name](expected_build="Open")
    assert "Another" in CALLS[name](expected_build="Another")["error"]


@pytest.mark.parametrize("tool", [compare.compare_builds, compare.diff_builds])
def test_two_saved_builds_are_compared_without_the_open_one(pob, tool):
    answer = tool("First", "Second")
    assert "error" not in answer, answer
    assert answer["build"] == "First.xml" and (answer["a"], answer["b"]) == ("First", "Second")
    assert _screen_commands(pob) == set()
    assert pob.workers[0].loaded == ["First"]
    assert "expected_build" in tool("First", "Second", expected_build="Open")["error"]


def test_the_numbers_of_two_builds_are_each_their_own(pob):
    life = compare.compare_builds("First", "Second", differences=False)["stats"]["Life"]
    assert (life["before"], life["after"]) == (910, 920)
    assert pob.in_hidden.count("calc") == 2


@pytest.mark.parametrize("tool", [compare.compare_builds, compare.diff_builds])
def test_a_side_that_is_open_takes_a_copy_of_the_open_build(pob, tool):
    answer = tool("First", expected_build="Open")
    assert "error" not in answer, answer
    assert answer["build"] == "Open" and answer["b"] == "open"
    assert _screen_commands(pob) == {"read"}


@pytest.mark.parametrize("tool", [compare.compare_builds, compare.diff_builds])
def test_two_saved_builds_with_the_hidden_pob_switched_off(pob, tool, monkeypatch):
    monkeypatch.setenv("POB2_MCP_WORKERS", "0")
    answer = tool("First", "Second")
    assert "error" not in answer and "build" not in answer, answer
    assert "read" not in pob.on_screen and not pob.workers


@pytest.mark.parametrize("tool", [compare.compare_builds, compare.diff_builds])
def test_a_missing_build_is_said(pob, tool):
    assert "no build" in tool("Nowhere", "Second")["error"]
