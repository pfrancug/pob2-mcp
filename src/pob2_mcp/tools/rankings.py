"""Ranking tools: passives, supports, anoints, runes, items and what the build already has."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import live_gems
from ..api import Build
from ..itemtext import pob_item_mods, pob_item_title, pob_item_without
from ..objective import Objective, endless_damage
from . import changes as changes_tools, common, evaluate as evaluate_tools
from .common import mcp


def _rank_rows(results: Dict[str, Any], metric: str, objective: Optional[Objective] = None) -> Dict[str, Any]:
    """Check the metric is one PoB reports for this build, and give each re-checked row
    its full `gain` next to the fast one (with goals, _evaluate gave it a `score`). A change
    for which PoB gives an infinite damage cannot be ranked by it, so its row is not `ok`."""
    ranked_by = list(objective.goals) if objective is not None and objective.weighted else [metric]
    for row in results["rows"]:
        endless = [s for s in ranked_by if endless_damage(s, (row.get("stats") or {}).get(s))]
        if row.get("ok") and endless:
            row.update(ok=False, error=f"PoB gives an infinite {', '.join(endless)} for this change")
    if objective is not None and objective.weighted:
        return results
    if metric not in results["base"]:
        raise ValueError(f"PoB has no stat {metric} for this build; try CombinedDPS, TotalEHP, Life or EnergyShield")
    for row in results["rows"]:
        verified = row.get("verified")
        if verified and "change" in verified:
            verified["gain"] = verified["change"].get(metric, {}).get("change", 0)
    return results


def _objective_value(objective: Objective, stats: Dict[str, Any], base: Dict[str, Any],
                     skip_broken: bool = True) -> Optional[float]:
    """A trial's ranking value for verification: the metric's change, or the goals' weighted
    score; None when it cannot be judged or (with skip_broken) breaks a limit."""
    if not objective.weighted and objective.metric not in base:
        return None
    if objective.weighted and any(s not in base for s in objective.goals):
        return None
    if skip_broken and objective.limits and objective.breaks(stats, base):
        return None
    value = objective.score(stats, base)
    return value if math.isfinite(value) else None


def _changed_score(objective: Objective):
    """Rank score for verification: the objective's value, only for trials that change something."""
    def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
        if not any(k in base and v != base[k] for k, v in stats.items()):
            return None
        return _objective_value(objective, stats, base)
    return score


def _row_value(row: Dict[str, Any], objective: Objective) -> float:
    """What a measured row is ranked by: the goals' `score`, or the metric's change."""
    if not row.get("ok"):
        return float("-inf")
    if objective.weighted:
        return row.get("score", float("-inf"))
    return _gain(row, objective.metric)


