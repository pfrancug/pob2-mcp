"""Passive tree search behind optimize_tree.

Every number comes from Path of Building: trials use its fast calculator in a hidden
what-if session (``WhatIf``), steps are made for real in that session (PoB allocates the
path and recalculates), and each finished tree is checked with PoB's full calculation of
the build with the change list applied, the same calculation edit_build reports. This
module only decides what to try next and compares PoB's numbers through an
``Objective``.

The search, per run (each run in its own hidden copy of the build):

1. allocate the paths to the `require`d passives;
2. while points are left: measure every reachable passive's path (within
   `max_path_cost`), take the one with the best gain per point that keeps the limits,
   allocate it, repeat. Later steps re-measure only the most promising paths and any
   whose path changed, with a full re-measure every few steps;
3. with `respec` points: try swaps, taking back an allocated passive (and whatever
   would lose its connection) and spending the points on a path elsewhere, while that
   gains.

Weapon-set points: PoB charges a passive in a weapon set to that set only, and the passive
points spent are those of the set with the most. So a set with fewer passives than another
has room that costs nothing, and one passive in each of two sets costs one point. Paths into
a weapon set are offered when they cost less than the same passive in the main tree; when
two sets both change the numbers, the best paths of each are also tried as a pair. Which
set a skill uses, and so what a weapon-set passive is worth, is PoB's answer.

Unless given a path length, optimize_tree searches with short paths, then again with long
ones (PATH_COST, LONG_PATH_COST). Runs after those start from a different first pick
(the next best notable or keystone the earlier runs did not take), so the answer offers
different trees. If the full calculation finds a tree worse than the build as it is, its
last steps are dropped one at a time until it is not.
"""

from __future__ import annotations

import copy
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .legality import Checker
from .objective import Objective

#: longest path a step measures in optimize_tree's first search, and in its second. Neither
#: length wins on every build, and long paths take longer to measure
PATH_COST = 4
LONG_PATH_COST = 8
#: paths re-measured each step besides new or changed ones (the best by their last gain per point)
REMEASURE = 60
#: every this many steps all reachable paths are measured again
FULL_REMEASURE_EVERY = 8
#: best paths with Attribute passives also measured with the other two attributes
ATTRIBUTE_VARIANTS = 10
#: weakest allocated passives and best paths paired up when looking for a swap
SWAP_REMOVALS = 8
SWAP_ADDS = 25
#: best paths of each weapon set paired up (one passive point pays for both)
PAIR_ADDS = 6
#: trials in a run's first request, which shows how long one takes (about 5 to 80 ms), and
#: the most and fewest in later ones, sized to end by the deadline
FIRST_CHUNK = 50
MAX_CHUNK = 250
MIN_CHUNK = 5
#: most steps one run takes
MAX_STEPS = 60
#: most full-calculation checks spent dropping steps from a tree that came out worse
TRIM_CHECKS = 4
ATTRIBUTES = ("Strength", "Dexterity", "Intelligence")
EPS = 1e-6


class SearchError(ValueError):
    """The search cannot start (a required passive is unreachable, too few points, ...)."""


class Settings:
    def __init__(self, objective: Objective, budget: int, respec: int, max_path_cost: int,
                 types: Sequence[str], require: Sequence[Any] = (), avoid: Sequence[Any] = (),
                 keep: Sequence[Any] = (), default_attribute: str = "Strength",
                 deadline: Optional[float] = None, max_steps: int = MAX_STEPS,
                 checker: Optional[Checker] = None, weapon_points_missing: int = 0) -> None:
        self.objective = objective
        self.budget = budget
        self.respec = respec
        self.max_path_cost = max_path_cost
        self.types = list(types)
        self.require = list(require)
        self.avoid_refs = list(avoid)
        self.keep_refs = list(keep)
        self.default_attribute = default_attribute
        self.deadline = deadline
        self.max_steps = max_steps
        #: refuses steps after which PoB flags a new problem (None: not checked)
        self.checker = checker
        #: weapon-set points PoB counts that the character does not have (quests not done)
        self.weapon_points_missing = weapon_points_missing
        self.avoid: Set[int] = set()
        self.keep: Set[int] = set()

    def with_path_cost(self, max_path_cost: int) -> "Settings":
        """The same search with another path length."""
        other = copy.copy(self)
        other.max_path_cost = max_path_cost
        return other

    def out_of_time(self) -> bool:
        return self.deadline is not None and time.monotonic() > self.deadline


