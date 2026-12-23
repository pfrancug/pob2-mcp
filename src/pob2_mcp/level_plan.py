"""Leveling plan behind leveling_plan: the order to take the build's passives in, and
what the build looks like at earlier character levels.

Every number comes from Path of Building. This module only decides the order to try
things in and compares PoB's numbers through an ``Objective``.

The order (a "peel" of the finished tree, in hidden what-if sessions):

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

Each checkpoint level has its own order (`make`). The peel starts at the highest
checkpoint with the finished tree. For each checkpoint the build is put at that level
(gems at the highest level the character can use, items that need a higher level taken
off) and passives go until the level PoB's top bar requires for the rest is met. What is
left is the checkpoint's tree (a branch it can only afford in part is started), and the next lower checkpoint starts from it with its own
gear and gems. So every checkpoint's tree is part of the next one's and nothing is ever
refunded, and the passives between two checkpoints are ordered by what they are worth
with the gear and gems of the lower one, which the character wears while taking them.

Ascendancy passives stay in the build at every checkpoint, because PoB has no level for
them, unless the caller says at which character level each trial is done. They are then
peeled the same way, one trial's points at a time, before the other passives of a
checkpoint.

Gear that does no damage at a level (the weapon needs a higher one) cannot tell passives
apart, so a checkpoint whose metric is 0 is ordered with the items kept, and if that is
not enough with the build's own gems too; `ordered_with` says which.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .objective import Objective, endless_damage

#: default checkpoint levels (those below the build's own level are used, plus its level)
CHECKPOINTS = (10, 20, 30, 40, 50, 60, 70, 80, 90)
#: a branch is also measured cut short: its first this many passives from the leaf, one by one
PREFIX_MAX = 12
#: ascendancy points a trial gives
TRIAL_POINTS = 2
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
         alive: Set[int], deadline: Optional[float] = None,
         state: Optional[Callable[[], Dict[str, Any]]] = None,
         stop: Optional[Callable[[Dict[str, Any]], bool]] = None,
         room: Optional[Callable[[Dict[str, Any]], int]] = None,
         trim: Optional[Callable[[Dict[str, Any]], int]] = None) -> Tuple[List[Dict[str, Any]], int, List[int]]:
    """Take the tree apart, cheapest branch per point first. Returns the units in removal
    order ({"nodes": [leaf .. inwards], "loss": score lost, "per_point": loss / points}),
    the number of trials PoB ran, and the passives that could not be taken out without
    disconnecting a passive that stays (e.g. the path to a weapon-set passive).

    `state` reads the session before each removal; what it returns is kept with the unit
    (the tree with that unit still in it), and the peel ends once `stop` says so.
    `room` says how many passives a cut may have (default: any number). `trim` does not
    change which branch goes, only how many of its passives go before `stop` is asked again."""
    removed: List[Dict[str, Any]] = []
    alive = set(alive)
    trials = 0
    start = dict(wi.base)  # goals are percents of this, also once a stat has dropped to 0
    singles = False  # measure single passives instead of branches (loops, or no branch could go)
    while alive & orderable:
        now = state() if state else {}
        if stop and stop(now):
            return removed, trials, []
        if deadline is not None and time.monotonic() > deadline:
            raise PlanError("ran out of time ordering the passives; give it more max_seconds")
        most = room(now) if room else len(alive)
        units = [] if singles else [chain[:k] for chain in branches(alive, links, orderable)
                                    for k in sorted({*range(1, min(len(chain), PREFIX_MAX) + 1), len(chain)})
                                    if k <= most]
        loops = not units
        if loops:
            units = [[n] for n in sorted(alive & orderable)]
        rows = wi.eval([{"remove": list(u)} for u in units])
        trials += len(units)
        base = objective.score(wi.base, start)
        best: Optional[Tuple[float, int]] = None
        for i, (unit, row) in enumerate(zip(units, rows)):
            if not row.get("ok") or row.get("orphaned"):
                continue  # PoB refused, or it takes other passives with it
            loss = base - objective.score({**wi.base, **(row.get("out") or {})}, start)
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
        unit = units[i][:trim(now)] if trim else units[i]
        wi.apply({"remove": list(unit)})
        alive -= set(unit)
        removed.append({"nodes": list(unit), "loss": per * len(unit), "per_point": per, **now})
    return removed, trials, []


def checkpoint_levels(asked: Optional[Sequence[int]], build_level: int) -> List[int]:
    levels = sorted({int(x) for x in (asked or CHECKPOINTS)})
    for level in levels:
        if not 1 <= level <= 100:
            raise PlanError("checkpoint levels are 1 to 100")
    out = [lv for lv in levels if lv < build_level]
    out.append(build_level)
    return out


def _measurable(objective: Objective, base: Mapping[str, Any]) -> bool:
    """True when every stat the order is judged by is there to lose."""
    for stat in objective.goals or [objective.metric]:
        value = base.get(stat)
        if not isinstance(value, (int, float)) or not value or endless_damage(str(stat), value):
            return False
    return True


def _ways(xml: str, gear: str, gems: bool, items: bool) -> List[Tuple[str, bool, bool, str]]:
    """How a level can be measured, most faithful first: (build, gems, items, what that
    means). `gear` is the build with the item set of that level on (`xml` without one)."""
    ways = [(gear, gems, items)]
    if items:
        ways.append((gear, gems, False))
    if gear != xml:
        ways.append((xml, gems, False))
    if gems:
        ways.append((xml, False, False))

    def words(build: str, with_gems: bool, with_items: bool) -> str:
        return ", ".join(["gems of this level" if with_gems else "the build's own gem levels",
                          "items of the leveling set" if build != xml else "the build's items",
                          "without those that need a higher level" if with_items else "whatever level they need"])
    return [(*way, words(*way)) for way in ways]


def trial_levels(asked: Optional[Sequence[int]], points_max: int) -> List[int]:
    """The character levels the ascendancy trials are done at, in order."""
    levels = [int(x) for x in asked or []]
    if any(not 1 <= level <= 100 for level in levels):
        raise PlanError("trial levels are character levels from 1 to 100")
    if levels != sorted(levels):
        raise PlanError("give the trial levels in the order the trials are done, lowest first")
    if len(levels) * TRIAL_POINTS > points_max:
        raise PlanError(f"PoB allows {points_max} ascendancy points, so at most {points_max // TRIAL_POINTS} trials")
    return levels


def _trial_of(points: int) -> int:
    """Which trial (from 1) the last of this many ascendancy points comes from."""
    return (points + TRIAL_POINTS - 1) // TRIAL_POINTS


def gear_for(item_sets: Mapping[int, Any], level: int) -> Any:
    """The item set worn at `level`: the one with the highest starting level it has reached."""
    started = [start for start in item_sets if start <= level]
    return item_sets[max(started)] if started else None


def make(xml: str, tree: Mapping[str, Any], levels: Sequence[int], objective: Objective,
         open_session: Callable[[str], Any], check: Callable[..., Dict[str, Any]],
         gems: bool = True, items: bool = True, deadline: Optional[float] = None,
         gear: Optional[Callable[[int], str]] = None, trials_at: Sequence[int] = ()) -> Dict[str, Any]:
    """The plan. `tree` is WhatIf.links() of the build; `levels` come from
    `checkpoint_levels` (the last is the build's own). `open_session(xml)` gives a what-if
    session; `check(xml=, level=, remove=, gems=, items=, export=)` is PoB's lvl_check.
    `gear(level)` is the build with the item set worn at a checkpoint below its own level.
    `trials_at`: the character level of each trial; empty keeps the ascendancy passives.

    Returns `order` (units first to last: nodes from the tree outwards, per_point,
    required_level, points_used, measured_at), `checkpoints` (level, steps, have, the
    lvl_check reply and ordered_with), `ascendancy` (units like `order`'s, with `trial`; what
    the trials listed do not pay for has no `trial_level`), `ascendancy_left`, `anchored`, `start_level` and
    `trials`."""
    links = {n["id"]: n["links"] for n in tree["nodes"]}
    orderable = {n["id"] for n in tree["nodes"] if not n["fixed"]}
    ascendancy = {n["id"] for n in tree["nodes"] if n.get("ascendancy")} if trials_at else set()
    ascended: List[Dict[str, Any]] = []
    have = set(links)
    removed: List[Dict[str, Any]] = []
    rows: List[Dict[str, Any]] = []
    trials = 0
    anchored: List[int] = []
    stuck: List[int] = []  # ascendancy passives something that stays needs
    start_level = None

    for level in sorted(levels, reverse=True):
        own, lowest = level == max(levels), level == min(levels)
        ordered_with = None
        worn = gear(level) if gear and not own else xml

        def snapshot() -> None:
            rows.append({"level": level, "removed": len(removed), "have": set(have), "ascended": len(ascended),
                         "check": check(xml=worn, level=level, remove=sorted(set(links) - have), gems=gems,
                                        items=items)})

        if own:
            snapshot()  # the build as it is, whatever PoB says its points need
        if own and not lowest:
            continue
        for source, with_gems, with_items, ordered_with in _ways(xml, worn, gems, items):
            leveled = check(xml=source, level=level, remove=sorted(set(links) - have), gems=with_gems,
                            items=with_items, export=True)
            if not leveled.get("xml"):
                raise PlanError("PoB runs an older bridge that cannot plan per checkpoint: restart PoB")
            wi = open_session(leveled["xml"])
            if _measurable(objective, wi.base):
                break
            wi.close()
        else:
            raise PlanError(f"{objective.metric or 'a goal stat'} is 0 for this build at level {level}, so its "
                            "passives cannot be ordered; use another metric")
        try:
            def take(stop: Optional[Callable[[Dict[str, Any]], bool]], nodes: Set[int] = orderable,
                     into: List[Dict[str, Any]] = removed,
                     room: Optional[Callable[[Dict[str, Any]], int]] = None,
                     trim: Optional[Callable[[Dict[str, Any]], int]] = None) -> List[int]:
                nonlocal trials
                gone, tried, left = peel(wi, objective, links, nodes, have, deadline, wi.level, stop, room, trim)
                trials += tried
                for unit in gone:
                    have.difference_update(unit["nodes"])
                    into.append({**unit, "measured_at": level})
                return left

            def ascend(points: int) -> List[int]:
                """Take ascendancy passives out, trial by trial, down to `points`."""
                return take(lambda now: now["ascendancy_points"] <= points, ascendancy, ascended,
                            lambda now: now["ascendancy_points"] - TRIAL_POINTS * (_trial_of(now["ascendancy_points"]) - 1))

            if ascendancy and not own:
                ascend(TRIAL_POINTS * sum(1 for at in trials_at if at <= level))
            if not own:
                # one passive less lowers the required level by one at most: a branch the
                # character can only afford in part is cut there, so no points are left over
                take(lambda now: now["required_level"] <= level, trim=lambda now: now["required_level"] - level)
                snapshot()
            if lowest:
                if ascendancy:
                    stuck = ascend(0)
                anchored = take(None)
                start_level = wi.level()["required_level"]
        finally:
            wi.close()
        rows[-1]["ordered_with"] = ordered_with

    order = [{**unit, "nodes": list(reversed(unit["nodes"]))} for unit in reversed(removed)]
    for row in rows:
        row["steps"] = len(removed) - row.pop("removed")
        row["ascended"] = len(ascended) - row["ascended"]
    path = []
    for unit in reversed(ascended):
        trial = _trial_of(unit["ascendancy_points"])
        path.append({**unit, "nodes": list(reversed(unit["nodes"])), "trial": trial,
                     "trial_level": trials_at[trial - 1] if trial <= len(trials_at) else None})
    return {"order": order, "ascendancy": path, "ascendancy_left": stuck, "checkpoints": rows[::-1], "anchored": anchored, "start_level": start_level,
            "trials": trials}


__all__ = ["PlanError", "branches", "peel", "checkpoint_levels", "gear_for", "make", "trial_levels", "CHECKPOINTS"]
