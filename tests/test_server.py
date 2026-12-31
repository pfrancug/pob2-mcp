"""The MCP server's tool list and argument passing (no PoB needed)."""

from __future__ import annotations

import asyncio
import re

import pytest

from pob2_mcp import server
from pob2_mcp.tools import (
    build as build_tools,
    changes as changes_tools,
    character as character_tools,
    checks as checks_tools,
    common,
    compare as compare_tools,
    evaluate as evaluate_tools,
    game_data,
    rankings as rankings_tools,
    solve as solve_tools,
)

LOOKUPS = {"find_gems", "gem_info", "find_uniques", "find_mods", "find_passives", "passive_path",
           "find_routes", "find_spectres", "spectre_info"}


def _tool_names():
    return {tool.name for tool in asyncio.run(server.mcp.list_tools())}


def test_lookup_tools_are_registered():
    assert LOOKUPS <= _tool_names()


def test_lookups_send_only_given_arguments(monkeypatch):
    sent = {}

    def fake_request(command, timeout=20.0, **params):
        sent.update(command=command, **params)
        return {"total": 0, "gems": []}

    monkeypatch.setattr(common, "_request", fake_request)
    assert game_data.find_gems("cold", limit=5) == {"total": 0, "gems": []}
    assert sent == {"command": "look_gems", "query": "cold", "in_description": False, "limit": 5}


def test_spectre_lookups_send_only_given_arguments(monkeypatch):
    sent = []

    def fake_request(command, timeout=20.0, **params):
        sent.append((command, params))
        return {"total": 0, "spectres": []}

    monkeypatch.setattr(common, "_request", fake_request)
    game_data.find_spectres("fire", category="Beast", limit=3)
    game_data.find_spectres()
    game_data.spectre_info("Lightless Abomination")
    assert sent == [
        ("look_spectres", {"query": "fire", "category": "Beast", "limit": 3}),
        ("look_spectres", {"query": "", "limit": 30}),
        ("look_spectre", {"name": "Lightless Abomination"}),
    ]


def test_bridge_unreachable_is_reported_not_raised(monkeypatch):
    from pob2_mcp.live import BridgeClosedError

    def closed(*_args, **_kwargs):
        raise BridgeClosedError("closed")

    monkeypatch.setattr(common, "_request", closed)
    assert "not reachable" in game_data.find_passives("life")["error"]


def test_config_values_are_checked_against_pob_options():
    import pytest

    tick = {"var": "conditionMoving", "type": "check"}
    assert build_tools._config_value(tick, "yes") is True
    assert build_tools._config_value(tick, False) is False
    with pytest.raises(ValueError):
        build_tools._config_value(tick, "maybe")
    boss = {"var": "enemyIsBoss", "type": "list",
            "options": [{"value": "None", "label": "No"}, {"value": "Uber", "label": "Uber Pinnacle Boss"}]}
    assert build_tools._config_value(boss, "uber pinnacle boss") == "Uber"
    assert build_tools._config_value(boss, "Uber") == "Uber"
    with pytest.raises(ValueError, match="choose one of"):
        build_tools._config_value(boss, "banana")
    assert build_tools._config_value({"var": "x", "type": "count"}, "84") == 84


def test_undo_steps_are_kept_newest_last(tmp_path, monkeypatch):
    from pob2_mcp import undo

    monkeypatch.setattr(undo, "UNDO_DIR", tmp_path / "undo")
    monkeypatch.setattr(undo, "KEEP", 3)
    assert undo.peek() is None
    for n in range(5):
        undo.push(f"<x{n}/>", file="a.xml", name="a", changes=[n])
    assert undo.count() == 3
    assert undo.peek()["xml"] == "<x4/>"
    undo.pop()
    assert undo.peek()["changes"] == [3]


def test_rate_limit_wait_reads_pobs_message(monkeypatch):
    import time

    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    assert character_tools._wait_out_rate_limit({"status": "Requests are being sent too fast, try again in 5 seconds."})
    assert slept == [6]
    assert not character_tools._wait_out_rate_limit({"status": "Character list successfully retrieved."})


def _fake_import_tab(monkeypatch, renews):
    """PoB's Import tab with a saved login that ran out; `renews`: PoB can renew it."""
    tab, asked = {"mode": "AUTHENTICATION", "logged_in": True, "busy": False, "status": "Not authenticated"}, []

    def request(command, timeout=20.0, **params):
        asked.append(command)
        if command == "char_list":
            tab.update({"mode": "SELECTCHAR", "characters": [{"name": "A"}]} if renews else {"logged_in": False})
        if command == "char_login":
            return {"logged_in": True} if tab["logged_in"] else {"logged_in": False, "started": True}
        return dict(tab)

    monkeypatch.setattr(common, "_request", request)
    return asked


def test_a_login_that_ran_out_is_renewed_or_asked_for_again(monkeypatch):
    _fake_import_tab(monkeypatch, renews=True)
    assert character_tools.list_characters()["characters"] == [{"name": "A"}]
    _fake_import_tab(monkeypatch, renews=False)
    assert "has run out" in character_tools.list_characters()["error"]
    asked = _fake_import_tab(monkeypatch, renews=False)
    assert character_tools.character_login()["started"] and asked.count("char_login") == 2
    _fake_import_tab(monkeypatch, renews=True)
    assert character_tools.character_login() == {"logged_in": True}


def test_character_tools_are_registered():
    assert {"character_login", "list_characters", "import_character"} <= _tool_names()


def test_add_to_claude_writes_desktop_config(tmp_path, monkeypatch):
    import json
    from pob2_mcp import agents

    desktop = tmp_path / "Roaming" / "Claude"
    desktop.mkdir(parents=True)
    config = desktop / "claude_desktop_config.json"
    config.write_text(json.dumps({"mcpServers": {
        "pob": {"command": "python.exe", "args": ["-m", "pob_mcp", "serve"]},
        "other": {"command": "x"}}, "keep": 1}), encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setattr(agents.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(agents, "_find_claude_cli", lambda: None)

    result = agents.add_to_claude("http://127.0.0.1:49572/mcp")

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["keep"] == 1 and "other" in data["mcpServers"]
    assert "pob" not in data["mcpServers"]
    assert data["mcpServers"]["pob2-mcp"]["args"][-1] == "serve"
    assert (desktop / "claude_desktop_config.json.pob2-mcp.bak").exists()
    assert "Claude Desktop: added" in result["message"]
    assert "Claude Code: not installed" in result["message"]


def test_evaluate_many_sends_trials_and_reports_only_changes(monkeypatch):
    seen = {}

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return "<xml/>"

    class FakeWhatIf:
        def __init__(self, xml, fields=None, bridge=None, config=None):
            seen.update(fields=fields, config=config)
            self.base = {"Life": 100.0, "TotalDPS": 10.0}
            self.baseline_gap = {"TotalDPS": [9.0, 10.0]}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def eval(self, trials, dedupe=False):
            seen.update(trials=trials, dedupe=dedupe)
            return [{"ok": True, "out": {"Life": 100.0, "TotalDPS": 15.0}},
                    {"ok": False, "error": "no node"},
                    {"ok": True, "out": {"Life": 120.0, "TotalDPS": 30.0}, "same_as": 1},
                    {"ok": True, "out": {"Life": 90.0, "TotalDPS": 10.0},
                     "orphaned": [{"id": 4, "name": "Dexterity"}]}]

    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "WhatIf", FakeWhatIf)
    out = compare_tools.evaluate_many(
        [{"name": "a", "allocate": ["5"]}, {"allocate": [9], "attributes": {"9": "int"}},
         {"deallocate": [3]}, {"deallocate": [3], "remove_item": " Helmet "}],
        fields=["Life", "TotalDPS"], sort_by="TotalDPS")
    assert "error" not in out, out
    assert seen["trials"] == [{"add": [5]}, {"add": [9], "attributes": {"9": "Intelligence"}},
                              {"remove": [3]}, {"remove": [3], "remove_item": "Helmet"}]
    assert seen["dedupe"] is True and seen["fields"] == ["Life", "TotalDPS"]
    assert [row["index"] for row in out["results"]] == [3, 1, 4, 2]
    assert out["results"][2]["orphaned"] == [{"id": 4, "name": "Dexterity"}]
    assert out["results"][1]["change"] == {"TotalDPS": {"after": 15.0, "change": 5.0}}
    assert out["results"][0]["same_as"] == 1
    assert out["baseline_gap"]["fields"] == {"TotalDPS": {"first": 9.0, "second": 10.0}}
    assert out["results"][3] == {"index": 2, "ok": False, "error": "no node"}


def test_evaluate_many_verifies_the_best_with_a_full_calculation(monkeypatch):
    checked = {}

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return "<xml/>"

    class FakeWhatIf:
        def __init__(self, xml, fields=None, bridge=None, config=None):
            self.base = {"Life": 100.0, "TotalDPS": 10.0}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def eval(self, trials, dedupe=False):
            return [{"ok": True, "out": {"Life": 100.0, "TotalDPS": 15.0}},
                    {"ok": True, "out": {"Life": 100.0, "TotalDPS": 30.0}},
                    {"ok": True, "out": {"Life": 100.0, "TotalDPS": 12.0}}]

        def check(self, changes):
            checked["changes"] = changes
            return ({"Life": 100.0, "TotalDPS": 10.0},
                    [{"ok": True, "out": {"Life": 100.0, "TotalDPS": 20.0}},   # trial 2: fast said 30
                     {"ok": True, "out": {"Life": 100.0, "TotalDPS": 15.00001}}])  # trial 1 agrees

    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "WhatIf", FakeWhatIf)
    out = compare_tools.evaluate_many([{"allocate": [1]}, {"allocate": [2]}, {"allocate": [3]}],
                               fields=["Life", "TotalDPS"], sort_by="TotalDPS", verify=2)
    assert "error" not in out, out
    assert checked["changes"] == [{"add": [2]}, {"add": [1]}]  # the two best, best first
    best, second, third = out["results"]
    assert best["verified"]["matches"] is False
    assert best["verified"]["differences"] == {"TotalDPS": {"fast": 30.0, "full": 20.0}}
    assert best["verified"]["change"] == {"TotalDPS": {"after": 20.0, "change": 10.0}}
    # the full numbers are shown when they agree too
    assert second["verified"]["matches"] is True and "differences" not in second["verified"]
    assert second["verified"]["change"]["TotalDPS"]["after"] == 15.00001 and "verified" not in third
    assert out["verification"]["checked"] == 2 and out["verification"]["mismatched"] == 1
    assert out["verification"]["base_matches"] is True and "Trust the full numbers" in out["verification"]["note"]
    assert "0 to 25" in compare_tools.evaluate_many([{"allocate": [1]}], verify=26)["error"]


