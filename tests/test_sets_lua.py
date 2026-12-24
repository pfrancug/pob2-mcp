"""``lua/sets.lua`` against a stand-in for PoB's build, in the LuaJIT that ships with PoB.

The stand-ins only record what PoB's methods were asked to do.
"""

from __future__ import annotations

import json
from pathlib import Path

from test_lookup_lua import DLL, _run_lua

SETS = Path(__file__).resolve().parents[1] / "lua" / "sets.lua"

STUB = """
package.path = package.path .. ";%s/?.lua"
local json = require("dkjson")
local calls = {}
local function note(...) calls[#calls + 1] = table.concat({ ... }, " ") end

-- PoB's item set service: the same method names on the tab's lists
new = function(name)
  local object = {}
  object[name] = function(_, tab)
    local s = {}
    function s:NewItemSet(title)
      local id = #tab.itemSetOrderList + 1
      tab.itemSets[id] = { title = title }
      tab.itemSetOrderList[id] = id
    end
    function s:CopyItemSet(id, title) self:NewItemSet(title) note("copied", id) end
    function s:RenameItemSet(id, title) tab.itemSets[id].title = title end
    function s:DeleteItemSet(id, index) note("delete", id, "at", index) end
    return s
  end
  return object
end

local spec = { curClassId = 1, curClassName = "Witch", curAscendClassId = 0, curAscendClassName = "None",
               allocated = 12 }
spec.tree = { classes = {
  [1] = { name = "Witch", classes = { [0] = { name = "None" }, [1] = { name = "Infernalist" } } },
  [2] = { name = "Ranger", classes = { [0] = { name = "None" }, [1] = { name = "Deadeye" } } },
} }
spec.curClass = spec.tree.classes[1]
function spec:CountAllocNodes() return self.allocated, 0 end
function spec:IsClassConnected() return false end
function spec:ConnectToClass() note("connect") return true end
function spec:SelectClass(id)
  self.curClassId, self.curClass, self.curClassName = id, self.tree.classes[id], self.tree.classes[id].name
end
function spec:SelectAscendClass(id)
  self.curAscendClassId, self.curAscendClassName = id, self.curClass.classes[id].name
end
function spec:AddUndoState() end
function spec:SetWindowTitleWithBuildClass() end

local items = { itemSets = { [1] = { title = "Default" } }, itemSetOrderList = { 1 }, activeItemSetId = 1 }
function items:SetActiveItemSet(id) self.activeItemSetId = id note("activate", id) end
local build = { spec = spec, treeTab = {}, itemsTab = items, skillsTab = {}, configTab = {} }
function build:GetLoadoutByName(name)
  if name == "Boss" then return { specId = 2, itemSetId = 3, skillSetId = 4, configSetId = 5 } end
end
main = { mode = "BUILD" }

local handlers = {}
dofile(%s)(handlers, { buildMode = function() return build end })
local function ask(command, req)
  local ok, result = pcall(handlers[command], req)
  return json.encode(ok and result or { error = result })
end
"""


def _sets(script: str):
    runtime = (DLL.parent / "lua").as_posix()
    out = _run_lua(STUB % (runtime, json.dumps(SETS.as_posix())) + script)
    return json.loads("[" + out + "]")


def test_a_new_set_becomes_active_only_when_asked():
    quiet, loud, calls = _sets("""
      local a = ask("set_manage", { kind = "items", action = "create", name = "maps" })
      local b = ask("set_manage", { kind = "items", action = "create", name = "boss", activate = true })
      return table.concat({ a, b, json.encode(calls) }, ",")""")
    assert quiet == {"set_id": 2} and loud == {"set_id": 3}
    assert calls == ["activate 3"]


def test_set_requests_that_cannot_be_done_say_why():
    last, unknown, unnamed, action = _sets("""return table.concat({
      ask("set_manage", { kind = "items", action = "delete", set = 1 }),
      ask("set_manage", { kind = "items", action = "rename", set = 9, name = "x" }),
      ask("set_manage", { kind = "items", action = "create", name = "  " }),
      ask("set_manage", { kind = "items", action = "merge", set = 1, name = "x" }) }, ",")""")
    assert "at least one item set" in last["error"]
    assert "no such set" in unknown["error"]
    assert "give a name" in unnamed["error"]
    assert "action must be" in action["error"]


def test_a_class_change_that_would_reset_the_tree_needs_reset_or_connect():
    refused, unknown, done, calls = _sets("""return table.concat({
      ask("set_class", { class = "ranger" }),
      ask("set_class", { ascendancy = "Lich" }),
      ask("set_class", { ascendancy = "deadeye", connect = true }),
      json.encode(calls) }, ",")""")
    assert "12 points" in refused["error"] and "Nothing was changed" in refused["error"]
    assert "no ascendancy called 'Lich'" in unknown["error"]
    assert done["before"]["class"] == "Witch"
    assert done["after"]["class"] == "Ranger" and done["after"]["ascendancy"] == "Deadeye"
    assert calls == ["connect"]


def test_a_loadout_gives_its_set_ids():
    found, missing = _sets("""return table.concat({
      ask("set_loadout", { name = "Boss" }), ask("set_loadout", { name = "Maps" }) }, ",")""")
    assert found == {"tree": 2, "items": 3, "skills": 4, "config": 5}
    assert "no loadout named 'Maps'" in missing["error"]


def test_a_variant_switches_sets_on_a_hidden_copy_and_restores_the_screen():
    done, unknown, calls = _sets("""
      local hidden = { itemsTab = items, treeTab = {}, skillsTab = {}, configTab = {},
                       calcsTab = { BuildOutput = function() note("calc") end } }
      function hidden:SaveDB() return "<xml/>" end
      items.itemSets[2], items.itemSetOrderList[2] = { title = "maps" }, 2
      local handlers = {}
      dofile(%s)(handlers, { buildMode = function() return build end, hidden = function() return hidden end,
                             restore = function() note("restore") end })
      local function variant(req)
        local ok, result = pcall(handlers.set_variant, req)
        return json.encode(ok and result or { error = result })
      end
      return table.concat({ variant({ xml = string.rep("x", 30), items = 2 }),
                            variant({ xml = string.rep("x", 30), items = 7 }), json.encode(calls) }, ",")
    """ % json.dumps(SETS.as_posix()))
    assert done == {"xml": "<xml/>"} and "no such set" in unknown["error"]
    assert calls == ["activate 2", "calc", "restore", "restore"]
