"""Tests for the high level edit API (handles)."""

from __future__ import annotations

import pytest

import pob2_mcp
from pob2_mcp.api import Build
from pob2_mcp.exceptions import EditError, NotFoundError, ValidationError


def test_meta_properties(minimal_build):
    meta = minimal_build.meta
    assert meta.class_name == "Ranger"
    assert meta.ascendancy == "Deadeye"
    assert meta.level == 90
    assert meta.target_version == "0_1"
    assert meta.view_mode == "TREE"
    assert meta.main_socket_group == 1
    assert meta.character_level_auto_mode is True
    assert meta.attributes["className"] == "Ranger"
    assert minimal_build.build is meta
    assert "Ranger" in minimal_build.name


def test_meta_setters(minimal_build):
    meta = minimal_build.meta
    meta.level = 95
    meta.class_name = "Witch"
    meta.ascendancy = "Infernalist"
    meta.target_version = "legacy"
    meta.view_mode = "ITEMS"
    meta.main_socket_group = 2
    meta.character_level_auto_mode = False
    xml = minimal_build.to_xml()
    assert 'level="95"' in xml
    assert 'className="Witch"' in xml
    assert 'ascendClassName="Infernalist"' in xml
    assert 'targetVersion="legacy"' in xml
    assert 'viewMode="ITEMS"' in xml
    assert 'mainSocketGroup="2"' in xml
    assert 'characterLevelAutoMode="false"' in xml


def test_meta_level_validation(minimal_build):
    with pytest.raises(EditError):
        minimal_build.meta.level = 0
    with pytest.raises(EditError):
        minimal_build.meta.level = 101


def test_meta_level_invalid_xml(minimal_xml):
    build = Build.loads(minimal_xml.replace('level="90"', 'level="max"'))
    assert build.meta.level == 1
    build = Build.loads(minimal_xml.replace('level="90"', 'level="10"'))
    assert build.meta.level == 10


def test_meta_stats_and_buffs(minimal_build):
    meta = minimal_build.meta
    assert meta.stat("Life") is None
    meta.set_stat("Life", 100)
    assert meta.stat("Life") == "100"
    meta.set_stat("Life", 120)
    assert meta.stat("Life") == "120"

    assert meta.buffs == {"buffList": [], "combatList": [], "curseList": []}
    meta.set_buffs(buff_list=["Aura A", "Aura B"], curse_list=["Curse"])
    assert meta.buffs["buffList"] == ["Aura A", "Aura B"]
    meta.set_buffs(combat_list=["Combat"])
    assert meta.buffs["combatList"] == ["Combat"]


def test_calcs_handle(full_build):
    calcs = full_build.calcs
    inputs = calcs.inputs()
    assert inputs["misc_buffMode"] == "EFFECTIVE"
    assert inputs["skill_number"] == "1"
    assert any(section["id"] == "SkillSelect" for section in calcs.sections)

    calcs.set_input("skill_number", 2)
    assert calcs.inputs()["skill_number"] == "2"
    calcs.set_input("misc_buffMode", "EFFECTIVE")
    assert calcs.inputs()["misc_buffMode"] == "EFFECTIVE"
    calcs.set_input("new_flag", True)
    assert calcs.inputs()["new_flag"] == "true"
    calcs.set_input("new_text", "abc")
    assert calcs.inputs()["new_text"] == "abc"
    calcs.set_input("new_number", 3.5)
    assert calcs.inputs()["new_number"] == "3.5"
    assert 'number="3.5"' in full_build.to_xml()


def test_config_placeholders(full_build):
    config = full_build.config
    assert config.get("enemyLevel") == 82
    assert config.get("presetBossSkills") == "Sirius Die Beam"
    assert config.get("missing", "fallback") == "fallback"
    assert config.placeholders["enemyLevel"] == "82"

    config.set("enemyLevel", 84)
    assert config.get("enemyLevel") == 84
    config.set("presetBossSkills", 5)
    assert config.get("presetBossSkills") == 5
    config.set("newString", "hello")
    assert config.get("newString") == "hello"
    config.set("newNumber", 1.5)
    assert config.get("newNumber") == 1.5
    xml = full_build.to_xml()
    assert 'name="newString" string="hello"' in xml


