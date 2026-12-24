"""Small pure-Lua helpers of ``lua/lookup.lua``, run in the LuaJIT that ships with PoB.

Skipped where PoB is not installed (the DLL is only loaded, PoB is not started).
On GitHub, ``POB2_MCP_TEST_RUNTIME`` names PoB's ``runtime`` folder from its public
repository; a missing DLL there fails the tests instead of skipping them.
"""

from __future__ import annotations

import ctypes
import faulthandler
import os
from pathlib import Path

import pytest

LOOKUP = Path(__file__).resolve().parents[1] / "lua" / "lookup.lua"
RUNTIME = os.environ.get("POB2_MCP_TEST_RUNTIME")
DLL = (Path(RUNTIME) if RUNTIME
       else Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)") / "lua51.dll"


def _run_lua(source: str) -> str:
    """Run a Lua chunk that returns one string."""
    if not DLL.is_file():
        assert not RUNTIME, f"POB2_MCP_TEST_RUNTIME is set but there is no {DLL}"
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
        'return runeText({ "a", "b", bonded = { "c" } })\n'
    )
    assert out == "a / b / Bonded: c"


BASES = """
local tag = function(...) local t = { default = true } for _, k in ipairs({...}) do t[k] = true end return t end
local ITEM, JEWEL = {}, {}
data = { itemBases = {
  ["Iron Cap"] = { type = "Helmet", subType = "Armour", tags = tag("helmet", "armour", "str_armour") },
  ["Felt Cap"] = { type = "Helmet", subType = "Evasion", tags = tag("helmet", "armour", "dex_armour") },
  ["Long Staff"] = { type = "Staff", subType = "Warstaff", tags = tag("warstaff") },
  ["Ash Staff"] = { type = "Staff", tags = tag("staff") },
  ["Ruby"] = { type = "Jewel", tags = tag("jewel", "strjewel") },
  ["Bow"] = { type = "Bow", tags = tag("bow") }, ["Crossbow"] = { type = "Crossbow", tags = tag("crossbow") } } }
itemLib = { getAffixPool = function(b) return b.type == "Jewel" and JEWEL or ITEM end }
local function names(wanted)
  local groups, total = basesOf(wanted)
  if not groups then return "none" end
  local out = {}
  for _, g in ipairs(groups) do out[#out + 1] = g.name end
  return total .. ":" .. table.concat(out, ",")
end
"""


def _bases_chunk():
    source = LOOKUP.read_text(encoding="utf-8")
    chunk = source[source.index("local function modItemTypes"):source.index("local function runeText")]
    return 'local function lower(s) return tostring(s or ""):lower() end\n' + chunk + BASES


@pytest.mark.parametrize("wanted, expected", [
    ("helmet", "2:Felt Cap,Iron Cap"), ("Helmets", "2:Felt Cap,Iron Cap"), ("quarterstaff", "1:Long Staff"),
    ("staff", "1:Ash Staff"), ("bow", "1:Bow"), ("ruby", "1:Ruby"), ("dex_armour", "1:Felt Cap"), ("hat", "none")])
def test_bases_of_a_named_item_type(wanted, expected):
    assert _run_lua(_bases_chunk() + f'return names("{wanted}")') == expected


def test_the_first_tag_an_item_has_decides_where_a_mod_spawns():
    mod = '{ weightKey = { "helmet", "armour", "default" }, weightVal = { 0, 1, 0 } }'
    out = _run_lua(_bases_chunk() + f"local mod = {mod}\nlocal on, never = modItemTypes(mod)\n"
                   'return table.concat(on, ",") .. "|" .. table.concat(never, ",") .. "|" .. '
                   'tostring(spawnsOn(mod, tag("helmet", "armour"))) .. "|" .. tostring(spawnsOn(mod, tag("armour")))')
    assert out == "armour|helmet|false|true"


def test_gem_lines_pob_has_no_rule_for_are_listed_apart():
    source = LOOKUP.read_text(encoding="utf-8")
    chunk = source[source.index("local function statLines"):source.index("-- The numbers PoB keeps for one level")]
    out = _run_lua(
        'local function plain(s) return s end\n'
        'calcLib = { buildSkillInstanceStats = function() return {} end }\n'
        'data = { skillStatMap = { shared_stat = {} },\n'
        '         describeStats = function() return { "own", "shared", "unknown" },\n'
        '           { own = "own_stat", shared = "shared_stat", unknown = "other_stat" } end }\n'
        + chunk +
        'local set = statLines({ statSets = { { label = "Hit", statMap = { own_stat = {} } } } }, 1, 0)[1]\n'
        'return table.concat(set.lines, ",") .. "|" .. table.concat(set.not_counted, ",")\n'
    )
    assert out == "own,shared,unknown|unknown"


@pytest.mark.parametrize("kind, tag, expected", [
    ("shield", "shield", "true"), ("quarterstaff", "warstaff", "true"), ("warstaff", "warstaff", "true"),
    ("buckler", "shield", "false"), ("ring", "ring", "false")])
def test_kinds_pob_renamed_are_found_by_the_tag_of_the_base(kind, tag, expected):
    source = LOOKUP.read_text(encoding="utf-8")
    chunk = source[source.index("local KIND_TAGS"):source.index("function handlers.look_uniques")]
    assert _run_lua(chunk + f'return tostring(isKind({{ tags = {{ {tag} = true }} }}, "{kind}"))') == expected


def test_a_gem_name_two_gems_share_gives_the_plain_gem():
    source = LOOKUP.read_text(encoding="utf-8")
    chunk = source[source.index("local function sortedKeys"):source.index("local function buildMode")]
    chunk += source[source.index("local function findGem"):source.index("function handlers.look_gems")]
    out = _run_lua(
        'local function lower(s) return tostring(s or ""):lower() end\n'
        'data = { gems = { a = { name = "Spark", id = "a", variantId = "UniqueTriggeredSpark" },\n'
        '  b = { name = "Spark", id = "b", variantId = "Spark" }, d = { name = "Storm Caster", id = "d", variantId = "StormTwo" },\n'
        '  c = { name = "Storm Caster", id = "c", variantId = "StormOne" } } }\n' + chunk +
        'return findGem("spark").id .. findGem("UniqueTriggeredSpark").id .. findGem("Storm Caster").id\n'
    )
    assert out == "bac"
