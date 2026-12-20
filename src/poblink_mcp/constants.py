"""Constants describing the PoB2 build XML layout."""

from __future__ import annotations

#: Canonical order PoB writes top level sections in.  Used only when a missing
#: section has to be created; existing order is never changed.
SECTION_ORDER: tuple[str, ...] = (
    "Build",
    "Calcs",
    "Config",
    "Import",
    "Items",
    "Notes",
    "Party",
    "Skills",
    "Tree",
    "TreeView",
)

ROOT_TAGS = ("PathOfBuilding2", "PathOfBuilding")

#: Attribute names that are written as booleans by PoB ("true"/"false").
BOOLEAN_ATTRIBUTES = frozenset(
    {
        "characterLevelAutoMode",
        "collapsed",
        "enabled",
        "includeInFullDPS",
        "set1",
        "set2",
        "set3",
        "showLegacyGems",
        "sortGemsByDPS",
        "showStatDifferences",
        "exportParty",
        "useGeneratedItemText",
        "ShowAdvanceTools",
        "append",
        "corrupted",
        "enableGlobal1",
        "enableGlobal2",
        "showSupportGemTypes",
    }
)

#: Equipment slots PoB writes into every :class:`ItemSet`.
STANDARD_SLOTS: tuple[str, ...] = (
    "Weapon 1",
    "Weapon 1 Swap",
    "Weapon 1 Set 3",
    "Weapon 2",
    "Weapon 2 Swap",
    "Weapon 2 Set 3",
    "Helmet",
    "Body Armour",
    "Gloves",
    "Boots",
    "Amulet",
    "Ring 1",
    "Ring 2",
    "Ring 3",
    "Belt",
    "Charm 1",
    "Charm 2",
    "Charm 3",
    "Charm 4",
    "Charm 5",
    "Charm 6",
    "Flask 1",
    "Flask 2",
    "Arm 1",
    "Arm 2",
    "Leg 1",
    "Leg 2",
    "Prospero's Coin 1",
    "Prospero's Coin 2",
)

#: Rune slots PoB writes into every :class:`ItemSet` (PoE2 specific).
STANDARD_RUNE_SLOTS: tuple[str, ...] = (
    "Helmet Rune #1",
    "Body Armour Rune #1",
    "Body Armour Rune #2",
    "Gloves Rune #1",
    "Boots Rune #1",
)

ITEM_MOD_KINDS = ("implicit", "explicit", "crafted", "fractured", "enchant", "rune", "scourge")

#: PoB colour codes (``^xRRGGBB`` / ``^0``-``^9``) matching regex.
COLOUR_CODE_RE = r"\^x?[0-9A-Fa-f]{6}|\^[0-9]"
