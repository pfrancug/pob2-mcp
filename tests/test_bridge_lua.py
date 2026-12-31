"""``lua/bridge.lua`` run in the LuaJIT that ships with PoB, against a stand-in for PoB's
``main`` that switches builds the way ``Modules/Main.lua`` does: ``SetMode`` only queues
the switch, and the next frame carries it out after the bridge was polled.

Skipped where PoB is not installed (only its DLL and JSON module are used; PoB is not started).
"""

from __future__ import annotations

import faulthandler
import json
from pathlib import Path

from test_lookup_lua import DLL, _run_lua

BRIDGE = Path(__file__).resolve().parents[1] / "lua" / "bridge.lua"

STUB = r"""
local ROOT, BRIDGE = %s, %s
function GetRuntimePath() return ROOT end
launch = { versionNumber = "0" }
function launch:ShowErrMsg(text)
  self.promptMsg = self.promptMsg or ("^1Error:\n\n^0^1" .. text .. "\n^8v0\n^0Press Enter/Escape to dismiss")
end

-- one fake connection: `send` holds requests, `got` the reply lines
local conn = { send = "", got = "" }
function conn:settimeout() end
function conn:close() end
function conn:receive() local d = self.send; self.send = ""; return nil, "timeout", d end
function conn:send_(d) self.got = self.got .. d; return #d end
local sock = setmetatable({}, { __index = { settimeout = conn.settimeout, close = conn.close,
  receive = function() return conn:receive() end, send = function(_, d) return conn:send_(d) end } })
local waiting = sock
package.preload.socket = function()
  return { tcp4 = function()
    return { setoption = function() return 1 end, bind = function() return 1 end, listen = function() end,
             settimeout = function() end, close = function() end,
             accept = function() local c = waiting; waiting = nil; return c end }
  end }
end

-- builds: files on "disk"; an XML with BROKEN does not load, one with OLD must be converted
disk = { ["C:/Builds/A.xml"] = "<PathOfBuilding2 A                      />",
         ["C:/Builds/guides/B.xml"] = "<PathOfBuilding2 B                      />",
         ["C:/Builds/Broken.xml"] = "<PathOfBuilding2 BROKEN                 />",
         ["C:/Builds/Old.xml"] = "<PathOfBuilding2 OLD                    />" }
local realOpen = io.open
io.open = function(path, mode)
  if disk[path] then
    return { close = function() end, seek = function() return #disk[path] end, read = function() return disk[path] end }
  end
  return realOpen(path, mode)
end

main = { mode = "LIST", modes = {}, buildPath = "C:/Builds/", popups = {} }
function main:SetMode(mode, ...) self.newMode, self.newModeArgs = mode, { ... } end
local function newBuild()
  local bm = {}
  function bm:Init(file, name, xml)
    self.dbFileName, self.buildName, self.xmlSectionList, self.targetVersion = file, name, {}, "0_4"
    self.modFlag = xml ~= nil
    self.xml = xml or disk[file] or "<PathOfBuilding2 new                    />"
    if self.xml:find("BROKEN") then
      launch:ShowErrMsg("bad file")
      main:SetMode("LIST")
      return
    end
    if self.xml:find("OLD") then self.targetVersion = nil; table.insert(main.popups, 1, {}) return end
    self.calcsTab = { mainOutput = MAIN_OUTPUT or { Life = 100 }, mainEnv = { player = {} } }
  end
  function bm:SaveDB() return self.xml end
  function bm:SaveDBFile() disk[self.dbFileName] = self.xml; self.modFlag = false end
  return bm
end
function LoadModule() return newBuild() end
main.modes.BUILD = newBuild()

dofile(BRIDGE)
function frame()
  Pob2McpFrame()
  while main.newMode do
    main.mode, main.newMode = main.newMode, nil
    if main.mode == "BUILD" then main.modes.BUILD:Init(unpack(main.newModeArgs)) end
  end
end
function ask(...)   -- all requests arrive together, as from a client that does not wait
  conn.got = ""
  conn.send = table.concat({ ... }, "\n") .. "\n"
  for _ = 1, 12 do frame() end
  return (conn.got:gsub("\n$", ""):gsub("\n", ","))
end
"""