def test_evaluate_many_rejects_bad_trials(monkeypatch):
    fake = _fake_bridge(lambda c, p: {})  # no live PoB needed
    fake.read = lambda self: "<PathOfBuilding2/>"
    monkeypatch.setattr(common, "Bridge", fake)
    assert "unknown key" in compare_tools.evaluate_many([{"alocate": [1]}])["error"]
    assert "changes nothing" in compare_tools.evaluate_many([{"name": "x"}])["error"]
    assert "not more than one" in compare_tools.evaluate_many([{"remove_item": "Helmet", "anoint": "X"}])["error"]
    assert "slot name" in compare_tools.evaluate_many([{"remove_item": ["Helmet"]}])["error"]
    assert "at least one" in compare_tools.evaluate_many([])["error"]
    assert "at most" in compare_tools.evaluate_many([{"allocate": [1]}] * 1001)["error"]


def _fake_bridge(replies):
    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def request(self, command, **params):
            return replies(command, params)
    return FakeBridge


def test_rank_passives_measures_paths_and_ranks(monkeypatch):
    nodes = {
        1: {"id": 1, "name": "Near", "type": "Notable", "points_needed": 1, "stats": ["a"]},
        2: {"id": 2, "name": "Far", "type": "Notable", "points_needed": 5},
        3: {"id": 3, "name": "Mid", "type": "Notable", "points_needed": 2, "stats": ["b"]},
    }
    paths = {"1": [1], "3": [30, 3]}

    def replies(command, params):
        if command == "look_passives":
            assert params["unallocated"] is True and params["rank"] is True
            return {"passives": list(nodes.values())}
        assert command == "look_path"  # one request for every candidate
        return {"paths": [{"path": [{"id": i} for i in paths[n]]} for n in params["nodes"]]}

    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return {"base": {"CombinedDPS": 100.0}, "rows": [
            {"index": 1, "name": "Near", "ok": True, "change": {"CombinedDPS": {"after": 120.0, "change": 20.0}}},
            {"index": 2, "name": "Mid", "ok": True, "change": {"CombinedDPS": {"after": 130.0, "change": 30.0}}}]}

    monkeypatch.setattr(common, "Bridge", _fake_bridge(replies))
    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_passives(metric="CombinedDPS", max_path_cost=3)
    assert sent["trials"] == [{"name": "Near", "allocate": [1]}, {"name": "Mid", "allocate": [30, 3]}]
    assert [r["name"] for r in out["results"]] == ["Mid", "Near"]
    assert out["results"][0]["gain"] == 30.0 and out["results"][0]["per_point"] == 15.0
    assert out["results"][0]["allocate"] == [30, 3] and out["results"][0]["gain_percent"] == 30.0
    by_point = rankings_tools.rank_passives(max_path_cost=3, rank_by="per_point")
    assert [r["name"] for r in by_point["results"]] == ["Near", "Mid"]


def test_rank_passives_rejects_bad_input():
    assert "at least 1" in rankings_tools.rank_passives(max_path_cost=0)["error"]
    assert "rank_by" in rankings_tools.rank_passives(rank_by="x")["error"]
    assert "unknown passive type" in rankings_tools.rank_passives(types=["Wheel"])["error"]


def test_rank_supports_adds_each_support_and_drops_no_ops(monkeypatch):
    skills = {"skill_sets": [{"active": True, "groups": [
        {"index": 1, "gem_count": 2, "gems": [{"name": "Spark"}, {"name": "Chain I"}]}]}]}
    monkeypatch.setattr(rankings_tools.live_gems, "read_skill_groups", lambda build: skills)
    monkeypatch.setattr(common, "_open_xml", lambda: "<PathOfBuilding2/>")
    monkeypatch.setattr(rankings_tools.Build, "loads", staticmethod(lambda xml: object()))
    monkeypatch.setattr(common, "Bridge", _fake_bridge(lambda c, p: {"gems": [
        {"name": "Chain I"}, {"name": "Brutality I"}, {"name": "Ballistics"}, {"name": "Dud"}]}))
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return {"base": {"CombinedDPS": 200.0}, "rows": [
            {"index": 1, "name": "Brutality I", "ok": True, "change": {"CombinedDPS": {"after": 150.0, "change": -50.0}}},
            {"index": 2, "name": "Ballistics", "ok": True, "change": {"CombinedDPS": {"after": 250.0, "change": 50.0}}},
            {"index": 3, "name": "Dud", "ok": True, "change": {}}]}

    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_supports(group=1)
    assert [t["name"] for t in sent["trials"]] == ["Brutality I", "Ballistics", "Dud"]  # Chain I already there
    assert sent["trials"][0]["gems"] == [{"group": 1, "slot": 3, "gem": "Brutality I"}]
    assert [r["support"] for r in out["results"]] == ["Ballistics", "Brutality I"]
    assert out["results"][0]["gain_percent"] == 25.0 and out["that_change_something"] == 2
    assert "no socket group 5" in rankings_tools.rank_supports(group=5)["error"]


