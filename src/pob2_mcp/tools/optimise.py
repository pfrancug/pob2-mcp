"""Optimise tools: the tree and build searches, the leveling order and party buffs."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import diagnostics, engine, ingame, legality, undo
from ..api import Build
from ..exceptions import PoB2Error
from ..itemtext import pob_item_title
from ..live import LiveSession
from ..live_validate import resolve_gem
from ..objective import Objective
from ..pob_calc import calculate
from . import build as build_tools, changes as changes_tools, common
from . import evaluate as evaluate_tools, rankings as rankings_tools, sets as sets_tools
from .common import mcp

#: most seconds optimize_tree searches by default (the full-calculation checks come after)
OPTIMIZE_SECONDS = 120

#: most changes an answer lists as left out because PoB flags them
MAX_NOT_ALLOWED = 10

#: parts of a build's XML that say how PoB shows it, or repeat its results: looking around in PoB
#: changes them, not the build
_ONLY_SHOWN = re.compile(r'\sviewMode="[^"]*"|<TreeView\b[^>]*/>|<Section\b[^>]*/>'
                         r'|<(?:PlayerStat|MinionStat|FullDPSSkill)\b[^>]*/>')

_CHANGED = ("nothing was applied: the build open in Path of Building was changed since this was measured, so the "
            "numbers are not about it any more. Run it again")


class _Work:
    """What a tool's body keeps between its runs, and what its `apply` needs afterwards. The body
    runs a second time, in PoB on screen, when the hidden PoB stops on the way (background.py):
    the time already used then still counts, and a finished search is not done again."""

    def __init__(self, expected_build: str = "", writes_file: bool = False) -> None:
        self.expected = expected_build
        #: `apply` will write a saved build's file: refused at once when that build is open in PoB
        self.writes_file = writes_file
        self.started: Optional[float] = None
        self.found: Optional[SimpleNamespace] = None
        #: the open build as PoB on screen gave it, and its path or name
        self.on_screen = ""
        self.measured = ""

    def clock(self) -> float:
        """When the first run began."""
        if self.started is None:
            self.started = time.monotonic()
        return self.started

    def read(self, bridge: Any) -> str:
        """The XML of the build this is about."""
        xml = bridge.read()
        place = getattr(bridge, "place", None)
        if self.writes_file and place is not None and place.file:
            changes_tools._not_on_screen(Path(place.file), place.label or bridge.open_name)
        self.on_screen = place.xml if place is not None else xml
        self.measured = getattr(bridge, "open_file", None) or getattr(bridge, "open_name", None) or self.expected
        return xml

    def search(self, bridge: Any, search: Callable[[Any, float], SimpleNamespace]) -> SimpleNamespace:
        if self.found is None:
            self.found = search(bridge, self.clock())
        return self.found

    def changed(self, now: str) -> bool:
        """Is `now`, a new read of the open build, another build than the one measured?"""
        return _fingerprint(now) != _fingerprint(self.on_screen)

    def check_file(self, now: str) -> None:
        """`changed` for a saved build's file, before `apply` writes it."""
        if self.changed(now.replace("\r", "\n")):
            raise ValueError("nothing was applied: the build's file was changed since this was measured, so the "
                             "numbers are not about it any more. Run it again")


def _fingerprint(xml: str) -> str:
    import hashlib

    return hashlib.sha256(_ONLY_SHOWN.sub("", xml).encode("utf-8", "surrogatepass")).hexdigest()


def _is_open(build: str) -> bool:
    return (build or "").strip() in ("", "open")


def _finish(answer: Dict[str, Any], work: _Work, apply: int, build: str = "") -> Dict[str, Any]:
    """A search's answer once the hidden PoB is done: why it was slower, and `apply` (to the
    open build, or to the file of the saved `build`)."""
    if "error" in answer:
        return answer
    alone = work.found.searched_with.get("slower_because") if work.found else None
    if alone and answer.get("slower_because") not in (None, alone):  # background.py wrote over it
        answer["slower_because"] += f"; and the search could not use its extra hidden copies throughout: {alone}"
    if not apply:
        return answer

    def put() -> Dict[str, Any]:
        if not _is_open(build):
            build_tools._apply_winner(answer, apply, edit=lambda changes: build_tools._edit_saved(
                changes, build, check=work.check_file))
            return {}
        if 1 <= apply <= len(answer["results"]):  # else _apply_winner says why not
            with common.LiveBridge(timeout=60.0) as screen:
                now = screen.read(expect=work.measured or None)
            if work.changed(now):
                return {"error": _CHANGED + ", or pass a result's `changes` to edit_build if they still fit"}
        build_tools._apply_winner(answer, apply, work.measured)
        return {}
    failed = common._safe(put)
    if failed:
        answer["applied"] = failed
    return common._clean(answer)


