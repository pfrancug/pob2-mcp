"""Tests for package exports and top-level convenience functions."""

from __future__ import annotations

import pytest

import pob2_mcp


def test_version_and_exports():
    assert pob2_mcp.__version__
    for name in pob2_mcp.__all__:
        assert hasattr(pob2_mcp, name), name


def test_load_and_loads(fixtures_dir):
    path = fixtures_dir / "full-featured.xml"
    build = pob2_mcp.load(path)
    assert build.meta.level == 92
    build = pob2_mcp.loads(path.read_bytes())
    assert build.meta.class_name == "Ranger"


def test_save_and_serialize(tmp_path, full_build):
    target = tmp_path / "out.xml"
    assert pob2_mcp.save(full_build, target) == target
    text = pob2_mcp.serialize_build(full_build, force=True)
    assert text.startswith("<?xml")
    assert pob2_mcp.save_build_file(full_build, target) == target


def test_public_aliases():
    assert pob2_mcp.BuildEditor is pob2_mcp.Build
    assert pob2_mcp.ParseError.__mro__[1] is pob2_mcp.PoB2Error
    assert callable(pob2_mcp.validate_build)
    assert callable(pob2_mcp.diff_builds)
    assert pob2_mcp.ItemText("Rarity: NORMAL\nHat").rarity == "NORMAL"