def point_budget(points: Mapping[str, Any], quest_points: Optional[int] = None) -> Tuple[int, str]:
    """Unspent passive points and what that number assumes, from the bridge's point
    accounting. ``normal_level_max`` counts the points at the build's character level with
    every quest point (``quest_points``) done; an older bridge only gives ``normal_max``,
    PoB's level 100 ceiling. `quest_points` is how many the character really has."""
    at_level, every = points.get("normal_level_max"), points.get("quest_points")
    used = int(points.get("normal_used", 0) or 0)
    if quest_points is not None:
        if at_level is None or every is None:
            raise SearchError("quest_points needs a newer bridge than the one Path of Building is running: "
                              "restart Path of Building (pob2-mcp restart) and try again, or give points")
        if not 0 <= quest_points <= int(every):
            raise SearchError(f"quest_points is 0 to {int(every)}, the quest points PoB counts in all")
    if at_level is None:
        available = int(points.get("normal_max", 0) or 0)
        assumed = ("level 100 and every quest point, because the running bridge is too old to count points "
                   "at the build's level; restart Path of Building (pob2-mcp restart)")
    elif quest_points is None:
        available = int(at_level)
        count = f" ({int(every)})" if every is not None else ""
        assumed = f"every quest point done{count}; give quest_points if the character has fewer"
    else:
        available = int(at_level) - (int(every) - int(quest_points))
        assumed = f"{int(quest_points)} of {int(every)} quest points done, as given"
    if used > available:
        assumed += f"; the build already uses {used - available} more points than that"
    return max(0, available - used), assumed


def unspent_points(points: Mapping[str, Any], quest_points: Optional[int] = None) -> int:
    """Passive points the character has but has not allocated (see point_budget)."""
    return point_budget(points, quest_points)[0]


class WeaponSets:
    """Weapon-set points in use, from the bridge's point accounting."""

    def __init__(self, points: Mapping[str, Any], missing: int = 0) -> None:
        used = [int(n or 0) for n in points.get("weapon_set_used") or []]
        self.count = min(int(points.get("weapon_set_count") or 0), len(used))  # 0: an older bridge
        self.used = {i + 1: n for i, n in enumerate(used)}
        self.max = max(0, int(points.get("weapon_set_max") or 0) - missing)

    @property
    def most(self) -> int:
        return max(self.used.values(), default=0)

    def free(self) -> Dict[int, int]:
        """Per set: how many more passives it can take without costing a passive point."""
        return {n: max(0, min(self.most, self.max) - self.used[n]) for n in range(1, self.count + 1)}

    def cost(self, add: Mapping[int, int], remove: Mapping[int, int] = {}) -> Optional[int]:
        """Passive points a change costs; `add` and `remove` count passives per set (0: the
        main tree). None when a set would hold more than the character has points for."""
        after = dict(self.used)
        for n, count in remove.items():
            if n:
                after[n] = after.get(n, 0) - count
        for n, count in add.items():
            if n and count:
                after[n] = after.get(n, 0) + count
                if after[n] > self.max:
                    return None
        return add.get(0, 0) - remove.get(0, 0) + max(after.values(), default=0) - self.most


def free_weapon_points(points: Mapping[str, Any], missing: int = 0) -> int:
    """Weapon-set passives the build can still take without spending a passive point."""
    return sum(WeaponSets(points, missing).free().values())


def _count(sets: Iterable[int]) -> Dict[int, int]:
    out: Dict[int, int] = {}
    for n in sets:
        out[n] = out.get(n, 0) + 1
    return out


def resolve(wi: Any, settings: Settings) -> Dict[str, Any]:
    """Turn `avoid` and `keep` names or ids into node ids (every passive of that name).
    Returns the session's tree with the original allocation and points."""
    refs = settings.avoid_refs + settings.keep_refs
    tree = wi.tree(0, settings.types, nodes=refs or None)
    wanted = tree.get("wanted") or []
    for i, entry in enumerate(wanted):
        ids = {int(n["id"]) for n in entry.get("nodes") or []}
        if not ids:
            raise SearchError(f"PoB's tree has no passive called '{entry.get('ref')}' (give its name or id)")
        (settings.avoid if i < len(settings.avoid_refs) else settings.keep).update(ids)
    return tree


