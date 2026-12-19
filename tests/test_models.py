"""Tests for the Pydantic model layer."""

from __future__ import annotations

import pytest

from poblink_mcp.itemtext import ItemText
from poblink_mcp.models import (
    AttributeOverride,
    Buffs,
    BuildMeta,
    BuildModel,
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
    ItemMod,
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
    Socket,
    TimelessData,
    Tree,
    TreeSpec,
    TreeView,
    VariantOverride,
)


RARE_ITEM = ItemText(
    "Rarity: RARE\nDoom Casque\nIron Hat\n--------\nItem Level: 84\n--------\n"
    "+45 to maximum Life\n--------\n+12% to Chaos Resistance (crafted)"
)


def test_player_stat_values():
    stat = PlayerStat(stat="Life", value="2450.5")
    assert stat.float_value == 2450.5
    assert stat.int_value == 2450


def test_buffs_split():
    buffs = Buffs(buffList="A, B,,C", combatList="D", curseList="")
    assert buffs.buffs == ["A", "B", "C"]
    assert buffs.combat_buffs == ["D"]
    assert buffs.curses == []


def test_build_meta_stats_and_level_coercion():
    meta = BuildMeta(className="Witch", level="42", characterLevelAutoMode="false")
    assert meta.level == 42
    assert meta.character_level_auto_mode is False
    assert meta.get_stat("Life") is None
    assert meta.get_stat_value("Life", default=7) == 7

    meta.set_stat("Life", 100)
    assert meta.get_stat_value("Life") == 100
    meta.set_stat("Life", "150")
    assert meta.get_stat("Life").value == "150"


def test_build_meta_defaults():
    meta = BuildMeta()
    assert meta.class_name == "Exile"
    assert meta.target_version == "0_1"
    assert meta.buffs.buff_list == ""
    assert meta.timeless_data.devotion_variant1 == "1"


def test_timeless_data_alias():
    data = TimelessData(devotionVariant1="3", searchList="x")
    assert data.devotion_variant1 == "3"
    assert data.search_list == "x"


def test_calc_input_value_variants():
    assert CalcInput(name="a", string="EFFECTIVE").value == "EFFECTIVE"
    assert CalcInput(name="b", number="5").value == 5
    assert CalcInput(name="c", number="5.5").value == 5.5
    assert CalcInput(name="d", boolean="true").value is True
    assert CalcInput(name="e").value is None


def test_calc_section_coercion():
    section = CalcSection(collapsed="true", id="a", subsection="b")
    assert section.collapsed is True
    assert Calcs().inputs == []


def test_placeholder_values():
    assert Placeholder(name="x", number="82").value == 82.0
    assert Placeholder(name="x", number="not-a-number").value == "not-a-number"
    assert Placeholder(name="x", string="abc").value == "abc"
    with pytest.raises(ValueError):
        Placeholder(name="x", string="abc").float_value
    assert Placeholder(name="x", number="3.5").float_value == 3.5


def test_custom_modifier_block_modifiers():
    block = CustomModifierBlock(enabled="false", title="T", text="a\n\nb")
    assert block.enabled is False
    assert block.modifiers == ["a", "b"]


def test_config_set_placeholders():
    config_set = ConfigSet(id="2")
    assert config_set.get_placeholder("enemyLevel") is None
    placeholder = config_set.set_placeholder("enemyLevel", 84)
    assert placeholder.number == "84"
    assert config_set.get_placeholder("enemyLevel") is placeholder

    config_set.set_placeholder("enemyLevel", 90)
    assert placeholder.number == "90"

    text = config_set.set_placeholder("presetBossSkills", "Beam")
    assert text.string == "Beam"
    assert text.number is None

    config_set.set_placeholder("presetBossSkills", 5)
    assert text.number == "5"
    assert text.string is None


def test_config_active_set():
    config = Config(activeConfigSet="2", config_sets=[ConfigSet(id="1"), ConfigSet(id="2")])
    assert config.get_active_set().id == "2"
    config.active_config_set = "99"
    assert config.get_active_set().id == "1"
    assert Config().get_active_set() is None


def test_import_settings_coercion():
    settings = ImportSettings(exportParty="true", useGeneratedItemText="false")
    assert settings.export_party is True
    assert settings.use_generated_item_text is False


def test_item_from_raw_text():
    item = Item(id="1", raw_text=RARE_ITEM.to_text())
    assert item.rarity == "RARE"
    assert item.name == "Doom Casque"
    assert item.base_type == "Iron Hat"
    assert item.item_level == 84
    assert item.explicit_mods == ["+45 to maximum Life"]
    assert item.crafted_mods == ["+12% to Chaos Resistance"]
    assert item.implicit_mods == []
    assert item.fractured_mods == []
    assert item.enchant_mods == []
    assert item.rune_mods == []


def test_item_quality_from_text():
    item = Item(
        id="9",
        raw_text="Rarity: RARE\nA\nB\n--------\nQuality: +20%\n--------\n+1 to Strength\n",
    )
    assert item.quality == 20


def test_item_explicit_values_win_over_text():
    item = Item(id="2", raw_text=RARE_ITEM.to_text(), name="Custom", base_type="Other", mods=[])
    assert item.name == "Custom"
    assert item.base_type == "Other"
    assert item.mods == [
        ItemMod(text="+45 to maximum Life", kind="explicit"),
        ItemMod(text="+12% to Chaos Resistance", kind="crafted"),
    ]


def test_item_without_text():
    item = Item(id="3")
    assert item.rarity == "NORMAL"
    assert item.item_level is None


