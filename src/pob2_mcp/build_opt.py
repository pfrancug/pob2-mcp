"""Combined search behind optimize_build: passives, support gems and items together.

Every number comes from Path of Building. Trials use its fast calculator in a hidden
what-if session, each step is made for real in that session, and each finished build is
checked with PoB's full calculation of the build with the change list applied (the same
calculation edit_build reports). This module only decides what to try next and compares
PoB's numbers through an ``Objective``; it never computes a stat.

Moves, one swap at a time:

* gem: replace one support gem of a socket group with another support (the group keeps
  its size; a support the build already uses anywhere is not offered again, nor one of
  the same family as another support in the group, which PoB counts only once);
* unique: put a unique item in an item slot;
* anoint: anoint the amulet with a notable;
* spare: wear an item the build stores but does not wear (PoB's own slot rules say where
  it fits; the change list equips it by id, so the item it replaces stays stored);
* craft: add one mod from PoB's affix list for the base to a worn magic or rare item
  (the best tier the item level and character level allow, rolled at PoB's default
  affix quality unless told otherwise; one craft per item, built from the item as it is,
  so a slot whose item an earlier step changed gets no craft);
* passive: the steps of optimize_tree's search (``tree_opt.Run``), spending points and,
  with respec, moving them.

Before the search, every candidate is measured once on the build as it is: each support
added to each group, each unique in each slot, each anoint, each spare in each slot it
fits, each craft. Only the best few of each
(``SUPPORT_SHORTLIST``, ``ITEM_SHORTLIST``) become moves, so later rounds stay quick.

Each run alternates two phases until neither finds anything: the free phase takes the
gem or item move with the largest gain that keeps the limits, one at a time
(re-measuring the most promising moves after each step); the passive phase hands the
session to the tree search with the points that are left. Each run after the first does
without the biggest swap of every earlier run (``banned_after``), so the answer offers
real alternatives ("without this support or unique"). A build the full calculation finds worse than the
original, or in which PoB flags a new problem, loses its last steps one at a time until it
is not. A step after which PoB flags a new problem (``legality``) is taken back at once.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from . import tree_opt
from .api import Build
from .legality import Checker, share_family
from .live_gems import read_skill_groups
from .objective import Objective

EPS = tree_opt.EPS
#: best supports (by PoB's gain when added) tried in each support slot of a group
SUPPORT_SHORTLIST = 6
#: best uniques per slot, and best anoints, kept as moves after the first measurement
ITEM_SHORTLIST = 10
#: the gems' share of the time for the first measurement, when there are items to measure too
GEM_SHARE = 0.6
#: moves re-measured after each free step (the best by their last gain)
REMEASURE_FREE = 30
#: most gem and item steps in one free phase
MAX_FREE_STEPS = 12
#: most free-phase / passive-phase rounds one run takes
MAX_ROUNDS = 3
#: most full-calculation checks spent dropping steps from a build that came out worse
TRIM_CHECKS = 4


def item_text(text: str) -> str:
    """Item text as PoB shows it: one stripped line per row."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


class Settings:
    """What a run may change. `tree` is the tree search's settings (budget and respec are
    the totals for the whole run; avoid and keep already resolved to node ids)."""

    def __init__(self, objective: Objective, tree: tree_opt.Settings, passives: bool = True,
                 gem_groups: Optional[Sequence[int]] = None, gems: bool = True,
                 deadline: Optional[float] = None, checker: Optional[Checker] = None) -> None:
        self.objective = objective
        self.tree = tree
        self.passives = passives
        self.gems = gems
        self.gem_groups = set(gem_groups) if gem_groups else None
        self.deadline = deadline
        #: when the first measurement of the candidates must end, so the search has time left
        self.measure_until: Optional[float] = None
        #: refuses steps after which PoB flags a new problem (None: not checked)
        self.checker = checker

    def out_of_time(self) -> bool:
        return self.deadline is not None and time.monotonic() > self.deadline


