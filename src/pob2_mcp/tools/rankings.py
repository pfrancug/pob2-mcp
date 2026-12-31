"""Ranking tools: passives, supports, anoints, runes, items and what the build already has."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import diagnostics, live_gems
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


def _spirit_score(objective: Objective, freed: bool = False):
    """Rank score for verification: the objective's value per Spirit, only for trials that
    reserve some (freed: trials without a thing, by what its Spirit is worth)."""
    def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
        after, before = stats.get(SPIRIT), base.get(SPIRIT)
        if not isinstance(after, (int, float)) or not isinstance(before, (int, float)):
            return None
        spirit = after - before if freed else before - after
        value = _objective_value(objective, stats, base, skip_broken=not freed)
        if value is None or not math.isfinite(spirit) or spirit <= 1e-6:
            return None
        return (-value if freed else value) / spirit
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
    note = _metric_note(metric, objective, answer.get("base") or {})
    if note:
        out["metric_note"] = note
    return out


def _metric_note(metric: str, objective: Objective, base: Dict[str, Any]) -> str:
    """Why ranking by this stat can mislead, read from PoB's numbers for the build as it is."""
    stats = list(objective.goals) if objective.weighted else [metric]
    zero = [s for s in stats if base.get(s) == 0]
    if zero:
        note = f"PoB shows {', '.join(zero)} as 0 for this build now, so a change that does nothing here may still help."
        if any("DPS" in s or "Damage" in s for s in zero):
            note += (" If the main skill deals its damage through a minion, use MinionDPS; if another group deals it, "
                     "make that one the main group (edit_build main_group).")
        return note
    total, combined = base.get("TotalDPS"), base.get("CombinedDPS")
    if "CombinedDPS" in stats and total and combined is not None and combined < total * 0.999:
        return ("PoB shows damage per use for the main skill, so CombinedDPS is one use, not a second: a faster use "
                "rate does not show in it. TotalDPS is per second.")
    return ""


#: said for a build with Enduring Legacy: PoB's Spirit cost for its banners is low
_ENDURING_LEGACY = ("This build holds banners in Enduring Legacy. PoB charges less Spirit for them than the game "
                    "does (seen in game on one character: 36 Spirit per banner where PoB 0.28 counts 30), so PoB's "
                    "free Spirit is too high.")


def _has_legacy(groups: Any) -> bool:
    """Is Enduring Legacy on in one of these socket groups?"""
    return any(g.get("enabled", True) and any(gem.get("name") == "Enduring Legacy" and gem.get("enabled", True)
                                              for gem in g.get("gems") or []) for g in groups or [])


def _game_spirit(base: Dict[str, Any], spirit_free: Optional[float], groups: Any) -> Tuple[float, Dict[str, Any]]:
    """How much more free Spirit the game shows than PoB (negative: less), and what the answer
    says about it: both numbers, and a warning when PoB's is known to be off."""
    out: Dict[str, Any] = {}
    offset = 0.0
    if spirit_free is not None:
        if not isinstance(base.get(SPIRIT), (int, float)):
            raise ValueError("PoB reports no Spirit for this build, so spirit_free cannot be compared")
        offset = spirit_free - base[SPIRIT]
        out["spirit"] = {"in_game_free": spirit_free, "pob_free": base[SPIRIT],
                         "note": "whether Spirit is enough is judged by the game's number; what each change "
                                 "reserves is PoB's"}
    if _has_legacy(groups):
        out["spirit_warning"] = _ENDURING_LEGACY + ("" if spirit_free is not None else
                                                    " Give spirit_free, the free Spirit the game shows, to have "
                                                    "it judged by the game.")
    return offset, out


def _verify_count(verify: int, limit: int) -> int:
    return min(verify, limit) if limit > 0 else verify


def _gain(row: Dict[str, Any], metric: str) -> float:
    return row.get("change", {}).get(metric, {}).get("change", 0) if row.get("ok") else float("-inf")


def _percent(change: float, base: float) -> Optional[float]:
    return round(change / abs(base) * 100, 2) if base else None


#: PoB's free Spirit: what a skill or support reserves is what this falls by
SPIRIT = "SpiritUnreserved"


def _spirit_keys(objective: Objective, fields: Optional[List[str]]) -> List[str]:
    keys = objective.keys(fields or common.HEADLINE)
    return keys if SPIRIT in keys else keys + [SPIRIT]


