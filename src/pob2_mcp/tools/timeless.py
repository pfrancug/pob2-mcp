"""``rank_timeless``: which timeless jewel to look for, and what a found one is worth.

The passives a timeless jewel gives depend on the number on it. PoB has no table for that
(its own finder is switched off for the same reason), so no jewel number can be named here.
PoB does have every notable these jewels can give, and calculates with them once they are in
place (``lua/timeless.lua``): that is what is measured, on a hidden copy.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .. import legality
from ..objective import Objective
from . import common
from .common import mcp
from .rankings import _head, _objective_value, _percent

#: how many of the best notables are tried together when a jewel changes more than one
MIX = 5
#: no new socket is started after this many seconds; the rest is named in the answer
SECONDS = 60.0

NUMBER_NOTE = ("The number on the jewel decides which notables it gives, and Path of Building has no table for that, "
               "so no number can be named, nor how likely a notable is. `best_found` is the best mix found among the notables this kind of jewel can "
               "give, not a jewel that is known to exist. Hover the notables in the game's passive tree with the jewel "
               "in the socket, then give what they became as `outcomes` to measure that jewel.")


def _moved(before: Mapping[str, Any], after: Mapping[str, Any]) -> Dict[str, Any]:
    """Only the stats that changed."""
    return {k: v for k, v in common._delta(dict(before), dict(after)).items()
            if k in before and k in after and v["before"] != v["after"]}


def _one(named: str, among: List[Dict[str, Any]], keys: Tuple[str, ...], what: str) -> List[Dict[str, Any]]:
    want = str(named).strip().lower()
    found = [entry for entry in among if any(str(entry.get(key)).lower() == want for key in keys)]
    if not found:
        known = ", ".join(sorted({str(entry[keys[0]]) for entry in among}))
        raise ValueError(f"PoB has no {what} {named!r}; it has: {known}")
    return found


class _Socket:
    """One jewel socket with timeless jewels put in it, in a what-if session of its own."""

    def __init__(self, wi: Any, socket: Dict[str, Any], base: Dict[str, Any], objective: Objective) -> None:
        self.wi, self.socket, self.base, self.objective = wi, socket, base, objective

    def value(self, stats: Mapping[str, Any]) -> float:
        found = _objective_value(self.objective, dict(stats), self.base, skip_broken=False)
        return float("-inf") if found is None else found

    def order(self, stats: Mapping[str, Any]) -> Tuple[bool, float]:
        """Best last: what keeps the limits before what breaks one."""
        return not self.objective.breaks(stats, self.base), self.value(stats)

    def report(self, stats: Mapping[str, Any]) -> Dict[str, Any]:
        """A state of the build against the build as it is."""
        value, out = self.value(stats), {}
        if self.objective.weighted:
            out["score"] = value
        else:
            out["gain"] = value
            out["gain_percent"] = _percent(value, self.base[self.objective.metric]) if math.isfinite(value) else None
        if self.objective.limits:
            broken = self.objective.breaks(stats, self.base)
            out["meets_limits"] = not broken
            if broken:
                out["breaks"] = broken
        out["changes"] = _moved(self.base, stats)
        return out

    def measure(self, trials: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """PoB's numbers with these passives in place; a trial PoB fails on is an error."""
        out = []
        for row in self.wi.eval([{"passives": t} for t in trials]):
            if not row.get("ok"):
                raise ValueError(f"PoB could not calculate a notable of this jewel: {row.get('error')}")
            out.append(row["out"])
        return out

    def checked(self, passives: Dict[str, str]) -> Dict[str, Any]:
        """The same state with PoB's full calculation, on a fresh copy."""
        _, rows = self.wi.check([{"passives": passives}])
        if not rows or not rows[0].get("ok"):
            return {"error": rows[0].get("error") if rows else "PoB gave no answer"}
        return self.report({k: v for k, v in rows[0]["out"].items() if k in self.base})

    def search(self, notables: List[Dict[str, Any]], options: List[Dict[str, Any]], limit: int) -> Dict[str, Any]:
        """What each possible notable adds, and the best mix found for all of them."""
        ids = [str(n["node"]) for n in notables]
        nothing = {i: "" for i in ids}
        singles = self.measure([nothing] + [{**nothing, ids[0]: o["id"]} for o in options])
        empty, singles = singles[0], singles[1:]
        ranked = sorted(zip(options, singles), key=lambda pair: self.order(pair[1]), reverse=True)
        floor = self.value(empty)
        rows = []
        for option, stats in ranked:
            moved = _moved(empty, stats)
            if not moved:
                continue
            row = {"notable": option["name"], "stats": option["stats"], "adds": self.value(stats) - floor,
                   "changes": moved}
            if option.get("not_read"):
                row["not_read_by_pob"] = option["not_read"]
            rows.append(row)
        picks, stats = dict(nothing), empty
        if ranked and self.order(ranked[0][1]) > self.order(empty):
            picks[ids[0]], stats = ranked[0][0]["id"], ranked[0][1]
        for node in ids[1:]:
            tried = [{**picks, node: option["id"]} for option, _ in ranked[:MIX]]
            found = max(zip(tried, self.measure(tried)), key=lambda pair: self.order(pair[1]))
            if self.order(found[1]) > self.order(stats):
                picks, stats = found
        names = {o["id"]: o["name"] for o in options}
        return {"if_notables_give_nothing": self.report(empty),
                "best_found": {"notables": {n["name"]: names.get(picks[str(n["node"])]) for n in notables},
                               **self.report(stats), "verified": self.checked(picks)},
                "possible_notables": rows[:limit] if limit > 0 else rows}


