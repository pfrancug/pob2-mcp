"""Tests for poblink_mcp.xmlio: document parsing, serialization and atomic saving."""

from __future__ import annotations

from pathlib import Path

import pytest

import poblink_mcp
from poblink_mcp.exceptions import EditError, ParseError, SaveError
from poblink_mcp.xmlio import Document, append_child, insert_child_after, require_section, set_attribute, set_text_block


def test_from_bytes_preserves_declaration_and_trailing_newline(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    assert document.declaration == b'<?xml version="1.0" encoding="UTF-8"?>'
    assert document.root_tag == "PathOfBuilding2"
    assert document.to_bytes() == minimal_xml.encode()


def test_from_bytes_accepts_str_and_bytes(minimal_xml):
    assert Document.from_bytes(minimal_xml.encode()).root_tag == "PathOfBuilding2"
    assert Document.from_bytes(minimal_xml).root_tag == "PathOfBuilding2"


def test_from_bytes_empty_document_raises():
    with pytest.raises(ParseError, match="empty document"):
        Document.from_bytes(b"   \n")


def test_from_bytes_malformed_raises_with_location():
    with pytest.raises(ParseError) as excinfo:
        Document.from_bytes("<PathOfBuilding2><Build></PathOfBuilding2>", path="x.xml")
    assert "x.xml" in str(excinfo.value)


def test_from_bytes_wrong_root_raises():
    with pytest.raises(ParseError, match="unexpected root"):
        Document.from_bytes("<Nope/>")


def test_from_file_missing_raises(tmp_path):
    with pytest.raises(ParseError, match="file not found"):
        Document.from_file(tmp_path / "missing.xml")


def test_from_file_read_error(tmp_path, monkeypatch):
    target = tmp_path / "build.xml"
    target.write_text("<PathOfBuilding2/>")

    def boom(self):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_bytes", boom)
    with pytest.raises(ParseError, match="cannot read file"):
        Document.from_file(target)


def test_sections_lookup_and_iteration(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    assert document.section("Build") is not None
    assert document.section("Missing") is None
    assert [child.tag for child in document.iter_sections()][0] == "Build"
    assert len(document.sections("Build")) == 1


def test_ensure_section_creates_in_canonical_order(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    document.root.remove(document.section("Calcs"))
    created = document.ensure_section("Calcs")
    tags = [child.tag for child in document.iter_sections()]
    assert tags.index("Calcs") == 1
    assert created.getparent() is document.root
    # idempotent
    assert document.ensure_section("Calcs") is created


def test_ensure_section_appends_at_end(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    created = document.ensure_section("Custom")
    assert document.root[-1] is created
    assert created.tail.strip() == ""


def test_require_section_raises(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    with pytest.raises(EditError):
        require_section(document, "Nope")


def test_dirty_flag_and_force_serialization(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    assert not document.dirty
    document.touch()
    assert document.dirty
    assert document.to_bytes() == minimal_xml.encode()  # unchanged bytes still returned


def test_crlf_source_roundtrip(fixtures_dir):
    path = fixtures_dir / "crlf.xml"
    data = path.read_bytes()
    assert b"\r\n" in data
    document = Document.from_file(path)
    assert document.newline == b"\r\n"
    assert document.to_bytes(force=True) == data


def test_apostrophes_in_attributes_are_reencoded(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    build = document.section("Build")
    build.set("note", "Prospero's Coin")
    data = document.to_bytes(force=True)
    assert b"Prospero&apos;s Coin" in data


def test_apostrophe_spelling_in_text_is_preserved():
    # PoB writes item text with a raw apostrophe in most files and with
    # &apos; in Imported build.xml. Forced re-serialization must reproduce
    # whichever spelling the source used (both decode to the same text).
    raw = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<PathOfBuilding2>\n"
        b'\t<Items activeItemSet="1">\n'
        b'\t\t<Item id="1">\n'
        b"\t\t\tRarity: MAGIC\n"
        b"Analyst's Thawing Charm\n"
        b"\t\t</Item>\n"
        b"\t</Items>\n"
        b"</PathOfBuilding2>\n"
    )
    escaped = raw.replace(b"Analyst's", b"Analyst&apos;s")
    for source in (raw, escaped):
        document = Document.from_bytes(source)
        item = document.root.find("Items/Item")
        assert item.text.strip().splitlines()[-1] == "Analyst's Thawing Charm"
        assert document.to_bytes(force=True) == source


def test_apostrophe_marking_skips_attributes_comments_and_cdata():
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<PathOfBuilding2>\n"
        b'\t<!-- PoB&apos;s comment keeps its literal entity -->\n'
        b'\t<Notes name="PoB&apos;s note"><![CDATA[a&apos;b]]></Notes>\n'
        b"</PathOfBuilding2>\n"
    )
    document = Document.from_bytes(xml)
    notes = document.root.find("Notes")
    assert notes.get("name") == "PoB's note"
    assert notes.text == "a&apos;b"  # CDATA content is literal, not an entity
    assert document.to_bytes(force=True) == xml


def test_edited_text_drops_the_preserved_entity_spelling():
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<PathOfBuilding2>\n"
        b'\t<Notes>Analyst&apos;s Thawing Charm</Notes>\n'
        b"</PathOfBuilding2>\n"
    )
    document = Document.from_bytes(xml)
    document.root.find("Notes").text = "Analyst's New Name"
    document.touch()
    data = document.to_bytes()
    assert b"Analyst's New Name" in data
    assert b"&apos;" not in data


def test_newlines_in_attributes_survive_parse_and_serialization():
    # PoB writes quest reward text with a literal LF+tab inside the attribute.
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<PathOfBuilding2>\n"
        b'\t<Config activeConfigSet="1">\n'
        b'\t\t<ConfigSet id="1" title="Default">\n'
        b'\t\t\t<Input name="questAct 2Valley of the TitansMedallion"'
        b' string="30% increased Charm Charges Gained\n\t+1 Charm Slot"/>\n'
        b"\t\t</ConfigSet>\n"
        b"\t</Config>\n"
        b"</PathOfBuilding2>\n"
    )
    document = Document.from_bytes(xml)
    value = document.root.find("Config/ConfigSet/Input").get("string")
    assert value == "30% increased Charm Charges Gained\n\t+1 Charm Slot"
    assert document.to_bytes(force=True) == xml


def test_nil_boolean_loads_as_false(tmp_path):
    from poblink_mcp.parser import model_from_document

    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<PathOfBuilding2>\n"
        b'\t<Build className="Ranger" level="1" mainSocketGroup="1" targetVersion="0_1"/>\n'
        b"\t<Skills>\n"
        b'\t\t<SkillSet id="1">\n'
        b'\t\t\t<Skill enabled="true" includeInFullDPS="nil" label="" mainActiveSkill="1"'
        b' set1="1"><Gem enabled="true" gemId="X" level="1" quality="0"/></Skill>\n'
        b"\t\t</SkillSet>\n"
        b"\t</Skills>\n"
        b"</PathOfBuilding2>\n"
    )
    document = Document.from_bytes(xml)
    model = model_from_document(document)
    skill = model.skills.skill_sets[0].skills[0]
    assert skill.include_in_full_dps is False


def test_prologue_and_epilogue_preserved(fixtures_dir):
    path = fixtures_dir / "comments-cdata.xml"
    data = path.read_bytes()
    document = Document.from_file(path)
    assert b"<!-- generated" in document.prologue
    assert document.to_bytes(force=True) == data


def test_set_attribute_variants(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    build = document.section("Build")
    set_attribute(build, "level", 5)
    set_attribute(build, "flag", True)
    set_attribute(build, "flag2", False)
    assert build.get("level") == "5"
    assert build.get("flag") == "true"
    assert build.get("flag2") == "false"
    set_attribute(build, "flag", None)
    assert build.get("flag") is None


def test_set_text_block_existing_and_empty(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    notes = document.section("Notes")
    set_text_block(notes, "line one\nline two")
    assert "line one" in notes.text
    assert "line two" in notes.text
    set_text_block(notes, "")
    assert notes.text.strip() == ""


def test_set_text_block_inline_element(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    root = document.root
    from lxml import etree

    element = etree.SubElement(root, "Inline")
    element.tail = "\n"
    set_text_block(element, "hello")
    assert "hello" in element.text


def test_append_child_indentation(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    items = document.section("Items")
    from lxml import etree

    item_set = append_child(items, etree.Element("ItemSet"))
    assert item_set.tail == "\n\t"
    slot = append_child(item_set, etree.Element("Slot"))
    assert item_set.text == "\n\t\t\t"
    assert slot.tail == "\n\t\t"


def test_insert_child_after(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    root = document.root
    from lxml import etree

    new = etree.Element("Middle")
    build = document.section("Build")
    insert_child_after(root, new, build)
    assert root.index(new) == root.index(build) + 1
    assert new.tail == build.tail

    appended = insert_child_after(root, etree.Element("Last"), None)
    assert root[-1] is appended


def test_write_atomic_and_backup(tmp_path, minimal_xml):
    document = Document.from_bytes(minimal_xml)
    target = tmp_path / "build.xml"
    written = document.write_atomic(target)
    assert written == target
    assert target.read_bytes() == minimal_xml.encode()
    assert not document.dirty
    assert not list(tmp_path.glob("*.tmp"))

    document = Document.from_file(target)
    document.touch()
    document.write_atomic(backup=True)
    backup = target.with_suffix(".xml.bak")
    assert backup.exists()
    assert backup.read_bytes() == minimal_xml.encode()


def test_write_without_path_raises(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    with pytest.raises(SaveError, match="no output path"):
        document.write_atomic()


def test_write_non_atomic(tmp_path, minimal_xml):
    document = Document.from_bytes(minimal_xml)
    target = tmp_path / "plain.xml"
    document.write_atomic(target, atomic=False)
    assert target.read_text(encoding="utf-8").startswith("<?xml")


def test_write_atomic_failure_cleans_tmp(tmp_path, minimal_xml, monkeypatch):
    document = Document.from_bytes(minimal_xml)
    target = tmp_path / "build.xml"
    target.write_bytes(b"old")

    def boom(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr("poblink_mcp.xmlio.os.replace", boom)
    with pytest.raises(SaveError, match="cannot write"):
        document.write_atomic(target, backup=False)
    assert target.read_bytes() == b"old"
    assert not list(tmp_path.glob("*.tmp"))


def test_backup_failure(minimal_xml, tmp_path, monkeypatch):
    document = Document.from_bytes(minimal_xml)
    target = tmp_path / "build.xml"
    target.write_bytes(b"old")

    def boom(src, dst):
        raise OSError("copy failed")

    monkeypatch.setattr("poblink_mcp.xmlio.shutil.copy2", boom)
    with pytest.raises(SaveError, match="cannot create backup"):
        document.write_atomic(target, backup=True)


def test_to_xml(minimal_xml):
    document = Document.from_bytes(minimal_xml)
    assert document.to_xml().startswith("<?xml")
