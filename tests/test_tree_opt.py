"""optimize_tree's search on a toy tree: a fake what-if session whose 'calculator' sums
node values (the real one is PoB's; this only checks the search's decisions)."""

from __future__ import annotations

from collections import deque

import pytest

from pob2_mcp.api import Build
from pob2_mcp.objective import Objective
from pob2_mcp.tools.changes import _apply_changes
from pob2_mcp import legality, tree_opt

#        start(1) - 2 - 3 - 4(notable, 50)
#                  \
#                   5(10) - 6(notable, 30)
#        1 - 7(1) (allocated, weak) - 8(1) (allocated, hangs off 7)
EDGES = [(1, 2), (2, 3), (3, 4), (2, 5), (5, 6), (1, 7), (7, 8)]
VALUES = {2: 1, 3: 1, 4: 50, 5: 10, 6: 30, 7: 1, 8: 1}
TYPES = {4: "Notable", 6: "Notable"}
ATTRIBUTE_NODES = {3}


class FakeWhatIf:
    def __init__(self, allocated=(1, 2, 7, 8), max_points=100):
        self.alloc = set(allocated)
        self.attr = {}
        self.links = {}
        for a, b in EDGES:
            self.links.setdefault(a, set()).add(b)
            self.links.setdefault(b, set()).add(a)
        self.max_points = max_points
        self.base = self._stats(self.alloc, self.attr)
        self.applied = []

    @property
    def points(self):
        return {"normal_used": len(self.alloc) - 1, "normal_max": self.max_points}

    def _stats(self, alloc, attr):
        dps = sum(VALUES.get(n, 0) for n in alloc)
        dex = sum(5 for n in alloc if n in ATTRIBUTE_NODES and attr.get(str(n)) == "Dexterity")
        return {"CombinedDPS": float(dps + dex), "Life": 100.0 - (10 if 6 in alloc else 0)}

    def _path(self, target, alloc):
        seen, queue = {target: None}, deque([target])
        while queue:
            n = queue.popleft()
            for m in self.links.get(n, ()):
                if m in seen:
                    continue
                seen[m] = n
                if m in alloc:
                    path, step = [], n
                    while step is not None:
                        path.append(step)
                        step = seen[step]
                    return path, m
                queue.append(m)
        return None, None

    def _orphans(self, alloc, gone):
        keep, queue = {1}, deque([1])
        while queue:
            n = queue.popleft()
            for m in self.links.get(n, ()):
                if m in alloc and m not in gone and m not in keep:
                    keep.add(m)
                    queue.append(m)
        return [n for n in alloc if n not in keep and n not in gone]

    def tree(self, max_cost=0, types=None, nodes=None):
        reach = []
        for n in VALUES:
            if n in self.alloc:
                continue
            path, anchor = self._path(n, self.alloc)
            if path and len(path) <= max_cost:
                reach.append({"id": n, "name": f"n{n}", "type": TYPES.get(n, "Normal"), "path": path,
                              "attr": [p for p in path if p in ATTRIBUTE_NODES], "anchors": [anchor]})
        allocated = [{"id": n, "name": f"n{n}", "type": TYPES.get(n, "Normal"), "removable": n != 1}
                     for n in sorted(self.alloc) if n != 1]
        wanted = []
        for ref in nodes or []:
            ids = [int(ref)] if str(ref).isdigit() else [n for n in VALUES if f"n{n}" == ref]
            entries = []
            for n in ids:
                entry = {"id": n, "name": f"n{n}", "allocated": n in self.alloc}
                if n not in self.alloc:
                    entry["path"], anchor = self._path(n, self.alloc)
                    entry["attr"] = [p for p in entry["path"] or [] if p in ATTRIBUTE_NODES]
                entries.append(entry)
            wanted.append({"ref": ref, "nodes": entries})
        return {"reach": reach, "allocated": allocated, "wanted": wanted, "points": self.points}

    def _after(self, change):
        alloc, attr = set(self.alloc), dict(self.attr)
        orphans = []
        if change.get("remove"):
            gone = set(change["remove"])
            orphans = self._orphans(alloc, gone)
            alloc -= gone | set(orphans)
        alloc |= set(change.get("add") or [])
        attr.update(change.get("attributes") or {})
        return alloc, attr, orphans

    def eval(self, trials):
        out = []
        for t in trials:
            alloc, attr, orphans = self._after(t)
            row = {"ok": True, "out": self._stats(alloc, attr)}
            if orphans:
                row["orphaned"] = [{"id": n, "name": f"n{n}"} for n in orphans]
            out.append(row)
        return out

    def apply(self, change):
        self.alloc, self.attr, _ = self._after(change)
        self.applied.append(change)
        self.base = self._stats(self.alloc, self.attr)
        return self.base

    def export(self):
        return "xml"