def _bridge(script: str):
    root = str(DLL.parent).replace("\\", "/") + "/"
    source = STUB % (json.dumps(root), json.dumps(str(BRIDGE).replace("\\", "/"))) + script
    # LuaJIT raises Lua errors as Windows exceptions; the fault handler would report each one
    watched = faulthandler.is_enabled()
    faulthandler.disable()
    try:
        return json.loads("[" + _run_lua(source) + "]")
    finally:
        if watched:
            faulthandler.enable()


OPEN_A = """ask('{"id":1,"cmd":"lib_open","path":"A"}')\n"""


def test_opening_a_build_answers_once_it_is_open_and_later_requests_wait():
    opened, read = _bridge("""return ask('{"id":1,"cmd":"lib_open","path":"guides/B"}', '{"id":2,"cmd":"read"}')""")
    assert opened["ok"] and opened["opened"] and opened["name"] == "B"
    assert opened["file"] == "C:/Builds/guides/B.xml"
    assert "B" in read["xml"] and read["name"] == "B"


def test_a_build_that_does_not_open_is_an_error_and_leaves_none_open():
    broken, info, write = _bridge(OPEN_A + """return ask('{"id":1,"cmd":"lib_open","path":"Broken"}',
      '{"id":2,"cmd":"info"}', '{"id":3,"cmd":"write","xml":"<PathOfBuilding2 A changed              />"}')""")
    assert not broken["ok"] and broken["error"] == 'PoB did not open "Broken": bad file'
    assert info["open"] is False
    assert not write["ok"] and "no build is open" in write["error"]


def test_a_second_failure_is_seen_while_pob_still_shows_the_first():
    first, second, opened = _bridge("""local open = '{"id":1,"cmd":"lib_open","path":"Broken"}'
      return ask(open, open, '{"id":2,"cmd":"lib_open","path":"A"}')""")
    assert "bad file" in first["error"] and "bad file" in second["error"]
    assert opened["ok"]


def test_a_build_pob_wants_to_convert_does_not_count_as_open():
    old, info = _bridge("""return ask('{"id":1,"cmd":"lib_open","path":"Old"}', '{"id":2,"cmd":"info"}')""")
    assert not old["ok"] and "convert Old" in old["error"]
    assert info["open"] is False


def test_expect_takes_a_name_or_path_and_refuses_another_build():
    asks = ", ".join(f"""'{{"id":{i},"cmd":"read","expect":"{want}"}}'""" for i, want in enumerate(
        ["B", "b.xml", "guides/B", r"C:\\\\Builds\\\\guides\\\\B.xml", "A", "other/B"]))
    replies = _bridge(f"""ask('{{"id":1,"cmd":"lib_open","path":"guides/B"}}')\nreturn ask({asks})""")
    assert [r["ok"] for r in replies] == [True, True, True, True, False, False]
    assert 'the open build is "B", not "A"' in replies[4]["error"]


def test_a_write_is_refused_after_another_build_was_opened():
    first, _opened, write, read = _bridge(OPEN_A + """
      local read = ask('{"id":1,"cmd":"read"}')
      local id = read:match('"open_id":(%d+)')
      return read .. "," .. ask('{"id":2,"cmd":"lib_open","path":"guides/B"}',
        '{"id":3,"cmd":"write","open_id":' .. id .. ',"xml":"<PathOfBuilding2 A changed              />"}',
        '{"id":4,"cmd":"read"}')""")
    assert first["ok"] and not write["ok"] and "another build was opened" in write["error"]
    assert "changed" not in read["xml"]


def test_a_write_pob_cannot_load_puts_the_build_back():
    write, read, good = _bridge(OPEN_A + """
      return ask('{"id":1,"cmd":"write","xml":"<PathOfBuilding2 A BROKEN               />"}', '{"id":2,"cmd":"read"}',
        '{"id":3,"cmd":"write","xml":"<PathOfBuilding2 A changed              />"}')""")
    assert not write["ok"] and "bad file" in write["error"] and "put back as it was" in write["error"]
    assert read["name"] == "A" and "BROKEN" not in read["xml"]
    assert good["ok"] and good["applied"] and good["open_id"] > read["open_id"]


