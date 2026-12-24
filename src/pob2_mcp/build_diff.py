"""Readable differences between two builds: gear, passives, gems, configuration.

Pure file-level comparison (no PoB needed). Passive names are optional: pass a
``names`` map (node id -> info) to show names instead of bare ids.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

from . import live_gems
from .api import Build
from .live_edit import active_config_set, config_inputs, flask_states

__all__ = ["describe_diff"]


def _flat(text: str) -> str:
    """Item text with the XML's indentation removed, one stripped line per row."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


_PROPERTY = re.compile(r"^[A-Z][A-Za-z' ()]*:")
# written by PoB next to the modifier lines they describe, or without any effect
_IGNORED = re.compile(r"^(unique id|crafted|prefix|suffix|implicits|rarity):|^-+$", re.I)


def _item_lines(text: str) -> Tuple[List[str], List[str]]:
    """An item's property lines (quality, runes, sockets, ...) and its modifier lines."""
    lines = [line for line in _flat(text).splitlines() if line]
    start = next((i for i, line in enumerate(lines) if line.lower().startswith("implicits:")), None)
    if start is not None:
        head, mods = lines[:start], lines[start + 1:]
    else:  # text copied from the game: no "Implicits: N" line parts the two
        head = [line for line in lines if _PROPERTY.match(line)]
        mods = [line for line in lines if not _PROPERTY.match(line)]
    return ([line for line in head if _PROPERTY.match(line) and not _IGNORED.match(line)],
            [line for line in mods if not _IGNORED.match(line)])


def _only(one: List[str], two: List[str]) -> List[str]:
    """Lines of `one` that `two` lacks; a line that is there twice counts twice."""
    left = Counter(two)
    out = []
    for line in one:
        if left[line]:
            left[line] -= 1
        else:
            out.append(line)
    return out


def _item_info(build: Build, slot: str) -> Optional[Dict[str, Any]]:
    item = build.items.get_item(slot)
    if item is None:
        return None
    properties, mods = _item_lines(item.raw_text)
    return {"name": item.name, "base": item.base_type, "rarity": item.rarity, "mods": mods,
            "properties": properties}


def _items(a: Build, b: Build) -> Dict[str, Any]:
    """Gear, flasks, charms and tree jewels (slot "Jewel <passive id>")."""
    out: Dict[str, Any] = {}
    shown = ("name", "base", "properties", "mods")
    on_a, on_b = flask_states(a), flask_states(b)
    for slot in sorted(set(a.items.worn()) | set(b.items.worn())):
        one = _item_info(a, slot) if slot in a.items.worn() else None
        two = _item_info(b, slot) if slot in b.items.worn() else None
        if one is None and two is None:
            continue
        if one is None:
            out[slot] = {"change": "only in b", "b": {k: two[k] for k in shown}}
        elif two is None:
            out[slot] = {"change": "only in a", "a": {k: one[k] for k in shown}}
        elif any(one[k] != two[k] for k in ("name", "base", "rarity")):
            out[slot] = {"change": "different item",
                         "a": {k: one[k] for k in ("rarity",) + shown},
                         "b": {k: two[k] for k in ("rarity",) + shown}}
        else:
            lines_a, lines_b = one["properties"] + one["mods"], two["properties"] + two["mods"]
            only_a, only_b = _only(lines_a, lines_b), _only(lines_b, lines_a)
            if only_a or only_b:
                mods = _only(one["mods"], two["mods"]) or _only(two["mods"], one["mods"])
                out[slot] = {"change": "same item, different modifiers" if mods
                             else "same item, different quality, runes or other properties",
                             "name": one["name"], "only_in_a": only_a, "only_in_b": only_b}
        if one and two and on_a.get(slot) != on_b.get(slot):
            out.setdefault(slot, {"change": "switched on in one build only", "name": one["name"]})["switched_on"] = {
                "a": on_a.get(slot), "b": on_b.get(slot)}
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
    def option(node: int, side: str, effect: Optional[int]) -> Dict[str, Any]:
        name = ((names or {}).get(node) or {}).get("options", {}).get(effect)
        return {f"{side}_effect_id": effect, **({side: name} if name else {})}
    picks = [{**label(n), **option(n, "a", pick_a.get(n)), **option(n, "b", pick_b.get(n))}
             for n in sorted(set(pick_a) | set(pick_b)) if pick_a.get(n) != pick_b.get(n)]
    if picks:
        out["reward_choices"] = picks
    for key, chosen_a, chosen_b in (("weapon_sets", a.tree.weapon_sets(), b.tree.weapon_sets()),
                                    ("attribute_choices", a.tree.attribute_choices(), b.tree.attribute_choices())):
        moved = [{**label(n), "a": chosen_a.get(n), "b": chosen_b.get(n)} for n in sorted(nodes_a & nodes_b)
                 if chosen_a.get(n) != chosen_b.get(n)]
        if moved:  # taken in both builds; None: the main tree, or no attribute chosen
            out[key] = moved
    mast_a, mast_b = a.tree.masteries, b.tree.masteries
    if mast_a != mast_b:
        out["masteries"] = {"a": {str(k): v for k, v in mast_a.items()},
                            "b": {str(k): v for k, v in mast_b.items()}}
    if a.tree.tree_version != b.tree.tree_version:
        out["tree_version"] = {"a": a.tree.tree_version, "b": b.tree.tree_version}
    return out


