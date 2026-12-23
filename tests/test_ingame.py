"""In-game results: the store, the verdicts, and the tools (no PoB needed)."""

from __future__ import annotations

import pytest

from pob2_mcp import ingame
from pob2_mcp.api import Build
from pob2_mcp.tools import common, ingame as tools


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(ingame, "INGAME_DIR", tmp_path / "ingame")
    return tmp_path / "ingame"


def _record(less=False, **options):
    return {"test": "t", "stat": "CombinedDPS", "skill": "", "less_is_better": less, "note": "",
            "options": {k: {"in_game": g, "pob": p, "at": 1} for k, (g, p) in options.items()}}


@pytest.mark.parametrize("options, less, verdict, game, pob", [
    ({"a": (500, 1000), "b": (450, 1100)}, False, "disagree", ["a"], ["b"]),
    ({"a": (500, 1000), "b": (550, 1100)}, False, "agree", ["b"], ["b"]),
    ({"a": (500, 1000), "b": (450, 1100)}, True, "disagree", ["b"], ["a"]),
    ({"a": (500, 1000), "b": (450, 1000)}, False, "pob_sees_no_difference", ["a"], ["a", "b"]),
    ({"a": (500, 1000), "b": (499, 1100)}, False, "no_difference_in_game", ["a", "b"], ["b"]),
    ({"a": (500, 1000), "b": (499, 900), "c": (300, 800)}, False, "agree", ["a", "b"], ["a"]),
])
def test_verdicts(options, less, verdict, game, pob):
    out = ingame.compare(_record(less, **options))
    assert (out["verdict"], out["best_in_game"], out["best_in_pob"]) == (verdict, game, pob)


def test_disagreement_shows_both_changes():
    out = ingame.compare(_record(x=(1000, 2000), y=(950, 2200)))
    assert out["options"][1]["in_game_percent"] == -5
    assert out["options"][1]["pob_percent"] == 10
    assert "+10% in PoB, -5% in game" in out["summary"]


def test_one_option_or_a_missing_pob_number_is_not_compared():
    assert ingame.compare(_record(a=(500, 1000)))["verdict"] == "not_enough"
    assert ingame.compare(_record(a=(500, 1000), b=(400, None)))["verdict"] == "not_enough"
    assert ingame.compare(_record(a=(0, 0), b=(5, 5)))["options"][1]["in_game_percent"] is None


class FakeBridge:
    xml = ""

    def __init__(self, *_args, **_kwargs):
        self.open_name = "my carry"

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def read(self, expect=None):
        if expect and expect != self.open_name:
            raise ValueError(f"{expect} is not open")
        return self.xml

    def request(self, command, **_params):
        assert command == "party_export"
        return {"sections": [{"name": "Aura", "text": "aura text"}, {"name": "Other", "text": "x"}]}


@pytest.fixture
def pob(monkeypatch, minimal_xml):
    """A stand-in PoB whose number is 1000 times the build's level (times `scale`)."""
    state = {"scale": 1000, "calculated": []}

    def calc(xml, fields=None, skills=False):
        state["calculated"].append(xml)
        value = Build.loads(xml).meta.level * state["scale"]
        groups = [{"group": 1, "skill": "Ice Shot", "enabled": True, "main": True, "stats": {"CombinedDPS": value}},
                  {"group": 2, "skill": "Frost Bomb", "enabled": True, "main": False, "stats": {"CombinedDPS": 7}}]
        return {"stats": {"CombinedDPS": value}, **({"skills": groups} if skills else {})}

    FakeBridge.xml = minimal_xml
    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "_calc", calc)
    monkeypatch.setattr(common, "_library_file", lambda path: minimal_xml)
    monkeypatch.setattr(tools, "_pob_version", lambda: "0.27.0")
    return state


OPTIONS = {"old": {"in_game": 514000}, "new": {"in_game": 495000, "changes": [{"type": "level", "value": 95}]}}


def test_record_measures_stores_and_flags(pob):
    out = tools.record_ingame("Sceptre rune", OPTIONS, note="hideout")
    assert "error" not in out, out
    assert out["verdict"] == "disagree"
    assert [(r["in_game"], r["pob"], r["build"]) for r in out["options"]] == \
        [(514000, 90000, "my carry"), (495000, 95000, "my carry")]
    listed = tools.ingame_results()
    assert listed["disagreements"] == ["Sceptre rune"]
    assert listed["tests"][0]["note"] == "hideout"
    assert "xml" not in str(listed)
    assert tools.ingame_results("sceptre  RUNE")["recorded"] == 1


def test_adding_and_replacing_options(pob):
    tools.record_ingame("rune", {"old": OPTIONS["old"]})
    assert tools.record_ingame("rune", {"new": OPTIONS["new"]})["verdict"] == "disagree"
    again = tools.record_ingame("rune", {"old": {"in_game": 400000}})
    assert again["replaced"] == {"old": 514000}
    assert again["percent_against"] == "old" and again["verdict"] == "agree"
    assert "already compares by stat" in tools.record_ingame("rune", OPTIONS, stat="Life")["error"]


def test_nothing_is_recorded_when_an_option_fails(pob, store):
    for options in ({}, {"a": {"in_game": "514k"}}, {"a": {"value": 5}}, {"a": {"in_game": 5, "changes": [{"type": "x"}]}},
                    {**OPTIONS, "c": {"in_game": 5, "changes": [{"type": "level"}]}}):
        assert "error" in tools.record_ingame("rune", options)
    assert "no stat" in tools.record_ingame("rune", OPTIONS, stat="Nope")["error"]
    assert "not open" in tools.record_ingame("rune", OPTIONS, expected_build="other")["error"]
    assert not store.exists()


def test_a_named_skill(pob):
    out = tools.record_ingame("bomb", {"a": {"in_game": 5}}, skill="frost bomb")
    assert out["options"][0]["pob"] == 7 and out["skill"] == "frost bomb"
    assert "the build has: Frost Bomb, Ice Shot" in tools.record_ingame("x", {"a": {"in_game": 5}}, skill="Arc")["error"]


def test_support_goes_into_the_party_tab(pob):
    out = tools.record_ingame("support", {"a": {"in_game": 5, "build": "carry", "support": "sup"}})
    assert out["options"][0]["support"] == "sup" and out["options"][0]["build"] == "carry"
    assert "aura text" in pob["calculated"][-1]


def test_recalculate_replaces_pob_numbers_only(pob):
    tools.record_ingame("rune", OPTIONS)
    pob["scale"] = 2000
    row = tools.ingame_results("rune", recalculate=True)["tests"][0]["options"][0]
    assert (row["in_game"], row["pob"], row["pob_before"]) == (514000, 180000, 90000)
    assert tools.ingame_results("rune")["tests"][0]["options"][0]["pob"] == 180000


def test_recalculate_keeps_the_old_number_when_pob_cannot(pob, monkeypatch):
    tools.record_ingame("rune", OPTIONS)

    def fail(*_args, **_kwargs):
        raise common.PoBCalcError("bad build")

    monkeypatch.setattr(common, "_calc", fail)
    row = tools.ingame_results("rune", recalculate=True)["tests"][0]["options"][0]
    assert row["pob"] == 90000 and "bad build" in row["pob_error"]


def test_delete_needs_confirmation(pob, store):
    tools.record_ingame("rune", OPTIONS)
    assert "confirm=true" in tools.delete_ingame("rune")["error"]
    assert tools.delete_ingame("rune", "new", confirm=True)["left"] == ["old"]
    tools.delete_ingame("rune", confirm=True)
    assert not list(store.iterdir())
    assert "nothing yet" in tools.ingame_results("rune")["error"]