def _anoint_replies(has_list, item=None):
    item = item if item is not None else {"name": "Gem Charm", "anointable": True, "anoints": ["Old"]}
    listed = [{"id": 1, "name": "Alpha", "stats": ["a"], "recipe": ["Ire", "Guilt"]},
              {"id": 2, "name": "Beta", "stats": ["b"], "recipe": ["Fear"]}]
    notables = [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"}, {"id": 3, "name": "Old"}]

    def replies(command, params):
        if command == "look_anoints":
            return {"tree": "0_5" if has_list else "1_0", "has_list": has_list, "item": item,
                    "candidates": listed if has_list else []}
        return {"passives": notables}
    return replies


def test_rank_anoints_uses_pobs_list_and_drops_no_ops(monkeypatch):
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return {"base": {"CombinedDPS": 100.0}, "rows": [
            {"index": 1, "name": "Alpha", "ok": True, "change": {"CombinedDPS": {"after": 110.0, "change": 10.0}}},
            {"index": 2, "name": "Beta", "ok": True, "change": {}}]}

    monkeypatch.setattr(common, "Bridge", _fake_bridge(_anoint_replies(True)))
    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_anoints()
    assert sent["trials"][0] == {"name": "Alpha", "anoint": {"node": 1, "slot": "Amulet"}}
    assert out["anoint_list"] is True and "note" not in out
    assert [r["name"] for r in out["results"]] == ["Alpha"] and out["results"][0]["recipe"] == ["Ire", "Guilt"]
    assert out["current_anoints"] == ["Old"] and out["that_change_something"] == 1


def test_rank_anoints_without_pob_list_measures_notables_and_says_so(monkeypatch):
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return {"base": {"CombinedDPS": 100.0}, "rows": []}

    monkeypatch.setattr(common, "Bridge", _fake_bridge(_anoint_replies(False)))
    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_anoints()
    assert [t["name"] for t in sent["trials"]] == ["Alpha", "Beta"]  # the current anoint is skipped
    assert out["anoint_list"] is False and "no anoint list" in out["note"]
    picked = rankings_tools.rank_anoints(nodes=["beta", 1])
    assert picked["candidates"] == 2 and [t["name"] for t in sent["trials"]] == ["Beta", "Alpha"]
    assert "no notable Nope" in rankings_tools.rank_anoints(nodes=["Nope"])["error"]


def test_rank_anoints_needs_an_anointable_item(monkeypatch):
    monkeypatch.setattr(common, "Bridge", _fake_bridge(_anoint_replies(True, item={})))
    assert "no item in Amulet" in rankings_tools.rank_anoints()["error"]
    monkeypatch.setattr(common, "Bridge", _fake_bridge(_anoint_replies(True, item={"name": "Ring", "anointable": False})))
    assert "cannot be anointed" in rankings_tools.rank_anoints()["error"]


def test_rank_runes_tries_each_rune_in_one_socket(monkeypatch):
    sent = {}
    reply = {"item": "Staff", "sockets": ["Old Rune", "None"], "socket": 2,
             "too_high": [{"rune": "High", "level": 90}], "at_limit": [],
             "runes": [{"rune": "Alpha", "type": "Rune", "mods": ["+10% a"], "text": "A", "limit": 1},
                       {"rune": "Beta", "type": "SoulCore", "mods": ["b"], "text": "B"}]}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return {"base": {"CombinedDPS": 100.0}, "rows": [
            {"index": 1, "name": "Alpha", "ok": True, "change": {"CombinedDPS": {"after": 110.0, "change": 10.0}}},
            {"index": 2, "name": "Beta", "ok": True, "change": {}}]}

    class Meta:
        meta = type("M", (), {"level": 80})

    monkeypatch.setattr(common, "_open_xml", lambda: "<x/>")
    monkeypatch.setattr(rankings_tools.Build, "loads", staticmethod(lambda xml: Meta()))
    monkeypatch.setattr(common, "Bridge", _fake_bridge(lambda c, p: sent.update(params=p) or reply))
    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_runes("Weapon 1")
    assert sent["params"] == {"slot": "Weapon 1", "socket": 0, "level": 80, "query": ""}
    assert sent["trials"][0] == {"name": "Alpha", "item": {"slot": "Weapon 1", "text": "A"}}
    assert [r["rune"] for r in out["results"]] == ["Alpha"] and out["results"][0]["limit"] == 1
    assert out["socket"] == 2 and out["replaces"] is None and out["too_high"]


def test_lua_trial_anoint_shapes():
    assert evaluate_tools._lua_trial(None, 1, {"anoint": "Alpha"}) == {"anoint": {"slot": "Amulet", "node": "Alpha"}}
    assert evaluate_tools._lua_trial(None, 1, {"anoint": {"node": "12", "slot": "Ring 1"}}) == {"anoint": {"slot": "Ring 1", "node": 12}}


def test_whatif_eval_sends_large_requests_with_global_dedupe(monkeypatch):
    from pob2_mcp import pob_whatif

    calls = []

    class FakeBridge:
        def request(self, command, **params):
            calls.append((command, params))
            if command == "wi_open":
                return {"session": "wi1", "base": {}}
            return {"results": [{"ok": True, "out": {}} for _ in params["trials"]]}

        def close(self):
            pass

    monkeypatch.setattr(pob_whatif, "BATCH", 3)
    wi = pob_whatif.WhatIf("<PathOfBuilding2/>", bridge=FakeBridge())
    rows = wi.eval([{"add": [n]} for n in range(7)], dedupe=True)
    evals = [p for c, p in calls if c == "wi_eval"]
    assert len(rows) == 7 and [len(p["trials"]) for p in evals] == [3, 3, 1]
    assert "offset" not in evals[0] and "dedupe_keep" not in evals[0]
    assert [p.get("offset") for p in evals[1:]] == [3, 6]
    assert all(p.get("dedupe_keep") for p in evals[1:])


def test_set_and_check_tools_are_registered():
    assert {"list_sets", "switch_set", "build_warnings", "evaluate_scenarios", "audit_config"} <= _tool_names()


def test_switch_set_sends_only_given_names(monkeypatch):
    sent = {}

    def fake_request(command, timeout=20.0, **params):
        sent.update(command=command, **params)
        return {"changed": ["tree"]}

    monkeypatch.setattr(common, "_guard", lambda: None)
    monkeypatch.setattr(common, "_request", fake_request)
    monkeypatch.setattr(common, "_open_xml", lambda: "<xml/>")
    monkeypatch.setattr(common, "_calc", lambda xml, fields=None: {"stats": {"Life": 1}})
    answer = build_tools.switch_set(tree="Boss tree", config="2")
    assert sent == {"command": "set_switch", "tree": "Boss tree", "config": "2"}
    assert answer["stats"] == {"Life": 1}


def test_build_warnings_points_out_problems(monkeypatch):
    reply = {"warnings": ["Your unreserved Spirit is negative"],
             "resists": [{"type": "Fire", "value": 69, "missing": 6, "over_cap": 0},
                         {"type": "Cold", "value": 75, "missing": 0, "over_cap": 5}],
             "reservation": [{"pool": "Spirit", "total": 100, "unreserved": -29, "reserved": 129},
                             {"pool": "Mana", "total": 456, "unreserved": 456, "reserved": 0}]}
    monkeypatch.setattr(common, "_request", lambda command, timeout=20.0, **params: dict(reply))
    answer = checks_tools.build_warnings()
    assert answer["attention"] == ["Fire resistance is 69%, 6% below its cap",
                                   "Spirit is over-reserved (unreserved -29)"]
    assert answer["warnings"] == reply["warnings"]


def test_explain_stat_passes_the_skill_and_notes_other_groups_with_it(monkeypatch):
    sent = {}

    def fake_request(command, timeout=20.0, **params):
        sent.update(command=command, **params)
        return {"stat": "CritChance", "skill": "Spark", "group": 2, "main_skill": "Arc", "main_group": 1,
                "same_skill_in_groups": [4], "value": 5.9, "exact": True,
                "rows": [{"row": "Crit Chance", "match": "shows", "shows": "5.9%", "breakdown": []}]}

    monkeypatch.setattr(common, "_request", fake_request)
    answer = checks_tools.explain_stat("CritChance", skill="spark", limit=2)
    assert sent == {"command": "look_breakdown", "stat": "CritChance", "skill": "spark", "group": 0,
                    "minion": False, "limit": 2, "max_rows": 40}
    assert "Spark is also in group 4" in answer["note"] and answer["source"] == "Path of Building"
    assert "explain_stat" in _tool_names()


def test_explain_stat_says_when_no_row_shows_the_stat(monkeypatch):
    monkeypatch.setattr(common, "_request", lambda command, timeout=20.0, **params: {
        "stat": "CritChance", "skill": "Spark", "group": 1, "exact": False,
        "rows": [{"row": "Enemy Damage", "match": "enemy modifiers"}]})
    assert "no row shows a stat named 'CritChance'" in checks_tools.explain_stat("CritChance")["note"]


def test_find_routes_sends_via_and_avoid_and_draws_the_route(monkeypatch, tmp_path):
    sent = {}
    shape = {"have": [{"id": 1, "x": 0, "y": 0, "type": "Normal", "name": "A"}],
             "route": [{"id": 2, "x": 100, "y": 0, "type": "Notable", "name": "B & C"}],
             "avoid": [{"id": 3, "x": 0, "y": 100, "type": "Normal", "name": "D"}],
             "edges": [[1, 2]], "target": 2}

    def fake_request(command, timeout=20.0, **params):
        sent.update(command=command, **params)
        return {"reachable": True, "points_needed": 1, "path": [{"id": 2}], "shape": shape}

    monkeypatch.setattr(common, "_request", fake_request)
    monkeypatch.setattr(common.control, "STATE_DIR", tmp_path)
    answer = game_data.find_routes("B", via=["X"], avoid=["D"], render=True)
    assert sent == {"command": "look_route", "node": "B", "via": ["X"], "avoid": ["D"], "render": True}
    assert "shape" not in answer
    svg = open(answer["render"], encoding="utf-8").read()
    assert svg.startswith("<svg") and "B &amp; C" in svg


def test_workflow_prompts_only_name_real_tools():
    import re

    prompts = asyncio.run(server.mcp.list_prompts())
    assert {p.name for p in prompts} == {"inspect_build", "compare_idea", "improve_build", "check_before_saving"}
    tools = _tool_names()
    for name, args in [("inspect_build", {}), ("compare_idea", {"idea": "x"}),
                       ("improve_build", {}), ("check_before_saving", {})]:
        text = asyncio.run(server.mcp.get_prompt(name, args)).messages[0].content.text
        named = set(re.findall(r"\b[a-z]+_[a-z_]+\b", text))
        known = tools | {"in_description"}
        assert {n for n in named if n in tools or n.split("_")[0] in {"get", "find", "rank", "edit", "save", "undo", "build", "compare", "evaluate", "audit", "passive"}} <= known, named - known


def test_tool_guide_names_only_real_tools():
    import re

    from pob2_mcp import prompts

    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", prompts.TOOL_GUIDE))
    assert named - _tool_names() == set(), named - _tool_names()
    assert prompts.TOOL_GUIDE in server.mcp.instructions
    # older Claude Code (before 2.1.296) cuts server instructions off after 2048 characters
    assert len(server.mcp.instructions) <= 2048


def _fake_session(monkeypatch, fast, full=None, requests=None):
    """Bridge and WhatIf stand-ins whose numbers come from `fast(trial)` / `full(change)`;
    a trial's custom modifier amount is the number in its line."""
    import re
    seen = {"evals": [], "checks": []}

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return "<xml/>"

        def request(self, command, **params):
            return (requests or {})[command](**params)

    class FakeWhatIf:
        def __init__(self, xml, fields=None, bridge=None, config=None):
            self.base = fast({})

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def eval(self, trials, dedupe=False):
            seen["evals"].append(trials)
            return [{"ok": True, "out": fast(t)} for t in trials]

        def check(self, changes):
            seen["checks"].append(changes)
            calc = full or fast
            return calc({}), [{"ok": True, "out": calc(c)} for c in changes]

    def amount(trial):
        return sum(int(re.search(r"\d+", line).group()) for line in trial.get("mods", []))

    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "WhatIf", FakeWhatIf)
    return seen, amount


