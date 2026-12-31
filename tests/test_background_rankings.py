"""The ``rank_*`` tools in the hidden PoB: every one works there by default, on the open build or a
saved one, and closes its what-if session (stand-ins: ``hidden_pob`` in conftest.py)."""

from __future__ import annotations

import inspect

import re

import pytest

from pob2_mcp import live_validate
from pob2_mcp.tools import common, rankings

#: what PoB on screen may be asked: the snapshot, its version and options, its build folder
SNAPSHOT = {"read", "eval", "lib_list"}

TOOLS = {
    "rank_passives": {},
    "rank_supports": {"group": 1},
    "rank_anoints": {},
    "rank_runes": {"slot": "Helmet"},
    "rank_items": {},
    "rank_item_mods": {"slot": "Helmet"},
    "rank_allocated": {},
    "rank_spirit": {},
    "stat_sensitivity": {"metrics": ["CombinedDPS"]},
}


def _numbers(trials):
    out = {"CombinedDPS": 100.0, "SpiritUnreserved": 100.0}
    return {"results": [{"ok": True, "out": {"CombinedDPS": 110.0 + i, "SpiritUnreserved": 70.0}}
                        for i in range(len(trials))], "full_base": out}


@pytest.fixture
def pob(hidden_pob, fixtures_dir, monkeypatch):
    xml = (fixtures_dir / "full-featured.xml").read_text(encoding="utf-8")
    # the helmet as PoB itself writes an item, so it has modifier lines to leave off
    helmet = "Rarity: RARE\nDoom Casque\nIron Hat\nImplicits: 0\n+45 to maximum Life"
    hidden_pob.xml = re.sub(r'(<Item id="1">).*?(</Item>)', lambda m: m[1] + helmet + m[2], xml, flags=re.S)
    monkeypatch.setattr(live_validate, "gem_catalogue",
                        lambda bridge: [{"name": "Herald of Test", "gem_id": "herald"}])
    passives = [{"id": 1, "name": "Near", "type": "Notable", "points_needed": 1},
                {"id": 2, "name": "Taken", "type": "Notable", "allocated": True}]
    hidden_pob.answers.update({
        "look_passives": {"passives": passives},
        "look_path": lambda p: {"paths": [{"path": [{"id": int(n)}]} for n in p["nodes"]]},
        "look_gems": {"gems": [{"name": "Herald of Test", "reserves": True}]},
        "look_anoints": {"item": {"name": "Amulet", "anointable": True}, "has_list": True,
                         "candidates": [{"id": 3, "name": "Anointed"}]},
        "look_runes": {"item": "Helmet", "sockets": ["None"], "socket": 1,
                       "runes": [{"rune": "Rune", "text": "Item text"}]},
        "wi_open": {"session": "1", "base": {"CombinedDPS": 100.0, "SpiritUnreserved": 100.0}},
        "wi_eval": lambda p: _numbers(p["trials"]),
        "wi_check": lambda p: _numbers(p["changes"]),
    })
    return hidden_pob


def _call(name, **extra):
    return getattr(rankings, name)(**TOOLS[name], **extra)


@pytest.mark.parametrize("name", TOOLS)
def test_the_tool_has_build_last_and_says_so(name):
    function = getattr(rankings, name)
    last = list(inspect.signature(function).parameters.values())[-1]
    assert (last.name, last.default) == ("build", "")
    assert "build: a path in PoB's build folder" in function.__doc__


@pytest.mark.parametrize("name", TOOLS)
def test_the_tool_works_in_the_hidden_pob_on_a_copy_of_the_open_build(pob, name):
    answer = _call(name)
    assert "error" not in answer and "slower_because" not in answer, answer
    assert answer["build"] == "Open"
    assert set(pob.on_screen) <= SNAPSHOT
    assert pob.in_hidden.count("wi_open") == pob.in_hidden.count("wi_close") >= 1


@pytest.mark.parametrize("name", TOOLS)
def test_the_tool_works_on_a_saved_build(pob, name):
    (pob.folder / "Saved.xml").write_text(pob.xml, encoding="utf-8")
    pob.xml = "<PathOfBuilding2>open</PathOfBuilding2>"
    answer = _call(name, build="Saved")
    assert "error" not in answer, answer
    assert answer["build"] == "Saved.xml"
    assert "read" not in pob.on_screen and set(pob.on_screen) <= SNAPSHOT
    assert pob.workers[0].loaded == ["Saved"]


@pytest.mark.parametrize("name", TOOLS)
def test_when_the_hidden_pob_stops_pob_on_screen_does_the_work(pob, name):
    pob.dies_at = "wi_eval"
    answer = _call(name)
    assert "error" not in answer and answer["slower_because"], answer
    assert answer["build"] == "Open"
    assert "wi_eval" in pob.on_screen and "wi_close" in pob.on_screen


@pytest.mark.parametrize("name", ["rank_items", "rank_allocated"])
def test_inside_another_tool_an_empty_build_stays_on_its_build(pob, name):
    """As analyze_build calls them."""
    (pob.folder / "Saved.xml").write_text(pob.xml, encoding="utf-8")
    inner = {}

    def outer():
        inner.update(_call(name))
        return {}

    assert common._safe(outer, build="Saved")["build"] == "Saved.xml"
    assert "error" not in inner, inner
    assert pob.workers[0].loaded == ["Saved"] and "read" not in pob.on_screen


def test_expected_build_is_only_for_the_open_build(pob):
    assert "expected_build" in rankings.rank_items(expected_build="Open", build="Saved")["error"]
    assert "not \"Else\"" in rankings.rank_items(expected_build="Else")["error"]
    assert rankings.rank_items(expected_build="Open")["build"] == "Open"