class Catalog:
    """Candidates found before the search, measured once on the build as it is.

    supports: [{"name", "gem_id", "families"}] every support PoB knows.
    uniques: {slot: [{"name", "text"}]} uniques that fit each slot.
    anoints: [{"id", "name"}] notables the amulet can be anointed with (slot `anoint_slot`).
    spares: [{"id", "name", "slots", "text"}] stored items not worn, with the slots they fit.
    crafts: {slot: [{"id", "mod", "group", "text"}]} the item in that slot with one mod added.
    """

    def __init__(self, supports: Sequence[Mapping[str, Any]] = (),
                 uniques: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
                 anoints: Sequence[Mapping[str, Any]] = (), anoint_slot: str = "Amulet",
                 spares: Sequence[Mapping[str, Any]] = (),
                 crafts: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None) -> None:
        self.supports = [dict(s) for s in supports]
        self.uniques = {slot: [dict(u) for u in items] for slot, items in (uniques or {}).items()}
        self.anoints = [dict(a) for a in anoints]
        self.anoint_slot = anoint_slot
        self.spares = [dict(s) for s in spares]
        self.crafts = {slot: [dict(c) for c in items] for slot, items in (crafts or {}).items()}
        #: per group: the supports worth trying there, best first
        self.shortlist: Dict[int, List[Dict[str, Any]]] = {}
        #: item moves kept after the first measurement
        self.item_moves: List[Dict[str, Any]] = []
        self.trials = 0
        #: how many candidates were measured, and how many the time did not reach
        self.not_measured: Dict[str, int] = {}
        self.measured = {"supports": 0, "uniques": 0, "anoints": 0, "spares": 0, "crafts": 0}

    def prepare(self, wi: Any, objective: Objective, base: Mapping[str, Any], settings: Settings) -> None:
        """Measure every candidate once on the session's build (which must be the original).
        With `settings.measure_until` it stops then; `not_measured` counts what was left."""
        cur = objective.score(base, base)
        pace = 0.0

        def evaluate(trials: List[Dict[str, Any]], until: Optional[float]) -> Tuple[List[Dict[str, Any]], int]:
            nonlocal pace
            results, done, pace = tree_opt.timed_eval(wi, trials, until, pace)
            self.trials += done
            return results, done

        def count(kind: str, done: int, total: int) -> None:
            self.measured[kind] += done
            if done < total:
                self.not_measured[kind] = self.not_measured.get(kind, 0) + total - done

        def gain_of(result: Mapping[str, Any]) -> float:
            if not result.get("ok"):
                return float("-inf")
            return objective.score(result.get("out") or {}, base) - cur

        moves = self._item_candidates()
        until = settings.measure_until
        if settings.gems:
            gems_until = until
            if until is not None and moves:  # leave the items their share
                now = time.monotonic()
                gems_until = now + (until - now) * GEM_SHARE
            used = used_supports(wi.groups)
            for group in wi.groups:
                index = int(group["index"])
                if not _gem_group_allowed(group, settings):
                    continue
                pool = [s for s in self.supports if s["name"].lower() not in used]
                trials = [{"gems": [[index, len(group.get("gems") or []) + 1, s["gem_id"]]]} for s in pool]
                results, done = evaluate(trials, gems_until)
                count("supports", done, len(trials))
                scored = sorted(((gain_of(r), s) for s, r in zip(pool, results)), key=lambda t: t[0], reverse=True)
                self.shortlist[index] = [dict(s, added_gain=g) for g, s in scored[:SUPPORT_SHORTLIST] if g > EPS]

        # the short lists first: a time limit then cuts the longest one
        sizes: Dict[str, int] = {}
        for m in moves:
            sizes[m["kind"]] = sizes.get(m["kind"], 0) + 1
        moves.sort(key=lambda m: sizes[m["kind"]])
        results, done = evaluate([m["trial"] for m in moves], until)
        for kind, size in sizes.items():
            count(kind + "s", sum(m["kind"] == kind for m in moves[:done]), size)
        kept: Dict[str, List[Dict[str, Any]]] = {}
        for m, r in zip(moves, results):
            m["gain"] = gain_of(r)
            m["stats"] = r.get("out") or {}
            if m["gain"] > float("-inf"):
                kept.setdefault(m["kind"] + ":" + m["slot"], []).append(m)
        for group_moves in kept.values():
            group_moves.sort(key=lambda m: m["gain"], reverse=True)
            self.item_moves += group_moves[:ITEM_SHORTLIST]

    def _item_candidates(self) -> List[Dict[str, Any]]:
        """Every item move there is to measure."""
        moves: List[Dict[str, Any]] = []
        for slot, items in self.uniques.items():
            for u in items:
                moves.append({"kind": "unique", "key": ("unique", slot, u["name"]), "slot": slot,
                              "item": u["name"], "trial": {"item": {"slot": slot, "text": item_text(u["text"])}}})
        for a in self.anoints:
            moves.append({"kind": "anoint", "key": ("anoint", self.anoint_slot, int(a["id"])),
                          "slot": self.anoint_slot, "notable": a["name"],
                          "trial": {"anoint": {"slot": self.anoint_slot, "node": int(a["id"])}}})
        for spare in self.spares:
            for slot in spare.get("slots") or []:
                moves.append({"kind": "spare", "key": ("spare", slot, str(spare["id"])), "slot": slot,
                              "item_id": str(spare["id"]), "item": spare.get("name"),
                              "trial": {"item": {"slot": slot, "text": item_text(spare["text"])}}})
        for slot, crafts in self.crafts.items():
            for c in crafts:
                moves.append({"kind": "craft", "key": ("craft", slot, str(c.get("group") or c["id"])), "slot": slot,
                              "mod": c["mod"], "affix": c.get("affix"), "mod_id": c["id"],
                              "trial": {"item": {"slot": slot, "text": item_text(c["text"])}}})
        return moves


