"""What counts as a new or worse problem among PoB's own warning lines, and the Lua that
collects them (``lua/checks.lua``) run in the LuaJIT that ships with PoB."""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import _run_lua

from pob2_mcp.legality import Checker, lines, new_problems

CHECKS = Path(__file__).resolve().parents[1] / "lua" / "checks.lua"
GROUPS = "You have too many gem groups allocated. Max allowed is 9. You have {} non-item/non-granted gem groups allocated."
STR = "You do not meet the Strength requirement of {}"


def test_only_new_or_worse_problems_count():
    checker = Checker({"warnings": [GROUPS.format(10), STR.format("Heft")]})
    same = {"warnings": [GROUPS.format(10), STR.format("Some Helmet")]}
    assert checker.problems(same) == []
    assert checker.problems({"warnings": [GROUPS.format(11)]}) == [GROUPS.format(11)]
    spirit = "Your unreserved Spirit is negative"
    assert checker.problems({"warnings": [spirit]}) == [spirit]
    assert checker.problems({"warnings": []}) == []


def test_weapon_set_lines_are_compared_per_set_and_by_amount():
    line = "You have allocated {} too many weapon set {} passives"
    checker = Checker({"warnings": [line.format(2, 1)]})
    assert checker.problems({"warnings": [line.format(1, 1)]}) == []
    assert checker.problems({"warnings": [line.format(3, 1)]}) == [line.format(3, 1)]
    assert checker.problems({"warnings": [line.format(1, 2)]}) == [line.format(1, 2)]


def test_notices_do_not_make_a_build_impossible():
    checker = Checker({"warnings": []})
    found = {"warnings": ["You have 3 Weapon set 2 passives available", "Ignite DPS exceeds in game limit"]}
    assert checker.problems(found) == [] and checker.remarks(found) == found["warnings"]
    lax = Checker({"warnings": []}, requirements=False)
    assert lax.problems({"warnings": [STR.format("Heft")]}) == []
    assert lax.remarks({"warnings": [STR.format("Heft")]}) == [STR.format("Heft")]


def test_supports_of_one_family():
    entry = {"group": 2, "label": "Bow", "family": "Rapid", "supports": ["Rapid I", "Rapid II"]}
    assert "Rapid I and Rapid II" in Checker({"warnings": []}).problems({"same_family": [entry]})[0]
    assert Checker({"same_family": [entry]}).problems({"same_family": [entry]}) == []
    assert lines({"warnings": ["x"], "same_family": [entry]})[0] == "x"


WHY = {"cannot_apply": "it does not apply", "unsupported": "PoB does not know this gem"}


def test_what_an_edit_broke():
    weapon = "Main Hand weapon is not usable with this skill"
    off = {"group": 1, "skill": "Lightning Arrow", "reason": weapon}
    now = {"warnings": ["Your unreserved Spirit is negative"], "skills_off": [off, off],
           "idle_gems": [{"group": 2, "gem": "Rage", "reason": "cannot_apply"},
                         {"group": 2, "gem": "Rapid I", "reason": "superseded"}],
           "same_family": [{"group": 2, "family": "Rapid", "supports": ["Rapid I", "Rapid II"]}]}
    said = new_problems({"warnings": []}, now, WHY)
    assert len(said) == 4 and said[0] == "Your unreserved Spirit is negative" and "Rapid I and Rapid II" in said[1]
    assert said[2] == "Rage in group 2 does nothing: it does not apply"
    assert said[3] == f"PoB switched Lightning Arrow (group 1) off: {weapon}"
    assert new_problems(now, now, WHY) == [] and new_problems(now, {"warnings": []}, WHY) == []
    assert new_problems(None, now, WHY) == []
    assert "could not check" in new_problems({"warnings": []}, {"error": "x"}, WHY)[0]


def test_old_problems_that_only_moved_to_another_group_are_not_new():
    def flags(group, supports=("Rapid I", "Rapid II")):
        return {"idle_gems": [{"group": group, "gem": "Rage", "reason": "cannot_apply"}],
                "same_family": [{"group": group, "family": "Rapid", "supports": list(supports)}]}
    assert new_problems(flags(3), flags(2), WHY) == []
    assert new_problems(flags(3, ("Rapid I", "Rapid II", "Rapid III")), flags(3), WHY) == []
    both = {key: flags(1)[key] + flags(3)[key] for key in flags(1)}
    said = new_problems(flags(3), both, WHY)  # the one in group 3 was there before
    assert len(said) == 2 and all("group 1" in line for line in said)


