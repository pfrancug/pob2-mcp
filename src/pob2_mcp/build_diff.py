"""Readable differences between two builds: gear, passives, gems, configuration.

Pure file-level comparison (no PoB needed). Passive names are optional: pass a
``names`` map (node id -> info) to show names instead of bare ids.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .api import Build

__all__ = ["describe_diff"]


def _flat(text: str) -> str:
    """Item text with the XML's indentation removed, one stripped line per row."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


def _mod_lines(text: str) -> List[str]:
    """The modifier lines of an item: everything after PoB's "Implicits: N" line."""
    lines = _flat(text).splitlines()
    for index, line in enumerate(lines):
        if line.lower().startswith("implicits:"):
            return [ln for ln in lines[index + 1:] if ln]
    return []


def _item_info(build: Build, slot: str, item_id: str) -> Optional[Dict[str, Any]]:
    if item_id in ("0", ""):
        return None
    item = build.items.get_item(slot)
    if item is None:
        return None
    return {"name": item.name, "base": item.base_type, "rarity": item.rarity,
            "mods": _mod_lines(item.raw_text)}


def _items(a: Build, b: Build) -> Dict[str, Any]:
    slots_a, slots_b = a.items.slots(), b.items.slots()
    out: Dict[str, Any] = {}
    for slot in sorted(set(slots_a) | set(slots_b)):
        one = _item_info(a, slot, slots_a.get(slot, "0")) if slot in slots_a else None
        two = _item_info(b, slot, slots_b.get(slot, "0")) if slot in slots_b else None
        if one is None and two is None:
            continue
        if one is None:
            out[slot] = {"change": "only in b", "b": {k: two[k] for k in ("name", "base", "mods")}}
        elif two is None:
            out[slot] = {"change": "only in a", "a": {k: one[k] for k in ("name", "base", "mods")}}
        elif (one["name"], one["base"]) != (two["name"], two["base"]):
            out[slot] = {"change": "different item",
                         "a": {k: one[k] for k in ("name", "base", "mods")},
                         "b": {k: two[k] for k in ("name", "base", "mods")}}
        elif one["mods"] != two["mods"]:
            out[slot] = {"change": "same item, different modifiers", "name": one["name"],
                         "only_in_a": [m for m in one["mods"] if m not in two["mods"]],
                         "only_in_b": [m for m in two["mods"] if m not in one["mods"]]}
    return out


def _passives(a: Build, b: Build, names: Optional[Dict[int, Dict[str, Any]]]) -> Dict[str, Any]:
    nodes_a, nodes_b = set(a.tree.nodes()), set(b.tree.nodes())

    def label(node: int) -> Any:
        info = (names or {}).get(node)
        if not info:
            return {"id": node}
        return {"id": node, "name": info.get("name"), "type": info.get("type")}

    only_a, only_b = sorted(nodes_a - nodes_b), sorted(nodes_b - nodes_a)
    out: Dict[str, Any] = {"points_a": len(nodes_a), "points_b": len(nodes_b),
                           "only_in_a": [label(n) for n in only_a],
                           "only_in_b": [label(n) for n in only_b]}
    # pick-one rewards: the same passive can be taken in both builds with another option
    pick_a, pick_b = a.tree.variant_choices(), b.tree.variant_choices()
    picks = [{**label(n), "a_effect_id": pick_a.get(n), "b_effect_id": pick_b.get(n)}
             for n in sorted(set(pick_a) | set(pick_b)) if pick_a.get(n) != pick_b.get(n)]
    if picks:
        out["reward_choices"] = picks
    mast_a, mast_b = a.tree.masteries, b.tree.masteries
    if mast_a != mast_b:
        out["masteries"] = {"a": {str(k): v for k, v in mast_a.items()},
                            "b": {str(k): v for k, v in mast_b.items()}}
    if a.tree.tree_version != b.tree.tree_version:
        out["tree_version"] = {"a": a.tree.tree_version, "b": b.tree.tree_version}
    return out


def _gem_key(gem: Any) -> str:
    return gem.name