def used_supports(groups: Sequence[Mapping[str, Any]]) -> Set[str]:
    """Names (lower case) of the supports in any socket group."""
    return {str(g.get("name") or "").lower() for group in groups for g in group.get("gems") or []
            if g.get("support")}


def _gem_group_allowed(group: Mapping[str, Any], settings: Settings) -> bool:
    if settings.gem_groups is not None and int(group["index"]) not in settings.gem_groups:
        return False
    return group.get("enabled", True) and any(g.get("support") for g in group.get("gems") or [])


def gem_moves(groups: Sequence[Mapping[str, Any]], catalog: Catalog, settings: Settings) -> List[Dict[str, Any]]:
    """Support swaps for the session's groups as they are now: each support slot of an
    allowed group, filled with each shortlisted support the build does not use yet."""
    used = used_supports(groups)
    moves = []
    for group in groups:
        index = int(group["index"])
        if not _gem_group_allowed(group, settings):
            continue
        for slot, gem in enumerate(group.get("gems") or [], 1):
            if not gem.get("support"):
                continue
            for s in catalog.shortlist.get(index, []):
                if s["name"].lower() in used:
                    continue
                if any(share_family(s, other) for i, other in enumerate(group.get("gems") or [], 1)
                       if i != slot and other.get("support") and other.get("enabled", True)):
                    continue
                moves.append({"kind": "gem", "key": ("gem", index, slot, s["name"]), "group": index,
                              "slot": slot, "old": gem.get("name"), "new": s["name"],
                              "trial": {"gems": [[index, slot, s["gem_id"]]]}})
    return moves


