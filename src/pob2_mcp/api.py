"""High level, editable API for PoB2 builds.

``Build`` wraps a :class:`~pob2_mcp.xmlio.Document` and exposes typed handles for
every section.  Edits mutate the underlying XML immediately, so they survive
serialization and only the intended bytes change::

    build = pob2_mcp.Build.load("build.xml")
    build.get_item("Helmet").mods.add("+50 to maximum Life")
    build.tree.allocate(50459)
    build.skills.main.replace_gem("Ice Shot", "Lightning Arrow")
    build.save(backup=True)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Union

from lxml import etree

from .constants import BOOLEAN_ATTRIBUTES
from .exceptions import EditError, NotFoundError
from .itemtext import MOD_KINDS, ItemText
from .models import BuildModel
from .parser import model_from_document
from .xmlio import Document, append_child, insert_child_after, set_attribute, set_text_block

__all__ = [
    "Build",
    "BuildEditor",
    "ItemHandle",
    "ItemModsHandle",
    "ItemsHandle",
    "SetupHandle",
    "GemHandle",
    "SkillsHandle",
    "TreeHandle",
    "ConfigHandle",
    "NotesHandle",
    "MetaHandle",
]

PathLike = Union[str, Path]


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)


class _Handle:
    """Base class for section handles."""

    section: str = ""

    def __init__(self, build: "Build") -> None:
        self._build = build

    @property
    def element(self) -> etree._Element:
        return self._build._doc.ensure_section(self.section)

    def _touch(self) -> None:
        self._build._touch()

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.element.get(name, default)

    def set(self, name: str, value: Any) -> None:
        set_attribute(self.element, name, None if value is None else _stringify(value))
        self._touch()


# --------------------------------------------------------------------------
# Build metadata
# --------------------------------------------------------------------------
class MetaHandle(_Handle):
    section = "Build"

    @property
    def level(self) -> int:
        raw = self.get("level", "1") or "1"
        try:
            return int(raw)
        except ValueError:
            return 1

    @level.setter
    def level(self, value: int) -> None:
        if not 1 <= int(value) <= 100:
            raise EditError(f"character level must be 1..100, got {value}")
        self.set("level", int(value))

    @property
    def class_name(self) -> str:
        return self.get("className", "") or ""

    @class_name.setter
    def class_name(self, value: str) -> None:
        self.set("className", value)

    @property
    def ascendancy(self) -> str:
        return self.get("ascendClassName", "None") or "None"

    @ascendancy.setter
    def ascendancy(self, value: str) -> None:
        self.set("ascendClassName", value)

    @property
    def target_version(self) -> str:
        return self.get("targetVersion", "0_1") or "0_1"

    @target_version.setter
    def target_version(self, value: str) -> None:
        self.set("targetVersion", value)

    @property
    def view_mode(self) -> str:
        return self.get("viewMode", "TREE") or "TREE"

    @view_mode.setter
    def view_mode(self, value: str) -> None:
        self.set("viewMode", value)

    @property
    def main_socket_group(self) -> int:
        raw = self.get("mainSocketGroup", "1") or "1"
        try:
            return int(raw)
        except ValueError:
            return 1

    @main_socket_group.setter
    def main_socket_group(self, value: int) -> None:
        self.set("mainSocketGroup", int(value))

    @property
    def character_level_auto_mode(self) -> bool:
        return (self.get("characterLevelAutoMode", "true") or "true").lower() == "true"

    @character_level_auto_mode.setter
    def character_level_auto_mode(self, value: bool) -> None:
        self.set("characterLevelAutoMode", bool(value))

    @property
    def attributes(self) -> Dict[str, str]:
        return {str(k): v for k, v in self.element.attrib.items()}

    def stat(self, name: str, default: Optional[str] = None) -> Optional[str]:
        for stat in self.element.findall("PlayerStat"):
            if stat.get("stat") == name:
                return stat.get("value")
        return default

    def set_stat(self, name: str, value: Any) -> None:
        for stat in self.element.findall("PlayerStat"):
            if stat.get("stat") == name:
                set_attribute(stat, "value", _stringify(value))
                self._touch()
                return
        stat = etree.SubElement(self.element, "PlayerStat")
        stat.set("stat", name)
        stat.set("value", _stringify(value))
        self._touch()

    @property
    def buffs(self) -> Dict[str, List[str]]:
        buffs = self.element.find("Buffs")
        if buffs is None:
            return {"buffList": [], "combatList": [], "curseList": []}
        return {
            name: [part.strip() for part in (buffs.get(name, "") or "").split(",") if part.strip()]
            for name in ("buffList", "combatList", "curseList")
        }

    def set_buffs(self, *, buff_list: Optional[List[str]] = None,
                  combat_list: Optional[List[str]] = None,
                  curse_list: Optional[List[str]] = None) -> None:
        buffs = self.element.find("Buffs")
        if buffs is None:
            buffs = etree.SubElement(self.element, "Buffs")
            buffs.set("buffList", "")
            buffs.set("combatList", "")
            buffs.set("curseList", "")
        for name, values in (
            ("buffList", buff_list),
            ("combatList", combat_list),
            ("curseList", curse_list),
        ):
            if values is not None:
                buffs.set(name, ",".join(values))
        self._touch()


# --------------------------------------------------------------------------
# Calcs
# --------------------------------------------------------------------------
class CalcsHandle(_Handle):
    section = "Calcs"

    def inputs(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for element in self.element.findall("Input"):
            name = element.get("name", "")
            if name:
                for key in ("number", "string", "boolean"):
                    if key in element.attrib:
                        result[name] = element.get(key)
                        break
        return result

    def set_input(self, name: str, value: Any) -> None:
        for element in self.element.findall("Input"):
            if element.get("name") == name:
                for key in ("number", "string", "boolean"):
                    element.attrib.pop(key, None)
                key = "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string"
                set_attribute(element, key, _stringify(value))
                self._touch()
                return
        element = append_child(self.element, etree.Element("Input"))
        element.set("name", name)
        key = "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string"
        set_attribute(element, key, _stringify(value))
        self._touch()

    @property
    def sections(self) -> List[Dict[str, str]]:
        return [dict(element.attrib) for element in self.element.findall("Section")]


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------
class ItemModsHandle:
    """View over an item's modifier lines."""

    def __init__(self, item: "ItemHandle") -> None:
        self._item = item

    def _parsed(self) -> ItemText:
        return ItemText(self._item.raw_text)

    def _commit(self, parsed: ItemText) -> None:
        self._item._set_text(parsed.to_text())

    def add(self, text: str, kind: str = "explicit") -> str:
        parsed = self._parsed()
        parsed.add_mod(text, kind)
        self._commit(parsed)
        return text

    def remove(self, text: str, kind: Optional[str] = None) -> bool:
        parsed = self._parsed()
        removed = parsed.remove_mod(text, kind)
        if removed:
            self._commit(parsed)
        return removed

    def set(self, lines: List[str], kind: str = "explicit") -> None:
        parsed = self._parsed()
        parsed.set_mods(lines, kind)
        self._commit(parsed)

    def list(self, kind: Optional[str] = None) -> List[str]:
        return self._parsed().mods(kind)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._parsed().all_mods())

    def __len__(self) -> int:
        return len(self._parsed().all_mods())

    def __contains__(self, text: object) -> bool:
        return any(line == text for _, line in self)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"ItemModsHandle({len(self)} mods)"