def test_item_set_slot_lookup():
    item_set = ItemSet(
        id="1",
        slots=[ItemSlot(itemId="1", name="Helmet"), ItemSlot(itemId="0", name="Boots")],
        items=[Item(id="1", raw_text=RARE_ITEM.to_text())],
    )
    assert item_set.get_slot("Helmet").item_id == "1"
    assert item_set.get_slot("Nope") is None
    assert item_set.get_item("Helmet").id == "1"
    assert item_set.get_item("Boots") is None
    assert item_set.get_item("Unknown") is None
    assert item_set.get_item_by_id("1").id == "1"
    assert item_set.get_item_by_id("9") is None


def test_slot_and_rune_flags():
    assert ItemSlot(name="x").is_empty
    assert not ItemSlot(itemId="2", name="x").is_empty
    assert RuneSlot(slotName="x").is_empty
    assert not RuneSlot(runeName="Iron Rune", slotName="x").is_empty
    assert Socket(group="2").group == 2
    assert Socket(group="bad").group == 0


def test_items_active_set():
    items = Items(activeItemSet="2", item_sets=[ItemSet(id="1"), ItemSet(id="2")])
    assert items.get_active_set().id == "2"
    items.active_item_set = "9"
    assert items.get_active_set().id == "1"
    assert Items().get_active_set() is None
    assert Items(showStatDifferences="false").show_stat_differences is False


def test_gem_validators_and_display_name():
    gem = Gem(skillId="Fireball", nameSpec="Fireball", enabled="false", level="", quality="", count="")
    assert gem.enabled is False
    assert gem.level == 0
    assert gem.quality == 0
    assert gem.count == 0
    assert gem.display_name == "Fireball"
    assert Gem(gemId="X").display_name == "X"
    assert Gem(skillPart="").skill_part is None


def test_skill_active_gem_and_supports():
    skill = Skill(
        mainActiveSkill="2",
        gems=[Gem(skillId="A"), Gem(skillId="B", nameSpec="Bee")],
    )
    assert skill.active_gem.skill_id == "B"
    assert [gem.skill_id for gem in skill.supports()] == ["A"]
    assert skill.get_gem("bee").skill_id == "B"
    assert skill.get_gem("missing") is None

    skill.main_active_skill = "bogus"
    assert skill.active_gem.skill_id == "A"
    skill.main_active_skill = "9"
    assert skill.active_gem.skill_id == "A"
    assert Skill().active_gem is None


def test_skill_set_lookup():
    skill_set = SkillSet(
        id="1",
        skills=[Skill(label="Boss", gems=[Gem(skillId="Fireball", nameSpec="Fireball")])],
    )
    assert skill_set.get_skill("boss").label == "Boss"
    assert skill_set.get_skill("fireball").label == "Boss"
    assert skill_set.get_skill("missing") is None
    assert skill_set.get_main_skill().label == "Boss"
    assert SkillSet().get_main_skill() is None


def test_skills_active_set():
    skills = Skills(activeSkillSet="2", skill_sets=[SkillSet(id="1"), SkillSet(id="2")])
    assert skills.get_active_set().id == "2"
    skills.active_skill_set = "9"
    assert skills.get_active_set().id == "1"
    assert Skills().get_active_set() is None
    assert Skills(showLegacyGems="true", sortGemsByDPS="false").show_legacy_gems is True


def test_tree_spec_nodes_and_masteries():
    spec = TreeSpec(nodes="1, 2,,x", masteryEffects="{10,2},{20,4}", classId="2")
    assert spec.get_allocated_nodes() == ["1", "2", "x"]
    assert spec.is_allocated(1)
    assert not spec.is_allocated(99)
    assert spec.masteries == {"10": "2", "20": "4"}


def test_tree_active_spec_selection():
    tree = Tree(activeSpec="2", specs=[TreeSpec(), TreeSpec()])
    assert tree.get_active_spec() is tree.specs[1]
    tree.active_spec = "9"
    assert tree.get_active_spec() is tree.specs[0]
    tree.active_spec = "bad"
    assert tree.get_active_spec() is tree.specs[0]
    assert Tree().get_active_spec() is None


def test_overrides_and_variant():
    variant = VariantOverride(nodeId="12", effectId="3")
    assert variant.node_id == "12"
    overrides = Overrides(attribute_override=AttributeOverride(strNodes="1"), variant_overrides=[variant])
    assert overrides.attribute_override.str_nodes == "1"
    assert overrides.variant_overrides[0].effect_id == "3"


def test_tree_view_and_notes():
    view = TreeView(showStatDifferences="false")
    assert view.show_stat_differences is False
    notes = Notes(text="hello")
    assert str(notes) == "hello"


def test_party_and_imported_buffs():
    party = Party(ShowAdvanceTools="true", append="true", destination="All",
                  imported_buffs=[ImportedBuffs(name="Aura", text="x")])
    assert party.show_advance_tools is True
    assert party.append is True
    assert party.imported_buffs[0].name == "Aura"


def test_build_model_helpers(full_build):
    model = full_build.model()
    assert model.get_item("Helmet") is not None
    assert model.get_item("Boots") is None
    assert model.get_main_skill() is not None
    assert model.get_active_tree_spec() is not None
    assert "Build" in model.element_order
    assert model.root_tag == "PathOfBuilding2"


def test_empty_build_model_helpers():
    model = BuildModel(build=BuildMeta())
    assert model.get_item("Helmet") is None
    assert model.get_main_skill() is None


def test_nil_numeric_attributes_fall_back_to_pob_defaults():
    # PoB serialises unset Lua numbers as tostring(nil) -> "nil"; such a gem
    # must load with count=1 (PoB's default) and level/quality 0, not raise.
    gem = Gem(skillId="X", count="nil", level="nil", quality="nil")
    assert gem.count == 1
    assert gem.level == 0
    assert gem.quality == 0