def test_a_hidden_copy_on_screen_is_flagged_and_never_changed():
    info, write, save_as, opened = _bridge("""
      main.modes.BUILD:Init(false, "poblink-whatif", "<PathOfBuilding2 hidden                 />")
      main.mode = "BUILD"
      return ask('{"id":1,"cmd":"info"}', '{"id":2,"cmd":"write","xml":"<PathOfBuilding2 x                      />"}',
        '{"id":3,"cmd":"lib_save_as","path":"C"}', '{"id":4,"cmd":"lib_open","path":"A"}')""")
    assert info["hidden_copy"] is True and "hidden copies" in info["warning"]
    assert not write["ok"] and "hidden copies" in write["error"]
    assert not save_as["ok"]
    assert opened["ok"] and opened["name"] == "A"   # leaving it needs no discard


def test_a_hidden_build_that_does_not_load_leaves_the_open_build_alone():
    broken, old, info = _bridge(OPEN_A + """
      local out = ask('{"id":1,"cmd":"calc","xml":"<PathOfBuilding2 BROKEN      />"}',
        '{"id":2,"cmd":"calc","xml":"<PathOfBuilding2 OLD         />"}', '{"id":3,"cmd":"info"}')
      assert(#main.popups == 0 and not launch.promptMsg)
      return out""")
    assert "bad file" in broken["error"] and "converting" in old["error"]
    assert info["open"] and info["name"] == "A"


def _gem_chunk() -> str:
    source = BRIDGE.read_text(encoding="utf-8")
    return ("""
function copyTable(t) local o = {} for k, v in pairs(t) do o[k] = v end return o end
local gems = { Curse = { name = "Curse", naturalMaxLevel = 20, grantedEffect = {} } }
local function wiGemData(id) return gems[id] or error("PoB has no gem " .. tostring(id)) end
local function wiGemLevel(_, _, cap) return math.min(cap or 20, 20) end
local aura = { support = true }
local blasphemy = { nameSpec = "Blasphemy", level = 9, quality = 5,
  gemData = { name = "Blasphemy", grantedEffect = {}, additionalGrantedEffects = { aura } } }
local curse = { nameSpec = "Curse", level = 20, quality = 11, gemData = gems.Curse }
local group = { gemList = { blasphemy, curse } }
local bm = { skillsTab = { socketGroupList = { group } }, calcsTab = { calcs = {} } }
""" + source[source.index("local function wiSetGem"):source.index("-- An unallocated Attribute node carries")])


def test_a_gem_change_can_set_only_level_or_quality():
    out = _run_lua(_gem_chunk() + """
      local undo = wiSetGem(bm, 1, 2, true, false, 20)
      local out = { curse.nameSpec, curse.level, curse.quality }
      undo()
      out[#out + 1] = group.gemList[2].quality
      wiSetGem(bm, 1, 1, "Curse", nil, nil)       -- a swap keeps the slot's quality
      out[#out + 1] = group.gemList[1].nameSpec .. group.gemList[1].quality
      wiSetGem(bm, 1, 3, "Curse", nil, 15)
      out[#out + 1] = group.gemList[3].quality
      out[#out + 1] = tostring(pcall(wiSetGem, bm, 1, 7, true, 1))
      return table.concat(out, "|")""")
    assert out == "Curse|20|20|11|Curse5|15|false"


def test_changed_groups_are_linked_by_pob_and_put_back():
    out = _run_lua(_gem_chunk() + """
      local old, calls = { isSupporting = { [curse] = true } }, 0
      blasphemy.supportEffect = old
      local fresh = { srcInstance = blasphemy, isSupporting = {} }
      bm.calcsTab.calcs.initEnv = function(b, mode, override)
        calls = calls + 1
        assert(b == bm and mode == "CALCULATOR" and override == "item" and blasphemy.supportEffect == nil)
        return { player = { activeSkillList = {
          { activeEffect = { srcInstance = blasphemy }, supportList = { fresh } }, { activeEffect = {} } } } }
      end
      local undo = wiLinkGems(bm, { group }, "item")
      local during = blasphemy.supportEffect == fresh and blasphemy.displayEffect ~= nil
      undo()
      local after = blasphemy.supportEffect == old and blasphemy.displayEffect == nil
      local plain = wiLinkGems(bm, { { gemList = { curse } } })
      bm.calcsTab.calcs.initEnv = function() error("no") end
      local failed = not pcall(wiLinkGems, bm, { group })
      return table.concat({ tostring(during), tostring(after), tostring(plain), calls, tostring(failed),
        tostring(blasphemy.supportEffect == old) }, "|")""")
    assert out == "true|true|nil|1|true|true"