def _spirit_taken(change: Dict[str, Any]) -> float:
    """How much less free Spirit PoB shows after a change (negative: more)."""
    moved = change.get(SPIRIT, {}).get("change", 0)
    return -moved if isinstance(moved, (int, float)) and abs(moved) > 1e-6 and math.isfinite(moved) else 0


def _per_spirit(entry: Dict[str, Any], field: str, change: Dict[str, Any], freed: bool = False) -> None:
    """Give a row that reserves Spirit its `spirit` and its `field` (gain, score or worth) per
    Spirit; freed: the row measures the build without the thing. Its re-check gets the same."""
    spirit = -_spirit_taken(change) if freed else _spirit_taken(change)
    if spirit > 0 and isinstance(entry.get(field), (int, float)):
        entry["spirit"] = spirit
        entry["per_spirit"] = round(entry[field] / spirit, 4)
    verified = entry.get("verified")
    if isinstance(verified, dict) and "change" in verified:
        _per_spirit(verified, field, verified["change"], freed)


def _reachable(bridge: common.LiveBridge, kinds: List[str], max_path_cost: int) -> Tuple[List[Dict[str, Any]],
                                                                         List[List[Dict[str, Any]]]]:
    """Unallocated passives of the given types within `max_path_cost` points of the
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
                  limits: Optional[List[Dict[str, Any]]] = None, weapon_set: int = 0,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which unallocated passives help most: every reachable one within `max_path_cost`
    points, measured on its own with its whole path, against the build as it is now.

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

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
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
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def rank_supports(group: int, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, query: str = "", limit: int = 15,
                  verify: int = 5, goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None, rank_by: str = "gain",
                  spirit_free: Optional[float] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which support gem helps most when added to a socket group (1-based, as get_build
    lists them): every support PoB knows is tried on its own, one past the group's last slot,
    against the build as it is now. Supports that change nothing (they do not fit the
    skill) are left out. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows the supports
    by name or tag ("cold", "projectile"). fields / config: as evaluate_many.
    This ranks additions, not replacements: the group's slots are not freed (use
    evaluate_many with a `gems` change for a swap).
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    A support that reserves Spirit has `spirit` (how much, by PoB) and `per_spirit` (the gain,
    or the score, per Spirit). rank_by="per_spirit" lists only those, best per Spirit first;
    rank_spirit does the same for whole skills. `fits` says whether there is enough free Spirit:
    PoB's, or spirit_free, the free Spirit the game shows, when it differs.
    `not_counted_by_pob` names supports whose effect PoB leaves out: their gain is not real.

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        if rank_by not in ("gain", "per_spirit"):
            raise ValueError('rank_by is "gain" or "per_spirit"')
        loaded = Build.loads(common._open_xml())
        groups = live_gems.read_skill_groups(loaded)
        active = next((s for s in groups["skill_sets"] if s.get("active")), None)
        found = next((g for g in (active or {}).get("groups", []) if g["index"] == group), None)
        if found is None:
            raise ValueError(f"the build has no socket group {group}")
        present = {g["name"].lower() for g in found["gems"]}
        with common.Bridge(timeout=60.0) as bridge:
            reply = bridge.request("look_gems", query=query, support=True, limit=5000, rank=True)
        supports = [g for g in reply.get("gems", []) if g["name"].lower() not in present]
        if not supports:
            return {"source": "Path of Building", "metric": metric, "group": group, "candidates": 0, "results": []}
        slot = found["gem_count"] + 1
        keys = _spirit_keys(objective, fields)
        by_spirit = rank_by == "per_spirit"
        trials = [{"name": g["name"], "gems": [{"group": group, "slot": slot, "gem": g["name"]}]} for g in supports]
        answer = _rank_rows(evaluate_tools._evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_spirit_score(objective) if by_spirit else _changed_score(objective),
                                      max_trials=evaluate_tools.MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        base = answer["base"]
        field = "score" if objective.weighted else "gain"
        offset, spirit = _game_spirit(base, spirit_free, (active or {}).get("groups"))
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
            _with_verified(_judged(entry, row), row)
            _per_spirit(entry, field, row["change"])
            if "spirit" in entry:
                entry["fits"] = row["change"][SPIRIT]["after"] + offset >= -1e-6
            if by_spirit and "per_spirit" not in entry:
                continue
            rows.append(entry)
        rows.sort(key=_better_first("per_spirit" if by_spirit else field), reverse=True)
        out = {**_head(metric, objective, answer), "group": group, "rank_by": rank_by, "base": base,
               "candidates": len(trials), "that_change_something": len(rows),
               "results": rows[:limit] if limit > 0 else rows}
        if by_spirit:
            out["that_reserve_spirit"] = out.pop("that_change_something")
        out.update(spirit)
        uncounted = diagnostics.gem_notes([g["name"] for g in supports], loaded)
        if uncounted:
            out["not_counted_by_pob"] = uncounted
        if failed:
            out["could_not_calculate"] = failed
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def rank_anoints(metric: str = "CombinedDPS", slot: str = "Amulet", query: str = "",
                 nodes: Optional[List[Any]] = None, fields: Optional[List[str]] = None,
                 config: Optional[Dict[str, Any]] = None, limit: int = 15, verify: int = 5,
                 goals: Optional[Dict[str, float]] = None,
                 limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which anoint helps most: the item in `slot` (default Amulet) is anointed with each
    candidate notable in turn, replacing its current anoint, and measured against the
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

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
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
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def rank_runes(slot: str, metric: str = "CombinedDPS", socket: int = 0, query: str = "",
               fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None, limit: int = 15,
               verify: int = 5, goals: Optional[Dict[str, float]] = None,
               limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which rune, soul core or idol helps most in the item in `slot` (e.g. "Weapon 1",
    "Helmet"): each one PoB's own socket list offers for the item is put into one socket and
    measured against the build as it is now. Nothing is changed or saved.

    socket: which socket to fill, 1-based (default 0: the first empty one, else the first
    whose rune can be taken out). `replaces` names what that socket holds now, so the gains
    are against keeping it. Runes above the character's level, or limited ones the build
    already wears as often as PoB allows, are listed apart.
    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows by name or mod
    text ("lightning", "soul core"). fields / config: as evaluate_many. Runes that change
    nothing are left out.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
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
    return common._safe(run, expected_build=expected_build, build=build)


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
               limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """What each equipped item is worth: the item in every slot (or in `slots`) is taken
    off on its own and PoB's numbers are compared with the build as it is now. `worth` is
    how much of `metric` the build loses without it (largest first; negative when the build
    is better off without the item), `worth_percent` the same against the current value, and
    `without` every reported stat that moves. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). slots: e.g. ["Helmet",
    "Ring 1", "Jewel 20785"] (default: every slot that holds an item, flasks and the jewels on
    the passive tree included).
    fields / config: as evaluate_many. verify: the biggest N are re-checked with PoB's full
    calculation (see evaluate_many). Use rank_item_mods for what each mod on one item is worth.
    goals: as evaluate_many; `worth` is then the weighted score lost without the item.
    limits: as evaluate_many; an item whose removal would break one is `needed_for_limits`
    (with `removing_breaks`) and comes first.

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        loaded = Build.loads(common._open_xml())
        wanted = None
        if slots:
            wanted = {str(s).strip().lower(): str(s).strip() for s in slots}
        found = []
        for slot in loaded.items.worn():
            if wanted is not None and slot.lower() not in wanted:
                continue
            item = loaded.items.get_item(slot)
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
    return common._safe(run, expected_build=expected_build, build=build)


