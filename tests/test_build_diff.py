"""Readable build differences (no PoB needed)."""

from __future__ import annotations

from pob2_mcp.build_diff import describe_diff


def test_identical_builds(full_build, fixtures_dir):
    import pob2_mcp

    other = pob2_mcp.Build.load(fixtures_dir / "full-featured.xml")
    assert describe_diff(full_build, other) == {"identical": True}


def test_level_and_passive_differences(full_build, fixtures_dir):
    import pob2_mcp

    other = pob2_mcp.Build.load(fixtures_dir / "full-featured.xml")
    other.meta.level = 50
    node = other.tree.nodes()[0]
    other.tree.deallocate(node)
    out = describe_diff(full_build, other, {node: {"name": "Some Node", "type": "Notable"}})
    assert out["identical"] is False
    assert out["basics"]["level"] == {"a": 92, "b": 50}
    assert out["passives"]["only_in_a"] == [{"id": node, "name": "Some Node", "type": "Notable"}]


def test_another_quest_reward_pick_is_a_difference(full_build, fixtures_dir):
    import pob2_mcp

    other = pob2_mcp.Build.load(fixtures_dir / "full-featured.xml")
    node = other.tree.nodes()[0]
    full_build.tree.set_variant_choice(node, 501)
    other.tree.set_variant_choice(node, 502)
    out = describe_diff(full_build, other, {node: {"name": "Clan Relics", "type": "Notable"}})
    assert out["identical"] is False
    assert out["passives"]["reward_choices"] == [
        {"id": node, "name": "Clan Relics", "type": "Notable", "a_effect_id": 501, "b_effect_id": 502}]
    other.tree.set_variant_choice(node, None)
    assert describe_diff(full_build, other)["passives"]["reward_choices"][0]["b_effect_id"] is None
