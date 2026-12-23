"""Small pure-Lua helpers of ``lua/lookup.lua``, run in the LuaJIT that ships with PoB.

Skipped where PoB is not installed (the DLL is only loaded, PoB is not started).
"""

from __future__ import annotations

import ctypes
import faulthandler
import os
from pathlib import Path

import pytest

LOOKUP = Path(__file__).resolve().parents[1] / "lua" / "lookup.lua"
DLL = Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)" / "lua51.dll"


def _run_lua(source: str) -> str:
    """Run a Lua chunk that returns one string."""
    if not DLL.is_file():
        pytest.skip("PoB's lua51.dll is not installed")
    lua = ctypes.CDLL(str(DLL))
    lua.luaL_newstate.restype = ctypes.c_void_p
    lua.luaL_openlibs.argtypes = [ctypes.c_void_p]
    lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lua.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    lua.lua_tolstring.restype = ctypes.c_char_p
    lua.lua_close.argtypes = [ctypes.c_void_p]
    state = lua.luaL_newstate()
    # LuaJIT raises its errors as Windows exceptions; pytest's fault handler would print
    # a crash report for each one, although pcall catches them
    reporting = faulthandler.is_enabled()
    faulthandler.disable()
    try:
        lua.luaL_openlibs(state)
        failed = lua.luaL_loadstring(state, source.encode()) or lua.lua_pcall(state, 0, 1, 0)
        result = (lua.lua_tolstring(state, -1, None) or b"").decode()
        assert not failed, result
        return result
    finally:
        lua.lua_close(state)
        if reporting:
            faulthandler.enable()


def test_skill_type_names_for_a_set_and_for_a_list():
    source = LOOKUP.read_text(encoding="utf-8")
    start = source.index("local skillTypeNames")
    chunk = source[start:source.index("local function gemSummary")]
    out = _run_lua(
        'SkillType = { Attack = 1, Spell = 2, Area = 3, OR = 4 }\n' + chunk +
        # a skill's own types are a set; `#` counts it when the ids start at 1
        'local set = typeNames({ [1] = true, [2] = true, [3] = true })\n'
        'local list = typeNames({ 3, 1, 4 })\n'
        'return table.concat(set, ",") .. "|" .. table.concat(list, ",")\n'
    )
    assert out == "Area,Attack,Spell|Area,Attack,OR"


def _breakdown_chunk(first: str, end: str) -> str:
    source = LOOKUP.read_text(encoding="utf-8")
    helpers = source[source.index("local function outputRefs"):source.index("local function cellSources")]
    return ('local function lower(s) return tostring(s or ""):lower() end\n' + helpers
            + source[source.index(first):source.index(end)])


def test_rows_that_show_a_stat_rank_above_rows_that_only_use_it():
    out = _run_lua(
        _breakdown_chunk("local MATCH_KINDS", "local function effectName") +
        'local cells = {\n'
        '  { format = "{0:output:EnemyDamage}", { modName = { "Damage", "CritChance" }, enemy = true } },\n'
        '  { format = "{0:mod:1}%", { modName = "CritChance", modType = "INC" } },\n'
        '  { format = "x", { breakdown = "CritChance" } },\n'
        '  { format = "{2:output:MainHand.CritChance}%", { breakdown = "MainHand.CritChance" } },\n'
        '  { format = "{2:output:CritChance}%" },\n'
        '  { format = "{2:output:CritMultiplier}", { modName = "CritMultiplier" } },\n'
        '}\n'
        'local scores = {}\n'
        'for i, cell in ipairs(cells) do scores[i] = statScore(cell, "critchance") end\n'
        'return table.concat(scores, ",")\n'
    )
    assert out == "1,3,4,5,6,0"


GROUPS = """
local function skill(name) return { activeEffect = { grantedEffect = { name = name } } } end
local groups = {
  { displaySkillList = { skill("Assassin's Mark") } },
  { displaySkillList = { skill("Ice Shot"), skill("Ice Shot Echo") }, mainActiveSkill = 2 },
  { enabled = false, gemList = { { gemData = { grantedEffect = { name = "Ice Shot" } } },
                                 { gemData = { grantedEffect = { name = "Ice Bite", support = true } } } } },
}
local function show(skillName, group)
  local ok, index, name, place, others = pcall(pickSkill, groups, 1, skillName, group)
  if not ok then return index end
  return index .. "/" .. name .. "/" .. place .. "/" .. table.concat(others, "+")
end
"""


@pytest.mark.parametrize("args, expected", [
    ('"ice shot"', "2/Ice Shot/1/3"),
    ('"mark"', "1/Assassin's Mark/1/"),
    ('"", 2', "2/Ice Shot Echo/2/"),
    ('"Ice Shot", 3', "3/Ice Shot/1/"),
])
def test_pick_skill_by_name_or_group(args, expected):
    chunk = _breakdown_chunk("local function effectName", "-- A hidden copy of the open build with")
    assert _run_lua(chunk + GROUPS + f"return show({args})") == expected


def test_pick_skill_names_the_skills_the_build_has():
    chunk = _breakdown_chunk("local function effectName", "-- A hidden copy of the open build with")
    out = _run_lua(chunk + GROUPS + 'return show("Spark") .. "|" .. show("", 9)')
    assert "no skill 'Spark'" in out and "2: Ice Shot" in out and "Ice Bite" not in out
    assert "there is no skill group 9" in out


def test_rune_text_and_item_types():
    source = LOOKUP.read_text(encoding="utf-8")
    start = source.index("local function runeText")
    chunk = source[start:source.index("local function runeRows")]
    out = _run_lua(
        'local function lower(s) return tostring(s or ""):lower() end\n' + chunk +
        'return table.concat({ runeText({ "a", "b", bonded = { "c" } }), tostring(runeFits("armour", "boots")),\n'
        '  tostring(runeFits("weapon", "Bow")), tostring(runeFits("boots", "helmet")),\n'
        '  tostring(runeFits("caster", "wand")) }, "|")\n'
    )
    assert out == "a / b / Bonded: c|true|true|false|true"