def test_an_older_bridge_checks_nothing_and_says_so():
    checker = Checker(None)
    assert not checker.available and checker.problems(None) == []


def test_lua_flags_a_hidden_build():
    path = json.dumps(str(CHECKS).replace("\\", "/"))
    out = json.loads(_run_lua("local shared = {}\ndofile(" + path + """)({}, shared)
      local function gem(name, families, enabled)
        return { nameSpec = name, enabled = enabled,
                 gemData = { grantedEffect = { id = name, name = name, support = true, gemFamily = families } } }
      end
      local bm = { characterLevelAutoMode = true, controls = { warnings = {} }, skillsTab = { socketGroupList = {
        { label = "^7Bow", gemList = { gem("Rapid I", { "Rapid" }), gem("Rapid II", { "Rapid" }), gem("Heft") } },
        { gemList = { gem("Rapid I", { "Rapid" }), gem("Rapid II", { "Rapid" }, false) } },
        { enabled = false, gemList = { gem("Heft"), gem("Heft") } } } } }
      function bm:RefreshStatList()
        self.sawAuto = self.characterLevelAutoMode
        self.controls.warnings.lines = { "^1You have too many passive points allocated" }
      end
      local f = shared.flags(bm)
      assert(#f.warnings == 1 and #f.same_family == 1)
      assert(bm.sawAuto == false and bm.characterLevelAutoMode == true)
      local s = f.same_family[1]
      return '["' .. f.warnings[1] .. '", ' .. s.group .. ', "' .. s.label .. '", "' .. table.concat(s.supports, "+") .. '"]'
    """))
    assert out == ["You have too many passive points allocated", 1, "Bow", "Rapid I+Rapid II"]


def test_lua_names_the_skills_pob_switched_off():
    path = json.dumps(str(CHECKS).replace("\\", "/"))
    out = json.loads(_run_lua("local shared = {}\ndofile(" + path + """)({}, shared)
      local function skill(name, reason)
        return { disableReason = reason, activeEffect = { grantedEffect = { name = name } } }
      end
      local off = shared.skillsOff({ skillsTab = { socketGroupList = {
        { displaySkillList = { skill("Spark"), skill("Bow Shot", "^1No usable weapon equipped") } },
        { enabled = false, displaySkillList = { skill("Slam", "No usable weapon equipped") } },
        {} } } })
      return '[' .. #off .. ', ' .. off[1].group .. ', "' .. off[1].skill .. '", "' .. off[1].reason .. '"]'
    """))
    assert out == [1, 1, "Bow Shot", "No usable weapon equipped"]


def test_a_tried_change_names_groups_by_the_numbers_they_have_now():
    names = ["|Default Attack|Weapon 1|Bow Shot", "|||Lightning Arrow|Rage", "|||Rod", "|||Rod"]
    off = {"reason": "no weapon"}
    after = {"groups": ["|||Lightning Arrow|Rage|Heft", *names[2:], "|||Spark"],  # the first gone, one changed, one new
             "skills_off": [{"group": 1, "skill": "Lightning Arrow", **off}, {"group": 4, "skill": "Spark", **off}]}
    before = {"warnings": [], "groups": names}
    assert ["(group 1)" in new_problems(before, after, WHY)[0], "(group 2)" in new_problems(before, after, WHY, tried=True)[0],
            "(group 4 (new))" in new_problems(before, after, WHY, tried=True)[1]] == [True] * 3
    # of two alike, the one that was idle before keeps being the old one, wherever it is now
    idle = {"gem": "Rage", "reason": "cannot_apply"}
    before["idle_gems"], after["idle_gems"] = [{"group": 4, **idle}], [{"group": 2, **idle}, {"group": 3, **idle}]
    assert "Rage in group 3 does" in new_problems(before, after, WHY, tried=True)[0]