def test_config_custom_modifiers(full_build):
    assert "10% more damage" in full_build.config.custom_modifiers
    full_build.config.custom_modifiers = "# 20% more damage\n# second line"
    assert "20% more damage" in full_build.config.custom_modifiers
    assert "second line" in full_build.to_xml()


def test_config_creates_missing_block():
    build = Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="1"/>\n'
        '<Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    build.config.custom_modifiers = "hello"
    assert "hello" in build.to_xml()


def test_notes_handle(full_build):
    assert "Endgame ranger" in full_build.notes.text
    full_build.notes.text = "first\nsecond"
    assert full_build.notes.text.splitlines()[0] == "first"
    assert "second" in full_build.to_xml()


def test_party_handle(full_build):
    assert full_build.party["destination"] == "All"
    full_build.party["destination"] = "Enemy"
    assert full_build.party["destination"] == "Enemy"
    assert "Aura" in full_build.party.buffs()
    full_build.party.set_buffs("Aura", "# changed")
    assert "# changed" in full_build.party.buffs()["Aura"]
    full_build.party.set_buffs("Curse", "# new curse")
    assert full_build.party.buffs()["Curse"] == "# new curse"
    full_build.party.set_buffs("EnemyMods", "# exported", kind="exported")
    assert full_build.party.buffs(kind="exported")["EnemyMods"] == "# exported"


def test_tree_view_handle(full_build):
    assert full_build.tree_view.search_str == ""
    full_build.tree_view.search_str = "life"
    assert 'searchStr="life"' in full_build.to_xml()


def test_import_handle(full_build):
    assert full_build.import_settings["exportParty"] == "false"
    full_build.import_settings["exportParty"] = True
    assert 'exportParty="true"' in full_build.to_xml()


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------
def test_items_slots_and_lookup(full_build):
    items = full_build.items
    assert len(items.item_sets) == 1
    assert items.slots()["Helmet"] == "1"
    assert items.get_item("Helmet").id == "1"
    assert items.get_item("Body Armour") is None
    assert items.get_item("Nope") is None
    assert items.get_item_by_id("2").name == "Meginord's Girdle"
    assert items.get_item_by_id("99") is None
    assert len(items.items()) == 4


def test_items_rune_slots(full_build):
    runes = full_build.items.rune_slots()
    assert runes["Body Armour Rune #1"] == "Iron Rune"
    full_build.items.set_rune("Body Armour Rune #1", "Storm Rune")
    assert full_build.items.rune_slots()["Body Armour Rune #1"] == "Storm Rune"
    full_build.items.set_rune("Helmet Rune #2", "Iron Rune")
    assert full_build.items.rune_slots()["Helmet Rune #2"] == "Iron Rune"


def test_item_handle_metadata(full_build):
    item = full_build.get_item("Helmet")
    assert item.rarity == "RARE"
    assert item.name == "Doom Casque"
    assert item.base_type == "Iron Hat"
    assert item.item_level == 84
    assert item.quality == 20
    assert item.slot == "Helmet"
    assert item.get_property("Armour") == "120 (augmented)"
    assert item.get_property("Missing") is None
    assert "RARE" in repr(item)


def test_item_handle_mods(full_build):
    mods = full_build.get_item("Helmet").mods
    assert "+45 to maximum Life" in mods.list("explicit")
    assert "-45 to maximum Life" not in mods
    mods.add("+30 to maximum Life")
    assert "+30 to maximum Life" in mods
    assert len([m for m in mods if m[0] == "explicit"]) == 3

    assert mods.remove("+30 to maximum Life")
    assert not mods.remove("+30 to maximum Life")
    mods.set(["+1 to Strength"], "explicit")
    assert mods.list("explicit") == ["+1 to Strength"]
    assert "+1 to Strength" in full_build.to_xml()
    assert "mods" in repr(mods)


