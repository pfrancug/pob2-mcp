"""leveling_plan's ordering on a toy tree (a fake what-if session whose 'calculator' sums
node values; the real one is PoB's), and the Party tab text moved between build files."""

from __future__ import annotations

import pytest

from pob2_mcp import level_plan, party
from pob2_mcp.api import Build
from pob2_mcp.objective import Objective
from pob2_mcp.tools import common, optimise

#   start(1) - 2 - 3 - 4(notable, 50)          2, 3: travel, worth nothing
#              |
#              5(5)                             a cheap leaf next to the start
#   1 - 6(1) - 7(1) - 8(1) - 9(1)               a long weak arm
EDGES = [(1, 2), (2, 3), (3, 4), (2, 5), (1, 6), (6, 7), (7, 8), (8, 9)]
VALUES = {4: 50, 5: 5, 6: 1, 7: 1, 8: 1, 9: 1}


def _links():
    links = {}
    for a, b in EDGES:
        links.setdefault(a, []).append(b)
        links.setdefault(b, []).append(a)
    return links


class FakeWhatIf:
    def __init__(self):
        self.alloc = {1, 2, 3, 4, 5, 6, 7, 8, 9}
        self.base = self._stats(self.alloc)
        self.links = _links()

    @staticmethod
    def _stats(alloc):
        return {"CombinedDPS": float(sum(VALUES.get(n, 0) for n in alloc))}

    def _orphans(self, gone):
        left = self.alloc - set(gone)
        seen, todo = {1}, [1]
        while todo:
            n = todo.pop()
            for m in self.links[n]:
                if m in left and m not in seen:
                    seen.add(m)
                    todo.append(m)
        return sorted(left - seen)

    def eval(self, trials):
        out = []
        for t in trials:
            orphaned = self._orphans(t["remove"])
            row = {"ok": True, "out": self._stats(self.alloc - set(t["remove"]) - set(orphaned))}
            if orphaned:
                row["orphaned"] = orphaned
            out.append(row)
        return out

    def apply(self, change):
        self.alloc -= set(change["remove"])
        self.base = self._stats(self.alloc)


def test_branches_follow_travel_passives_to_the_fork():
    alive = set(range(1, 10))
    chains = level_plan.branches(alive, _links(), alive - {1})
    assert [4, 3] in chains          # stops at 2, which has three neighbours
    assert [5] in chains
    assert [9, 8, 7, 6] in chains    # runs to the start, which is not orderable


def test_peel_orders_best_value_per_point_first_and_keeps_the_tree_connected():
    wi = FakeWhatIf()
    links = _links()
    orderable = set(range(2, 10))
    removed, trials, left = level_plan.peel(wi, Objective.parse("CombinedDPS"), links, orderable, set(links))
    assert left == [] and trials > 0
    steps = [list(reversed(u["nodes"])) for u in reversed(removed)]
    flat = [n for s in steps for n in s]
    assert sorted(flat) == list(range(2, 10))
    # the notable branch (50 over 3 points) beats the cheap leaf (5) and the weak arm (1 each)
    assert flat.index(4) < flat.index(5) < flat.index(9)
    # every prefix of the order is connected to the start
    have = {1}
    for n in flat:
        assert any(m in have for m in links[n])
        have.add(n)


def test_checkpoint_levels():
    assert level_plan.checkpoint_levels(None, 35) == [10, 20, 30, 35]
    assert level_plan.checkpoint_levels([50, 5], 40) == [5, 40]


class LeveledPoB:
    """A build at level 9 with the toy tree: one level per passive. Below level 5 the arm 6-9
    is worth most, above it the notable 4; with its items on it always has damage, without
    them (they need level 5) none."""

    def __init__(self):
        self.checks = []

    def check(self, **p):
        self.checks.append(p)
        return {"xml": p, "stats": {"Life": 1}}

    def session(self, p):
        early, bare = p["level"] < 5, p["level"] < 5 and p["items"]
        wi = FakeWhatIf()
        worth = {4: 1, 5: 1, 6: 9, 7: 9, 8: 9, 9: 9} if early else VALUES
        wi._stats = lambda alloc: {"CombinedDPS": 0.0 if bare else 1.0 + sum(worth.get(n, 0) for n in alloc)}
        wi.alloc -= set(p["remove"])
        wi.base = wi._stats(wi.alloc)
        wi.level = lambda: {"required_level": len(wi.alloc), "points_used": len(wi.alloc) - 1}
        wi.close = lambda: None
        return wi