def _gem_diff(ga: Any, gb: Any) -> Dict[str, Any]:
    gems_a = {g.name: g for g in ga.gems}
    gems_b = {g.name: g for g in gb.gems}
    changed = []
    for name in gems_a:
        if name in gems_b:
            x, y = gems_a[name], gems_b[name]
            diff = {k: {"a": getattr(x, k), "b": getattr(y, k)} for k in ("level", "quality", "enabled")
                    if getattr(x, k) != getattr(y, k)}
            if diff:
                changed.append({"gem": name, **diff})
    entry: Dict[str, Any] = {"only_in_a": [n for n in gems_a if n not in gems_b],
                             "only_in_b": [n for n in gems_b if n not in gems_a], "changed": changed}
    if ga.enabled != gb.enabled:
        entry["enabled"] = {"a": ga.enabled, "b": gb.enabled}
    if ga.label != gb.label:
        entry["label"] = {"a": ga.label, "b": gb.label}
    return entry


def _gems(a: Build, b: Build) -> List[Dict[str, Any]]:
    """Socket groups are paired by the gems they share (not by position), so adding a
    group in the middle does not make every later group look different."""
    groups_a, groups_b = a.skills.groups(), b.skills.groups()
    names_a = [{g.name for g in grp.gems} for grp in groups_a]
    names_b = [{g.name for g in grp.gems} for grp in groups_b]
    pairs = sorted(((len(x & y), -abs(i - j), i, j) for i, x in enumerate(names_a)
                    for j, y in enumerate(names_b) if x & y), reverse=True)
    used_a: set = set()
    used_b: set = set()
    matched: List[tuple] = []
    for _score, _pos, i, j in pairs:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            matched.append((i, j))
    out: List[Dict[str, Any]] = []
    for i, j in sorted(matched):
        diff = _gem_diff(groups_a[i], groups_b[j])
        if diff["only_in_a"] or diff["only_in_b"] or diff["changed"] or "enabled" in diff or "label" in diff:
            out.append({"group_a": i + 1, "group_b": j + 1, **diff})
    for i, grp in enumerate(groups_a):
        if i not in used_a:
            out.append({"group_a": i + 1, "only_in_a": {"label": grp.label, "gems": [g.name for g in grp.gems]}})
    for j, grp in enumerate(groups_b):
        if j not in used_b:
            out.append({"group_b": j + 1, "only_in_b": {"label": grp.label, "gems": [g.name for g in grp.gems]}})
    return out


def _config(a: Build, b: Build) -> Dict[str, Any]:
    ca, cb = a.config.placeholders, b.config.placeholders
    out = {name: {"a": ca.get(name), "b": cb.get(name)}
           for name in sorted(set(ca) | set(cb)) if ca.get(name) != cb.get(name)}
    return out


def describe_diff(a: Build, b: Build, names: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What differs between build ``a`` and build ``b``, in plain terms. Empty sections are left out."""
    out: Dict[str, Any] = {}
    basics = {}
    for key, getter in (("class", lambda x: x.meta.class_name), ("ascendancy", lambda x: x.meta.ascendancy),
                        ("level", lambda x: x.meta.level), ("main_skill_group", lambda x: x.meta.main_socket_group)):
        va, vb = getter(a), getter(b)
        if va != vb:
            basics[key] = {"a": va, "b": vb}
    if basics:
        out["basics"] = basics
    for key, value in (("items", _items(a, b)), ("passives", _passives(a, b, names)),
                       ("gems", _gems(a, b)), ("config", _config(a, b))):
        if key == "passives":
            if (value["only_in_a"] or value["only_in_b"]
                    or {"masteries", "tree_version", "reward_choices"} & set(value)):
                out[key] = value
        elif value:
            out[key] = value
    cust_a, cust_b = a.config.custom_modifiers, b.config.custom_modifiers
    if cust_a != cust_b:
        out["custom_modifiers"] = {"a": cust_a, "b": cust_b}
    out["identical"] = not [k for k in out if k != "identical"]
    return out
