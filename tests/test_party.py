"""Party ranking: the exported text split into effects, and rank_party (no PoB needed)."""

from __future__ import annotations

import pytest

from pob2_mcp import party
from pob2_mcp.api import Build
from pob2_mcp.live import BridgeCommandError
from pob2_mcp.tools import changes as changes_tools, common, optimise as optimise_tools, party as tools

AURA = "\n".join([
    "Dread Banner", "120", "20|Skill:DreadBanner|Damage|MORE|0|0|type=GlobalEffect/effectType=Aura", "---",
    "Dread Banner_Debuff", "120", "-5|Skill:DreadBanner|FireResist|BASE|0|0|type=GlobalEffect/effectType=AuraDebuff", "---",
    "extraAura", "10|Item:3:Doom Weaver|Speed|INC|0|0|", "5|Tree:77|Life|INC|0|0|", "---",
    "otherEffects", "Shared Rage|100|7|Skill:Rage|Damage|INC|0|0|", "---"])
CURSE = "\n".join(["--- Curse Limit ---", "2", "Enfeeble", "130", "false", "-10|Skill:Enfeeble|Damage|MORE|0|0|", "---",
                   "Elemental Weakness", "130", "false", "-30|Skill:EW|ElementalResist|BASE|0|0|", "---"])
SECTIONS = [{"name": "PartyMemberStats", "text": "MovementSpeedMod|percent|max=110\nEnemyFireResistEqualToYours"},
            {"name": "Aura", "text": AURA}, {"name": "Curse", "text": CURSE},
            {"name": "EnemyConditions", "text": "Condition:Intimidated\nCondition:Maimed"},
            {"name": "EnemyMods", "text": "FireResist\n-5|Skill:A|FireResist|BASE|0|0|\nDamageTaken\n8|Skill:B|DamageTaken|INC|0|0|"}]


def _text(sections, name):
    return next(s["text"] for s in sections if s["name"] == name)


def test_every_effect_is_found_once():
    assert list(party.effects(SECTIONS)) == [
        ("Party rule", "EnemyFireResistEqualToYours"), ("Aura", "Dread Banner"),
        ("Extra aura effect", "Speed from Doom Weaver"), ("Extra aura effect", "Life from Tree:77"),
        ("Buff", "Shared Rage"), ("Curse", "Enfeeble"), ("Curse", "Elemental Weakness"),
        ("Enemy condition", "Intimidated"), ("Enemy condition", "Maimed"),
        ("Enemy modifier", "FireResist"), ("Enemy modifier", "DamageTaken")]


def test_leaving_nothing_out_keeps_the_text():
    assert party.without(SECTIONS, []) == SECTIONS


def test_leaving_an_effect_out_takes_its_whole_block():
    out = party.without(SECTIONS, [("Curse", "Enfeeble"), ("Aura", "Dread Banner"), ("Enemy modifier", "FireResist")])
    assert _text(out, "Curse") == "\n".join(CURSE.split("\n")[:2] + CURSE.split("\n")[7:])
    assert _text(out, "Aura").startswith("extraAura\n10|")
    assert _text(out, "EnemyMods") == "DamageTaken\n8|Skill:B|DamageTaken|INC|0|0|"
    assert ("Curse", "Enfeeble") not in party.effects(out)


def test_effects_are_found_by_name_or_kind_and_name():
    known = party.effects(SECTIONS)
    assert party.find_effects(known, "enfeeble") == [("Curse", "Enfeeble")]
    assert party.find_effects(known, "Curse: Enfeeble") == [("Curse", "Enfeeble")]
    with pytest.raises(ValueError, match="it gives: .*Curse: Enfeeble"):
        party.find_effects(known, "Despair")


def test_describe_change_ignores_item_numbers():
    stronger = [dict(s, text=s["text"].replace("Enfeeble\n130", "Enfeeble\n150").replace("Item:3:", "Item:9:"))
                for s in party.without(SECTIONS, [("Enemy condition", "Maimed")])]
    assert party.describe_change(SECTIONS, stronger) == [
        {"kind": "Curse", "name": "Enfeeble", "what": "changed", "before": 130.0, "after": 150.0},
        {"kind": "Enemy condition", "name": "Maimed", "what": "gone"}]


