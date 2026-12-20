"""Leveling plan behind leveling_plan: the order to take the build's passives in, and
what the build looks like at earlier character levels.

Every number comes from Path of Building. This module only decides the order to try
things in and compares PoB's numbers through an ``Objective``.

The order (a "peel" of the finished tree, in a hidden what-if session):

1. the passives that stay as they are: class start, ascendancy, weapon-set and quest
   reward passives;
2. every other allocated passive is in some branch. A branch here is a leaf of the
   allocated tree plus the travel passives leading to it that only it needs (each has
   exactly two allocated neighbours). Each branch is measured taken out (PoB's fast
   calculator), whole and cut short (its first 1, 2, ... passives from the leaf); the
   cut that loses least per point goes, and the measuring repeats on the smaller tree
   until nothing is left. If a loop leaves no leaf, single passives
   whose removal disconnects nothing are measured instead;
3. read backwards, that is the order to allocate in: the branch worth most per point
   first, each branch from the tree outwards. Every prefix is a connected tree.

Then the same session takes the passives back in that order and asks PoB, after each
step, for the character level its top bar requires for that many points (quest points
per act and extra points included). A checkpoint level gets every step whose required
level it meets, and is calculated in full by PoB on a fresh copy of the build at that
level (passives not reached yet taken out, gems at the highest level the character can
use, items that need a higher level taken off).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .objective import Objective

#: default checkpoint levels (those below the build's own level are used, plus its level)
CHECKPOINTS = (10, 20, 30, 40, 50, 60, 70, 80, 90)
#: a branch is also measured cut short: its first this many passives from the leaf, one by one
PREFIX_MAX = 12
EPS = 1e-9


class PlanError(ValueError):
    """The plan cannot be made (nothing to order, PoB refused, out of time, ...)."""


def branches(alive: Set[int], links: Mapping[int, Sequence[int]], orderable: Set[int]) -> List[List[int]]:
    """Leaf branches of the allocated tree `alive`: each a list from the leaf inwards."""
    def degree(n: int) -> List[int]:
        return [m for m in links.get(n, ()) if m in alive]

    out: List[List[int]] = []
    for leaf in sorted(alive & orderable):
        nb = degree(leaf)
        if len(nb) != 1:
            continue
        chain, prev, cur = [leaf], leaf, nb[0]
        while cur in orderable:
            around = degree(cur)
            if len(around) != 2:
                break
            chain.append(cur)
            nxt = around[0] if around[1] == prev else around[1]
            prev, cur = cur, nxt
        out.append(chain)
    return out


def peel(wi: Any, objective: Objective, links: Mapping[int, Sequence[int]], orderable: Set[int],
         alive: Set[int], deadline: Optional[float] = None) -> Tuple[List[Dict[str, Any]], int, List[int]]:
    """Take the tree apart, cheapest branch per point first. Returns the units in removal
    order ({"nodes": [leaf .. inwards], "loss": score lost, "per_point": loss / points}),
    the number of trials PoB ran, and the passives that could not be taken out without
    disconnecting a passive that stays (e.g. the path to a weapon-set passive)."""
    removed: List[Dict[str, Any]] = []
    alive = set(alive)
    trials = 0
    singles = False  # measure single passives instead of branches (loops, or no branch could go)
    while alive & orderable:
        if deadline is not None and time.monotonic() > deadline:
            raise PlanError("ran out of time ordering the passives; give it more max_seconds")
        units = [] if singles else [chain[:k] for chain in branches(alive, links, orderable)
                                    for k in sorted({*range(1, min(len(chain), PREFIX_MAX) + 1), len(chain)})]
        loops = not units
        if loops:
            units = [[n] for n in sorted(alive & orderable)]
        rows = wi.eval([{"remove": list(u)} for u in units])
        trials += len(units)
        base = wi.base
        best: Optional[Tuple[float, int]] = None
        for i, (unit, row) in enumerate(zip(units, rows)):
            if not row.get("ok") or row.get("orphaned"):
                continue  # PoB refused, or it takes other passives with it
            loss = -objective.score(row.get("out") or {}, base)
            per = loss / len(unit)
            if best is None or per < best[0] - EPS:
                best = (per, i)
        if best is None:
            if loops:
                return removed, trials, sorted(alive & orderable)
            singles = True
            continue
        singles = False
        per, i = best
        unit = units[i]
        wi.apply({"remove": list(unit)})
        alive -= set(unit)
        removed.append({"nodes": list(unit), "loss": per * len(unit), "per_point": per})
    return removed, trials, []


def checkpoint_levels(asked: Optional[Sequence[int]], build_level: int) -> List[int]:
    levels = sorted({int(x) for x in (asked or CHECKPOINTS)})
    for level in levels:
        if not 1 <= level <= 100:
            raise PlanError("checkpoint levels are 1 to 100")
    out = [lv for lv in levels if lv < build_level]
    out.append(build_level)
    return out


def steps_by_level(required: Sequence[int], level: int) -> int:
    """How many steps a character of `level` has: the steps up to the last one whose
    required level (PoB's) is at most `level`. Required levels never go down."""
    count = 0
    for i, need in enumerate(required):
        if need <= level:
            count = i + 1
        else:
            break
    return count


__all__ = ["PlanError", "branches", "peel", "checkpoint_levels", "steps_by_level", "CHECKPOINTS"]