def _make(levels, **kwargs):
    pob = LeveledPoB()
    tree = {"nodes": [{"id": n, "links": around, "fixed": n == 1} for n, around in _links().items()]}
    return pob, level_plan.make("<own/>", tree, levels, Objective.parse("CombinedDPS"), pob.session, pob.check, **kwargs)


def test_each_checkpoint_is_ordered_at_its_own_level_without_refunds():
    pob, plan = _make([4, 6, 9])
    by_level = {row["level"]: row for row in plan["checkpoints"]}
    assert [row["level"] for row in plan["checkpoints"]] == [4, 6, 9]
    assert by_level[9]["have"] == set(range(1, 10)) and by_level[9]["steps"] == len(plan["order"])
    # at level 6 the notable stays (50); at level 4 what is left of the arm is worth more
    assert 4 in by_level[6]["have"] and 4 not in by_level[4]["have"] and 6 in by_level[4]["have"]
    assert by_level[4]["have"] < by_level[6]["have"] < by_level[9]["have"]
    assert all(len(by_level[lv]["have"]) <= lv for lv in by_level)
    have, last = {1}, 0
    for unit in plan["order"]:
        for n in unit["nodes"]:
            assert any(m in have for m in _links()[n])
            have.add(n)
        assert unit["required_level"] == len(have) >= last
        last = len(have)
        assert unit["measured_at"] == (4 if len(have) <= 6 else 6)
    assert plan["start_level"] == 1 and plan["anchored"] == []


def test_a_checkpoint_starts_a_branch_it_cannot_afford_yet():
    _, plan = _make([6, 7, 9])
    by_level = {row["level"]: row["have"] for row in plan["checkpoints"]}
    assert [len(by_level[level]) for level in (6, 7, 9)] == [6, 7, 9]  # every point is spent


def test_a_checkpoint_without_damage_is_ordered_with_the_builds_items():
    pob, plan = _make([4, 9])
    assert "whatever level they need" in plan["checkpoints"][0]["ordered_with"]
    # the checkpoint's own numbers still leave the items off
    assert pob.checks[-1]["items"] is True and "export" not in pob.checks[-1]
    _, plan = _make([6, 9])
    assert "without those that need a higher level" in plan["checkpoints"][0]["ordered_with"]


def test_a_checkpoint_wears_the_item_set_of_its_level():
    pob, plan = _make([4, 6, 9], gear=lambda level: "<leveling/>" if level < 6 else "<own/>")
    worn = [(c["level"], c["xml"], c["items"]) for c in pob.checks if "export" not in c]
    assert worn == [(9, "<own/>", True), (6, "<own/>", True), (4, "<leveling/>", True)]
    assert "items of the leveling set, whatever level they need" in plan["checkpoints"][0]["ordered_with"]
    assert level_plan.gear_for({10: "a", 30: "b"}, 29) == "a"
    assert level_plan.gear_for({10: "a", 30: "b"}, 30) == "b"
    assert level_plan.gear_for({10: "a"}, 9) is None


def test_leveling_sets_are_found_in_the_open_build(monkeypatch):
    known = [{"id": 1, "name": "Endgame", "active": True}, {"id": 2, "name": "Act 1"}]
    monkeypatch.setattr(common, "_request", lambda command: {"items": known})
    assert optimise._leveling_sets({"1": "act 1", "60": 1}) == {1: known[1], 60: known[0]}
    assert optimise._leveling_sets(None) == {}
    assert "not a character level" in optimise.leveling_plan(item_sets={"early": "Act 1"})["error"]


#   20 (ascendancy start) - 21 - 22(30)
#                         \\ 23 - 24(10)
ASCENDANCY = {20: [21, 23], 21: [20, 22], 22: [21], 23: [20, 24], 24: [23]}