def test_solve_for_finds_the_smallest_amount_and_checks_it(monkeypatch):
    seen, amount = _fake_session(monkeypatch, lambda t: {"FireResist": min(75, 69 + amount(t)), "Life": 100})
    out = solve_tools.solve_for("FireResist", 75, "+#% to Fire Resistance", fields=["Life"])
    assert "error" not in out, out
    assert out["amount"] == 6 and out["line"] == "+6% to Fire Resistance"
    assert out["one_less"]["stats"]["FireResist"] == 74
    assert out["verified"] == {"matches": True, "amount": 6}
    assert seen["evals"][0][0] == {"mods": ["+1% to Fire Resistance"]}
    assert seen["checks"][0] == [{"mods": ["+6% to Fire Resistance"]}, {"mods": ["+5% to Fire Resistance"]}]
    assert solve_tools.solve_for("FireResist", 60, "+#% to Fire Resistance")["already_met"] is True
    assert '"#"' in solve_tools.solve_for("FireResist", 75, "+10% to Fire Resistance")["error"]
    far = solve_tools.solve_for("FireResist", 90, "+#% to Fire Resistance", max_amount=50)
    assert far["reachable"] is False and far["at_max"]["FireResist"] == 75


def test_solve_for_trusts_the_full_calculation_when_they_disagree(monkeypatch):
    _, amount = _fake_session(monkeypatch, lambda t: {"Life": 1000 + 10 * amount(t)},
                              full=lambda c: {"Life": 1000 + 9 * amount(c)})
    out = solve_tools.solve_for("Life", 1450, "+# to maximum Life", fields=["Life"])
    assert "error" not in out, out
    assert out["fast_amount"] == 45 and out["amount"] == 50  # 9 x 50 = 450
    assert out["verified"]["matches"] is False and "trust the full numbers" in out["verified"]["note"]


def test_stat_sensitivity_ranks_each_metric_on_its_own(monkeypatch):
    def fast(trial):
        line = (trial.get("mods") or [""])[0]
        return {"CombinedDPS": 100 + 20 * ("Damage" in line) + 5 * ("Speed" in line), "TotalDPS": 700,
                "TotalEHP": 1000 + amount(trial) * ("Life" in line)}
    seen, amount = _fake_session(monkeypatch, fast)
    lines = ["5% increased Attack Speed", "10% increased Damage", "+100 to maximum Life", "+10 to Dexterity"]
    out = rankings_tools.stat_sensitivity(lines=lines, verify=2)
    assert "error" not in out, out
    assert [r["line"] for r in out["results"]["CombinedDPS"]] == [lines[1], lines[0]]
    life = out["results"]["TotalEHP"][0]
    assert (life["line"], life["gain"], life["gain_percent"]) == (lines[2], 100, 10.0)
    assert life["verified"] == {"gain": 100, "matches": True}
    assert out["no_effect"] == [lines[3]] and out["base"] == {"CombinedDPS": 100, "TotalEHP": 1000}
    assert "one use" in out["metric_notes"]["CombinedDPS"]
    assert rankings_tools.stat_sensitivity(verify=0)["tried"] == len(rankings_tools.SENSITIVITY_LINES)
    assert "no stat Lyfe" in rankings_tools.stat_sensitivity(metrics=["Lyfe"])["error"]


def test_new_problems_name_a_resistance_that_falls_below_its_cap():
    def checked(missing, value):
        return {"flags": {"warnings": []}, "missing": {"Fire": missing}, "output": {"FireResist": value}}
    said = common._new_problems(checked(0, 75), checked(12, 63))
    assert said == ["Fire resistance falls below its cap: 63%, 12% short"]
    assert common._new_problems(checked(5, 70), checked(12, 63)) == []


def test_fix_gaps_reports_modifier_amounts_and_passives(monkeypatch):
    def fast(trial):
        res = 60 + amount(trial) + (10 if 7 in trial.get("add", []) else 0)
        strength = 40 + amount(trial) + (5 if trial.get("attributes") else 0)
        return {"FireResist": min(75, res), "MissingFireResist": max(0, 75 - res),
                "LightningResist": min(75, res), "MissingLightningResist": max(0, 75 - res),
                "ColdResist": 75, "MissingColdResist": 0, "Str": strength, "ReqStr": 50, "Life": 100}
    requests = {
        "look_passives": lambda **p: {"passives": [{"id": 7, "name": "Resist", "type": p["type"], "points_needed": 2}]
                                      if p["type"] == "Normal" else []},
        "look_path": lambda **p: {"paths": [{"path": [{"id": 3, "attribute": True}, {"id": 7}]}]},
    }
    seen, amount = _fake_session(monkeypatch, fast, requests=requests)
    out = solve_tools.fix_gaps(gaps=["fire", "lightning", "cold", "strength"])
    assert "error" not in out, out
    gaps = {g["gap"]: g for g in out["gaps"]}
    assert set(gaps) == {"fire", "lightning", "strength"}
    assert gaps["fire"]["modifier"]["line"] == "+15% to Fire Resistance"
    assert gaps["strength"]["modifier"]["line"] == "+10 to Strength"
    assert out["together"][0]["gaps"] == ["fire", "lightning"]
    assert out["together"][0]["modifier"]["line"] == "+15% to all Elemental Resistances"
    fire = gaps["fire"]["passives"][0]
    assert fire["allocate"] == [3, 7] and fire["closes"] is False and fire["verified"]["matches"] is True
    assert gaps["strength"]["passives"][0]["attributes"] == {"3": "Strength"}
    assert "fix_gaps" in _tool_names() and "solve_for" in _tool_names()


def _fake_spirit_session(monkeypatch, groups, cost, limit=None):
    """A session with 0 free Spirit in PoB whose groups free Spirit and lose damage when
    their gems are taken out: cost = {group: (spirit freed, damage lost)}."""
    def numbers(change):
        gone = {g for g, _k, _gem in change.get("gems", [])}
        extra = sum(int(re.search(r"\d+", line).group()) for line in change.get("mods", []))
        return {"Spirit": 100 + extra, "SpiritUnreserved": extra + sum(cost[g][0] for g in gone),
                "CombinedDPS": 1000 - sum(cost[g][1] for g in gone), "TotalEHP": 500, "Life": 100}

    _fake_session(monkeypatch, numbers)
    base_class = common.WhatIf

    class SpiritWhatIf(base_class):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.main_group = 1
            self.groups = [{"index": i, "label": "", "enabled": True, "gems": [{"name": n, "enabled": True}]}
                           for i, n in enumerate(groups, 1)]

        def gem_groups(self):
            return limit or {"count": len(groups), "allowed": 9, "counted": list(range(1, len(groups) + 1))}

    monkeypatch.setattr(common, "WhatIf", SpiritWhatIf)


def test_fix_gaps_judges_spirit_by_the_game_and_names_groups_to_drop(monkeypatch):
    _fake_spirit_session(monkeypatch, ["Mace Strike", "Enduring Legacy", "War Banner", "Time of Need"],
                         {1: (0, 900), 2: (14, 100), 3: (18, 50), 4: (15, 10)})
    assert solve_tools.fix_gaps(gaps=["spirit"], max_path_cost=0)["gaps"] == []
    out = solve_tools.fix_gaps(gaps=["spirit"], max_path_cost=0, spirit_free=-17)
    assert "error" not in out, out
    assert "36 Spirit per banner" in out["spirit_warning"]
    assert out["spirit"]["in_game_free"] == -17 and out["spirit"]["pob_free"] == 0
    gap = out["gaps"][0]
    assert gap["problem"] == "Spirit is 17 short in game" and gap["modifier"]["line"] == "+17 to Spirit"
    assert [(r["group"], r["closes"]) for r in gap["drop_groups"]] == [(3, True), (4, False), (2, False)]
    assert gap["drop_groups"][0]["loses"]["CombinedDPS"]["change"] == -50
    assert "drop_together" not in gap
    together = solve_tools.fix_gaps(gaps=["spirit"], max_path_cost=0, spirit_free=-30)["gaps"][0]["drop_together"]
    assert together["groups"] == [3, 4] and together["frees"] == 33
    assert "include spirit" in solve_tools.fix_gaps(gaps=["fire"], spirit_free=1)["error"]


def test_fix_gaps_says_which_gem_groups_to_drop_over_pobs_limit(monkeypatch):
    _fake_spirit_session(monkeypatch, ["Mace Strike", "Herald", "Curse", "Banner"],
                         {1: (0, 900), 2: (0, 300), 3: (0, 5), 4: (0, 20)},
                         limit={"count": 4, "allowed": 2, "counted": [1, 2, 3, 4]})
    gap = solve_tools.fix_gaps(gaps=["gem_groups"])["gaps"][0]
    assert gap["gap"] == "gem_groups" and gap["allowed"] == 2
    assert [r["group"] for r in gap["drop"]] == [3, 4]
    assert [r["group"] for r in gap["other_groups"]] == [2]
    assert gap["loses_together"]["CombinedDPS"]["change"] == -25


