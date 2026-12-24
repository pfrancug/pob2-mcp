"""The lookups, party ranking, in-game results and remembered builds with the hidden PoB (no PoB needed)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pob2_mcp import background, control, ingame, pob_versions
from pob2_mcp.live import NoBuildOpenError
from pob2_mcp.tools import common, game_data, ingame as ingame_tools, party, versions


@pytest.fixture
def pob(hidden_pob, minimal_xml, tmp_path, monkeypatch):
    hidden_pob.xml = minimal_xml
    for name in ("Open.xml", "Carry.xml", "Support.xml"):
        (tmp_path / name).write_text(minimal_xml, encoding="utf-8")
    monkeypatch.setattr(control, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ingame, "INGAME_DIR", tmp_path / "state" / "ingame")
    return hidden_pob


def no_open_build(monkeypatch):
    request = common.LiveBridge.request

    def closed(self, command, **params):
        if command == "read":
            raise NoBuildOpenError("no build is open in PoB")
        return request(self, command, **params)

    monkeypatch.setattr(common.LiveBridge, "request", closed)


# -- lookups -----------------------------------------------------------------------------
@pytest.mark.parametrize("call", [lambda **k: game_data.find_passives("life", **k),
                                  lambda **k: game_data.passive_path("Chaos", **k),
                                  lambda **k: game_data.find_routes("Chaos", **k)])
def test_passive_reads_stay_on_screen_unless_the_build_is_saved(pob, call):
    for build in ("", "open"):
        assert call(build=build)["by"] == "screen"
    assert not pob.workers
    answer = call(build="Carry")
    assert (answer["by"], answer["about"], answer["build"]) == ("hidden", "Carry", "Carry.xml")


def test_game_data_is_asked_of_pob_on_screen(pob):
    for answer in (game_data.find_gems("spark"), game_data.gem_info("Spark"), game_data.find_uniques("x"),
                   game_data.find_boss_skills()):
        assert answer["by"] == "screen"
    assert not pob.workers


# -- party -------------------------------------------------------------------------------
class WhatIf:
    def __init__(self, xml, fields=None, bridge=None, config=None):
        self.id, self.base = "wi1", {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None


@pytest.fixture
def party_pob(pob, monkeypatch):
    monkeypatch.setattr(common, "WhatIf", WhatIf)
    pob.answers["party_export"] = {"sections": [{"name": "EnemyConditions", "text": "Condition:Maimed"}],
                                   "flags": {"warnings": [], "same_family": []}}
    pob.answers["wi_party"] = {"stats": {"CombinedDPS": 100}, "curses": [], "curse_limit": 1}
    return pob


@pytest.mark.parametrize("carry, name", [("open", "Open"), ("Carry", "Carry.xml")])
def test_party_ranking_runs_hidden_and_names_the_carry(party_pob, carry, name):
    answer = party.rank_party("Support", carry=carry, leave_out=True)
    assert (answer["build"], answer["carry"], answer["support"]) == (name, carry, "Support")
    assert "slower_because" not in answer
    assert {"party_export", "wi_party"} <= set(party_pob.in_hidden)
    assert set(party_pob.on_screen) <= {"read", "lib_list", "eval"}
    assert ("read" in party_pob.on_screen) == (carry == "open")


def test_party_ranking_of_saved_builds_needs_no_open_build(party_pob, monkeypatch):
    no_open_build(monkeypatch)
    answer = party.rank_party("Support", carry="Carry", leave_out=True)
    assert answer["build"] == "Carry.xml" and "wi_party" in party_pob.in_hidden
    assert "wi_party" not in party_pob.on_screen


def test_party_ranking_goes_on_screen_when_no_hidden_pob_starts(party_pob):
    party_pob.no_start = "not enough memory"
    answer = party.rank_party("Support", carry="Carry", leave_out=True)
    assert "not enough memory" in answer["slower_because"]
    assert "wi_party" in party_pob.on_screen


# -- in-game results ---------------------------------------------------------------------
@pytest.fixture
def calculated(pob, monkeypatch):
    """Where each calculation ran."""
    where = []

    def calc(xml, fields=None, skills=False):
        hidden = background.current()
        where.append("hidden" if hidden else "screen")
        if hidden:
            hidden.request("calc")
        return {"stats": {fields[0]: 100.0}}

    monkeypatch.setattr(common, "_calc", calc)
    monkeypatch.setattr(ingame_tools, "_pob_version", lambda: "0.28.1")
    return where


def test_ingame_numbers_are_calculated_hidden(pob, calculated):
    answer = ingame_tools.record_ingame("rune", {"now": {"in_game": 1}, "saved": {"in_game": 2, "build": "Carry"}})
    assert "error" not in answer and "build" not in answer
    assert calculated == ["hidden", "hidden"]
    assert ingame_tools.ingame_results("rune", recalculate=True)["recorded"] == 1
    assert calculated == ["hidden"] * 4


def test_ingame_is_stored_once_when_the_hidden_pob_stops(pob, calculated, monkeypatch):
    stored = []
    store = ingame.store
    monkeypatch.setattr(ingame, "store", lambda *a, **k: stored.append(1) or store(*a, **k))
    pob.dies_at = "calc"
    answer = ingame_tools.record_ingame("rune", {"now": {"in_game": 1}})
    assert "closed the connection" in answer["slower_because"] and stored == [1]
    assert calculated[-1] == "screen"


def test_ingame_without_an_open_build(pob, calculated, monkeypatch):
    no_open_build(monkeypatch)
    ingame_tools.record_ingame("rune", {"saved": {"in_game": 2, "build": "Carry"}})
    assert calculated == ["hidden"]
    answer = ingame_tools.ingame_results("rune", recalculate=True)
    assert calculated[-1] == "screen" and "no build is open" in answer["slower_because"]


# -- remembered builds -------------------------------------------------------------------
def test_builds_are_remembered_from_the_hidden_pob(pob, monkeypatch):
    where, stored = [], []

    def calculate(xml, bridge=None):
        where.append(type(bridge).__name__)
        bridge.request("calc")
        return SimpleNamespace(output={}, groups=[])

    monkeypatch.setattr(common, "calculate", calculate)
    monkeypatch.setattr(common, "_skills", lambda result: [])
    monkeypatch.setattr(pob_versions, "keep", lambda: "0.28.1")
    monkeypatch.setattr(pob_versions, "store_build", lambda version, name, record: stored.append(name))
    pob.answers["lib_list"] = {}
    answer = versions.remember_builds(paths=["Carry", "Support"])
    assert answer["stored"] == stored == ["Carry.xml", "Support.xml"]
    assert where == ["HiddenBridge"] * 2 and "build" not in answer


def test_in_hidden_starts_with_another_build_when_one_does_not_load(hidden_pob, minimal_xml):
    from pob2_mcp.tools import party as party_tools

    hidden_pob.answers["info"] = {"open": False}
    (hidden_pob.folder / "Bad.xml").write_text("<broken/>", encoding="utf-8")
    (hidden_pob.folder / "Good.xml").write_text(minimal_xml, encoding="utf-8")
    ran = []
    answer = party_tools.in_hidden(lambda: ran.append(1) or {"x": 1}, "Bad", "Good")
    assert ran == [1] and answer["x"] == 1 and "slower_because" not in answer
    answer = party_tools.in_hidden(lambda: {"x": 2}, "Bad")
    assert answer["x"] == 2 and "cannot load" in answer["slower_because"]