class ItemHandle:
    """An ``<Item>`` element plus its parsed item text."""

    def __init__(self, items: "ItemsHandle", element: etree._Element) -> None:
        self._items = items
        self._element = element
        self.mods = ItemModsHandle(self)

    @property
    def element(self) -> etree._Element:
        return self._element

    @property
    def id(self) -> str:
        return self._element.get("id", "")

    @property
    def raw_text(self) -> str:
        return self._element.text or ""

    @raw_text.setter
    def raw_text(self, value: str) -> None:
        self._set_text(value)

    def _set_text(self, text: str) -> None:
        if not text.endswith("\n"):
            text += "\n"
        self._element.text = text
        self._items._touch()

    @property
    def parsed(self) -> ItemText:
        return ItemText(self.raw_text)

    @property
    def rarity(self) -> str:
        return self.parsed.rarity

    @property
    def name(self) -> str:
        return self.parsed.name

    @property
    def base_type(self) -> str:
        return self.parsed.base_type

    @property
    def item_level(self) -> Optional[int]:
        value = self.parsed.property("Item Level")
        if value is None:
            return None
        digits = "".join(ch for ch in value if ch.isdigit())
        return int(digits) if digits else None

    @property
    def quality(self) -> Optional[int]:
        value = self.parsed.property("Quality")
        if value is None:
            return None
        digits = "".join(ch for ch in value if ch.isdigit())
        return int(digits) if digits else None

    def get_property(self, key: str) -> Optional[str]:
        return self.parsed.property(key)

    def set_property(self, key: str, value: Any) -> None:
        parsed = self.parsed
        replacement = f"{key}: {_stringify(value)}"
        for block in parsed.blocks:
            for index, line in enumerate(block.lines):
                if line.strip().lower().startswith(key.lower() + ":"):
                    block.lines[index] = replacement
                    self._set_text(parsed.to_text())
                    return
        target = next((b for b in parsed.blocks if b.kind == "properties"), None)
        if target is None:
            target = parsed._create_block("properties")  # noqa: SLF001 - internal by design
        target.lines.append(replacement)
        self._set_text(parsed.to_text())

    @property
    def slot(self) -> Optional[str]:
        parent = self._element.getparent()
        if parent is None:
            return None
        for slot in parent.findall("Slot"):
            if slot.get("itemId") == self.id:
                return slot.get("name")
        return next((slot for slot, item_id in self._items.jewel_sockets().items() if item_id == self.id), None)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"<ItemHandle id={self.id!r} {self.rarity} {self.name or self.base_type!r}>"


