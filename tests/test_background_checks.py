"""The checks tools in the hidden PoB: which PoB they ask, about which build, and that
``analyze_build``, which runs tools of other modules, does all of it in one place. With stand-ins
for both PoBs (``hidden_pob`` in conftest.py), and once with a real worker where PoB is installed."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

from pob2_mcp import control, engine
from pob2_mcp.tools import checks, common
from pob2_mcp.tools import rankings as rankings_tools, solve as solve_tools

BUILDS = Path(__file__).parent / "live" / "builds"
TOOLS = [checks.build_warnings, checks.explain_stat, checks.evaluate_scenarios, checks.audit_config,
         checks.analyze_build]
#: what taking the copy of the open build asks PoB on screen: the build, its version, its options
SNAPSHOT = ["read", "eval", "eval"]
STATS = {"CombinedDPS": 100.0, "TotalEHP": 1000.0, "FireResist": 70.0, "Life": 500.0}
RealWorker = engine.Worker


@pytest.fixture
def pob(hidden_pob):
    """Both PoBs know enough to answer every part of analyze_build for a made-up build."""
    hidden_pob.xml = (BUILDS / "bow.xml").read_text(encoding="utf-8")

    def trials(key):
        return lambda params: {"full_base": STATS, "results": [
            {"ok": True, "out": {**STATS, "TotalEHP": 990.0 - i}} for i, _ in enumerate(params[key])]}

    hidden_pob.answers.update({
        "look_warnings": {"warnings": ["a line"], "resists": [{"type": "Fire", "value": 70, "missing": 5}]},
        "look_breakdown": {"rows": [{"label": "Life"}], "exact": True, "skill": "Bow Shot", "group": 1},
        "look_config": lambda params: {"total": 0, "options": [
            {"var": var, "type": "list", "label": var, "options": [
                {"value": v, "label": v} for v in ("None", "Boss", "Pinnacle", "Uber")]}
            for var in params.get("vars") or []]},
        "calc": {"output": {**STATS, "FireMaximumHitTaken": 900.0, "ChaosMaximumHitTaken": None}},
        "party_export": {"sections": []},
        "look_passives": {"passives": [{"id": 7, "name": "Some Notable", "type": "Notable", "allocated": True}],
                          "total": 1},
        "wi_open": {"session": "1", "base": STATS, "trial_keys": ["config", "gem_quality"]},
        "wi_eval": trials("trials"),
        "wi_check": trials("changes"),
    })
    return hidden_pob


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.__name__)
def test_build_is_the_last_parameter_and_empty_by_default(tool):
    last = list(inspect.signature(tool).parameters.values())[-1]
    assert (last.name, last.default) == ("build", "")
    assert "build: a path in PoB's build folder to work on instead of the open build" in tool.__doc__


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.__name__)
def test_each_tool_works_in_the_hidden_pob_on_the_open_or_a_saved_build(pob, tool):
    answer = tool()
    assert "error" not in answer and "slower_because" not in answer
    assert answer["build"] == "Open" and pob.on_screen == SNAPSHOT

    (pob.folder / "Folder").mkdir()
    (pob.folder / "Folder" / "Other.xml").write_text(pob.xml, encoding="utf-8")
    pob.on_screen.clear()
    answer = tool(build="Folder/Other")
    assert "error" not in answer and answer["build"] == "Folder/Other.xml"
    assert pob.on_screen == ["lib_list", "eval", "eval"]
    assert pob.workers[0].loaded == ["Open", "Other"]


def test_warnings_with_a_config_are_calculated_in_the_hidden_pob(pob):
    answer = checks.build_warnings(config={"enemyIsBoss": "Boss"})
    assert answer["measured_with"] == {"enemyIsBoss": "Boss"} and answer["resists"][0]["value"] == 70
    assert pob.on_screen == SNAPSHOT and "calc" in pob.in_hidden


def test_analyze_build_asks_pob_on_screen_only_for_the_copy(pob):
    answer = checks.analyze_build(top=1, config={"enemyIsBoss": "Boss"}, expected_build="Open")
    assert "error" not in answer and "could_not_answer" not in answer
    assert answer["weakest_items"] and answer["wasted_passives"] and set(answer["scenarios"]) == set(checks.SCENARIOS)
    assert answer["weakest_damage_type"] == {
        "weakest": ["Fire"], "largest_hit_survived": {"Fire": 900.0, "Chaos": None}}  # null: no limit
    assert pob.on_screen == SNAPSHOT
    assert pob.in_hidden.count("worker_load") == 1
    assert {"look_warnings", "look_passives", "wi_eval", "wi_check", "party_export"} <= set(pob.in_hidden)


@pytest.mark.parametrize("inner", [None, ""], ids=["part as it was", "part with build"])
@pytest.mark.parametrize("build", ["", "Other"])
def test_the_parts_stay_on_the_build_of_the_report(pob, monkeypatch, inner, build):
    (pob.folder / "Other.xml").write_text(pob.xml, encoding="utf-8")
    seen = []

    def part(answer):
        def run():
            seen.append(tuple(common._request("look_x")[k] for k in ("by", "about")))
            return dict(answer)
        return lambda **_params: common._safe(run, build=inner)

    monkeypatch.setattr(checks, "build_warnings", part({}))
    monkeypatch.setattr(solve_tools, "fix_gaps", part({}))
    monkeypatch.setattr(rankings_tools, "rank_items", part({"results": []}))
    monkeypatch.setattr(rankings_tools, "rank_allocated", part({"results": []}))
    monkeypatch.setattr(checks, "evaluate_scenarios", part({"scenarios": {}}))
    monkeypatch.setattr(checks, "_advice_hits", lambda config: part({"weakest": ["Fire"]})())
    answer = checks.analyze_build(build=build)
    assert "could_not_answer" not in answer
    assert seen == [("hidden", build or "Open")] * 6
    assert pob.in_hidden.count("worker_load") == 1 and "look_x" not in pob.on_screen


def test_when_the_hidden_pob_stops_the_whole_report_is_made_on_screen(pob):
    pob.dies_at = "party_export"  # late: the warnings and the gaps are done by then
    answer = checks.analyze_build(top=1)
    assert "closed the connection" in answer["slower_because"] and "could_not_answer" not in answer
    assert answer["build"] == "Open" and answer["scenarios"]
    # nothing in the answer comes from the hidden PoB: every part was asked again
    assert {"look_warnings", "look_passives", "wi_eval", "wi_check", "party_export"} <= set(pob.on_screen)


def test_when_the_hidden_pob_stops_a_saved_build_gets_no_half_report(pob):
    (pob.folder / "Other.xml").write_text(pob.xml, encoding="utf-8")
    pob.dies_at = "party_export"
    answer = checks.analyze_build(top=1, build="Other")
    assert set(answer) == {"error"} and "stopped while it worked on" in answer["error"]
    assert pob.on_screen == ["lib_list", "eval", "eval"]


@pytest.mark.skipif(sys.platform != "win32" or not (control.pob_dir() / "Launch.lua").is_file(),
                    reason="PoB is not installed")
def test_analyze_build_with_a_real_worker(hidden_pob, monkeypatch):
    asked = []

    class Worker(RealWorker):
        def request(self, command, **params):
            asked.append(command)
            return super().request(command, **params)

        def eval(self, code, **params):  # the stand-in on screen has no version of its own
            return hidden_pob.version if code == engine._VERSION else super().eval(code, **params)

    monkeypatch.setattr(engine, "Worker", Worker)
    monkeypatch.setattr(checks, "_PARTY_EXTRA", 0)  # fewer full calculations
    hidden_pob.options = "return 1"
    hidden_pob.xml = (BUILDS / "bow.xml").read_text(encoding="utf-8")
    answer = checks.analyze_build(top=1)
    assert "error" not in answer and "could_not_answer" not in answer and "slower_because" not in answer
    assert answer["scenarios"]["mapping"]["TotalEHP"] > 0 and answer["weakest_items"] and answer["wasted_passives"]
    assert hidden_pob.on_screen == SNAPSHOT
    assert asked.count("worker_load") == 1 and "wi_eval" in asked