# -- the tool --------------------------------------------------------------------------

def _sections(level):
    return [{"name": "Aura", "text": f"Haste\n{level}\n1|Skill:Haste|Speed|INC|0|0|\n---"},
            {"name": "Curse", "text": "--- Curse Limit ---\n3\nA\n100\nfalse\n1|S|X|INC|0|0|\n---\n"
                                      "B\n100\nfalse\n1|S|X|INC|0|0|\n---"},
            {"name": "EnemyConditions", "text": "Condition:Maimed"}]


class FakeBridge:
    """PoB's part: Haste gives its percent in DPS, curse A 10 and curse B 20."""
    calls: list = []
    old = False

    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def request(self, command, **params):
        FakeBridge.calls.append((command, params))
        if command == "party_export":
            level = Build.loads(params["xml"]).meta.level
            warnings = ["Your unreserved Spirit is negative"] if level > 98 else []
            return {"sections": _sections(level), "flags": {"warnings": warnings, "same_family": []},
                    "stats": {"EnemyCurseLimit": 2, "Life": level * 10}}
        assert command == "wi_party"
        if self.old:
            raise BridgeCommandError("unknown cmd: wi_party")
        given = party.effects(params["sections"])
        limit = params.get("curse_limit", 1)
        curses = [n for k, n in given if k == "Curse"][:limit]
        dps = 1000 + sum({"A": 10, "B": 20}[c] for c in curses)
        if ("Aura", "Haste") in given:
            dps += float(given["Aura", "Haste"][1])
        return {"stats": {"CombinedDPS": dps, "Life": 500, "MinionDPS": 0}, "curse_limit": limit,
                "curses": [{"name": c, "party": True} for c in curses]}


class FakeWhatIf:
    def __init__(self, xml, fields=None, bridge=None, config=None):
        self.id, self.base = "wi1", {"EnemyCurseLimit": 1}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None


@pytest.fixture
def pob(monkeypatch, minimal_xml):
    FakeBridge.calls, FakeBridge.old = [], False
    monkeypatch.setattr(common, "Bridge", FakeBridge)
    monkeypatch.setattr(common, "WhatIf", FakeWhatIf)
    monkeypatch.setattr(optimise_tools, "_any_build_xml", lambda ref, expected="": minimal_xml)
    return FakeBridge


def _level(value):
    return [{"type": "level", "value": value}]


def test_options_are_ranked_by_the_carry(pob):
    out = tools.rank_party("sup", {"low": _level(80), "high": _level(95), "broken": _level(99)})
    assert "error" not in out, out
    assert [r["option"] for r in out["options"]] == ["high", "low", "broken"]
    high, _low, broken = out["options"]
    assert high["gain"] == 5 and high["change"] == {"CombinedDPS": {"after": 1105, "change": 5}}
    assert high["party_change"] == [{"kind": "Aura", "name": "Haste", "what": "changed", "before": 90.0, "after": 95.0}]
    assert high["support_change"] == {"Life": {"after": 950, "change": 50}}
    assert broken["support_problems"] == ["Your unreserved Spirit is negative"]
    assert out["base"]["CombinedDPS"] == 1100
    assert out["without_support"]["CombinedDPS"]["change"] == -100


def test_leave_out_shows_what_each_effect_is_worth(pob):
    out = tools.rank_party("sup", leave_out=True, curse_limit=2)
    assert [(e["effect"], e["worth"]) for e in out["effects"]] == [("Haste", 90), ("B", 20), ("A", 10)]
    assert out["effects_without_change"] == ["Enemy condition: Maimed"]
    assert "options" not in out and "curse_note" not in out


def test_an_effect_the_carry_is_better_without(pob):
    out = tools.rank_party("sup", {"no A": {"leave_out": "a"}}, leave_out=True)
    assert out["options"][0]["gain"] == 10 and out["options"][0]["left_out"] == ["Curse: A"]
    assert out["options"][0]["curses"] == [{"name": "B", "from": "support"}]
    assert out["effects"][-1]["effect"] == "A" and out["effects"][-1]["worth"] == -10
    assert out["curses_not_used"] == ["B"] and "no fixed order" in out["curse_note"]