class ItemsHandle(_Handle):
    section = "Items"

    # -- item sets ------------------------------------------------------
    @property
    def item_sets(self) -> List[etree._Element]:
        return self.element.findall("ItemSet")

    def _active_set_element(self) -> etree._Element:
        sets = self.item_sets
        active = self.get("activeItemSet", "1")
        for item_set in sets:
            if item_set.get("id") == active:
                return item_set
        if sets:
            return sets[0]
        item_set = append_child(self.element, etree.Element("ItemSet"))
        item_set.set("id", active or "1")
        item_set.set("title", "Default")
        item_set.set("weaponSet", self.get("weaponSet", "1") or "1")
        self._touch()
        return item_set

    def _resolve_set(self, item_set: Optional[Union[str, etree._Element]]) -> etree._Element:
        if item_set is None:
            return self._active_set_element()
        if isinstance(item_set, etree._Element):
            return item_set
        for element in self.item_sets:
            if element.get("id") == str(item_set) or element.get("title") == item_set:
                return element
        raise NotFoundError(f"item set not found: {item_set}")

    def slots(self, item_set: Optional[Union[str, etree._Element]] = None) -> Dict[str, str]:
        element = self._resolve_set(item_set)
        return {
            slot.get("name", ""): slot.get("itemId", "0")
            for slot in element.findall("Slot")
        }

    # -- jewel sockets --------------------------------------------------
    # PoB calls the socket at passive N the slot "Jewel N", but saves its jewel with the
    # passive tree (<Spec><Sockets><Socket nodeId itemId>), not with the item set.
    @staticmethod
    def jewel_node(slot_name: str) -> Optional[int]:
        """The passive a "Jewel N" slot belongs to; None for every other slot."""
        match = re.fullmatch(r"\s*jewel\s+(\d+)\s*", str(slot_name), re.IGNORECASE)
        return int(match.group(1)) if match else None

    def _socket_elements(self) -> List[etree._Element]:
        spec = self._build.tree._active_spec_element()  # noqa: SLF001 - same module
        sockets = spec.find("Sockets")
        return [] if sockets is None else sockets.findall("Socket")

    def jewel_sockets(self, taken_only: bool = False) -> Dict[str, str]:
        """Jewels in the active passive tree: slot name ("Jewel 20785") -> item id. PoB skips a
        socket whose item no longer exists, so those are left out. ``taken_only``: only sockets
        whose passive is allocated; a jewel in another socket does nothing."""
        stored = {item.get("id") for item in self._all_item_elements()}
        taken = set(self._build.tree.nodes()) if taken_only else set()
        out: Dict[str, str] = {}
        for socket in self._socket_elements():
            node, item_id = socket.get("nodeId") or "", socket.get("itemId") or "0"
            if node.isdigit() and item_id in stored and (not taken_only or int(node) in taken):
                out[f"Jewel {node}"] = item_id
        return out

    def worn(self) -> Dict[str, str]:
        """Every slot with an item in it, tree jewels in taken sockets included."""
        stored = {item.get("id") for item in self._all_item_elements()}
        out = {slot: item_id for slot, item_id in self.slots().items() if item_id in stored}
        out.update(self.jewel_sockets(taken_only=True))
        return out

    def active_weapon_set(self) -> int:
        """The number of the weapon set PoB shows for the active item set."""
        item_set = self._active_set_element()
        number = item_set.get("weaponSet") or ""
        return int(number) if number.isdigit() else 2 if item_set.get("useSecondWeaponSet") == "true" else 1

    def stored(self) -> List[Dict[str, Any]]:
        """Items the build keeps but does not wear now: ``id``, the item, and ``in_item_sets``
        (item set name -> slot) for those another item set wears."""
        worn = set(self.worn().values())
        active = self._active_set_element()
        out = []
        for element in self._all_item_elements():
            item_id = element.get("id", "")
            if item_id in worn:
                continue
            sets = {}
            for item_set in self.item_sets:
                if item_set is active:
                    continue
                slots = [s.get("name", "") for s in item_set.findall("Slot") if s.get("itemId") == item_id]
                if slots:
                    sets[item_set.get("title") or f"item set {item_set.get('id')}"] = ", ".join(slots)
            entry: Dict[str, Any] = {"id": item_id, "item": ItemHandle(self, element)}
            if sets:
                entry["in_item_sets"] = sets
            out.append(entry)
        return out

    def _set_socket(self, node: int, item_id: str) -> bool:
        """Put an item in a jewel socket ("0" empties it); whether the socket held an entry."""
        for socket in self._socket_elements():
            if socket.get("nodeId") == str(node):
                socket.set("itemId", item_id)
                self._touch()
                return True
        if item_id != "0":
            spec = self._build.tree._active_spec_element()  # noqa: SLF001 - same module
            sockets = spec.find("Sockets")
            if sockets is None:
                sockets = append_child(spec, etree.Element("Sockets"))
            socket = append_child(sockets, etree.Element("Socket"))
            socket.set("nodeId", str(node))
            socket.set("itemId", item_id)
            self._touch()
        return False

    def _all_item_elements(self) -> List[etree._Element]:
        """Every ``<Item>`` in this section.

        PoB writes ``<Item>`` elements as direct children of ``<Items>`` (siblings
        of ``<ItemSet>``); ``Classes/ItemsTab.lua:Load`` only reads them there.
        Items nested inside an ``<ItemSet>`` are still recognised so older
        documents produced by this library keep loading.
        """
        found = list(self.element.findall("Item"))
        for item_set in self.element.findall("ItemSet"):
            found.extend(item_set.findall("Item"))
        return found

    def items(self, item_set: Optional[Union[str, etree._Element]] = None) -> List[ItemHandle]:
        return [ItemHandle(self, item) for item in self._all_item_elements()]

    def get_item(self, slot_name: str, item_set: Optional[Union[str, etree._Element]] = None) -> Optional[ItemHandle]:
        node = self.jewel_node(slot_name)
        if node is not None:
            item_id = self.jewel_sockets().get(f"Jewel {node}")
            return self.get_item_by_id(item_id) if item_id else None
        element = self._resolve_set(item_set)
        for slot in element.findall("Slot"):
            if slot.get("name") == slot_name and slot.get("itemId") not in (None, "", "0"):
                for item in self._all_item_elements():
                    if item.get("id") == slot.get("itemId"):
                        return ItemHandle(self, item)
        return None

    def get_item_by_id(self, item_id: str, item_set: Optional[Union[str, etree._Element]] = None) -> Optional[ItemHandle]:
        for item in self._all_item_elements():
            if item.get("id") == str(item_id):
                return ItemHandle(self, item)
        return None

    def _next_id(self, element: Optional[etree._Element] = None) -> str:
        used = []
        for item in self._all_item_elements():
            try:
                used.append(int(item.get("id", "0")))
            except ValueError:
                continue
        return str(max(used, default=0) + 1)

    def add_item(self, raw_text: str, slot: Optional[str] = None,
                 item_set: Optional[Union[str, etree._Element]] = None) -> ItemHandle:
        # Items belong to <Items>, not to the <ItemSet> that assigns them to slots.
        item = etree.Element("Item")
        item.set("id", self._next_id())
        item.text = raw_text if raw_text.endswith("\n") else raw_text + "\n"
        append_child(self.element, item)
        handle = ItemHandle(self, item)
        if slot:
            self.assign(slot, handle, item_set=item_set)
        self._touch()
        return handle

    def assign(self, slot_name: str, item: ItemHandle, *,
               item_set: Optional[Union[str, etree._Element]] = None) -> None:
        node = self.jewel_node(slot_name)
        if node is not None:
            self._set_socket(node, item.id)
            return
        element = self._resolve_set(item_set)
        for slot in element.findall("Slot"):
            if slot.get("name") == slot_name:
                slot.set("itemId", item.id)
                self._touch()
                return
        slot = append_child(element, etree.Element("Slot"))
        slot.set("itemId", item.id)
        slot.set("itemPbURL", "")
        slot.set("name", slot_name)
        self._touch()

    def uses(self, item_id: str) -> int:
        """How many slots hold the item, in all item sets, plus the jewel sockets of all passive
        trees: PoB keeps an item once, and every set or tree that has it points at it."""
        places = [slot for item_set in self.item_sets for slot in item_set.findall("Slot")]
        places += self._build.tree.element.iterfind("Spec/Sockets/Socket")
        return sum(place.get("itemId") == str(item_id) for place in places)

    def clear_slot(self, slot_name: str, *,
                   item_set: Optional[Union[str, etree._Element]] = None) -> bool:
        node = self.jewel_node(slot_name)
        if node is not None:
            return self._set_socket(node, "0")
        element = self._resolve_set(item_set)
        for slot in element.findall("Slot"):
            if slot.get("name") == slot_name:
                slot.set("itemId", "0")
                self._touch()
                return True
        return False

    def remove_item(self, slot_name: str, *,
                    item_set: Optional[Union[str, etree._Element]] = None) -> bool:
        """Empty the slot. The item leaves the build too, unless another slot, item set or
        passive tree has it."""
        element = self._resolve_set(item_set)
        node = self.jewel_node(slot_name)
        item_id = self.jewel_sockets().get(f"Jewel {node}") if node is not None else None
        if item_id:
            self._set_socket(node, "0")
        for slot in element.findall("Slot"):
            if slot.get("name") == slot_name:
                item_id = slot.get("itemId")
                slot.set("itemId", "0")
        if not item_id or item_id == "0":
            return False
        for item in self._all_item_elements():
            if item.get("id") == item_id:
                if not self.uses(item_id):
                    parent = item.getparent()
                    (parent if parent is not None else self.element).remove(item)
                self._touch()
                return True
        return False

    def rune_slots(self, item_set: Optional[Union[str, etree._Element]] = None) -> Dict[str, str]:
        element = self._resolve_set(item_set)
        return {rune.get("slotName", ""): rune.get("runeName", "None")
                for rune in element.findall("RuneSlot")}

    def set_rune(self, slot_name: str, rune_name: str, *,
                 item_set: Optional[Union[str, etree._Element]] = None) -> None:
        element = self._resolve_set(item_set)
        for rune in element.findall("RuneSlot"):
            if rune.get("slotName") == slot_name:
                rune.set("runeName", rune_name)
                self._touch()
                return
        rune = append_child(element, etree.Element("RuneSlot"))
        rune.set("runeName", rune_name)
        rune.set("slotName", slot_name)
        self._touch()