def _judged(entry: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    """Copy a row's goals score and limit check into an answer row."""
    for key in ("score", "meets_limits", "breaks"):
        if key in row:
            entry[key] = row[key]
    return entry


def _with_verified(entry: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    if "verified" in row:
        entry["verified"] = row["verified"]
    return entry


def _better_first(field: str):
    """Sort key, use with reverse=True: rows that keep the limits first, then by `field`."""
    return lambda r: (r.get("meets_limits", True), r.get(field, float("-inf")))


def _head(metric: str, objective: Objective, answer: Dict[str, Any]) -> Dict[str, Any]:
    """The answer's opening keys: the metric, or (with goals or limits) the objective."""
    out: Dict[str, Any] = {"source": "Path of Building"}
    if not objective.weighted:
        out["metric"] = metric
    if "objective" in answer:
        out["objective"] = answer["objective"]
    return out


def _verify_count(verify: int, limit: int) -> int:
    return min(verify, limit) if limit > 0 else verify


def _gain(row: Dict[str, Any], metric: str) -> float:
    return row.get("change", {}).get(metric, {}).get("change", 0) if row.get("ok") else float("-inf")


def _percent(change: float, base: float) -> Optional[float]:
    return round(change / abs(base) * 100, 2) if base else None


def _reachable(bridge: common.Bridge, kinds: List[str], max_path_cost: int) -> Tuple[List[Dict[str, Any]],
                                                                         List[List[Dict[str, Any]]]]:
    """Unallocated passives of the given types within `max_path_cost` points of the open
    build's tree, and each one's path (PoB's steps, the node itself last)."""
    candidates: List[Dict[str, Any]] = []
    for kind in dict.fromkeys(kinds):
        reply = bridge.request("look_passives", type=kind, unallocated=True, limit=5000, rank=True)
        candidates += [n for n in reply.get("passives", [])
                       if n.get("points_needed") and n["points_needed"] <= max_path_cost]
    candidates = list({n["id"]: n for n in candidates}.values())
    if not candidates:
        return [], []
    found = bridge.request("look_path", nodes=[str(n["id"]) for n in candidates]).get("paths", [])
    return candidates, [list(path.get("path") or []) for path in found]


@mcp.tool()
def rank_passives(metric: str = "CombinedDPS", max_path_cost: int = 3, types: Optional[List[str]] = None,
                  fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                  rank_by: str = "gain", limit: int = 15, verify: int = 5,
                  goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None, weapon_set: int = 0) -> Dict[str, Any]:
    """Which unallocated passives help most: every reachable one within `max_path_cost`
    points, measured on its own with its whole path, against the open build as it is now.

    weapon_set: 1-3 measures each passive taken into that weapon set (PoB's weapon-set
    points; it counts only while that weapon set is in use); rows then carry `weapon_set`
    for the allocate change.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", "EnergyShield", ...).
    types: any of Notable, Keystone, Normal (default Notable and Keystone).
    rank_by: "gain" (largest total change) or "per_point" (change per point spent).
    fields / config: as evaluate_many (other stats to report; options for the measurement only).
    Nothing is changed or saved. Each row has the node, its points, the path (ready for
    an `allocate` change), the metric's change, and every other reported stat that moved.
    A key stat can drop for a node with downsides; those rows show it as a negative change.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: rank by several stats and keep conditions, as evaluate_many (goals
    replace metric; rows get `score` and, per_point, `score_per_point`; rows that break a
    limit come last with `breaks`).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        if max_path_cost < 1:
            raise ValueError("max_path_cost must be at least 1")
        if rank_by not in ("gain", "per_point"):
            raise ValueError('rank_by is "gain" or "per_point"')
        set_number = changes_tools._weapon_set_number(weapon_set)
        wanted = [t.strip().lower() for t in (types or ["Notable", "Keystone"])]
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        with common.Bridge(timeout=60.0) as bridge:
            candidates, found = _reachable(bridge, [known[t] for t in wanted], max_path_cost)
        if not candidates:
            return {"source": "Path of Building", "metric": metric, "candidates": 0, "results": []}
        paths = [[step["id"] for step in path] for path in found]
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": n["name"], "allocate": p} for n, p in zip(candidates, paths) if p]
        if set_number:
            for trial in trials:
                trial["weapon_set"] = set_number

        def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            value = _objective_value(objective, stats, base)
            if value is None:
                return None
            return value / len(trials[i]["allocate"]) if rank_by == "per_point" else value
        results = evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                           score=score, max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                           objective=objective)
        answer = _rank_rows(results, metric, objective)
        base = answer["base"]
        by_name = {}
        for node, path in zip(candidates, paths):
            by_name.setdefault(node["name"], []).append((node, path))
        rows = []
        for row in answer["rows"]:
            node, path = by_name[row["name"]].pop(0)
            out: Dict[str, Any] = {"node": node["id"], "name": node["name"], "type": node["type"],
                                   "points": len(path), "stats": node.get("stats"),
                                   "allocate": path, "ok": row.get("ok", False)}
            if set_number:
                out["weapon_set"] = set_number
            if row.get("ok") and objective.weighted:
                out["score"] = row["score"]
                out["score_per_point"] = round(row["score"] / len(path), 4)
                out["changes"] = dict(row["change"])
            elif row.get("ok"):
                gain = _gain(row, metric)
                out["gain"] = gain
                out["gain_percent"] = _percent(gain, base[metric])
                out["per_point"] = gain / len(path)
                out["changes"] = {k: v for k, v in row["change"].items()}
            else:
                out["error"] = row.get("error")
            rows.append(_with_verified(_judged(out, row), row))
        field = {("gain", False): "gain", ("per_point", False): "per_point",
                 ("gain", True): "score", ("per_point", True): "score_per_point"}[rank_by, objective.weighted]
        rows.sort(key=_better_first(field), reverse=True)
        result = {**_head(metric, objective, answer), "rank_by": rank_by, "base": base,
                  "candidates": len(trials), "results": rows[:limit] if limit > 0 else rows}
        if "verification" in answer:
            result["verification"] = answer["verification"]
        return result
    return common._safe(run)


@mcp.tool()
def rank_supports(group: int, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, query: str = "", limit: int = 15,
                  verify: int = 5, goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which support gem helps most when added to a socket group (1-based, as get_build
    lists them): every support PoB knows is tried on its own, one past the group's last slot,
    against the open build as it is now. Supports that change nothing (they do not fit the
    skill) are left out. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows the supports
    by name or tag ("cold", "projectile"). fields / config: as evaluate_many.
    This ranks additions, not replacements: the group's slots are not freed (use
    evaluate_many with a `gems` change for a swap).
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        groups = live_gems.read_skill_groups(Build.loads(common._open_xml()))
        active = next((s for s in groups["skill_sets"] if s.get("active")), None)
        found = next((g for g in (active or {}).get("groups", []) if g["index"] == group), None)
        if found is None:
            raise ValueError(f"the open build has no socket group {group}")
        present = {g["name"].lower() for g in found["gems"]}
        with common.Bridge(timeout=60.0) as bridge:
            reply = bridge.request("look_gems", query=query, support=True, limit=5000, rank=True)
        supports = [g for g in reply.get("gems", []) if g["name"].lower() not in present]
        if not supports:
            return {"source": "Path of Building", "metric": metric, "group": group, "candidates": 0, "results": []}
        slot = found["gem_count"] + 1
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": g["name"], "gems": [{"group": group, "slot": slot, "gem": g["name"]}]} for g in supports]
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_changed_score(objective), max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        base = answer["base"]
        rows, failed = [], 0
        for row in answer["rows"]:
            if not row.get("ok"):
                failed += 1
                continue
            if not row["change"]:
                continue
            entry: Dict[str, Any] = {"support": row["name"]}
            if not objective.weighted:
                gain = _gain(row, metric)
                entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
            entry["changes"] = row["change"]
            rows.append(_with_verified(_judged(entry, row), row))
        rows.sort(key=_better_first("score" if objective.weighted else "gain"), reverse=True)
        out = {**_head(metric, objective, answer), "group": group, "base": base,
               "candidates": len(trials), "that_change_something": len(rows),
               "results": rows[:limit] if limit > 0 else rows}
        if failed:
            out["could_not_calculate"] = failed
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return common._safe(run)


@mcp.tool()
def rank_anoints(metric: str = "CombinedDPS", slot: str = "Amulet", query: str = "",
                 nodes: Optional[List[Any]] = None, fields: Optional[List[str]] = None,
                 config: Optional[Dict[str, Any]] = None, limit: int = 15, verify: int = 5,
                 goals: Optional[Dict[str, float]] = None,
                 limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which anoint helps most: the item in `slot` (default Amulet) is anointed with each
    candidate notable in turn, replacing its current anoint, and measured against the open
    build as it is now. Nothing is changed or saved.

    Candidates are the notables PoB's own Anoint button offers (those with an emotion
    recipe), minus allocated ones and the current anoint. When PoB has no anoint list for
    the build's tree version, every unallocated notable is a candidate and the answer says
    so (`anoint_list: false`): check in game that a pick can be anointed.
    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows candidates
    by name or stat text ("life", "cold"). nodes: measure only these notables (names or
    ids). fields / config: as evaluate_many. Anoints that change nothing are left out.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        with common.Bridge(timeout=60.0) as bridge:
            info = bridge.request("look_anoints", slot=slot, query=query)
            item = info.get("item")
            if not item:
                raise ValueError(f"there is no item in {slot}; an anoint needs one")
            if not item.get("anointable"):
                raise ValueError(f"{item.get('name') or 'the item in ' + slot} cannot be anointed")
            current = {str(a).lower() for a in (item.get("anoints") or [])}
            has_list = bool(info.get("has_list"))
            if nodes:
                notables = bridge.request("look_passives", type="Notable", limit=5000, rank=True).get("passives", [])
                index = {str(n["id"]): n for n in notables}
                index.update({str(n["name"]).lower(): n for n in notables if not n.get("ascendancy")})
                candidates = []
                for ref in nodes:
                    hit = index.get(str(ref).strip().lower())
                    if not hit:
                        raise ValueError(f"PoB's tree has no notable {ref}")
                    candidates.append(hit)
                candidates = list({n["id"]: n for n in candidates}.values())
            elif has_list:
                candidates = list(info.get("candidates") or [])
            else:
                found = bridge.request("look_passives", query=query, type="Notable", unallocated=True,
                                       ascendancy=False, limit=5000, rank=True)
                candidates = [n for n in found.get("passives", []) if str(n["name"]).lower() not in current]
        out: Dict[str, Any] = {"source": "Path of Building", "slot": slot,
                               "item": item.get("name"), "current_anoints": item.get("anoints") or [],
                               "tree": info.get("tree"), "anoint_list": has_list}
        if not has_list and not nodes:
            out["note"] = (f"PoB has no anoint list for passive tree {info.get('tree')} (its own Anoint button "
                           "offers none), so every unallocated notable was measured; check in game that a "
                           "pick can be anointed")
        if not candidates:
            return {"source": "Path of Building", "metric": metric, **out, "candidates": 0, "results": []}
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": n["name"], "anoint": {"node": n["id"], "slot": slot}} for n in candidates]
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_changed_score(objective), max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        out = {**_head(metric, objective, answer), **out}
        base = answer["base"]
        by_name = {n["name"]: n for n in candidates}
        rows, failed = [], []
        for row in answer["rows"]:
            if not row.get("ok"):
                failed.append({"name": row["name"], "error": row.get("error")})
                continue
            if not row["change"]:
                continue
            node = by_name[row["name"]]
            entry: Dict[str, Any] = {"node": node["id"], "name": node["name"], "stats": node.get("stats")}
            if not objective.weighted:
                gain = _gain(row, metric)
                entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
            entry["changes"] = row["change"]
            if node.get("recipe"):
                entry["recipe"] = node["recipe"]
            rows.append(_with_verified(_judged(entry, row), row))
        rows.sort(key=_better_first("score" if objective.weighted else "gain"), reverse=True)
        out.update(base=base, candidates=len(trials), that_change_something=len(rows),
                   results=rows[:limit] if limit > 0 else rows)
        if failed:
            out["could_not_calculate"] = failed[:10]
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return common._safe(run)


@mcp.tool()
def rank_runes(slot: str, metric: str = "CombinedDPS", socket: int = 0, query: str = "",
               fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None, limit: int = 15,
               verify: int = 5, goals: Optional[Dict[str, float]] = None,
               limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which rune, soul core or idol helps most in the item in `slot` (e.g. "Weapon 1",
    "Helmet"): each one PoB's own socket list offers for the item is put into one socket and
    measured against the open build as it is now. Nothing is changed or saved.

    socket: which socket to fill, 1-based (default 0: the first empty one, else the first
    whose rune can be taken out). `replaces` names what that socket holds now, so the gains
    are against keeping it. Runes above the character's level, or limited ones the build
    already wears as often as PoB allows, are listed apart.
    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows by name or mod
    text ("lightning", "soul core"). fields / config: as evaluate_many. Runes that change
    nothing are left out.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        level = Build.loads(common._open_xml()).meta.level
        with common.Bridge(timeout=60.0) as bridge:
            info = bridge.request("look_runes", slot=slot, socket=socket, level=level, query=query)
        runes = list(info.get("runes") or [])
        held = list(info.get("sockets") or [])
        number = info.get("socket")
        replaces = held[number - 1] if number and number <= len(held) else None
        out: Dict[str, Any] = {"source": "Path of Building", "slot": slot, "item": info.get("item"),
                               "sockets": held, "socket": number,
                               "replaces": None if replaces == "None" else replaces}
        for key in ("too_high", "at_limit"):
            if info.get(key):
                out[key] = info[key]
        if not runes:
            return {**out, "metric": metric, "candidates": 0, "results": []}
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": r["rune"], "item": {"slot": slot, "text": r["text"]}} for r in runes]
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_changed_score(objective), max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        out = {**_head(metric, objective, answer), **out}
        base = answer["base"]
        by_name = {r["rune"]: r for r in runes}
        rows, failed = [], []
        for row in answer["rows"]:
            if not row.get("ok"):
                failed.append({"rune": row["name"], "error": row.get("error")})
                continue
            if not row["change"]:
                continue
            rune = by_name[row["name"]]
            entry: Dict[str, Any] = {"rune": rune["rune"], "type": rune.get("type"), "mods": rune.get("mods")}
            if not objective.weighted:
                gain = _gain(row, metric)
                entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
            entry["changes"] = row["change"]
            for key in ("limit", "bound"):
                if rune.get(key):
                    entry[key] = rune[key]
            rows.append(_with_verified(_judged(entry, row), row))
        rows.sort(key=_better_first("score" if objective.weighted else "gain"), reverse=True)
        out.update(base=base, candidates=len(trials), that_change_something=len(rows),
                   results=rows[:limit] if limit > 0 else rows)
        if failed:
            out["could_not_calculate"] = failed[:10]
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return common._safe(run)


def _worth_rows(answer: Dict[str, Any], metric: str, describe: Callable[[int, Dict[str, Any]], Dict[str, Any]],
                objective: Optional[Objective] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Rows for the "what is it worth" tools: how much of `metric` the build loses without
    the thing (`worth`, positive when it helps; negative when removing it makes the build
    better), and the other stats that moved. Rows PoB could not calculate go to `failed`.
    With goals, `worth` is the weighted score lost; with limits, a thing whose removal
    breaks one is `needed_for_limits` (listing what breaks) and sorts first."""
    objective = objective or Objective.parse(metric)
    base = answer["base"]
    rows, failed = [], []
    for position, row in enumerate(answer["rows"]):
        entry = describe(position, row)
        if not row.get("ok"):
            failed.append({**entry, "error": row.get("error")})
            continue
        worth = -_row_value(row, objective) + 0.0  # no "-0.0"
        entry["worth"] = worth
        if not objective.weighted:
            entry["worth_percent"] = _percent(worth, base[metric])
        if row.get("breaks"):
            entry["needed_for_limits"] = True
            entry["removing_breaks"] = row["breaks"]
        entry["without"] = row["change"]
        if row.get("orphaned"):
            entry["also_removed"] = row["orphaned"]
        rows.append(_with_verified(entry, row))
    rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["worth"]), reverse=True)
    return rows, failed