def test_fix_gaps_does_not_pick_between_groups_pob_cannot_tell_apart(monkeypatch):
    _fake_spirit_session(monkeypatch, ["Mace Strike", "Banner", "Curse", "Herald"],
                         {1: (0, 900), 2: (0, 0), 3: (0, 0), 4: (0, 20)},
                         limit={"count": 4, "allowed": 3, "counted": [1, 2, 3, 4]})
    gap = solve_tools.fix_gaps(gaps=["gem_groups"])["gaps"][0]
    assert gap["drop"] == [] and gap["drop_any"]["pick"] == 1
    assert [r["group"] for r in gap["drop_any"]["of"]] == [2, 3]
    assert [r["group"] for r in gap["other_groups"]] == [4]


class _FakeItem:
    def __init__(self, raw_text):
        self.raw_text = raw_text


class _FakeItems:
    def __init__(self, items):
        self._items = items

    def slots(self):
        return {slot: ("1" if text else "0") for slot, text in self._items.items()}

    def worn(self):
        return {slot: "1" for slot, text in self._items.items() if text}

    def get_item(self, slot):
        text = self._items.get(slot)
        return _FakeItem(text) if text else None


class _FakeBuild:
    def __init__(self, items):
        self.items = _FakeItems(items)


def _worth_rows_for(trials, changes, base=200.0, orphaned=None):
    rows = []
    for i, (trial, delta) in enumerate(zip(trials, changes), 1):
        row = {"index": i, "name": trial["name"], "ok": delta is not None,
               "change": {"CombinedDPS": {"after": base + delta, "change": delta}} if delta else {}}
        if delta is None:
            row["error"] = "nope"
        if orphaned and trial["name"] in orphaned:
            row["orphaned"] = orphaned[trial["name"]]
        rows.append(row)
    return {"base": {"CombinedDPS": base}, "rows": rows,
            "verification": {"checked": 1, "mismatched": 0, "base_matches": True}}


def test_rank_items_measures_each_slot_without_its_item(monkeypatch):
    items = {"Helmet": "Rarity: RARE\nCorpse Glance\nPlumed Cap\nImplicits: 0\n+1 to Life",
             "Ring 1": "Rarity: RARE\nGale\nRing\nImplicits: 0\n+1 to Life", "Ring 2": None}
    monkeypatch.setattr(common, "_open_xml", lambda: "<PathOfBuilding2/>")
    monkeypatch.setattr(rankings_tools.Build, "loads", staticmethod(lambda xml: _FakeBuild(items)))
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return _worth_rows_for(trials, [-50.0, 30.0])

    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_items()
    assert sent["trials"] == [{"name": "Helmet", "remove_item": "Helmet"},
                              {"name": "Ring 1", "remove_item": "Ring 1"}]
    assert [r["slot"] for r in out["results"]] == ["Helmet", "Ring 1"]
    assert out["results"][0]["worth"] == 50.0 and out["results"][0]["worth_percent"] == 25.0
    assert out["results"][0]["item"] == "Corpse Glance / Plumed Cap"
    assert out["results"][1]["worth"] == -30.0  # better off without it
    assert [t["name"] for t in sent["trials"]] == ["Helmet", "Ring 1"]
    rankings_tools.rank_items(slots=["helmet"])
    assert [t["name"] for t in sent["trials"]] == ["Helmet"]
    assert "no item in Ring 2" in rankings_tools.rank_items(slots=["Ring 2"])["error"]


def test_rank_item_mods_takes_each_line_off_on_its_own(monkeypatch):
    raw = "Rarity: RARE\nGale\nRing\nImplicits: 1\n+28% to Cold Resistance\n+19 to maximum Life\n+5 to Dexterity"
    monkeypatch.setattr(common, "_open_xml", lambda: "<PathOfBuilding2/>")
    monkeypatch.setattr(rankings_tools.Build, "loads", staticmethod(lambda xml: _FakeBuild({"Ring 1": raw})))
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return _worth_rows_for(trials, [0, -40.0, -10.0])

    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_item_mods("Ring 1")
    assert [t["name"] for t in sent["trials"]] == ["+28% to Cold Resistance", "+19 to maximum Life", "+5 to Dexterity"]
    assert "Implicits: 0" in sent["trials"][0]["item"]["text"]
    assert "+19 to maximum Life" not in sent["trials"][1]["item"]["text"]
    assert [(r["mod"], r["kind"], r["worth"]) for r in out["results"]] == [
        ("+19 to maximum Life", "explicit", 40.0), ("+5 to Dexterity", "explicit", 10.0),
        ("+28% to Cold Resistance", "implicit", 0)]
    assert out["item"] == "Gale / Ring"
    assert "no item in Belt" in rankings_tools.rank_item_mods("Belt")["error"]


def test_rank_allocated_lists_the_least_valuable_first(monkeypatch):
    nodes = [{"id": 1, "name": "Big", "type": "Notable", "allocated": True, "stats": ["a"]},
             {"id": 2, "name": "Dud", "type": "Normal", "allocated": True},
             {"id": 3, "name": "Gate", "type": "Normal", "allocated": True},
             {"id": 4, "name": "Free", "type": "Notable", "allocated": False}]
    monkeypatch.setattr(common, "Bridge", _fake_bridge(lambda c, p: {"passives": nodes}))
    sent = {}

    def fake_evaluate(trials, fields=None, config=None, **kw):
        sent["trials"] = trials
        return _worth_rows_for(trials, [-80.0, 0, -20.0], orphaned={"Gate": [{"id": 9, "name": "Child"}]})

    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_allocated()
    assert sent["trials"][0] == {"name": "Big", "deallocate": [1]}
    assert [r["name"] for r in out["results"]] == ["Dud", "Gate", "Big"]
    assert out["results"][1]["also_removed"] == [{"id": 9, "name": "Child"}]
    rankings_tools.rank_allocated(types=["Notable"])
    assert [t["name"] for t in sent["trials"]] == ["Big"]
    assert "unknown passive type" in rankings_tools.rank_allocated(types=["Wheel"])["error"]


def test_analyze_build_condenses_pobs_answers_and_survives_a_failed_part(monkeypatch):
    monkeypatch.setattr(checks_tools, "build_warnings", lambda config=None: {
        "warnings": ["w"], "attention": ["Fire is low"], "unread_item_lines": [{"slot": "B", "lines": ["Odd line"]}]})
    monkeypatch.setattr(solve_tools, "fix_gaps", lambda config=None: {"gaps": [{
        "gap": "fire", "problem": "Fire is low",
        "modifier": {"reachable": True, "line": "+6% to Fire Resistance",
                     "other_changes": {"TotalEHP": {"after": 5, "change": 115.0}}},
        "passives": [{"name": "P", "points": 2, "allocate": [1, 2], "after": {"FireResist": 74}, "closes": False,
                      "other_changes": {}}]}]})
    calls = []

    def fake_items(metric="CombinedDPS", slots=None, config=None, verify=5, goals=None, **kw):
        calls.append((slots, goals))
        rows = [{"slot": "A", "item": "a", "worth": 50.0, "without": {"CombinedDPS": {"change": -9.0}}},
                {"slot": "B", "item": "b", "worth": 0, "without": {}}]
        rows = [r for r in rows if slots is None or r["slot"] in slots]
        return {"base": {}, "results": rows}

    monkeypatch.setattr(rankings_tools, "rank_items", fake_items)
    monkeypatch.setattr(rankings_tools, "rank_allocated", lambda **kw: {"error": "PoB is busy"})
    monkeypatch.setattr(checks_tools, "_split_party", lambda rows, top, config, change: (rows[:top], []))
    monkeypatch.setattr(checks_tools, "_advice_hits", lambda config: {"weakest": ["Chaos"]})
    monkeypatch.setattr(checks_tools, "evaluate_scenarios", lambda scenarios=None, fields=None: {"scenarios": {
        "mapping": {"stats": {"CombinedDPS": 10, "TotalEHP": 20, "Life": 1}}}})
    out = checks_tools.analyze_build(top=1)
    assert out["warnings"]["attention"] == ["Fire is low"]
    gap = out["gaps"][0]
    assert gap["fix_with_gear"] == "+6% to Fire Resistance" and "TotalEHP +115" in gap["why"]
    assert gap["fix_with_passives"]["allocate"] == [1, 2]
    assert [r["slot"] for r in out["weakest_items"]] == ["B"]
    assert "none of the reported stats" in out["weakest_items"][0]["why"]
    assert out["weakest_items"][0]["not_counted"] == ["Odd line"]
    assert calls[1][0] == ["B", "A"] and calls[0][1] == {"CombinedDPS": 1.0, "TotalEHP": 1.0}
    assert out["scenarios"] == {"mapping": {"CombinedDPS": 10, "TotalEHP": 20}}
    assert out["could_not_answer"] == {"wasted_passives": "PoB is busy"}
    assert out["weakest_damage_type"] == {"weakest": ["Chaos"]}
    assert "error" in checks_tools.analyze_build(top=0)


