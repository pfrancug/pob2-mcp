"""The planner tools and ``lua/planner.lua`` (in PoB's LuaJIT, against a stand-in build)."""

from __future__ import annotations

import faulthandler
import json
from pathlib import Path

from pob2_mcp import server, tools
from test_lookup_lua import DLL, _run_lua

LUA = Path(__file__).resolve().parents[1] / "lua"


def test_planner_tools_are_registered():
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    assert {"list_planner_files", "export_planner", "import_planner"} <= names


def test_export_planner_passes_the_sets_and_the_expected_build(monkeypatch):
    sent = []
    monkeypatch.setattr(tools.common, "_guard", lambda: None)
    monkeypatch.setattr(tools.common, "_request", lambda cmd, **kw: sent.append((cmd, kw)) or {"files": []})
    assert tools.planner.export_planner(tree="Maps", expected_build="A") == {"files": []}
    command, params = sent[0]
    assert command == "planner_export" and params["tree"] == "Maps" and params["expect"] == "A"
    assert params["overwrite"] is False


STUB = r"""
local LUA = %s
main = { mode = "BUILD", popups = {} }
function main:OpenMessagePopup() error("a popup stayed open") end
local build
local function spec(title) return { title = title, treeVersion = "0_4", allocNodes = {}, tree = {}, CountAllocNodes = function() return 3 end } end
local Export = {
  DefaultDir = function() return "C:/Planner/" end,
  BuildPath = function(name, version, dir) return dir:match("^(.*[/\\])") .. name .. ".build" end,
  ResolveSelection = function(bm, s) return bm.treeTab.specList[s.specIndex] end,
  WriteFile = function(_, path) written = path; return path end,
  ReadFile = function(path) return { name = "n", passives = { { id = "a" } }, skills = {} } end,
  ListBuildFiles = function() return {} end,
}
package.preload["Modules.BuildExportPoE2"] = function() return Export end
build = {
  buildName = "Mine", dbFileName = "C:/Builds/Mine.xml", targetVersion = "0_4",
  treeTab = { specList = { spec("Acts"), spec("Maps") }, activeSpec = 1 },
  skillsTab = { skillSetOrderList = { 1 }, skillSets = { [1] = {} }, activeSkillSetId = 1 },
  itemsTab = { itemSetOrderList = { 1 }, itemSets = { [1] = {} }, activeItemSetId = 1 },
  importTab = { ImportBuildPlannerTree = function()
    main:OpenMessagePopup("Tree Import", "1 unknown passive(s) were skipped.")
  end },
}
local realOpen = io.open
io.open = function(path, mode)
  if path == "C:/Planner/there.build" then return { close = function() end } end
  if path:match("^C:/Planner/") then return nil end
  return realOpen(path, mode)
end
local handlers = {}
dofile(LUA .. "planner.lua")(handlers, { buildMode = function() return build end })
local json = require("dkjson")
local function ask(name, req)
  local ok, result = pcall(handlers[name], req)
  return json.encode(ok and result or { error = result })
end
"""


def _planner(script: str):
    source = STUB % json.dumps(str(LUA).replace("\\", "/") + "/")
    runtime = str(DLL.parent).replace("\\", "/")
    source = f'package.path = package.path .. ";{runtime}/lua/?.lua"\n' + source + script
    watched = faulthandler.is_enabled()
    faulthandler.disable()
    try:
        return json.loads("[" + _run_lua(source) + "]")
    finally:
        if watched:
            faulthandler.enable()


def test_export_uses_the_active_or_named_sets_and_keeps_existing_files():
    named, refused, unknown = _planner("""return table.concat({
      ask("planner_export", { tree = "maps" }),
      ask("planner_export", { name = "there" }),
      ask("planner_export", { tree = "nope" }) }, ",")""")
    assert named["files"][0]["path"] == "C:/Planner/Mine.build" and named["files"][0]["passives"] == 1
    assert "overwrite=true" in refused["error"]
    assert "1 Acts, 2 Maps" in unknown["error"]


def test_import_returns_pobs_popups_as_warnings():
    done, empty, missing = _planner("""return table.concat({
      ask("planner_import", { file = "there", tree = true }),
      ask("planner_import", { file = "there", skills = true }),
      ask("planner_import", { file = "gone", tree = true }) }, ",")""")
    assert done["warnings"] == ["Tree Import: 1 unknown passive(s) were skipped."]
    assert done["tree"] == {"id": 1, "name": "Acts", "points_used": 3}
    assert "no skills" in empty["error"] and "no such file" in missing["error"]


def test_export_and_import_name_what_the_format_cannot_hold():
    exported, imported = _planner("""
      local acts = build.treeTab.specList[1]
      acts.jewels = { [5] = 1 }
      acts.allocNodes = { [5] = {}, [7] = {} }
      acts.hashOverrides = { [7] = { variantEffectId = 9, dn = "Clan Relic" } }
      build.itemsTab.items = { [1] = { name = "Ruby" } }
      build.treeTab.specList[2].allocNodes = { [7] = {} }
      build.importTab.ImportBuildPlannerTree = function() build.treeTab.activeSpec = 2 end
      return ask("planner_export", {}) .. "," .. ask("planner_import", { file = "there", tree = true })""")
    lost = {"tree_jewels": ["Ruby"], "pick_one_choices": ["Clan Relic"]}
    assert exported["files"][0]["not_in_file"] == lost
    assert imported["lost"] == lost


def test_import_gives_attribute_passives_the_attribute_the_file_names():
    done, = _planner("""
      local set, acts = {}, build.treeTab.specList[1]
      Export.ReadFile = function() return { passives = { { id = "str7", additional_text = "Allocate Intelligence" } } } end
      acts.tree = { nodeIdByStringId = { str7 = 7 } }
      acts.allocNodes, acts.nodes, acts.hashOverrides = { [7] = {} }, {}, {}
      acts.nodeNotes = { [7] = "Allocate Intelligence" }
      acts.GetAttributeIndexForNodeId = function(_, id, name) return name == "Intelligence" and 3 or 0 end
      acts.SwitchAttributeNode = function(_, id, index) set[id] = index end
      ask("planner_import", { file = "there", tree = true })
      return json.encode({ index = set[7], note = acts.nodeNotes[7] or "none" })""")
    assert done == {"index": 3, "note": "none"}