def test_curse_limit_of_the_support_and_per_option(pob):
    out = tools.rank_party("sup", {"both": {"curse_limit": "support"}, "none": {"curse_limit": 0}})
    assert [(r["option"], r["gain"], r["curse_limit"]) for r in out["options"]] == [("both", 20, 2), ("none", -10, 0)]


def test_goals_and_limits_are_the_carrys(pob):
    out = tools.rank_party("sup", {"low": _level(80), "high": _level(95)}, goals={"CombinedDPS": -1},
                           limits=[{"stat": "CombinedDPS", "at_least": 1100}])
    assert [(r["option"], r["meets_limits"]) for r in out["options"]] == [("high", True), ("low", False)]


def test_one_bad_option_does_not_stop_the_rest(pob):
    out = tools.rank_party("sup", {"bad": [{"type": "nonsense"}], "good": _level(95),
                                   "typo": {"leave_out": ["Despair"]}})
    assert [r["option"] for r in out["options"]][0] == "good"
    assert all(not r["ok"] and r["error"] for r in out["options"][1:])


def test_the_same_party_is_calculated_once(pob):
    tools.rank_party("sup", {"a": _level(95), "b": _level(95)})
    assert [c for c, _ in pob.calls].count("wi_party") == 3  # as it is, without the support, level 95


def test_time_limit_names_what_is_left(pob):
    out = tools.rank_party("sup", {"a": _level(95)}, max_seconds=0)
    assert out["options"] == [] and out["not_measured"] == ["a"]


@pytest.mark.parametrize("kwargs, reason", [
    ({}, "give options"),
    ({"options": {"x": []}}, "changes nothing"),
    ({"options": {"x": {"chnges": []}}}, "unknown chnges"),
    ({"leave_out": True, "carry": "sup"}, "same build"),
    ({"leave_out": True, "curse_limit": 1.5}, "whole number"),
    ({"leave_out": True, "carry": "c", "expected_build": "x"}, "neither"),
    ({"leave_out": True, "metric": "Nope"}, "no stat Nope"),
])
def test_refusals(pob, kwargs, reason):
    assert reason in tools.rank_party("sup", **kwargs)["error"]


def test_an_older_bridge_is_named(pob):
    pob.old = True
    assert "pob_restart" in tools.rank_party("sup", leave_out=True)["error"]


def test_changes_go_to_the_support_only(pob, monkeypatch):
    seen = []
    real = changes_tools._apply_changes
    monkeypatch.setattr(changes_tools, "_apply_changes", lambda b, c, br: seen.append(c) or real(b, c, br))
    tools.rank_party("sup", {"a": _level(95)})
    assert seen == [_level(95)]


def _weaker(xml, _bridge):
    """Stands for the copy with banners as in game: Haste gives half."""
    build = Build.loads(xml)
    build.meta.level = build.meta.level // 2
    return build.to_xml(), [{"banner": "War Banner"}]


def test_banners_are_measured_a_second_time_as_in_game(pob, monkeypatch):
    monkeypatch.setattr(tools.banners, "in_game_copy", _weaker)
    out = tools.rank_party("sup", {"high": _level(98), "none": {"leave_out": "Haste"}}, leave_out=True)
    assert "error" not in out, out
    assert out["base"]["CombinedDPS"] == 1100 and out["banners_in_game"]["base"]["CombinedDPS"] == 1055
    assert out["banners_in_game"]["stats"] == {"CombinedDPS": {"pob": 1100, "in_game": 1055}}
    high, none = out["options"]
    assert (high["gain"], high["in_game"]["gain"]) == (8, 4)
    assert (none["gain"], none["in_game"]["gain"]) == (-90, -45)
    haste = out["effects"][0]
    assert (haste["worth"], haste["in_game"]["worth"]) == (90, 45)


def test_a_failed_second_measurement_keeps_pobs_numbers(pob, monkeypatch):
    def fails(xml, bridge):
        raise RuntimeError("older bridge")
    monkeypatch.setattr(tools.banners, "in_game_copy", fails)
    out = tools.rank_party("sup", {"high": _level(95)})
    assert out["options"][0]["gain"] == 5 and "in_game" not in out["options"][0]
    assert "older bridge" in out["banners_in_game"]["error"]
