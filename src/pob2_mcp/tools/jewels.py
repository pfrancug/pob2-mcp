"""``rank_jewel_sockets``: where on the passive tree a jewel is worth most.

PoB calculates each socket in a document of its own that has the jewels in their new places. Moving
them one by one in a session would be wrong: PoB refunds the passives a jewel holds without a
connection to the tree (From Nothing) as soon as it leaves its socket, and they do not come back.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Mapping, Optional

from .. import legality
from ..api import Build
from ..objective import Objective
from ..pob_calc import PoBCalcError
from . import common
from .common import mcp
from .rankings import _head, _objective_value, _percent

#: no new socket is started after this many seconds; the rest is named in the answer
SECONDS = 60.0


def _report(objective: Objective, stats: Mapping[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    """A state of the build against the build as it is."""
    value = _objective_value(objective, dict(stats), base, skip_broken=False)
    if value is None:
        raise ValueError(f"PoB has no usable {objective.metric} for this change")
    out: Dict[str, Any] = {}
    if objective.weighted:
        out["score"] = value
    else:
        out["gain"] = value
        out["gain_percent"] = _percent(value, base[objective.metric])
    if objective.limits:
        broken = objective.breaks(stats, base)
        out["meets_limits"] = not broken
        if broken:
            out["breaks"] = broken
    out["changes"] = {k: {"after": v, "change": v - base[k]} for k, v in stats.items() if k in base and v != base[k]}
    return out


def _paths(wi: Any, sockets: List[Dict[str, Any]], max_path_cost: int) -> Dict[int, List[int]]:
    """The passives each socket within reach needs first (none when it is allocated)."""
    paths: Dict[int, List[int]] = {s["node"]: [] for s in sockets if s["allocated"]}
    if max_path_cost > 0:
        for node in wi.tree(max_path_cost, types=["Socket"])["reach"]:
            if node["id"] not in paths and node.get("path"):
                paths[node["id"]] = node["path"]
    return paths


@mcp.tool()
def rank_jewel_sockets(jewel: str, metric: str = "CombinedDPS", max_path_cost: int = 0,
                       fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                       goals: Optional[Dict[str, float]] = None, limits: Optional[List[Dict[str, Any]]] = None,
                       expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Which jewel socket on the passive tree suits a jewel best: puts it in each socket in turn
    and ranks them, best first. Useful for jewels with a radius. Nothing is changed or saved.

    jewel: the slot of a jewel in the build ("Jewel 20785", as get_build lists them), or a jewel's
    full text to try a new one. A worn jewel is moved: the jewel in the other socket takes its old
    place (`swaps_with`). A new one takes the place of the jewel there (`replaces`).
    max_path_cost: also sockets this many points away, with the path (`allocate`, `points`) and what
    the path does without the jewel (`path_alone`); 0 is allocated sockets only.

    Each row has `gain` (or `score`) against the build as it is and `changes`; `now` marks where the
    jewel is. `pob_warnings`: what PoB flags there that it does not now, such as unmet requirements.
    All numbers are PoB's full calculation. metric, goals, limits, fields, config: as evaluate_many.
    To keep a result use edit_build: allocate, then the jewels as items in their slots.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        if max_path_cost < 0:
            raise ValueError("max_path_cost is 0 or more")
        objective = Objective.parse(metric, goals, limits)
        started = time.monotonic()
        keys = objective.keys(fields or common.HEADLINE)
        xml = common._open_xml()

        def session(document: str = xml) -> Any:
            wi = common.WhatIf(document, fields=keys, config=config)
            wi.full_dps = objective.full_dps
            return wi

        with session() as wi:
            base = {k: v for k, v in wi.base.items() if k in keys}
            objective.check(base)
            points, checker = wi.points, legality.Checker(wi.flags)
            sockets = wi._call("wi_sockets", session=wi.id)["sockets"]
            worn = next((s for s in sockets if s["slot"].lower() == jewel.strip().lower()), None)
            if worn and not worn.get("text"):
                raise ValueError(f"there is no jewel in {worn['slot']}")
            if not worn and "\n" not in jewel.strip():
                held = ", ".join(f"{s['slot']} ({s['item']})" for s in sockets if s.get("text"))
                raise ValueError(f"{jewel!r} is not a jewel slot of this build. Give one of: {held or 'none worn'}; "
                                 "or a jewel's full text")
            text = worn["text"] if worn else common._item_text(jewel)
            answer = wi._call("wi_sockets", session=wi.id, text=text)
            sockets, item = answer["sockets"], answer["jewel"]
            if item["type"] != "Jewel":
                raise ValueError(f"{item['name']} is not a jewel")
            paths = _paths(wi, sockets, max_path_cost)

        rows: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        waiting: List[str] = []
        not_fitting = [s["slot"] for s in sockets if s["node"] in paths and not s["fits"]]
        for place in sorted((s for s in sockets if s["node"] in paths and s["fits"]),
                            key=lambda s: len(paths[s["node"]])):
            path = paths[place["node"]]
            row: Dict[str, Any] = {"socket": place["node"], "slot": place["slot"]}
            if worn and place["node"] == worn["node"]:
                rows.append({**row, "now": True, **_report(objective, base, base)})
                continue
            if rows and time.monotonic() - started > SECONDS:
                waiting.append(place["slot"])
                continue
            try:
                other, start, back = place.get("text"), xml, False
                if path or (other and worn):
                    with session() as wi:
                        if path:
                            row.update(points=len(path), allocate=path,
                                       path_alone=_report(objective, wi.apply({"add": path}), base))
                            start = wi.export()
                        back = bool(other and worn and _fits(wi, worn["node"], other))
                if other:
                    row["swaps_with" if back else "replaces"] = place["item"]
                with session(_moved(start, place["slot"], text, worn["slot"] if worn else "", back)) as wi:
                    row.update(_report(objective, wi.base, base))
                    problems = checker.problems(wi.flags)
                    if problems:
                        row["pob_warnings"] = problems
                rows.append(row)
            except (PoBCalcError, ValueError) as exc:
                failed.append({"slot": place["slot"], "error": str(exc)})
        field = "score" if objective.weighted else "gain"
        rows.sort(key=lambda r: (r.get("meets_limits", True), not r.get("pob_warnings"),
                                 r[field] if math.isfinite(r[field]) else float("-inf")), reverse=True)
        out = {**_head(metric, objective, {"base": base, **({"objective": objective.summary(base)}
                                                            if objective.active else {})}),
               "jewel": item["name"], "base": base, "results": rows}
        if any(paths.values()):
            out["points"] = points
        if not rows:
            out["note"] = ("no allocated jewel socket takes this jewel; give max_path_cost to try sockets nearby"
                           if not max_path_cost else "no jewel socket within that many points takes this jewel")
        for key, value in (("could_not_calculate", failed), ("does_not_fit", not_fitting)):
            if value:
                out[key] = value
        if waiting:
            out["not_measured"] = {"slots": waiting, "why": "time ran out; a lower max_path_cost tries fewer sockets"}
        return out
    return common._safe(run, expected_build=expected_build, build=build)


def _moved(xml: str, slot: str, text: str, old: str, swap: bool) -> str:
    """The build with the jewel in `slot`: the one worn in `old`, else a new one from `text`. With
    `swap` the jewel that was there goes to `old`."""
    build = Build.loads(xml)
    items = build.items
    if not old:
        items.add_item(text, slot=slot)
        return build.to_xml()
    jewel, other = items.get_item(old), items.get_item(slot)
    items.assign(slot, jewel)
    if swap:
        items.assign(old, other)
    else:
        items.remove_item(old)  # the jewel itself stays: its new socket uses it
    return build.to_xml()


def _fits(wi: Any, node: int, text: str) -> bool:
    """Does PoB let this jewel into the socket?"""
    return any(s["node"] == node and s["fits"] for s in wi._call("wi_sockets", session=wi.id, text=text)["sockets"])


__all__ = ["rank_jewel_sockets"]