def test_analyze_build_uses_config_in_every_part_and_ranks_a_support_by_ehp(monkeypatch):
    seen = {}
    monkeypatch.setattr(checks_tools, "build_warnings", lambda config=None: seen.update(warnings=config) or {})
    monkeypatch.setattr(solve_tools, "fix_gaps", lambda config=None: seen.update(gaps=config) or {})

    def rank(name):
        def fake(metric="CombinedDPS", slots=None, config=None, verify=5, goals=None, limit=0):
            seen[name] = config
            if "CombinedDPS" in goals:
                return {"error": "CombinedDPS is 0 for this build, so a percent change cannot be weighed"}
            return {"results": [{"slot": "Ring 1", "node": 1, "name": "N", "type": "Notable", "worth": 0}]}
        return fake

    monkeypatch.setattr(rankings_tools, "rank_items", rank("items"))
    monkeypatch.setattr(rankings_tools, "rank_allocated", rank("passives"))
    monkeypatch.setattr(checks_tools, "_split_party",
                        lambda rows, top, config, change: ([], [dict(rows[0], gives=["Aura: X"], change=change(rows[0]))]))
    monkeypatch.setattr(checks_tools, "evaluate_scenarios",
                        lambda scenarios=None, fields=None: seen.update(scenarios=scenarios) or {"scenarios": {}})
    monkeypatch.setattr(checks_tools, "_advice_hits", lambda config: seen.update(hits=config) or {"weakest": ["Fire"]})
    planted = {"bannerPlanted": True}
    out = checks_tools.analyze_build(config=planted)
    assert all(seen[k] == planted for k in ("warnings", "gaps", "items", "passives", "hits"))
    assert seen["scenarios"]["uber"] == {"bannerPlanted": True, "enemyIsBoss": "Uber"}
    assert out["weakest_items"] == [] and "could_not_answer" not in out and "TotalEHP alone" in out["note"]
    assert out["helps_party"]["items"][0]["change"] == {"type": "remove_item", "slot": "Ring 1"}
    assert out["helps_party"]["passives"][0]["change"] == {"type": "deallocate", "nodes": [1]}


def test_split_party_sets_aside_what_the_party_export_loses(monkeypatch):
    aura = [{"name": "EnemyMods", "text": "FireResist\n-9|Item:3:Ring|FireResist|BASE|-|-|-"}]
    monkeypatch.setattr(checks_tools, "_with_config", lambda xml, settings: "all")

    class FakeBuild:
        def __init__(self, xml):
            self.xml = xml

        def to_xml(self):
            return self.xml

    monkeypatch.setattr(checks_tools, "Build", type("B", (), {"loads": staticmethod(FakeBuild)}))
    monkeypatch.setattr(checks_tools.changes_tools, "_apply_changes",
                        lambda build, changes: setattr(build, "xml", changes[0]["slot"]))
    fake = _fake_bridge(lambda command, params: {"sections": [] if params["xml"] == "Ring 1" else aura})
    fake.read = lambda self: "x"
    monkeypatch.setattr(common, "Bridge", fake)
    rows = [{"slot": "Ring 1"}, {"slot": "Charm 1"}, {"slot": "Belt"}]
    own, helps = checks_tools._split_party(rows, 1, None, lambda r: {"slot": r["slot"]})
    assert [r["slot"] for r in own] == ["Charm 1"]
    assert [r["slot"] for r in helps] == ["Ring 1"] and "FireResist" in helps[0]["gives"][0]


def test_build_warnings_with_config_reads_the_hidden_copy(monkeypatch):
    live = {"warnings": ["old"], "resists": [{"type": "Fire", "value": 4, "missing": 71}], "reservation": []}
    monkeypatch.setattr(common, "_request", lambda command, timeout=20.0, **params: dict(live))
    monkeypatch.setattr(common, "_open_xml", lambda: "x")
    monkeypatch.setattr(checks_tools.evaluate_tools, "_config_settings", lambda config: config)
    monkeypatch.setattr(checks_tools, "_with_config", lambda xml, settings: xml)
    result = type("R", (), {"output": {"FireResist": 85.0, "MissingFireResist": 0.0, "Spirit": 10.0,
                                       "SpiritUnreserved": -5.0}, "flags": {"warnings": ["new"]}})
    monkeypatch.setattr(checks_tools, "calculate", lambda xml, **kw: result)
    out = checks_tools.build_warnings(config={"bannerPlanted": True})
    assert out["warnings"] == ["new"] and out["measured_with"] == {"bannerPlanted": True}
    assert out["attention"] == ["Spirit is over-reserved (unreserved -5.0)"]
    assert "71% below" in checks_tools.build_warnings()["attention"][0]


def test_apply_winner_picks_the_ranked_result(monkeypatch):
    seen = []
    monkeypatch.setattr(build_tools, "_edit_live", lambda changes, save=False, expected_build="":
                        seen.append((changes, save, expected_build)) or {"undo": "x"})
    answer = {"results": [{"changes": ["a"]}, {"changes": ["b"]}]}
    build_tools._apply_winner(answer, 0)
    assert "applied" not in answer and not seen
    build_tools._apply_winner(answer, 2, "B")
    assert seen == [(["b"], False, "B")] and answer["applied"]["rank"] == 2
    bad = {"results": [{"changes": ["a"]}]}
    build_tools._apply_winner(bad, 3)
    assert "error" in bad["applied"] and len(seen) == 1
    empty = {"results": []}
    build_tools._apply_winner(empty, 1)
    assert "error" in empty["applied"]


def test_build_warnings_points_out_quest_rewards_not_taken(monkeypatch):
    reply = {"warnings": [], "resists": [], "reservation": [],
             "quest_rewards": [{"id": 1, "name": "Vorana's Boon", "allocated": False, "stats": ["+5%"]},
                               {"id": 2, "name": "Clan Relics", "allocated": True,
                                "options": [{"effect_id": 9, "name": "Kabala Clan Relic", "stats": []}]},
                               {"id": 3, "name": "Gemrot Skull", "allocated": True, "stats": ["+30 to Spirit"]}]}
    monkeypatch.setattr(common, "_request", lambda command, timeout=20.0, **params: dict(reply))
    attention = checks_tools.build_warnings()["attention"]
    assert attention[0].startswith("1 of 3 quest reward passives are not taken: Vorana's Boon")
    assert "give nothing: Clan Relics" in attention[1]


QUESTS = {"quest_rewards": [
    {"id": 10, "name": "Vorana's Boon", "allocated": False, "stats": ["+5% to all Elemental Resistances"]},
    {"id": 11, "name": "Clan Relics", "allocated": False, "options": [
        {"effect_id": 501, "name": "Kabala Clan Relic", "stats": ["+1 Charm Slot", "30% increased Charm Charges gained"]},
        {"effect_id": 502, "name": "Sun Clan Relic", "stats": ["30% increased Charm Effect Duration", "+1 Charm Slot"]}]}],
    "weapon_set_only": [{"id": 77, "name": "Weapon Mastery: Ruin", "ascendancy": "Master at Arms"}]}


class _QuestBridge:
    def request(self, command, **params):
        assert command == "look_quests"
        return QUESTS


def test_quest_rewards_and_choose_write_nodes_and_variant_overrides(minimal_xml):
    from pob2_mcp.api import Build

    build = Build.loads(minimal_xml)
    done = changes_tools._apply_changes(build, [{"type": "quest_rewards"}], _QuestBridge())
    assert done[0]["quest_rewards"] == ["Vorana's Boon (10)"]
    assert done[0]["choose_next"][0]["id"] == 11
    done = changes_tools._apply_changes(build, [{"type": "choose", "nodes": {"11": "sun"}}], _QuestBridge())
    assert done[0]["choose"] == {"11": "Sun Clan Relic: 30% increased Charm Effect Duration, +1 Charm Slot"}
    assert build.tree.is_allocated(10) and build.tree.is_allocated(11)
    assert build.tree.variant_choices() == {11: 502}
    assert '<VariantOverride nodeId="11" effectId="502"/>' in build.serialize()
    changes_tools._apply_changes(build, [{"type": "choose", "nodes": {"11": "charges gained"}}], _QuestBridge())
    assert build.tree.variant_choices() == {11: 501}
    with pytest.raises(ValueError, match="no single option"):
        changes_tools._apply_changes(build, [{"type": "choose", "nodes": {"11": "charm slot"}}], _QuestBridge())
    changes_tools._apply_changes(build, [{"type": "deallocate", "nodes": [11]}])
    assert build.tree.variant_choices() == {} and "VariantOverride" not in build.serialize()


def test_weapon_set_only_passives_are_refused(minimal_xml):
    from pob2_mcp.api import Build

    with pytest.raises(ValueError, match="weapon set"):
        changes_tools._apply_changes(Build.loads(minimal_xml), [{"type": "allocate", "nodes": [5, 77]}], _QuestBridge())