def settings(**kw):
    objective = Objective.parse(kw.pop("metric", "CombinedDPS"), kw.pop("goals", None), kw.pop("limits", None))
    args = dict(budget=0, respec=0, max_path_cost=4, types=["Normal", "Notable", "Keystone"])
    args.update(kw)
    return tree_opt.Settings(objective, **args)


def run(wi, s, seed=None):
    s.objective.check(wi.base)
    tree_opt.resolve(wi, s)
    return tree_opt.Run(wi, s, wi.base, lambda xml: wi).run(seed)


def test_spends_points_on_best_gain_per_point():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=2))
    # path 3-4 gives 51 for 2 points (25.5 per point); 5-6 gives 40 (20 per point)
    assert [s["node"] for s in done.steps] == [4]
    assert done.used == 2


def test_stops_when_points_run_out_and_avoid_is_respected():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=3, avoid=["n4"]))
    assert all(4 not in s["allocate"] for s in done.steps)
    assert [s["node"] for s in done.steps] == [6, 3]


def test_attribute_variant_is_chosen_when_it_helps():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=2))
    assert done.steps[0]["attributes"] == {"3": "Dexterity"}


def test_limit_blocks_a_step():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=4, limits=[{"stat": "Life", "at_least": 100}]))
    assert all(6 not in s["allocate"] for s in done.steps)


def test_require_comes_first_and_counts_against_points():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=2, require=["n6"]))
    assert done.steps[0]["kind"] == "require" and done.steps[0]["node"] == 6
    assert done.used == 2 and len(done.steps) == 1
    with pytest.raises(tree_opt.SearchError):
        run(FakeWhatIf(), settings(budget=1, require=["n6"]))


def test_respec_swaps_weak_points_for_better_ones():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=0, respec=2))
    assert done.steps and done.steps[0]["kind"] == "swap"
    step = done.steps[0]
    assert set(step["deallocate"]) == {7, 8}  # 8 hangs off 7 and goes with it
    assert step["node"] == 4 and done.used == 0


def test_keep_protects_allocated_passives():
    wi = FakeWhatIf()
    done = run(wi, settings(budget=0, respec=2, keep=["n7"]))
    assert all(7 not in s["deallocate"] for s in done.steps)


def test_net_change_and_verify_trim():
    steps = [{"allocate": [3, 4], "deallocate": [], "attributes": {"3": "Dexterity"}},
             {"allocate": [5], "deallocate": [7, 8], "attributes": {}}]
    change = tree_opt.net_change([1, 2, 7, 8], steps)
    assert change["allocate"] == [3, 4, 5] and change["deallocate"] == [7, 8]
    assert change["points"] == 1
    assert change["changes"][0] == {"type": "deallocate", "nodes": [7, 8]}
    assert change["changes"][2] == {"type": "attributes", "nodes": {"3": "Dexterity"}}

    class R:
        pass
    r = R()
    r.steps = steps
    objective = Objective.parse("CombinedDPS")
    base = {"CombinedDPS": 10.0}
    objective.check(base)
    calls = []

    def full_calc(changes):
        calls.append(changes)
        # the whole tree is worse in the "full calculation"; without the swap it is better
        dealloc = any(c["type"] == "deallocate" for c in changes)
        return {"CombinedDPS": 5.0 if dealloc else 60.0}, []
    out = tree_opt.verify_runs([r], [1, 2, 7, 8], objective, base, full_calc)
    assert len(out) == 1 and out[0]["dropped_steps"] == 1
    assert out[0]["change"]["allocate"] == [3, 4] and len(calls) == 2


def test_a_step_pob_flags_is_taken_back_and_reported():
    wi = FakeWhatIf()
    objective = Objective.parse("CombinedDPS")
    objective.check(wi.base)
    settings = tree_opt.Settings(objective, 3, 0, 4, ["Normal", "Notable", "Keystone"])
    settings.checker = legality.Checker({"warnings": []})
    apply = wi.apply

    def flagged(change):  # PoB flags a problem once passive 4 is in
        stats = apply(change)
        wi.flags = {"warnings": ["You have too many passive points allocated"] if 4 in wi.alloc else []}
        return stats

    def reopen(xml):
        wi.alloc, wi.flags = {1, 2, 7, 8}, {"warnings": []}
        return wi
    wi.apply = flagged
    r = tree_opt.Run(wi, settings, wi.base, reopen).run()
    assert 4 not in r.added and {5, 6} <= r.added
    assert r.refused[0] == {"change": "passive n4", "why": ["You have too many passive points allocated"]}


