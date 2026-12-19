"""leveling_plan's ordering on a toy tree (a fake what-if session whose 'calculator' sums
node values; the real one is PoB's), and the Party tab text moved between build files."""

from __future__ import annotations

from poblink_mcp import level_plan, party
from poblink_mcp.api import Build
from poblink_mcp.objective import Objective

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


def test_checkpoints_and_steps_by_level():
    assert level_plan.checkpoint_levels(None, 35) == [10, 20, 30, 35]
    assert level_plan.checkpoint_levels([50, 5], 40) == [5, 40]
    assert level_plan.steps_by_level([3, 6, 10, 12], 9) == 2
    assert level_plan.steps_by_level([3, 6, 10, 12], 1) == 0
    assert level_plan.steps_by_level([3, 6, 10, 12], 99) == 4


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