class _WeaponSetBridge:
    """PoB's answers for weapon-set passives: 5 normal, 6 a keystone, 77/78 weapon-set-only
    siblings under parent 70."""
    NODES = {5: {"can_weapon_set": True}, 6: {"can_weapon_set": False},
             77: {"can_weapon_set": True, "only_weapon_set": True, "parents": [70]},
             78: {"can_weapon_set": True, "only_weapon_set": True, "parents": [70]}}

    def request(self, command, **params):
        if command == "look_quests":
            return {"quest_rewards": [], "weapon_set_only": [{"id": 77, "name": "A"}, {"id": 78, "name": "B"}]}
        assert command == "look_weapon_set"
        return {"weapon_set_count": 2, "nodes": [
            {"id": i, "exists": i in self.NODES, "name": f"n{i}", **self.NODES.get(i, {})} for i in params["ids"]]}


def test_allocate_into_a_weapon_set_writes_pobs_weapon_set_lists(minimal_xml):
    from pob2_mcp.api import Build

    build = Build.loads(minimal_xml)
    done = changes_tools._apply_changes(build, [{"type": "allocate", "nodes": [5, 6], "weapon_set": 1}], _WeaponSetBridge())
    assert done[0]["in_weapon_set"] == [5] and done[0]["main_tree"] == [6]
    assert build.tree.weapon_sets() == {5: 1}
    assert '<WeaponSet1 nodes="5"/>' in build.serialize()
    changes_tools._apply_changes(build, [{"type": "weapon_set", "nodes": [5], "weapon_set": 2}], _WeaponSetBridge())
    assert build.tree.weapon_sets() == {5: 2} and "WeaponSet1" not in build.serialize()
    with pytest.raises(ValueError, match="main tree"):
        changes_tools._apply_changes(build, [{"type": "weapon_set", "nodes": [6], "weapon_set": 1}], _WeaponSetBridge())
    with pytest.raises(ValueError, match="no weapon set 3"):
        changes_tools._apply_changes(build, [{"type": "allocate", "nodes": [5], "weapon_set": 3}], _WeaponSetBridge())
    changes_tools._apply_changes(build, [{"type": "deallocate", "nodes": [5]}])
    assert build.tree.weapon_sets() == {} and "WeaponSet" not in build.serialize()


def test_a_weapon_set_only_passive_replaces_its_sibling_in_the_same_set(minimal_xml):
    from pob2_mcp.api import Build

    build = Build.loads(minimal_xml)
    changes_tools._apply_changes(build, [{"type": "allocate", "nodes": [77], "weapon_set": 1}], _WeaponSetBridge())
    changes_tools._apply_changes(build, [{"type": "allocate", "nodes": [78], "weapon_set": 2}], _WeaponSetBridge())
    done = changes_tools._apply_changes(build, [{"type": "allocate", "nodes": [78], "weapon_set": 1}], _WeaponSetBridge())
    assert done[0]["replaced"] == [77]
    assert build.tree.weapon_sets() == {78: 1} and not build.tree.is_allocated(77)


def test_weapon_set_trials_reach_the_bridge_as_alloc_mode():
    assert evaluate_tools._lua_trial(None, 1, {"allocate": [5], "weapon_set": 2}) == {"add": [5], "alloc_mode": 2}
    with pytest.raises(ValueError, match="1, 2 or 3"):
        evaluate_tools._lua_trial(None, 1, {"allocate": [5], "weapon_set": 4})


class _GemBridge:
    """PoB's gem data for resolve_gem: two gems."""

    def eval(self, code, **_kwargs):
        items = [{"name": n, "gem_id": f"Gem/{n}", "variant_id": n, "skill_id": f"{n}Player", "gem_type": "Spell",
                  "max_level": 20} for n in ("Spark", "Fireball")]
        return {"total": len(items), "next_index": len(items) + 1, "items": items}


@pytest.fixture()
def gem_bridge(monkeypatch):
    from pob2_mcp import live_validate

    monkeypatch.setattr(live_validate, "_gem_cache", live_validate._Cache())
    return _GemBridge()


def test_skill_group_changes(minimal_xml, gem_bridge):
    from pob2_mcp.api import Build
    from pob2_mcp.live_gems import read_skill_groups

    build = Build.loads(minimal_xml)
    done = changes_tools._apply_changes(build, [
        {"type": "add_group", "label": "Clear", "gems": ["Spark"]},
        {"type": "add_group", "gems": ["Spark", {"name": "Fireball", "level": 12, "enabled": False}], "main": True},
        {"type": "set_gem", "group": 1, "index": 1, "enabled": "false", "quality": 20},
        {"type": "set_group", "group": 2, "label": "Boss"},
        {"type": "add_group", "label": "Empty", "enabled": False},
        {"type": "remove_group", "group": 1},
    ], gem_bridge)
    assert done[1]["added"] == 2 and done[1]["gems"] == ["Spark", "Fireball"] and done[1]["main_group"] == 2
    assert done[2]["after"] == {"level": 20, "quality": 20, "enabled": False}
    groups = read_skill_groups(build)
    assert [(g["label"], g["enabled"], g["main"]) for g in groups["groups"]] == [("Boss", True, True), ("Empty", False, False)]
    assert [(g["name"], g["level"], g["enabled"]) for g in groups["groups"][0]["gems"]] == [
        ("Spark", 20, True), ("Fireball", 12, False)]
    with pytest.raises(ValueError, match="true or false"):
        changes_tools._apply_changes(build, [{"type": "set_group", "group": 1, "enabled": "maybe"}], gem_bridge)


class _SkillBridge(_GemBridge):
    """PoB's choices: Spark has parts and stages, the spectre gem a library."""

    MONSTERS = {"priest": {"id": "M/Priest", "name": "Bloodrite Priest"}, "bat": {"id": "M/Bat", "name": "Bat"}}

    def eval(self, code, **_kwargs):
        page = super().eval(code)
        page["items"].append({"name": "Spectre: {0}", "gem_id": "Gem/Spectre", "variant_id": "SummonSpectre",
                              "skill_id": "SummonSpectrePlayer", "gem_type": "Minion", "max_level": 20})
        page["total"], page["next_index"] = 3, 4
        return page

    def request(self, command, **params):
        from pob2_mcp.api import Build
        from pob2_mcp.live_gems import read_skill_groups

        if command == "skill_monster":
            assert params["library"] == "spectre"
            return {"monster": self.MONSTERS[params["name"].lower().split()[-1]]}
        assert command == "skill_options"
        group = read_skill_groups(Build.loads(params["xml"]))["groups"][params["group"] - 1]
        skills = []
        for gem in group["gems"]:
            skill = {"index": len(skills) + 1, "name": gem["name"], "gem": gem["index"], "effect_id": gem["skill_id"],
                     "selected": not skills}
            if gem["name"] == "Spark":
                skill.update(parts=["Projectile", "Explosion"], part=1, stages=1, max_stages=4)
            if gem["skill_id"] == "SummonSpectrePlayer":
                skill["library"] = "spectre"
                if gem.get("minion"):
                    skill["minion_skills"] = ["Claw", "Blood Rite"]
            skills.append(skill)
        return {"groups": [{"index": group["index"], "gems": [g["skill_id"] for g in group["gems"]], "skills": skills}]}


@pytest.fixture()
def skill_bridge(monkeypatch):
    from pob2_mcp import live_validate

    monkeypatch.setattr(live_validate, "_gem_cache", live_validate._Cache())
    return _SkillBridge()


def test_spectre_and_its_skill(minimal_xml, skill_bridge):
    from pob2_mcp.api import Build
    from pob2_mcp.live_gems import read_skill_groups

    build = Build.loads(minimal_xml)
    done = changes_tools._apply_changes(build, [
        {"type": "add_group", "gems": [{"name": "Spectre: Bloodrite Priest", "minion_skill": "rite"}], "full_dps": True},
        {"type": "add_gem", "group": 1, "name": "Summon Spectre", "minion": "Bat", "count": 3},
    ], skill_bridge)
    assert done[0]["gems"] == [{"name": "Spectre: {0}", "minion": {"id": "M/Priest", "name": "Bloodrite Priest"},
                                "minion_skill": "Blood Rite"}]
    xml = build.serialize()
    assert '<Spectre id="M/Priest"/>' in xml and '<Spectre id="M/Bat"/>' in xml
    group = read_skill_groups(build)["groups"][0]
    assert group["include_in_full_dps"] is True
    first, second = group["gems"]
    assert (first["name"], first["minion"], first["minion_skill"]) == ("Spectre: Bloodrite Priest", "M/Priest", 2)
    assert (second["name"], second["minion"], second["count"]) == ("Spectre: Bat", "M/Bat", 3)
    # another monster: the old one's skill choice goes, the library keeps one entry each
    changes_tools._apply_changes(build, [{"type": "set_gem", "group": 1, "index": 1, "minion": "Bat"}], skill_bridge)
    first = read_skill_groups(build)["groups"][0]["gems"][0]
    assert first["minion"] == "M/Bat" and "minion_skill" not in first
    assert build.serialize().count('<Spectre id="M/Bat"/>') == 1