def test_verify_drops_steps_that_leave_a_build_pob_flags():
    r = tree_opt.Run(FakeWhatIf(), tree_opt.Settings(Objective.parse("CombinedDPS"), 9, 0, 4, ["Notable"]),
                     {"CombinedDPS": 3.0}, lambda xml: None)
    r.steps = [{"allocate": [3, 4], "fast_gain": 51.0}, {"allocate": [5], "fast_gain": 10.0}]

    def full_calc(changes):
        nodes = changes[0]["nodes"]
        return {"CombinedDPS": 3.0 + 10 * len(nodes)}, ["Your unreserved Spirit is negative"] if 5 in nodes else []
    out = tree_opt.verify_runs([r], [1, 2], r.s.objective, {"CombinedDPS": 3.0}, full_calc)
    assert out[0]["change"]["allocate"] == [3, 4] and out[0]["dropped_steps"] == 1 and out[0]["problems"] == []


def test_attributes_change_writes_pob_override(minimal_xml):
    build = Build.loads(minimal_xml)
    _apply_changes(build, [{"type": "allocate", "nodes": [10, 11]},
                           {"type": "attributes", "nodes": {"10": "dex", "11": "Intelligence"}}])
    assert build.tree.attribute_choices() == {10: "Dexterity", 11: "Intelligence"}
    text = build.serialize()
    assert 'dexNodes="10"' in text and 'intNodes="11"' in text
    _apply_changes(build, [{"type": "deallocate", "nodes": [10]}])
    assert build.tree.attribute_choices() == {11: "Intelligence"}
    with pytest.raises(ValueError):
        _apply_changes(build, [{"type": "attributes", "nodes": {"11": "Luck"}}])


def test_optimize_tree_checks_its_arguments_before_reaching_pob():
    from pob2_mcp.tools import optimise as optimise_tools

    assert "candidates" in optimise_tools.optimize_tree(candidates=9)["error"]
    assert "max_path_cost" in optimise_tools.optimize_tree(max_path_cost=0)["error"]
    assert "unknown passive type" in optimise_tools.optimize_tree(types=["Wheel"])["error"]
    assert "goals" in optimise_tools.optimize_tree(goals={"CombinedDPS": 0})["error"]


def test_the_clock_stops_a_search_in_the_middle_of_a_step(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tree_opt.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tree_opt, "FIRST_CHUNK", 2)
    monkeypatch.setattr(tree_opt, "MIN_CHUNK", 1)
    wi = FakeWhatIf()
    evaluate, sizes = wi.eval, []

    def slow(trials):  # one second per trial
        sizes.append(len(trials))
        clock[0] += len(trials)
        return evaluate(trials)
    wi.eval = slow
    done = run(wi, settings(budget=4, respec=2, deadline=1.5))
    # four paths to measure, time for the first two: the step takes the better of them (3-4)
    assert sizes == [2] and done.trials == 2 and done.stopped_early
    assert [s["node"] for s in done.steps] == [4]


def _optimize_toy_tree(monkeypatch, xml, **kw):
    """optimize_tree on a toy tree: a good notable 2 points away, a far better one 6 away."""
    from types import SimpleNamespace

    from pob2_mcp.tools import common, optimise as optimise_tools

    far = {n: 0 for n in range(10, 15)}
    monkeypatch.setattr(f"{__name__}.EDGES", [(1, 2), (2, 3), (3, 4), (2, 10), (10, 11), (11, 12), (12, 13),
                                              (13, 14), (14, 15)])
    monkeypatch.setattr(f"{__name__}.VALUES", {2: 1, 3: 1, 4: 10, **far, 15: 500})
    monkeypatch.setattr(f"{__name__}.TYPES", {4: "Notable", 15: "Notable"})
    lengths = []

    class Session(FakeWhatIf):
        def __init__(self, source, fields=None, bridge=None):
            super().__init__(allocated=(1, 2))

        def tree(self, max_cost=0, types=None, nodes=None):
            if max_cost:
                lengths.append(max_cost)
            return super().tree(max_cost, types, nodes)

        def close(self):
            pass

    class FakeBridge:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, expect=None):
            return xml

    def value(changes):
        added = [n for c in changes if c["type"] == "allocate" for n in c["nodes"]]
        return {"CombinedDPS": 1.0 + sum(VALUES[n] for n in added)}
    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "WhatIf", Session)
    monkeypatch.setattr(optimise_tools, "calculate", lambda *a, **k: SimpleNamespace(output=value([])))
    monkeypatch.setattr(optimise_tools, "_full_check", lambda *a, **k: lambda changes: (value(changes), []))
    out = optimise_tools.optimize_tree(points=6, keep_requirements=False, **kw)
    assert "error" not in out, out
    return [r["steps"][0]["take"] for r in out["results"]], max(lengths)


