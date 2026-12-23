"""What counts as a new or worse problem among PoB's own warning lines, and the Lua that
collects them (``lua/checks.lua``) run in the LuaJIT that ships with PoB."""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import _run_lua

from pob2_mcp.legality import Checker, lines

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