def _full_check(xml: str, keys: List[str], bridge: Any, checker: legality.Checker,
                remarks: Dict[str, List[str]]) -> Callable[[List[Dict[str, Any]]], Tuple[Dict[str, Any], List[str]]]:
    """What the searches' `verify_runs` calls: PoB's full calculation of the build with a
    change list applied, and the problems PoB flags in it that the build did not have.
    Lines that are only worth knowing go to `remarks` (by change list)."""
    def check(changes: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
        build = Build.loads(xml)
        changes_tools._apply_changes(build, changes, bridge)
        result = calculate(build.serialize(), groups=False, bridge=bridge, flags=True)
        remarks[json.dumps(changes, sort_keys=True)] = checker.remarks(result.flags)
        return common._pick(result.output, keys), checker.problems(result.flags)
    return check


def _add_flags(answer: Dict[str, Any], checker: legality.Checker, runs: List[Any],
               checked: List[Dict[str, Any]], endless: List[str]) -> None:
    """What PoB flags about the build as it is, and what the search left out because of it."""
    if endless:
        answer["infinite_damage"] = (f"PoB gives an infinite {', '.join(endless)} for some changes tried (a minion "
                                     "without an attack time, for example), so those were left out")
    if not checker.available:
        answer["not_checked"] = ("PoB's warnings (gem groups, lineage supports, requirements) could not be checked "
                                 "on the results: restart PoB so it loads the current bridge")
        return
    now = legality.lines(checker.base)
    if now:
        answer["already_flagged"] = now
    left_out: Dict[str, Dict[str, Any]] = {}
    for run in runs:
        for entry in run.refused:
            left_out.setdefault(entry["change"], entry)
    for entry in checked:
        if entry["problems"]:
            left_out.setdefault(json.dumps(entry["change"]["changes"]),
                                {"changes": entry["change"]["changes"], "why": entry["problems"]})
    if left_out:
        answer["not_allowed"] = list(left_out.values())[:MAX_NOT_ALLOWED]


def _stopped(max_seconds: int, runs: List[Any], not_measured: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """`stopped_early`, when the time was up before the search was done: what it did not reach."""
    if not not_measured and not any(r.stopped_early for r in runs):
        return {}
    if any(r.stopped_early for r in runs):
        text = f"the search used its {max_seconds} s before it finished"
    else:
        text = f"the time for measuring (part of the {max_seconds} s) was up before everything was measured"
    if not_measured:
        text += "; not measured at all: " + ", ".join(f"{n} {kind}" for kind, n in not_measured.items())
    return {"stopped_early": text + ". What it did not try may still help: raise max_seconds, or give it less "
                                    "to try (fewer parts, groups or slots)"}


def _no_result(checked: List[Any], stopped: bool, what: str, whole: str) -> str:
    """The note of an answer without results. A search cut short has not shown that nothing helps."""
    if checked:
        note = f"PoB's full calculation found none of the {whole} better than the build as it is and allowed"
    elif stopped:
        return (f"no {what} that helps was found before the time was up. The search did not finish, so this does "
                "not say that there is none")
    else:
        note = f"PoB found no {what} that helps within these limits"
    return note + ("; the search did not finish, so there may be others" if stopped else "")


def _fast_total(entry: Dict[str, Any]) -> float:
    """What the fast calculator said the kept steps gain together."""
    return round(sum(step.get("fast_gain") or 0 for step in entry["steps"]), 4)


def _point_numbers(pts: Dict[str, Any], quest_points: Optional[int], level: Any) -> Dict[str, Any]:
    """The level and the quest points a search's point count assumes, as numbers."""
    every = pts.get("quest_points")
    counted = quest_points if quest_points is not None else every
    out = {"level": int(level)} if level else {}
    if counted is not None:
        out["quest_points"] = int(counted)
    return out


def _missing_weapon_points(points: Dict[str, Any], quest_points: Optional[int]) -> int:
    """Weapon-set points PoB counts that the character does not have: each quest point not
    earned is also one weapon-set point fewer (PoB takes both from the same quests)."""
    every = points.get("quest_points")
    return 0 if quest_points is None or every is None else max(0, int(every) - int(quest_points))


def _weapon_set_points(points: Dict[str, Any], missing: int) -> Dict[str, Any]:
    """The `points.weapon_sets` part of an answer; empty when the build has no such points."""
    from .. import tree_opt

    sets = tree_opt.WeaponSets(points, missing)
    if not sets.count or not sets.max:
        return {}
    free = sets.free()
    return {"weapon_sets": {"max": sets.max, "used": {str(n): sets.used[n] for n in free},
                            "free_now": {str(n): room for n, room in free.items()}}}


def _step_sets(step: Dict[str, Any]) -> Dict[str, Any]:
    """Which weapon set a passive step goes into, when it is not the main tree."""
    sets = sorted(set((step.get("weapon_sets") or {}).values()))
    if not sets:
        return {}
    return {"weapon_set": sets[0]} if len(sets) == 1 else {"weapon_sets": sets}


def _node_names(ids: List[int], names: Dict[int, str]) -> List[Dict[str, Any]]:
    return [{"id": n, "name": names.get(n)} for n in ids]


@mcp.tool()
def optimize_tree(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None, points: Optional[int] = None,
                  respec: int = 0, require: Optional[List[str]] = None, avoid: Optional[List[str]] = None,
                  keep: Optional[List[str]] = None, max_path_cost: Optional[int] = None, types: Optional[List[str]] = None,
                  candidates: int = 3, fields: Optional[List[str]] = None,
                  apply: int = 0, max_seconds: int = OPTIMIZE_SECONDS,
                  expected_build: str = "", quest_points: Optional[int] = None,
                  keep_requirements: bool = True, spirit_free: Optional[float] = None,
                  build: str = "") -> Dict[str, Any]:
    """Find a better passive tree for a build (default: the open one): spend points (and, with `respec`,
    move points) where PoB says they help most. Works on hidden copies; the open build is
    not changed and nothing is saved. Returns the best few trees, each with a change list
    ready for edit_build.

    How it searches: every passive reachable within `max_path_cost` points is measured
    with its whole path (PoB's fast calculator); the path with the best gain per point
    that keeps the limits is allocated in the hidden copy, and the search repeats until
    the points run out or nothing gains. With `respec`, it also tries swaps: take back an
    allocated passive (and any passive that would lose its connection) and spend the
    points elsewhere, while that gains. A second search from the same start looks at longer
    paths, which finds some trees the first cannot see, and the better tree comes first.
    Each further candidate starts from a different first notable or keystone. Every finished tree is checked with PoB's full calculation
    of the build with the change list applied; a tree that comes out worse loses its last
    steps until it is not. The configuration is never changed.

    Weapon-set points: PoB counts a passive in a weapon set for that set only, and the
    points spent are those of the fullest set. So passives can go into a set that has fewer
    than another for no point at all, and one point pays for a passive in each of two sets.
    The search uses both; such steps say `weapon_set` (or `weapon_sets` for one path in each
    of two), and `points.weapon_sets` shows what each set has used and can still take free.

    Only trees PoB allows are returned: a step after which PoB's warnings show a new problem
    (too many points, a requirement no longer met, ...) is not taken and is listed under
    `not_allowed` with PoB's reason. `already_flagged` is what PoB flags about the build now.

    metric / goals / limits: what "better" means, as evaluate_many (goals replace metric;
      limits are kept by every step, e.g. [{"capped": "elemental"}]).
    points: how many more points the tree may use than now (default: the unspent points
      PoB counts; more than that plans ahead).
    quest_points: how many passive points from quests the character really has. PoB
      assumes all of them; `points.assumed` in the answer says what was counted.
    respec: most allocated points the search may take back and spend elsewhere (0 = only
      spend points).
    require: passives (names or ids) the tree must have; their paths are allocated first
      and count against points. avoid: passives never to allocate (every passive of that
      name). keep: allocated passives a respec must not take back.
    max_path_cost: longest path measured in one step, 1 to 10 (default: a search with 4,
      then one with 8 while time is left; a number searches with that one only). types: passive types a step may
      aim for and a respec may take back (default Normal, Notable, Keystone).
    candidates: how many different trees to return (1 to 5). fields: stats to report
      (default the get_stats headline list). max_seconds: time for the search (10 to 600).
    keep_requirements: keep Strength, Dexterity and Intelligence at what the gems and items
      need, and Spirit not over-reserved (default true).
    spirit_free: the free Spirit the game shows, when it differs from PoB's (PoB charges too
      little for banners in Enduring Legacy). Spirit is then kept by the game's number.

    Each candidate has `changes` (pass to edit_build as is: deallocate, allocate, and the
    attribute chosen for each Attribute passive), the points it uses, the steps in order,
    PoB's full numbers after the change (`stats`) and their `change` against `base`,
    `score`/`gain` from the full calculation and `fast_score`/`fast_gain` from the fast one
    (trust the full one). Apply one with edit_build, then get_stats to confirm.

    apply: a result rank (1 = the best) to put into the open build right away, as
    edit_build would: not saved, one undo_edit step, and PoB's before/after under
    `applied`. Default 0: change nothing. If the open build was changed, or another one opened,
    during the search, nothing is applied. With `build` that build's file is changed instead: written
    at once, with a backup and an undo step (undo_edit with build); refused while it is open in PoB.
    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    from .. import tree_opt

    work = _Work(expected_build, writes_file=bool(apply) and not _is_open(build))

    def prepare() -> Tuple[Objective, List[str], List[str]]:
        objective = Objective.parse(metric, goals, limits)
        if not 1 <= candidates <= 5:
            raise ValueError("candidates is 1 to 5")
        if max_path_cost is not None and not 1 <= max_path_cost <= 10:
            raise ValueError("max_path_cost is 1 to 10")
        if respec < 0:
            raise ValueError("respec is 0 or more points")
        if not 0 <= apply <= candidates:
            raise ValueError("apply is 0 (change nothing) or a result rank up to candidates")
        if points is not None and points < 0:
            raise ValueError("points is 0 or more")
        if spirit_free is not None and not keep_requirements:
            raise ValueError("spirit_free is used by keep_requirements, which is off")
        if not 10 <= max_seconds <= 600:
            raise ValueError("max_seconds is 10 to 600")
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        keys = objective.keys(fields or common.HEADLINE)
        if keep_requirements:
            keys = list(dict.fromkeys(keys + _REQUIREMENT_STATS))
        return objective, [known[w] for w in wanted], keys

    def search(bridge: Any, started: float) -> SimpleNamespace:
        objective, aims, keys = prepare()
        xml = work.read(bridge)
        original_build = Build.loads(xml)
        chosen = list(original_build.tree.attribute_choices().values())
        default_attribute = (max(("Strength", "Dexterity", "Intelligence"), key=chosen.count)
                             if chosen else "Strength")
        settings = tree_opt.Settings(objective, 0, respec, max_path_cost or tree_opt.PATH_COST,
                                     aims,
                                     require=list(require or []), avoid=list(avoid or []), keep=list(keep or []),
                                     default_attribute=default_attribute,
                                     deadline=started + max_seconds)

        def open_live(source: str) -> common.WhatIf:
            session = common.WhatIf(source, fields=keys, bridge=bridge)
            session.full_dps = objective.full_dps
            return session

        with engine.Sessions(bridge, open_live, fields=keys, full_dps=objective.full_dps) as sessions:
            open_session = sessions.open
            runs: List[tree_opt.Run] = []
            wi = open_session(xml)
            try:
                base = dict(wi.base)
                offset, spirit = rankings_tools._game_spirit(base, spirit_free, getattr(wi, "groups", None))
                objective.limits += _auto_limits(base, keep_requirements, False, offset)
                objective.check(base)
                checker = settings.checker = legality.Checker(getattr(wi, "flags", None), keep_requirements)
                tree = tree_opt.resolve(wi, settings)
                pts = tree.get("points") or wi.points or {}
                unspent, assumed = tree_opt.point_budget(pts, quest_points)
                settings.budget = unspent if points is None else int(points)
                settings.weapon_points_missing = _missing_weapon_points(pts, quest_points)
                weapon_points = _weapon_set_points(pts, settings.weapon_points_missing)
                free = tree_opt.free_weapon_points(pts, settings.weapon_points_missing)
                original = [int(a["id"]) for a in tree.get("allocated") or []]
                names = {int(a["id"]): a.get("name") for a in tree.get("allocated") or []}
                if settings.budget == 0 and respec == 0 and not require and not free:
                    raise ValueError("the build has no unspent passive points; give points (to plan ahead) "
                                     f"or respec (to move points). Counted: {assumed}")
                first = tree_opt.Run(wi, settings, base, open_session).run()
                wi = first.wi
                runs.append(first)
            finally:
                wi.close()
            distinct = 1
            if max_path_cost is None and not settings.out_of_time():
                wi = open_session(xml)
                try:
                    longer = tree_opt.Run(wi, settings.with_path_cost(tree_opt.LONG_PATH_COST), base,
                                          open_session).run()
                    wi = longer.wi
                finally:
                    wi.close()
                runs.append(longer)
                distinct += (longer.added, longer.removed) != (first.added, first.removed)
            while distinct < candidates and not settings.out_of_time():
                seed = tree_opt.next_seed(first, runs)
                if seed is None:
                    break
                wi = open_session(xml)
                try:
                    current = tree_opt.Run(wi, settings, base, open_session).run(seed, start=first)
                    wi = current.wi
                finally:
                    wi.close()
                runs.append(current)
                distinct += 1
            searched = round(time.monotonic() - started, 1)
            searched_with = sessions.summary()
        return SimpleNamespace(objective=objective, keys=keys, xml=xml, base=base, spirit=spirit, checker=checker,
                               budget=settings.budget, unspent=unspent, assumed=assumed, weapon_points=weapon_points,
                               original=original, names=names, runs=runs, searched=searched,
                               searched_with=searched_with, level=tree.get("level"), points=pts)

    def run() -> Dict[str, Any]:
        with common.Bridge(timeout=180.0) as bridge:
            done = work.search(bridge, search)
            objective, keys, xml, checker = done.objective, done.keys, done.xml, done.checker
            runs, names = done.runs, done.names
            full_base = common._pick(calculate(xml, groups=False, bridge=bridge).output, keys)
            remarks: Dict[str, List[str]] = {}
            checked = tree_opt.verify_runs(runs, done.original, objective, full_base,
                                           _full_check(xml, keys, bridge, checker, remarks))
        for found in runs:
            for step in found.steps:
                names.setdefault(step["node"], step.get("name"))
                for n, name in zip(step["deallocate"], step.get("deallocate_names") or []):
                    names.setdefault(n, name)
        results = []
        for entry in checked:
            if entry["breaks"] or entry["problems"] or entry["score"] <= tree_opt.EPS:
                continue
            stats, change = entry["stats"], entry["change"]
            row: Dict[str, Any] = {"rank": len(results) + 1, "points": change["points"],
                                   "changes": change["changes"]}
            if objective.weighted:
                row["score"] = round(entry["score"], 4)
                row["fast_score"] = _fast_total(entry)
            else:
                gain = stats.get(metric, 0) - full_base.get(metric, 0)
                row["gain"] = gain
                row["fast_gain"] = _fast_total(entry)
                row["gain_percent"] = rankings_tools._percent(gain, full_base.get(metric, 0))
            if objective.limits:
                row["meets_limits"] = True
            row["change"] = {k: {"before": full_base[k], "after": v, "change": v - full_base[k]}
                             for k, v in stats.items() if k in full_base and not evaluate_tools._same(v, full_base[k])}
            row["stats"] = stats
            notices = remarks.get(json.dumps(change["changes"], sort_keys=True))
            if notices:
                row["pob_notices"] = notices
            row["steps"] = [{"take": s["name"], "type": s["type"], "points": s["points"],
                             **_step_sets(s),
                             **({"required": True} if s["kind"] == "require" else {}),
                             **({"give_up": [n for n in s["deallocate_names"] if n]} if s["deallocate"] else {})}
                            for s in entry["steps"]]
            if change["deallocate"]:
                row["taken_back"] = _node_names(change["deallocate"], names)
            if entry["dropped_steps"]:
                row["dropped_steps"] = entry["dropped_steps"]
                row["note"] = (f"PoB's full calculation found the whole tree worse or not allowed, so its last "
                               f"{entry['dropped_steps']} step(s) were dropped")
            results.append(row)
            if len(results) >= candidates:
                break
        answer: Dict[str, Any] = rankings_tools._head(metric, objective, {
            "base": full_base, **({"objective": objective.summary(done.base)} if objective.active else {})})
        answer.update({
            "base": full_base,
            "points": {"available": done.budget, "unspent_now": done.unspent, "respec": respec, "assumed": done.assumed,
                       **_point_numbers(done.points, quest_points, done.level), **done.weapon_points},
            "searched_seconds": done.searched, **done.searched_with, "trials": sum(r.trials for r in runs),
            "results": results,
        })
        answer.update(_stopped(max_seconds, runs))
        if not results:
            answer["note"] = _no_result(checked, "stopped_early" in answer, "passive change", "trees")
        answer.update(done.spirit)
        _add_flags(answer, checker, runs, checked, objective.endless)
        disagreeing = ingame.disagreements()
        if disagreeing:
            answer["ingame_disagrees"] = disagreeing
        return answer

    refused = common._safe(prepare)  # before PoB is asked for anything
    if isinstance(refused, dict):
        return refused
    return _finish(common._safe(run, expected_build=expected_build, build=build), work, apply, build)


#: item slots optimize_build tries uniques in, and the unique item type each takes
BUILD_SLOTS = {"Helmet": "Helmet", "Body Armour": "Body Armour", "Gloves": "Gloves", "Boots": "Boots",
               "Belt": "Belt", "Amulet": "Amulet", "Ring 1": "Ring", "Ring 2": "Ring"}

#: slots optimize_build wears spares in and crafts on (uniques use BUILD_SLOTS only)
ITEM_SLOTS = (*BUILD_SLOTS, "Weapon 1", "Weapon 2")

BUILD_PARTS = ("passives", "gems", "uniques", "anoints", "spares", "crafts")

#: most seconds optimize_build searches by default (the full-calculation checks come after)
OPTIMIZE_BUILD_SECONDS = 180

#: most of that time the first measurement of the candidates may take
MEASURE_SHARE = 0.5

#: attribute and Spirit limits the optimisers keep unless keep_requirements is false
_REQUIREMENT_LIMITS = (("Str", "ReqStr", "Strength meets gem and item requirements"),
                       ("Dex", "ReqDex", "Dexterity meets gem and item requirements"),
                       ("Int", "ReqInt", "Intelligence meets gem and item requirements"))

#: stats the automatic limits read
_REQUIREMENT_STATS = ["Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt", "SpiritUnreserved"]
_AUTO_LIMIT_STATS = [*_REQUIREMENT_STATS, "MissingFireResist", "MissingColdResist", "MissingLightningResist", "TotalEHP"]

#: most TotalEHP may drop with protect_defences
PROTECT_EHP_DROP_PERCENT = 10


def _auto_limits(base: Dict[str, Any], requirements: bool, defences: bool, spirit_offset: float = 0) -> List[Any]:
    """The optimisers' own limits, for the stats PoB reports for this build. `spirit_offset`:
    how much more free Spirit the game shows than PoB (negative: less)."""
    from ..objective import Limit

    def has(*stats: str) -> bool:
        return all(isinstance(base.get(s), (int, float)) for s in stats)
    out = []
    if requirements:
        out += [Limit(stat, "at_least", req, name) for stat, req, name in _REQUIREMENT_LIMITS if has(stat, req)]
        if has("SpiritUnreserved"):
            out.append(Limit("SpiritUnreserved", "at_least", -spirit_offset if spirit_offset else 0,
                             "Spirit not over-reserved" + (" in game" if spirit_offset else "")))
    if defences:
        out += [Limit(f"Missing{e}Resist", "at_most", 0, f"{e} resistance capped")
                for e in ("Fire", "Cold", "Lightning") if has(f"Missing{e}Resist")]
        if has("TotalEHP"):
            out.append(Limit("TotalEHP", "max_drop_percent", PROTECT_EHP_DROP_PERCENT))
    return out


def _build_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """One step of an optimize_build result in plain terms."""
    part = step.get("part")
    if part == "gem":
        return {"part": "gem", "group": step["group"], "slot": step["slot"], "replace": step.get("old"),
                "with": step["new"]}
    if part == "item":
        out = {"part": step["kind"], "slot": step["slot"], "item": step.get("item")}
        if step.get("old_item"):
            out["replaces"] = step["old_item"]
        if step.get("notable"):
            out["notable"] = step["notable"]
        if step.get("mod"):
            out["mod"] = step["mod"]
            if step.get("affix"):
                out["affix"] = step["affix"]
        if step.get("item_id"):
            out["item_id"] = step["item_id"]
        return out
    out = {"part": "passive", "take": step.get("name"), "type": step.get("type"), "points": step.get("points"),
           **_step_sets(step)}
    if step.get("kind") == "require":
        out["required"] = True
    if step.get("deallocate"):
        out["give_up"] = [n for n in step.get("deallocate_names") or [] if n]
    return out


def _left_out(what: Tuple[Any, ...]) -> str:
    """A support, unique or anoint a candidate was searched without, in words."""
    if what[0] == "gem":
        return f"support {what[1]}"
    if what[0] == "unique":
        return f"unique {what[2]} ({what[1]})"
    if what[0] == "spare":
        return f"stored item {what[1]}"
    if what[0] == "craft":
        return f"crafted mod group {what[2]} on {what[1]}"
    return f"anoint {what[2]}" if what[0] == "anoint" else str(what)


@mcp.tool()
def optimize_build(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None, parts: Optional[List[str]] = None,
                   points: Optional[int] = None, respec: int = 0, require: Optional[List[str]] = None,
                   avoid: Optional[List[str]] = None, keep: Optional[List[str]] = None, max_path_cost: int = 4,
                   types: Optional[List[str]] = None, groups: Optional[List[int]] = None,
                   slots: Optional[List[str]] = None, keep_requirements: bool = True,
                   protect_defences: bool = True, exclude: Optional[List[str]] = None, candidates: int = 3,
                   fields: Optional[List[str]] = None, apply: int = 0, craft_roll: Optional[float] = None,
                   max_seconds: int = OPTIMIZE_BUILD_SECONDS, expected_build: str = "",
                   quest_points: Optional[int] = None, spirit_free: Optional[float] = None,
                   build: str = "") -> Dict[str, Any]:
    """Improve a build's (default: the open one's) passives, support gems and items together, one swap at a
    time, where PoB says it helps most. Works on hidden copies; the open build is not
    changed and nothing is saved. Returns the best few builds, each with one change list
    ready for edit_build.

    Moves it tries (`parts`, default all six):
      passives  spend unspent points (and, with `respec`, move points), weapon-set points
                included, as optimize_tree
      gems      replace one support gem in a socket group with another support; groups
                keep their size, and a support the build already uses is not offered again,
                nor one of the same family as another support in the group
      uniques   put a unique item PoB knows in an item slot (helmet, body armour, gloves,
                boots, belt, amulet, rings; uniques above the character's level are skipped)
      anoints   anoint the amulet with a notable PoB's Anoint button offers
      spares    wear an item the build stores but does not wear, in each slot PoB lets it
                go (the eight above and Weapon 1 / Weapon 2; items above the character's
                level are skipped). The change is an `equip` by item id, so the item it
                replaces stays stored
      crafts    add one mod to a worn magic or rare item that is not corrupted: each mod
                group PoB's affix list allows on that base, at the best tier the item level
                and character level allow, the item's existing stats left out. One craft
                per item. When PoB tracks the item's prefixes and suffixes only open ones
                are filled; otherwise PoB cannot tell them apart, so the step says
                `check_open_affix` and you should check the item has room in game
    First every candidate is measured once against the build as it is (each support added
    to each group, each unique in each slot, each anoint, each spare, each craft), and the
    best few of each are kept. Then the search alternates: the gem or item swap with the largest gain that keeps
    the limits is made, one at a time, until none gains; then the passive tree search
    spends the points; then gems and items again. Each further candidate does without the
    biggest swap of every earlier one (listed in `without`), so it is a real alternative. Every finished build is checked with PoB's full calculation of the build with
    its change list applied; one that comes out worse loses its last steps until it is not.
    The configuration is never changed.

    Only builds PoB allows are returned: a swap or passive after which PoB's warnings show a
    new problem (too many gem groups, two of one lineage support, a requirement not met,
    Spirit below zero, ...) is not taken and is listed under `not_allowed` with PoB's reason.
    `already_flagged` is what PoB flags about the build now.

    metric / goals / limits: what "better" means, as evaluate_many.
    keep_requirements: also keep Strength, Dexterity and Intelligence at what the gems and
      items need, and Spirit not over-reserved. Default true.
    spirit_free: the free Spirit the game shows, as optimize_tree.
    protect_defences: also keep elemental resistances capped and TotalEHP from dropping
      more than 10%, so a damage search does not trade away the build's defences. Default
      true; set false to search on `limits` alone.
    (A limit the build already breaks, such as a resistance below its cap now, only may
    not get worse.)
    quest_points: how many passive points from quests the character really has (PoB
      assumes all of them), as optimize_tree.
    points, respec, require, avoid, keep, max_path_cost, types: the passive search, as
      optimize_tree (points default to the unspent ones; with none, respec 0 and no free
      room in a weapon set the tree is left alone).
    groups: socket groups (1-based, as get_build lists them) whose supports may change
      (default every enabled group with supports). slots: item slots for uniques (default
      the eight above; spares and crafts also Weapon 1 and Weapon 2). exclude: support gems
      and uniques never to suggest, by name (e.g.
      lineage supports or uniques you cannot get).
    craft_roll: where in its range a crafted mod rolls, 0 (lowest) to 1 (highest); default
      PoB's own default affix quality setting.
    candidates: how many different builds to return (1 to 5). fields: stats to report
      (default the get_stats headline list). max_seconds: time for the search (20 to 900).

    Each candidate has `changes` (pass to edit_build as is: deallocate, allocate,
    attributes, replace_gem, item and equip changes), `points`, `gain`/`gain_percent` (or
    `score`) from the full calculation, `fast_gain` (or `fast_score`) from the fast one,
    `change` against `base` (PoB's full numbers), `stats`, and `steps` in the
    order taken. Apply one with edit_build, then get_stats to confirm; undo_edit puts it back.

    apply: a result rank (1 = the best) to put into the open build right away, as
    edit_build would: not saved, one undo_edit step, and PoB's before/after under
    `applied`. Default 0: change nothing. If the open build was changed, or another one opened,
    during the search, nothing is applied. With `build` that build's file is changed instead: written
    at once, with a backup and an undo step (undo_edit with build); refused while it is open in PoB.
    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    from .. import build_opt, tree_opt

    work = _Work(expected_build, writes_file=bool(apply) and not _is_open(build))

    def prepare() -> SimpleNamespace:
        objective = Objective.parse(metric, goals, limits)
        wanted_parts = [str(p).strip().lower() for p in (parts or BUILD_PARTS)]
        bad = [p for p in wanted_parts if p not in BUILD_PARTS]
        if bad or not wanted_parts:
            raise ValueError(f"parts are any of {', '.join(BUILD_PARTS)}" + (f" (not {', '.join(bad)})" if bad else ""))
        if not 1 <= candidates <= 5:
            raise ValueError("candidates is 1 to 5")
        if max_path_cost < 1 or max_path_cost > 10:
            raise ValueError("max_path_cost is 1 to 10")
        if respec < 0:
            raise ValueError("respec is 0 or more points")
        if not 0 <= apply <= candidates:
            raise ValueError("apply is 0 (change nothing) or a result rank up to candidates")
        if points is not None and points < 0:
            raise ValueError("points is 0 or more")
        if spirit_free is not None and not keep_requirements:
            raise ValueError("spirit_free is used by keep_requirements, which is off")
        if not 20 <= max_seconds <= 900:
            raise ValueError("max_seconds is 20 to 900")
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted_types = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted_types if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        if craft_roll is not None and not 0 <= craft_roll <= 1:
            raise ValueError("craft_roll is 0 (lowest roll) to 1 (highest roll)")
        slot_names = {s.lower(): s for s in ITEM_SLOTS}
        item_slots = []
        for s in (slots or list(ITEM_SLOTS)):
            name = slot_names.get(str(s).strip().lower())
            if not name:
                raise ValueError(f"slot {s} is not one of {', '.join(ITEM_SLOTS)}")
            item_slots.append(name)
        keys = objective.keys(fields or common.HEADLINE)
        if keep_requirements or protect_defences:
            keys = list(dict.fromkeys(keys + _AUTO_LIMIT_STATS))
        return SimpleNamespace(objective=objective, parts=wanted_parts, slots=item_slots, keys=keys,
                               types=[known[w] for w in wanted_types])

    def search(bridge: Any, started: float) -> SimpleNamespace:
        asked = prepare()
        objective, wanted_parts, item_slots, keys = asked.objective, asked.parts, asked.slots, asked.keys
        chosen_slots = [s for s in item_slots if s in BUILD_SLOTS]
        excluded = {str(name).strip().lower() for name in exclude or [] if str(name).strip()}
        notes: List[str] = []
        xml = work.read(bridge)

        def open_live(source: str) -> common.WhatIf:
            session = common.WhatIf(source, fields=keys, bridge=bridge)
            session.full_dps = objective.full_dps
            return session

        with engine.Sessions(bridge, open_live, fields=keys, full_dps=objective.full_dps) as sessions:
            open_session = sessions.open
            original_build = Build.loads(xml)
            level = original_build.meta.level
            chosen = list(original_build.tree.attribute_choices().values())
            default_attribute = (max(("Strength", "Dexterity", "Intelligence"), key=chosen.count)
                                 if chosen else "Strength")

            supports: List[Dict[str, Any]] = []
            if "gems" in wanted_parts:
                reply = bridge.request("look_gems", support=True, limit=5000, rank=True)
                for gem in reply.get("gems", []):
                    if str(gem["name"]).lower() in excluded:
                        continue
                    try:
                        supports.append({"name": gem["name"], "gem_id": resolve_gem(bridge, gem["name"])["gem_id"],
                                         "families": gem.get("families") or []})
                    except (PoB2Error, KeyError, ValueError):
                        continue
                supports = list({s["gem_id"]: s for s in supports}.values())
            uniques: Dict[str, List[Dict[str, Any]]] = {}
            if "uniques" in wanted_parts:
                by_type: Dict[str, List[Dict[str, Any]]] = {}
                for slot in chosen_slots:
                    kind = BUILD_SLOTS[slot]
                    if kind not in by_type:
                        found = bridge.request("look_uniques", slot=kind, full=True, in_mods=False,
                                               limit=5000, rank=True).get("uniques", [])
                        by_type[kind] = [u for u in found if u.get("type") == kind and u.get("text")
                                         and (u.get("level") or 0) <= level
                                         and str(u.get("name")).lower() not in excluded]
                    equipped = original_build.items.get_item(slot)
                    title = pob_item_title(common._item_text(equipped.raw_text)) if equipped is not None else ""
                    uniques[slot] = [{"name": u["name"], "text": u["text"]} for u in by_type[kind]
                                     if not title.startswith(str(u["name"]))]
            anoints: List[Dict[str, Any]] = []
            if "anoints" in wanted_parts:
                info = bridge.request("look_anoints", slot="Amulet")
                item = info.get("item")
                if not item or not item.get("anointable"):
                    notes.append("anoints skipped: there is no amulet that can be anointed")
                elif not info.get("has_list"):
                    notes.append(f"anoints skipped: PoB has no anoint list for passive tree {info.get('tree')}")
                else:
                    anoints = [{"id": c["id"], "name": c["name"]} for c in info.get("candidates") or []]
            spares: List[Dict[str, Any]] = []
            if "spares" in wanted_parts:
                found = bridge.request("look_spares", slots=item_slots, level=level)
                spares = [s for s in found.get("spares") or []
                          if str(s.get("name")).split(",")[0].lower() not in excluded]
                if found.get("too_high"):
                    notes.append("stored items above the character's level were skipped: "
                                 + ", ".join(f"{s['name']} (level {s['level']})" for s in found["too_high"][:8]))
            crafts: Dict[str, List[Dict[str, Any]]] = {}
            craft_info: Dict[str, Dict[str, Any]] = {}
            if "crafts" in wanted_parts:
                skipped: Dict[str, List[str]] = {}
                for slot in item_slots:
                    info = bridge.request("look_crafts", slot=slot, level=level, roll=craft_roll)
                    if info.get("crafts"):
                        crafts[slot] = info["crafts"]
                        craft_info[slot] = info
                    elif info.get("skipped") and "there is no item" not in info["skipped"]:
                        skipped.setdefault(info["skipped"], []).append(slot)
                for reason, where in skipped.items():
                    notes.append(f"no crafts on {', '.join(where)}: {reason}")
            catalog = build_opt.Catalog(supports, uniques, anoints, spares=spares, crafts=crafts)

            tree_settings = tree_opt.Settings(objective, 0, respec, max_path_cost,
                                              asked.types, require=list(require or []),
                                              avoid=list(avoid or []), keep=list(keep or []),
                                              default_attribute=default_attribute)

            runs: List[build_opt.Run] = []
            wi = open_session(xml)
            try:
                base = dict(wi.base)
                offset, spirit = rankings_tools._game_spirit(base, spirit_free, getattr(wi, "groups", None))
                objective.limits += _auto_limits(base, keep_requirements, protect_defences, offset)
                objective.check(base)
                checker = legality.Checker(getattr(wi, "flags", None), keep_requirements)
                tree = tree_opt.resolve(wi, tree_settings)
                pts = tree.get("points") or wi.points or {}
                unspent, assumed = tree_opt.point_budget(pts, quest_points)
                tree_settings.budget = unspent if points is None else int(points)
                tree_settings.weapon_points_missing = _missing_weapon_points(pts, quest_points)
                weapon_points = _weapon_set_points(pts, tree_settings.weapon_points_missing)
                free = tree_opt.free_weapon_points(pts, tree_settings.weapon_points_missing)
                original = [int(a["id"]) for a in tree.get("allocated") or []]
                names = {int(a["id"]): a.get("name") for a in tree.get("allocated") or []}
                use_passives = "passives" in wanted_parts and bool(tree_settings.budget or respec or require
                                                                          or free)
                if "passives" in wanted_parts and not use_passives:
                    notes.append("passives left alone: the build has no unspent points (give points or respec). "
                                 f"Counted: {assumed}")
                settings = build_opt.Settings(objective, tree_settings, passives=use_passives,
                                              gem_groups=groups, gems="gems" in wanted_parts,
                                              deadline=started + max_seconds, checker=checker)
                if not (use_passives or supports or catalog.uniques or anoints or spares or crafts):
                    raise ValueError("nothing to try: " + "; ".join(notes or ["no parts chosen"]))
                now = time.monotonic()
                settings.measure_until = now + max(0.0, started + max_seconds - now) * MEASURE_SHARE
                catalog.prepare(wi, objective, base, settings)
                if candidates > 1:  # the first run gets the larger share; later ones split the rest
                    now = time.monotonic()
                    settings.deadline = now + (started + max_seconds - now) * (0.6 if candidates == 2 else 0.5)
                first = build_opt.Run(wi, settings, base, catalog, open_session).run()
                wi = first.wi
                runs.append(first)
            finally:
                wi.close()
            while len(runs) < candidates and time.monotonic() < started + max_seconds:
                banned = build_opt.banned_after(runs)
                if banned is None:
                    break
                left = started + max_seconds - time.monotonic()
                settings.deadline = time.monotonic() + left / (candidates - len(runs))
                wi = open_session(xml)
                try:
                    current = build_opt.Run(wi, settings, base, catalog, open_session).run(banned)
                    wi = current.wi
                finally:
                    wi.close()
                runs.append(current)
            searched = round(time.monotonic() - started, 1)
            searched_with = sessions.summary()
        return SimpleNamespace(objective=objective, parts=wanted_parts, keys=keys, xml=xml, base=base, spirit=spirit,
                               checker=checker, budget=tree_settings.budget, unspent=unspent, assumed=assumed,
                               weapon_points=weapon_points, points=pts, level=level, original=original, names=names,
                               runs=runs, searched=searched, searched_with=searched_with, notes=notes, catalog=catalog,
                               craft_info=craft_info, build=original_build)

    def run() -> Dict[str, Any]:
        with common.Bridge(timeout=180.0) as bridge:
            done = work.search(bridge, search)
            objective, keys, xml, checker = done.objective, done.keys, done.xml, done.checker
            runs, names, catalog, craft_info = done.runs, done.names, done.catalog, done.craft_info
            full_base = common._pick(calculate(xml, groups=False, bridge=bridge).output, keys)
            remarks: Dict[str, List[str]] = {}
            checked = build_opt.verify_runs(runs, done.original, objective, full_base,
                                            _full_check(xml, keys, bridge, checker, remarks))
        for found in runs:
            for step in found.steps:
                if step.get("part") == "passive":
                    names.setdefault(step["node"], step.get("name"))
                    for n, name in zip(step["deallocate"], step.get("deallocate_names") or []):
                        names.setdefault(n, name)
        results = []
        for entry in checked:
            if entry["breaks"] or entry["problems"] or entry["score"] <= build_opt.EPS:
                continue
            stats, change = entry["stats"], entry["change"]
            row: Dict[str, Any] = {"rank": len(results) + 1, "points": change["points"],
                                   "changes": change["changes"]}
            if objective.weighted:
                row["score"] = round(entry["score"], 4)
                row["fast_score"] = _fast_total(entry)
            else:
                gain = stats.get(metric, 0) - full_base.get(metric, 0)
                row["gain"] = gain
                row["fast_gain"] = _fast_total(entry)
                row["gain_percent"] = rankings_tools._percent(gain, full_base.get(metric, 0))
            if objective.limits:
                row["meets_limits"] = True
            row["change"] = {k: {"before": full_base[k], "after": v, "change": v - full_base[k]}
                             for k, v in stats.items() if k in full_base and not evaluate_tools._same(v, full_base[k])}
            row["stats"] = stats
            notices = remarks.get(json.dumps(change["changes"], sort_keys=True))
            if notices:
                row["pob_notices"] = notices
            row["steps"] = [_build_step(s) for s in entry["steps"]]
            for step in row["steps"]:
                if step["part"] == "craft" and not craft_info.get(step["slot"], {}).get("affixes_known", True):
                    step["check_open_affix"] = (f"PoB does not know which mods on this item are prefixes or "
                                                f"suffixes: check it has an open "
                                                    f"{str(step.get('affix') or 'affix').lower()}")
            if entry["run"].banned:
                row["without"] = [_left_out(w) for w in sorted(entry["run"].banned, key=str)]
            if change["deallocate"]:
                row["taken_back"] = _node_names(change["deallocate"], names)
            if entry["dropped_steps"]:
                row["dropped_steps"] = entry["dropped_steps"]
                row["note"] = (f"PoB's full calculation found the whole build worse or not allowed, so its last "
                               f"{entry['dropped_steps']} step(s) were dropped")
            results.append(row)
            if len(results) >= candidates:
                break
        answer: Dict[str, Any] = rankings_tools._head(metric, objective, {
            "base": full_base, **({"objective": objective.summary(done.base)} if objective.active else {})})
        answer.update({
            "base": full_base,
            "parts": done.parts,
            "measured": {**catalog.measured, "trials": catalog.trials + sum(r.trials for r in runs)},
            "points": {"available": done.budget, "unspent_now": done.unspent, "respec": respec, "assumed": done.assumed,
                       **_point_numbers(done.points, quest_points, done.level), **done.weapon_points},
            **({"craft_roll": next(iter(craft_info.values())).get("roll")} if craft_info else {}),
            "searched_seconds": done.searched, **done.searched_with,
            "results": results,
        })
        if done.notes:
            answer["notes"] = done.notes
        answer.update(_stopped(max_seconds, runs, catalog.not_measured))
        if not results:
            answer["note"] = _no_result(checked, "stopped_early" in answer, "change", "builds")
        answer.update(done.spirit)
        uncounted = diagnostics.gem_notes([s["name"] for s in catalog.supports], done.build)
        if uncounted:
            answer["not_counted_by_pob"] = uncounted
        _add_flags(answer, checker, runs, checked, objective.endless)
        disagreeing = ingame.disagreements()
        if disagreeing:
            answer["ingame_disagrees"] = disagreeing
        return answer

    refused = common._safe(prepare)  # before PoB is asked for anything
    if isinstance(refused, dict):
        return refused
    return _finish(common._safe(run, expected_build=expected_build, build=build), work, apply, build)


LEVELING_SECONDS = 180


def _named(ids: List[int], names: Dict[int, str]) -> List[Dict[str, Any]]:
    return [{"id": n, "name": names.get(n, "")} for n in ids]


def _leveling_sets(item_sets: Optional[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """leveling_plan's item_sets with the levels as numbers and the sets found in the open build."""
    if not item_sets:
        return {}
    if not isinstance(item_sets, dict):
        raise ValueError('item_sets is {"from level": item set}, e.g. {"1": "Leveling"}')
    known = common._request("set_list")["items"]
    out: Dict[int, Dict[str, Any]] = {}
    for start, which in item_sets.items():
        if not str(start).strip().isdigit() or not 1 <= int(start) <= 100:
            raise ValueError(f"item_sets: {start!r} is not a character level from 1 to 100")
        out[int(start)] = sets_tools._pick_set(known, which, "items")
    return out


@mcp.tool()
def leveling_plan(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                  checkpoints: Optional[List[int]] = None, gems: bool = True, items: bool = True,
                  fields: Optional[List[str]] = None, max_seconds: int = LEVELING_SECONDS,
                  item_sets: Optional[Dict[str, Any]] = None,
                  trials: Optional[List[int]] = None, expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """A leveling plan for a build (default: the open one): the order to take its passives in, the character
    level PoB says each step needs, and PoB's numbers at earlier levels. Works on hidden
    copies; the open build is not changed.

    The order: the finished tree is taken apart in a hidden copy, each time removing the
    branch (an end passive and the travel passives only it needs) that loses least per
    point by `metric` (or weighted `goals`, as evaluate_many), measured with PoB's fast
    calculator. Read backwards, that is the order to allocate: the branch worth most per
    point first, each from the tree outwards, so every step keeps the tree connected.
    Each checkpoint has its own order, measured at its level with the gems and gear the
    character can use there; each checkpoint's tree is part of the next one's, so nothing
    is refunded. Where that gear does no damage (the weapon needs a higher level) the
    checkpoint is measured with the build's items, or its own gem levels too, and
    `ordered_with` says so. Class start, weapon-set and quest reward passives are not
    ordered; they stay as in the build, and so do ascendancy passives without `trials`.

    The levels: `required_level` is PoB's own "Required Level" (its top bar: quest points
    per act and extra points included) for the tree up to and including that step.

    checkpoints: character levels to show (default 10, 20, ... 90; those below the build's
      level are used, plus the build's level). Each is PoB's full calculation of a fresh
      copy at that level, with the passives not reached by then taken out, and:
    gems: true (default) puts each gem at the highest of its levels (up to the build's
      own) whose requirement the character meets, and switches off a gem whose level 1
      needs more. items: true (default) takes off items that need a higher level (with no
      weapon a weapon skill shows no damage); false keeps the build's gear.
    fields: stats per checkpoint (default the get_stats headline list).
    max_seconds: time for ordering the passives (30 to 600).
    item_sets: leveling gear, as {"from level": item set of the build}, e.g. {"1": "Act 1",
      "33": "Act 4", "65": "Endgame"} (name or id from list_sets). A checkpoint wears the
      set with the highest level it has reached, for its order and its numbers; before the
      first one it wears the build's active set, as the build's own level always does.
    trials: the character level at which each ascendancy trial is done, in order (two points
      each), e.g. [24, 40, 62, 78]. PoB has no levels for them: ask the user, or say which you
      assumed. A checkpoint then has only the ascendancy points earned by its level, and
      `ascendancy_order` says which passives to take after each trial.

    Returns `order` (each step: passives, required_level, points_used, what that branch was
    worth per point when it was measured, and measured_at, the checkpoint level that was
    at), `checkpoints` (level, steps and passives by then, the passives new since the last
    checkpoint, PoB's stats, gems lowered or switched off, items taken off, ordered_with),
    `gems` (the level each gem can first be used at, and the level its build level needs)
    and `items` (each item's level requirement).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    from .. import level_plan

    work = _Work(expected_build)

    def prepare() -> Objective:
        if not 30 <= max_seconds <= 600:
            raise ValueError("max_seconds is 30 to 600")
        return Objective.parse(metric, goals, None)

    def run() -> Dict[str, Any]:
        objective = prepare()
        keys = objective.keys(fields or common.HEADLINE)
        deadline = work.clock() + max_seconds
        worn = _leveling_sets(item_sets)
        xml = common._open_xml()
        with common.WhatIf(xml, fields=keys, timeout=180) as own:
            objective.check(own.base)
            trials_at = level_plan.trial_levels(trials, int(own.points.get("ascendancy_max") or 8))
            tree = own.links()
            names = {n["id"]: n["name"] for n in tree["nodes"]}
            if all(n["fixed"] for n in tree["nodes"]):
                raise ValueError("the build has no passives to order")
            build_level = int(tree.get("level") or 1)
            levels = level_plan.checkpoint_levels(checkpoints, build_level)

            def open_session(leveled: str) -> Any:
                wi = common.WhatIf(leveled, fields=keys, bridge=own.bridge)
                wi.full_dps = objective.full_dps
                return wi

            def check(**params: Any) -> Dict[str, Any]:
                return own.bridge.request("lvl_check", fields=keys, timeout=120, **params)

            wearing: Dict[int, str] = {}

            def gear(level: int) -> str:
                chosen = level_plan.gear_for(worn, level)
                if chosen is None or chosen.get("active"):
                    return xml
                if chosen["id"] not in wearing:
                    wearing[chosen["id"]] = own.bridge.request("set_variant", xml=xml, items=chosen["id"],
                                                               timeout=60)["xml"]
                return wearing[chosen["id"]]

            plan = level_plan.make(xml, tree, levels, objective, open_session, check, gems, items, deadline, gear,
                                   trials_at)
        gain = "gain_per_point" if not objective.weighted else "score_per_point"
        order = [{"step": i, "passives": _named(unit["nodes"], names), "required_level": unit["required_level"],
                  "points_used": unit["points_used"], gain: round(unit["per_point"], 4) + 0.0,
                  "measured_at": unit["measured_at"]} for i, unit in enumerate(plan["order"], 1)]
        ascendancy = [{"trial": unit["trial"], "trial_level": unit["trial_level"],
                       "passives": _named(unit["nodes"], names), "ascendancy_points": unit["ascendancy_points"],
                       gain: round(unit["per_point"], 4) + 0.0, "measured_at": unit["measured_at"]}
                      for unit in plan["ascendancy"]]
        rows = []
        taken = ascended = 0
        for point in plan["checkpoints"]:
            done = point["check"]
            row = {"level": point["level"], "steps": point["steps"], "points_used": done.get("points_used"),
                   "new_passives": [p for step in order[taken:point["steps"]] for p in step["passives"]],
                   "stats": common._pick(done.get("stats") or {}, keys),
                   "gems_lowered": done.get("gems_lowered") or [],
                   "gems_off": done.get("gems_off") or [],
                   "items_off": done.get("items_off") or []}
            chosen = level_plan.gear_for(worn, point["level"]) if point["level"] < build_level else None
            if ascendancy:
                row["new_ascendancy"] = [p for unit in ascendancy[ascended:point["ascended"]] for p in unit["passives"]]
                ascended = point["ascended"]
            if chosen:
                row["item_set"] = chosen["name"]
            if point.get("ordered_with"):
                row["ordered_with"] = point["ordered_with"]
            if any(str(i.get("slot")) in ("Weapon 1", "Weapon 2") for i in row["items_off"]):
                row["note"] = ("the weapon needs a higher level, so it is off here and a "
                               "weapon skill shows little or no damage; items=false "
                               "keeps the gear, item_sets gives leveling gear")
            rows.append(row)
            taken = point["steps"]
        anchored = plan["anchored"]
        moved = {p["id"] for unit in ascendancy for p in unit["passives"]}
        kept = _named([n["id"] for n in tree["nodes"] if n["fixed"] and n["id"] not in moved], names)
        notes = ["Each step is measured at the checkpoint level in measured_at, with the gear and gems in that "
                 "checkpoint's ordered_with; gains measured at different levels cannot be compared.",
                 f"Class start, {'' if trials_at else 'ascendancy, '}weapon-set and quest reward passives stay as in "
                 "the build at every checkpoint (PoB does not say which act gives each quest reward).",
                 "Gem levels follow PoB's level requirements; how the game hands out gems is not modelled."]
        if anchored:
            notes.append("Some passives are needed by passives that stay (e.g. the path to a weapon-set passive); "
                         "they are taken first, before step 1: " + ", ".join(names.get(n, str(n)) for n in anchored))
        early = [str(row["level"]) for row in rows if row["level"] < min(plan["start_level"] or 1, build_level)]
        if early:
            notes.append(f"The passives that stay already need level {plan['start_level']} (PoB's Required Level), so "
                         f"the checkpoint(s) at level {', '.join(early)} show more passives than the character has.")
        if trials_at:
            notes.append("The trial levels are the ones given; PoB has none. The checkpoint at the build's own level "
                         "has all of the build's ascendancy passives.")
        else:
            notes.append("Pass trials, the character level of each ascendancy trial, to plan the ascendancy too.")
        if plan["ascendancy_left"]:
            notes.append("Some ascendancy passives could not be taken out without another passive that stays, so they "
                         "are in every checkpoint: "
                         + ", ".join(names.get(n, str(n)) for n in plan["ascendancy_left"]))
        if any(unit["trial_level"] is None for unit in ascendancy):
            notes.append("The build has more ascendancy points than the trials listed give; the rest are only in the "
                         "checkpoint at the build's own level.")
        if items:
            notes.append("Items that need a higher level are taken off at each checkpoint; pass items=false to keep "
                         "the build's gear, or item_sets with leveling gear.")
        return {"source": "Path of Building", **objective.summary(own.base),
                "build_level": build_level, "start_required_level": plan["start_level"],
                "kept": kept, "taken_first": _named(anchored, names), "order": order,
                **({"ascendancy_order": ascendancy} if trials_at else {}), "checkpoints": rows,
                "gems": tree.get("gems") or [], "items": tree.get("items") or [], "trials": plan["trials"],
                "notes": notes}

    refused = common._safe(prepare)  # before PoB is asked for anything
    return refused if isinstance(refused, dict) else common._safe(run, expected_build=expected_build, build=build)


def _any_build_xml(ref: str, expected_build: str = "") -> str:
    """XML of "open" (which must be `expected_build` when given), a build in PoB's build
    folder, or a build code or link."""
    text = (ref or "").strip()
    if not text:
        raise ValueError("give a build: \"open\", a path in PoB's build folder, or a build code or link")
    if text == "open":
        return common._open_xml(expected_build)
    if text.lower().startswith(("http://", "https://")) or (len(text) > 200 and " " not in text):
        return common._request("code_decode", code=build_tools._code_from(text))["xml"]
    return common._library_file(text)


@mcp.tool()
def party_export(build: str = "open", expected_build: str = "") -> Dict[str, Any]:
    """What a build gives its party, as PoB exports a support character ("Export Support"
    in the Import/Export tab): its auras with their effect, curses and marks, warcries,
    link skills, conditions and modifiers it puts on the enemy, and the stats party
    members see. Nothing is changed.

    build: "open" (default), a path in PoB's build folder, or a build code or link.
    expected_build: with "open", the name or path of the build that must be open; refuses
    if another one is.
    Returns `buffs` (kind, name, effect_percent: PoB's effect multiplier as a percent),
    `curse_limit` and `sections`, the text PoB writes for each part, which party_apply
    puts into another build's Party tab.
    """
    def run() -> Dict[str, Any]:
        xml = _any_build_xml(build, expected_build)
        reply = common._request("party_export", timeout=60, xml=xml)
        return {"source": "Path of Building", "build": build, "buffs": reply.get("buffs") or [],
                "curse_limit": reply.get("curse_limit"), "sections": reply.get("sections") or [],
                **diagnostics.notes(xml, party=True)}
    if (build or "").strip() == "open":
        return common._safe(run, expected_build=expected_build, build="")
    # the hidden PoB gets this build with the request, whatever it holds; but to start it needs an open one
    ready = common._safe(lambda: bool(common.live_request("info").get("open")))
    return common._safe(run, build="" if ready is True else None)


def _party_curses(xml: str, sections: List[Dict[str, str]]) -> Dict[str, Any]:
    """The curses PoB puts on the enemy with this party, and those the support gives that it
    leaves out; empty when PoB cannot say."""
    from . import party as party_tools

    try:
        with common.Bridge(timeout=60.0) as bridge, common.WhatIf(xml, fields=["CombinedDPS"], bridge=bridge) as wi:
            result = party_tools._Pair(bridge, wi, ["CombinedDPS"]).carry(sections)
    except Exception as exc:  # noqa: BLE001 - the numbers stand without it
        return {"curses_unknown": f"PoB could not say which curses count: {exc}"}
    out: Dict[str, Any] = {"curses": result["curses"], "enemy_curse_limit": result["curse_limit"]}
    unused = party_tools._unused_curses(sections, result)
    if unused:
        out["curses_not_used"] = unused
        out["curse_note"] = ("PoB leaves out some curses the support gives: it allows as many as the build's own curse "
                             "limit, its own curses first, and picks among the support's in no fixed order, so the "
                             "numbers can change between calls. rank_party measures each choice.")
    return out


@mcp.tool()
def party_apply(support: str = "", apply: bool = False, clear: bool = False,
                fields: Optional[List[str]] = None, expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Put a support build into a build's (default: the open one's) Party tab and show what it changes, with
    PoB's numbers before and after (its full calculation, Party tab effects included).

    support: the support build: a path in PoB's build folder, or a build code or link.
    What it gives is read as party_export does and replaces whatever the Party tab
    imported before (like PoB's Party tab import with "All" and Append off).
    clear: true empties the Party tab instead (support is then not needed).
    apply: false (default) only measures, on a hidden copy. true puts it into the open
    build in PoB (not saved), with one undo_edit step; refused when the build was changed since it was
    measured. With `build` that build's file is changed instead: written at once, with a backup and an
    undo step (undo_edit with build); refused while it is open in PoB.
    fields: stats to show (default the get_stats headline list).
    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    The answer's `build` names the build that was measured, `curses` the curses that count on
    the enemy and `curses_not_used` those of the support PoB leaves out.
    """
    from .. import party

    work = _Work(expected_build, writes_file=bool(apply) and not _is_open(build))
    sections: List[Dict[str, str]] = []

    def check() -> None:
        if not clear and not support:
            raise ValueError("give support (a build path, code or link), or clear=true")

    def run() -> Dict[str, Any]:
        buffs: List[Any] = []
        support_notes: Dict[str, Any] = {}
        sections.clear()
        if not clear:
            if support.strip() == "open" and not _is_open(build):  # not the saved build this is about
                with common.LiveBridge() as screen:
                    support_xml = screen.read()
            else:
                support_xml = _any_build_xml(support)
            support_notes = diagnostics.notes(support_xml, party=True)
            reply = common._request("party_export", timeout=60, xml=support_xml)
            sections.extend(s for s in (reply.get("sections") or []) if s.get("name") in party.SECTIONS)
            buffs = reply.get("buffs") or []
        with common.Bridge() as bridge:
            original = work.read(bridge)
            name = bridge.open_name
        changed = Build.loads(original)
        change = party.set_imported(changed, sections)
        before = common._calc(original, fields)["stats"]
        after = common._calc(changed.to_xml(), fields)["stats"]
        out: Dict[str, Any] = {"source": "Path of Building", **({"build": name} if _is_open(build) else {}),
                               "support": None if clear else support,
                               "buffs": buffs, **change, "stats": common._delta(before, after, fields)}
        if any(s.get("name") == "Curse" and s.get("text") for s in sections):
            out.update(_party_curses(original, [{"name": s["name"], "text": s.get("text") or ""} for s in sections]))
        if support_notes:
            out["support_notes"] = support_notes
        out["applied"] = False
        return out

    def put() -> Dict[str, Any]:
        log: List[Any] = []

        def record(change: Dict[str, Any]) -> List[Any]:
            log.append({"party": change["party_after"], "support": None if clear else support})
            return log

        if not _is_open(build):
            def change_file(_session: Any, document: str) -> Any:
                work.check_file(document)
                saved = Build.loads(document)
                record(party.set_imported(saved, sections))
                return saved, {}, dict
            answer = changes_tools.edit_saved(build, log, change_file)
            return {"applied": True, **{k: answer[k] for k in ("saved", "path", "note", "backup", "undo") if k in answer}}
        common._guard()
        with LiveSession(expect=work.measured) as session:
            current = session.read_xml()
            if work.changed(current):
                return {"error": _CHANGED}
            live = Build.loads(current)
            change = party.set_imported(live, sections)
            info = session.info()
            try:
                session.push(live, save=False)
            except Exception:
                build_tools._rollback(session, current, info)
                raise
            step = undo.push(current, file=info.file, name=info.name,
                             changes=record(change))
        return {"applied": True, "undo": f"undo_edit restores the Party tab as it was (step {step})"}

    refused = common._safe(check)  # before PoB is asked for anything
    if refused:
        return refused
    out = common._safe(run, expected_build=expected_build, build=build)
    if apply and "error" not in out:
        out.update(common._safe(put))
    return out