def _gem_rows(group: etree._Element) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """The group's gems with every choice that changes numbers; (name, 2) is a second copy."""
    rows: Dict[Tuple[str, int], Dict[str, Any]] = {}
    seen: Counter = Counter()
    for position, element in enumerate(live_gems._gems(group), start=1):  # noqa: SLF001 - same package
        info = live_gems._gem_dict(element, position)  # noqa: SLF001
        for key, attribute in (("corrupt_level", "corruptLevel"), ("global_effect_1", "enableGlobal1"),
                               ("global_effect_2", "enableGlobal2")):
            info[key] = element.get(attribute)
        for key in ("index", "gem_id", "skill_id"):
            info.pop(key)
        name = info.pop("name")
        seen[name] += 1
        rows[(name, seen[name])] = info
    return rows


_GEM_DEFAULTS = {"corrupt_level": "0", "global_effect_1": "true", "global_effect_2": "false"}


def _group_info(element: etree._Element) -> Dict[str, Any]:
    def flag(name: str, default: str) -> bool:
        return (element.get(name) or default) == "true"
    return {"enabled": flag("enabled", "true"), "label": element.get("label") or "",
            "slot": element.get("slot") or "", "in_full_dps": flag("includeInFullDPS", "false"),
            "shown_skill": live_gems._int_or_none(element.get("mainActiveSkill")) or 1,  # noqa: SLF001
            "count": element.get("groupCount") or "1",
            "weapon_sets": [n for n in (1, 2, 3) if flag(f"set{n}", "true")]}


def _gem_diff(ga: etree._Element, gb: etree._Element) -> Dict[str, Any]:
    gems_a, gems_b = _gem_rows(ga), _gem_rows(gb)
    changed = []
    for key, x in gems_a.items():
        y = gems_b.get(key)
        if y is None:
            continue
        diff = {}
        for k in sorted(set(x) | set(y)):
            one, two = (v if v not in (None, "", "nil") else _GEM_DEFAULTS.get(k) for v in (x.get(k), y.get(k)))
            if one != two:
                diff[k] = {"a": one, "b": two}
        if diff:
            changed.append({"gem": key[0], **diff})
    entry: Dict[str, Any] = {"only_in_a": [k[0] for k in gems_a if k not in gems_b],
                             "only_in_b": [k[0] for k in gems_b if k not in gems_a], "changed": changed}
    info_a, info_b = _group_info(ga), _group_info(gb)
    for k in info_a:
        if info_a[k] != info_b[k]:
            entry[k] = {"a": info_a[k], "b": info_b[k]}
    return entry


