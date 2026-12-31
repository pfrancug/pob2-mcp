"""Tests for structural and semantic validation."""

from __future__ import annotations

import pytest

import pob2_mcp
from pob2_mcp.exceptions import ValidationError
from pob2_mcp.validation import Issue, ValidationReport, validate_build, validate_file

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n'


def make(sections: str, root: str = "PathOfBuilding2") -> str:
    return f"{HEADER}<{root}>\n{sections}\n</{root}>\n"


BUILD = '<Build className="Ranger" level="90" mainSocketGroup="1" targetVersion="0_1" viewMode="TREE"/>'


def codes(report: ValidationReport) -> list[str]:
    return [issue.code for issue in report.issues]


def test_minimal_valid_build(minimal_build):
    report = validate_build(minimal_build)
    assert report.ok
    assert isinstance(report, ValidationReport)
    assert len(report) == len(report.issues)


def test_missing_build_section():
    build = pob2_mcp.Build.loads(make("<Calcs/>"))
    report = validate_build(build)
    assert "E_NO_BUILD" in codes(report)
    assert report.errors


def test_build_attribute_problems():
    build = pob2_mcp.Build.loads(make(
        '<Build className="" level="0" viewMode="WHAT" targetVersion="9_9" '
        'mainSocketGroup="0"><PlayerStat stat="Life" value="abc"/></Build>'
    ))
    found = codes(validate_build(build))
    assert {"E_CLASS", "E_LEVEL", "W004", "W005", "W006", "W007"} <= set(found)


def test_level_not_integer_and_main_group_not_integer():
    build = pob2_mcp.Build.loads(make('<Build className="Ranger" level="x" mainSocketGroup="y"/>'))
    found = codes(validate_build(build))
    assert "E_LEVEL" in found
    assert "E_MAIN_GROUP" in found


def test_duplicate_and_unknown_sections():
    build = pob2_mcp.Build.loads(make(BUILD + BUILD + "<Mystery/>"))
    found = codes(validate_build(build))
    assert "E_DUPLICATE_SECTION" in found
    assert "W002" in found


def test_out_of_order_sections():
    build = pob2_mcp.Build.loads(make("<Notes/>" + BUILD))
    assert "W003" in codes(validate_build(build))


def test_items_validation():
    xml = make(
        BUILD
        + '<Items activeItemSet="1"><ItemSet id="1">'
        '<Slot itemId="1" name="Helmet"/>'
        '<Slot itemId="9" name="Boots"/>'
        '<Slot itemId="0" name="Unknown Slot"/>'
        '<RuneSlot runeName="None" slotName="Weird Rune"/>'
        '<Item id="1">Rarity: RARE\nName\nBase\n</Item>'
        '<Item id="1">not an item</Item>'
        '<Item id="2"></Item>'
        '<Item id="3">Rarity: BANANA\nX\n</Item>'
        "</ItemSet></Items>"
    )
    build = pob2_mcp.Build.loads(xml)
    found = codes(validate_build(build))
    assert "E_DUPLICATE_ITEM" in found
    assert "E_DANGLING_SLOT" in found
    assert "W011" in found
    assert "W012" in found
    assert "E_ITEM_TEXT" in found
    assert "W013" in found
    assert "W014" in found


def test_items_beside_the_item_sets_as_pob_saves_them():
    item = '<Item id="1">\n\t\tRarity: RARE\nName\nBase\n</Item>'
    sets = '<ItemSet id="{0}"><Slot itemId="1" name="Helmet"/><Slot itemId="{1}" name="Boots"/></ItemSet>'

    def found(second, items=item):
        return codes(validate_build(pob2_mcp.Build.loads(make(
            BUILD + f'<Items activeItemSet="1">{items}{sets.format(1, 0)}{sets.format(2, second)}</Items>'))))
    assert not {c for c in found(0) if c.startswith("E_")}
    assert "E_DANGLING_SLOT" in found(9)
    assert "E_DUPLICATE_ITEM" in found(0, item * 2) and "E_ITEM_TEXT" in found(0, item + '<Item id="2">x</Item>')


def test_missing_items_section():
    build = pob2_mcp.Build.loads(make(BUILD))
    assert "W010" in codes(validate_build(build))


