"""PoB keeps an item once; every slot, item set and passive tree that uses it points at it. An edit
of one of them must leave the others as they are."""

import pytest

from pob2_mcp import Build, core_cli, live_edit

HELMET = "Rarity: RARE\nOld Crown\nIron Helm\nGrants Skill: Level 5 Spark"
XML = f"""<PathOfBuilding2>
<Build className="Ranger" level="90"/>
<Items activeItemSet="1">
<Item id="1">{HELMET}</Item><Item id="2">Rarity: RARE\nOld Eye\nRuby</Item>
<ItemSet id="1"><Slot name="Helmet" itemId="1"/><Slot name="Boots" itemId="0"/></ItemSet>
<ItemSet id="2" title="Boss"><Slot name="Helmet" itemId="1"/></ItemSet>
</Items>
<Skills activeSkillSet="1"><SkillSet id="1">
<Skill source="Item:1:Old Crown, Iron Helm" slot="Helmet"><Gem nameSpec="Spark"/></Skill>
<Skill source="Item:12:Else" slot="Helmet"><Gem nameSpec="Arc"/></Skill>
</SkillSet></Skills>
<Tree activeSpec="1">
<Spec nodes="5"><Sockets><Socket nodeId="5" itemId="2"/></Sockets></Spec>
<Spec nodes="5"><Sockets><Socket nodeId="5" itemId="2"/></Sockets></Spec>
</Tree>
</PathOfBuilding2>"""


@pytest.fixture
def build():
    return Build.loads(XML)


def _other(build, slot):
    """The text of the item the second item set, or the second tree, has."""
    if slot == "Helmet":
        item_id = build.items.slots("2")["Helmet"]
    else:
        item_id = build.tree.element.findall("Spec")[1].find("Sockets/Socket").get("itemId")
    item = build.items.get_item_by_id(item_id)
    return item and item.raw_text


@pytest.mark.parametrize("slot, name", [("Helmet", "Old Crown"), ("Jewel 5", "Old Eye")])
def test_the_others_keep_the_item(build, slot, name):
    done = live_edit.remove_item(build, slot)
    assert "stays" in done["note"] and build.items.get_item(slot) is None and name in _other(build, slot)

    again = Build.loads(XML)
    done = live_edit.set_item(again, slot, "Rarity: RARE\nNew One\nIron Helm\n")
    assert "stays" in done["note"] and "New One" in again.items.get_item(slot).raw_text and name in _other(again, slot)
    done = live_edit.set_item(again, slot, "Rarity: RARE\nNewer\nIron Helm\n")  # its own now
    assert "note" not in done and len(again.items.items()) == 3
    assert "note" not in live_edit.remove_item(again, slot) and len(again.items.items()) == 2


def test_an_item_nothing_else_uses_leaves_the_build(build):
    live_edit.remove_item(build, "Helmet")
    build.items.remove_item("Helmet", item_set="2")
    assert build.items.get_item_by_id("1") is None


def test_the_groups_the_old_item_granted_go_with_the_new_one(build):
    live_edit.set_item(build, "Helmet", HELMET.replace("Level 5", "Level 6"))
    assert [g.element.get("source") for g in build.skills.groups()] == ["Item:3:Old Crown, Iron Helm", "Item:12:Else"]


def test_the_summary_counts_an_item_once(build):
    assert "2 (2 items)" in core_cli.summary(build)


def test_custom_modifiers_go_in_a_block_of_their_own(build):
    def blocks():
        return {b.get("title"): "".join(b.itertext()).split("\n") for b in
                live_edit.active_config_set(build).findall("CustomModifierBlock")}
    live_edit.add_custom_mods(build, ["mine"])
    live_edit.active_config_set(build).find("CustomModifierBlock").set("title", "Default")
    first = live_edit.set_config(build, "customMods", "+5 to Strength\n\n+6 to Dexterity")
    assert first["new"] == ["+5 to Strength", "+6 to Dexterity"] and first["other_blocks_kept"] == ["Default"]
    second = live_edit.set_config(build, "customModifiers", ["+7 to Strength"])
    assert second["old"] == first["new"] and "+7 to Strength" in "".join(blocks()["pob2-mcp"])
    assert live_edit.set_config(build, "customMods", None)["new"] is None
    assert list(blocks()) == ["Default"] and live_edit.config_inputs(build) == {}
