"""Game data tools: gems, spectres, uniques, bases, mods, passives and routes, read live from PoB."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import control
from . import common
from .common import mcp


@mcp.tool()
def find_gems(query: str = "", support: Optional[bool] = None, in_description: bool = False,
              limit: int = 30, offset: int = 0) -> Dict[str, Any]:
    """Search PoB's skill and support gems by name, tags or type ("cold projectile", "minion").

    support=true for supports only, false for skills only. Every word must match. limit is
    at most 200; offset skips that many matches for the next page (`total` counts all).
    """
    return common._look("look_gems", query=query, support=support, in_description=in_description, limit=limit,
                        offset=offset or None)


@mcp.tool()
def gem_info(name: str, level: int = 0, quality: int = 0) -> Dict[str, Any]:
    """One gem from PoB's data: description, tags, skill types, weapons it needs, max level;
    for supports, the skill types they support.

    level adds `at_level`: the cost, cooldown, level and attribute requirements at that gem
    level and what PoB's gem tooltip says the skill does (quality applies to that text). A cost
    named ...PerMinute is per minute: divide by 60 for the cost per second."""
    return common._look("look_gem", name=name, level=level or None, quality=quality or None)


@mcp.tool()
def find_spectres(query: str = "", category: str = "", recommended: bool = False,
                  limit: int = 30, offset: int = 0, summoned: bool = False) -> Dict[str, Any]:
    """Search PoB's spectre and beast library by name, area, skill or category.

    category: Beast, Humanoid, Eldritch, Construct, Demon or Undead. recommended=true
    keeps only the ones PoB's own library marks as recommended spectres or beasts.
    Every word of query must match. offset skips matches, for the next page.
    summoned=true searches the minions skills summon (skeletons and so on) instead.
    """
    return common._look("look_spectres", summoned=summoned or None, query=query, category=category or None,
                 recommended=recommended or None, limit=limit, offset=offset or None)


@mcp.tool()
def spectre_info(name: str, level: int = 0) -> Dict[str, Any]:
    """One spectre or beast from PoB's library: life and damage scaling, resistances (as a
    spectre and as a companion), reservation costs, where it spawns and its skills, with
    what each skill does (`skill_details`) at monster level `level` (default 80). The name may also be of a
    minion a skill summons. Several monsters
    can share a name: `others_with_this_name` lists the rest, ask for one by its id.
    `skills_without_data` are skills PoB has no data for, so nothing it says covers them."""
    return common._look("look_spectre", name=name, level=level or None)


@mcp.tool()
def find_uniques(query: str = "", slot: str = "", full: bool = False, limit: int = 20,
                 offset: int = 0) -> Dict[str, Any]:
    """Search PoB's unique items by name, base or mod text ("minion", "spirit").

    slot narrows by item type or base ("ring", "bow", "body armour"). full=true adds
    variants, requirements and the item text, which edit_build's item change accepts.
    offset skips matches, for the next page.
    """
    return common._look("look_uniques", query=query, slot=slot or None, full=full, limit=limit,
                        offset=offset or None)


@mcp.tool()
def find_bases(query: str = "", type: str = "", limit: int = 30, offset: int = 0) -> Dict[str, Any]:
    """Search PoB's item bases by name or implicit ("cuirass", "spirit"), with their
    requirements and their own armour, evasion, energy shield or weapon damage.

    type: an item type or armour sub type ("Body Armour", "Bow", "Evasion", "Gloves
    Armour/Evasion"). Sorted by type, then level. offset skips matches, for the next page.
    """
    return common._look("look_bases", query=query, type=type or None, limit=limit, offset=offset or None)


@mcp.tool()
def find_mods(query: str = "", item_type: str = "", affix: str = "", kind: str = "",
              limit: int = 30, offset: int = 0) -> Dict[str, Any]:
    """Search the item mods PoB knows ("maximum life", "attack speed"), with tiers and levels.

    item_type: an item type, sub type, base or PoB tag, e.g. "ring", "body armour", "quarterstaff",
    "ruby", "dex_armour"; an unknown one is refused with the list of types. A mod that spawns only on
    some bases of the type says which (`only_some_bases`); `item_types` are the tags it spawns on
    and `not_on` the tags that rule it out. affix: "Prefix" or "Suffix"; kind: the mod
    list (Item, Jewel, Flask, Charm, Runes, Corruption, Desecrated, ...; default: those).
    Hand-wrap mods are listed for "Fists of Stone". PoB records no item type for alloy mods:
    with item_type they are left out and counted (`alloy_mods_left_out`). offset skips
    matches, for the next page.
    """
    return common._look("look_mods", query=query, item_type=item_type or None, affix=affix or None,
                 kind=kind or None, limit=limit, offset=offset or None)


@mcp.tool()
def find_crafting(query: str = "", item_type: str = "", kind: str = "", limit: int = 20,
                  offset: int = 0) -> Dict[str, Any]:
    """Search the crafting PoB knows beyond plain item mods: essences (which modifier each
    gives on which item type), liquid emotions (jewel modifiers) and runeforging (the
    runeforged bases a base can become). Every word of query must match a name, modifier
    text or type.

    kind: "essence", "liquid_emotion" or "runeforge" (default all). item_type: e.g. "ring",
    "body armour", "ruby". offset skips matches, for the next page. PoB has no drop rates or
    chances, so none are given.
    """
    return common._look("look_crafting", query=query, item_type=item_type or None, kind=kind or None,
                        limit=limit, offset=offset or None)


@mcp.tool()
def find_boss_skills(query: str = "", tier: str = "", limit: int = 10, offset: int = 0) -> Dict[str, Any]:
    """PoB's "Boss Skill Preset" list from the Configuration tab: each boss hit with its
    damage type, damage kinds and PoB's notes.

    With a build open, each also says what PoB makes the enemy hit for (`enemy`: damage per
    type, penetration, attack time in ms, crit) at the build's enemy level. tier: "boss",
    "pinnacle" or "uber" (default: the build's own setting). `your_config_overrides` are
    values typed into the build's Configuration that win over the preset. To measure the
    build against a preset, pass {"presetBossSkills": name} to evaluate_scenarios. The open
    build is not changed.
    """
    return common._look("look_bosses", query=query, tier=tier or None, limit=limit, offset=offset or None)


@mcp.tool()
def find_passives(query: str = "", type: str = "", ascendancy: str = "", unallocated: bool = False,
                  taken: bool = False, limit: int = 25, offset: int = 0, build: str = "") -> Dict[str, Any]:
    """Search the passive tree by name or stat text ("life", "projectile speed").

    type: "Notable", "Keystone", "Normal" or "Socket"; ascendancy: an ascendancy name.
    With a build open, each result says whether it is allocated and how many points it
    needs, nearest first. taken=true lists only what the build has taken (the way to read
    its passives with their stats); a pick-one or attribute passive shows the option chosen, with
    the tree's own name in `tree_name`; `weapon_set` is the set it is taken into, and `free` marks
    one that costs no point (quest rewards). offset skips matches, for the next page.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    return common._look("look_passives", build=_saved(build), query=query, type=type or None, ascendancy=ascendancy or None,
                 unallocated=unallocated, taken=taken or None, limit=limit, offset=offset or None)


@mcp.tool()
def passive_path(node: str, build: str = "") -> Dict[str, Any]:
    """The shortest path PoB finds from the open build's tree to a passive (name or id):
    the points needed and every node on the way. Allocate them with edit_build. A quest
    reward passive stands alone and costs 0 points.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    return common._look("look_path", node=node, build=_saved(build))


def _saved(build: str) -> Optional[str]:
    """A saved build's path for ``common._safe``; None for the open build, which these quick
    reads ask PoB on screen about."""
    text = (build or "").strip()
    return None if text in ("", "open") else text


_NODE_COLORS = {"Keystone": "#e8b84a", "Notable": "#5aa9e6"}


def _route_svg(shape: Dict[str, Any]) -> str:
    """Draw the allocated tree around a route: grey = allocated, green = new, red = avoided."""
    nodes = {n["id"]: n for key in ("have", "route", "avoid") for n in shape.get(key, [])}
    new_ids = {n["id"] for n in shape.get("route", [])}
    avoid_ids = {n["id"] for n in shape.get("avoid", [])}
    keep = [n for n in nodes.values() if n["id"] in new_ids or n["id"] in avoid_ids]
    xs = [n["x"] for n in keep] or [0]
    ys = [n["y"] for n in keep] or [0]
    pad = 900
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    visible = {i: n for i, n in nodes.items() if x0 <= n["x"] <= x1 and y0 <= n["y"] <= y1}
    scale = 900.0 / max(x1 - x0, y1 - y0)

    def px(n: Dict[str, Any]) -> str:
        return f'{(n["x"] - x0) * scale:.1f}', f'{(n["y"] - y0) * scale:.1f}'

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {(x1 - x0) * scale:.0f} {(y1 - y0) * scale:.0f}" '
             'width="900" font-family="sans-serif" font-size="9"><rect width="100%" height="100%" fill="#14161a"/>']
    for a, b in shape.get("edges", []):
        if a in visible and b in visible:
            on_route = (a in new_ids or b in new_ids) and not (a in avoid_ids or b in avoid_ids)
            (ax, ay), (bx, by) = px(visible[a]), px(visible[b])
            color = "#4cc38a" if on_route else "#3a3f47"
            parts.append(f'<line x1="{ax}" y1="{ay}" x2="{bx}" y2="{by}" stroke="{color}" '
                         f'stroke-width="{2.5 if on_route else 1}"/>')
    for node in visible.values():
        cx, cy = px(node)
        big = node["type"] in ("Keystone", "Notable")
        if node["id"] in avoid_ids:
            fill = "#e5484d"
        elif node["id"] in new_ids:
            fill = "#4cc38a"
        else:
            fill = "#6b7280"
        radius = 6 if big else 3.5
        ring = _NODE_COLORS.get(node["type"], "none")
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{fill}" stroke="{ring}" stroke-width="1.5"/>')
        if big and (node["id"] in new_ids or node["id"] in avoid_ids or node["id"] == shape.get("target")):
            parts.append(f'<text x="{float(cx) + 8:.1f}" y="{float(cy) + 3:.1f}" fill="#e6e8eb">{_xml_escape(str(node["name"]))}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@mcp.tool()
def find_routes(node: str, via: Optional[List[str]] = None, avoid: Optional[List[str]] = None,
                render: bool = False, build: str = "") -> Dict[str, Any]:
    """A route from the open build's tree to a passive (name or id) that passes through the
    passives in `via` (in order) and keeps clear of the ones in `avoid`.

    Same walking rules as PoB's own path finder. Answers the points needed, every node on
    the way (ready for an edit_build `allocate`) and how many extra points the constraints
    cost against the plain shortest path. If the avoided passives block every way in it says
    so. render=true also draws the route (green new nodes, red avoided, grey allocated) and
    returns the path of the SVG file. Nothing in the build changes.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        answer = common._request("look_route", node=node, via=list(via or []), avoid=list(avoid or []),
                          render=bool(render))
        shape = answer.pop("shape", None)
        if shape and answer.get("reachable"):
            folder = control.STATE_DIR / "renders"
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"route-{datetime.now():%Y%m%d-%H%M%S}.svg"
            target.write_text(_route_svg(shape), encoding="utf-8")
            answer["render"] = str(target)
        return answer
    return common._safe(run, build=_saved(build))
