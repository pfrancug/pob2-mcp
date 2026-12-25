"""``lua/timeless.lua`` run in the LuaJIT that ships with PoB, against a stand-in tree."""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import _run_lua

TIMELESS = Path(__file__).resolve().parents[1] / "lua" / "timeless.lua"

STUB = r"""
function new() return { ModList = function() return {} end } end
local by = { conqueror = { type = "abyss", id = 1 } }
local own = { sd = { "own" } }
local nodes = {
  [1] = { id = 1, type = "Notable", dn = "Mine", sd = { "own" }, modKey = "own", alloc = true, conqueredBy = by },
  [2] = { id = 2, type = "Notable", dn = "Far", sd = {}, conqueredBy = by },
  [3] = { id = 3, type = "Keystone", dn = "New", sd = { "line" }, alloc = true, conqueredBy = by,
          mods = { { list = {}, extra = "rest" } } },
  [4] = { id = 4, type = "Normal", dn = "Small", sd = { "+5 to Tribute" }, alloc = true, conqueredBy = by },
  [5] = { id = 5, type = "Notable", dn = "Outside", sd = {}, alloc = true },
}
local legion = {
  { id = "abyss_notable_1", dn = "Dark", ["not"] = true, sd = { "20%%" }, modKey = "dark" },
  { id = "abyss_keystone_1", dn = "Key", ks = true, sd = {} },
  { id = "kalguur_notable1", dn = "Rune", ["not"] = true, sd = {} },
}
local spec = { nodes = nodes, tree = { legion = { nodes = legion }, nodes = { own, own, { dn = "Old", sd = {} }, own, own } } }
function spec:ReplaceNode(old, with) old.dn, old.sd, old.modKey = with.dn, with.sd, with.modKey end
local bm = { spec = spec }
local shared = { session = function() return { bm = bm } end }
local handlers = {}
dofile(%s)(handlers, shared)
"""


def _lua(body: str) -> str:
    return _run_lua(STUB % json.dumps(TIMELESS.as_posix()) + body)


def test_passives_are_put_in_place_and_back():
    assert _lua("""
local out = {}
local function note() out[#out + 1] = nodes[1].dn .. ":" .. nodes[1].modKey .. ":" .. #nodes[1].sd end
local undo = shared.setPassives(bm, { ["1"] = "abyss_notable_1" }) note() undo() note()
undo = shared.setPassives(bm, { ["1"] = "" }) note() undo() note()
return table.concat(out, "|")
""") == "Dark:dark:1|Mine:own:1|(nothing)::0|Mine:own:1"


def test_only_a_conquered_notable_takes_a_notable_of_its_jewel_and_nothing_is_half_done():
    out = _lua("""
local out = {}
for _, try in ipairs({ { ["9"] = "" }, { ["5"] = "" }, { ["3"] = "" }, { ["1"] = "kalguur_notable1" },
                       { ["1"] = "abyss_keystone_1" }, { ["1"] = "abyss_notable_1", ["2"] = "nope" } }) do
  local ok, err = pcall(shared.setPassives, bm, try)
  out[#out + 1] = tostring(ok) .. " " .. tostring(err)
end
return table.concat(out, "|") .. "|" .. nodes[1].dn
""").split("|")
    assert all(line.startswith("false ") for line in out[:6]) and out[6] == "Mine"
    assert "no passive 9" in out[0] and "Outside is not a notable" in out[1] and "kalguur_notable1" in out[3]


def test_what_a_jewel_conquers():
    assert _lua("""
local s = handlers.tl_state({})
return table.concat({ #s.notables, s.notables[1].name, s.unallocated_notables, s.keystones[1].was, s.keystones[1].now,
  s.keystones[1].not_read[1], s.small["+5 to Tribute"] }, "|")
""") == "1|Mine|1|Old|New|line|1"