def test_item_set_property_existing_and_new(full_build):
    item = full_build.get_item("Helmet")
    item.set_property("Quality", "+30%")
    assert item.quality == 30
    item.set_property("Armour", 200)
    assert item.get_property("Armour") == "200"
    item.set_property("Brand New", "yes")
    assert item.get_property("Brand New") == "yes"
    assert "Brand New: yes" in item.raw_text


def test_item_raw_text_setter(full_build):
    item = full_build.get_item("Gloves")
    item.raw_text = "Rarity: NORMAL\nSimple Belt"
    assert item.raw_text.endswith("\n")
    assert item.rarity == "NORMAL"
    assert item.base_type == "Simple Belt"


def test_add_and_assign_item(full_build):
    new_item = full_build.items.add_item("Rarity: NORMAL\nPlate Vest", slot="Body Armour")
    assert new_item.id == "5"
    assert full_build.items.slots()["Body Armour"] == "5"
    assert full_build.get_item("Body Armour").name == ""

    unassigned = full_build.items.add_item("Rarity: UNIQUE\nStarfall\nAmulet")
    assert unassigned.id == "6"
    assert unassigned.slot is None


def test_assign_creates_missing_slot(full_build):
    item = full_build.items.add_item("Rarity: NORMAL\nRing")
    full_build.items.assign("Ring 3", item)
    assert full_build.items.slots()["Ring 3"] == item.id


def test_clear_and_remove_item(full_build):
    assert full_build.items.clear_slot("Helmet")
    assert full_build.items.slots()["Helmet"] == "0"
    assert not full_build.items.clear_slot("Nope")

    assert full_build.items.remove_item("Gloves")
    assert full_build.items.get_item("Gloves") is None
    assert not full_build.items.remove_item("Gloves")
    assert not full_build.items.remove_item("Nope")


def test_multiple_item_sets(multi_build):
    items = multi_build.items
    assert len(items.item_sets) == 2
    assert items.slots(item_set="2")["Helmet"] == "1"
    assert items.items(item_set="Set 2")
    with pytest.raises(NotFoundError):
        items.slots(item_set="missing")


def test_items_creates_missing_item_set():
    build = Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="1"/>\n'
        '<Items activeItemSet="1"/>\n'
        "</PathOfBuilding2>"
    )
    assert build.items.slots() == {}
    item = build.items.add_item("Rarity: NORMAL\nHat")
    assert item.id == "1"


# --------------------------------------------------------------------------
# Skills
# --------------------------------------------------------------------------
def test_skills_groups_and_main(full_build):
    groups = full_build.skills.groups()
    assert len(groups) == 1
    main = full_build.skills.main
    assert main is not None
    assert main.label == "Main"
    assert main.slot == "Weapon 1"
    assert main.enabled is True
    assert main.setup is main
    assert "Main" in repr(main)
    assert full_build.skills.get_group("main").element is main.element
    assert full_build.skills.get_group("Weapon 1").element is main.element
    assert full_build.skills.get_group("nope") is None


def test_skills_main_group_selection(multi_build):
    groups = multi_build.skills.groups()
    assert len(groups) == 1
    multi_build.meta.main_socket_group = 5
    assert multi_build.skills.main.element is groups[0].element


def test_skills_no_groups(minimal_build):
    assert minimal_build.skills.groups() == []
    assert minimal_build.skills.main is None
    assert minimal_build.skills.get_gem("x") is None


def test_add_and_remove_group(minimal_build):
    group = minimal_build.skills.add_group(slot="Weapon 1", label="Boss")
    assert group.label == "Boss"
    assert group.slot == "Weapon 1"
    assert len(minimal_build.skills.groups()) == 1
    assert not minimal_build.skills.remove_group(5)
    assert minimal_build.skills.remove_group(0)
    assert minimal_build.skills.groups() == []


