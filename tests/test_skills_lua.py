"""``lua/skills.lua`` run in the LuaJIT that ships with PoB, against a stand-in build."""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import _run_lua

SKILLS = Path(__file__).resolve().parents[1] / "lua" / "skills.lua"

STUB = r"""
data = { skills = { Claw = { name = "Claw" }, Rite = { name = "Blood Rite" } },
  spectres = { ["M/A"] = true, ["M/B"] = true, ["M/C"] = true },
  minions = { ["M/A"] = { name = "Zealot", monsterCategory = "Humanoid", skillList = { "Claw" } },
              ["M/B"] = { name = "Zealot", monsterCategory = "Humanoid", skillList = { "Rite" } },
              ["M/C"] = { name = "Bear", monsterCategory = "Beast", skillList = { "Claw" } } } }
local gem = { skillId = "SummonSpectrePlayer", enabled = false, statSet = {}, skillMinionSkill = 2 }
local spark = { skillId = "SparkPlayer", statSet = { SparkPlayer = 2 }, skillStageCount = 3 }
local group = { label = "G", enabled = false, gemList = { gem, spark }, mainActiveSkill = 1 }
local restored = 0
local bm = { skillsTab = { socketGroupList = { group } }, calcsTab = { calcs = {
  getActiveSkillDisplayName = function(s) return s.activeEffect.grantedEffect.name end } } }
local shared = { buildMode = function() return "open" end, hidden = function() return bm end,
  restore = function(v) assert(v == "open"); restored = restored + 1 end,
  fullCalc = function(b)
    assert(b.mainSocketGroup == 1)
    group.displaySkillList = {}
    if gem.enabled then
      table.insert(group.displaySkillList, {
        activeEffect = { srcInstance = gem, statSet = { skillFlags = {} },
          grantedEffect = { id = "SummonSpectrePlayer", name = "Spectre: {0} ", minionList = {}, statSets = { {} } } },
        minionList = { "M/A" }, minion = { type = "M/A", activeSkillList = {
          { activeEffect = { grantedEffect = data.skills.Claw } }, { activeEffect = { grantedEffect = data.skills.Rite } } } } })
    end
    table.insert(group.displaySkillList, {
      activeEffect = { srcInstance = spark, statSet = { skillFlags = { multiStage = true } },
        grantedEffect = { id = "SparkPlayer", name = "Big Spark", statSets = { { label = "Projectile" }, { label = "Explosion" } } } },
      minionList = {}, skillModList = { Sum = function(_, _, _, key) return key == "Multiplier:BigSparkMaxStages" and 4 or 0 end } })
  end }
local handlers = {}
dofile(%s)(handlers, shared)
"""


def _lua(body: str) -> str:
    return _run_lua(STUB % json.dumps(SKILLS.as_posix()) + body)


def test_choices_of_a_group():
    out = _lua("""
local g = handlers.skill_options({ xml = ("x"):rep(30), group = 1, gem = 1 }).groups[1]
local a, b = g.skills[1], g.skills[2]
return table.concat({ g.gems[1], a.gem, a.library, a.minion.name, a.minion_skills[2], a.minion_skill, tostring(a.selected),
  tostring(a.parts), b.gem, b.parts[2], b.part, b.stages, b.max_stages, tostring(b.minions), restored }, "|")
""")
    assert out == "SummonSpectrePlayer|1|spectre|Zealot|Blood Rite|2|true|nil|2|Explosion|2|3|4|nil|1"


def test_a_gem_that_is_off_has_no_entry_and_a_missing_group_is_an_error():
    out = _lua("""
local off = #handlers.skill_options({ xml = ("x"):rep(30) }).groups[1].skills
local ok, err = pcall(handlers.skill_options, { xml = ("x"):rep(30), group = 5 })
return off .. "|" .. tostring(ok) .. "|" .. err .. "|" .. restored
""")
    assert out == "1|false|PoB's copy of this build has no skill group 5; it has 1|2"


def test_monsters_by_name_id_and_library():
    out = _lua("""
local function find(req)
  local ok, res = pcall(handlers.skill_monster, req)
  return ok and res.monster.id or res
end
return table.concat({ find({ name = "bear" }), find({ name = "m/b" }), find({ name = "zealot", known = { "M/B" } }),
  find({ name = "Zealot" }), find({ name = "zealot", library = "beast" }), find({ name = "be", library = "beast" }) }, "\\n")
""").split("\n")
    assert out[:3] == ["M/C", "M/B", "M/B"]
    assert out[3].startswith("2 monsters match 'Zealot'") and "M/A (Zealot: Claw); M/B (Zealot: Blood Rite)" in out[3]
    assert "beast library has no 'zealot'" in out[4] and out[5] == "M/C"
