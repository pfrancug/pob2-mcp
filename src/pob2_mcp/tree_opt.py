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

Runs after the first start from a different first pick (the next best notable or
keystone the earlier runs did not take), so the answer offers different trees. If the
full calculation finds a tree worse than the build as it is, its last steps are dropped
one at a time until it is not.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .legality import Checker
from .objective import Objective

#: paths re-measured each step besides new or changed ones (the best by their last gain per point)
REMEASURE = 60
#: every this many steps all reachable paths are measured again
FULL_REMEASURE_EVERY = 8
#: best paths with Attribute passives also measured with the other two attributes
ATTRIBUTE_VARIANTS = 10
#: weakest allocated passives and best paths paired up when looking for a swap
SWAP_REMOVALS = 8
SWAP_ADDS = 25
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
                 checker: Optional[Checker] = None) -> None:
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
        self.avoid: Set[int] = set()
        self.keep: Set[int] = set()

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
        self.cache: Dict[int, Tuple[Tuple[int, ...], float]] = {}
        self.tabu: Set[Tuple[Any, ...]] = set()
        self.adds_measured = 0
        self.first_ranking: List[Dict[str, Any]] = []
        #: the first measurement's results, shared with later runs (same starting tree)
        self.initial_cache: Dict[int, Tuple[Tuple[int, ...], float]] = {}
        self.force: Optional[int] = None
        self.stopped_early = False
        self.trials = 0
        #: steps taken back because PoB flagged a problem after them
        self.refused: List[Dict[str, Any]] = []

    # -- numbers -----------------------------------------------------------------------

    def _score(self, stats: Mapping[str, Any]) -> float:
        return self.s.objective.score(stats, self.base)

    def _keeps_limits(self, stats: Mapping[str, Any]) -> bool:
        return not (self.s.objective.limits and self.s.objective.breaks(stats, self.base))

    def _eval(self, trials: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        self.trials += len(trials)
        return self.wi.eval(trials) if trials else []

    def _attrs(self, cand: Mapping[str, Any], attribute: Optional[str] = None) -> Dict[str, str]:
        return {str(n): attribute or self.s.default_attribute for n in cand.get("attr") or []}

    # -- candidates ----------------------------------------------------------------------

    def _allowed(self, cand: Mapping[str, Any]) -> bool:
        path = cand.get("path") or []
        return bool(path) and not any(int(n) in self.s.avoid or int(n) in self.removed for n in path)

    def _measure_adds(self, max_cost: int, full: bool) -> List[Dict[str, Any]]:
        """Measure reachable paths; returns measured candidates with `gain`, `ratio`, `stats`,
        `ok` (keeps the limits and gains) and the `attributes` used."""
        if max_cost < 1:
            return []
        tree = self.wi.tree(max_cost, self.s.types)
        cands = [c for c in tree.get("reach") or [] if self._allowed(c)]
        if not full:
            fresh, known = [], []
            for c in cands:
                cached = self.cache.get(int(c["id"]))
                if cached is None or cached[0] != tuple(c["path"]) or int(c["id"]) == self.force:
                    fresh.append(c)
                else:
                    known.append((cached[1], c))
            known.sort(key=lambda t: t[0], reverse=True)
            cands = fresh + [c for _, c in known[:REMEASURE]]
        trials = [{"add": [int(n) for n in c["path"]], "attributes": self._attrs(c) or None} for c in cands]
        for t in trials:
            if t["attributes"] is None:
                del t["attributes"]
        results = self._eval(trials)
        measured = []
        for c, t, r in zip(cands, trials, results):
            measured.append(self._judge(dict(c), t, r))
        # the best paths that pass Attribute passives: try the other attributes too
        with_attr = sorted((m for m in measured if m.get("attr") and m["measured"]),
                           key=lambda m: m["ratio"], reverse=True)[:ATTRIBUTE_VARIANTS]
        variants, owners = [], []
        for m in with_attr:
            for attribute in ATTRIBUTES:
                if attribute == self.s.default_attribute:
                    continue
                variants.append({"add": m["add"], "attributes": self._attrs(m, attribute)})
                owners.append(m)
        for m, t, r in zip(owners, variants, self._eval(variants)):
            alt = self._judge(dict(m), t, r)
            if alt["measured"] and (alt["ok"], alt["ratio"]) > (m["ok"], m["ratio"]):
                m.update(alt)
        for m in measured:
            if m["measured"]:
                self.cache[int(m["id"])] = (tuple(m["path"]), m["ratio"])
        self.adds_measured += 1
        return measured

    def _judge(self, cand: Dict[str, Any], trial: Mapping[str, Any], result: Mapping[str, Any]) -> Dict[str, Any]:
        cand["add"] = list(trial.get("add") or [])
        cand["attributes"] = dict(trial.get("attributes") or {})
        cand["cost"] = len(cand["add"]) - len(cand.get("removed") or [])
        if not result.get("ok"):
            cand.update(measured=False, ok=False, gain=float("-inf"), ratio=float("-inf"))
            return cand
        stats = result.get("out") or {}
        gain = self._score(stats) - self.cur
        cand.update(measured=True, stats=stats, gain=gain,
                    ratio=gain / max(1, len(cand["add"])),
                    ok=gain > EPS and self._keeps_limits(stats))
        if result.get("orphaned"):
            cand["orphaned"] = result["orphaned"]
        return cand

    def _best_add(self, remaining: int, seed: Optional[int]) -> Optional[Dict[str, Any]]:
        full = self.adds_measured % FULL_REMEASURE_EVERY == 0
        measured = self._measure_adds(min(self.s.max_path_cost, remaining), full)
        if self.adds_measured == 1:
            self.initial_cache = dict(self.cache)
            self.first_ranking = sorted((m for m in measured if m["ok"]), key=lambda m: m["ratio"], reverse=True)
        good = [m for m in measured if m["ok"] and len(m["add"]) <= remaining
                and ("add", tuple(m["add"])) not in self.tabu]
        if seed is not None:
            picked = [m for m in good if int(m["id"]) == seed]
            return picked[0] if picked else None
        if not good:
            return None
        return max(good, key=lambda m: (m["ratio"], -len(m["add"])))

    def _best_swap(self, remaining: int) -> Optional[Dict[str, Any]]:
        left = self.s.respec - self.taken_back
        if left < 1:
            return None
        tree = self.wi.tree(0, self.s.types)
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
        pool = sorted((m for m in measured if m["measured"] and m["gain"] > EPS),
                      key=lambda m: m["gain"], reverse=True)[:SWAP_ADDS]
        pairs, trials = [], []
        for rem in removals:
            gone = set(rem["removed"])
            for add in pool:
                anchors = {int(n) for n in add.get("anchors") or []}
                if anchors and anchors <= gone:
                    continue
                if len(add["add"]) - rem["refund"] > remaining:
                    continue
                key = ("swap", int(rem["node"]["id"]), tuple(add["add"]))
                if key in self.tabu:
                    continue
                trial = {"add": add["add"], "remove": [int(rem["node"]["id"])]}
                if add["attributes"]:
                    trial["attributes"] = add["attributes"]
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
            move = {**add, "kind": "swap", "remove": [int(rem["node"]["id"])], "removed": removed,
                    "removed_names": [rem["node"].get("name")] + [o.get("name") for o in r.get("orphaned") or []],
                    "cost": len(add["add"]) - len(removed), "gain": gain, "stats": stats, "tabu": key}
            if best is None or gain > best["gain"]:
                best = move
        return best

    # -- steps -------------------------------------------------------------------------

    def _apply(self, move: Dict[str, Any], kind: str = "add") -> bool:
        change: Dict[str, Any] = {"add": move["add"]}
        if move.get("attributes"):
            change["attributes"] = move["attributes"]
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
            self.tabu.add(move.get("tabu") or ("add", tuple(move["add"])))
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
        self.force = seed
        first_add = True
        while len(self.steps) < self.s.max_steps:
            if self.s.out_of_time():
                self.stopped_early = True
                break
            remaining = self.s.budget - self.used
            move = None
            if remaining > 0:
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
    for step in steps:
        for n in step.get("deallocate") or []:
            alloc.discard(int(n))
        for n in step.get("allocate") or []:
            n = int(n)
            alloc.add(n)
            if n not in order:
                order.append(n)
        attributes.update(step.get("attributes") or {})
    allocate = [n for n in order if n in alloc and n not in original]
    deallocate = sorted(original - alloc)
    attributes = {k: v for k, v in attributes.items() if int(k) in set(allocate)}
    changes: List[Dict[str, Any]] = []
    if deallocate:
        changes.append({"type": "deallocate", "nodes": deallocate})
    if allocate:
        changes.append({"type": "allocate", "nodes": allocate})
    if attributes:
        changes.append({"type": "attributes", "nodes": attributes})
    return {"allocate": allocate, "deallocate": deallocate, "attributes": attributes, "changes": changes,
            "points": len(allocate) - len(deallocate)}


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
                   tuple(sorted(change["attributes"].items())))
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
