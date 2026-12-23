"""Tests for raw PoB item text parsing and editing."""

from __future__ import annotations

import pytest

from pob2_mcp.exceptions import EditError
from pob2_mcp.itemtext import ItemText


RARE = (
    "Rarity: RARE\n"
    "Doom Casque\n"
    "Iron Hat\n"
    "--------\n"
    "Quality: +20% (augmented)\n"
    "Armour: 120 (augmented)\n"
    "--------\n"
    "Requirements:\n"
    "Level: 65\n"
    "Str: 40\n"
    "--------\n"
    "Item Level: 84\n"
    "--------\n"
    "Implicits: 1\n"
    "+16% to Cold Resistance\n"
    "--------\n"
    "+45 to maximum Life\n"
    "--------\n"
    "+12% to Chaos Resistance (crafted)\n"
    "--------\n"
    "+8% to Lightning Resistance (fractured)"
)

UNIQUE = (
    "Rarity: UNIQUE\n"
    "Meginord's Girdle\n"
    "Plate Belt\n"
    "--------\n"
    "Item Level: 75\n"
    "--------\n"
    "+50 to Strength\n"
    "--------\n"
    "Rune: +10 to Dexterity"
)


def test_parse_header_and_properties():
    item = ItemText(RARE)
    assert item.rarity == "RARE"
    assert item.name == "Doom Casque"
    assert item.base_type == "Iron Hat"
    assert item.property("Item Level") == "84"
    assert item.property("Quality") == "+20% (augmented)"
    assert item.property("Missing") is None


def test_parse_mod_kinds():
    item = ItemText(RARE)
    assert item.mods("implicit") == ["+16% to Cold Resistance"]
    assert item.mods("explicit") == ["+45 to maximum Life"]
    assert item.mods("crafted") == ["+12% to Chaos Resistance"]
    assert item.mods("fractured") == ["+8% to Lightning Resistance"]
    assert item.mods() == [
        "+16% to Cold Resistance",
        "+45 to maximum Life",
        "+12% to Chaos Resistance",
        "+8% to Lightning Resistance",
    ]
    assert ("crafted", "+12% to Chaos Resistance") in item.all_mods()


def test_normal_item_header():
    item = ItemText("Rarity: NORMAL\nPlate Vest\n--------\nItem Level: 82\n")
    assert item.name == ""
    assert item.base_type == "Plate Vest"


def test_magic_item_header():
    item = ItemText("Rarity: MAGIC\nWanderlust\nRunning Shoes\n")
    assert item.name == ""
    assert item.base_type == "Running Shoes"


def test_rune_prefix_is_rune_mod():
    item = ItemText(UNIQUE)
    assert item.mods("rune") == ["+10 to Dexterity"]
    assert item.name == "Meginord's Girdle"


def test_roundtrip_text_is_identical():
    assert ItemText(RARE).to_text() == RARE
    assert ItemText(UNIQUE).to_text() == UNIQUE
    assert ItemText(RARE + "\n").to_text() == RARE + "\n"


def test_empty_item_text():
    item = ItemText("")
    assert item.rarity == "NORMAL"
    assert item.base_type == ""
    assert item.to_text() == ""
    assert item.mods() == []


def test_add_explicit_and_crafted_mods():
    item = ItemText(RARE)
    item.add_mod("+30 to Dexterity")
    assert "+30 to Dexterity" in item.mods("explicit")
    item.add_mod("+5% to Spell Suppression", "crafted")
    assert "+5% to Spell Suppression" in item.mods("crafted")
    assert "+30 to Dexterity" in item.to_text()


def test_add_implicit_updates_count():
    item = ItemText(RARE)
    item.add_mod("+10% to Fire Resistance", "implicit")
    assert item.mods("implicit") == [
        "+16% to Cold Resistance",
        "+10% to Fire Resistance",
    ]
    assert "Implicits: 2" in item.to_text()


def test_add_implicit_to_item_without_implicits():
    item = ItemText(UNIQUE)
    item.add_mod("+10% to Fire Resistance", "implicit")
    assert item.mods("implicit") == ["+10% to Fire Resistance"]
    assert "Implicits: 1" in item.to_text()


def test_add_duplicate_raises():
    item = ItemText(RARE)
    with pytest.raises(EditError, match="already present"):
        item.add_mod("+45 to maximum Life")


def test_add_unknown_kind_raises():
    with pytest.raises(EditError, match="unknown mod kind"):
        ItemText(RARE).add_mod("+1", "bogus")


def test_add_blank_mod_raises():
    with pytest.raises(EditError, match="must not be empty"):
        ItemText(RARE).add_mod("   ")


def test_remove_mod_by_kind_and_any():
    item = ItemText(RARE)
    assert item.remove_mod("+45 to maximum Life", "explicit")
    assert "+45 to maximum Life" not in item.to_text()
    assert item.remove_mod("+12% to Chaos Resistance")
    assert not item.remove_mod("+12% to Chaos Resistance")
    assert not item.remove_mod("+1", "implicit")


def test_remove_implicit_decrements_count():
    item = ItemText(RARE)
    assert item.remove_mod("+16% to Cold Resistance", "implicit")
    assert "Implicits: 0" in item.to_text()


