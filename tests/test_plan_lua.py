"""``lua/plan.lua`` run in the LuaJIT that ships with PoB, against a stand-in build."""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import _run_lua

PLAN = Path(__file__).resolve().parents[1] / "lua" / "plan.lua"

STUB = r"""
local function node(id, extra)
  local n = { id = id, dn = "N" .. id, type = "Normal", alloc = true, linked = {} }
  for k, v in pairs(extra or {}) do n[k] = v end
  return n
end
local start = node(1, { type = "ClassStart" })
local passive = node(2)
local ascStart = node(3, { type = "AscendClassStart", ascendancyName = "Titan" })
local asc = node(4, { ascendancyName = "Titan" })
local other = node(5, { ascendancyName = "Second" })
passive.linked = { start }
local spec = { nodes = {}, allocNodes = {}, tree = { secondaryAscendNameMap = { Second = {} } } }
for _, n in ipairs({ start, passive, ascStart, asc, other }) do spec.nodes[n.id] = n; spec.allocNodes[n.id] = n end
function spec:CountAllocNodes()
  local used, ascendancy = 0, 0
  for _, n in pairs(self.allocNodes) do
    if n == passive then used = used + 1 elseif n == asc then ascendancy = ascendancy + 1 end
  end
  return used, ascendancy
end
function spec:DeallocNode(n) n.alloc = false; self.allocNodes[n.id] = nil end
local shown, built = nil, 0
local bm = { spec = spec, characterLevel = 60, characterLevelAutoMode = false,
  controls = { characterLevel = { SetText = function(_, v) shown = v end } },
  configTab = { BuildModList = function() built = built + 1 end },
  calcsTab = { mainOutput = { Life = 5 }, BuildOutput = function() end },
  skillsTab = { socketGroupList = {} },
  itemsTab = { slots = {}, items = {}, PopulateSlots = function() end } }
function bm:EstimatePlayerProgress()
  assert(self.characterLevelAutoMode)
  if FAIL then error("no") end
  self.characterLevel = 7
end
function bm:SaveDB(kind) return "<" .. kind .. " level=" .. self.characterLevel .. "/>" end
local restored = 0
local shared = { session = function() return { bm = bm } end, pick = function(out) return out end,
  restore = function() restored = restored + 1 end, buildMode = function() return "open" end,
  hidden = function() return bm end }
local handlers = {}
dofile = function() return function() end end
assert(loadfile(%s))()(handlers, shared)
"""


def _lua(body: str) -> str:
    return _run_lua(STUB % json.dumps(PLAN.as_posix()) + body)


def test_wi_level_reads_pobs_required_level_and_puts_the_level_back():
    assert _lua("""
local r = handlers.wi_level({})
return table.concat({ r.required_level, r.points_used, r.ascendancy_points, bm.characterLevel, shown,
  tostring(bm.characterLevelAutoMode), built }, "|")
""") == "7|1|1|60|60|false|1"


def test_wi_level_puts_the_level_back_when_pob_fails():
    assert _lua("""
FAIL = true
local ok, err = pcall(handlers.wi_level, {})
return tostring(ok) .. "|" .. bm.characterLevel .. "|" .. tostring(bm.characterLevelAutoMode)
""") == "false|60|false"


def test_wi_links_marks_only_passives_of_the_ascendancy_itself():
    assert _lua("""
local out = {}
for _, n in ipairs(handlers.wi_links({}).nodes) do
  out[#out + 1] = n.id .. (n.fixed and "f" or "") .. (n.ascendancy and "a" or "")
end
return table.concat(out, " ")
""") == "1f 2 3f 4fa 5f"


def test_lvl_check_returns_the_copy_only_when_asked():
    assert _lua("""
local xml = ("x"):rep(30)
local a = handlers.lvl_check({ xml = xml, level = 12, export = true })
local b = handlers.lvl_check({ xml = xml, level = 12, remove = { 2 } })
return table.concat({ a.xml, tostring(b.xml), a.points_used, b.points_used, restored }, "|")
""") == "<code level=12/>|nil|1|0|2"


BANNER_SKILLS = r"""
SkillType = { Banner = 1, Aura = 2 }
local function mods(values)
  return { Sum = function(_, _, _, name) return values[name] or 0 end, More = function() return 1 end }
end
local function banner(group, effects, types)
  return { skillTypes = types or { true, true }, skillCfg = {}, socketGroup = group, effectList = effects,
    skillModList = mods({ AuraEffect = 54, Magnitude = 75 }),
    activeEffect = { grantedEffect = { name = "War Banner" } } }
end
local g1, g2 = {}, {}
bm.skillsTab.socketGroupList = { g1, g2 }
bm.configTab.input = { bannerPlanted = true }
local legacy = { level = 18, grantedEffect = { id = "SupportEnduringLegacyReservationPlayer", statSets = { {
  stats = { "other", LESS or "enduring_legacy_aura_effect_+%_final" }, levels = { [18] = { 7, -52 } } } } } }
bm.calcsTab.mainEnv = { player = { activeSkillList = { banner(g1, {}), banner(g2, { legacy }),
  banner(g2, { legacy }, { true, false }) } } }
local req = { xml = ("x"):rep(30) }
"""


def test_banner_facts_reads_each_banner_aura_and_enduring_legacys_weakness():
    assert _lua(BANNER_SKILLS + """
local r = handlers.banner_facts(req)
local out = { tostring(r.planted), #r.banners }
for _, b in ipairs(r.banners) do
  out[#out + 1] = table.concat({ b.name, b.group, tostring(b.legacy), tostring(b.legacy_more), b.aura_inc,
    b.magnitude_inc, b.aura_more }, ",")
end
return table.concat(out, "|") .. "|" .. restored
""") == "true|2|War Banner,1,false,nil,54,75,1|War Banner,2,true,-52,54,75,1|1"


def test_banner_facts_leaves_the_weakness_to_a_pob_that_applies_it():
    assert _lua(BANNER_SKILLS + """
legacy.grantedEffect.statSets[1].statMap = { ["enduring_legacy_aura_effect_+%_final"] = {} }
local r = handlers.banner_facts(req)
return tostring(r.banners[2].legacy) .. "|" .. r.banners[2].legacy_more
""") == "true|0"


def test_banner_facts_says_so_when_pobs_data_changed():
    out = _lua('LESS = "renamed"\n' + BANNER_SKILLS + """
local ok, err = pcall(handlers.banner_facts, req)
return tostring(ok) .. "|" .. err .. "|" .. restored
""")
    assert out.startswith("false|PoB's data no longer says") and out.endswith("|1")
