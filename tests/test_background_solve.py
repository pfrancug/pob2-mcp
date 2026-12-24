"""``solve_for`` and ``fix_gaps`` in the hidden PoB: where their requests go, and which build
they are about. The stand-ins for both PoBs are ``hidden_pob`` in conftest.py."""

from __future__ import annotations

import re

import pytest

from pob2_mcp.tools import common, solve

SOLVE = ("Life", 150, "+# to maximum Life")


def _amount(change):
    return sum(int(re.search(r"\d+", line).group()) for line in change.get("mods", []))


def _stats(change):
    life = 100 + _amount(change)
    return {"Life": life, "FireResist": min(75, 60 + _amount(change)),
            "MissingFireResist": max(0, 15 - _amount(change))}


@pytest.fixture
def sessions(hidden_pob, monkeypatch):
    """A what-if session that asks the PoB behind the bridge it was given. `opened` has the XML
    of every session, `open` how many are not closed yet."""
    seen = {"opened": [], "open": 0}

    class FakeWhatIf:
        def __init__(self, xml, fields=None, bridge=None, config=None, **_kwargs):
            self.xml, self.bridge, self.full_dps = xml, bridge, False

        def __enter__(self):
            self.bridge.request("wi_open")
            seen["opened"].append(self.xml)
            seen["open"] += 1
            self.base = _stats({})
            return self

        def __exit__(self, *_exc):
            seen["open"] -= 1
            return False

        def eval(self, changes, **_kwargs):
            self.bridge.request("wi_eval")
            return [{"ok": True, "out": _stats(c)} for c in changes]

        def check(self, changes):
            self.bridge.request("wi_check")
            return _stats({}), [{"ok": True, "out": _stats(c)} for c in changes]

    monkeypatch.setattr(common, "WhatIf", FakeWhatIf)
    return seen


def _calls():
    return [lambda **kw: solve.solve_for(*SOLVE, **kw),
            lambda **kw: solve.fix_gaps(gaps=["fire"], max_path_cost=0, **kw)]


@pytest.mark.parametrize("call", _calls(), ids=["solve_for", "fix_gaps"])
def test_the_open_build_is_worked_on_in_the_hidden_pob(hidden_pob, sessions, call):
    answer = call()
    assert "error" not in answer and "slower_because" not in answer, answer
    assert answer["build"] == "Open"
    assert "wi_eval" in hidden_pob.in_hidden and "wi_check" in hidden_pob.in_hidden
    assert not [c for c in hidden_pob.on_screen if c.startswith(("wi_", "look_"))]
    assert sessions == {"opened": [hidden_pob.xml], "open": 0}


@pytest.mark.parametrize("call", _calls(), ids=["solve_for", "fix_gaps"])
def test_a_saved_build_is_read_from_the_build_folder(hidden_pob, sessions, call):
    xml = "<PathOfBuilding2>saved</PathOfBuilding2>"
    (hidden_pob.folder / "Other.xml").write_text(xml, encoding="utf-8")
    answer = call(build="Other")
    assert "error" not in answer, answer
    assert answer["build"] == "Other.xml"
    assert sessions == {"opened": [xml], "open": 0}
    assert "read" not in hidden_pob.on_screen
    assert "expected_build" in call(build="Other", expected_build="Open")["error"]


@pytest.mark.parametrize("call", _calls(), ids=["solve_for", "fix_gaps"])
def test_another_open_build_than_the_expected_one_is_refused(hidden_pob, sessions, call):
    assert "Something else" in call(expected_build="Something else")["error"]
    assert sessions["opened"] == []


@pytest.mark.parametrize("command", ["wi_open", "wi_eval", "wi_check"])
@pytest.mark.parametrize("call", _calls(), ids=["solve_for", "fix_gaps"])
def test_pob_on_screen_takes_over_when_the_hidden_one_stops(hidden_pob, sessions, call, command):
    hidden_pob.dies_at = command
    answer = call()
    assert "error" not in answer and answer["slower_because"], answer
    assert command in hidden_pob.on_screen
    assert sessions["open"] == 0


@pytest.mark.parametrize("call", _calls(), ids=["solve_for", "fix_gaps"])
def test_an_empty_build_stays_on_the_outer_tools_build(hidden_pob, sessions, call):
    """As analyze_build calls fix_gaps."""
    xml = "<PathOfBuilding2>saved</PathOfBuilding2>"
    (hidden_pob.folder / "Other.xml").write_text(xml, encoding="utf-8")
    answer = common._safe(lambda: {"inner": call()}, build="Other")
    assert answer["build"] == "Other.xml" and "error" not in answer["inner"], answer
    assert sessions == {"opened": [xml], "open": 0}
    assert len(hidden_pob.workers) == 1 and hidden_pob.workers[0].loaded == ["Other"]