# --------------------------------------------------------------------------
# Skills
# --------------------------------------------------------------------------
class GemHandle:
    def __init__(self, setup: "SetupHandle", element: etree._Element) -> None:
        self._setup = setup
        self._element = element

    @property
    def element(self) -> etree._Element:
        return self._element

    def _get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self._element.get(name, default)

    def _set(self, name: str, value: Any) -> None:
        set_attribute(self._element, name, _stringify(value))
        self._setup._touch()

    @property
    def name(self) -> str:
        return self._get("nameSpec") or self._get("skillId") or self._get("gemId") or ""

    @property
    def skill_id(self) -> str:
        return self._get("skillId") or ""

    @property
    def gem_id(self) -> str:
        return self._get("gemId") or ""

    @property
    def level(self) -> int:
        try:
            return int(self._get("level", "20") or 20)
        except ValueError:
            return 20

    @level.setter
    def level(self, value: int) -> None:
        self._set("level", int(value))

    @property
    def quality(self) -> int:
        try:
            return int(self._get("quality", "0") or 0)
        except ValueError:
            return 0

    @quality.setter
    def quality(self, value: int) -> None:
        self._set("quality", int(value))

    @property
    def enabled(self) -> bool:
        return (self._get("enabled", "true") or "true").lower() == "true"

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._set("enabled", bool(value))

    def rename(self, name: str) -> None:
        self._set("nameSpec", name)
        self._set("skillId", name)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"<GemHandle {self.name!r} lvl={self.level}>"