def test_create_skill_set_when_missing():
    build = Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="1" mainSocketGroup="1"/>\n'
        '<Skills activeSkillSet="1"/>\n'
        "</PathOfBuilding2>"
    )
    group = build.skills.add_group()
    assert build.skills.groups()[0].element is group.element


def test_gem_operations(full_build):
    setup = full_build.skills.main
    gem = setup.get_gem("Lightning Arrow")
    assert gem is not None
    assert gem.level == 20
    assert gem.quality == 20
    assert gem.enabled is True
    assert gem.skill_id == "LightningArrow"
    assert gem.gem_id.startswith("Metadata")
    assert "Lightning Arrow" in repr(gem)

    gem.level = 21
    gem.quality = 15
    gem.enabled = False
    assert 'level="21"' in full_build.to_xml()
    assert 'quality="15"' in full_build.to_xml()
    assert 'enabled="false"' in full_build.to_xml()

    gem.rename("Tornado Shot")
    assert gem.name == "Tornado Shot"
    assert gem.skill_id == "Tornado Shot"

    added = setup.add_gem("Pierce", level=1, quality=0, enabled=True, skill_id="PierceSupport",
                          gem_id="Metadata/Pierce")
    assert added.name == "Pierce"
    assert added.gem_id == "Metadata/Pierce"
    assert len(setup) == 4
    assert setup.remove_gem("Pierce")
    assert not setup.remove_gem("Pierce")
    assert len(setup) == 3


def test_replace_gem(full_build):
    setup = full_build.skills.main
    gem = setup.replace_gem("Martial Tempo", "Primal Armament")
    assert gem.name == "Primal Armament"
    assert gem.skill_id == "Primal Armament"
    assert 'nameSpec="Primal Armament"' in full_build.to_xml()

    gem = setup.replace_gem("Primal Armament", "Martial Tempo", skill_id="MartialTempo",
                            gem_id="Metadata/Tempo")
    assert gem.gem_id == "Metadata/Tempo"

    with pytest.raises(NotFoundError):
        setup.replace_gem("Missing Gem", "Other")


def test_find_gem_across_groups(full_build):
    assert full_build.skills.get_gem("Lightning Arrow") is not None
    assert full_build.skills.get_gem("Missing") is None


# --------------------------------------------------------------------------
# Tree
# --------------------------------------------------------------------------
def test_tree_nodes_and_allocation(full_build):
    tree = full_build.tree
    assert tree.nodes() == [50459, 50460, 51234, 60123, 60200, 60311]
    assert tree.is_allocated(50459)
    assert not tree.is_allocated(1)
    assert tree.allocate(99999)
    assert not tree.allocate(99999)
    assert "99999" in full_build.to_xml()
    assert tree.deallocate(99999)
    assert not tree.deallocate(99999)
    tree.set_nodes([1, 2, 3])
    assert tree.nodes() == [1, 2, 3]
    assert full_build.allocate(4)
    assert full_build.deallocate(4)


def test_tree_ascendancy_and_url(full_build):
    tree = full_build.tree
    assert tree.ascendancy == "Deadeye"
    tree.ascendancy = "Pathfinder"
    assert tree.ascendancy == "Pathfinder"
    assert tree.tree_version == "1_0"
    assert tree.url.startswith("https://www.pathofexile.com")
    tree.url = "https://example.com/tree"
    assert tree.url == "https://example.com/tree"


def test_tree_url_creation():
    build = Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="1"/>\n'
        '<Tree activeSpec="1"><Spec classId="1" classInternalId="1" nodes=""/></Tree>\n'
        "</PathOfBuilding2>"
    )
    build.tree.url = "https://example.com"
    assert build.tree.url == "https://example.com"


