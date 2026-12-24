"""``lua/tabs.lua`` against stand-ins for PoB's data, in the LuaJIT that ships with PoB.

The names and numbers here are made up.
"""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import DLL, _run_lua

TABS = Path(__file__).resolve().parents[1] / "lua" / "tabs.lua"

STUB = """
package.path = package.path .. ";%s/?.lua"
local json = require("dkjson")
data = {
  powerStatList = { { stat = "CombinedDPS", label = "Combined DPS" }, { label = "no stat" } },
  bossSkillsList = { { val = "None" }, { val = "Test Slam" } },
  bossSkills = { ["Test Slam"] = { DamageType = "Melee", tooltip = "A made-up slam",
                                   DamageMultipliers = { Physical = 1, Fire = 1 } } },
  itemMods = { Item = { life = { "+1 to Life", type = "Prefix", level = 3 } }, Exclusive = {}, Jewel = {} },
  essences = { e = { name = "Test Essence", type = "Lesser", tierLevel = 1,
                     mods = { Ring = "life", Amulet = "life" } } },
  emotions = {},
  itemBases = { a = { name = "Test Bow", type = "Bow" } },
  runeforgingCrafts = { ["Test Bow"] = { { name = "Runed Bow" }, { name = "Runed Bow" } } },
}
local helpers = {
  lower = function(s) return tostring(s or ""):lower() end,
  plain = function(s) return s end,
  matches = function(query, ...)
    local hay = table.concat({ ... }, "\\n"):lower()
    return hay:find(tostring(query or ""):lower(), 1, true) ~= nil
  end,
  page = function(rows) return rows end,
  sortedKeys = function(t)
    local keys = {}
    for k in pairs(t) do keys[#keys + 1] = k end
    table.sort(keys)
    return keys
  end,
}
local handlers = {}
local restored = 0
dofile(%s)(handlers, { buildMode = function() return nil end,
                       restore = function() restored = restored + 1 end }, helpers)
local function ask(command, req)
  local ok, result = pcall(handlers[command], req)
  return json.encode(ok and result or { error = result })
end
"""


def _tabs(script: str):
    runtime = (DLL.parent / "lua").as_posix()
    out = _run_lua(STUB % (runtime, json.dumps(TABS.as_posix())) + script)
    return json.loads("[" + out + "]")


def test_crafting_groups_item_types_and_names_each_runeforged_base_once():
    every, bows, wrong = _tabs("""return table.concat({
      ask("look_crafting", {}), ask("look_crafting", { item_type = "bow" }),
      ask("look_crafting", { kind = "orb" }) }, ",")""")
    essence, runeforge = every["crafts"]
    assert essence["mods"] == [{"item_types": ["Amulet", "Ring"], "text": ["+1 to Life"],
                                "affix": "Prefix", "level": 3}]
    assert runeforge["becomes"] == ["Runed Bow"]
    assert bows["total"] == 1 and bows["crafts"][0]["kind"] == "runeforge"
    assert "essence, liquid_emotion or runeforge" in wrong["error"]


def test_crafting_finds_every_shield_and_quarterstaves_under_both_names():
    shields, staves = _tabs("""
data.essences = { e = { name = "Test Essence", type = "Lesser", tierLevel = 1,
  mods = { Buckler = "life", CrestShield = "life", Targe = "life", TowerShield = "life", Warstaff = "life", Ring = "life" } } }
return ask("look_crafting", { item_type = "shield" }) .. "," .. ask("look_crafting", { item_type = "quarterstaff" })""")
    assert shields["crafts"][0]["mods"][0]["item_types"] == ["Buckler", "CrestShield", "Targe", "TowerShield"]
    assert staves["crafts"][0]["mods"][0]["item_types"] == ["Warstaff"]


def test_boss_presets_without_a_build_give_no_enemy_numbers():
    found, wrong = _tabs("""return table.concat({
      ask("look_bosses", { query = "slam" }), ask("look_bosses", { tier = "mega" }) }, ",")""")
    assert found["total"] == 1
    assert found["presets"][0]["damage"] == ["Fire", "Physical"]
    assert "enemy" not in found["presets"][0]
    assert "boss, pinnacle or uber" in wrong["error"]


def test_power_report_needs_an_open_build():
    (answer,) = _tabs("""return ask("power_report", { xml = string.rep("x", 30) })""")
    assert "no build is open" in answer["error"]