#: lines at the end of an item's text that say what was done to it (Item.lua)
_ITEM_STATES = {"Corrupted", "Mirrored", "Sanctified"}


@mcp.tool()
def rank_item_mods(slot: str, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                   config: Optional[Dict[str, Any]] = None, verify: int = 5,
                   goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which mods on one item matter: each implicit and explicit line of the item in `slot`
    (e.g. "Helmet", "Ring 2") is left off on its own and PoB's numbers are compared with the
    build as it is now. `worth` is how much of `metric` the build loses without that line
    (largest first; a line that changes nothing shows 0, so expensive mods that do little
    stand out), `without` every reported stat that moves. Nothing is changed or saved.

    metric, fields, config, verify, goals and limits: as rank_items.

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        item = Build.loads(common._open_xml()).items.get_item(slot)
        if item is None:
            raise ValueError(f"no item in {slot}")
        raw = common._item_text(item.raw_text)
        # not modifiers: the item's state, and lines of another version or variant of a unique
        shown = {" ".join(line.split()) for line in diagnostics.shown_lines(raw)} - _ITEM_STATES
        lines = [line for line in pob_item_mods(raw) if " ".join(line[2].split()) in shown]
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
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def rank_allocated(metric: str = "CombinedDPS", types: Optional[List[str]] = None,
                   fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                   limit: int = 20, verify: int = 5, goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """What each allocated passive is worth, to find wasted points: every allocated
    passive (Notable, Keystone and Normal by default) is removed on its own, together with
    any passives that would lose their connection to the tree (`also_removed`), and PoB's
    numbers are compared with the build as it is now. `worth` is how much of `metric` the
    build loses without it, `without` every reported stat that moves. Results are sorted
    least valuable first, so the weakest points come first; a passive that is needed to
    reach others shows their loss too. Quest reward passives cost no point and are left out.
    A worth of 0 means PoB's reported stats do not move, not that the passive does nothing: what
    it gives allies, or an effect PoB does not count, does not show, and a passive in a weapon set
    (`weapon_set`) counts only while the main skill uses that set. Nothing is changed or saved.

    types: any of Notable, Keystone, Normal (default all three). metric, fields, config and
    verify: as rank_items (verify re-checks the least valuable N, the likely waste).
    goals: as rank_items. limits: a passive whose removal would break one (e.g. it holds
    your resistances at the cap) is `needed_for_limits` and goes last, so the passives
    first in the list are the ones you can take out without breaking anything.

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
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
        taken = [n for n in reply.get("passives", []) if n.get("allocated") and n.get("type") in kinds]
        # quest rewards cost no point, so they can not be a wasted one
        nodes = [n for n in taken if not (n.get("free") or n.get("quest_reward"))]
        head = {"order": "least valuable first"}
        if len(nodes) < len(taken):
            head["free_passives_left_out"] = f"{len(taken) - len(nodes)} (quest rewards: they cost no passive point)"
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
            row = {"node": node["id"], "name": node["name"], "type": node["type"], "stats": node.get("stats")}
            row.update({k: node[k] for k in ("weapon_set", "ascendancy") if node.get(k)})
            return row
        rows, failed = _worth_rows(answer, metric, describe, objective)
        rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["worth"]))
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, head, rows, failed, limit, objective)
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def rank_spirit(metric: str = "CombinedDPS", query: str = "", fields: Optional[List[str]] = None,
                config: Optional[Dict[str, Any]] = None, limit: int = 15, verify: int = 5,
                goals: Optional[Dict[str, float]] = None,
                limits: Optional[List[Dict[str, Any]]] = None,
                spirit_free: Optional[float] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """What the next Spirit is worth: how much each skill that reserves Spirit gives per Spirit.
    `in_build` has the build's skill groups that reserve Spirit, each taken out on its
    own (`worth` is what the build loses, as rank_items); `new` has the skills PoB knows that
    reserve Spirit and are not in the build, each added in a group of its own without supports,
    at the highest level the character can use. Both best per Spirit first, so the end of
    `in_build` against the top of `new` shows a swap. Nothing is changed or saved.

    Each row has `spirit` (what it reserves, by PoB) and `per_spirit` (gain, worth or score per
    Spirit); `new` rows also `fits` (false: more Spirit than is free, see `spirit_free`).
    spirit_free: the free Spirit the game shows, when it differs from PoB's; `fits` then goes by it.
    metric: a PoB stat. The numbers are the main skill's and the character's: a skill that only
    deals its own damage, or needs a choice first (a spectre, a socketed curse), shows no gain
    and is counted in `new_without_gain`; `not_counted_by_pob` names skills whose effect PoB leaves out. What a group gives a party is not counted either.
    query narrows the new skills by name or tag ("herald", "fire"). fields / config: as evaluate_many.
    limit and verify count for each of the two lists (verify: re-checked with PoB's full
    calculation). goals / limits: as evaluate_many (goals replace metric).

    goals={"mapping": 1} ranks for clearing maps (speed, area, projectiles, as PoB shows them).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        loaded = Build.loads(common._open_xml())
        skills = live_gems.read_skill_groups(loaded)
        groups = next((s for s in skills["skill_sets"] if s.get("active")), {}).get("groups", [])
        with common.Bridge(timeout=60.0) as bridge:
            known = bridge.request("look_gems", query="", support=False, limit=5000, rank=True).get("gems", [])
            if not any(g.get("reserves") for g in known):
                raise ValueError("rank_spirit needs a newer bridge than the one Path of Building is running: "
                                 "restart Path of Building (pob2-mcp restart) and try again")
            if query:
                known = bridge.request("look_gems", query=query, support=False, limit=5000, rank=True).get("gems", [])
        present = {gem["name"].lower() for g in groups for gem in g["gems"]}
        owned = [g for g in groups if g["enabled"] and g["gems"] and not g.get("source") and not g.get("main")]
        new = list(dict.fromkeys(g["name"] for g in known if g.get("reserves") and g["name"].lower() not in present))
        keys = _spirit_keys(objective, fields)
        out: Dict[str, Any] = {}
        offset = 0.0

        def measure(trials: List[Dict[str, Any]], freed: bool) -> Dict[str, Any]:
            return _rank_rows(evaluate_tools._evaluate(
                trials, keys, config, verify=_verify_count(verify, limit), score=_spirit_score(objective, freed),
                max_trials=evaluate_tools.MAX_RANK_TRIALS, objective=objective), metric, objective)

        def opening(answer: Dict[str, Any]) -> None:
            if not out:
                nonlocal offset
                offset, spirit = _game_spirit(answer["base"], spirit_free, groups)
                out.update(_head(metric, objective, answer), base=answer["base"], **spirit,
                           spirit_free=answer["base"].get(SPIRIT) if spirit_free is None else spirit_free)

        def finish(rows: List[Dict[str, Any]], answer: Dict[str, Any], name: str, failed: List[Any]) -> None:
            out[name] = rows[:limit] if limit > 0 else rows
            if failed:
                out[f"{name}_could_not_calculate"] = failed[:10]
            if "verification" in answer:
                out.setdefault("verification", {})[name] = answer["verification"]

        if owned:
            answer = measure([{"name": g["label"] or g["gems"][0]["name"], "gems": [
                {"group": g["index"], "slot": k, "gem": None} for k in range(len(g["gems"]), 0, -1)]}
                for g in owned], True)
            opening(answer)

            def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
                group = owned[position]
                return {"group": group["index"], "gems": [g["name"] for g in group["gems"]],
                        **({"label": group["label"]} if group["label"] else {})}
            rows, failed = _worth_rows(answer, metric, describe, objective)
            _fix_verified_worth(rows, metric, objective)
            for row in rows:
                _per_spirit(row, "worth", row["without"], freed=True)
            rows = [r for r in rows if "per_spirit" in r]
            rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["per_spirit"]), reverse=True)
            finish(rows, answer, "in_build", failed)
        if new:
            answer = measure([{"name": name, "new_groups": [[name]]} for name in new], False)
            opening(answer)
            field, base = "score" if objective.weighted else "gain", answer["base"]
            rows, failed, idle = [], [], 0
            for row in answer["rows"]:
                if not row.get("ok"):
                    failed.append({"skill": row["name"], "error": row.get("error")})
                    continue
                entry: Dict[str, Any] = {"skill": row["name"]}
                if not objective.weighted:
                    gain = _gain(row, metric)
                    entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
                entry["changes"] = row["change"]
                _with_verified(_judged(entry, row), row)
                _per_spirit(entry, field, row["change"])
                if "per_spirit" not in entry or not entry[field]:
                    idle += 1
                    continue
                entry["fits"] = row["change"][SPIRIT]["after"] + offset >= -1e-6
                rows.append(entry)
            rows.sort(key=_better_first("per_spirit"), reverse=True)
            finish(rows, answer, "new", failed)
            out["new_measured"], out["new_without_gain"] = len(new), idle
        if not out:
            return {"source": "Path of Building", "metric": metric, "in_build": [], "new": []}
        out.setdefault("in_build", [])
        out.setdefault("new", [])
        uncounted = diagnostics.gem_notes(new, loaded)
        if uncounted:
            out["not_counted_by_pob"] = uncounted
        return out
    return common._safe(run, expected_build=expected_build, build=build)


