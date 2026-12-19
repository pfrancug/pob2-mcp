"""Tests for the XML -> model parser."""

from __future__ import annotations

import pytest

import poblink_mcp
from poblink_mcp.exceptions import ModelError, ParseError
from poblink_mcp.parser import model_from_document, parse_build_file, parse_build_string


def test_all_fixtures_parse(fixture_paths):
    for path in fixture_paths:
        build = poblink_mcp.Build.load(path)
        model = build.model()
        assert model.build.class_name
        assert model.root_tag in ("PathOfBuilding2", "PathOfBuilding")


def test_real_build_model(real_build):
    model = real_build.model()
    assert model.build.class_name == "Ranger"
    assert model.build.level == 1
    assert model.build.ascend_class_name == "None"
    assert model.build.view_mode == "TREE"
    assert model.build.get_stat_value("Spirit") == 100
    assert model.build.buffs.buff_list == ""
    assert model.build.timeless_data.devotion_variant1 == "1"
    assert len(model.calcs.sections) == 51
    assert model.config.get_active_set().id == "1"
    assert len(model.config.get_active_set().placeholders) == 34
    assert model.items.get_active_set().id == "1"
    assert len(model.items.get_active_set().slots) == 26
    assert len(model.items.get_active_set().rune_slots) == 5
    assert model.skills.get_active_set().id == "1"
    assert model.tree.get_active_spec().get_allocated_nodes() == ["50459"]
    assert model.tree.get_active_spec().class_id == "2"
    assert model.notes.text == ""
    assert model.party.destination == "All"


def test_full_build_model(full_build):
    model = full_build.model()
    assert model.build.level == 92
    assert model.build.target_version == "0_1"
    assert model.build.get_stat_value("TotalDPS") == pytest.approx(152345.67)
    assert model.build.get_stat_value("missing", default=1.5) == 1.5

    item_set = model.items.get_active_set()
    assert len(item_set.items) == 4
    helmet = item_set.get_item("Helmet")
    assert helmet.name == "Doom Casque"
    assert helmet.item_level == 84
    assert "+45 to maximum Life" in helmet.explicit_mods
    assert "+12% to Chaos Resistance" in helmet.crafted_mods
    assert model.items.get_active_set().get_item("Ring 1").name == "Rift Loop"

    skill_set = model.skills.get_active_set()
    group = skill_set.get_main_skill()
    assert group.label == "Main"
    assert group.active_gem.name_spec == "Lightning Arrow"
    assert [gem.name_spec for gem in group.supports()] == ["Martial Tempo", "Primal Armament"]
    assert skill_set.get_skill("Martial Tempo") is group

    spec = model.tree.get_active_spec()
    assert spec.ascendancy_internal_id == "Deadeye"
    assert spec.masteries == {"50459": "1", "51234": "3"}

    assert "Endgame ranger" in model.notes.text
    assert model.party.imported_buffs[0].name == "Aura"
    assert model.config.get_active_set().custom_modifier_blocks[0].modifiers == ["# 10% more damage"]


def test_items_pool_outside_item_set_resolves_slots():
    """Real PoB saves keep one ``<Item>`` pool as direct children of ``<Items>``.

    ``Classes/ItemsTab.lua`` loads those siblings and ``<ItemSet>`` slots only
    reference them by id; the model must expose the pool so gear is visible to
    the evaluator (which reads ``ItemSet.get_item``/``get_item_by_id``).
    """
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build className="Ranger" level="80"/>
  <Items activeItemSet="1">
    <Item id="7">Rarity: UNIQUE
Astramentis
Stellar Amulet
--------
Item Level: 80
--------
+10 to all Attributes</Item>
    <ItemSet id="1" title="Default">
      <Slot itemId="7" itemPbURL="" name="Amulet"/>
      <Slot itemId="0" itemPbURL="" name="Helmet"/>
    </ItemSet>
  </Items>
