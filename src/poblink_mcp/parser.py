"""Convert a parsed :class:`~poblink_mcp.xmlio.Document` into Pydantic models."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from lxml import etree

from .exceptions import ModelError
from .models import (
    AttributeOverride,
    BuildMeta,
    BuildModel,
    Buffs,
    CalcInput,
    Calcs,
    CalcSection,
    Config,
    ConfigSet,
    CustomModifierBlock,
    Gem,
    ImportedBuffs,
    ImportSettings,
    Item,
    Items,
    ItemSet,
    ItemSlot,
    Notes,
    Overrides,
    Party,
    Placeholder,
    PlayerStat,
    RuneSlot,
    Skill,
    Skills,
    SkillSet,
    TimelessData,
    Tree,
    TreeSpec,
    TreeView,
    VariantOverride,
)
from .xmlio import Document

__all__ = ["BuildModel", "model_from_document", "parse_build_file", "parse_build_string"]


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _attrs(element: etree._Element) -> Dict[str, str]:
    return {str(key): value for key, value in element.attrib.items()}


def _text(element: Optional[etree._Element]) -> str:
    if element is None:
        return ""
    return "".join(element.itertext())


def _child(element: etree._Element, tag: str) -> Optional[etree._Element]:
    return element.find(tag)


def _children(element: etree._Element, tag: str) -> List[etree._Element]:
    return [child for child in element if child.tag == tag]


def _model_build(element: Optional[etree._Element]) -> BuildMeta:
    if element is None:
        return BuildMeta()
    data: Dict[str, Any] = _attrs(element)
    player_stats = [
        PlayerStat(stat=stat.get("stat", ""), value=stat.get("value", "0"))
        for stat in _children(element, "PlayerStat")
    ]
    data["player_stats"] = player_stats

    buffs_element = _child(element, "Buffs")
    if buffs_element is not None:
        data["buffs"] = Buffs(**_attrs(buffs_element))

    timeless = _child(element, "TimelessData")
    if timeless is not None:
        data["timeless_data"] = TimelessData(**_attrs(timeless))

    return BuildMeta(**data)


def _model_calcs(element: Optional[etree._Element]) -> Calcs:
    if element is None:
        return Calcs()
    inputs = []
    for child in _children(element, "Input"):
        values: Dict[str, Any] = _attrs(child)
        # PoB writes either number, string or boolean; keep all present ones.
        inputs.append(CalcInput(**values))
    sections = [CalcSection(**_attrs(child)) for child in _children(element, "Section")]
    return Calcs(inputs=inputs, sections=sections)


def _model_config(element: Optional[etree._Element]) -> Config:
    if element is None:
        return Config()
    sets: List[ConfigSet] = []
    for set_element in _children(element, "ConfigSet"):
        placeholders = []
        for child in set_element:
            if child.tag == "Placeholder":
                attrs = _attrs(child)
                placeholders.append(
                    Placeholder(
                        name=attrs.get("name", ""),
                        number=attrs.get("number"),
                        string=attrs.get("string"),
                        **{k: v for k, v in attrs.items() if k not in ("name", "number", "string")},
                    )
                )
            elif child.tag == "Input":
                # PoB writes config inputs as <Input name=... boolean|number|string=...>
                # inside the config set (live_edit.set_config does the same).
                attrs = _attrs(child)
                placeholders.append(
                    Placeholder(
                        name=attrs.get("name", ""),
                        number=attrs.get("number"),
                        string=attrs.get("string"),
                        boolean=attrs.get("boolean"),
                        **{
                            k: v
                            for k, v in attrs.items()
                            if k not in ("name", "number", "string", "boolean")
                        },
                    )
                )
        blocks = []
        for block in _children(set_element, "CustomModifierBlock"):
            blocks.append(
                CustomModifierBlock(
                    enabled=block.get("enabled", "true"),
                    title=block.get("title", "Default"),
                    text=_text(block).strip("\r\n"),
                )
            )
        sets.append(
            ConfigSet(
                id=set_element.get("id", "1"),
                placeholders=placeholders,
                custom_modifier_blocks=blocks,
            )
        )
    return Config(active_config_set=element.get("activeConfigSet", "1"), config_sets=sets)


def _model_item(element: etree._Element) -> Item:
    raw = _text(element)
    return Item(id=element.get("id", ""), raw_text=raw)


def _model_item_set(element: etree._Element) -> ItemSet:
    slots = [
        ItemSlot(
            item_id=slot.get("itemId", "0"),
            item_pb_url=slot.get("itemPbURL", ""),
            name=slot.get("name", ""),
        )
        for slot in _children(element, "Slot")
    ]
    rune_slots = [
        RuneSlot(rune_name=rune.get("runeName", "None"), slot_name=rune.get("slotName", ""))
        for rune in _children(element, "RuneSlot")
    ]
    items = [_model_item(item) for item in _children(element, "Item")]
    return ItemSet(
        id=element.get("id", "1"),
        title=element.get("title", "Default"),
        weapon_set=element.get("weaponSet", "1"),
        slots=slots,
        rune_slots=rune_slots,
        items=items,
    )


def _model_items(element: Optional[etree._Element]) -> Items:
    if element is None:
        return Items()
    # PoB stores one shared item pool as direct ``<Item>`` children of
    # ``<Items>`` (Classes/ItemsTab.lua:1232-1233); ``<ItemSet>`` slots then
    # reference those pool entries by ``itemId``.  Expose the pool through every
    # item set so ``ItemSet.get_item``/``get_item_by_id`` can resolve gear.
    pool = [_model_item(item) for item in _children(element, "Item")]
    sets = [_model_item_set(child) for child in _children(element, "ItemSet")]
    if pool:
        for item_set in sets:
            if not item_set.items:
                item_set.items = [item.model_copy() for item in pool]
    return Items(
        active_item_set=element.get("activeItemSet", "1"),
        show_stat_differences=element.get("showStatDifferences", "true"),
        weapon_set=element.get("weaponSet", "1"),
        item_sets=sets,
    )


def _model_gem(element: etree._Element) -> Gem:
    data = _attrs(element)
    # Nested lookup elements are out of scope for the typed view but remain in
    # the XML tree untouched.
    return Gem(**data)


def _model_skill(element: etree._Element) -> Skill:
    data = _attrs(element)
    data["gems"] = [_model_gem(gem) for gem in _children(element, "Gem")]
    return Skill(**data)


def _model_skills(element: Optional[etree._Element]) -> Skills:
    if element is None:
        return Skills()
    sets = []
    for skill_set in _children(element, "SkillSet"):
        sets.append(
            SkillSet(
                id=skill_set.get("id", "1"),
                title=skill_set.get("title", ""),
                skills=[_model_skill(skill) for skill in _children(skill_set, "Skill")],
            )
        )
    attrs = _attrs(element)
    attrs.pop("activeSkillSet", None)
    return Skills(active_skill_set=element.get("activeSkillSet", "1"), skill_sets=sets, **attrs)


def _model_overrides(element: Optional[etree._Element]) -> Overrides:
    if element is None:
        return Overrides()
    attribute = _child(element, "AttributeOverride")
    variants = [
        VariantOverride(node_id=v.get("nodeId", "0"), effect_id=v.get("effectId", "0"),
                        variant=v.get("variant"))
        for v in _children(element, "VariantOverride")
    ]
    return Overrides(
        attribute_override=AttributeOverride(**_attrs(attribute)) if attribute is not None else None,
        variant_overrides=variants,
    )


def _model_spec(element: etree._Element) -> TreeSpec:
    data: Dict[str, Any] = _attrs(element)
    url_element = _child(element, "URL")
    data["url"] = _text(url_element).strip()
    overrides = _model_overrides(_child(element, "Overrides"))
    data["attribute_override"] = overrides.attribute_override
    data["variant_overrides"] = overrides.variant_overrides
    sockets_element = _child(element, "Sockets")
    if sockets_element is not None:
        data["Socket"] = [
            {"nodeId": socket.get("nodeId", "0"), "itemId": socket.get("itemId", "0")}
            for socket in _children(sockets_element, "Socket")
        ]
    return TreeSpec(**data)


def _model_tree(element: Optional[etree._Element]) -> Tree:
    if element is None:
        return Tree()
    return Tree(
        active_spec=element.get("activeSpec", "1"),
        specs=[_model_spec(spec) for spec in _children(element, "Spec")],
    )


def _model_tree_view(element: Optional[etree._Element]) -> TreeView:
    return TreeView(**_attrs(element)) if element is not None else TreeView()


def _model_notes(element: Optional[etree._Element]) -> Notes:
    return Notes(text=_text(element).strip()) if element is not None else Notes()


def _model_party(element: Optional[etree._Element]) -> Party:
    if element is None:
        return Party()
    imported = [
        ImportedBuffs(name=buff.get("name", ""), text=_text(buff).strip("\r\n"))
        for buff in _children(element, "ImportedBuffs")
    ]
    exported = [
        ImportedBuffs(name=buff.get("name", ""), text=_text(buff).strip("\r\n"))
        for buff in _children(element, "ExportedBuffs")
    ]
    return Party(
        show_advance_tools=element.get("ShowAdvanceTools", "false"),
        append=element.get("append", "false"),
        destination=element.get("destination", "All"),
        imported_buffs=imported,
        exported_buffs=exported,
    )


def model_from_document(document: Document) -> BuildModel:
    """Build a validated :class:`BuildModel` from a document."""
    root = document.root
    try:
        build_element = document.section("Build")
        if build_element is None:
            raise ModelError("build has no <Build> section")

        import_element = document.section("Import")
        order = [str(child.tag) for child in document.iter_sections()]

        return BuildModel(
            build=_model_build(build_element),
            calcs=_model_calcs(document.section("Calcs")),
            config=_model_config(document.section("Config")),
            import_settings=ImportSettings(**_attrs(import_element)) if import_element is not None else ImportSettings(),
            items=_model_items(document.section("Items")),
            notes=_model_notes(document.section("Notes")),
            party=_model_party(document.section("Party")),
            skills=_model_skills(document.section("Skills")),
            tree=_model_tree(document.section("Tree")),
            tree_view=_model_tree_view(document.section("TreeView")),
            element_order=order,
            root_tag=document.root_tag,
        )
    except ModelError:
        raise
    except Exception as exc:  # pydantic ValidationError and friends
        raise ModelError(f"cannot build model: {exc}") from exc


# --------------------------------------------------------------------------
# convenience entry points (return the high level Build object)
# --------------------------------------------------------------------------
def parse_build_file(path: str, *, validate: bool = False):  # noqa: ANN001, ANN201
    """Parse *path* and return a :class:`poblink_mcp.api.Build`."""
    from .api import Build

    return Build.load(path, validate=validate)


def parse_build_string(data: str | bytes, *, validate: bool = False):  # noqa: ANN201
    """Parse a build from a string/bytes and return :class:`poblink_mcp.api.Build`."""
    from .api import Build

    return Build.loads(data, validate=validate)
