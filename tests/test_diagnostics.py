"""What PoB does not count, and why a damage number is 0."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pob2_mcp import diagnostics
from pob2_mcp.diagnostics import explain_damage, not_modelled, notes
from pob2_mcp.pob_calc import PoBCalc, PoBGroup
from pob2_mcp.tools import common

BUILDS = Path(__file__).parent / "live" / "builds"


def _xml(name="support"):
    return (BUILDS / f"{name}.xml").read_text(encoding="utf-8")


def _with_group(xml, *gems, enabled="true"):
    group = "".join(f'<Gem nameSpec="{g}" enabled="true" level="20"/>' for g in gems)
    return xml.replace("</SkillSet>", f'<Skill enabled="{enabled}">{group}</Skill></SkillSet>', 1)


def _planted(xml):
    return re.sub(r"(<ConfigSet [^>]*>)", r'\1<Input name="bannerPlanted" boolean="true"/>', xml, count=1)


def _rows(xml, **kwargs):
    return {row["effect"]: row for row in not_modelled(xml, **kwargs)}


def _group(index=1, skill="Spark", total=0.0, combined=None, types=("Hit",), **more):
    output = {"TotalDPS": total, "CombinedDPS": total if combined is None else combined, **more.pop("output", {})}
    return PoBGroup(index, None, more.pop("enabled", True), skill, list(types), [], more.pop("gems", []), [],
                    output, **more)


def _calc(*groups, main=1, full=0.0):
    output = {**next(g for g in groups if g.index == main).output, "FullDPS": full}
    return PoBCalc(output=output, groups=list(groups), main_group=main)


# --- what PoB leaves out

def test_a_stat_set_gap_is_named_only_at_its_gem_level():
    def rows(**gem):
        result = _calc(_group(skill="Whirling Slash", gems=[{"name": "Whirling Slash", **gem}]))
        return diagnostics._stat_set_rows(result)

    assert "115%" in rows(level=7)[0]["pob"]
    assert rows(level=6) == []
    assert rows(level=6, effective_level=7)
    assert rows(level=7, effective_level=8) == []

@pytest.mark.parametrize("gem", [g for e in diagnostics.EFFECTS for g in e.gems])
def test_a_gem_pob_does_not_count_is_named_with_its_group_and_source(gem):
    assert gem not in _rows(_xml())
    row = _rows(_with_group(_xml(), gem))[gem]
    assert row["where"] == f"{gem} in group 7" and row["pob"] and row["source"]


def test_a_switched_off_group_is_not_reported():
    assert "Time of Need" not in _rows(_with_group(_xml(), "Time of Need", enabled="false"))


def test_banners_that_are_not_planted_and_the_same_banner_twice():
    rows = _rows(_with_group(_xml(), "Enduring Legacy", "War Banner"))
    assert "Enduring Legacy" in rows["Banners"]["pob"]
    assert rows["The same banner twice"]["where"] == "War Banner in groups 3, 7"
    assert "do not add up" in rows["The same banner twice"]["pob"] and "Banner strength" not in rows
    assert "Banners" not in _rows(_planted(_xml()))
    assert "the game adds them" in _rows(_planted(_xml()))["Banner strength"]["pob"]
    assert "The same banner twice" not in _rows(_xml())


def test_party_only_effects_show_only_for_the_party():
    name = "Added attack damage from your main hand weapon"
    assert name not in _rows(_xml())
    assert _rows(_xml(), party=True)[name]["where"] == "passive 16249"


def test_items_of_the_weapon_set_the_main_skill_does_not_use():
    xml = _xml("weapon-set")
    assert "Weapon 1 Swap" in _rows(xml, main_group=4)["Items outside weapon set 1"]["where"]
    other = _rows(xml, main_group=5)["Items outside weapon set 2"]["where"]
    assert "(Weapon 1)" in other and "Swap" not in other


def _with_jewel(text):
    xml = _xml().replace("<Sockets/>", '<Sockets><Socket nodeId="97" itemId="99"/></Sockets>', 1)
    return xml.replace("<ItemSet ", f'<Item id="99">\n{text}\n</Item>\n<ItemSet ', 1)


def test_time_lost_jewel_without_a_radius():
    jewel = "Rarity: RARE\nLost Eye\nTime-Lost Ruby\n{}Implicits: 0\nSmall Passive Skills in Radius also grant 2% increased Damage"
    name = "Time-Lost jewel without a radius"
    assert _rows(_with_jewel(jewel.format("")))[name]["where"].endswith("(Jewel 97)")
    assert name not in _rows(_with_jewel(jewel.format("Radius: Small\n")))


def test_only_the_selected_variant_of_an_item_counts():
    text = ("Version: Old\nVersion: Current\nVariant: A\nVariant: B\nSelected Variant Group: 1={}\nImplicits: 0\n"
            "{{version:1}}old line\n{{version:2}}{{variant:2}}{{group:1}}{{tags:attack}}line b\nalways")
    assert diagnostics.shown_lines(text.format(2))[-2:] == ["line b", "always"]
    chosen = diagnostics.shown_lines(text.format(1))
    assert "line b" not in chosen and "old line" not in chosen
    assert diagnostics.shown_lines("Selected Variant: 1\n{variant:1}one\n{variant:2}two")[-1] == "one"


# --- why damage is 0

def test_pobs_own_reason_is_quoted():
    reason = "Main Hand weapon is not usable with this skill"
    said = explain_damage(_calc(_group(skill="Ice Shot", disabled_reason=reason)))
    assert reason in said[0] and "Ice Shot (group 1)" in said[0]


def test_wrong_main_skill_points_at_the_groups_with_damage():
    said = explain_damage(_calc(_group(skill="Discipline", types=("Aura",)), _group(2, "Spark", 900.0)))
    assert "does not hit" in said[0] and "Spark (group 2)" in said[1]


def test_minion_trigger_and_unsupported_skills_read_differently():
    minion = explain_damage(_calc(_group(skill="Wolf Pack", types=("Minion",), minion="Wolf",
                                         minion_output={"CombinedDPS": 50.0})))
    assert "MinionDPS" in minion[0]
    assert "no rate of use" in explain_damage(_calc(_group(output={"AverageDamage": 851.0})))[0]
    assert "gives no reason" in explain_damage(_calc(_group()))[0]


def test_damage_over_time_and_damage_per_use():
    assert "damage over time" in explain_damage(_calc(_group(total=0.0, combined=70.0)))[0]
    assert "damage per use" in explain_damage(_calc(_group(total=696.9, combined=142.1)))[0]


def test_switched_off_main_group_or_gem():
    assert any("switched off in PoB" in s for s in explain_damage(_calc(_group(total=5.0, enabled=False))))
    gems = [{"name": "Lightning Arrow", "support": False, "inactive_reason": "disabled"}]
    said = explain_damage(_calc(_group(skill="Punch", total=5.0, gems=gems)))
    assert any("Lightning Arrow is switched off" in s and "for Punch" in s for s in said)


def test_full_dps():
    assert "ticked in PoB" in explain_damage(_calc(_group(total=5.0)))[0]
    said = explain_damage(_calc(_group(total=5.0, in_full_dps=True), _group(2, "Comet", 7.0, in_full_dps=True), full=12.0))
    assert "Spark (group 1), Comet (group 2)" in said[0]
    assert explain_damage(_calc(_group(total=5.0, in_full_dps=True), full=5.0)) == []


# --- in an answer

def test_notes_never_cost_the_answer():
    assert set(notes("not a build")) == {"notes_error"}
    assert explain_damage(PoBCalc(output={"TotalDPS": 0.0})) == []


def test_get_stats_answer_carries_the_notes(monkeypatch):
    result = _calc(_group(skill="Ice Shot", disabled_reason="No usable weapon equipped"))
    monkeypatch.setattr(common, "calculate", lambda xml, groups=True, **_: result)
    answer = common._calc(_with_group(_xml(), "Convalescence"), skills=True)
    assert answer["skills"][0]["disabled_reason"] == "No usable weapon equipped"
    assert any(r["effect"] == "Convalescence" for r in answer["not_modelled"])
    assert "No usable weapon" in answer["damage_notes"][0]
    assert "not_modelled" not in common._calc(_xml(), skills=False)


def test_compare_builds_says_per_side_what_pob_does_not_count(monkeypatch):
    from pob2_mcp.tools import common, compare

    monkeypatch.setattr(compare, "_build_xml", lambda ref: ref)
    monkeypatch.setattr(common, "_calc", lambda xml, fields=None: {"stats": {}})
    monkeypatch.setattr(compare.diagnostics, "notes", lambda xml: {"not_modelled": [xml]} if xml == "a.xml" else {})
    out = compare.compare_builds("a.xml", "b.xml", differences=False)
    assert out["notes"] == {"a": {"not_modelled": ["a.xml"]}}