#: what stat_sensitivity tries: round amounts to compare stats by, not what an item can roll
SENSITIVITY_LINES = [
    "10% increased Damage", "10% increased Attack Damage", "10% increased Spell Damage",
    "10% increased Projectile Damage", "10% increased Melee Damage", "10% increased Area Damage",
    "10% increased Physical Damage", "10% increased Elemental Damage", "10% increased Fire Damage",
    "10% increased Cold Damage", "10% increased Lightning Damage", "10% increased Chaos Damage",
    "10% increased Damage over Time", "Minions deal 10% increased Damage",
    "Gain 10% of Damage as Extra Fire Damage", "Gain 10% of Damage as Extra Cold Damage",
    "Gain 10% of Damage as Extra Lightning Damage", "Gain 10% of Damage as Extra Chaos Damage",
    "10% increased Attack Speed", "10% increased Cast Speed", "10% increased Critical Hit Chance",
    "10% increased Critical Damage Bonus", "+100 to Accuracy Rating", "+1 to Level of all Skills",
    "Damage Penetrates 10% Fire Resistance", "Damage Penetrates 10% Cold Resistance",
    "Damage Penetrates 10% Lightning Resistance",
    "+100 to maximum Life", "10% increased maximum Life", "+100 to maximum Energy Shield",
    "10% increased maximum Energy Shield", "+100 to maximum Mana", "10% increased maximum Mana",
    "+100 to Armour", "10% increased Armour", "+100 to Evasion Rating", "10% increased Evasion Rating",
    "+10% to Block chance", "+10% to Fire Resistance", "+10% to Cold Resistance", "+10% to Lightning Resistance",
    "+10% to Chaos Resistance", "+1% to all maximum Elemental Resistances", "+1% to Maximum Chaos Resistance",
    "+10 to Strength", "+10 to Dexterity", "+10 to Intelligence",
]