class SetupHandle:
    """A socket group (``<Skill>`` element)."""

    def __init__(self, skills: "SkillsHandle", element: etree._Element) -> None:
        self._skills = skills
        self._element = element

    @property
    def element(self) -> etree._Element:
        return self._element

    # compatibility with the ``build.skills.main.setup`` spelling
    @property
    def setup(self) -> "SetupHandle":
        return self

    def _touch(self) -> None:
        self._skills._touch()

    @property
    def gems(self) -> List[GemHandle]:
        return [GemHandle(self, gem) for gem in self._element.findall("Gem")]

    def get_gem(self, name: str) -> Optional[GemHandle]:
        lowered = name.lower()
        for gem in self.gems:
            if lowered in (gem.name.lower(), gem.skill_id.lower(), gem.gem_id.lower()):
                return gem
        return None

    def add_gem(self, name: str, *, level: int = 20, quality: int = 0,
                enabled: bool = True, skill_id: Optional[str] = None,
                gem_id: str = "") -> GemHandle:
        element = append_child(self._element, etree.Element("Gem"))
        element.set("enabled", _stringify(enabled))
        element.set("gemId", gem_id)
        element.set("level", str(level))
        element.set("nameSpec", name)
        element.set("quality", str(quality))
        element.set("skillId", skill_id or name)
        element.set("variantId", "")
        element.set("enableGlobal1", "false")
        element.set("enableGlobal2", "false")
        element.set("count", "1")
        self._touch()
        return GemHandle(self, element)

    def remove_gem(self, name: str) -> bool:
        gem = self.get_gem(name)
        if gem is None:
            return False
        self._element.remove(gem.element)
        self._touch()
        return True

    def replace_gem(self, old: str, new: str, *, skill_id: Optional[str] = None,
                    gem_id: Optional[str] = None) -> GemHandle:
        gem = self.get_gem(old)
        if gem is None:
            raise NotFoundError(f"gem not found in setup: {old}")
        gem._set("nameSpec", new)  # noqa: SLF001 - same module family
        gem._set("skillId", skill_id or new)
        if gem_id is not None:
            gem._set("gemId", gem_id)
        return gem

    @property
    def label(self) -> str:
        return self._element.get("label", "") or ""

    @label.setter
    def label(self, value: str) -> None:
        set_attribute(self._element, "label", value)
        self._touch()

    @property
    def enabled(self) -> bool:
        return (self._element.get("enabled", "true") or "true").lower() == "true"

    @enabled.setter
    def enabled(self, value: bool) -> None:
        set_attribute(self._element, "enabled", bool(value))
        self._touch()

    @property
    def slot(self) -> str:
        return self._element.get("slot", "") or ""

    def __len__(self) -> int:
        return len(self._element.findall("Gem"))

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"<SetupHandle {self.label or self.slot!r} gems={len(self)}>"


class SkillsHandle(_Handle):
    section = "Skills"

    @property
    def skill_sets(self) -> List[etree._Element]:
        return self.element.findall("SkillSet")

    def _active_set_element(self) -> etree._Element:
        sets = self.skill_sets
        active = self.get("activeSkillSet", "1")
        for skill_set in sets:
            if skill_set.get("id") == active:
                return skill_set
        if sets:
            return sets[0]
        skill_set = append_child(self.element, etree.Element("SkillSet"))
        skill_set.set("id", active or "1")
        self._touch()
        return skill_set

    def groups(self) -> List[SetupHandle]:
        return [SetupHandle(self, group) for group in self._active_set_element().findall("Skill")]

    @property
    def main(self) -> Optional[SetupHandle]:
        groups = self.groups()
        if not groups:
            return None
        index = self._build.meta.main_socket_group - 1
        if not 0 <= index < len(groups):
            index = 0
        return groups[index]

    def add_group(self, *, slot: str = "", label: str = "") -> SetupHandle:
        element = append_child(self._active_set_element(), etree.Element("Skill"))
        element.set("enabled", "true")
        element.set("includeInFullDPS", "true")
        element.set("groupCount", "1")
        element.set("label", label)
        element.set("slot", slot)
        element.set("source", "Class")
        element.set("mainActiveSkill", "1")
        self._touch()
        return SetupHandle(self, element)

    def remove_group(self, index: int) -> bool:
        groups = self.groups()
        if not 0 <= index < len(groups):
            return False
        self._active_set_element().remove(groups[index].element)
        self._touch()
        return True

    def get_group(self, name: str) -> Optional[SetupHandle]:
        for group in self.groups():
            if group.label.lower() == name.lower() or group.slot.lower() == name.lower():
                return group
        return None

    def get_gem(self, name: str) -> Optional[GemHandle]:
        for group in self.groups():
            gem = group.get_gem(name)
            if gem is not None:
                return gem
        return None


