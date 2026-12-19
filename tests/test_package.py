"""Tests for package exports and top-level convenience functions."""

from __future__ import annotations

import pytest

import poblink_mcp


def test_version_and_exports():
    assert poblink_mcp.__version__
    for name in poblink_mcp.__all__:
        assert hasattr(poblink_mcp, name), name


def test_load_and_loads(fixtures_dir):
    path = fixtures_dir / "full-featured.xml"
    build = poblink_mcp.load(path)
    assert build.meta.level == 92
    build = poblink_mcp.loads(path.read_bytes())
    assert build.meta.class_name == "Ranger"


def test_save_and_serialize(tmp_path, full_build):
    target = tmp_path / "out.xml"
    assert poblink_mcp.save(full_build, target) == target
    text = poblink_mcp.serialize_build(full_build, force=True)
    assert text.startswith("<?xml")
    assert poblink_mcp.save_build_file(full_build, target) == target


def test_public_aliases():
    assert poblink_mcp.BuildEditor is poblink_mcp.Build
    assert poblink_mcp.ParseError.__mro__[1] is poblink_mcp.PoB2Error
    assert callable(poblink_mcp.validate_build)
    assert callable(poblink_mcp.diff_builds)
    assert poblink_mcp.ItemText("Rarity: NORMAL\nHat").rarity == "NORMAL"