def test_set_mods_replaces_block():
    item = ItemText(RARE)
    item.set_mods(["+1 to Strength", "+2 to Dexterity"], "explicit")
    assert item.mods("explicit") == ["+1 to Strength", "+2 to Dexterity"]
    assert "+45 to maximum Life" not in item.to_text()


def test_set_mods_implicit_resets_count():
    item = ItemText(RARE)
    item.set_mods(["+1% to Fire Resistance", "+2% to Cold Resistance"], "implicit")
    assert "Implicits: 2" in item.to_text()
    item.set_mods(["+3% to Lightning Resistance"], "implicit")
    assert "Implicits: 1" in item.to_text()


def test_set_mods_creates_new_block():
    item = ItemText(UNIQUE)
    item.set_mods(["+5% to Block"], "enchant")
    assert item.mods("enchant") == ["+5% to Block"]


def test_kind_markers_are_recognised():
    text = (
        "Rarity: RARE\nX\nY\n--------\n"
        "+1 to Strength (implicit)\n--------\n"
        "+2 to Dexterity (crafted)\n--------\n"
        "+3 to Intelligence (enchant)\n"
    )
    item = ItemText(text)
    assert item.mods("implicit") == ["+1 to Strength"]
    assert item.mods("crafted") == ["+2 to Dexterity"]
    assert item.mods("enchant") == ["+3 to Intelligence"]
    item.remove_mod("+2 to Dexterity")
    assert "+2 to Dexterity" not in item.to_text()


def test_unmarked_blocks_follow_pob_order():
    text = (
        "Rarity: RARE\nX\nY\n"
        "--------\n+1 to Strength\n"
        "--------\n+2 to Dexterity\n"
        "--------\n+3 to Intelligence\n"
    )
    item = ItemText(text)
    assert item.mods("explicit") == ["+1 to Strength"]
    assert item.mods("crafted") == ["+2 to Dexterity"]
    assert item.mods("fractured") == ["+3 to Intelligence"]


def test_property_lookup_ignores_mod_lines():
    item = ItemText(RARE)
    assert item.property("Level") == "65"
    assert item.property("not there") is None


def test_sockets_block_classification():
    text = (
        "Rarity: RARE\nX\nY\n--------\nSockets: R-R-G\n"
        "--------\n+1 to Strength\n"
    )
    item = ItemText(text)
    assert item.mods("explicit") == ["+1 to Strength"]


def test_blank_blocks_are_skipped():
    text = "Rarity: RARE\nX\nY\n--------\n\n--------\n+1 to Strength\n"
    item = ItemText(text)
    assert item.mods() == ["+1 to Strength"]


POB_RING = (
    "Rarity: RARE\nGale Circle\nSapphire Ring\nUnique ID: abc\nItem Level: 80\nImplicits: 1\n"
    "{tags:cold}+28% to Cold Resistance\n+19 to maximum Life\n\n+26% to Fire Resistance"
)


def test_pob_item_title_stops_at_the_first_property():
    from pob2_mcp.itemtext import pob_item_title
    assert pob_item_title(POB_RING) == "Gale Circle / Sapphire Ring"
    assert pob_item_title("Rarity: NORMAL\nUltimate Life Flask\nUnique ID: x\nImplicits: 0") == "Ultimate Life Flask"


def test_pob_item_mods_split_implicit_and_explicit_lines():
    from pob2_mcp.itemtext import pob_item_mods
    mods = pob_item_mods(POB_RING)
    assert [(k, t) for k, _, t in mods] == [("implicit", "+28% to Cold Resistance"),
                                            ("explicit", "+19 to maximum Life"),
                                            ("explicit", "+26% to Fire Resistance")]
    assert pob_item_mods("Rarity: NORMAL\nPlain") == []


def test_pob_item_without_drops_one_line_and_fixes_the_implicit_count():
    from pob2_mcp.itemtext import pob_item_mods, pob_item_without
    index = {t: i for _, i, t in pob_item_mods(POB_RING)}
    no_implicit = pob_item_without(POB_RING, index["+28% to Cold Resistance"])
    assert "Implicits: 0" in no_implicit and "Cold Resistance" not in no_implicit
    assert "+19 to maximum Life" in no_implicit
    no_life = pob_item_without(POB_RING, index["+19 to maximum Life"])
    assert "Implicits: 1" in no_life and "maximum Life" not in no_life and "Fire Resistance" in no_life
    with pytest.raises(ValueError):
        pob_item_without(POB_RING, 0)


@pytest.mark.parametrize("rarity, name", [("NORMAL", "Iron Hat"), ("MAGIC", "Hale Iron Hat of the Fox")])
def test_normal_and_magic_items_in_pobs_own_text_have_a_base(rarity, name):
    item = ItemText(f"Rarity: {rarity}\n{name}\nUnique ID: abc\nItem Level: 80\nImplicits: 0")
    assert item.name == ""
    assert item.base_type == name


def test_named_item_in_pobs_own_text_has_its_base():
    assert ItemText(POB_RING).base_type == "Sapphire Ring"