def test_skill_part_and_stages(minimal_xml, skill_bridge):
    from pob2_mcp.api import Build
    from pob2_mcp.live_gems import read_skill_groups

    build = Build.loads(minimal_xml)
    changes_tools._apply_changes(build, [{"type": "add_group", "gems": ["Fireball", "Spark"]}], skill_bridge)
    done = changes_tools._apply_changes(build, [
        {"type": "set_gem", "group": 1, "index": 2, "part": "expl", "stages": 9, "level": 3},
        {"type": "set_group", "group": 1, "skill": "Spark"}], skill_bridge)
    assert done[0]["part"] == "Explosion" and "at most 4" in done[0]["note"] and done[0]["after"]["level"] == 3
    assert done[1]["after"]["skill"] == 2
    gem = read_skill_groups(build)["groups"][0]["gems"][1]
    assert gem["parts"] == {"SparkPlayer": 2} and gem["stages"] == 9
    # the Calcs tab, which explain_stat reads, gets the same choice
    assert '<StatSetCalcsIndex grantedEffect="SparkPlayer" index="2"/>' in build.serialize()
    changes_tools._apply_changes(build, [{"type": "set_gem", "group": 1, "index": 2, "part": 1}], skill_bridge)
    assert build.serialize().count("<StatSetIndex ") == 1
    for change, message in (({"index": 2, "part": 3}, "PoB offers 1: Projectile, 2: Explosion"),
                            ({"index": 1, "part": 1}, "Fireball has no parts"),
                            ({"index": 1, "minion": "Bat"}, "Fireball has no minion")):
        with pytest.raises(ValueError, match=message):
            changes_tools._apply_changes(build, [{"type": "set_gem", "group": 1, **change}], skill_bridge)


def test_choices_are_refused_when_pob_renumbers_the_groups(minimal_xml, skill_bridge):
    from pob2_mcp.api import Build

    build = Build.loads(minimal_xml)
    changes_tools._apply_changes(build, [{"type": "add_group", "gems": ["Spark"]}], skill_bridge)
    answer = skill_bridge.request
    skill_bridge.request = lambda command, **params: {"groups": [
        {**answer(command, **params)["groups"][0], "gems": ["FireballPlayer"]}]}
    with pytest.raises(ValueError, match="renumbers"):
        changes_tools._apply_changes(build, [{"type": "set_gem", "group": 1, "index": 1, "part": 2}], skill_bridge)


def test_flasks_and_charms_switch_on_and_off(fixtures_dir):
    from pob2_mcp import live_edit
    from pob2_mcp.api import Build

    build = Build.load(fixtures_dir / "build-008-huntress-amazon-bow.xml")
    worn = live_edit.flask_states(build)
    slot = next(iter(worn))
    for state in (True, False):
        done = changes_tools._apply_changes(build, [{"type": "flask", "slot": slot.lower(), "active": state}])
        assert done[0]["new"] is state and live_edit.flask_states(build)[slot] is state
    with pytest.raises(Exception, match="no flask or charm"):
        changes_tools._apply_changes(build, [{"type": "flask", "slot": "Helmet", "active": True}])
    with pytest.raises(ValueError, match="true or false"):
        changes_tools._apply_changes(build, [{"type": "flask", "slot": slot}])


def test_lua_trial_gem_level_and_quality(gem_bridge):
    def row(**entry):
        return evaluate_tools._lua_trial(gem_bridge, 1, {"gems": [{"group": 1, "slot": 2, **entry}]})["gems"][0]
    assert row(gem="Spark") == [1, 2, "Gem/Spark"]
    assert row(gem="Spark", level=18) == [1, 2, "Gem/Spark", 18]
    assert row(gem="Spark", quality=20) == [1, 2, "Gem/Spark", False, 20]
    assert row(quality=20) == [1, 2, True, False, 20] and row(level=3) == [1, 2, True, 3]
    assert row(gem=None) == [1, 2, ""]
    for bad, reason in (({}, "give the gem change a gem"), ({"quality": -1}, "whole number"),
                        ({"gem": "Spark", "qualty": 3}, "no qualty")):
        with pytest.raises(ValueError, match=reason):
            row(**bad)


def test_a_trial_can_have_its_own_config(monkeypatch):
    seen, _ = _fake_session(monkeypatch, lambda t: {"CombinedDPS": 150 if t.get("config") else 100})
    monkeypatch.setattr(common, "_request", lambda command, vars, limit: {"options": [
        {"var": v, "type": "check"} for v in vars if v == "conditionMoving"]})
    trials = [{"name": "moving", "config": {"conditionMoving": "yes"}}, {"mods": ["+1 to Strength"]}]
    old = compare_tools.evaluate_many(trials, fields=["CombinedDPS"])
    assert "newer bridge" in old["error"]
    monkeypatch.setattr(common.WhatIf, "trial_keys", ["config", "gem_quality"], raising=False)
    out = compare_tools.evaluate_many(trials, fields=["CombinedDPS"], sort_by="CombinedDPS", verify=1)
    assert "error" not in out, out
    assert seen["evals"][0] == [{"config": {"conditionMoving": True}}, {"mods": ["+1 to Strength"]}]
    assert seen["checks"] == [[{"config": {"conditionMoving": True}}]]
    assert out["results"][0]["name"] == "moving" and out["results"][0]["verified"]["matches"]
    assert "trial 1: PoB has no config option nope" in compare_tools.evaluate_many([{"config": {"nope": 1}}])["error"]


def _spirit_row(index, name, dps, spirit):
    change = {k: {"after": base + c, "change": c} for k, base, c in
              (("CombinedDPS", 100, dps), ("SpiritUnreserved", 30, spirit)) if c}
    return {"index": index, "name": name, "ok": True, "change": change, "stats": {}}


def _spirit_build(monkeypatch, known):
    skills = {"skill_sets": [{"active": True, "groups": [
        {"index": i, "label": "", "enabled": True, "main": i == 1, "gem_count": len(names),
         "gems": [{"name": n, "enabled": True} for n in names]}
        for i, names in enumerate([["Spark"], ["Herald", "Clarity"], ["Banner", "Enduring Legacy"], ["Frost Bomb"]], 1)]}]}
    monkeypatch.setattr(rankings_tools.live_gems, "read_skill_groups", lambda build: skills)
    monkeypatch.setattr(common, "_open_xml", lambda: "<PathOfBuilding2/>")
    monkeypatch.setattr(rankings_tools.Build, "loads", staticmethod(lambda xml: object()))
    monkeypatch.setattr(common, "Bridge", _fake_bridge(lambda c, p: {"gems": known}))


def test_rank_spirit_compares_the_builds_skills_with_new_ones(monkeypatch):
    _spirit_build(monkeypatch, [{"name": n, "reserves": True} for n in ("Herald", "Aura", "Big Aura", "Idle")]
                  + [{"name": "Fireball"}])
    sent = []

    def fake_evaluate(trials, keys, config, **kw):
        assert "SpiritUnreserved" in keys
        sent.append(trials)
        rows = ([_spirit_row(1, "Herald", -30, 30), _spirit_row(2, "Banner", -60, 15), _spirit_row(3, "Frost Bomb", -5, 0)]
                if len(sent) == 1 else
                [_spirit_row(1, "Aura", 60, -30), _spirit_row(2, "Big Aura", 90, -60), _spirit_row(3, "Idle", 0, -30)])
        return {"base": {"CombinedDPS": 100, "SpiritUnreserved": 30}, "rows": rows}

    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_spirit()
    assert "error" not in out, out
    assert [t["name"] for t in sent[0]] == ["Herald", "Banner", "Frost Bomb"]   # not the main skill
    assert sent[0][0]["gems"] == [{"group": 2, "slot": 2, "gem": None}, {"group": 2, "slot": 1, "gem": None}]
    assert sent[1] == [{"name": n, "new_groups": [[n]]} for n in ("Aura", "Big Aura", "Idle")]
    assert [(r["group"], r["spirit"], r["worth"], r["per_spirit"]) for r in out["in_build"]] == [
        (3, 15, 60, 4), (2, 30, 30, 1)]
    assert [(r["skill"], r["per_spirit"], r["fits"]) for r in out["new"]] == [("Aura", 2, True), ("Big Aura", 1.5, False)]
    assert out["spirit_free"] == 30 and out["new_measured"] == 3 and out["new_without_gain"] == 1
    assert "Enduring Legacy" in out["spirit_warning"] and "rank_spirit" in _tool_names()
    _spirit_build(monkeypatch, [{"name": "Herald"}])
    assert "newer bridge" in rankings_tools.rank_spirit()["error"]


def test_rank_supports_by_gain_per_spirit(monkeypatch):
    _spirit_build(monkeypatch, [{"name": n} for n in ("Free", "Costly", "Cheap")])
    monkeypatch.setattr(evaluate_tools, "_evaluate", lambda *a, **k: {
        "base": {"CombinedDPS": 100, "SpiritUnreserved": 30}, "rows": [
            _spirit_row(1, "Free", 50, 0), _spirit_row(2, "Costly", 40, -20), _spirit_row(3, "Cheap", 30, -10)]})
    assert [r["support"] for r in rankings_tools.rank_supports(1)["results"]] == ["Free", "Costly", "Cheap"]
    out = rankings_tools.rank_supports(1, rank_by="per_spirit")
    assert [(r["support"], r["spirit"], r["per_spirit"]) for r in out["results"]] == [("Cheap", 10, 3), ("Costly", 20, 2)]
    assert out["that_reserve_spirit"] == 2 and "rank_by" in rankings_tools.rank_supports(1, rank_by="x")["error"]