def test_skills_validation():
    gems = "".join(
        f'<Gem nameSpec="G{i}" skillId="G{i}" level="20" quality="0"/>' for i in range(7)
    )
    xml = make(
        BUILD
        + '<Skills activeSkillSet="1"><SkillSet id="1">'
        f'<Skill groupCount="7">{gems}</Skill>'
        '<Skill><Gem level="abc" quality="xyz"/></Skill>'
        "</SkillSet></Skills>"
    )
    build = pob2_mcp.Build.loads(xml)
    found = codes(validate_build(build))
    assert "W021" in found
    assert "W022" in found
    assert "W023" in found
    assert "W024" in found
    assert "E_GEM_NO_NAME" in found


def test_main_socket_group_out_of_range():
    xml = make(
        '<Build className="Ranger" level="10" mainSocketGroup="4"/>'
        '<Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill><Gem skillId="A" nameSpec="A"/></Skill>'
        "</SkillSet></Skills>"
    )
    assert "W025" in codes(validate_build(pob2_mcp.Build.loads(xml)))


def test_missing_skills_section():
    assert "W020" in codes(validate_build(pob2_mcp.Build.loads(make(BUILD))))


def test_tree_validation():
    xml = make(
        BUILD
        + '<Tree activeSpec="5">'
        '<Spec nodes="1,abc" masteryEffects="{1,2,x}" classId="1" classInternalId="1"/>'
        "<Spec nodes=\"2\"/>"
        "</Tree>"
    )
    found = codes(validate_build(pob2_mcp.Build.loads(xml)))
    assert "W032" in found
    assert "E_NODE" in found
    assert "W033" in found
    assert "W034" in found
    assert "W035" in found


def test_tree_without_spec_and_missing_tree():
    assert "W031" in codes(validate_build(pob2_mcp.Build.loads(make(BUILD + '<Tree activeSpec="1"/>'))))
    assert "W030" in codes(validate_build(pob2_mcp.Build.loads(make(BUILD))))


def test_config_validation():
    xml = make(
        BUILD
        + '<Config activeConfigSet="1"><ConfigSet id="1">'
        '<Placeholder number="1"/>'
        '<Placeholder name="bad" number="abc"/>'
        '<Placeholder name="ok" number="5"/>'
        "</ConfigSet></Config>"
    )
    found = codes(validate_build(pob2_mcp.Build.loads(xml)))
    assert "E_PLACEHOLDER" in found
    assert "E_PLACEHOLDER_VALUE" in found


def test_legacy_root_warning(fixtures_dir):
    build = pob2_mcp.Build.load(fixtures_dir / "legacy-poe1.xml")
    assert "W001" in codes(validate_build(build))


def test_report_helpers():
    report = ValidationReport()
    report.add("warning", "W", "warn", "/x")
    assert report.ok
    assert report.warnings and not report.errors
    assert bool(report) is True
    assert "W" in str(report)
    report.add("error", "E", "bad")
    assert not report.ok
    assert bool(report) is False
    with pytest.raises(ValidationError) as excinfo:
        report.raise_if_invalid()
    assert len(excinfo.value.issues) == 1
    payload = report.to_dict()
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "E"
    assert list(iter(report)) == report.issues
    assert report.issues[0].to_dict()["path"] == "/x"
    assert "E" in str(Issue("error", "E", "bad", ""))


def test_report_empty_string():
    assert str(ValidationReport()) == "OK: no issues found"


def test_validate_file_ok_and_missing(fixtures_dir, tmp_path):
    assert validate_file(str(fixtures_dir / "full-featured.xml")).ok
    report = validate_file(str(tmp_path / "missing.xml"))
    assert not report.ok
    assert report.errors[0].code == "E_PARSE"


def test_validate_file_reports_parse_errors(tmp_path):
    broken = tmp_path / "broken.xml"
    broken.write_text("<PathOfBuilding2>", encoding="utf-8")
    report = validate_file(str(broken))
    assert report.errors[0].code == "E_PARSE"


def test_validate_accepts_document(minimal_build):
    report = validate_build(minimal_build.document)
    assert isinstance(report, ValidationReport)
