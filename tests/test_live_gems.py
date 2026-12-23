"""Gem primitives: XML shape, ordering, and PoB-driven gem validation."""

from __future__ import annotations

import re

import pytest

from pob2_mcp import loads, serialize_build
from pob2_mcp.exceptions import EditError, NotFoundError
from pob2_mcp.live_gems import (
    add_gem,
    create_group,
    read_skill_groups,
    remove_gem,
    remove_group,
    replace_gem,
    set_active_skill_set,
    set_gem,
    set_group,
    set_main_group,
)
from pob2_mcp.live_validate import (
    LiveValidationError,
    gem_catalogue,
    resolve_gem,
    validate_gem,
)

MINIMAL = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
    <Build level="1" className="Ranger" ascendClassName="None" mainSocketGroup="1"/>
    <Tree activeSpec="1"/>
    <Skills activeSkillSet="1">
        <SkillSet id="1"/>
    </Skills>
    <Items activeItemSet="1"/>
    <Config/>
</PathOfBuilding2>
"""

FIREBALL = {
    "name": "Fireball",
    "gem_id": "Metadata/Items/Gem/SkillGemFireball",
    "variant_id": "Fireball",
    "skill_id": "FireballPlayer",
    "gem_type": "Spell",
    "max_level": 20,
    "level_ceiling": 20,
}
SPARK = {
    "name": "Spark",
    "gem_id": "Metadata/Items/Gems/SkillGemSpark",
    "variant_id": "Spark",
    "skill_id": "SparkPlayer",
    "gem_type": "Spell",
    "max_level": 20,
    "level_ceiling": 20,
}
SUPPORT = {
    "name": "Impact Shockwave",
    "gem_id": "Metadata/Items/Gems/SupportGemImpactShockwave",
    "variant_id": "ImpactShockwaveSupport",
    "skill_id": "ImpactShockwaveSupportPlayer",
    "gem_type": "Support",
    "max_level": 1,
    "level_ceiling": 20,
}


@pytest.fixture()
def build():
    return loads(MINIMAL)


# --- reading ---------------------------------------------------------------


def test_empty_build_has_no_groups(build):
    payload = read_skill_groups(build)
    assert payload["groups"] == []
    assert payload["gem_count"] == 0
    assert payload["main_socket_group"] == 1
    assert payload["skill_sets"][0]["active"] is True


def test_create_group_then_read(build):
    create_group(build, "Boss")
    payload = read_skill_groups(build)
    assert [group["label"] for group in payload["groups"]] == ["Boss"]
    assert payload["groups"][0]["gems"] == []


# --- writing ---------------------------------------------------------------


def test_add_gem_writes_the_attributes_pob_reads(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=20, quality=0)
    group = build.document.ensure_section("Skills")[0][0]
    gem = group[0]
    assert gem.tag == "Gem"
    assert gem.get("nameSpec") == "Fireball"
    assert gem.get("gemId") == "Metadata/Items/Gem/SkillGemFireball"
    assert gem.get("variantId") == "Fireball"
    assert gem.get("skillId") == "FireballPlayer"
    assert gem.get("level") == "20"
    assert gem.get("enabled") == "true"


def test_add_gem_appends_and_inserts_by_position(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=20)
    add_gem(build, 1, SPARK, level=20)
    add_gem(build, 1, SUPPORT, level=1, position=2)

    names = [gem["name"] for gem in read_skill_groups(build)["groups"][0]["gems"]]
    assert names == ["Fireball", "Impact Shockwave", "Spark"]


def test_replace_gem_keeps_position(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=20)
    add_gem(build, 1, SUPPORT, level=1)
    result = replace_gem(build, 1, 1, SPARK, level=19)

    assert result["old"] == "Fireball"
    assert result["new"] == "Spark"
    gems = read_skill_groups(build)["groups"][0]["gems"]
    assert [(gem["index"], gem["name"], gem["level"]) for gem in gems] == [
        (1, "Spark", 19),
        (2, "Impact Shockwave", 1),
    ]


def test_remove_gem_removes_only_that_slot(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=20)
    add_gem(build, 1, SPARK, level=20)
    remove_gem(build, 1, 1)
    names = [gem["name"] for gem in read_skill_groups(build)["groups"][0]["gems"]]
    assert names == ["Spark"]


def test_set_gem_level_quality_enabled(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=1)
    set_gem(build, 1, 1, level=21, quality=20, enabled=False)
    gem = read_skill_groups(build)["groups"][0]["gems"][0]
    assert (gem["level"], gem["quality"], gem["enabled"]) == (21, 20, False)


def test_set_gem_requires_an_argument(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=1)
    with pytest.raises(EditError):
        set_gem(build, 1, 1)


def test_set_main_group_marks_one_group(build):
    create_group(build, "one")
    create_group(build, "two")
    set_main_group(build, 2)
    payload = read_skill_groups(build)
    assert payload["main_socket_group"] == 2
    assert [group["main"] for group in payload["groups"]] == [False, True]


def test_unknown_indices_are_reported(build):
    create_group(build)
    add_gem(build, 1, FIREBALL, level=1)
    with pytest.raises(NotFoundError):
        add_gem(build, 2, SPARK, level=1)
    with pytest.raises(NotFoundError):
        remove_gem(build, 1, 5)
    with pytest.raises(NotFoundError):
        set_main_group(build, 3)


def test_ordering_survives_a_serialize_round_trip(build):
    create_group(build, "main")
    add_gem(build, 1, FIREBALL, level=20)
    add_gem(build, 1, SUPPORT, level=1)
    add_gem(build, 1, SPARK, level=20)
    create_group(build, "second")
    add_gem(build, 2, SPARK, level=1)
    set_main_group(build, 2)

    reparsed = loads(serialize_build(build))
    payload = read_skill_groups(reparsed)
    assert payload["main_socket_group"] == 2
    assert [group["label"] for group in payload["groups"]] == ["main", "second"]
    assert [gem["name"] for gem in payload["groups"][0]["gems"]] == [
        "Fireball",
        "Impact Shockwave",
        "Spark",
    ]
    assert [gem["name"] for gem in payload["groups"][1]["gems"]] == ["Spark"]


def test_set_active_skill_set_validates_the_id(build):
    with pytest.raises(NotFoundError):
        set_active_skill_set(build, "9")
    set_active_skill_set(build, "1")


# --- PoB-driven validation -------------------------------------------------


class FakeBridge:
    """Answers the paged gem probe with a fixed catalogue."""

    def __init__(self, records, page_size=2):
        self.records = sorted(records, key=lambda record: record["name"])
        self.page_size = page_size
        self.calls = 0

    def eval(self, code: str):
        self.calls += 1
        match = re.search(r"\)\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*$", code.strip())
        if match:
            start, count = int(match.group(1)), int(match.group(2))
        else:  # pragma: no cover - the probe always ends with (start, count)
            start, count = 1, self.page_size
        page = self.records[start - 1 : start - 1 + count]
        return {"total": len(self.records), "next_index": start + count, "items": page}


CATALOGUE = [
    {"name": "Fireball", "gem_id": "Metadata/Items/Gem/SkillGemFireball",
     "variant_id": "Fireball", "skill_id": "FireballPlayer", "gem_type": "Spell", "max_level": 20},
    {"name": "Firebolt", "gem_id": "Metadata/Items/Gem/SkillGemFirebolt",
     "variant_id": "Firebolt", "skill_id": "FireboltPlayer", "gem_type": "Spell", "max_level": 20},
    {"name": "Spark", "gem_id": "Metadata/Items/Gems/SkillGemSpark",
     "variant_id": "Spark", "skill_id": "SparkPlayer", "gem_type": "Spell", "max_level": 20},
    {"name": "Spark", "gem_id": "Metadata/Items/Gems/SkillGemSparkUnique",
     "variant_id": "UniqueSpark", "skill_id": "SparkPlayer", "gem_type": "Spell", "max_level": 20},
    {"name": "Impact Shockwave", "gem_id": "Metadata/Items/Gems/SupportGemImpactShockwave",
     "variant_id": "ImpactShockwaveSupport", "skill_id": "ImpactShockwaveSupportPlayer",
     "gem_type": "Support", "max_level": 1},
]


def test_catalogue_pages_until_done():
    bridge = FakeBridge(CATALOGUE)
    names = [record["name"] for record in gem_catalogue(bridge, force=True, page_size=2)]
    assert names == ["Fireball", "Firebolt", "Impact Shockwave", "Spark", "Spark"]
    assert bridge.calls == 3


def test_resolve_prefers_the_variant_matching_the_name():
    bridge = FakeBridge(CATALOGUE)
    record = resolve_gem(bridge, "Spark")
    assert record["gem_id"] == "Metadata/Items/Gems/SkillGemSpark"
    assert record["variants"] == 2


def test_unknown_gem_is_rejected_with_suggestions():
    bridge = FakeBridge(CATALOGUE)
    with pytest.raises(LiveValidationError) as excinfo:
        resolve_gem(bridge, "Fireballz")
    issue = excinfo.value.issues[0]
    assert "Fireball" in issue.suggestions
    assert "PoB would drop it" in issue.message


def test_gem_level_ceiling_comes_from_pob_data():
    bridge = FakeBridge(CATALOGUE)
    with pytest.raises(LiveValidationError):
        validate_gem(bridge, "Fireball", level=21)
    record = validate_gem(bridge, "Fireball", level=20, quality=20)
    assert record["level"] == 20
    assert record["quality"] == 20


def test_supports_get_the_generic_level_window():
    bridge = FakeBridge(CATALOGUE)
    record = validate_gem(bridge, "Impact Shockwave", level=20)
    assert record["level_ceiling"] == 20


# --- groups ----------------------------------------------------------------


def _three_groups(build):
    for label, gem in (("One", FIREBALL), ("Two", SPARK), ("Three", FIREBALL)):
        create_group(build, label)
        add_gem(build, len(read_skill_groups(build)["groups"]), gem, level=20)


def _labels(build):
    return [group["label"] for group in read_skill_groups(build)["groups"]]


def _calcs_group(build):
    return build.document.section("Calcs")[0].get("number")


def test_remove_group_keeps_the_main_and_calcs_group_on_the_same_skill():
    build = loads(MINIMAL.replace("<Config/>", '<Calcs><Input name="skill_number" number="3"/></Calcs><Config/>'))
    _three_groups(build)
    set_main_group(build, 3)
    done = remove_group(build, 1)
    assert done["removed"] == 1 and done["gems"] == ["Fireball"] and "note" not in done
    assert _labels(build) == ["Two", "Three"]
    assert read_skill_groups(build)["main_socket_group"] == 2
    assert _calcs_group(build) == "2"
    done = remove_group(build, 2)
    assert done["main_group"] == 1 and "main skill group" in done["note"]
    remove_group(build, 1)
    assert _labels(build) == [] and read_skill_groups(build)["main_socket_group"] == 1


def test_set_group_renames_and_switches(build):
    _three_groups(build)
    done = set_group(build, 2, label="Clear", enabled=False)
    assert done["before"] == {"label": "Two", "enabled": True}
    assert done["after"] == {"label": "Clear", "enabled": False} and "note" not in done
    assert "PoB calculates even when it is off" in set_group(build, 1, enabled=False)["note"]
    with pytest.raises(EditError):
        set_group(build, 1)
    with pytest.raises(NotFoundError):
        set_group(build, 4, enabled=True)


def test_groups_pob_makes_itself_can_only_be_switched_off(build):
    _three_groups(build)
    element = build.document.ensure_section("Skills")[0][1]
    element.set("source", "Tree:5817")
    assert read_skill_groups(build)["groups"][1]["source"] == "Tree:5817"
    with pytest.raises(EditError, match="switch it off"):
        remove_group(build, 2)
    with pytest.raises(EditError, match="switch the group off"):
        set_gem(build, 2, 1, enabled=False)
    add_gem(build, 2, SUPPORT, level=1)
    assert set_gem(build, 2, 2, enabled=False)["after"]["enabled"] is False
    assert set_group(build, 2, enabled=False)["after"]["enabled"] is False


def test_settings_pob_keeps_of_a_removed_group_are_not_a_group(build):
    """PoB stores them at the end of the set, marked removed="true"."""
    _three_groups(build)
    build.document.ensure_section("Skills")[0][2].set("removed", "true")
    assert _labels(build) == ["One", "Two"]
    assert create_group(build, "New")["added"] == 3
    assert add_gem(build, 3, SPARK)["name"] == "Spark"
    assert _labels(build) == ["One", "Two", "New"]
    assert read_skill_groups(build)["groups"][2]["gems"][0]["name"] == "Spark"