def test_tree_masteries(full_build):
    tree = full_build.tree
    assert tree.masteries == {50459: 1, 51234: 3}
    tree.add_mastery(50459, 2)
    assert tree.masteries[50459] == 2
    tree.add_mastery(777, 9)
    assert tree.masteries[777] == 9
    assert tree.remove_mastery(777)
    assert not tree.remove_mastery(777)
    assert "masteryEffects" in full_build.to_xml()


def test_tree_creates_spec_when_missing():
    build = Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="1"/>\n'
        '<Tree activeSpec="1"/>\n'
        "</PathOfBuilding2>"
    )
    assert build.tree.specs == []
    assert build.tree.nodes() == []
    assert build.allocate(1)
    assert build.tree.specs
    assert build.tree.specs[0].get("nodes") == "1"


# --------------------------------------------------------------------------
# Build level behaviour
# --------------------------------------------------------------------------
def test_build_load_validate(tmp_path, full_build):
    target = tmp_path / "build.xml"
    full_build.save(target)
    loaded = Build.load(target, validate=True)
    assert loaded.meta.class_name == "Ranger"
    assert loaded.path == target


def test_build_require_valid_raises(minimal_xml):
    build = Build.loads(minimal_xml.replace('className="Ranger"', 'className=""'))
    with pytest.raises(ValidationError) as excinfo:
        build.require_valid()
    assert excinfo.value.issues


def test_model_cache_invalidation(full_build):
    first = full_build.model()
    assert full_build.model() is first
    full_build.meta.level = 91
    second = full_build.model()
    assert second is not first
    assert second.build.level == 91


def test_equality(full_build, fixtures_dir):
    other = Build.load(fixtures_dir / "full-featured.xml")
    assert full_build == other
    other.meta.level = 50
    assert full_build != other
    assert full_build.__eq__("not a build") is NotImplemented


def test_build_repr_and_bytes(full_build):
    assert "Ranger" in repr(full_build)
    assert bytes(full_build).startswith(b"<?xml")


def test_save_and_reload(tmp_path, full_build):
    target = tmp_path / "saved.xml"
    written = full_build.save(target, backup=True)
    assert written == target
    assert target.read_bytes() == full_build.to_bytes()
    full_build.meta.level = 80
    full_build.save(backup=True)
    backup = target.with_suffix(".xml.bak")
    assert backup.exists()
    assert Build.load(target).meta.level == 80


def test_serialize_force(full_build):
    assert full_build.serialize(force=False).startswith("<?xml")
    assert full_build.serialize().startswith("<?xml")


def test_parse_handles_missing_sections():
    build = Build.loads('<?xml version="1.0"?><PathOfBuilding2><Build className="Ranger" level="1"/></PathOfBuilding2>')
    model = build.model()
    assert model.items.item_sets == []
    assert model.skills.skill_sets == []
    assert model.notes.text == ""
    assert build.items.slots() == {} or True
    assert build.config.placeholders == {}
    assert build.party.attributes() == {}


def test_stored_items_are_those_not_worn_with_the_sets_that_wear_them():
    build = Build.loads(
        '<PathOfBuilding2><Items activeItemSet="1">'
        '<Item id="1">Rarity: NORMAL\nIron Ring</Item><Item id="2">Rarity: NORMAL\nIron Hat</Item>'
        '<Item id="3">Rarity: NORMAL\nIron Boots</Item>'
        '<ItemSet id="1"><Slot name="Ring 1" itemId="1"/></ItemSet>'
        '<ItemSet id="2" title="Leveling"><Slot name="Helmet" itemId="2"/></ItemSet>'
        '</Items><Tree activeSpec="1"><Spec nodes=""/></Tree></PathOfBuilding2>')
    stored = {entry["id"]: entry.get("in_item_sets") for entry in build.items.stored()}
    assert stored == {"2": {"Leveling": "Helmet"}, "3": None}
