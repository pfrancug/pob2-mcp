"""Readable build differences (no PoB needed)."""

from __future__ import annotations

from poblink_mcp.build_diff import describe_diff


def test_identical_builds(full_build, fixtures_dir):
    import poblink_mcp

    other = poblink_mcp.Build.load(fixtures_dir / "full-featured.xml")
    assert describe_diff(full_build, other) == {"identical": True}


def test_level_and_passive_differences(full_build, fixtures_dir):
    import poblink_mcp

    other = poblink_mcp.Build.load(fixtures_dir / "full-featured.xml")
    other.meta.level = 50
    node = other.tree.nodes()[0]
    other.tree.deallocate(node)
    out = describe_diff(full_build, other, {node: {"name": "Some Node", "type": "Notable"}})
    assert out["identical"] is False
    assert out["basics"]["level"] == {"a": 92, "b": 50}
    assert out["passives"]["only_in_a"] == [{"id": node, "name": "Some Node", "type": "Notable"}]
