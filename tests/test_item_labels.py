"""Labels and rolls that retyped item text loses (item_labels, live_edit.set_item)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pob2_mcp import Build, live_edit
from pob2_mcp.item_labels import complete, pob_lookup
from pob2_mcp.live import LiveError
from pob2_mcp.tools import evaluate



@pytest.fixture
def real_xml() -> str:
    return (Path(__file__).resolve().parents[1] / "fixtures" / "build01-real.xml").read_text(encoding="utf-8")


WORN = """Rarity: UNIQUE
Test Pendant
Stellar Amulet
Item Level: 80
Implicits: 1
{tags:attribute}{range:0.8}+(5-7) to all Attributes
{tags:critical}{range:0.7}Allies have (30-50)% increased Critical Hit Chance
{tags:aura}50% reduced Presence Area of Effect
{tags:attack,aura}Allies gain Damage equal
to 15% of your damage
Corrupted"""
BARE = """Rarity: UNIQUE
Test Pendant
Stellar Amulet
Item Level: 80
Implicits: 1
+(5-7) to all Attributes
Allies have (30-50)% increased Critical Hit Chance
40% reduced Presence Area of Effect
Allies gain Damage equal
to 15% of your damage
Corrupted"""


def test_labels_and_rolls_come_back_from_the_same_item():
    text, notes = complete(BARE, [WORN])
    # a changed number keeps its label, everything else is the worn item again
    assert text == WORN.replace("50% reduced", "40% reduced")
    assert len(notes["restored"]) == 4 and "warnings" not in notes


def test_complete_text_is_left_alone():
    assert complete(WORN, [WORN]) == (WORN, {})


def test_two_lines_with_the_same_wording_keep_their_own_labels():
    worn = WORN.replace("Corrupted", "{tags:life}+(100-119) to maximum Life\n{tags:armour,life}+(42-49) to maximum Life")
    bare = BARE.replace("Corrupted", "+(100-119) to maximum Life\n+(42-49) to maximum Life")
    assert complete(bare, [worn])[0].endswith(
        "{tags:life}+(100-119) to maximum Life\n{tags:armour,life}+(42-49) to maximum Life")


def test_another_item_is_no_source():
    text, notes = complete(BARE, [WORN.replace("Test Pendant", "Other Pendant")])
    assert text == BARE and "restored" not in notes
    assert "default roll" in notes["warnings"][0]


def test_labelled_text_without_rolls_is_pobs_default_roll():
    text, notes = complete(WORN.replace("{range:0.8}", "").replace("{range:0.7}", ""), [WORN])
    assert "{range:" not in text and "restored" not in notes
    assert "(30-50)%" in notes["warnings"][0]


def test_labels_looked_up_in_pob_for_a_new_item():
    seen = []

    def lookup(text):
        seen.append(text)
        return {"mods": [{"line": "+(5-7) to all Attributes", "known": True, "tags": ["attribute"]},
                         {"line": "40% reduced Presence Area of Effect", "known": True, "tags": ["aura"]},
                         {"line": "Allies gain Damage equal", "known": False, "tags": []}]}
    text, notes = complete(BARE, [], lookup)
    assert "\n{tags:attribute}+(5-7) to all Attributes\n" in text
    assert "\n{tags:aura}40% reduced Presence Area of Effect\n" in text
    assert notes["restored"] == ["+(5-7) to all Attributes", "40% reduced Presence Area of Effect"]
    assert "does not settle" in notes["warnings"][0] and "Allies gain Damage equal" in notes["warnings"][0]
    complete(WORN, [], lookup)
    assert len(seen) == 1, "text that has its labels needs no lookup"


GAME = """Item Class: Amulets
Rarity: Unique
Test Pendant
Stellar Amulet
--------
{quality}Item Level: 80
--------
+6 to all Attributes (implicit)
--------
50% reduced Presence Area of Effect"""


def test_plain_game_copy_gets_labels_unless_a_catalyst_would_count_twice():
    def lookup(text):
        return {"mods": [{"line": "50% reduced Presence Area of Effect", "known": True, "tags": ["aura"]}]}
    text, _ = complete(GAME.replace("{quality}", ""), [WORN], lookup)
    assert "{tags:attribute}+6 to all Attributes (implicit)" in text and "{tags:aura}50% reduced" in text
    plain = GAME.replace("{quality}", "Quality (Attribute Modifiers): +20% (augmented)\n--------\n")
    text, notes = complete(plain, [WORN], lookup)
    assert text == plain and "second time" in notes["warnings"][0]


def test_advanced_game_copy_is_left_to_pob():
    text = GAME.replace("{quality}", "").replace("50% red", '{ Unique Modifier - Aura }\n50% red')
    assert complete(text, [WORN]) == (text, {})


def test_failed_lookup_is_a_warning_not_an_error():
    class Bridge:
        def eval(self, code):
            assert "[[Rarity" in code
            raise LiveError("PoB closed")
    text, notes = complete(BARE, [], pob_lookup(Bridge()))
    assert text == BARE and "PoB closed" in notes["warnings"][0]


def test_set_item_restores_from_the_worn_item(real_xml):
    build = Build.loads(real_xml)
    live_edit.set_item(build, "Amulet", WORN)
    out = live_edit.set_item(build, "Amulet", BARE)
    assert len(out["item_text"]["restored"]) == 4
    assert "{tags:aura}40% reduced" in build.items.get_item("Amulet").raw_text
    assert "item_text" not in live_edit.set_item(build, "Amulet", WORN)


def test_trials_measure_the_same_text_an_edit_would_write(real_xml):
    class Bridge:
        def eval(self, code):
            return {"mods": []}

        def request(self, cmd, **params):
            assert cmd == "look_unread"
            return {"items": [{"lines": []}]}
    build = Build.loads(real_xml)
    live_edit.set_item(build, "Amulet", WORN)
    trials = [{"add": [1]}, {"item": {"slot": "Amulet", "text": BARE}}]
    notes = evaluate._label_items(Bridge(), build.to_xml(), trials)
    assert list(notes) == [1] and "{tags:aura}40% reduced" in trials[1]["item"]["text"]