def _gems(a: Build, b: Build) -> List[Dict[str, Any]]:
    """Socket groups are paired by the gems they share (not by position), so adding a
    group in the middle does not make every later group look different."""
    groups_a, groups_b = live_gems._groups(a), live_gems._groups(b)  # noqa: SLF001 - same package
    names_a, names_b = ([{name for name, _ in _gem_rows(grp)} for grp in groups] for groups in (groups_a, groups_b))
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
        if diff["only_in_a"] or diff["only_in_b"] or diff["changed"] or len(diff) > 3:
            out.append({"group_a": i + 1, "group_b": j + 1, **diff})
    for i, grp in enumerate(groups_a):
        if i not in used_a:
            out.append({"group_a": i + 1, "only_in_a": {"label": grp.get("label") or "", "gems": [n for n, _ in _gem_rows(grp)]}})
    for j, grp in enumerate(groups_b):
        if j not in used_b:
            out.append({"group_b": j + 1, "only_in_b": {"label": grp.get("label") or "", "gems": [n for n, _ in _gem_rows(grp)]}})
    return out


def _changed(one: Dict[str, Any], two: Dict[str, Any]) -> Dict[str, Any]:
    return {name: {"a": one.get(name), "b": two.get(name)}
            for name in sorted(set(one) | set(two)) if one.get(name) != two.get(name)}


def _custom_modifiers(build: Build) -> List[Dict[str, Any]]:
    """Every block of the Configuration tab's custom modifiers."""
    return [{"title": block.get("title") or "", "enabled": (block.get("enabled") or "true") == "true",
             "text": _flat("".join(block.itertext()))}
            for block in active_config_set(build).findall("CustomModifierBlock")
            if "".join(block.itertext()).strip()]


def _party(build: Build) -> Dict[str, str]:
    section = build.document.section("Party")
    return {} if section is None else {
        child.get("name") or child.tag: _flat("".join(child.itertext())) for child in section
        if isinstance(child.tag, str) and child.tag != "ExportedBuffs" and "".join(child.itertext()).strip()}


def _stored(build: Build, section: str) -> str:
    """A section without layout and what PoB works out itself, to notice what is not compared."""
    root = build.document.section(section)
    if root is None:
        return ""

    def walk(element: etree._Element) -> str:
        children = "".join(walk(c) for c in element
                           if isinstance(c.tag, str) and c.tag not in ("Placeholder", "ExportedBuffs"))
        text = _flat(element.text or "")
        attributes = sorted((k, v) for k, v in element.attrib.items() if v not in ("", "nil"))
        return f"<{element.tag} {attributes}>{text}{children}"
    return walk(root)


def describe_diff(a: Build, b: Build, names: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What differs between build ``a`` and build ``b`` in what each has active, in plain terms.
    Empty sections are left out."""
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
                       ("gems", _gems(a, b)),
                       ("config", _changed(config_inputs(a), config_inputs(b))),
                       ("config_filled_in_by_pob", _changed(a.config.placeholders, b.config.placeholders)),
                       ("party", _changed(_party(a), _party(b)))):
        if key == "passives":
            if (value["only_in_a"] or value["only_in_b"]
                    or {"masteries", "tree_version", "reward_choices", "weapon_sets", "attribute_choices"} & set(value)):
                out[key] = value
        elif value:
            out[key] = value
    cust_a, cust_b = _custom_modifiers(a), _custom_modifiers(b)
    if cust_a != cust_b:
        out["custom_modifiers"] = {"a": cust_a, "b": cust_b}
    if a.notes.text != b.notes.text:
        out["notes_differ"] = True
    if not out:
        other = [name for name in ("Items", "Skills", "Tree", "Config", "Party") if _stored(a, name) != _stored(b, name)]
        if other:
            out["other_differences"] = {
                "sections": other,
                "note": "Everything in use that is compared here is the same, but the saved builds are not: these "
                        "sections differ, e.g. in a set that is not active or an item that is not worn."}
    out["identical"] = not out
    return out