def test_optimize_tree_searches_again_with_longer_paths(monkeypatch, minimal_xml):
    takes, longest = _optimize_toy_tree(monkeypatch, minimal_xml)
    assert takes == ["n15", "n4"] and longest == 6  # 6: the points there are
    assert _optimize_toy_tree(monkeypatch, minimal_xml, candidates=1)[0] == ["n15"]


def test_optimize_tree_keeps_to_a_path_length_it_is_given(monkeypatch, minimal_xml):
    assert _optimize_toy_tree(monkeypatch, minimal_xml, max_path_cost=4) == (["n4"], 4)


def test_unspent_points_uses_character_level():
    # level 94: 93 + 24 quest points = 117 available, PoB's level-100 ceiling is 123
    pts = {"normal_used": 113, "normal_max": 123, "normal_level_max": 117}
    assert tree_opt.unspent_points(pts) == 4


def test_unspent_points_old_bridge_falls_back_to_level_100():
    assert tree_opt.unspent_points({"normal_used": 113, "normal_max": 123}) == 10
    assert tree_opt.unspent_points({"normal_used": 130, "normal_level_max": 117}) == 0


def test_point_budget_takes_the_real_quest_points():
    pts = {"normal_used": 113, "normal_max": 123, "normal_level_max": 117, "quest_points": 24}
    assert tree_opt.point_budget(pts) == (4, "every quest point done (24); give quest_points if the character has fewer")
    assert tree_opt.point_budget(pts, 22) == (2, "22 of 24 quest points done, as given")
    unspent, assumed = tree_opt.point_budget(pts, 18)
    assert unspent == 0 and "already uses 2 more points" in assumed
    with pytest.raises(tree_opt.SearchError, match="0 to 24"):
        tree_opt.point_budget(pts, 25)


def test_point_budget_says_what_an_older_bridge_assumes():
    assert "too old to count points" in tree_opt.point_budget({"normal_used": 113, "normal_max": 123})[1]
    old = {"normal_used": 113, "normal_max": 123, "normal_level_max": 117}
    assert tree_opt.point_budget(old) == (4, "every quest point done; give quest_points if the character has fewer")
    with pytest.raises(tree_opt.SearchError, match="restart Path of Building"):
        tree_opt.point_budget(old, 20)


class SetWhatIf(FakeWhatIf):
    """The toy tree with weapon sets: a passive in set n only counts for set n's value, and
    the points spent are the main tree plus the fullest set."""

    def __init__(self, allocated=(1, 2, 7, 8), sets=None, max_points=100, set_max=24, live=(1, 2), share=0.5):
        self.share = share
        self.sets, self.set_max, self.live = dict(sets or {}), set_max, live
        super().__init__(allocated, max_points)
        self.base = self._value(self.alloc, self.sets)

    @property
    def points(self):
        used = [sum(1 for w in self.sets.values() if w == n) for n in (1, 2, 3)]
        return {"normal_used": len(self.alloc) - 1 - sum(used) + max(used), "normal_max": self.max_points,
                "weapon_set_count": 2, "weapon_set_used": used, "weapon_set_max": self.set_max}

    def _value(self, alloc, sets):
        # a passive in one weapon set helps the skill of that set: `share` of the main tree's gain
        dps = sum(VALUES.get(n, 0) * (1 if not sets.get(n) else self.share if sets[n] in self.live else 0) for n in alloc)
        return {"CombinedDPS": float(dps), "Life": 100.0}

    def tree(self, max_cost=0, types=None, nodes=None, weapon_sets=False):
        out = super().tree(max_cost, types, nodes)
        for a in out["allocated"]:
            if self.sets.get(a["id"]):
                a["weapon_set"] = self.sets[a["id"]]
                a["removable"] = weapon_sets
        reach = []
        for own in (0, 1, 2) if weapon_sets else (0,):
            usable = {n for n in self.alloc if self.sets.get(n, 0) in (0, own)}
            for n in VALUES:
                path, anchor = self._path(n, usable) if n not in self.alloc else (None, None)
                if path and len(path) <= max_cost and not set(path) & self.alloc:
                    reach.append({"id": n, "name": f"n{n}", "type": TYPES.get(n, "Normal"), "path": path, "attr": [],
                                  "anchors": [anchor], **({"weapon_set": own} if own else {})})
        out["reach"] = reach
        return out

    def _change(self, change):
        alloc, _, orphans = self._after(change)
        mode = change.get("alloc_mode") or 0
        sets = {n: w for n, w in self.sets.items() if n in alloc}
        for n in change.get("add") or []:
            own = mode.get(str(n), 0) if isinstance(mode, dict) else mode
            if own:
                sets[n] = own
        return alloc, sets, orphans

    def eval(self, trials):
        out = []
        for t in trials:
            alloc, sets, orphans = self._change(t)
            row = {"ok": True, "out": self._value(alloc, sets)}
            if orphans:
                row["orphaned"] = [{"id": n, "name": f"n{n}"} for n in orphans]
            out.append(row)
        return out

    def apply(self, change):
        self.alloc, self.sets, _ = self._change(change)
        self.applied.append(change)
        self.base = self._value(self.alloc, self.sets)
        return self.base