def timed_eval(wi: Any, trials: Sequence[Dict[str, Any]], until: Optional[float],
               pace: float = 0.0) -> Tuple[List[Dict[str, Any]], int, float]:
    """PoB's numbers for the trials, in requests sized to end by `until` (None: no limit):
    the results, how many were measured (the rest say so in their error), and the seconds
    one trial took, for the next call's `pace`."""
    out: List[Dict[str, Any]] = []
    while len(out) < len(trials):
        now = time.monotonic()
        if until is not None and now > until:
            break
        size = MAX_CHUNK
        if until is not None:
            size = int((until - now) / pace) if pace else FIRST_CHUNK
        chunk = list(trials[len(out):len(out) + max(MIN_CHUNK, min(MAX_CHUNK, size))])
        out += wi.eval(chunk)
        pace = (time.monotonic() - now) / len(chunk)
    missing = len(trials) - len(out)
    return out + [{"ok": False, "error": "not measured: the time was up"}] * missing, len(out), pace


class Run:
    """One greedy search in its own what-if session."""

    def __init__(self, wi: Any, settings: Settings, base: Mapping[str, Any],
                 reopen: Callable[[str], Any], current: Optional[Mapping[str, Any]] = None) -> None:
        """`base` is what scores and limits compare with (the build as it was); `current`
        the session's numbers now, when earlier changes were made in it (default base)."""
        self.wi = wi
        self.s = settings
        self.base = dict(base)
        self.reopen = reopen
        self.steps: List[Dict[str, Any]] = []
        self.cur_stats: Dict[str, Any] = dict(current if current is not None else base)
        self.cur = self._score(self.cur_stats)
        self.used = 0          # points used beyond the build's own, net
        self.taken_back = 0    # allocated points given up in swaps
        self.added: Set[int] = set()
        self.removed: Set[int] = set()
        self.required: Set[int] = set()
        self.cache: Dict[Tuple[int, int], Tuple[Tuple[int, ...], float]] = {}
        #: weapon sets whose passives change the numbers; None until measured
        self.live_sets: Optional[Set[int]] = None
        #: the weapon set of each allocated weapon-set passive
        self.set_of: Dict[int, int] = {}
        self.tabu: Set[Tuple[Any, ...]] = set()
        self.adds_measured = 0
        self.first_ranking: List[Dict[str, Any]] = []
        #: the first measurement's results, shared with later runs (same starting tree)
        self.initial_cache: Dict[Tuple[int, int], Tuple[Tuple[int, ...], float]] = {}
        self.force: Optional[int] = None
        self.stopped_early = False
        self.trials = 0
        #: seconds PoB took per trial in the last request (0: not known yet)
        self.pace = 0.0
        #: steps taken back because PoB flagged a problem after them
        self.refused: List[Dict[str, Any]] = []

    # -- numbers -----------------------------------------------------------------------

    def _score(self, stats: Mapping[str, Any]) -> float:
        return self.s.objective.score(stats, self.base)

    def _keeps_limits(self, stats: Mapping[str, Any]) -> bool:
        return not (self.s.objective.limits and self.s.objective.breaks(stats, self.base))

    def _eval(self, trials: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """PoB's numbers for each trial. Once the time is up the rest come back as not
        measured, so a step ends with what it has instead of overrunning the limit."""
        out, measured, self.pace = timed_eval(self.wi, trials, self.s.deadline, self.pace)
        self.trials += measured
        if measured < len(trials):
            self.stopped_early = True
        return out

    def _attrs(self, cand: Mapping[str, Any], attribute: Optional[str] = None) -> Dict[str, str]:
        return {str(n): attribute or self.s.default_attribute for n in cand.get("attr") or []}

    # -- candidates ----------------------------------------------------------------------

    def _allowed(self, cand: Mapping[str, Any]) -> bool:
        path = cand.get("path") or []
        return bool(path) and not any(int(n) in self.s.avoid or int(n) in self.removed for n in path)

    def _sets(self) -> WeaponSets:
        return WeaponSets(self.wi.points or {}, self.s.weapon_points_missing)

    def _tree(self, max_cost: int) -> Dict[str, Any]:
        """The session's tree, with weapon-set paths when the build can take any."""
        sets = self._sets()
        if sets.count and sets.max:
            tree = self.wi.tree(max_cost, self.s.types, weapon_sets=True)
        else:
            tree = self.wi.tree(max_cost, self.s.types)
        self.set_of = {int(a["id"]): int(a["weapon_set"]) for a in tree.get("allocated") or []
                       if a.get("weapon_set")}
        return tree

    @staticmethod
    def _trial(cand: Mapping[str, Any], add: Sequence[int], attributes: Mapping[str, str]) -> Dict[str, Any]:
        trial: Dict[str, Any] = {"add": list(add)}
        if attributes:
            trial["attributes"] = dict(attributes)
        if cand.get("modes"):
            trial["alloc_mode"] = {str(n): w for n, w in cand["modes"].items()}
        elif cand.get("weapon_set"):
            trial["alloc_mode"] = int(cand["weapon_set"])
        return trial

    def _candidates(self, max_cost: int, remaining: Optional[int]) -> List[Dict[str, Any]]:
        """Reachable paths with their `cost` in passive points. A path into a weapon set that
        costs no less than the same passive in the main tree (which works in every set) is
        marked `dearer`: only a swap or a pair can make it worth it. With `remaining`, paths
        that cost more points than that are left out, except dearer ones."""
        sets = self._sets()
        cands, main = [], {}
        for c in self._tree(max_cost).get("reach") or []:
            if not self._allowed(c):
                continue
            c = dict(c)
            own = int(c.get("weapon_set") or 0)
            if own and self.live_sets is not None and own not in self.live_sets:
                continue
            cost = sets.cost({own: len(c["path"])})
            if cost is None and not own:
                continue
            c["cost"] = cost
            if not own:
                main[int(c["id"])] = cost
            cands.append(c)
        out = []
        for c in cands:
            if c.get("weapon_set"):
                other = main.get(int(c["id"]))
                c["dearer"] = c["cost"] is None or (other is not None and c["cost"] >= other)
            if remaining is not None and not c.get("dearer") and c["cost"] > remaining:
                continue
            out.append(c)
        return out

    def _measure_adds(self, max_cost: int, full: bool, remaining: Optional[int] = None) -> List[Dict[str, Any]]:
        """Measure reachable paths; returns measured candidates with `gain`, `ratio`, `stats`,
        `ok` (keeps the limits and gains) and the `attributes` used."""
        if max_cost < 1:
            return []
        cands = self._candidates(max_cost, remaining)
        if self.live_sets is not None and len(self.live_sets) < 2 and remaining is not None:
            cands = [c for c in cands if not c.get("dearer")]  # no pair to look for
        if not full:
            fresh: List[Dict[str, Any]] = []
            known: Dict[int, List[Tuple[float, Dict[str, Any]]]] = {}
            for c in cands:
                own = int(c.get("weapon_set") or 0)
                cached = self.cache.get((int(c["id"]), own))
                if cached is None or cached[0] != tuple(c["path"]) or int(c["id"]) == self.force:
                    fresh.append(c)
                else:
                    known.setdefault(own, []).append((cached[1], c))
            cands = fresh
            for group in known.values():
                group.sort(key=lambda t: t[0], reverse=True)
                cands = cands + [c for _, c in group[:REMEASURE]]
        trials = [self._trial(c, [int(n) for n in c["path"]], self._attrs(c)) for c in cands]
        measured = [self._judge(dict(c), t, r) for c, t, r in zip(cands, trials, self._eval(trials))]
        # the best paths that pass Attribute passives: try the other attributes too
        with_attr = sorted((m for m in measured if m.get("attr") and m["measured"]),
                           key=lambda m: m["ratio"], reverse=True)[:ATTRIBUTE_VARIANTS]
        variants, owners = [], []
        for m in with_attr:
            for attribute in ATTRIBUTES:
                if attribute == self.s.default_attribute:
                    continue
                variants.append(self._trial(m, m["add"], self._attrs(m, attribute)))
                owners.append(m)
        for m, t, r in zip(owners, variants, self._eval(variants)):
            alt = self._judge(dict(m), t, r)
            if alt["measured"] and (alt["ok"], alt["ratio"]) > (m["ok"], m["ratio"]):
                m.update(alt)
        if self.live_sets is None:
            self.live_sets = {int(m["weapon_set"]) for m in measured
                              if m.get("weapon_set") and m["measured"] and abs(m["gain"]) > EPS}
        for m in measured:
            if m["measured"]:
                self.cache[(int(m["id"]), int(m.get("weapon_set") or 0))] = (tuple(m["path"]), m["ratio"])
        self.adds_measured += 1
        return measured

    def _judge(self, cand: Dict[str, Any], trial: Mapping[str, Any], result: Mapping[str, Any]) -> Dict[str, Any]:
        cand["add"] = list(trial.get("add") or [])
        cand["attributes"] = dict(trial.get("attributes") or {})
        cand.setdefault("cost", len(cand["add"]))
        if not result.get("ok"):
            cand.update(measured=False, ok=False, gain=float("-inf"), ratio=float("-inf"))
            return cand
        stats = result.get("out") or {}
        gain = self._score(stats) - self.cur
        # per point; a path that costs none is compared per passive (and taken first, see _worth)
        cost = cand["cost"] if cand["cost"] and cand["cost"] > 0 else len(cand["add"])
        cand.update(measured=True, stats=stats, gain=gain, ratio=gain / max(1, cost),
                    ok=gain > EPS and self._keeps_limits(stats))
        if result.get("orphaned"):
            cand["orphaned"] = result["orphaned"]
        return cand

    @staticmethod
    def _worth(move: Mapping[str, Any]) -> Tuple[bool, float, int]:
        """What decides between moves: free ones first, then the gain per point."""
        return (move["cost"] <= 0, move["ratio"], -len(move["add"]))

    def _tabu(self, move: Mapping[str, Any]) -> Tuple[Any, ...]:
        if move.get("tabu"):
            return tuple(move["tabu"])
        return ("add", tuple(move["add"]), int(move.get("weapon_set") or 0))

    def _best_add(self, remaining: int, seed: Optional[int]) -> Optional[Dict[str, Any]]:
        full = self.adds_measured % FULL_REMEASURE_EVERY == 0
        if self._sets().count:  # a weapon-set path may cost fewer points than it is long
            longest = self.s.max_path_cost
        else:
            longest = min(self.s.max_path_cost, remaining)
        measured = self._measure_adds(longest, full, remaining)
        single = [m for m in measured if m["ok"] and not m.get("dearer")]
        if self.adds_measured == 1:
            self.initial_cache = dict(self.cache)
            self.first_ranking = sorted(single, key=lambda m: m["ratio"], reverse=True)
        good = [m for m in single if m["cost"] <= remaining and self._tabu(m) not in self.tabu]
        if seed is not None:
            picked = [m for m in good if int(m["id"]) == seed]
            return max(picked, key=self._worth) if picked else None
        best = max(good, key=self._worth) if good else None
        if best is None or best["cost"] > 0:
            pair = self._best_pair(measured, remaining)
            if pair is not None and (best is None or self._worth(pair) > self._worth(best)):
                return pair
        return best

    def _best_pair(self, measured: Sequence[Mapping[str, Any]], remaining: int) -> Optional[Dict[str, Any]]:
        """One path into each of two weapon sets, taken together."""
        live = sorted(self.live_sets or ())
        if len(live) < 2:
            return None
        sets = self._sets()
        pool = {n: sorted((m for m in measured if m.get("weapon_set") == n and m["measured"] and m["gain"] > EPS),
                          key=lambda m: m["gain"] / len(m["add"]), reverse=True)[:PAIR_ADDS] for n in live}
        pairs, trials = [], []
        for i, first in enumerate(live):
            for second in live[i + 1:]:
                for a in pool[first]:
                    for b in pool[second]:
                        if set(a["add"]) & set(b["add"]):
                            continue
                        cost = sets.cost({first: len(a["add"]), second: len(b["add"])})
                        if cost is None or cost > remaining:
                            continue
                        move = {"id": a["id"], "name": f"{a.get('name')} + {b.get('name')}", "type": a.get("type"),
                                "kind": "pair", "path": a["add"] + b["add"], "cost": cost,
                                "modes": {**{n: first for n in a["add"]}, **{n: second for n in b["add"]}}}
                        move["tabu"] = ("pair", tuple(a["add"]), tuple(b["add"]), first, second)
                        if move["tabu"] in self.tabu:
                            continue
                        pairs.append(move)
                        trials.append(self._trial(move, move["path"], {**a["attributes"], **b["attributes"]}))
        judged = [self._judge(m, t, r) for m, t, r in zip(pairs, trials, self._eval(trials))]
        good = [m for m in judged if m["ok"]]
        return max(good, key=self._worth) if good else None

    def _best_swap(self, remaining: int) -> Optional[Dict[str, Any]]:
        left = self.s.respec - self.taken_back
        if left < 1:
            return None
        tree = self._tree(0)
        sets, set_of = self._sets(), dict(self.set_of)
        protected = self.s.keep | self.required | self.added
        removable = [a for a in tree.get("allocated") or []
                     if a.get("removable") and int(a["id"]) not in protected]
        removals = []
        results = self._eval([{"remove": [int(a["id"])]} for a in removable])
        for a, r in zip(removable, results):
            if not r.get("ok"):
                continue
            orphans = [int(o["id"]) for o in r.get("orphaned") or []]
            if protected & set(orphans):
                continue
            refund = 1 + len(orphans)
            if refund > left:
                continue
            loss = self.cur - self._score(r.get("out") or {})
            removals.append({"node": a, "orphaned": r.get("orphaned") or [],
                             "removed": [int(a["id"])] + orphans, "refund": refund, "ratio": loss / refund})
        if not removals:
            return None
        removals.sort(key=lambda m: m["ratio"])
        removals = removals[:SWAP_REMOVALS]
        measured = self._measure_adds(self.s.max_path_cost, full=True)
        gains = sorted((m for m in measured if m["measured"] and m["gain"] > EPS),
                       key=lambda m: m["gain"], reverse=True)
        pool = [m for m in gains if not m.get("dearer")][:SWAP_ADDS]
        dearer = [m for m in gains if m.get("dearer")]
        pairs, trials = [], []
        for rem in removals:
            gone = set(rem["removed"])
            back = _count(set_of.get(n, 0) for n in rem["removed"])
            # a passive given up in a weapon set makes room for another one in that set
            for add in pool + [m for m in dearer if m["weapon_set"] in back][:SWAP_ADDS]:
                anchors = {int(n) for n in add.get("anchors") or []}
                if anchors and anchors <= gone:
                    continue
                cost = sets.cost({int(add.get("weapon_set") or 0): len(add["add"])}, back)
                if cost is None or cost > remaining:
                    continue
                key = ("swap", int(rem["node"]["id"]), tuple(add["add"]), int(add.get("weapon_set") or 0))
                if key in self.tabu:
                    continue
                trial = {**self._trial(add, add["add"], add["attributes"]), "remove": [int(rem["node"]["id"])]}
                pairs.append((rem, add, key))
                trials.append(trial)
        best = None
        for (rem, add, key), trial, r in zip(pairs, trials, self._eval(trials)):
            if not r.get("ok"):
                continue
            stats = r.get("out") or {}
            gain = self._score(stats) - self.cur
            if gain <= EPS or not self._keeps_limits(stats):
                continue
            orphans = [int(o["id"]) for o in r.get("orphaned") or []]
            removed = [int(rem["node"]["id"])] + orphans
            cost = sets.cost({int(add.get("weapon_set") or 0): len(add["add"])},
                             _count(set_of.get(n, 0) for n in removed))
            if cost is None or cost > remaining:
                continue
            move = {**add, "kind": "swap", "remove": [int(rem["node"]["id"])], "removed": removed,
                    "removed_names": [rem["node"].get("name")] + [o.get("name") for o in r.get("orphaned") or []],
                    "cost": cost, "gain": gain, "stats": stats, "tabu": key}
            if best is None or gain > best["gain"]:
                best = move
        return best

    # -- steps -------------------------------------------------------------------------

    def _apply(self, move: Dict[str, Any], kind: str = "add") -> bool:
        change = self._trial(move, move["add"], move.get("attributes") or {})
        modes = move.get("modes") or ({int(n): int(move["weapon_set"]) for n in move["add"]}
                                      if move.get("weapon_set") else {})
        if move.get("remove"):
            change["remove"] = move["remove"]
        before = int((self.wi.points or {}).get("normal_used") or 0)
        snapshot = self.wi.export()
        stats = self.wi.apply(change)
        after = int((self.wi.points or {}).get("normal_used") or 0)
        cost = move.get("cost", len(move["add"]))
        problems = self.s.checker.problems(getattr(self.wi, "flags", None)) if self.s.checker else []
        if problems:
            self.refused.append({"change": f"passive {move.get('name')}", "why": problems})
        if after - before != cost or problems:
            # PoB allocated something else than measured (the path no longer connects as
            # it did), or flags a problem: put the session back and never try this move again
            self.wi = self.reopen(snapshot)
            self.tabu.add(self._tabu(move))
            return False
        prev = self.cur
        self.cur_stats = dict(stats)
        self.cur = self._score(stats)
        self.used += cost
        removed = [int(n) for n in move.get("removed") or []]
        if removed:
            self.taken_back += len(removed)
            self.removed.update(removed)
            self.added.difference_update(removed)
        self.added.update(int(n) for n in move["add"])
        self.steps.append({
            "kind": move.get("kind", kind), "node": int(move["id"]), "name": move.get("name"),
            "type": move.get("type"), "allocate": [int(n) for n in move["add"]],
            "attributes": dict(move.get("attributes") or {}), "deallocate": removed,
            "deallocate_names": list(move.get("removed_names") or []),
            **({"weapon_sets": {int(n): int(w) for n, w in modes.items()}} if modes else {}),
            "points": cost, "fast_gain": round(self.cur - prev, 4)})
        return True

    def _require(self) -> None:
        for ref in self.s.require:
            tree = self.wi.tree(0, self.s.types, nodes=[ref])
            matches = (tree.get("wanted") or [{}])[0].get("nodes") or []
            if not matches:
                raise SearchError(f"PoB's tree has no passive called '{ref}' (give its name or id)")
            have = [m for m in matches if m.get("allocated")]
            if have:
                self.required.update(int(m["id"]) for m in have)
                continue
            reachable = [m for m in matches if m.get("path") and not m.get("ascendancy")]
            if not reachable:
                raise SearchError(f"{matches[0].get('name')} cannot be reached from this tree")
            best = min(reachable, key=lambda m: len(m["path"]))
            blocked = [int(n) for n in best["path"] if int(n) in self.s.avoid]
            if blocked:
                raise SearchError(f"the shortest path to {best.get('name')} passes a passive in avoid "
                                  f"({', '.join(map(str, blocked))}); find_routes can look for another way")
            if self.used + len(best["path"]) > self.s.budget:
                raise SearchError(f"{best.get('name')} needs {len(best['path'])} points, but only "
                                  f"{self.s.budget - self.used} are available; raise points")
            move = {**best, "add": [int(n) for n in best["path"]], "attributes": self._attrs(best),
                    "cost": len(best["path"]), "kind": "require"}
            if not self._apply(move, "require"):
                if self.refused:
                    raise SearchError(f"with {best.get('name')} PoB flags: {'; '.join(self.refused[-1]['why'])}")
                raise SearchError(f"PoB could not allocate the path to {best.get('name')}")
            self.required.add(int(best["id"]))

    def run(self, seed: Optional[int] = None, start: Optional["Run"] = None) -> "Run":
        """Search; with `seed`, the first step takes that passive. `start` is an earlier
        run from the same tree whose first measurement this run reuses."""
        self._require()
        if start is not None and start.initial_cache:
            self.cache = dict(start.initial_cache)
            self.adds_measured = 1
            self.live_sets = start.live_sets
        self.force = seed
        first_add = True
        while len(self.steps) < self.s.max_steps:
            if self.s.out_of_time():
                self.stopped_early = True
                break
            remaining = self.s.budget - self.used
            move = None
            if remaining > 0 or free_weapon_points(self.wi.points or {}, self.s.weapon_points_missing):
                move = self._best_add(remaining, seed if first_add else None)
                if seed is not None and first_add and move is None:
                    return self  # the seed no longer fits: this run adds nothing new
                first_add = False
                self.force = None
            if move is None and self.s.respec - self.taken_back > 0:
                move = self._best_swap(remaining)
            if move is None:
                break
            self._apply(move)
        return self


# ---------------------------------------------------------------------------
# turning steps into a change list
# ---------------------------------------------------------------------------

def net_change(original: Iterable[int], steps: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The allocate / deallocate / attribute change that turns the original tree into the
    tree after `steps` (in step order)."""
    original = {int(n) for n in original}
    alloc = set(original)
    order: List[int] = []
    attributes: Dict[str, str] = {}
    sets: Dict[int, int] = {}
    for step in steps:
        for n in step.get("deallocate") or []:
            alloc.discard(int(n))
        for n in step.get("allocate") or []:
            n = int(n)
            alloc.add(n)
            if n not in order:
                order.append(n)
        attributes.update(step.get("attributes") or {})
        sets.update(step.get("weapon_sets") or {})
    allocate = [n for n in order if n in alloc and n not in original]
    deallocate = sorted(original - alloc)
    attributes = {k: v for k, v in attributes.items() if int(k) in set(allocate)}
    changes: List[Dict[str, Any]] = []
    if deallocate:
        changes.append({"type": "deallocate", "nodes": deallocate})
    if allocate:
        for own in sorted({sets.get(n, 0) for n in allocate}):
            nodes = [n for n in allocate if sets.get(n, 0) == own]
            changes.append({"type": "allocate", "nodes": nodes, **({"weapon_set": own} if own else {})})
    if attributes:
        changes.append({"type": "attributes", "nodes": attributes})
    # a weapon-set passive may cost no point, so the steps' own costs are added up
    counted = all("points" in step for step in steps)
    points = sum(int(step["points"]) for step in steps) if counted else len(allocate) - len(deallocate)
    return {"allocate": allocate, "deallocate": deallocate, "attributes": attributes, "changes": changes,
            "weapon_sets": {n: sets[n] for n in allocate if sets.get(n)}, "points": points}


def verify_runs(runs: Sequence[Run], original: Iterable[int], objective: Objective, full_base: Mapping[str, Any],
                full_calc: Callable[[List[Dict[str, Any]]], Tuple[Dict[str, Any], List[str]]]) -> List[Dict[str, Any]]:
    """Check each run's tree with PoB's full calculation (`full_calc(changes)` returns the
    stats of the build with that edit_build change list, and the problems PoB flags in it).
    A tree the full calculation finds worse than the build, or not allowed, loses its last
    steps one at a time (at most TRIM_CHECKS checks).
    Distinct trees only; best first."""
    original = list(original)
    seen: Set[Tuple[Any, ...]] = set()
    out: List[Dict[str, Any]] = []

    def judge(stats: Mapping[str, Any]) -> Tuple[float, List[Dict[str, Any]]]:
        broken = objective.breaks(stats, full_base) if objective.limits else []
        return objective.score(stats, full_base), broken

    for run in runs:
        steps = list(run.steps)
        if not steps:
            continue
        dropped = 0
        while steps:
            change = net_change(original, steps)
            key = (tuple(sorted(change["allocate"])), tuple(change["deallocate"]),
                   tuple(sorted(change["attributes"].items())), tuple(sorted(change["weapon_sets"].items())))
            if key in seen:
                break
            seen.add(key)
            if not change["changes"]:
                break
            stats, problems = full_calc(change["changes"])
            score, broken = judge(stats)
            if (score > EPS and not broken and not problems) or dropped >= TRIM_CHECKS:
                out.append({"change": change, "steps": steps, "stats": stats, "score": score,
                            "breaks": broken, "problems": problems, "dropped_steps": dropped, "run": run})
                break
            steps = steps[:-1]
            dropped += 1
    out.sort(key=lambda c: (not c["breaks"] and not c["problems"] and c["score"] > EPS, c["score"]), reverse=True)
    return out


def next_seed(first: Run, runs: Sequence[Run]) -> Optional[int]:
    """The best first pick of the first run that is a notable or keystone no run has taken."""
    taken: Set[int] = set()
    for run in runs:
        taken |= run.added
    for m in first.first_ranking:
        if m.get("type") in ("Notable", "Keystone") and int(m["id"]) not in taken:
            return int(m["id"])
    return None


__all__ = ["Settings", "Run", "SearchError", "resolve", "net_change", "verify_runs", "next_seed"]
