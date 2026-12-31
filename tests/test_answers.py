"""Answers must not claim more than Path of Building said: what a tool reports when PoB leaves
something out, when a search was cut short, and when an edit cannot be measured (no PoB needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pob2_mcp import build_opt, diagnostics, item_labels, legality, live_edit, tree_opt
from pob2_mcp.api import Build
from pob2_mcp.build_diff import describe_diff
from pob2_mcp.live import LiveError
from pob2_mcp.objective import Objective
from pob2_mcp.tools import build as build_tools, checks, common, optimise, rankings, sets, solve

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
JEWEL = "Rarity: RARE\nTest Eye\nRuby\nImplicits: 0\n10% increased Fire Damage"


def _build() -> Build:
    return Build.load(FIXTURES / "full-featured.xml")


# --- jewels on the passive tree ----------------------------------------------------------

def test_a_tree_jewel_is_a_slot():
    build = _build()
    node = build.tree.nodes()[0]
    slot = f"Jewel {node}"
    assert build.items.get_item(slot) is None
    live_edit.set_item(build, slot, JEWEL)
    again = Build.loads(build.serialize())
    assert again.items.get_item(slot).name == "Test Eye"
    assert slot in again.items.worn()
    again.items.clear_slot(slot)
    assert slot not in again.items.worn()


def test_a_jewel_in_a_socket_not_taken_is_refused():
    with pytest.raises(live_edit.EditError, match="not taken"):
        live_edit.set_item(_build(), "Jewel 999999", JEWEL)


# --- differences between builds ----------------------------------------------------------

def _with(change) -> dict:
    a, b = _build(), _build()
    change(b)
    return describe_diff(a, Build.loads(b.serialize()))


def test_diff_sees_tree_jewels_config_and_weapon_sets():
    node = _build().tree.nodes()[0]
    out = _with(lambda b: live_edit.set_item(b, f"Jewel {node}", JEWEL))
    assert out["items"][f"Jewel {node}"]["change"] == "only in b"
    out = _with(lambda b: live_edit.set_config(b, "enemyIsBoss", "Pinnacle"))
    assert out["config"]["enemyIsBoss"]["b"] == "Pinnacle" and not out["identical"]


def test_diff_sees_a_changed_quality():
    def item(quality):
        return JEWEL.replace("Implicits", f"Quality: {quality}\nImplicits")
    a, b = _build(), _build()
    node = a.tree.nodes()[0]
    live_edit.set_item(a, f"Jewel {node}", item(10))
    live_edit.set_item(b, f"Jewel {node}", item(20))
    row = describe_diff(a, b)["items"][f"Jewel {node}"]
    assert row["only_in_a"] == ["Quality: 10"] and row["only_in_b"] == ["Quality: 20"]
    assert "quality" in row["change"]


# --- item text ---------------------------------------------------------------------------

RUNED = ("Rarity: RARE\nTest Edge\nSword\nSockets: S\nRune: Iron Rune\nImplicits: 2\n"
         "{enchant}{rune}20% increased Physical Damage\n{implicit}+5 to Dexterity\n30% increased Physical Damage\n"
         "+10 to Strength")


def test_a_rune_line_without_its_mark_gets_it_back():
    text, notes = item_labels.complete(RUNED.replace("{enchant}{rune}", ""), [RUNED])
    assert "{enchant}{rune}20% increased Physical Damage" in text and "Implicits: 2" in text
    assert notes["restored"]


def test_implicits_follow_a_rune_line_taken_out():
    text, _ = item_labels.complete(RUNED.replace("{enchant}{rune}20% increased Physical Damage\n", ""), [RUNED])
    assert "Implicits: 1" in text


def test_a_changed_rune_name_leaves_the_rest_alone():
    text, _ = item_labels.complete(RUNED.replace("Iron Rune", "Body Rune"), [RUNED])
    assert text == RUNED.replace("Iron Rune", "Body Rune")


class _Unread:
    def __init__(self, reply):
        self.reply = reply

    def request(self, command, **params):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_unread_item_lines_are_named():
    out = item_labels.unread(_Unread({"items": [{"lines": ["7 Bananas"]}, {"lines": []}]}), ["a", "b"])
    assert out[0]["not_read_by_pob"]["lines"] == ["7 Bananas"] and out[1] == {}
    out = item_labels.unread(_Unread(LiveError("old bridge")), ["a"])
    assert "old bridge" in out[0]["not_read_by_pob_unknown"]


# --- warnings and configuration ------------------------------------------------------------

def test_build_warnings_name_lines_and_gems_that_do_nothing(monkeypatch):
    reply = {"warnings": ["You have too many gem groups allocated. Max allowed is 9. You have 10"], "resists": [],
             "reservation": [], "unread_item_lines": [{"slot": "Ring 1", "item": "Loop", "lines": ["7 Bananas"]}],
             "custom_modifiers": [{"enabled": True, "lines": ["x"], "not_read": ["x"]},
                                  {"enabled": False, "lines": ["y"], "not_read": ["y"]}],
             "idle_gems": [{"group": 2, "gem": "Rage", "reason": "cannot_apply"}],
             "granted_groups_counted": [{"group": 3, "granted": "Enduring Legacy", "gems": ["War Banner"]}]}
    monkeypatch.setattr(common, "_request", lambda command, timeout=20.0, **params: dict(reply))
    said = "\n".join(checks.build_warnings()["attention"])
    assert "7 Bananas" in said and "Rage in group 2 does nothing" in said
    assert "custom modifiers, so they do nothing: x" in said and ": y" not in said
    assert "false alarm" in said and "Enduring Legacy" in said


def test_audit_config_shows_what_pob_filled_in(monkeypatch):
    options = [{"var": "enemyLevel", "label": "Level", "section": "Enemy Stats", "applied": 82, "filled_in_by_pob": True},
               {"var": "enemyX", "label": "X", "section": "Enemy Stats"}]

    def request(command, timeout=20.0, **params):
        if params.get("changed_only"):
            return {"total": 0, "options": [], "custom_modifiers": [{"lines": ["x"], "not_read": ["x"]}]}
        return {"total": 2, "options": options}
    monkeypatch.setattr(common, "_request", request)
    out = checks.audit_config()
    assert out["enemy"] == [{"var": "enemyLevel", "label": "Level", "value": 82, "is_default": True,
                             "filled_in_by_pob": True}]
    assert out["custom_modifiers"][0]["not_read"] == ["x"]


def test_flags_explain_an_item_granted_group():
    flags = {"warnings": ["You have too many gem groups allocated. Max allowed is 9. You have 10"],
             "granted_groups_counted": [{"group": 3, "granted": "Enduring Legacy", "gems": ["War Banner"]}]}
    assert "false alarm" in legality.lines(flags)[1]


def test_an_unknown_stat_is_not_silently_dropped():
    out = common._unknown_stats({"CritChance": 5.0, "Life": 1.0}, ["Life", "CritChanse", "Minion.*"])
    assert set(out["not_in_pobs_output"]["stats"]) == {"CritChanse", "Minion.*"}
    assert "CritChance" in out["not_in_pobs_output"]["stats"]["CritChanse"]["similar"]
    assert common._unknown_stats({"Life": 1.0}, ["Life"]) == {}


# --- searches cut short --------------------------------------------------------------------

class _Slow:
    groups = [{"index": 1, "enabled": True, "gems": [{"name": "Spark", "support": False},
                                                     {"name": "Old", "support": True}]}]
    points: dict = {}

    def __init__(self, clock):
        self.clock, self.calls = clock, 0

    def eval(self, trials):
        self.clock[0] += len(trials)  # a second per trial
        self.calls += len(trials)
        return [{"ok": True, "out": {"CombinedDPS": 100.0}} for _ in trials]


def test_the_first_measurement_keeps_to_its_time(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tree_opt.time, "monotonic", lambda: clock[0])
    objective = Objective.parse("CombinedDPS", None, None)
    tree = tree_opt.Settings(objective, 0, 0, 4, ["Normal"])
    settings = build_opt.Settings(objective, tree, passives=False, deadline=400.0)
    settings.measure_until = 200.0
    catalog = build_opt.Catalog([{"name": f"S{i}", "gem_id": str(i)} for i in range(1000)],
                                {"Ring 1": [{"name": f"R{i}", "text": "x"} for i in range(500)]})
    wi = _Slow(clock)
    catalog.prepare(wi, objective, {"CombinedDPS": 100.0}, settings)
    assert clock[0] <= 210
    assert catalog.measured["supports"] + catalog.not_measured["supports"] == 1000
    assert catalog.measured["uniques"] > 0 and catalog.not_measured["uniques"] > 0
    said = optimise._stopped(400, [], catalog.not_measured)["stopped_early"]
    assert "not measured at all" in said and "supports" in said


def test_a_search_cut_short_does_not_say_nothing_helps():
    assert "does not say that there is none" in optimise._no_result([], True, "change", "builds")
    assert optimise._no_result([], False, "change", "builds").startswith("PoB found no change")
    answer = {"results": [], "stopped_early": "x"}
    build_tools._apply_winner(answer, 1)
    assert "ran out of time" in answer["applied"]["error"]


# --- Spirit ----------------------------------------------------------------------------------

LEGACY = [{"enabled": True, "gems": [{"name": "Enduring Legacy", "enabled": True}, {"name": "War Banner"}]}]


def test_spirit_is_judged_by_the_games_number():
    base = {"SpiritUnreserved": 50.0}
    offset, said = rankings._game_spirit(base, 10, LEGACY)
    assert offset == -40 and said["spirit"]["pob_free"] == 50 and "Enduring Legacy" in said["spirit_warning"]
    limit = optimise._auto_limits(base, True, False, offset)[-1]
    objective = Objective.parse("CombinedDPS", None, None)
    objective.limits = [limit]
    assert objective.breaks({"SpiritUnreserved": 30.0}, base)      # 10 short in game
    assert not objective.breaks({"SpiritUnreserved": 45.0}, base)  # 5 left in game
    assert rankings._game_spirit(base, None, []) == (0.0, {})
    assert "Give spirit_free" in rankings._game_spirit(base, None, LEGACY)[1]["spirit_warning"]


def test_spirit_free_needs_the_requirements_limit():
    assert "keep_requirements" in optimise.optimize_tree(spirit_free=5, keep_requirements=False)["error"]


# --- what PoB does not count -------------------------------------------------------------------

def test_gems_pob_does_not_count_are_named():
    assert [r["gem"] for r in diagnostics.gem_notes(["time of need", "Spark"])] == ["Time of Need"]
    assert [r["gem"] for r in diagnostics.gem_notes(["War Banner"], _build())] == ["War Banner"]
    assert diagnostics.gem_notes(["War Banner"], object()) == []


def test_a_metric_that_is_zero_or_per_use_is_pointed_out():
    objective = Objective.parse("CombinedDPS", None, None)
    assert "MinionDPS" in rankings._metric_note("CombinedDPS", objective, {"CombinedDPS": 0})
    assert "one use" in rankings._metric_note("CombinedDPS", objective, {"CombinedDPS": 5, "TotalDPS": 50})
    assert rankings._metric_note("CombinedDPS", objective, {"CombinedDPS": 50, "TotalDPS": 50}) == ""


def test_the_gem_group_gap_says_which_group_may_not_count():
    class Drops:
        groups, main = {}, 1

        def rows(self, _):
            return []
    limit = {"count": 10, "allowed": 9, "counted": [3],
             "granted": [{"group": 3, "granted": "Enduring Legacy", "gems": ["War Banner"]}]}
    assert "false alarm" in solve._gem_group_gap(Drops(), limit)["check_first"]


# --- edits whose numbers cannot be read ----------------------------------------------------------

def test_a_failed_calculation_after_an_edit_keeps_the_undo_step(monkeypatch):
    state = {"xml": "old"}
    pushed = []

    class Session:
        def __init__(self, expect=""):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def info(self):
            return type("Info", (), {"raw": {}, "file": "x.xml", "name": "x"})()

        def read_xml(self):
            return state["xml"]

    def fail():
        raise LiveError("PoB closed")

    monkeypatch.setattr(sets, "LiveSession", Session)
    monkeypatch.setattr(common, "_guard", lambda: None)
    monkeypatch.setattr(sets.undo, "push", lambda xml, **kw: pushed.append(xml))
    answer = sets._edit("", {}, lambda session: ({"done": "yes"}, fail))
    assert pushed == ["old"] and answer["done"] == "yes" and "the change was made" in answer["stats_error"]

    def half(session):
        state["xml"] = "new"
        raise LiveError("PoB closed")
    with pytest.raises(RuntimeError, match="undo_edit restores it"):
        sets._edit("", {}, half)
    assert pushed == ["old", "old"]  # the build as it was before


def test_far_over_the_gem_group_limit_is_no_false_alarm():
    granted = [{"group": 3, "granted": "Enduring Legacy", "gems": ["War Banner"]}]
    line = "You have too many gem groups allocated. Max allowed is 9. You have 16 non-item/non-granted gem groups"
    said = legality.lines({"warnings": [line], "granted_groups_counted": granted})[1]
    assert "false alarm" not in said and "over the limit without that too" in said


def test_audit_config_measures_what_has_no_source(monkeypatch):
    rows = [{"var": "buffOnslaught", "label": "Onslaught?", "value": True, "used_by": [{"from": "x", "line": "y"}]},
            {"var": "conditionEnemyShocked", "label": "Shocked?", "value": True, "ailment": "Shock"},
            {"var": "multiplierRage", "label": "Rage:", "value": 10},
            {"var": "conditionEnemyMaimed", "label": "Maimed?", "value": True, "sources": [{"from": "x", "line": "Maim"}]}]
    seen = []

    def evaluated(trials, *_a, **_k):
        seen.extend(t["config"] for t in trials)
        return {"base": {"CombinedDPS": 100.0}, "rows": [
            {"ok": True, "change": {"CombinedDPS": {"after": 90.0, "change": -10.0}}} for _ in trials]}
    monkeypatch.setattr(common, "_request", lambda command, **p: {
        "checked": rows, "not_checked": [{"var": "conditionMoving", "label": "Moving?", "value": True}]})
    monkeypatch.setattr(checks, "_ailment_chances", lambda ailments: {"Shock": "group 1: Spark"})
    monkeypatch.setattr(checks.evaluate_tools, "_evaluate", evaluated)
    out = checks._config_sources()
    assert [r["var"] for r in out["no_source"]] == ["buffOnslaught", "multiplierRage"]
    assert out["no_source"][0]["only_used_by"] and out["no_source"][0]["without"]["CombinedDPS"]["before"] == 100.0
    assert seen == [{"buffOnslaught": False}, {"multiplierRage": 0}, {"buffOnslaught": False, "multiplierRage": 0}]
    assert out["without_all"]["CombinedDPS"]["after"] == 90.0
    assert {r["var"] for r in out["found"]} == {"conditionEnemyShocked", "conditionEnemyMaimed"}
    assert out["depends_on_play"][0]["var"] == "conditionMoving"