def _worth_answer(answer: Dict[str, Any], metric: str, head: Dict[str, Any], rows: List[Dict[str, Any]],
                  failed: List[Dict[str, Any]], limit: int, objective: Optional[Objective] = None) -> Dict[str, Any]:
    out = {**_head(metric, objective or Objective.parse(metric), answer), **head, "base": answer["base"],
           "measured": len(answer["rows"]), "results": rows[:limit] if limit > 0 else rows}
    if failed:
        out["could_not_calculate"] = failed[:10]
    if "verification" in answer:
        out["verification"] = answer["verification"]
    return out


def _worth_score(objective: Objective):
    """Verification order for the worth tools: the biggest loss first (limits do not matter)."""
    def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
        value = _objective_value(objective, stats, base, skip_broken=False)
        return None if value is None else -value
    return score


def _fix_verified_worth(rows: List[Dict[str, Any]], metric: str, objective: Optional[Objective] = None) -> None:
    """A re-checked row also gets its worth from the full calculation, next to the fast one."""
    weighted = objective is not None and objective.weighted
    for row in rows:
        verified = row.get("verified")
        if verified and "change" in verified:
            if weighted:
                if "score" in verified:
                    verified["worth"] = -verified.pop("score")
            else:
                verified["worth"] = -verified["change"].get(metric, {}).get("change", 0)
            if "meets_limits" in verified:
                verified["needed_for_limits"] = not verified.pop("meets_limits")
                if "breaks" in verified:
                    verified["removing_breaks"] = verified.pop("breaks")


