"""Goals and limits: weighted scores and conditions over PoB's own numbers."""

import pytest

from pob2_mcp.tools import common, evaluate as evaluate_tools, rankings as rankings_tools
from pob2_mcp.objective import Objective

BASE = {"CombinedDPS": 1000.0, "TotalEHP": 5000.0, "Life": 3000.0, "MissingFireResist": 0.0,
        "MissingColdResist": 6.0, "MissingLightningResist": 0.0, "ManaCost": 20.0, "Mana": 100.0}


def checked(**kw):
    objective = Objective.parse(kw.pop("metric", "CombinedDPS"), kw.get("goals"), kw.get("limits"))
    objective.check(BASE)
    return objective


def test_without_goals_or_limits_nothing_changes():
    objective = Objective.parse("CombinedDPS")
    assert not objective.active
    assert objective.keys(["Life"]) == ["CombinedDPS", "Life"]
    assert objective.score({"CombinedDPS": 1100.0}, BASE) == 100.0


def test_goals_weigh_percent_changes():
    objective = checked(goals={"CombinedDPS": 1, "TotalEHP": 0.5, "ManaCost": -1})
    # +10% DPS, -4% EHP at half weight, +5% mana cost counted against
    assert objective.score({"CombinedDPS": 1100.0, "TotalEHP": 4800.0, "ManaCost": 21.0}, BASE) == 3.0
    assert objective.score({}, BASE) == 0.0
    assert objective.keys(["Life"]) == ["CombinedDPS", "TotalEHP", "ManaCost", "Life"]


def test_limits_absolute_relative_stat_and_capped():
    objective = checked(limits=[{"stat": "Life", "at_least": 2900}, {"stat": "TotalEHP", "max_drop_percent": 5},
                                {"stat": "ManaCost", "at_most": "Mana"}, {"capped": "elemental"}])
    assert [b["limit"] for b in objective.breaks({"Life": 2800.0, "TotalEHP": 4700.0, "ManaCost": 120.0,
                                                  "MissingFireResist": 3.0}, BASE)] == [
        "Life at least 2900", "TotalEHP may drop at most 5%", "ManaCost at most Mana",
        "Fire resistance capped"]
    assert objective.breaks({"TotalEHP": 4760.0}, BASE) == []


def test_a_limit_broken_now_only_must_not_get_worse():
    objective = checked(limits=[{"capped": ["cold"]}])
    summary = objective.summary(BASE)
    assert summary["already_broken"][0]["limit"] == "Cold resistance capped"
    assert objective.breaks({}, BASE) == []
    assert objective.breaks({"MissingColdResist": 2.0}, BASE) == []
    assert objective.breaks({"MissingColdResist": 7.0}, BASE)[0]["needed"] == 6.0


@pytest.mark.parametrize("goals, limits, message", [
    ({"CombinedDPS": "x"}, None, "must be a number"),
    ({"CombinedDPS": 0}, None, "at least one stat"),
    (None, [{"stat": "Life"}], "needs one of"),
    (None, [{"stat": "Life", "atleast": 1}], "unknown key"),
    (None, [{"capped": "purple"}], "not Fire"),
    (None, [{"stat": "Life", "max_drop": -1}], "0 or more"),
    (None, ["Life"], "must be an object"),
])
def test_bad_goals_and_limits_are_refused(goals, limits, message):
    with pytest.raises(ValueError, match=message):
        Objective.parse("CombinedDPS", goals, limits)


def test_stats_pob_does_not_report_or_zero_goals_are_refused():
    with pytest.raises(ValueError, match="no stat Nope"):
        checked(limits=[{"stat": "Nope", "at_least": 1}])
    with pytest.raises(ValueError, match="is 0"):
        Objective.parse("x", {"Zero": 1}).check({"Zero": 0})