class AscendedPoB(LeveledPoB):
    def session(self, p):
        wi = FakeWhatIf()
        wi.links = {**_links(), **ASCENDANCY}
        wi.alloc = set(wi.links) - set(p["remove"])
        wi._stats = lambda alloc: {"CombinedDPS": 1.0 + sum({**VALUES, 22: 30, 24: 10}.get(n, 0) for n in alloc)}
        wi._orphans = lambda gone: sorted(n for n in wi.alloc - set(gone) if n > 20
                                          and not any(m == 20 or m in wi.alloc - set(gone) for m in wi.links[n]))
        wi.base = wi._stats(wi.alloc)
        wi.level = lambda: {"required_level": len([n for n in wi.alloc if n < 20]),
                            "points_used": len([n for n in wi.alloc if 1 < n < 20]),
                            "ascendancy_points": len([n for n in wi.alloc if n > 20])}
        wi.close = lambda: None
        return wi


def _ascend(levels, trials):
    pob = AscendedPoB()
    tree = {"nodes": [{"id": n, "links": around, "fixed": n in (1, *ASCENDANCY), "ascendancy": n > 20}
                      for n, around in {**_links(), **ASCENDANCY}.items()]}
    return level_plan.make("<own/>", tree, levels, Objective.parse("CombinedDPS"), pob.session, pob.check,
                           trials_at=trials)


def test_ascendancy_passives_come_with_their_trial():
    plan = _ascend([3, 5, 9], [4, 7])
    have = {row["level"]: {n for n in row["have"] if n > 20} for row in plan["checkpoints"]}
    assert have == {3: set(), 5: {21, 22}, 9: {21, 22, 23, 24}}
    assert [(n, unit["trial"], unit["trial_level"]) for unit in plan["ascendancy"] for n in unit["nodes"]] == [
        (21, 1, 4), (22, 1, 4), (23, 2, 7), (24, 2, 7)]
    assert [row["ascended"] for row in plan["checkpoints"]] == [0, 1, 2]
    assert plan["ascendancy_left"] == []
    assert {n for unit in plan["order"] for n in unit["nodes"]} == set(range(2, 10))


def test_ascendancy_stays_without_trials_and_unpaid_points_have_no_level():
    plan = _ascend([3, 9], [])
    assert plan["ascendancy"] == [] and all(set(ASCENDANCY) <= row["have"] for row in plan["checkpoints"])
    plan = _ascend([5, 9], [4])
    assert [unit["trial_level"] for unit in plan["ascendancy"]] == [4, None]


def test_trial_levels_are_checked():
    assert level_plan.trial_levels(None, 8) == []
    assert level_plan.trial_levels([24, 40], 8) == [24, 40]
    for bad in ([40, 24], [0], [1, 2, 3, 4, 5]):
        with pytest.raises(level_plan.PlanError):
            level_plan.trial_levels(bad, 8)


def test_goals_that_drop_to_zero_do_not_break_the_order():
    wi = FakeWhatIf()
    removed, _, left = level_plan.peel(wi, Objective.parse(None, {"CombinedDPS": 1}), _links(),
                                       set(range(2, 10)), set(_links()))
    assert left == [] and round(sum(u["loss"] for u in removed), 2) == 100


def test_party_sections_are_written_verbatim_and_replace_the_old_ones(minimal_xml):
    build = Build.loads(minimal_xml)
    text = "Discipline\n153\n104|Skill:DisciplinePlayer|EnergyShieldTotal|BASE|-|-|type=GlobalEffect\n---"
    party.set_imported(build, [{"name": "Aura", "text": text}, {"name": "Curse", "text": "--- Curse Limit ---\n2"}])
    again = Build.loads(build.to_xml())
    assert party.imported(again) == [{"name": "Aura", "text": text},
                                     {"name": "Curse", "text": "--- Curse Limit ---\n2"}]
    change = party.set_imported(again, [{"name": "EnemyMods", "text": "FireResist\n-40|x|FireResist|BASE|-|-|-"}])
    assert change == {"party_before": ["Aura", "Curse"], "party_after": ["EnemyMods"]}
    assert [s["name"] for s in party.imported(Build.loads(again.to_xml()))] == ["EnemyMods"]
    party.set_imported(again, [])
    assert party.imported(Build.loads(again.to_xml())) == []