@mcp.tool()
def rank_items(metric: str = "CombinedDPS", slots: Optional[List[str]] = None,
               fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
               limit: int = 0, verify: int = 5, goals: Optional[Dict[str, float]] = None,
               limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What each equipped item is worth: the item in every slot (or in `slots`) is taken
    off on its own and PoB's numbers are compared with the build as it is now. `worth` is
    how much of `metric` the build loses without it (largest first; negative when the build
    is better off without the item), `worth_percent` the same against the current value, and
    `without` every reported stat that moves. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). slots: e.g. ["Helmet",
    "Ring 1"] (default: every slot that holds an item, jewels and flasks included).
    fields / config: as evaluate_many. verify: the biggest N are re-checked with PoB's full
    calculation (see evaluate_many). Use rank_item_mods for what each mod on one item is worth.
    goals: as evaluate_many; `worth` is then the weighted score lost without the item.
    limits: as evaluate_many; an item whose removal would break one is `needed_for_limits`
    (with `removing_breaks`) and comes first.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        build = Build.loads(common._open_xml())
        wanted = None
        if slots:
            wanted = {str(s).strip().lower(): str(s).strip() for s in slots}
        found = []
        for slot, item_id in build.items.slots().items():
            if item_id in ("0", "", None) or (wanted is not None and slot.lower() not in wanted):
                continue
            item = build.items.get_item(slot)
            if item is not None:
                found.append((slot, common._item_text(item.raw_text)))
        if wanted is not None:
            have = {slot.lower() for slot, _ in found}
            missing = [name for key, name in wanted.items() if key not in have]
            if missing:
                raise ValueError(f"no item in {', '.join(missing)}")
        if not found:
            return {"source": "Path of Building", "metric": metric, "measured": 0, "results": []}
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": slot, "remove_item": slot} for slot, _ in found]
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_worth_score(objective), objective=objective), metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            slot, raw = found[position]
            return {"slot": slot, "item": pob_item_title(raw) or None}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {}, rows, failed, limit, objective)
    return common._safe(run)