# --------------------------------------------------------------------------
# Tree
# --------------------------------------------------------------------------
class TreeHandle(_Handle):
    section = "Tree"

    def _active_spec_element(self) -> etree._Element:
        specs = self.element.findall("Spec")
        if not specs:
            spec = append_child(self.element, etree.Element("Spec"))
            spec.set("classId", "0")
            spec.set("classInternalId", "0")
            spec.set("ascendClassId", "0")
            spec.set("ascendancyInternalId", "")
            spec.set("nodes", "")
            spec.set("treeVersion", "1_0")
            self._touch()
            return spec
        try:
            index = int(self.get("activeSpec", "1") or "1") - 1
        except ValueError:
            index = 0
        return specs[index] if 0 <= index < len(specs) else specs[0]

    @property
    def specs(self) -> List[etree._Element]:
        return self.element.findall("Spec")

    def nodes(self) -> List[int]:
        raw = self._active_spec_element().get("nodes", "") or ""
        result = []
        for part in raw.split(","):
            part = part.strip()
            if part:
                try:
                    result.append(int(part))
                except ValueError:
                    continue
        return result

    def set_nodes(self, nodes: List[int]) -> None:
        spec = self._active_spec_element()
        spec.set("nodes", ",".join(str(node) for node in nodes))
        self._touch()

    def allocate(self, node_id: int, weapon_set: Optional[int] = None) -> bool:
        """Allocate a passive; ``weapon_set`` 1-3 takes it into that weapon set (PoB's
        weapon-set passives). Returns whether anything changed."""
        nodes = self.nodes()
        node = int(node_id)
        changed = False
        if node not in nodes:
            nodes.append(node)
            self.set_nodes(nodes)
            changed = True
        if weapon_set is not None and self.weapon_sets().get(node, 0) != int(weapon_set):
            self.set_weapon_set(node, int(weapon_set))
            changed = True
        return changed

    def deallocate(self, node_id: int) -> bool:
        nodes = self.nodes()
        node = int(node_id)
        if node not in nodes:
            return False
        nodes.remove(node)
        self.set_nodes(nodes)
        if node in self.weapon_sets():
            self.set_weapon_set(node, 0)
        if node in self.attribute_choices():
            self.set_attribute_choice(node, None)
        if node in self.variant_choices():
            self.set_variant_choice(node, None)
        return True

    _ATTRIBUTE_LISTS = {"Strength": "strNodes", "Dexterity": "dexNodes", "Intelligence": "intNodes"}

    def _attribute_override(self, create: bool) -> Optional[etree._Element]:
        spec = self._active_spec_element()
        overrides = spec.find("Overrides")
        if overrides is None:
            if not create:
                return None
            overrides = append_child(spec, etree.Element("Overrides"))
        element = overrides.find("AttributeOverride")
        if element is None and create:
            element = append_child(overrides, etree.Element("AttributeOverride"))
            for name in ("dexNodes", "intNodes", "strNodes"):
                element.set(name, "")
        return element

    def attribute_choices(self) -> Dict[int, str]:
        """Attribute passives with a chosen attribute: node id -> Strength/Dexterity/Intelligence
        (PoB's ``Overrides/AttributeOverride`` of the active spec)."""
        element = self._attribute_override(create=False)
        out: Dict[int, str] = {}
        if element is None:
            return out
        for attribute, name in self._ATTRIBUTE_LISTS.items():
            for part in (element.get(name, "") or "").split(","):
                if part.strip().isdigit():
                    out[int(part)] = attribute
        return out

    def set_attribute_choice(self, node_id: int, attribute: Optional[str]) -> None:
        """Choose the attribute an Attribute passive gives (None clears the choice)."""
        if attribute is not None and attribute not in self._ATTRIBUTE_LISTS:
            raise ValueError("attribute must be Strength, Dexterity or Intelligence")
        node = int(node_id)
        element = self._attribute_override(create=attribute is not None)
        if element is None:
            return
        for name, key in self._ATTRIBUTE_LISTS.items():
            ids = [int(p) for p in (element.get(key, "") or "").split(",") if p.strip().isdigit()]
            had = node in ids
            ids = [i for i in ids if i != node]
            if name == attribute:
                ids = sorted(ids + [node])
            if had or name == attribute:
                element.set(key, ",".join(str(i) for i in ids))
        self._touch()

    def variant_choices(self) -> Dict[int, int]:
        """Pick-one passives (e.g. quest rewards such as Clan Relics) with a chosen option:
        node id -> effect id (PoB's ``Overrides/VariantOverride`` of the active spec)."""
        overrides = self._active_spec_element().find("Overrides")
        out: Dict[int, int] = {}
        if overrides is None:
            return out
        for element in overrides.findall("VariantOverride"):
            node, effect = element.get("nodeId", ""), element.get("effectId", "")
            if node.isdigit() and effect.isdigit():
                out[int(node)] = int(effect)
        return out

    def set_variant_choice(self, node_id: int, effect_id: Optional[int]) -> None:
        """Choose the option a pick-one passive gives, by PoB's effect id (None clears it)."""
        node = int(node_id)
        spec = self._active_spec_element()
        overrides = spec.find("Overrides")
        if overrides is None:
            if effect_id is None:
                return
            overrides = append_child(spec, etree.Element("Overrides"))
        for element in overrides.findall("VariantOverride"):
            if element.get("nodeId") == str(node):
                if effect_id is None:
                    previous = element.getprevious()
                    if previous is not None:
                        previous.tail = element.tail
                    elif len(overrides) == 1:
                        overrides.text = element.tail
                    overrides.remove(element)
                else:
                    element.set("effectId", str(int(effect_id)))
                self._touch()
                return
        if effect_id is None:
            return
        element = append_child(overrides, etree.Element("VariantOverride"))
        element.set("nodeId", str(node))
        element.set("effectId", str(int(effect_id)))
        self._touch()

    def weapon_sets(self) -> Dict[int, int]:
        """Passives taken into a weapon set: node id -> weapon set 1-3 (PoB's
        ``WeaponSet1``..``WeaponSet3`` elements of the active spec)."""
        out: Dict[int, int] = {}
        for element in self._active_spec_element():
            tag = element.tag if isinstance(element.tag, str) else ""
            if len(tag) == 10 and tag.startswith("WeaponSet") and tag[-1].isdigit():
                for part in (element.get("nodes", "") or "").split(","):
                    if part.strip().isdigit():
                        out[int(part)] = int(tag[-1])
        return out

    def set_weapon_set(self, node_id: int, weapon_set: int) -> None:
        """Move an allocated passive into weapon set 1-3, or back to the main tree (0)."""
        node, target = int(node_id), int(weapon_set)
        if target not in (0, 1, 2, 3):
            raise ValueError("weapon_set must be 1, 2 or 3 (or 0 for the main tree)")
        spec = self._active_spec_element()
        for set_number in (1, 2, 3):
            element = spec.find(f"WeaponSet{set_number}")
            ids = [] if element is None else [
                int(p) for p in (element.get("nodes", "") or "").split(",") if p.strip().isdigit()]
            had = node in ids
            if set_number == target and not had:
                ids.append(node)
            elif set_number != target and had:
                ids.remove(node)
            else:
                continue
            if element is None:
                # PoB writes them after <URL>, in set order
                reference = spec.find("URL")
                for earlier in range(1, set_number):
                    found = spec.find(f"WeaponSet{earlier}")
                    if found is not None:
                        reference = found
                element = etree.Element(f"WeaponSet{set_number}")
                if reference is None:
                    element = append_child(spec, element)
                else:
                    element = insert_child_after(spec, element, reference)
            if ids:
                element.set("nodes", ",".join(str(i) for i in ids))
            else:
                previous = element.getprevious()
                if previous is not None:
                    previous.tail = element.tail
                elif len(spec) == 1:
                    spec.text = element.tail
                spec.remove(element)
        self._touch()

    def is_allocated(self, node_id: int) -> bool:
        return int(node_id) in self.nodes()

    @property
    def ascendancy(self) -> str:
        return self._active_spec_element().get("ascendancyInternalId", "") or ""

    @ascendancy.setter
    def ascendancy(self, value: str) -> None:
        spec = self._active_spec_element()
        spec.set("ascendancyInternalId", value)
        self._touch()

    @property
    def tree_version(self) -> str:
        return self._active_spec_element().get("treeVersion", "") or ""

    @property
    def url(self) -> str:
        url = self._active_spec_element().find("URL")
        return "".join(url.itertext()).strip() if url is not None else ""

    @url.setter
    def url(self, value: str) -> None:
        spec = self._active_spec_element()
        url = spec.find("URL")
        if url is None:
            url = etree.SubElement(spec, "URL")
        url.text = value
        self._touch()

    @property
    def masteries(self) -> Dict[int, int]:
        raw = self._active_spec_element().get("masteryEffects", "") or ""
        return {int(node): int(effect) for node, effect in re.findall(r"\{(\d+),(\d+)\}", raw)}

    def add_mastery(self, node_id: int, effect_id: int) -> None:
        masteries = self.masteries
        masteries[int(node_id)] = int(effect_id)
        self._set_masteries(masteries)

    def remove_mastery(self, node_id: int) -> bool:
        masteries = self.masteries
        if int(node_id) not in masteries:
            return False
        del masteries[int(node_id)]
        self._set_masteries(masteries)
        return True

    def _set_masteries(self, masteries: Dict[int, int]) -> None:
        spec = self._active_spec_element()
        text = ",".join(f"{{{node},{effect}}}" for node, effect in masteries.items())
        spec.set("masteryEffects", text)
        self._touch()


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
class ConfigHandle(_Handle):
    section = "Config"

    def _active_set_element(self) -> etree._Element:
        sets = self.element.findall("ConfigSet")
        active = self.element.get("activeConfigSet", "1")
        for config_set in sets:
            if config_set.get("id") == active:
                return config_set
        if sets:
            return sets[0]
        config_set = append_child(self.element, etree.Element("ConfigSet"))
        config_set.set("id", active or "1")
        self._touch()
        return config_set

    @property
    def placeholders(self) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for placeholder in self._active_set_element().findall("Placeholder"):
            name = placeholder.get("name", "")
            if not name:
                continue
            result[name] = placeholder.get("number", placeholder.get("string", ""))
        return result

    def get(self, name: str, default: Optional[Any] = None) -> Any:  # type: ignore[override]
        for placeholder in self._active_set_element().findall("Placeholder"):
            if placeholder.get("name") == name:
                if placeholder.get("number") is not None:
                    raw = placeholder.get("number", "")
                    try:
                        return float(raw) if "." in raw else int(raw)
                    except ValueError:
                        return raw
                return placeholder.get("string")
        return default

    def set(self, name: str, value: Any) -> None:  # type: ignore[override]
        element = self._active_set_element()
        for placeholder in element.findall("Placeholder"):
            if placeholder.get("name") == name:
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    set_attribute(placeholder, "number", value)
                    placeholder.attrib.pop("string", None)
                else:
                    set_attribute(placeholder, "string", _stringify(value))
                    placeholder.attrib.pop("number", None)
                self._touch()
                return
        placeholder = append_child(element, etree.Element("Placeholder"))
        placeholder.set("name", name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            set_attribute(placeholder, "number", value)
        else:
            set_attribute(placeholder, "string", _stringify(value))
        self._touch()

    @property
    def custom_modifiers(self) -> str:
        block = self._active_set_element().find("CustomModifierBlock")
        return "".join(block.itertext()).strip("\r\n") if block is not None else ""

    @custom_modifiers.setter
    def custom_modifiers(self, value: str) -> None:
        element = self._active_set_element()
        block = element.find("CustomModifierBlock")
        if block is None:
            block = append_child(element, etree.Element("CustomModifierBlock"))
            block.set("enabled", "true")
            block.set("title", "Default")
        set_text_block(block, value)
        self._touch()


# --------------------------------------------------------------------------
# Notes / misc sections
# --------------------------------------------------------------------------
class NotesHandle(_Handle):
    section = "Notes"

    @property
    def text(self) -> str:
        return "".join(self.element.itertext()).strip()

    @text.setter
    def text(self, value: str) -> None:
        set_text_block(self.element, value)
        self._touch()


class AttrSectionHandle(_Handle):
    """Generic handle for attribute-only sections (Import, Party)."""

    def attributes(self) -> Dict[str, str]:
        return {str(k): v for k, v in self.element.attrib.items()}

    def __getitem__(self, name: str) -> Optional[str]:
        return self.get(name)

    def __setitem__(self, name: str, value: Any) -> None:
        self.set(name, value)


class PartyHandle(AttrSectionHandle):
    section = "Party"

    def buffs(self, kind: str = "imported") -> Dict[str, str]:
        tag = "ImportedBuffs" if kind == "imported" else "ExportedBuffs"
        return {
            element.get("name", ""): "".join(element.itertext()).strip()
            for element in self.element.findall(tag)
        }

    def set_buffs(self, name: str, text: str, kind: str = "imported") -> None:
        tag = "ImportedBuffs" if kind == "imported" else "ExportedBuffs"
        for element in self.element.findall(tag):
            if element.get("name") == name:
                set_text_block(element, text)
                self._touch()
                return
        element = append_child(self.element, etree.Element(tag))
        element.set("name", name)
        if text:
            set_text_block(element, text)
        self._touch()


class TreeViewHandle(AttrSectionHandle):
    section = "TreeView"

    @property
    def search_str(self) -> str:
        return self.get("searchStr", "") or ""

    @search_str.setter
    def search_str(self, value: str) -> None:
        self.set("searchStr", value)


class ImportHandle(AttrSectionHandle):
    section = "Import"


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
class Build:
    """An editable PoB2 build."""

    def __init__(self, document: Document) -> None:
        self._doc = document
        self._version = 0
        self._model_cache: Optional[BuildModel] = None
        self.meta = MetaHandle(self)
        self.calcs = CalcsHandle(self)
        self.config = ConfigHandle(self)
        self.items = ItemsHandle(self)
        self.skills = SkillsHandle(self)
        self.tree = TreeHandle(self)
        self.tree_view = TreeViewHandle(self)
        self.notes = NotesHandle(self)
        self.party = PartyHandle(self)
        self.import_settings = ImportHandle(self)

    # ------------------------------------------------------------- factories
    @classmethod
    def load(cls, path: PathLike, *, validate: bool = False) -> "Build":
        build = cls(Document.from_file(path))
        if validate:
            build.require_valid()
        return build

    @classmethod
    def loads(cls, data: Union[str, bytes], *, validate: bool = False) -> "Build":
        build = cls(Document.from_bytes(data))
        if validate:
            build.require_valid()
        return build

    # -------------------------------------------------------------- internals
    @property
    def document(self) -> Document:
        return self._doc

    @property
    def path(self) -> Optional[Path]:
        return self._doc.path

    @property
    def root_tag(self) -> str:
        return self._doc.root_tag

    def _touch(self) -> None:
        self._doc.touch()
        self._version += 1
        self._model_cache = None

    def _invalidate(self) -> None:
        self._version += 1
        self._model_cache = None

    # ----------------------------------------------------------------- model
    def model(self) -> BuildModel:
        if self._model_cache is None:
            self._model_cache = model_from_document(self._doc)
        return self._model_cache

    # Convenient read-only projections
    @property
    def build(self) -> MetaHandle:
        return self.meta

    @property
    def name(self) -> str:
        return f"{self.meta.class_name} ({self.meta.ascendancy}) level {self.meta.level}"

    # ------------------------------------------------------------------- xml
    def to_bytes(self, force: bool = False) -> bytes:
        return self._doc.to_bytes(force=force)

    def to_xml(self) -> str:
        return self._doc.to_xml()

    def serialize(self, force: bool = True) -> str:
        return self._doc.to_bytes(force=force).decode(self._doc.encoding, "replace")

    def __bytes__(self) -> bytes:  # pragma: no cover - trivial
        return self.to_bytes()

    # ----------------------------------------------------------------- save
    def save(self, path: Optional[PathLike] = None, *, backup: bool = False,
             atomic: bool = True) -> Path:
        written = self._doc.write_atomic(path, backup=backup, atomic=atomic)
        self._invalidate()
        return written

    # -------------------------------------------------------------- queries
    def get_item(self, slot_name: str) -> Optional[ItemHandle]:
        return self.items.get_item(slot_name)

    def get_item_by_id(self, item_id: str) -> Optional[ItemHandle]:
        return self.items.get_item_by_id(item_id)

    def allocate(self, node_id: int, weapon_set: Optional[int] = None) -> bool:
        return self.tree.allocate(node_id, weapon_set)

    def deallocate(self, node_id: int) -> bool:
        return self.tree.deallocate(node_id)

    # ------------------------------------------------------------ validation
    def validate(self):  # noqa: ANN201 - avoid import cycle
        from .validation import validate_build

        return validate_build(self)

    def require_valid(self) -> None:
        from .exceptions import ValidationError

        report = self.validate()
        if report.errors:
            raise ValidationError(
                f"build failed validation with {len(report.errors)} error(s)", report.errors
            )

    def diff(self, other: "Build"):  # noqa: ANN201
        from .diff import diff_builds

        return diff_builds(self, other)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Build):
            return NotImplemented
        return self.model() == other.model()

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"<Build {self.meta.class_name} level={self.meta.level} path={self.path}>"


# Public alias matching the historical name in the task specification.
BuildEditor = Build