def _given(outcomes: Mapping[str, str], notables: List[Dict[str, Any]],
           options: List[Dict[str, Any]]) -> Dict[str, str]:
    """`outcomes` as the bridge takes it: passive id -> timeless passive id."""
    out = {}
    for passive, became in outcomes.items():
        matches = _one(passive, notables, ("name", "node"), "allocated notable in this jewel's radius called")
        if len(matches) > 1:
            raise ValueError(f"{passive} is there more than once; use its id: "
                             + ", ".join(str(m["node"]) for m in matches))
        out[str(matches[0]["node"])] = _one(became, options, ("name", "id"), "notable for this jewel called")[0]["id"]
    return out


def _sockets(wi: Any, sockets: List[Dict[str, Any]], socket: int, max_path_cost: int) -> List[Dict[str, Any]]:
    """The jewel sockets to try, each with the `path` it needs (empty when allocated)."""
    if socket:
        chosen = [s for s in sockets if s["node"] == socket]
        if not chosen:
            raise ValueError(f"PoB has no jewel socket {socket} in this tree; it has "
                             + ", ".join(str(s["node"]) for s in sockets))
        if chosen[0]["allocated"]:
            return [{**chosen[0], "path": []}]
        found = [n for w in wi.tree(nodes=[socket])["wanted"] for n in w["nodes"] if n["id"] == socket]
        path = (found[0].get("path") if found else None) or []
        if not path:
            raise ValueError(f"PoB finds no path to jewel socket {socket}")
        return [{**chosen[0], "path": path}]
    out = [{**s, "path": []} for s in sockets if s["allocated"]]
    if max_path_cost > 0:
        paths = {n["id"]: n["path"] for n in wi.tree(max_path_cost, types=["Socket"])["reach"]}
        out += sorted(({**s, "path": paths[s["node"]]} for s in sockets if not s["allocated"] and s["node"] in paths),
                      key=lambda s: len(s["path"]))
    return out