@mcp.tool()
def rank_item_mods(slot: str, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                   config: Optional[Dict[str, Any]] = None, verify: int = 5,
                   goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which mods on one item matter: each implicit and explicit line of the item in `slot`
    (e.g. "Helmet", "Ring 2") is left off on its own and PoB's numbers are compared with the
    build as it is now. `worth` is how much of `metric` the build loses without that line
    (largest first; a line that changes nothing shows 0, so expensive mods that do little
    stand out), `without` every reported stat that moves. Nothing is changed or saved.

    metric, fields, config, verify, goals and limits: as rank_items.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        item = Build.loads(common._open_xml()).items.get_item(slot)
        if item is None:
            raise ValueError(f"no item in {slot}")
        raw = common._item_text(item.raw_text)
        lines = pob_item_mods(raw)
        if not lines:
            raise ValueError(f"the item in {slot} has no modifiers to measure")
        keys = objective.keys(fields or common.HEADLINE)
        trials, kept = [], []
        for kind, index, text in lines:
            trials.append({"name": text, "item": {"slot": slot, "text": pob_item_without(raw, index)}})
            kept.append((kind, text))
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=verify, score=_worth_score(objective),
                                      objective=objective), metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            return {"mod": kept[position][1], "kind": kept[position][0]}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {"slot": slot, "item": pob_item_title(raw) or None}, rows, failed, 0,
                             objective)
    return common._safe(run)


