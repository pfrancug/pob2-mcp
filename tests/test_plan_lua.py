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