@mcp.tool()
def rank_timeless(metric: str = "TotalEHP", jewel: str = "", socket: int = 0, max_path_cost: int = 0,
                  outcomes: Optional[Dict[str, str]] = None, fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, limit: int = 10,
                  goals: Optional[Dict[str, float]] = None, limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which timeless jewel (Heroic Tragedy, Undying Hate) to look for: every name PoB knows, in
    each allocated jewel socket (replacing the jewel there), with what its notables could become.
    It cannot name the number on the jewel: PoB has no table for which number gives what.

    Each result: `names` (names that give the same here), `replaces`, `keystones` and `small_passives` it
    changes, `notables` in its radius that you have, and PoB's numbers against the build as it is:
    `with_notables_kept` (PoB's own view: it leaves the notables as they are, the game changes them),
    `if_notables_give_nothing`, and `best_found` (the best mix found). `possible_notables`: what one of
    each adds, best first; these are the ones to look for. `best_found` below 0: not worth it here.

    outcomes: measure a jewel you have seen: what each of your notables became,
    {"Your Notable": "New Notable"}; needs jewel, and socket when there is more than one.
    jewel: only this jewel or name ("Undying Hate", "Kurgal"). socket: only this passive id, also an
    unallocated one. max_path_cost: also sockets this many points away (`allocate`, `points`).
    limit: how many results, and notables in each. metric, goals, limits, fields, config: as evaluate_many. What a jewel gives allies is not counted.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        if outcomes and not jewel:
            raise ValueError("outcomes needs jewel: the jewel or name they were seen with")
        started = time.monotonic()
        keys = objective.keys(fields or common.HEADLINE)
        xml = common._open_xml()

        def session() -> Any:
            wi = common.WhatIf(xml, fields=keys, config=config)
            wi.full_dps = objective.full_dps
            return wi

        with session() as wi:
            if "passives" not in wi.trial_keys:
                raise ValueError("rank_timeless needs a newer bridge than the one Path of Building is running: "
                                 "restart Path of Building (pob2-mcp restart) and try again")
            base = {k: v for k, v in wi.base.items() if k in keys or k == "MinionDPS"}
            objective.check(base)
            points, checker = wi.points, legality.Checker(wi.flags)
            data = wi._call("tl_data", session=wi.id)
            jewels = data.get("jewels") or []
            if not jewels:
                raise ValueError("this version of Path of Building has no timeless jewels")
            if jewel:
                jewels = _one(jewel, jewels, ("name", "jewel"), "timeless jewel called")
            sockets = _sockets(wi, data.get("sockets") or [], socket, max_path_cost)
        worn = [s for s in data.get("sockets") or [] if s.get("timeless") and s["allocated"]]
        if not sockets:
            raise ValueError("the build has no allocated jewel socket; give max_path_cost to try those nearby")
        if outcomes and len(sockets) > 1:
            raise ValueError("give the socket the outcomes were seen in: " + ", ".join(str(s["node"]) for s in sockets))

        results: List[Dict[str, Any]] = []
        waiting: List[int] = []
        for place in sockets:
            if results and time.monotonic() - started > SECONDS:
                waiting.append(place["node"])
                continue
            with session() as wi:
                here = _Socket(wi, place, base, objective)
                shared: Dict[str, Any] = {"socket": place["node"], "slot": place["slot"]}
                if place.get("item"):
                    shared["replaces"] = place["item"]
                others = [w for w in worn if w["node"] != place["node"]]
                for other in others:  # only one Historic jewel can be worn
                    wi.apply({"remove_item": other["slot"]})
                    shared.setdefault("also_takes_out", []).append(other["item"])
                if place["path"]:
                    shared.update(points=len(place["path"]), allocate=place["path"],
                                  path_alone=here.report(wi.apply({"add": place["path"]})))
                seen: Dict[Any, Dict[str, Any]] = {}
                for entry in jewels:
                    stats = wi.apply({"item": {"slot": place["slot"], "text": entry["text"]}})
                    state = wi._call("tl_state", session=wi.id)
                    keystones = [k for k in state.get("keystones") or [] if k["allocated"]]
                    same = (entry["jewel"], tuple((k["node"], k["now"], tuple(k["stats"])) for k in keystones))
                    if same in seen:
                        seen[same]["names"].append(entry["name"])
                        continue
                    notables = sorted(state.get("notables") or [], key=lambda n: (n.get("weapon_set") or 0, n["node"]))
                    options = (data.get("outcomes") or {}).get(entry["kind"]) or []
                    row: Dict[str, Any] = {"jewel": entry["jewel"], "names": [entry["name"]], **shared,
                                           "keystones": [{k: v for k, v in stone.items() if k != "allocated"}
                                                         for stone in keystones],
                                           "small_passives": state.get("small") or {},
                                           "notables": [{k: v for k, v in n.items() if k != "stats"} for n in notables],
                                           "with_notables_kept": here.report(stats)}
                    problems = checker.problems(wi.flags)
                    if problems:
                        row["pob_warnings"] = problems
                    if outcomes:
                        given = _given(outcomes, notables, options)
                        row["as_seen"] = {"outcomes": dict(outcomes), **here.report(here.measure([given])[0]),
                                          "verified": here.checked(given)}
                        missing = [n["name"] for n in notables if str(n["node"]) not in given]
                        if missing:
                            row["not_given"] = {"notables": missing, "note": "counted as they are now; the jewel may "
                                                                              "change them too"}
                    elif notables and options:
                        row.update(here.search(notables, options, limit))
                    seen[same] = row
                    results.append(row)

        def rank(row: Dict[str, Any]) -> Tuple[bool, float]:
            best = row.get("as_seen") or row.get("best_found") or row["with_notables_kept"]
            return best.get("meets_limits", True), best.get("score", best.get("gain", float("-inf")))
        results.sort(key=rank, reverse=True)
        out = {**_head(metric, objective, {"base": base, **({"objective": objective.summary(base)}
                                                            if objective.active else {})}),
               "base": base, "note": NUMBER_NOTE, "results": results[:limit] if limit > 0 else results}
        if len(out["results"]) < len(results):
            out["left_out_results"] = [{"jewel": r["jewel"], "names": r["names"], "socket": r["socket"],
                                        "value": rank(r)[1]} for r in results[limit:]]
        if any(place["path"] for place in sockets):
            out["points"] = points
        kinds = {entry["kind"]: entry["jewel"] for entry in jewels}
        unread = {name: [{"notable": o["name"], "lines": o["not_read"]} for o in (data["outcomes"].get(kind) or [])
                         if o.get("not_read")] for kind, name in kinds.items()}
        if any(unread.values()):
            out["not_counted_by_pob"] = {name: rows for name, rows in unread.items() if rows}
        if waiting:
            out["not_measured"] = {"sockets": waiting, "why": "time ran out; call again with socket for each"}
        return out
    return common._safe(run, expected_build=expected_build, build=build)


__all__ = ["rank_timeless"]