@mcp.tool()
def rank_allocated(metric: str = "CombinedDPS", types: Optional[List[str]] = None,
                   fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                   limit: int = 20, verify: int = 5, goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What each allocated passive is worth, to find wasted points: every allocated
    passive (Notable, Keystone and Normal by default) is removed on its own, together with
    any passives that would lose their connection to the tree (`also_removed`), and PoB's
    numbers are compared with the build as it is now. `worth` is how much of `metric` the
    build loses without it, `without` every reported stat that moves. Results are sorted
    least valuable first, so the weakest points come first; a passive that is needed to
    reach others shows their loss too. Nothing is changed or saved.

    types: any of Notable, Keystone, Normal (default all three). metric, fields, config and
    verify: as rank_items (verify re-checks the least valuable N, the likely waste).
    goals: as rank_items. limits: a passive whose removal would break one (e.g. it holds
    your resistances at the cap) is `needed_for_limits` and goes last, so the passives
    first in the list are the ones you can take out without breaking anything.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        kinds = {known[t] for t in wanted}
        with common.Bridge(timeout=60.0) as bridge:
            reply = bridge.request("look_passives", limit=5000, rank=True)
        nodes = [n for n in reply.get("passives", []) if n.get("allocated") and n.get("type") in kinds]
        if not nodes:
            return {"source": "Path of Building", "metric": metric, "measured": 0, "results": []}
        keys = objective.keys(fields or common.HEADLINE)
        trials = [{"name": str(n["name"]), "deallocate": [n["id"]]} for n in nodes]

        def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            return _objective_value(objective, stats, base)
        results = evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                           score=score, max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                           objective=objective)
        answer = _rank_rows(results, metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            node = nodes[position]
            return {"node": node["id"], "name": node["name"], "type": node["type"], "stats": node.get("stats")}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["worth"]))
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {"order": "least valuable first"}, rows, failed, limit, objective)
    return common._safe(run)
