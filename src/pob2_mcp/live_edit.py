"""Edit operations for the live-PoB flow, applied to a parsed :class:`pob2_mcp.Build`.

These are deliberately pure: every function mutates an in-memory
:class:`~pob2_mcp.api.Build` and returns a small summary dict, so the same code can
run in a dry run, in a test, or right before :meth:`pob2_mcp.live.LiveSession.push`.
Nothing here talks to PoB or to the network.

    build = session.build()
    live_edit.set_level(build, 90)
    live_edit.set_config(build, "enemyLevel", 84)
    live_edit.set_item(build, "Helmet", item_text)
    session.push(build)          # byte-exact serialise + write + verify + save

Fingerprints
------------
:func:`fingerprint` reduces a build to the handful of values a live round trip
must preserve.  :class:`~pob2_mcp.live.LiveSession.push` compares the fingerprint of
what it sent with the fingerprint of what PoB reads back, which is what makes
"the edit was accepted" verifiable instead of assumed.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .api import Build
from .exceptions import EditError, NotFoundError
from .item_labels import Lookup, complete
from .itemtext import ItemText
from .xmlio import append_child, set_attribute, set_text_block

__all__ = [
    "CLASS_IDS",
    "ASCENDANCIES",
    "set_level",
    "set_class",
    "set_ascendancy",
    "set_config",
    "config_inputs",
    "active_config_set",
    "parse_config_value",
    "set_item",
    "remove_item",
    "equip_item",
    "fingerprint",
    "available_slots",
]

#: ``classInternalId`` per class, from PoB2's tree data
#: (docs/format-spec.md §Spec: Witch 1, Ranger 2, Duelist 3, Shadow 4,
#: Warrior 6, Sorceress 7, Huntress 8, Mercenary 9, Monk 10, Druid 11).
CLASS_IDS: Dict[str, int] = {
    "Witch": 1,
    "Ranger": 2,
    "Duelist": 3,
    "Shadow": 4,
    "Warrior": 6,
    "Sorceress": 7,
    "Huntress": 8,
    "Mercenary": 9,
    "Monk": 10,
    "Druid": 11,
}

#: Ascendancy -> (class, ascendClassId, ascendancyInternalId).
#: Only combinations observed in PoB2-written fixtures (fixtures/*.xml) are
#: listed; anything else must pass explicit ids instead of being guessed.
ASCENDANCIES: Dict[str, Tuple[str, int, str]] = {
    "Deadeye": ("Ranger", 1, "Ranger1"),
    "Pathfinder": ("Ranger", 2, "Ranger3"),
    "Assassin": ("Shadow", 1, "Shadow1"),
    "Infernalist": ("Witch", 1, "Witch1"),
    "Invoker": ("Monk", 2, "Monk2"),
    "Oracle": ("Druid", 1, "Druid1"),
    "Stormweaver": ("Sorceress", 1, "Sorceress1"),
    "Titan": ("Warrior", 1, "Warrior1"),
    "Witchhunter": ("Mercenary", 2, "Mercenary2"),
    "Amazon": ("Huntress", 1, "Huntress1"),
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _touch(build: Build) -> None:
    """Mark the build dirty and drop its cached model (same package internal)."""
    build._touch()  # noqa: SLF001 - documented internal of pob2_mcp.api.Build


def _canonical_class(name: str) -> str:
    lowered = name.strip().lower()
    for known in CLASS_IDS:
        if known.lower() == lowered:
            return known
    raise EditError(
        f"unknown class {name!r}; known classes: {', '.join(sorted(CLASS_IDS))}"
    )


def _spec(build: Build) -> etree._Element:
    """Active tree spec element (same package: uses the handle's own resolver)."""
    return build.tree._active_spec_element()  # noqa: SLF001 - documented internal


def available_slots(build: Build) -> List[str]:
    """Slot names the active item set knows about, and the jewel sockets with a jewel."""
    return sorted(set(build.items.slots()) | set(build.items.jewel_sockets()))


def _require_slot(build: Build, slot: str) -> None:
    slots = build.items.slots()
    node = build.items.jewel_node(slot)
    if node is not None:
        if node not in build.tree.nodes():
            raise EditError(f"passive {node} is not taken, so a jewel in {slot!r} would do nothing; allocate it first")
        return
    if slot in slots:
        return
    near = ", ".join(sorted(slots)[:6])
    raise EditError(
        f"unknown item slot {slot!r}; known slots include: {near} ... "
        f"({len(slots)} total). A jewel socket on the passive tree is 'Jewel <passive id>', e.g. 'Jewel 20785'"
    )


def _item_label(handle: Any) -> str:
    if handle is None:
        return "empty"
    parsed = handle.parsed
    name = handle.name or handle.base_type or "?"
    rarity = parsed.rarity or "?"
    return f"{rarity} {name}"


# ---------------------------------------------------------------------------
# character level / class
# ---------------------------------------------------------------------------
def set_level(build: Build, level: int, *, auto_mode: bool = False) -> Dict[str, Any]:
    """Set the character level.

    PoB ignores the level while ``characterLevelAutoMode`` is on (it derives the
    level from the gear), so by default the flag is pinned to ``false`` — pass
    ``auto_mode=True`` to leave it alone.
    """
    old = build.meta.level
    build.meta.level = int(level)  # validates 1..100
    if not auto_mode:
        build.meta.character_level_auto_mode = False
    _touch(build)
    return {"field": "level", "old": old, "new": build.meta.level}


def set_class(
    build: Build,
    class_name: str,
    *,
    ascendancy: Optional[str] = None,
) -> Dict[str, Any]:
    """Change the class (and, optionally, the ascendancy) of the active spec."""
    canonical = _canonical_class(class_name)
    class_id = CLASS_IDS[canonical]
    old_class = build.meta.class_name
    old_ascendancy = build.meta.ascendancy

    build.meta.class_name = canonical
    spec = _spec(build)
    set_attribute(spec, "classId", class_id)
    set_attribute(spec, "classInternalId", class_id)

    if ascendancy:
        _apply_ascendancy(build, canonical, ascendancy, spec)
    else:
        set_attribute(spec, "ascendClassId", 0)
        set_attribute(spec, "ascendancyInternalId", "")
        build.meta.ascendancy = "None"
    _touch(build)
    return {
        "field": "class",
        "old": old_class,
        "new": canonical,
        "old_ascendancy": old_ascendancy,
        "ascendancy": build.meta.ascendancy,
    }


def set_ascendancy(
    build: Build,
    name: str,
    *,
    ascend_class_id: Optional[int] = None,
    internal_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Set the ascendancy, using the evidence-backed table unless ids are given."""
    old = build.meta.ascendancy
    spec = _spec(build)
    _apply_ascendancy(build, build.meta.class_name, name, spec,
                      ascend_class_id=ascend_class_id, internal_id=internal_id)
    _touch(build)
    return {"field": "ascendancy", "old": old, "new": build.meta.ascendancy}


def _apply_ascendancy(
    build: Build,
    class_name: str,
    name: str,
    spec: etree._Element,
    *,
    ascend_class_id: Optional[int] = None,
    internal_id: Optional[str] = None,
) -> None:
    label = name
    if ascend_class_id is None and internal_id is None:
        match = next(
            (key for key in ASCENDANCIES if key.lower() == name.strip().lower()), None
        )
        if match is None:
            raise EditError(
                f"unknown ascendancy {name!r}; known: {', '.join(sorted(ASCENDANCIES))}. "
                "Pass explicit ascend_class_id/internal_id for anything else."
            )
        table_class, resolved_id, resolved_internal = ASCENDANCIES[match]
        label = match
        if class_name and table_class.lower() != class_name.lower():
            raise EditError(
                f"ascendancy {match!r} belongs to {table_class}, not {class_name}; "
                f"set --class {table_class} first (or change both)."
            )
    elif ascend_class_id is None or internal_id is None:
        raise EditError("pass both ascend_class_id and internal_id, or neither")
    else:
        resolved_id, resolved_internal = int(ascend_class_id), internal_id

    set_attribute(spec, "ascendClassId", resolved_id)
    set_attribute(spec, "ascendancyInternalId", resolved_internal)
    build.meta.ascendancy = label


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
_INPUT_VALUE_ATTRS = ("number", "boolean", "string")


def parse_config_value(raw: str) -> Any:
    """``84`` -> 84, ``1.5`` -> 1.5, ``true``/``false`` -> True/False, else the string."""
    text = raw.strip()
    lowered = text.lower()
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return raw


def _config_section(build: Build) -> etree._Element:
    """The ``<Config>`` element (created in canonical order when absent)."""
    return build.document.ensure_section("Config")


def active_config_set(build: Build) -> etree._Element:
    """``<ConfigSet>`` currently selected by ``<Config activeConfigSet>``."""
    config = _config_section(build)
    active = config.get("activeConfigSet") or "1"
    sets = [child for child in config if child.tag == "ConfigSet"]
    for element in sets:
        if (element.get("id") or "") == active:
            return element
    if sets:
        return sets[0]
    element = append_child(config, etree.Element("ConfigSet"))
    element.set("id", active)
    element.set("title", "Default")
    _touch(build)
    return element


def _find_input(config_set: etree._Element, name: str) -> Optional[etree._Element]:
    for child in config_set:
        if child.tag == "Input" and child.get("name") == name:
            return child
    return None


def _typed_input(element: Optional[etree._Element]) -> Any:
    if element is None:
        return None
    if "number" in element.attrib:
        raw = element.get("number") or ""
        try:
            return int(raw)
        except ValueError:
            try:
                return float(raw)
            except ValueError:
                return raw
    if "boolean" in element.attrib:
        return (element.get("boolean") or "").lower() == "true"
    return element.get("string")


def config_inputs(build: Build) -> Dict[str, Any]:
    """User-set ``<Input>`` values of the active config set (not placeholders)."""
    config_set = active_config_set(build)
    return {
        child.get("name"): _typed_input(child)
        for child in config_set
        if child.tag == "Input" and child.get("name")
    }


def add_custom_mods(build: Build, lines: Sequence[str]) -> None:
    """Add a block of custom modifiers to the Configuration tab, keeping those already there."""
    config_set = active_config_set(build)
    # builds saved by older PoB versions have one text instead, which PoB reads only without blocks
    old = _find_input(config_set, "customMods")
    texts = [("Default", old.get("string"))] if old is not None and (old.get("string") or "").strip() and not any(
        "".join(b.itertext()).strip() for b in config_set.findall("CustomModifierBlock")) else []
    for title, text in [*texts, (_OWN_BLOCK, "\n".join(lines))]:
        block = append_child(config_set, etree.Element("CustomModifierBlock"))
        block.set("enabled", "true")
        block.set("title", title)
        set_text_block(block, text)
    _touch(build)


#: names a config change can use for the custom modifiers: PoB's old one, and list_config's
CUSTOM_MODS = ("customMods", "customModifiers", "custom_modifiers")
_OWN_BLOCK = "pob2-mcp"


def set_custom_mods(build: Build, value: Any) -> Dict[str, Any]:
    """Set our own block of custom modifiers (one modifier per line, or a list of them); None or
    an empty text removes it. The blocks the player typed stay as they are."""
    lines = value if isinstance(value, (list, tuple)) else str(value or "").splitlines()
    lines = [str(line).strip() for line in lines if str(line).strip()]
    config_set = active_config_set(build)
    old: List[str] = []
    for block in config_set.findall("CustomModifierBlock"):
        if block.get("title") == _OWN_BLOCK:
            old += [line.strip() for line in "".join(block.itertext()).splitlines() if line.strip()]
            config_set.remove(block)
    if lines:
        add_custom_mods(build, lines)
    _touch(build)
    summary: Dict[str, Any] = {"field": "config.customMods", "old": old or None, "new": lines or None}
    kept = [block.get("title") or "Default" for block in config_set.findall("CustomModifierBlock")
            if block.get("title") != _OWN_BLOCK and "".join(block.itertext()).strip()]
    if kept:
        summary["other_blocks_kept"] = kept
    return summary


def set_config(build: Build, name: str, value: Any) -> Dict[str, Any]:
    """Set a config **input** in the active config set.

    PoB2 distinguishes user inputs (``<Input name=... number|boolean|string=...>``)
    from derived placeholders (``<Placeholder ...>``): placeholders are values
    PoB recalculates every frame (``enemyLevel`` is derived from the enemy
    preset, for example), so writing one has no lasting effect.  This function
    always writes an ``<Input>``.
    """
    if not name:
        raise EditError("config name must not be empty")
    if name in CUSTOM_MODS:
        return set_custom_mods(build, value)
    config_set = active_config_set(build)
    element = _find_input(config_set, name)
    if value is None:  # back to PoB's own value
        old = _typed_input(element)
        if element is not None:
            config_set.remove(element)
            _touch(build)
        return {"field": f"config.{name}", "old": old, "new": None}
    if element is None:
        element = append_child(config_set, etree.Element("Input"))
        element.set("name", name)
    old = _typed_input(element)
    for key in _INPUT_VALUE_ATTRS:
        element.attrib.pop(key, None)
    if isinstance(value, bool):
        element.set("boolean", "true" if value else "false")
    elif isinstance(value, float):
        element.set("number", f"{value:g}")
    elif isinstance(value, int):
        element.set("number", str(value))
    else:
        element.set("string", str(value))
    _touch(build)
    return {
        "field": f"config.{name}",
        "old": old,
        "new": _typed_input(element),
        "created": old is None,
    }


# ---------------------------------------------------------------------------
# items
# ---------------------------------------------------------------------------
_RARITY_LINE = re.compile(r"^Rarity:\s*\w+", re.MULTILINE)


def _validate_item_text(text: str) -> ItemText:
    """PoB's own item parser starts at ``Rarity:``; anything else is not an item."""
    if not text or not text.strip():
        raise EditError("item text is empty")
    if not _RARITY_LINE.search(text):
        raise EditError(
            "item text has no 'Rarity: <rarity>' line; copy the item exactly as PoB "
            "shows it (Ctrl+C on the item in game or in PoB's item tab)"
        )
    parsed = ItemText(text)
    if not parsed.rarity:
        raise EditError("item text has no 'Rarity:' line; paste the item as PoB shows it")
    return parsed


def item_originals(build: Build, slot: str) -> List[str]:
    """The build's item texts, the one in *slot* first: where a retyped item's labels come from."""
    worn = build.items.get_item(slot)
    texts = [item.raw_text for item in build.items.items()]
    return ([worn.raw_text] if worn is not None else []) + texts


def set_item(build: Build, slot: str, item_text: str, lookup: Optional[Lookup] = None) -> Dict[str, Any]:
    """Put *item_text* into *slot*, replacing whatever was there.

    Labels and rolls the text lost are put back first (see :mod:`pob2_mcp.item_labels`);
    ``item_text`` in the summary says which, and what PoB will count differently."""
    _require_slot(build, slot)
    _validate_item_text(item_text)
    item_text, notes = complete(item_text, item_originals(build, slot), lookup)
    existing = build.items.get_item(slot)
    old = _item_label(existing)
    shared = existing is not None and build.items.uses(existing.id) > 1
    if existing is not None and not shared:
        existing.raw_text = item_text  # keeps the item id and slot assignment
        handle = existing
    else:
        handle = build.items.add_item(item_text, slot=slot)
        if shared:
            _hand_over_granted(build, slot, existing.id, handle.id)
    _touch(build)
    summary = {"field": f"item.{slot}", "old": old, "new": _item_label(handle), "slot": slot}
    if notes:
        summary["item_text"] = notes
    if shared:
        summary["note"] = _STAYS
    return summary


#: said when an item left a slot but not the build
_STAYS = "the old item stays in the build: another slot, item set or passive tree uses it"


def _hand_over_granted(build: Build, slot: str, old_id: str, new_id: str) -> None:
    """Let the skill groups the old item granted in *slot* belong to the new one. PoB finds them by
    the item's id and name, and drops a group it cannot find, with the supports the player put in."""
    for group in build.skills.groups():
        source = group.element.get("source") or ""
        if group.element.get("slot") == slot and source.startswith(f"Item:{old_id}:"):
            group.element.set("source", f"Item:{new_id}:" + source.split(":", 2)[2])


def flask_states(build: Build) -> Dict[str, bool]:
    """Flask and charm slots with an item in them, and whether each is switched on."""
    return {slot.get("name", ""): slot.get("active") == "true"
            for slot in build.items._active_set_element()  # noqa: SLF001 - same package
            if slot.tag == "Slot" and slot.get("name", "").startswith(("Flask ", "Charm "))
            and slot.get("itemId", "0") not in ("", "0")}


def set_flask(build: Build, slot: str, active: bool) -> Dict[str, Any]:
    """Switch the flask or charm in *slot* on or off (the tick box next to it in PoB)."""
    worn = flask_states(build)
    name = next((known for known in worn if known.lower() == str(slot).strip().lower()), None)
    if name is None:
        raise EditError(f"no flask or charm in slot {slot!r}; worn: {', '.join(worn) or 'none'}")
    for element in build.items._active_set_element():  # noqa: SLF001 - same package
        if element.tag == "Slot" and element.get("name") == name:
            if active:
                element.set("active", "true")
            else:
                element.attrib.pop("active", None)  # as PoB writes it
    _touch(build)
    return {"field": name, "old": worn[name], "new": bool(active)}


def equip_item(build: Build, slot: str, item_id: Any) -> Dict[str, Any]:
    """Wear the stored item *item_id* in *slot*. The item that was there stays in the
    build's item list (nothing is overwritten)."""
    _require_slot(build, slot)
    handle = build.items.get_item_by_id(str(item_id))
    if handle is None:
        raise NotFoundError(f"the build has no item with id {item_id}")
    old = _item_label(build.items.get_item(slot))
    build.items.assign(slot, handle)
    _touch(build)
    return {"field": f"item.{slot}", "old": old, "new": _item_label(handle), "slot": slot, "item_id": handle.id}


def remove_item(build: Build, slot: str) -> Dict[str, Any]:
    """Empty *slot* and drop its item from the build, unless something else there uses it."""
    _require_slot(build, slot)
    existing = build.items.get_item(slot)
    if existing is None:
        raise NotFoundError(f"slot {slot!r} is already empty")
    old = _item_label(existing)
    build.items.remove_item(slot)
    _touch(build)
    summary = {"field": f"item.{slot}", "old": old, "new": "empty", "slot": slot}
    if build.items.get_item_by_id(existing.id) is not None:
        summary["note"] = _STAYS
    return summary


# ---------------------------------------------------------------------------
# fingerprint
# ---------------------------------------------------------------------------
def _item_sort_key(pair: Sequence[Any]) -> Tuple[int, str]:
    ident = str(pair[0])
    return (int(ident) if ident.isdigit() else 0, ident)


def fingerprint(build: Build) -> Dict[str, Any]:
    """The values a live round trip must preserve, as plain JSON-able data."""
    items = [[item.id, item.name or item.base_type] for item in build.items.items()]
    items.sort(key=_item_sort_key)
    gems: List[List[Any]] = []
    for group in build.skills.groups():
        for gem in group.gems:
            gems.append([gem.name, gem.level, gem.quality])
    return {
        "level": build.meta.level,
        "class": build.meta.class_name,
        "ascendancy": build.meta.ascendancy or "None",
        "nodes": sorted(build.tree.nodes()),  # PoB saves them in its own order
        "items": items,
        "slots": build.items.slots(),
        "jewels": build.items.jewel_sockets(taken_only=True),
        "config_inputs": config_inputs(build),
        "config": build.config.placeholders,
        "gems": gems,
    }
