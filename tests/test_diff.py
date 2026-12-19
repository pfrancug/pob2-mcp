"""Tests for semantic diffing."""

from __future__ import annotations

import json

import pytest

import poblink_mcp
from poblink_mcp.diff import Change, DiffResult, diff_builds, diff_files


def test_identical_builds_have_no_changes(fixtures_dir):
    left = poblink_mcp.Build.load(fixtures_dir / "full-featured.xml")
    right = poblink_mcp.Build.load(fixtures_dir / "full-featured.xml")
    changes = diff_builds(left, right)
    assert changes == []
    assert not changes.changed
    assert changes.summary() == "0 change(s): 0 added, 0 removed, 0 modified"


def test_level_change_is_reported(tmp_path, full_build):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    full_build.save(original)
    full_build.meta.level = 50
    full_build.save(modified)

    changes = diff_builds(poblink_mcp.Build.load(original), poblink_mcp.Build.load(modified))
    assert len(changes) == 1
    change = changes[0]
    assert change.path == "/Build@level"
    assert change.kind == "modified"
    assert change.old == "92"
    assert change.new == "50"
    assert "level" in str(change)
    assert changes.to_dict()[0]["old"] == "92"


def test_node_allocation_diff(tmp_path, full_build):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    full_build.save(original)
    full_build.allocate(777001)
    full_build.save(modified)

    changes = diff_files(str(original), str(modified))
    assert any(change.path.endswith("@nodes") for change in changes)


def test_item_text_diff(tmp_path, full_build):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    full_build.save(original)
    full_build.get_item("Helmet").mods.add("+50 to maximum Mana")
    full_build.save(modified)

    changes = diff_files(str(original), str(modified))
    text_changes = [change for change in changes if change.path.endswith("text()")]
    assert text_changes
    assert any("+50 to maximum Mana" in (change.new or "") for change in text_changes)


def test_section_added_and_removed(tmp_path, full_build):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    full_build.save(original)

    from lxml import etree

    section = etree.SubElement(full_build.document.root, "Custom")
    section.set("hello", "world")
    full_build.document.touch()
    full_build.save(modified)

    changes = diff_files(str(original), str(modified))
    assert any(change.kind == "added" and change.path.startswith("/Custom") for change in changes)

    reverse = diff_builds(poblink_mcp.Build.load(modified), poblink_mcp.Build.load(original))
    assert any(change.kind == "removed" and change.path.startswith("/Custom") for change in reverse)


def test_attribute_removed_and_added(tmp_path, full_build):
    original = tmp_path / "a.xml"
    modified = tmp_path / "b.xml"
    full_build.save(original)
    build_element = full_build.document.section("Build")
    build_element.attrib.pop("viewMode", None)
    build_element.set("newAttr", "1")
    full_build.document.touch()
    full_build.save(modified)

    changes = diff_files(str(original), str(modified))
    paths = {change.path: change for change in changes}
    assert paths["/Build@viewMode"].old == "TREE"
    assert paths["/Build@viewMode"].new is None
    assert paths["/Build@newAttr"].old is None
    assert paths["/Build@newAttr"].new == "1"


def test_change_serialization():
    change = Change("/Build@level", "modified", "1", "2")
    assert json.loads(json.dumps(change.to_dict())) == {
        "path": "/Build@level",
        "kind": "modified",
        "old": "1",
        "new": "2",
    }
    added = Change("/X", "added", None, "<X>")
    removed = Change("/Y", "removed", "<Y>", None)
    assert str(added).startswith("+")
    assert str(removed).startswith("-")
    assert "change(s)" in DiffResult([added, removed]).summary()
    assert "change(s)" in DiffResult([added]).summary()
    assert DiffResult([added, removed]).to_dict()[1]["kind"] == "removed"