def test_weapon_set_costs_follow_the_fullest_set():
    sets = tree_opt.WeaponSets({"weapon_set_count": 2, "weapon_set_used": [5, 3, 0], "weapon_set_max": 7})
    assert sets.free() == {1: 0, 2: 2}
    assert sets.cost({2: 2}) == 0 and sets.cost({2: 3}) == 1 and sets.cost({1: 1}) == 1
    assert sets.cost({1: 1, 2: 3}) == 1  # one point for a passive in each
    assert sets.cost({0: 2}) == 2 and sets.cost({1: 3}) is None
    assert sets.cost({1: 1}, {1: 1}) == 0 and sets.cost({}, {1: 1}) == -1
    # quests the character has not done take weapon-set points away too
    assert tree_opt.WeaponSets({"weapon_set_count": 2, "weapon_set_used": [5, 3], "weapon_set_max": 7}, 3).free() == {
        1: 0, 2: 1}
    # an older bridge does not say how many sets there are: nothing is offered
    assert tree_opt.free_weapon_points({"weapon_set_used": [5, 3, 0], "weapon_set_max": 7}) == 0


def test_free_weapon_set_room_is_filled_without_points():
    wi = SetWhatIf(sets={7: 1, 8: 1})
    r = run(wi, settings(budget=0))
    assert wi.points["normal_used"] == 3  # 2, and two in each set
    assert wi.points["weapon_set_used"][:2] == [2, 2]
    change = tree_opt.net_change([1, 2, 7, 8], r.steps)
    assert change["points"] == 0
    assert change["changes"] == [{"type": "allocate", "nodes": change["allocate"], "weapon_set": 2}]


def test_no_weapon_set_points_means_the_main_tree_only():
    wi = SetWhatIf(sets={7: 1, 8: 1}, set_max=0)
    assert run(wi, settings(budget=0)).steps == []
    r = run(SetWhatIf(set_max=0), settings(budget=2))
    assert all("weapon_sets" not in step for step in r.steps)


def test_a_set_that_changes_nothing_is_left_alone():
    wi = SetWhatIf(sets={7: 1, 8: 1}, live=(1,))
    assert run(wi, settings(budget=0)).steps == []


def test_one_path_in_each_of_two_sets_is_taken_as_a_pair():
    # two points: 3 and 4 in the main tree (51), or 3 and 4 in one set and 5 and 6 in the other
    wi = SetWhatIf(share=0.9)
    r = run(wi, settings(budget=2))
    assert r.steps[0]["points"] == 2 and r.steps[0]["fast_gain"] == pytest.approx(0.9 * 91)
    assert sorted(r.steps[0]["allocate"]) == [3, 4, 5, 6] and wi.points["normal_used"] == 5
    change = tree_opt.net_change([1, 2, 7, 8], r.steps)
    assert change["points"] == 2 and [c["weapon_set"] for c in change["changes"]] == [1, 2]
    # when a set only gives half, the main tree wins
    wi = SetWhatIf(share=0.5)
    assert run(wi, settings(budget=2)).steps[0]["fast_gain"] == 51.0 and not wi.sets


def test_a_swap_reuses_the_weapon_set_point_it_takes_back():
    wi = SetWhatIf(sets={7: 1, 8: 1}, set_max=2, live=(1,))
    r = run(wi, settings(budget=0, respec=2))
    assert r.steps and r.steps[0]["deallocate"] and wi.points["normal_used"] <= 3
    assert all(w == 1 for s in r.steps for w in (s.get("weapon_sets") or {}).values())
