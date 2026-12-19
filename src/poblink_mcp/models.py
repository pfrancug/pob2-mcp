"""Pydantic models describing every PoB2 build component.

The models are a typed, validated *view* of the XML document.  The lxml tree
remains the source of truth for serialization (see :mod:`poblink_mcp.xmlio`), which
is what makes byte-faithful round-trips and preservation of unknown elements
possible.  Models use ``extra="allow"`` so unrecognised attributes or future
sections never cause data loss.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .itemtext import ItemText

__all__ = [
    "PlayerStat",
    "Buffs",
    "TimelessData",
    "BuildMeta",
    "CalcInput",
    "CalcSection",
    "Calcs",
    "Placeholder",
    "CustomModifierBlock",
    "ConfigSet",
    "Config",
    "ImportSettings",
    "ItemMod",
    "Socket",
    "ItemSlot",
    "RuneSlot",
    "Item",
    "ItemSet",
    "Items",
    "Gem",
    "Skill",
    "SkillSet",
    "Skills",
    "AttributeOverride",
    "VariantOverride",
    "Overrides",
    "TreeSpec",
    "Tree",
    "TreeView",
    "Notes",
    "ImportedBuffs",
    "Party",
    "BuildModel",
]


_NUMBER_TYPES = (int, float, Optional[int], Optional[float])


class PoBModel(BaseModel):
    """Base model: unknown attributes are kept, aliases accepted."""

    model_config = ConfigDict(populate_by_name=True, extra="allow", str_strip_whitespace=False)

    @model_validator(mode="before")
    @classmethod
    def _nil_numbers_are_unset(cls, data: Any) -> Any:
        """PoB writes ``tostring(nil)`` -> ``"nil"`` for a Lua field it never set.

        For a plain number field that means "not set": drop it so the field's
        default applies. Fields with their own validator decide for themselves
        (a gem's ``count="nil"`` is 1, its ``level="nil"`` is 0).
        """
        if not isinstance(data, dict):
            return data
        handled = set()
        for decorator in cls.__pydantic_decorators__.field_validators.values():
            handled.update(decorator.info.fields)
        cleaned = None
        for name, info in cls.model_fields.items():
            if name in handled or info.annotation not in _NUMBER_TYPES:
                continue
            for key in (name, info.alias):
                value = data.get(key) if key else None
                if isinstance(value, str) and value.strip().lower() == "nil":
                    cleaned = dict(data) if cleaned is None else cleaned
                    del cleaned[key]
        return data if cleaned is None else cleaned


def _bool(value: Any) -> Any:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no", "", "nil"):
            # PoB writes tostring(nil) -> "nil" for unset Lua fields
            # (e.g. Skill@includeInFullDPS on imported builds).
            return False
    return value


def _int_or_none(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        if value.strip().lower() in ("nil", "null", "none"):
            # PoB writes tostring(nil) -> "nil" for unset Lua fields, for
            # numbers as well as booleans (e.g. Gem@count on imported builds).
            return None
        try:
            return int(value)
        except ValueError:
            return value
    return value


# --------------------------------------------------------------------------
# Build / metadata
# --------------------------------------------------------------------------
class PlayerStat(PoBModel):
    stat: str
    value: str = "0"

    @property
    def float_value(self) -> float:
        return float(self.value)

    @property
    def int_value(self) -> int:
        return int(float(self.value))


class Buffs(PoBModel):
    buff_list: str = Field(default="", alias="buffList")
    combat_list: str = Field(default="", alias="combatList")
    curse_list: str = Field(default="", alias="curseList")

    def _split(self, raw: str) -> List[str]:
        return [part.strip() for part in raw.split(",") if part.strip()]

    @property
    def buffs(self) -> List[str]:
        return self._split(self.buff_list)

    @property
    def combat_buffs(self) -> List[str]:
        return self._split(self.combat_list)

    @property
    def curses(self) -> List[str]:
        return self._split(self.curse_list)


class TimelessData(PoBModel):
    devotion_variant1: str = Field(default="1", alias="devotionVariant1")
    devotion_variant2: str = Field(default="1", alias="devotionVariant2")
    search_list: str = Field(default="", alias="searchList")
    search_list_fallback: str = Field(default="", alias="searchListFallback")


class BuildMeta(PoBModel):
    ascend_class_name: str = Field(default="None", alias="ascendClassName")
    character_level_auto_mode: bool = Field(default=True, alias="characterLevelAutoMode")
    class_name: str = Field(default="Exile", alias="className")
    level: int = 1
    main_socket_group: int = Field(default=1, alias="mainSocketGroup")
    target_version: str = Field(default="0_1", alias="targetVersion")
    view_mode: str = Field(default="TREE", alias="viewMode")

    player_stats: List[PlayerStat] = Field(default_factory=list)
    buffs: Buffs = Field(default_factory=Buffs)
    timeless_data: TimelessData = Field(default_factory=TimelessData)

    _bool_fields = ("character_level_auto_mode",)

    @field_validator("character_level_auto_mode", mode="before")
    @classmethod
    def _coerce_bool(cls, value: Any) -> Any:
        return _bool(value)

    @field_validator("level", mode="before")
    @classmethod
    def _coerce_level(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip().isdigit():
            return int(value)
        if isinstance(value, str) and value.strip().lower() == "nil":
            return 1
        return value

    def get_stat(self, name: str) -> Optional[PlayerStat]:
        return next((stat for stat in self.player_stats if stat.stat == name), None)

    def get_stat_value(self, name: str, default: float = 0.0) -> float:
        stat = self.get_stat(name)
        return stat.float_value if stat is not None else default

    def set_stat(self, name: str, value: float | int | str) -> PlayerStat:
        stat = self.get_stat(name)
        if stat is None:
            stat = PlayerStat(stat=name, value=str(value))
            self.player_stats.append(stat)
        else:
            stat.value = str(value)
        return stat


# --------------------------------------------------------------------------
# Calcs
# --------------------------------------------------------------------------
class CalcInput(PoBModel):
    name: str
    string: Optional[str] = None
    number: Optional[str] = None
    boolean: Optional[str] = None

    @property
    def value(self) -> Any:
        if self.string is not None:
            return self.string
        if self.number is not None:
            try:
                return int(self.number)
            except ValueError:
                return float(self.number)
        if self.boolean is not None:
            return _bool(self.boolean)
        return None


class CalcSection(PoBModel):
    collapsed: bool = False
    id: str
    subsection: str

    @field_validator("collapsed", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)


class Calcs(PoBModel):
    inputs: List[CalcInput] = Field(default_factory=list)
    sections: List[CalcSection] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
class Placeholder(PoBModel):
    name: str
    number: Optional[str] = None
    string: Optional[str] = None
    boolean: Optional[str] = None

    @property
    def float_value(self) -> float:
        if self.number is None:
            raise ValueError(f"placeholder {self.name!r} is not numeric")
        return float(self.number)

    @property
    def value(self) -> Any:
        if self.boolean is not None:
            return str(self.boolean).strip().lower() == "true"
        if self.number is not None:
            try:
                return float(self.number)
            except ValueError:
                return self.number
        return self.string


class CustomModifierBlock(PoBModel):
    enabled: bool = True
    title: str = "Default"
    text: str = ""

    @field_validator("enabled", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)

    @property
    def modifiers(self) -> List[str]:
        return [line.strip() for line in self.text.splitlines() if line.strip()]


class ConfigSet(PoBModel):
    id: str = "1"
    placeholders: List[Placeholder] = Field(default_factory=list)
    custom_modifier_blocks: List[CustomModifierBlock] = Field(
        default_factory=list, alias="CustomModifierBlock"
    )

    def get_placeholder(self, name: str) -> Optional[Placeholder]:
        return next((p for p in self.placeholders if p.name == name), None)

    def set_placeholder(self, name: str, value: float | int | str) -> Placeholder:
        placeholder = self.get_placeholder(name)
        text = str(value)
        numeric = not (isinstance(value, str) and not _looks_numeric(value))
        if placeholder is None:
            placeholder = Placeholder(
                name=name,
                **({"number": text, "string": None} if numeric else {"number": None, "string": text}),
            )
            self.placeholders.append(placeholder)
        else:
            if numeric:
                placeholder.number = text
                placeholder.string = None
            else:
                placeholder.string = text
                placeholder.number = None
        return placeholder


def _looks_numeric(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


class Config(PoBModel):
    active_config_set: str = Field(default="1", alias="activeConfigSet")
    config_sets: List[ConfigSet] = Field(default_factory=list)

    def get_active_set(self) -> Optional[ConfigSet]:
        for config_set in self.config_sets:
            if config_set.id == self.active_config_set:
                return config_set
        return self.config_sets[0] if self.config_sets else None


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------
class ImportSettings(PoBModel):
    export_party: bool = Field(default=False, alias="exportParty")
    use_generated_item_text: bool = Field(default=True, alias="useGeneratedItemText")

    @field_validator("export_party", "use_generated_item_text", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------
class ItemMod(PoBModel):
    text: str
    kind: str = "explicit"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.text


class Socket(PoBModel):
    group: int = 0
    colour: Optional[str] = None
    skill_id: str = Field(default="", alias="skillId")
    abyss: bool = False

    @field_validator("group", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0


class ItemSlot(PoBModel):
    item_id: str = Field(default="0", alias="itemId")
    item_pb_url: str = Field(default="", alias="itemPbURL")
    name: str = ""

    @property
    def is_empty(self) -> bool:
        return self.item_id in ("0", "", None)


class RuneSlot(PoBModel):
    rune_name: str = Field(default="None", alias="runeName")
    slot_name: str = Field(default="", alias="slotName")

    @property
    def is_empty(self) -> bool:
        return self.rune_name in ("None", "", None)


class Item(PoBModel):
    id: str = ""
    rarity: str = "NORMAL"
    name: str = ""
    base_type: str = Field(default="", alias="baseType")
    item_level: Optional[int] = Field(default=None, alias="itemLevel")
    quality: Optional[int] = None
    sockets: List[Socket] = Field(default_factory=list)
    mods: List[ItemMod] = Field(default_factory=list)
    raw_text: str = Field(default="", repr=False)

    @model_validator(mode="before")
    @classmethod
    def _derive_from_text(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = data.get("raw_text")
        if raw is None:
            return data
        parsed = ItemText(raw)
        data.setdefault("rarity", parsed.rarity)
        if not data.get("name"):
            data["name"] = parsed.name
        if not data.get("base_type") and not data.get("baseType"):
            data["base_type"] = parsed.base_type
        level = parsed.property("Item Level")
        if data.get("item_level") is None and data.get("itemLevel") is None and level:
            digits = "".join(ch for ch in level if ch.isdigit())
            if digits:
                data["item_level"] = int(digits)
        quality = parsed.property("Quality")
        if data.get("quality") is None and quality:
            digits = "".join(ch for ch in quality if ch.isdigit())
            if digits:
                data["quality"] = int(digits)
        if not data.get("mods"):
            data["mods"] = [
                {"text": line, "kind": kind} for kind, line in parsed.all_mods()
            ]
        return data

    def mods_of(self, kind: str) -> List[str]:
        return [mod.text for mod in self.mods if mod.kind == kind]

    @property
    def explicit_mods(self) -> List[str]:
        return self.mods_of("explicit")

    @property
    def implicit_mods(self) -> List[str]:
        return self.mods_of("implicit")

    @property
    def crafted_mods(self) -> List[str]:
        return self.mods_of("crafted")

    @property
    def fractured_mods(self) -> List[str]:
        return self.mods_of("fractured")

    @property
    def enchant_mods(self) -> List[str]:
        return self.mods_of("enchant")

    @property
    def rune_mods(self) -> List[str]:
        return self.mods_of("rune")


class ItemSet(PoBModel):
    id: str = "1"
    title: str = "Default"
    weapon_set: str = Field(default="1", alias="weaponSet")
    slots: List[ItemSlot] = Field(default_factory=list)
    rune_slots: List[RuneSlot] = Field(default_factory=list, alias="RuneSlot")
    items: List[Item] = Field(default_factory=list, alias="Item")

    def get_slot(self, name: str) -> Optional[ItemSlot]:
        return next((slot for slot in self.slots if slot.name == name), None)

    def get_item(self, slot_name: str) -> Optional[Item]:
        slot = self.get_slot(slot_name)
        if slot is None or slot.is_empty:
            return None
        return next((item for item in self.items if item.id == slot.item_id), None)

    def get_item_by_id(self, item_id: str) -> Optional[Item]:
        return next((item for item in self.items if item.id == item_id), None)


class Items(PoBModel):
    active_item_set: str = Field(default="1", alias="activeItemSet")
    show_stat_differences: bool = Field(default=True, alias="showStatDifferences")
    weapon_set: str = Field(default="1", alias="weaponSet")
    item_sets: List[ItemSet] = Field(default_factory=list, alias="ItemSet")

    @field_validator("show_stat_differences", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)

    def get_active_set(self) -> Optional[ItemSet]:
        for item_set in self.item_sets:
            if item_set.id == self.active_item_set:
                return item_set
        return self.item_sets[0] if self.item_sets else None


# --------------------------------------------------------------------------
# Skills
# --------------------------------------------------------------------------
class Gem(PoBModel):
    skill_id: str = Field(default="", alias="skillId")
    gem_id: str = Field(default="", alias="gemId")
    name_spec: str = Field(default="", alias="nameSpec")
    variant_id: str = Field(default="", alias="variantId")
    level: int = 20
    quality: int = 0
    enabled: bool = True
    enable_global1: bool = Field(default=False, alias="enableGlobal1")
    enable_global2: bool = Field(default=False, alias="enableGlobal2")
    count: int = 1
    skill_part: Optional[int] = Field(default=None, alias="skillPart")
    corrupted: bool = False
    note: str = ""

    _bools = ("enabled", "enable_global1", "enable_global2", "corrupted")

    @field_validator("enabled", "enable_global1", "enable_global2", "corrupted", mode="before")
    @classmethod
    def _coerce_bool(cls, value: Any) -> Any:
        return _bool(value)

    @field_validator("level", "quality", "count", mode="before")
    @classmethod
    def _coerce_int(cls, value: Any, info: Any) -> Any:
        coerced = _int_or_none(value)
        if coerced is None:
            # PoB writes tostring(nil) -> "nil" for a field it never set; for
            # count that means "one use", for level/quality it means zero.
            # An explicitly empty attribute stays 0.
            unset = value is None or (
                isinstance(value, str) and value.strip().lower() in ("nil", "null", "none")
            )
            if unset and getattr(info, "field_name", "") == "count":
                return 1
            return 0
        return coerced

    @field_validator("skill_part", mode="before")
    @classmethod
    def _coerce_optional_int(cls, value: Any) -> Any:
        return _int_or_none(value)

    @property
    def display_name(self) -> str:
        return self.name_spec or self.skill_id or self.gem_id


class Skill(PoBModel):
    """A socket group (PoB ``<Skill>`` element)."""

    enabled: bool = True
    include_in_full_dps: bool = Field(default=True, alias="includeInFullDPS")
    group_count: int = Field(default=1, alias="groupCount")
    label: str = ""
    slot: str = ""
    source: str = "Class"
    main_active_skill: str = Field(default="1", alias="mainActiveSkill")
    gems: List[Gem] = Field(default_factory=list, alias="Gem")

    _bools = ("enabled", "include_in_full_dps")

    @field_validator("enabled", "include_in_full_dps", mode="before")
    @classmethod
    def _coerce_bool(cls, value: Any) -> Any:
        return _bool(value)

    @field_validator("group_count", mode="before")
    @classmethod
    def _coerce_int(cls, value: Any) -> Any:
        return _int_or_none(value) or 0

    @property
    def active_gem(self) -> Optional[Gem]:
        if not self.gems:
            return None
        index = 0
        try:
            index = max(0, int(self.main_active_skill) - 1)
        except (TypeError, ValueError):
            index = 0
        return self.gems[index] if index < len(self.gems) else self.gems[0]

    def supports(self) -> List[Gem]:
        active = self.active_gem
        return [gem for gem in self.gems if gem is not active]

    def get_gem(self, name: str) -> Optional[Gem]:
        lowered = name.lower()
        for gem in self.gems:
            if lowered in (gem.skill_id.lower(), gem.name_spec.lower(), gem.gem_id.lower()):
                return gem
        return None


class SkillSet(PoBModel):
    id: str = "1"
    title: str = ""
    skills: List[Skill] = Field(default_factory=list, alias="Skill")

    def get_skill(self, name: str) -> Optional[Skill]:
        lowered = name.lower()
        for skill in self.skills:
            if skill.label.lower() == lowered:
                return skill
            gem = skill.get_gem(name)
            if gem is not None:
                return skill
        return None

    def get_main_skill(self) -> Optional[Skill]:
        return self.skills[0] if self.skills else None


class Skills(PoBModel):
    active_skill_set: str = Field(default="1", alias="activeSkillSet")
    default_gem_level: str = Field(default="normalMaximum", alias="defaultGemLevel")
    default_gem_quality: str = Field(default="0", alias="defaultGemQuality")
    show_legacy_gems: bool = Field(default=False, alias="showLegacyGems")
    show_support_gem_types: str = Field(default="ALL", alias="showSupportGemTypes")
    sort_gems_by_dps: bool = Field(default=True, alias="sortGemsByDPS")
    sort_gems_by_dps_field: str = Field(default="CombinedDPS", alias="sortGemsByDPSField")
    skill_sets: List[SkillSet] = Field(default_factory=list, alias="SkillSet")

    @field_validator("show_legacy_gems", "sort_gems_by_dps", mode="before")
    @classmethod
    def _coerce_bool(cls, value: Any) -> Any:
        return _bool(value)

    def get_active_set(self) -> Optional[SkillSet]:
        for skill_set in self.skill_sets:
            if skill_set.id == self.active_skill_set:
                return skill_set
        return self.skill_sets[0] if self.skill_sets else None


# --------------------------------------------------------------------------
# Tree
# --------------------------------------------------------------------------
def _split_ids(raw: str) -> List[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


class AttributeOverride(PoBModel):
    str_nodes: str = Field(default="", alias="strNodes")
    dex_nodes: str = Field(default="", alias="dexNodes")
    int_nodes: str = Field(default="", alias="intNodes")


class VariantOverride(PoBModel):
    node_id: str = Field(default="0", alias="nodeId")
    effect_id: str = Field(default="0", alias="effectId")
    variant: Optional[str] = None


class Overrides(PoBModel):
    attribute_override: Optional[AttributeOverride] = Field(
        default=None, alias="AttributeOverride"
    )
    variant_overrides: List[VariantOverride] = Field(
        default_factory=list, alias="VariantOverride"
    )


class TreeSocket(PoBModel):
    """One tree jewel socket: ``<Socket nodeId=... itemId=.../>``."""

    node_id: str = Field(default="0", alias="nodeId")
    item_id: str = Field(default="0", alias="itemId")


class TreeSpec(PoBModel):
    ascend_class_id: str = Field(default="0", alias="ascendClassId")
    ascendancy_internal_id: str = Field(default="", alias="ascendancyInternalId")
    class_id: str = Field(default="0", alias="classId")
    class_internal_id: str = Field(default="0", alias="classInternalId")
    mastery_effects: str = Field(default="", alias="masteryEffects")
    nodes: str = ""
    secondary_ascend_class_id: str = Field(default="nil", alias="secondaryAscendClassId")
    tree_version: str = Field(default="1_0", alias="treeVersion")
    url: str = ""
    sockets: List[TreeSocket] = Field(default_factory=list, alias="Socket")
    attribute_override: Optional[AttributeOverride] = None
    variant_overrides: List[VariantOverride] = Field(default_factory=list)

    def get_allocated_nodes(self) -> List[str]:
        return _split_ids(self.nodes)

    def get_jewels(self) -> Dict[str, str]:
        """nodeId -> itemId for every socket holding a jewel (PoB skips itemId 0)."""
        return {
            socket.node_id: socket.item_id
            for socket in self.sockets
            if socket.item_id and socket.item_id != "0"
        }

    def is_allocated(self, node_id: str | int) -> bool:
        return str(node_id) in self.get_allocated_nodes()

    @property
    def masteries(self) -> Dict[str, str]:
        pairs = re.findall(r"\{(\d+),(\d+)\}", self.mastery_effects)
        return {node: effect for node, effect in pairs}


class Tree(PoBModel):
    active_spec: str = Field(default="1", alias="activeSpec")
    specs: List[TreeSpec] = Field(default_factory=list, alias="Spec")

    def get_active_spec(self) -> Optional[TreeSpec]:
        if not self.specs:
            return None
        try:
            index = int(self.active_spec) - 1
        except (TypeError, ValueError):
            index = 0
        return self.specs[index] if 0 <= index < len(self.specs) else self.specs[0]


# --------------------------------------------------------------------------
# TreeView / Notes / Party
# --------------------------------------------------------------------------
class TreeView(PoBModel):
    search_str: str = Field(default="", alias="searchStr")
    show_stat_differences: bool = Field(default=True, alias="showStatDifferences")
    zoom_level: str = Field(default="5", alias="zoomLevel")
    zoom_x: str = Field(default="0", alias="zoomX")
    zoom_y: str = Field(default="0", alias="zoomY")

    @field_validator("show_stat_differences", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)


class Notes(PoBModel):
    text: str = ""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.text


class ImportedBuffs(PoBModel):
    name: str = ""
    text: str = ""


class Party(PoBModel):
    show_advance_tools: bool = Field(default=False, alias="ShowAdvanceTools")
    append: bool = False
    destination: str = "All"
    imported_buffs: List[ImportedBuffs] = Field(default_factory=list)
    exported_buffs: List[ImportedBuffs] = Field(default_factory=list)

    @field_validator("show_advance_tools", "append", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return _bool(value)


# --------------------------------------------------------------------------
# Root
# --------------------------------------------------------------------------
class BuildModel(PoBModel):
    build: BuildMeta
    calcs: Calcs = Field(default_factory=Calcs)
    config: Config = Field(default_factory=Config)
    import_settings: ImportSettings = Field(default_factory=ImportSettings, alias="Import")
    items: Items = Field(default_factory=Items)
    notes: Notes = Field(default_factory=Notes)
    party: Party = Field(default_factory=Party)
    skills: Skills = Field(default_factory=Skills)
    tree: Tree = Field(default_factory=Tree)
    tree_view: TreeView = Field(default_factory=TreeView, alias="TreeView")
    element_order: List[str] = Field(default_factory=list, exclude=True)
    root_tag: str = Field(default="PathOfBuilding2", exclude=True)

    def get_item(self, slot_name: str) -> Optional[Item]:
        item_set = self.items.get_active_set()
        return item_set.get_item(slot_name) if item_set else None

    def get_active_tree_spec(self) -> Optional[TreeSpec]:
        return self.tree.get_active_spec()

    def get_main_skill(self) -> Optional[Skill]:
        skill_set = self.skills.get_active_set()
        return skill_set.get_main_skill() if skill_set else None