</PathOfBuilding2>
"""
    model = parse_build_string(xml).model()
    item_set = model.items.get_active_set()
    assert len(item_set.items) == 1
    amulet = item_set.get_item("Amulet")
    assert amulet is not None and amulet.name == "Astramentis"
    assert amulet.base_type == "Stellar Amulet"
    assert item_set.get_item("Helmet") is None
    assert item_set.get_item_by_id("7").name == "Astramentis"


def test_unknown_section_and_attribute_preserved(fixtures_dir):
    path = fixtures_dir / "unknown-elements.xml"
    build = poblink_mcp.Build.load(path)
    model = build.model()
    assert "CustomSection" in model.element_order
    # unknown attribute must survive model round-trip and XML output
    assert model.build.futureAttribute == "42"
    assert 'futureAttribute="42"' in build.to_xml()
    assert "<CustomSection" in build.to_xml()
    assert "<Thing" in build.to_xml()


def test_cdata_notes(fixtures_dir):
    build = poblink_mcp.Build.load(fixtures_dir / "comments-cdata.xml")
    assert "CDATA notes" in build.model().notes.text
    assert "<![CDATA[" in build.to_xml()


def test_legacy_root(fixtures_dir):
    build = poblink_mcp.Build.load(fixtures_dir / "legacy-poe1.xml")
    assert build.root_tag == "PathOfBuilding"
    assert build.model().build.target_version == "legacy"
    assert build.model().root_tag == "PathOfBuilding"


def test_multiple_sets_and_specs(multi_build):
    model = multi_build.model()
    assert [item_set.id for item_set in model.items.item_sets] == ["1", "2"]
    assert [skill_set.id for skill_set in model.skills.skill_sets] == ["1", "2"]
    assert len(model.tree.specs) == 2
    multi_build.document.section("Tree").set("activeSpec", "2")
    multi_build.model()
    assert multi_build.tree.specs[1] is not None


def test_parser_handles_missing_optional_sections():
    build = poblink_mcp.Build.loads(
        '<?xml version="1.0"?>\n<PathOfBuilding2>\n'
        '<Build className="Ranger" level="5"/>\n'
        "</PathOfBuilding2>"
    )
    model = build.model()
    assert model.calcs.inputs == []
    assert model.config.config_sets == []
    assert model.items.item_sets == []
    assert model.notes.text == ""
    assert model.party.destination == "All"
    assert model.skills.skill_sets == []
    assert model.tree.specs == []
    assert model.tree_view.zoom_level == "5"


def test_model_from_document_requires_build_section():
    build = poblink_mcp.Build.loads('<?xml version="1.0"?><PathOfBuilding2><Calcs/></PathOfBuilding2>')
    with pytest.raises(ModelError, match="no <Build>"):
        model_from_document(build.document)


def test_model_from_document_wraps_validation_errors():
    build = poblink_mcp.Build.loads(
        '<?xml version="1.0"?><PathOfBuilding2>'
        '<Build className="Ranger" level="1"/><Calcs>'
        '<Input number="1"/>'  # missing required name
        "</Calcs></PathOfBuilding2>"
    )
    with pytest.raises(ModelError, match="cannot build model"):
        model_from_document(build.document)


def test_parse_build_file_helpers(fixtures_dir):
    build = parse_build_file(str(fixtures_dir / "full-featured.xml"))
    assert isinstance(build, poblink_mcp.Build)
    build = parse_build_string((fixtures_dir / "full-featured.xml").read_bytes())
    assert build.meta.level == 92


def test_parse_build_file_validate(tmp_path, fixtures_dir):
    path = tmp_path / "bad.xml"
    path.write_text(
        '<?xml version="1.0"?><PathOfBuilding2>'
        '<Build className="" level="1"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    with pytest.raises(poblink_mcp.ValidationError):
        parse_build_file(str(path), validate=True)


def test_parse_errors_are_wrapped(tmp_path):
    path = tmp_path / "broken.xml"
    path.write_text("<PathOfBuilding2>", encoding="utf-8")
    with pytest.raises(ParseError):
        parse_build_string(path.read_text())