class Run:
    """One combined search in its own what-if session."""

    def __init__(self, wi: Any, settings: Settings, base: Mapping[str, Any], catalog: Catalog,
                 reopen: Callable[[str], Any]) -> None:
        self.wi = wi
        self.s = settings
        self.base = dict(base)
        self.catalog = catalog
        self.reopen = reopen
        self.cur_stats: Dict[str, Any] = dict(base)
        self.cur = self._score(base)
        self.steps: List[Dict[str, Any]] = []
        self.used = 0
        self.taken_back = 0
        self.trials = 0
        self.tabu: Set[Tuple[Any, ...]] = set()
        self.last_gain: Dict[Tuple[Any, ...], float] = {}
        self.stopped_early = False
        self.pace = 0.0
        #: steps taken back because PoB flagged a problem after them
        self.refused: List[Dict[str, Any]] = []
        self.required_done = False
        #: supports, uniques and anoints this run must do without (see banned_after)
        self.banned: Set[Tuple[Any, ...]] = set()
        #: item slots an item step changed, and the spares worn so far
        self.changed_slots: Set[str] = set()
        self.worn_spares: Set[str] = set()

    # -- numbers -----------------------------------------------------------------------

    def _score(self, stats: Mapping[str, Any]) -> float:
        return self.s.objective.score(stats, self.base)

    def _keeps_limits(self, stats: Mapping[str, Any]) -> bool:
        return not (self.s.objective.limits and self.s.objective.breaks(stats, self.base))

    def _eval(self, trials: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        results, measured, self.pace = tree_opt.timed_eval(self.wi, trials, self.s.deadline, self.pace)
        self.trials += measured
        if measured < len(trials):
            self.stopped_early = True
        return results

    def out_of_time(self) -> bool:
        if self.s.out_of_time():
            self.stopped_early = True
            return True
        return False

    # -- free moves (gems and items) ---------------------------------------------------

    def _free_moves(self) -> List[Dict[str, Any]]:
        moves = gem_moves(self.wi.groups, self.catalog, self.s) if self.s.gems else []
        moves += [dict(m) for m in self.catalog.item_moves if self._still_fits(m)]
        return [m for m in moves if m["key"] not in self.tabu and what(m) not in self.banned]

    def _still_fits(self, move: Mapping[str, Any]) -> bool:
        """A craft is built from the item a slot had at the start, so it is offered only
        while that item is still there; a spare is worn in one slot at most."""
        if move["kind"] == "craft":
            return move["slot"] not in self.changed_slots
        if move["kind"] == "spare":
            return move["item_id"] not in self.worn_spares
        return True

    def _measure(self, moves: List[Dict[str, Any]]) -> None:
        for m, r in zip(moves, self._eval([m["trial"] for m in moves])):
            if not r.get("ok"):
                m.update(gain=float("-inf"), ok=False)
            else:
                stats = r.get("out") or {}
                gain = self._score(stats) - self.cur
                m.update(gain=gain, stats=stats, ok=gain > EPS and self._keeps_limits(stats))
            self.last_gain[m["key"]] = m["gain"]

    def _best_free(self, full: bool) -> Optional[Dict[str, Any]]:
        moves = self._free_moves()
        if not moves:
            return None
        if not full:
            moves.sort(key=lambda m: self.last_gain.get(m["key"], float("inf")), reverse=True)
            moves = moves[:REMEASURE_FREE]
        self._measure(moves)
        good = [m for m in moves if m.get("ok")]
        return max(good, key=lambda m: m["gain"]) if good else None

    def _snapshot_build(self) -> Build:
        return Build.loads(self.wi.export())

    def _restore(self, snapshot: str, key: Tuple[Any, ...]) -> None:
        """Put the session back as it was before a move, and never try that move again."""
        old = self.wi
        self.wi = self.reopen(snapshot)
        try:
            old.close()
        except Exception:  # noqa: BLE001 - the old session is only left behind
            pass
        self.tabu.add(key)

    def apply_free(self, move: Mapping[str, Any]) -> bool:
        """Make a gem or item move in the session for real; False (and the session put
        back) when PoB's numbers after it do not gain or break a limit."""
        snapshot = self.wi.export()
        prev = self.cur
        try:
            stats = self.wi.apply(move["trial"])
        except Exception:  # noqa: BLE001 - PoB refused the change: never try it again
            self._restore(snapshot, move["key"])
            return False
        problems = self.s.checker.problems(getattr(self.wi, "flags", None)) if self.s.checker else []
        if problems:
            self.refused.append({"change": describe(move), "why": problems})
            self._restore(snapshot, move["key"])
            return False
        score = self._score(stats)
        if score - prev <= EPS or not self._keeps_limits(stats):
            self._restore(snapshot, move["key"])
            return False
        before = Build.loads(snapshot)
        after = self._snapshot_build()
        step: Dict[str, Any] = {"part": "gem" if move["kind"] == "gem" else "item", "kind": move["kind"],
                                "key": move["key"], "fast_gain": round(score - prev, 4)}
        if move["kind"] == "gem":
            group, slot = int(move["group"]), int(move["slot"])
            gem = read_skill_groups(after)["groups"][group - 1]["gems"][slot - 1]
            step.update(group=group, slot=slot, old=move.get("old"), new=gem.get("name") or move["new"],
                        level=gem.get("level"), quality=gem.get("quality"))
        else:
            slot = move["slot"]
            old = before.items.get_item(slot)
            new = after.items.get_item(slot)
            if new is None:
                self._restore(snapshot, move["key"])
                return False
            step.update(slot=slot, text=item_text(new.raw_text),
                        old_item=_title(old.raw_text) if old is not None else None, item=_title(new.raw_text))
            if move["kind"] == "anoint":
                step["notable"] = move.get("notable")
            elif move["kind"] == "spare":
                step["item_id"] = move["item_id"]
                self.worn_spares.add(move["item_id"])
            elif move["kind"] == "craft":
                step.update(mod=move.get("mod"), affix=move.get("affix"))
            self.changed_slots.add(slot)
        self.cur_stats, self.cur = dict(stats), score
        self.steps.append(step)
        self.tabu.add(move["key"])  # the same move again changes nothing
        return True

    def free_phase(self) -> int:
        made, full = 0, True
        while made < MAX_FREE_STEPS and not self.out_of_time():
            move = self._best_free(full)
            if move is None and not full:
                move = self._best_free(True)
            if move is None:
                break
            full = False
            if self.apply_free(move):
                made += 1
        return made

    # -- passives -------------------------------------------------------------------------

    def passive_phase(self) -> int:
        t = self.s.tree
        budget = t.budget - self.used
        respec = t.respec - self.taken_back
        require = [] if self.required_done else t.require
        free = tree_opt.free_weapon_points(self.wi.points or {}, t.weapon_points_missing)
        if budget <= 0 and respec <= 0 and not require and not free:
            return 0
        settings = tree_opt.Settings(self.s.objective, max(0, budget), max(0, respec), t.max_path_cost, t.types,
                                     require=require, default_attribute=t.default_attribute,
                                     deadline=self.s.deadline, max_steps=t.max_steps, checker=self.s.checker,
                                     weapon_points_missing=t.weapon_points_missing)
        settings.avoid, settings.keep = set(t.avoid), set(t.keep)
        run = tree_opt.Run(self.wi, settings, self.base, self.reopen, current=self.cur_stats)
        try:
            run.run()
        finally:
            self.wi = run.wi
            self.trials += run.trials
            self.refused += run.refused
        self.required_done = True
        if run.stopped_early:
            self.stopped_early = True
        for step in run.steps:
            self.steps.append({**step, "part": "passive"})
        self.used += run.used
        self.taken_back += run.taken_back
        if run.steps:
            self.cur_stats, self.cur = dict(run.cur_stats), run.cur
        return len(run.steps)

    # -- the search -----------------------------------------------------------------------

    def run(self, banned: Iterable[Tuple[Any, ...]] = ()) -> "Run":
        """Search; `banned` lists supports, uniques and anoints (as `what` gives them) to do without."""
        self.banned = set(banned)
        free = self.s.gems or bool(self.catalog.item_moves)
        if self.s.passives and self.s.tree.require:
            self.passive_phase_require()
        for rounds in range(MAX_ROUNDS):
            made_free = self.free_phase() if free else 0
            if self.out_of_time():
                break
            if not self.s.passives or (rounds > 0 and made_free == 0):
                break
            made_passive = self.passive_phase()
            if not free or made_passive == 0 or self.out_of_time():
                break
        return self

    def passive_phase_require(self) -> None:
        """Allocate the required passives' paths before anything else."""
        steps = self.s.tree.max_steps
        self.s.tree.max_steps = 0
        try:
            self.passive_phase()
        finally:
            self.s.tree.max_steps = steps


def _title(raw: str) -> str:
    from .itemtext import pob_item_title
    return pob_item_title(item_text(raw)) or ""


# ---------------------------------------------------------------------------
# turning steps into a change list, and checking with the full calculation
# ---------------------------------------------------------------------------

def change_list(original: Iterable[int], steps: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The edit_build change list that turns the original build into the one after `steps`."""
    tree = tree_opt.net_change(original, [s for s in steps if s.get("part") == "passive"])
    gems: Dict[Tuple[int, int], Mapping[str, Any]] = {}
    items: Dict[str, Mapping[str, Any]] = {}
    for step in steps:
        if step.get("part") == "gem":
            gems[(int(step["group"]), int(step["slot"]))] = step
        elif step.get("part") == "item":
            items[str(step["slot"])] = step
    changes = list(tree["changes"])
    for (group, slot), step in sorted(gems.items()):
        change = {"type": "replace_gem", "group": group, "index": slot, "name": step["new"]}
        if step.get("level") is not None:
            change["level"] = step["level"]
        if step.get("quality") is not None:
            change["quality"] = step["quality"]
        changes.append(change)
    for slot, step in items.items():
        if step.get("kind") == "spare":
            changes.append({"type": "equip", "slot": slot, "item_id": step["item_id"]})
        else:
            changes.append({"type": "item", "slot": slot, "text": step["text"]})
    return {"changes": changes, "points": tree["points"], "allocate": tree["allocate"],
            "deallocate": tree["deallocate"], "weapon_sets": tree["weapon_sets"], "gems": len(gems), "items": len(items)}


def verify_runs(runs: Sequence[Run], original: Iterable[int], objective: Objective, full_base: Mapping[str, Any],
                full_calc: Callable[[List[Dict[str, Any]]], Tuple[Dict[str, Any], List[str]]]) -> List[Dict[str, Any]]:
    """Check each run's build with PoB's full calculation (`full_calc(changes)` returns the
    stats of the build with that edit_build change list, and the problems PoB flags in it).
    A build the full calculation finds worse, or not allowed, loses its last steps one at a time (at most TRIM_CHECKS checks). Distinct change
    lists only; best first."""
    original = list(original)
    seen: Set[str] = set()
    shapes: Set[Tuple[Any, ...]] = set()
    out: List[Dict[str, Any]] = []
    for run in runs:
        steps = list(run.steps)
        dropped = 0
        while steps:
            change = change_list(original, steps)
            key = json.dumps(change["changes"], sort_keys=True)
            if key in seen or not change["changes"]:
                break
            seen.add(key)
            stats, problems = full_calc(change["changes"])
            score = objective.score(stats, full_base)
            broken = objective.breaks(stats, full_base) if objective.limits else []
            if (score > EPS and not broken and not problems) or dropped >= TRIM_CHECKS:
                same = signature(change)
                if same not in shapes:
                    shapes.add(same)
                    out.append({"change": change, "steps": steps, "stats": stats, "score": score,
                                "breaks": broken, "problems": problems, "dropped_steps": dropped, "run": run})
                break
            steps = steps[:-1]
            dropped += 1
    out.sort(key=lambda c: (not c["breaks"] and not c["problems"] and c["score"] > EPS, c["score"]), reverse=True)
    return out


def describe(move: Mapping[str, Any]) -> str:
    """A gem or item move in a few words."""
    if move["kind"] == "gem":
        return f"support {move.get('new')} instead of {move.get('old')} in group {move.get('group')}"
    if move["kind"] == "anoint":
        return f"anoint {move.get('notable')}"
    if move["kind"] == "craft":
        return f"crafted mod {move.get('mod')} on {move['slot']}"
    return f"{move.get('item')} in {move['slot']}"


def what(move: Mapping[str, Any]) -> Tuple[Any, ...]:
    """What a gem or item move brings in, wherever it goes: the support, the unique (in
    that kind of slot), or the anoint."""
    key = tuple(move.get("key") or ())
    if not key:
        return ()
    if key[0] == "gem":
        return ("gem", str(key[3]).lower())
    if key[0] == "unique":
        return ("unique", str(key[1]).rstrip(" 0123456789"), key[2])
    if key[0] == "spare":
        return ("spare", key[2])
    return key


def banned_after(runs: Sequence[Run]) -> Optional[Set[Tuple[Any, ...]]]:
    """What the next run must do without: the first gem or item each earlier run brought
    in (its biggest swap), so each further candidate is a real alternative. None when an
    earlier run made no gem or item swap to leave out."""
    banned: Set[Tuple[Any, ...]] = set()
    for run in runs:
        first = next((step for step in run.steps if step.get("key") and what(step) not in banned), None)
        if first is None:
            return None
        banned.add(what(first))
    return banned


def signature(change: Mapping[str, Any]) -> Tuple[Any, ...]:
    """Two results with the same passives, the same supports brought in and the same
    items are the same build, whichever socket slot each support went to."""
    gems = sorted((c["group"], str(c["name"]).lower()) for c in change["changes"] if c.get("type") == "replace_gem")
    items = sorted((c["slot"], c.get("text") or "id " + str(c.get("item_id")))
                   for c in change["changes"] if c.get("type") in ("item", "equip"))
    return (tuple(sorted(change["allocate"])), tuple(change["deallocate"]),
            tuple(sorted((change.get("weapon_sets") or {}).items())), tuple(gems), tuple(items))


__all__ = ["Settings", "Catalog", "Run", "change_list", "verify_runs", "banned_after", "gem_moves",
           "used_supports", "item_text", "what", "signature"]