@mcp.tool()
def stat_sensitivity(metrics: Optional[List[str]] = None, lines: Optional[List[str]] = None,
                     config: Optional[Dict[str, Any]] = None, limit: int = 10, verify: int = 5,
                     expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which stats help this build most: a fixed list of modifiers (damage, speed, crit, life,
    defences, resistances, attributes), each added on its own like a Custom Modifier, ranked by
    what PoB's numbers gain. Nothing is changed or saved.

    metrics: the PoB stats to rank by, one list each (default CombinedDPS and TotalEHP).
    lines: modifier lines to try instead of the list, e.g. ["+50 to Spirit"].
    Each row is for the amount in its line. The amounts are round numbers, not what an item can
    roll, so say the amount with the gain. `no_effect` names lines that move none of the metrics
    (a resistance at its cap, damage of another type); `not_read_by_pob` those PoB cannot read.
    config / verify: as evaluate_many. For how much of a stat is needed use solve_for.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        wanted = list(dict.fromkeys(metrics or ["CombinedDPS", "TotalEHP"]))
        tried = list(dict.fromkeys(line.strip() for line in lines or SENSITIVITY_LINES))

        # PoB's TotalDPS tells whether CombinedDPS is damage per use (_metric_note)
        keys = wanted + ["TotalDPS"] if "CombinedDPS" in wanted and "TotalDPS" not in wanted else wanted

        def moved(stats: Dict[str, Any], base: Dict[str, Any], metric: str) -> Optional[float]:
            now, was = stats.get(metric), base.get(metric)
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (now, was)):
                return None
            return now - was

        def score(_i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            found = [abs(change / base[m]) if base[m] else abs(change)
                     for m in wanted if (change := moved(stats, base, m))]
            return max(found, default=None)

        answer = evaluate_tools._evaluate([{"name": line, "mods": [line]} for line in tried], keys, config,
                                          verify=verify, score=score, full_dps="FullDPS" in wanted)
        base = answer["base"]
        unknown = [m for m in wanted if m not in base]
        if unknown:
            raise ValueError(f"PoB has no stat {', '.join(unknown)} for this build; try CombinedDPS, TotalEHP, Life "
                             "or EnergyShield")
        good = [row for row in answer["rows"] if row.get("ok")]
        ranked: Dict[str, Any] = {}
        for metric in wanted:
            rows = []
            for row in good:
                gain = moved(row["stats"], base, metric)
                if not gain:
                    continue
                entry = {"line": row["name"], "gain": gain, "gain_percent": _percent(gain, base[metric])}
                verified = row.get("verified")
                if verified:
                    entry["verified"] = {"gain": verified["change"].get(metric, {}).get("change", 0),
                                         "matches": verified["matches"]} if verified.get("ok") else verified
                rows.append(entry)
            rows.sort(key=lambda r: r["gain"], reverse=True)
            ranked[metric] = rows[:limit] if limit > 0 else rows
        out: Dict[str, Any] = {"source": "Path of Building", "base": {m: base[m] for m in wanted},
                               "tried": len(tried), "results": ranked,
                               "no_effect": [r["name"] for r in good if not any(m in r["change"] for m in wanted)]}
        notes = {m: note for m in wanted if (note := _metric_note(m, Objective.parse(m, None, None), base))}
        if notes:
            out["metric_notes"] = notes
        failed = {r["name"]: r.get("error") for r in answer["rows"] if not r.get("ok")}
        if failed:
            out["not_read_by_pob"] = failed
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return common._safe(run, expected_build=expected_build, build=build)