def test_removing_a_passive_names_the_weapon_set_passives_it_carries():
    source = BRIDGE.read_text(encoding="utf-8")
    chunk = source[source.index("local function wiRemoveSet"):source.index("-- The item slot a remove_item change empties")]
    out = _run_lua("""
      -- start 1 - 2 - 3 (weapon set 1) and 1 - 4; PoB's `depends` does not list 3 under 2
      local nodes = {}
      for id = 1, 4 do nodes[id] = { id = id, dn = "N" .. id, alloc = true, type = "Normal", allocMode = 0, linked = {} } end
      nodes[1].type, nodes[3].allocMode = "ClassStart", 1
      for _, e in ipairs({ { 1, 2 }, { 2, 3 }, { 1, 4 } }) do
        table.insert(nodes[e[1]].linked, nodes[e[2]]); table.insert(nodes[e[2]].linked, nodes[e[1]])
      end
      for _, n in ipairs(nodes) do n.depends = { n } end
      local spec = { nodes = nodes, allocNodes = nodes }
      function spec:FindStartFromNode(node, visited)
        node.visited = true; visited[#visited + 1] = node
        for _, o in ipairs(node.linked) do
          if o.alloc and (o.type == "ClassStart" or (not o.visited and self:FindStartFromNode(o, visited))) then return true end
        end
        return false
      end
      """ + chunk + """
      local _, a = wiRemoveSet(spec, { 2 })
      local _, b = wiRemoveSet(spec, { 4 })
      return #a .. ":" .. tostring(a[1] and a[1].id) .. "|" .. #b .. "|" .. tostring(nodes[2].alloc and nodes[3].alloc)""")
    assert out == "1:3|0|true"


def test_a_gems_level_with_bonuses_and_why_a_support_does_nothing():
    source = BRIDGE.read_text(encoding="utf-8")
    chunk = source[source.index("local function groupGems"):source.index("-- fields: stats to report for the group next")]
    out = _run_lua(chunk + """
local skill = { name = "Spark" }
local good, idle = { support = true, name = "Good" }, { support = true, name = "Idle" }
local a = { nameSpec = "Spark", level = 20, grantedEffect = skill }
local b = { nameSpec = "Good", level = 1, grantedEffect = good }
local c = { nameSpec = "Idle", level = 1, grantedEffect = idle }
local gems = groupGems({ gemList = { a, b, c }, displaySkillList = { { effectList = {
  { grantedEffect = skill, srcInstance = a, level = 23 }, { grantedEffect = good, srcInstance = b, level = 1 } } } } })
local out = {}
for _, g in ipairs(gems) do out[#out + 1] = g.name .. ":" .. tostring(g.effective_level) .. ":" .. tostring(g.inactive_reason) end
return table.concat(out, " ")""")
    assert out == "Spark:23:nil Good:nil:nil Idle:nil:cannot_apply"


def test_the_fallback_runs_the_bridge_only_in_frames_the_patch_did_not():
    source = BRIDGE.read_text(encoding="utf-8")
    frame = source[source.index("_G.Pob2McpFrame = function()"):source.index("  if not M.stopped then\n    local okPoll")]
    chunk = source[source.index("if not _G.__POB2_BRIDGE_WRAPPED"):source.index("if ConPrintf then\n  ConPrintf(\"pob2-mcp bridge")]
    out = _run_lua("""
      local ran, patched, trace = 0, true, function() end
      """ + frame + """ ran = ran + 1 end
      local main = { OnFrame = function() if patched then _G.Pob2McpFrame() end return "a", "b" end }
      """ + chunk + """
      main.OnFrame()
      local with = ran
      patched = false
      local a, b = main.OnFrame()
      return with .. "|" .. ran .. "|" .. a .. b""")
    assert out == "1|2|ab"