def test_rank_passives_with_goals_and_limits(monkeypatch):
    nodes = [{"id": n, "name": name, "type": "Notable", "points_needed": 1} for n, name in
             [(1, "Glass"), (2, "Even"), (3, "Tank")]]

    class FakeBridge:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def request(self, command, **params):
            if command == "look_passives":
                return {"passives": nodes}
            return {"paths": [{"path": [{"id": int(n)}]} for n in params["nodes"]]}

    sent = {}

    def fake_evaluate(trials, fields=None, config=None, objective=None, **kw):
        sent.update(fields=fields, objective=objective)
        base = {"CombinedDPS": 100.0, "TotalEHP": 1000.0}
        objective.check(base)
        outs = {"Glass": {"CombinedDPS": 130.0, "TotalEHP": 800.0},
                "Even": {"CombinedDPS": 110.0, "TotalEHP": 1000.0},
                "Tank": {"CombinedDPS": 100.0, "TotalEHP": 1300.0}}
        rows = []
        for i, trial in enumerate(trials, 1):
            stats = outs[trial["name"]]
            row = {"index": i, "name": trial["name"], "ok": True, "stats": stats,
                   "change": {k: {"after": v, "change": v - base[k]} for k, v in stats.items() if v != base[k]}}
            evaluate_tools._judge(row, stats, base, objective)
            rows.append(row)
        return {"base": base, "rows": rows, "objective": objective.summary(base)}

    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(evaluate_tools, "_evaluate", fake_evaluate)
    out = rankings_tools.rank_passives(goals={"CombinedDPS": 1, "TotalEHP": 0.5},
                               limits=[{"stat": "TotalEHP", "max_drop_percent": 5}])
    assert "error" not in out, out
    assert sent["fields"][:2] == ["CombinedDPS", "TotalEHP"]
    assert "metric" not in out and out["objective"]["goals"] == {"CombinedDPS": 1, "TotalEHP": 0.5}
    assert [(r["name"], r["score"]) for r in out["results"]] == [("Tank", 15.0), ("Even", 10.0), ("Glass", 20.0)]
    assert out["results"][2]["meets_limits"] is False and out["results"][2]["breaks"][0]["value"] == 800.0
    assert "gain" not in out["results"][0]


def test_infinite_damage_never_ranks_first():
    base = {"FullDPS": 100.0, "Life": 50.0, "FireMaximumHitTaken": 10.0}
    objective = Objective.parse("FullDPS")
    objective.check(base)
    assert objective.full_dps and objective.score({"FullDPS": float("inf")}, base) == float("-inf")
    assert objective.endless == ["FullDPS"]
    weighted = Objective.parse(None, {"FullDPS": 1, "Life": 1})
    weighted.check(base)
    assert weighted.score({"FullDPS": float("inf"), "Life": 60.0}, base) == float("-inf")
    # being immune to a damage type is a real answer
    hit = Objective.parse("FireMaximumHitTaken")
    hit.check(base)
    assert hit.score({"FireMaximumHitTaken": float("inf")}, base) == float("inf") and not hit.full_dps
    with pytest.raises(ValueError, match="infinite FullDPS"):
        Objective.parse("FullDPS").check({"FullDPS": float("inf")})


def test_rankings_set_infinite_damage_aside():
    rows = [{"ok": True, "stats": {"FullDPS": float("inf")}, "change": {"FullDPS": {"change": float("inf")}}},
            {"ok": True, "stats": {"FullDPS": 120.0}, "change": {"FullDPS": {"change": 20.0}}}]
    out = rankings_tools._rank_rows({"base": {"FullDPS": 100.0}, "rows": rows}, "FullDPS", Objective.parse("FullDPS"))
    assert out["rows"][0]["ok"] is False and "infinite FullDPS" in out["rows"][0]["error"]
    assert out["rows"][1]["ok"] is True


def test_the_mapping_goal_drops_stats_the_build_does_not_have():
    objective = Objective.parse("CombinedDPS", {"mapping": 2, "TotalEHP": 1, "ProjectileCount": 1})
    assert objective.goals["CombinedDPS"] == 2 and objective.goals["ProjectileCount"] == 1
    base = {"CombinedDPS": 100.0, "TotalEHP": 1000.0, "ProjectileCount": 2, "ChainMax": 0,
            "EffectiveMovementSpeedMod": 1.0}
    objective.check(base)
    assert sorted(objective.left_out) == ["AreaOfEffectRadiusMetres", "ChainMax"]
    assert objective.score({"CombinedDPS": 110.0}, base) == 20.0
    assert objective.summary(base)["left_out"]["stats"] == objective.left_out


def test_the_mapping_goal_needs_at_least_one_of_its_stats():
    objective = Objective.parse(None, {"mapping": 1})
    with pytest.raises(ValueError, match="mapping"):
        objective.check({})
