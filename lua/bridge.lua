-- pob2-mcp bridge ---------------------------------------------------------------
-- Runs INSIDE the Path of Building (PoE2) Lua state and serves a line-delimited
-- JSON protocol on 127.0.0.1:49571 so external tools can read, edit and save the
-- build that is open right now.
--
-- Protocol (one JSON object per line, both directions):
--   -> {"id":1,"cmd":"read"}
--   <- {"id":1,"ok":true,"xml":"<PathOfBuilding2 ...>"}
--
-- Commands: ping | info | read | write | save | eval | calc | wi_open | wi_eval | wi_tree |
--           wi_apply | wi_check | wi_groups | wi_export | wi_close | reload | enable |
--           disable | quit | lib_list | lib_open | lib_new | lib_save_as |
--           lib_move | lib_delete | lib_new_folder | lib_delete_folder |
--           look_* / code_* (lua/lookup.lua) | char_* (lua/character.lua) |
--           wi_links | wi_level | wi_gem_groups | lvl_check | party_export (lua/plan.lua) |
--           skill_options | skill_monster (lua/skills.lua)
--
-- Loaded by the hook `pob2-mcp inject` adds to Modules/Main.lua:
--   pcall(dofile, "C:/.../lua/bridge.lua")
-- Removing the hook (`pob2-mcp detach`) uninstalls the bridge completely (this
-- file is inert until something loads it). On load the bridge writes
-- <repo>/.state/bridge-status.txt so an external tool can confirm it is running.
--
-- Any command may carry `expect` (a build name or path): it is refused unless that build
-- is the open one. `write` may carry the `open_id` that `read` / `info` gave: it is refused
-- when another build was opened since. Commands that open a build answer once it is open.
--
-- Switched off (`disable`), the bridge stays loaded but answers only ping, info,
-- enable and disable; everything else is refused until `enable`.
------------------------------------------------------------------------------

local M = {
  host = "127.0.0.1",
  port = 49571,
  version = "1.46",
  clients = {},
  enabled = true,
  projectDir = "",
  luaDir = "",
  jobs = {},          -- frame-sliced commands in progress (see M:runJobs)
  jobHandlers = {},   -- commands that run as such jobs
  sliceMs = 10,       -- ms of job work per frame before PoB draws its frame
  needKey = true,     -- a connection must show the key first (headless.lua has no connections)
}

-- The key: a random text in a file of the user's own folder, written by the Python side
-- (live.py). Any program or web page can reach the port, but only the user's own programs
-- can read the file. Read again for each connection; without the file nobody gets in.
do
  local home = os.getenv("USERPROFILE") or os.getenv("HOME")
  M.keyFile = home and (home:gsub("\\", "/") .. "/.pob2-mcp/bridge-key") or nil
end

local function showsKey(key)
  if type(key) ~= "string" or #key < 32 or not M.keyFile then return false end
  local file = io.open(M.keyFile, "r")
  if not file then return false end
  local wanted = (file:read("*a") or ""):match("^%s*(%w+)%s*$")
  file:close()
  return wanted == key
end

-- Status and log files go to <repo>/.state/, found from this file's own path
-- (<repo>/lua/bridge.lua), so the repo can live anywhere. `pob2-mcp inject`
-- creates the folder; without it the bridge just writes no status file.
do
  local info = debug and debug.getinfo and debug.getinfo(1, "S")
  local src = info and type(info.source) == "string" and info.source or ""
  local dir = src:sub(1, 1) == "@" and src:sub(2):gsub("\\", "/"):match("^(.*/)") or nil
  if dir then
    M.luaDir = dir
    M.projectDir = dir:gsub("lua/$", "") .. ".state/"
  end
end

-- Seconds of CPU an `eval` chunk may burn before the debug hook aborts it.
EVAL_CPU_LIMIT = 5

-- The same Lua state runs PoB's Modules, which are loaded with a package path
-- rooted at the install dir; socket/dkjson live in lua/. Extend the path
-- defensively so `require` works regardless of how this chunk was loaded.
local installRoot = (GetRuntimePath and GetRuntimePath()) or ""
if installRoot ~= "" and not installRoot:match("[/\\]$") then
  installRoot = installRoot .. "/"
end
package.path = package.path .. ";" .. installRoot .. "lua/?.lua;" .. installRoot .. "?.lua"
package.cpath = package.cpath .. ";" .. installRoot .. "?.dll;" .. installRoot .. "socket/?.dll"

local function try_require(...)
  local failures = {}
  for _, name in ipairs({ ... }) do
    local ok, mod = pcall(require, name)
    if ok and mod then return mod, name end
    failures[#failures + 1] = name .. ": " .. tostring(mod):sub(1, 80)
  end
  return nil, table.concat(failures, " | ")
end

local socket, socketName = try_require("socket", "socket.core", "lua.socket")
local json, jsonName = try_require("dkjson", "lua.dkjson")

local function writeStatus(lines)
  if M.projectDir == "" then return end  -- never write into PoB's own folder
  local fh = io.open(M.projectDir .. "bridge-status.txt", "w")
  if not fh then return end
  fh:write(table.concat(lines, "\n"), "\n")
  fh:close()
end

local statusLines = {
  "bridge_version=" .. M.version,
  "load_time=" .. tostring(GetTime and math.floor(GetTime()) or "?"),
  "socket=" .. tostring(socketName),
  "json=" .. tostring(jsonName),
  "install_root=" .. installRoot,
  "lua=" .. tostring(_VERSION),
}

if not (socket and json) then
  statusLines[#statusLines + 1] = "state=FAILED_MISSING_MODULES"
  writeStatus(statusLines)
  if ConPrintf then
    ConPrintf("pob2-mcp bridge: missing modules (socket=%s json=%s)",
      tostring(socketName), tostring(jsonName))
  end
  return false
end

local server = socket.tcp4 and socket.tcp4() or socket.bind(M.host, M.port)
if not server then
  statusLines[#statusLines + 1] = "state=FAILED_NO_TCP4"
  writeStatus(statusLines)
  return false
end

local okBind = server:setoption("reuseaddr", true)
okBind = server:bind(M.host, M.port)
if not okBind then
  server:close()
  statusLines[#statusLines + 1] = "state=FAILED_BIND " .. M.host .. ":" .. M.port
  writeStatus(statusLines)
  if ConPrintf then ConPrintf("pob2-mcp bridge: cannot bind %s:%d", M.host, M.port) end
  return false
end

server:listen(8)
server:settimeout(0)
M.server = server

statusLines[#statusLines + 1] = "state=LISTENING"
statusLines[#statusLines + 1] = "endpoint=" .. M.host .. ":" .. M.port
writeStatus(statusLines)

local function trace(msg)
  if M.projectDir == "" then return end
  local fh = io.open(M.projectDir .. "bridge.log", "a")
  if not fh then return end
  fh:write(os.date("%Y-%m-%d %H:%M:%S"), " ", tostring(msg), "\n")
  fh:close()
end

-- Writes are queued and flushed non-blocking: a slow or vanished reader must never
-- stall the frame hook (that is what froze the bridge while PoB kept rendering).
local function queueLine(client, tbl)
  local encoded
  local ok, result = pcall(json.encode, tbl)
  if ok and type(result) == "string" then
    encoded = result
  else
    -- Never let an unencodable value take the client (and the frame hook) down.
    encoded = json.encode({ id = tbl and tbl.id, ok = false,
      error = "bridge could not encode reply: " .. tostring(result) })
  end
  if not encoded then return false end
  client.out = (client.out or "") .. encoded .. "\n"
  return true
end

local function flushClient(client)
  if not client.out or #client.out == 0 then return true end
  client.sock:settimeout(0)
  local okSend, index, err, partial = pcall(client.sock.send, client.sock, client.out)
  if not okSend then return false end
  local sent = 0
  -- LuaSocket returns (index, err, partial) where partial is a *number* (bytes
  -- already sent) on timeout. `#partial` on that raised a Lua error, which used
  -- to abort the whole poll loop and left the bridge deaf.
  if type(index) == "number" then
    sent = index
  elseif type(partial) == "number" then
    sent = partial
  elseif type(partial) == "string" then
    sent = #partial
  end
  if sent > 0 then
    client.out = client.out:sub(sent + 1)
  elseif err and err ~= "timeout" then
    return false
  end
  return true
end

local function sendLine(client, tbl)
  queueLine(client, tbl)
  if not flushClient(client) then
    pcall(function() client.sock:close() end)
    return false
  end
  return true
end

local function replyOk(client, id, data)
  local out = { id = id, ok = true }
  if type(data) == "table" then
    -- "id" and "ok" belong to the protocol; a result field with either name
    -- would break request matching, so it is kept under "result_<name>".
    for key, value in pairs(data) do
      if key == "id" or key == "ok" then out["result_" .. key] = value else out[key] = value end
    end
  elseif data ~= nil then
    out.value = data
  end
  sendLine(client, out)
end

local function replyErr(client, id, err)
  sendLine(client, { id = id, ok = false, error = tostring(err) })
end

local function buildMode()
  return main and main.modes and main.modes["BUILD"] or nil
end

local function fileInfo(path)
  if not path then return nil end
  local fh = io.open(path, "rb")
  if not fh then return { exists = false } end
  local size = fh:seek("end")
  fh:close()
  return { exists = true, size = size, mtime = tostring((os.time())) }
end

-- Recalculate the build on screen from its own data: a hidden build shared PoB's global
-- calculation cache and window title.
-- PoB counts gems and gem groups in one global table, which its warnings read; a hidden
-- build overwrites it, so it is counted again for whichever build is calculated next.
local function countGems(bm)
  local tab = bm and bm.skillsTab
  if tab and tab.UpdateGlobalGemCountAssignments then pcall(tab.UpdateGlobalGemCountAssignments, tab) end
end

local function restoreVisible(visible)
  if wipeGlobalCache then pcall(wipeGlobalCache) end
  if visible then
    countGems(visible)
    visible.buildFlag = true
    if visible.spec and visible.spec.SetWindowTitleWithBuildClass then
      pcall(function() visible.spec:SetWindowTitleWithBuildClass() end)
    end
  end
end

-- The error PoB is showing (launch:ShowErrMsg), without colour codes and key hints.
local function promptText()
  local text = tostring(launch.promptMsg or ""):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", "")
  text = text:gsub("^%s*Error:%s*", ""):gsub("%s*stack traceback:.*$", ""):gsub("%s*\n[^\n]*\n?Press Enter.*$", "")
  return text
end

-- Load a hidden build object from XML. When PoB cannot load a build it closes "the build"
-- (main:SetMode("LIST")), shows an error or asks to convert it; for a hidden build that
-- would close the build on screen, so all three are taken back and returned as an error.
local function hiddenBuild(name, xml)
  local bm = LoadModule("Modules/Build")
  if type(bm) ~= "table" or not bm.Init then error("could not create a build object", 0) end
  local newMode, newModeArgs, prompt, popups = main.newMode, main.newModeArgs, launch.promptMsg, #main.popups
  launch.promptMsg = nil
  local ok, err = pcall(bm.Init, bm, false, name, xml)
  main.newMode, main.newModeArgs = newMode, newModeArgs
  while #main.popups > popups do table.remove(main.popups, 1) end
  if launch.promptMsg then ok, err = false, promptText() end
  launch.promptMsg = prompt
  if ok and not (bm.calcsTab and bm.calcsTab.mainOutput) then
    ok, err = false, "it produced no output (the file may be damaged or need converting)"
  end
  if not ok then
    restoreVisible(buildMode())
    error("PoB could not load this build: " .. tostring(err), 0)
  end
  return bm
end

-- PoB should never show one of our hidden copies, but it did once: an edit or save would
-- then go to a copy that is no build of the user's.
local HIDDEN_NAMES = {}
for _, prefix in ipairs({ "pob2-mcp-", "poblink-" }) do
  for _, kind in ipairs({ "calc", "whatif", "check", "level", "party", "explain", "banners" }) do HIDDEN_NAMES[prefix .. kind] = true end
end

local function hiddenCopyOpen()
  local bm = buildMode()
  if not bm then return false end
  for _, sess in pairs(M.sessions or {}) do
    if sess.bm == bm then return true end
  end
  return not bm.dbFileName and HIDDEN_NAMES[bm.buildName or ""] or false
end

local HIDDEN_WARNING = "PoB is showing one of pob2-mcp's hidden copies, not a build of yours; "
  .. "open your build again (open_build)"

-- A number that changes whenever PoB opens a build, also the same one again:
-- buildMode:Init makes a new xmlSectionList each time.
local function openId()
  local bm = buildMode()
  local list = bm and bm.xmlSectionList
  if list ~= M.openList then
    M.openList = list
    M.openSerial = (M.openSerial or 0) + 1
  end
  return M.openSerial or 0
end

local function describe()
  local bm = buildMode()
  if not bm then
    return { open = false, reason = "no BUILD mode" }
  end
  if main.mode ~= "BUILD" then
    return { open = false, reason = "PoB shows its build list" }
  end
  if not bm.targetVersion then
    return { open = false, reason = "PoB asks to convert " .. tostring(bm.buildName) .. " first; answer it in PoB" }
  end
  local level = tonumber(bm.characterLevel)
  local className = bm.spec and bm.spec.curClassName or nil
  local ascend = bm.spec and bm.spec.curAscendClassName or nil
  if not className and bm.spec and bm.spec.curClassId and data and data.classes then
    local entry = data.classes[bm.spec.curClassId]
    if type(entry) == "table" then className = entry.name end
  end
  if not ascend and bm.spec and bm.spec.curAscendClassId and data and data.classes then
    local entry = data.classes[bm.spec.curAscendClassId]
    if type(entry) == "table" then ascend = entry.name end
  end
  local sections = 0
  if type(bm.xmlSectionList) == "table" then
    for _ in pairs(bm.xmlSectionList) do sections = sections + 1 end
  end
  return {
    open = true,
    file = bm.dbFileName or nil,
    name = bm.buildName,
    level = level,
    class = className,
    ascendancy = ascend,
    dirty = (bm.unsaved or bm.modFlag) and true or false,
    sections = sections,
    fileInfo = fileInfo(bm.dbFileName),
    open_id = openId(),
    hidden_copy = hiddenCopyOpen() or nil,
    warning = hiddenCopyOpen() and HIDDEN_WARNING or nil,
  }
end

local function requireOpen()
  local info = describe()
  if not info.open then error("no build is open in PoB: " .. tostring(info.reason), 0) end
  return info
end

-- `expect`: the open build's name, its path in PoB's build folder, or its full path; case
-- and ".xml" do not matter.
local function checkExpected(want)
  local function norm(text)
    text = tostring(text or ""):gsub("\\", "/"):gsub("%.[xX][mM][lL]$", ""):gsub("^/+", "")
    return text:lower()
  end
  local info = requireOpen()
  local wanted, file, root = norm(want), norm(info.file), norm(main.buildPath)
  if wanted == norm(info.name) or (info.file and wanted == file) then return end
  if info.file and root ~= "" and file:sub(1, #root) == root and wanted == norm(file:sub(#root + 1)) then return end
  error(string.format('the open build is "%s", not "%s"; open that one first (open_build). Nothing was changed',
    tostring(info.name), tostring(want)), 0)
end

-- Read: compose exactly the XML PoB itself would write, from live state.
local function readXml()
  requireOpen()
  local bm = buildMode()
  local text = bm:SaveDB(bm.dbFileName)
  if type(text) ~= "string" or #text < 32 then
    error("PoB returned no XML for the current build")
  end
  return text
end

-- Open a build and wait until PoB has done it. PoB switches builds at its next frame
-- (main:SetMode only queues it), so this runs in a job, which waits between frames.
-- Returns true, or false and PoB's reason when the build did not open.
local function switchBuild(file, name, xml)
  for id, sess in pairs(M.sessions) do
    if sess.bm == buildMode() then M.sessions[id] = nil end
  end
  -- PoB shows one error at a time and drops the next: take an old one away while it opens
  local before, prompt = openId(), launch.promptMsg
  launch.promptMsg = nil
  main:SetMode("BUILD", file, name, xml)
  while main.newMode do coroutine.yield() end
  local failed = launch.promptMsg ~= nil
  launch.promptMsg = launch.promptMsg or prompt
  local bm = buildMode()
  if main.mode == "BUILD" and not bm.targetVersion then return false, describe().reason end
  if failed then
    -- PoB stopped half-way: never leave a mix of two builds open
    local why = promptText()
    if main.mode == "BUILD" then
      main:SetMode("LIST")
      while main.newMode do coroutine.yield() end
    end
    return false, why
  end
  if main.mode ~= "BUILD" then return false, "PoB went back to its build list" end
  if openId() == before or (bm.dbFileName or false) ~= (file or false) then
    return false, "another build was opened meanwhile"
  end
  return true
end

local function openBuild(file, name, xml)
  local ok, why = switchBuild(file, name, xml)
  if not ok then error('PoB did not open "' .. tostring(name) .. '": ' .. tostring(why), 0) end
  local info = describe()
  return { opened = true, name = info.name, file = info.file, level = info.level, class = info.class,
           ascendancy = info.ascendancy, open_id = info.open_id }
end

-- Write: swap the open build for this XML through PoB's own loader, so items,
-- tree, skills and config are all re-parsed and recalculated. If PoB cannot load it,
-- the build is put back as it was.
function M.jobHandlers.write(req)
  local xmlText = req.xml
  requireOpen()
  local bm = buildMode()
  if type(xmlText) ~= "string" or #xmlText < 32 then error("xml parameter missing") end
  if not xmlText:find("PathOfBuilding2", 1, true) then
    error("not a Path of Building 2 build document")
  end
  local fileName = bm.dbFileName
  local buildName = bm.buildName or "Unnamed build"
  if not fileName then
    error("build has no file name in PoB; open or save it once first")
  end
  local previous = readXml()
  local ok, why = switchBuild(fileName, buildName, xmlText)
  if not ok then
    local restored = switchBuild(fileName, buildName, previous)
    error("PoB could not load the changed build: " .. tostring(why)
      .. (restored and "; the build was put back as it was" or "; PoB could not put the build back either"), 0)
  end
  return { applied = true, file = fileName, name = buildName, open_id = openId() }
end

local function saveToDisk()
  requireOpen()
  local bm = buildMode()
  if not bm.dbFileName then error("build has never been saved; use Save As in PoB") end
  bm:SaveDBFile()
  local info = fileInfo(bm.dbFileName)
  return { saved = bm.dbFileName, size = info and info.size or 0 }
end

local function evalLua(code)
  if type(code) ~= "string" then error("code parameter missing") end
  local chunk, compileErr = loadstring(code, "=pob2-mcp")
  if not chunk then
    -- Convenience: allow a bare expression ("1 + 1", "main.modes['BUILD'].level")
    chunk, compileErr = loadstring("return " .. code, "=pob2-mcp")
  end
  if not chunk then error(compileErr or "could not compile Lua") end

  -- A runaway eval used to hang PoB's only Lua thread for good: the frame hook
  -- stopped, the bridge went deaf, and the process had to be restarted. PoB is
  -- Lua 5.1, so a debug hook can abort a chunk after a CPU-time budget.
  local budget = tonumber(EVAL_CPU_LIMIT) or 5
  local started = os.clock()
  if debug and debug.sethook then
    debug.sethook(function()
      if os.clock() - started > budget then
        error(string.format("eval aborted: exceeded %gs of CPU time", budget), 0)
      end
    end, "", 20000)
  end
  local ran, result = pcall(chunk)
  if debug and debug.sethook then debug.sethook() end
  if not ran then error(result) end
  local kind = type(result)
  if kind == "nil" or kind == "string" or kind == "number" or kind == "boolean" or kind == "table" then
    return result
  end
  return tostring(result)
end

local handlers = {}

function handlers.ping(req)
  return {
    app = tostring(APP_NAME or "Path of Building"),
    bridge = M.version,
    lua = _VERSION,
    socket = socketName,
    json = jsonName,
    frames = M.frameCount or 0,
    enabled = M.enabled,
    suppressed_false_updates = M.suppressedUpdates or 0,
    lookups = M.lookups or false,
    lookup_error = M.lookupError,
    clients = #M.clients,
    last_cmd = M.lastCmd,
    last_cmd_at = M.lastCmdAt and os.date("%Y-%m-%d %H:%M:%S", M.lastCmdAt) or nil,
    last_poll = M.lastPoll and os.date("%Y-%m-%d %H:%M:%S", M.lastPoll) or "never",
    pid_file = M.projectDir .. "bridge-status.txt",
  }
end

function handlers.info()
  return describe()
end

function handlers.read()
  local xml = readXml()
  local bm = buildMode()
  return { xml = xml, bytes = #xml, file = bm.dbFileName or nil, name = bm.buildName, open_id = openId() }
end

function handlers.save()
  return saveToDisk()
end

function handlers.eval(req)
  return { result = evalLua(req.code) }
end

-- calc: let PoB itself calculate a build that is NOT the one on screen.
-- A fresh, hidden build object is created from Modules/Build (the same module
-- PoB uses for its own build mode), initialised from the XML, read, and thrown
-- away. The build the user has open is never touched, and nothing is written
-- to disk. PoB's own code is used as-is: nothing in PoB is patched.
-- PoB keeps some stats one level down in its output: each weapon's own numbers, and the
-- main skill's minion. They are named "MainHand.AverageHit", "Minion.TotalDPS" here.
local NESTED_OUTPUT = { "MainHand", "OffHand", "Minion" }

-- One stat of a PoB output table, by its plain or dotted name; nil when PoB has no number.
-- Infinity ("no limit") stays: it is sent as null. MinionDPS is the minion's CombinedDPS.
local function statOf(out, key)
  local v = out[key]
  if v == nil and key == "MinionDPS" then key = "Minion.CombinedDPS" end
  if v == nil then
    local part, name = key:match("^(%a+)%.(.+)$")
    if part and type(out[part]) == "table" then v = out[part][name] end
  end
  if type(v) == "number" and v == v then return v end
end

local function numericTable(t)
  local out = {}
  if type(t) ~= "table" then return out end
  for k, v in pairs(t) do
    if type(k) == "string" and type(v) == "number" and v == v then out[k] = v end
  end
  for _, part in ipairs(NESTED_OUTPUT) do
    if type(t[part]) == "table" then
      for k, v in pairs(t[part]) do
        if type(k) == "string" and type(v) == "number" and v == v then out[part .. "." .. k] = v end
      end
    end
  end
  out.MinionDPS = statOf(t, "MinionDPS")
  return out
end

local function flagNames(t)
  local out = {}
  if type(t) ~= "table" then return out end
  for k, v in pairs(t) do
    if v then
      if type(k) == "string" then
        out[#out + 1] = k
      elseif type(k) == "number" and SkillType then
        for name, id in pairs(SkillType) do
          if id == k then out[#out + 1] = name break end
        end
      end
    end
  end
  table.sort(out)
  return out
end

local GROUP_KEYS = {
  "TotalDPS", "CombinedDPS", "FullDPS", "TotalDotDPS", "AverageHit", "AverageDamage",
  "Speed", "HitChance", "CritChance", "CritMultiplier", "AreaOfEffectRadius",
  "AreaOfEffectRadiusMetres", "ProjectileCount", "ChainMax", "PierceCount",
  "PierceCount", "ChainMax", "ForkCountMax", "SplitCount", "FreezeBuildupAvg", "ShockChance",
  "SpiritUnreserved", "ManaUnreserved", "ManaLeechGainRate", "LifePerSecondCost", "LifeRegenRecovery",
  "LifeLeechGainRate", "ManaCost", "ManaPerSecondCost", "LifeCost", "Cooldown", "Duration",
  "MainHand.AverageHit", "MainHand.Speed", "MainHand.CritChance", "MainHand.Accuracy",
  "OffHand.AverageHit", "OffHand.Speed", "OffHand.CritChance", "OffHand.Accuracy", "MinionDPS",
  "ActiveMineLimit",
}

-- A socket group's gems with the level PoB calculates each with, and why one does nothing.
local function groupGems(group)
  -- A support is active when it sits in the effect list of one of the group's
  -- active skills (CalcActiveSkill.lua). One left out while another gem of the
  -- same family or effect is in is superseded (CalcSetup.lua); otherwise it
  -- cannot apply to any active skill of the group.
  local applied, appliedFamily, appliedEffect, levels = {}, {}, {}, {}
  for _, activeSkill in ipairs(group.displaySkillList or {}) do
    for _, effect in ipairs(activeSkill.effectList or {}) do
      -- Only count the gem as an applied support when the effect IS the
      -- support: some supports also grant a skill of their own (Dismember
      -- grants Flesh Chunks), which must not mark the support as applied.
      local ge = effect.grantedEffect
      if effect.srcInstance and tonumber(effect.level) then levels[effect.srcInstance] = effect.level end
      if ge and ge.support then
        if effect.srcInstance then applied[effect.srcInstance] = true end
        appliedEffect[ge] = true
        if effect.gemData and effect.gemData.gemFamily then appliedFamily[effect.gemData.gemFamily] = true end
      end
    end
  end
  local gems = {}
  local superseded = {}
  for _, gem in ipairs(group.gemList or {}) do
    local granted = gem.gemData and gem.gemData.grantedEffect or gem.grantedEffect
    local family = gem.gemData and gem.gemData.gemFamily
    local reason = nil
    if not granted then
      reason = "unsupported"
    elseif gem.enabled == false then
      reason = "disabled"
    elseif group.enabled == false then
      reason = "group_disabled"
    elseif granted.support and not applied[gem] then
      if (family and appliedFamily[family]) or appliedEffect[granted] then
        reason = "superseded"
      elseif group.displaySkillList and #group.displaySkillList > 0 then
        reason = "cannot_apply"
      end
    end
    if reason == "superseded" then superseded[#superseded + 1] = gem.nameSpec end
    gems[#gems + 1] = {
      name = gem.nameSpec,
      level = gem.level,
      quality = gem.quality,
      enabled = gem.enabled ~= false,
      support = granted and granted.support or false,
      family = gem.gemData and gem.gemData.gemFamily or nil,
      inactive_reason = reason,
      -- with everything that raises or lowers it; only when that is not the gem's own level
      effective_level = levels[gem] ~= tonumber(gem.level) and levels[gem] or nil,
    }
  end
  return gems, superseded
end

-- fields: stats to report for the group next to GROUP_KEYS
local function describeGroup(bm, index, group, fields)
  local env = bm.calcsTab.mainEnv
  local player = env and env.player
  local skill = player and player.mainSkill
  local out = player and player.output or {}
  local values = {}
  for _, k in ipairs(GROUP_KEYS) do values[k] = statOf(out, k) end
  for _, k in ipairs(fields or {}) do values[k] = statOf(out, tostring(k)) end
  local gems, superseded = groupGems(group)
  local minion = env and env.minion
  return {
    index = index,
    label = group.label,
    enabled = group.enabled ~= false,
    includeInFullDPS = group.includeInFullDPS and true or false,
    skill = skill and skill.activeEffect and skill.activeEffect.grantedEffect
      and skill.activeEffect.grantedEffect.name or nil,
    skillTypes = skill and flagNames(skill.skillTypes) or {},
    skillFlags = skill and flagNames(skill.skillFlags) or {},
    disabled_reason = skill and skill.disableReason or nil,
    superseded_supports = superseded,
    gems = gems,
    notes = M.shared.details and M.shared.details.skillNotes(env) or nil,
    output = values,
    minion = minion and minion.minionData and minion.minionData.name or nil,
    minion_output = minion and minion.output and numericTable(minion.output) or nil,
  }
end

function handlers.calc(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local visible = buildMode()
  local started = os.clock()
  local bm = hiddenBuild("pob2-mcp-calc", req.xml)
  local result = {
    output = numericTable(bm.calcsTab.mainOutput),
    main_group = bm.mainSocketGroup,
    level = bm.characterLevel,
    class = bm.spec and bm.spec.curClassName or nil,
    ascendancy = bm.spec and bm.spec.curAscendClassName or nil,
    tree_version = bm.spec and bm.spec.treeVersion or nil,
    groups = {},
  }
  -- req.flags: also what PoB flags about the build (lua/checks.lua), from a calculation
  -- made with this build's own gem counts
  if req.flags and M.shared.flags then
    countGems(bm)
    bm.calcsTab:BuildOutput()
    result.flags = M.shared.flags(bm)
    result.flags.idle_gems = M.shared.idleSupports(bm)
    result.flags.skills_off = M.shared.skillsOff(bm)
  end
  if bm.spec and bm.spec.CountAllocNodes then
    local used, ascUsed = bm.spec:CountAllocNodes()
    result.points_used = used
    result.ascendancy_points_used = ascUsed
  end
  -- what reserves Spirit and the parts of Full DPS, read before the groups are recalculated
  if req.groups ~= false and M.shared.details then
    result.spirit = M.shared.details.spirit(bm)
    result.full_dps_skills = M.shared.details.fullDps(bm)
  end
  if req.groups ~= false and bm.skillsTab and bm.skillsTab.socketGroupList then
    local main = bm.mainSocketGroup
    for i, group in ipairs(bm.skillsTab.socketGroupList) do
      bm.mainSocketGroup = i
      local okRun = pcall(function() bm.calcsTab:BuildOutput() end)
      if okRun then
        result.groups[#result.groups + 1] = describeGroup(bm, i, group, req.fields)
      else
        result.groups[#result.groups + 1] = { index = i, label = group.label, error = "PoB failed to calculate this group" }
      end
    end
    bm.mainSocketGroup = main
  end
  result.seconds = os.clock() - started
  -- The hidden build shared PoB's global calculation cache; clear it so the
  -- build on screen recalculates from its own data, and put its title back.
  restoreVisible(visible)
  return result
end

-- What-if sessions: load a build once (hidden, like calc), then try many changes
-- with PoB's own fast calculator (Modules/Calcs.lua getMiscCalculator, the one
-- behind PoB's node-power view and gem sorting). A trial changes nothing;
-- wi_apply makes changes permanent in the session; wi_export returns the XML.
M.sessions = M.sessions or {}
M.sessionSeq = M.sessionSeq or 0
local WI_FIELDS = {
  "TotalDPS", "CombinedDPS", "FullDPS", "TotalDotDPS", "AverageDamage", "AverageHit", "Speed",
  "HitChance", "CritChance", "AreaOfEffectRadiusMetres", "ProjectileCount",
  "TotalEHP", "Life", "EnergyShield", "Mana", "Spirit", "Evasion", "Armour",
  "FireResist", "ColdResist", "LightningResist", "ChaosResist",
  "Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt",
  "ManaCost", "ManaPerSecondCost", "ManaRegenRecovery", "EffectiveMovementSpeedMod",
  "PhysicalMaximumHitTaken",
  "SpiritUnreserved", "ManaUnreserved", "ManaLeechGainRate",
  "LifePerSecondCost", "LifeRegenRecovery", "LifeLeechGainRate",
  "PierceCount", "ChainMax", "ForkCountMax", "SplitCount", "FreezeBuildupAvg", "ShockChance",
}

local function pickFields(out, fields)
  local res = {}
  for _, key in ipairs(fields or WI_FIELDS) do
    res[key] = out and statOf(out, key)
  end
  res.MinionDPS = out and statOf(out, "MinionDPS")
  return res
end

local function wiGroups(bm)
  local out = {}
  for i, group in ipairs(bm.skillsTab.socketGroupList or {}) do
    local gems = {}
    for k, g in ipairs(group.gemList or {}) do
      gems[k] = { id = g.gemId or "", name = g.nameSpec or (g.gemData and g.gemData.name) or "",
                  support = g.gemData and g.gemData.grantedEffect and g.gemData.grantedEffect.support or false,
                  families = g.gemData and g.gemData.grantedEffect and g.gemData.grantedEffect.gemFamily or nil,
                  enabled = g.enabled ~= false }
    end
    out[i] = { index = i, label = group.label or "", enabled = group.enabled ~= false, gems = gems }
  end
  return out
end

local function wiSession(req)
  local sess = M.sessions[req.session]
  if not sess then error("unknown what-if session " .. tostring(req.session) .. " (it may have expired)") end
  if sess.busy then error("what-if session " .. tostring(req.session) .. " is still working on a batch", 0) end
  sess.used = os.clock()
  return sess
end

local function wiCalculator(sess)
  sess.calcFunc, sess.base = sess.bm.calcsTab.calcs.getMiscCalculator(sess.bm)
  sess.attrCache = nil
end

-- PoB's full calculation (CalcsTab:BuildOutput) takes charms off when more are worn than
-- the charm limit allows (PoB 0.27+, ItemsTab:ReconcileCharmSlots), and they stay off. A
-- what-if change can lower the limit for a while (a belt or a passive that gives charm
-- slots is tried out, then put back), so the charms PoB took off are remembered and worn
-- again before each full calculation: PoB takes them off again only while the limit is
-- still too low. A change that sets or empties a charm slot itself forgets that slot.
local function wiFullCalc(bm)
  local items = bm.itemsTab
  local parked = bm.pob2mcpParkedCharms or {}
  bm.pob2mcpParkedCharms = parked
  local set = items and items.activeItemSet
  for name, id in pairs(parked) do
    local slot = items.slots[name]
    if slot and slot.selItemId == 0 and items.items[id] then
      slot:SetSelItemId(id)
      slot.active = true
      if set and set[name] then set[name].active = true end
      if slot.controls and slot.controls.activate then slot.controls.activate.state = true end
    end
  end
  local before = {}
  for i = 1, 6 do
    local slot = items and items.slots["Charm " .. i]
    if slot then before[slot.slotName] = slot.selItemId end
  end
  countGems(bm)
  bm.calcsTab:BuildOutput()
  for name, id in pairs(before) do
    local now = items.slots[name].selItemId
    if id ~= 0 and now == 0 then parked[name] = id elseif now ~= 0 then parked[name] = nil end
  end
end

local function wiForgetCharm(bm, slotName)
  if bm.pob2mcpParkedCharms and slotName then bm.pob2mcpParkedCharms[slotName] = nil end
end

-- A freshly loaded build can settle on its second calculation (PoB's own first pass
-- may run before skill parts, conditions or minion data exist). The session's
-- baseline is the second pass; `gap` lists every number the first pass had
-- different, as { field = { first, second } }, so noise is reported, never hidden.
local function wiSettle(sess)
  local first = sess.base
  wiFullCalc(sess.bm)
  wiCalculator(sess)
  local gap
  for k, v in pairs(sess.base) do
    local a = first[k]
    if type(v) == "number" and type(a) == "number" and math.abs(v - a) > 1e-9 * math.max(1, math.abs(v)) then
      gap = gap or {}
      gap[k] = { a, v }
    end
  end
  sess.baselineGap = gap
end

-- Gems are found by the id PoB saves in a build (gameId), which for most supports is
-- not the key of data.gems; an index by gameId is built on first use.
local gemsByGameId
local function wiGemData(gemId)
  local gem = data.gems[gemId]
  if not gem then
    if not gemsByGameId then
      gemsByGameId = {}
      for _, g in pairs(data.gems) do
        if g.gameId and not gemsByGameId[g.gameId] then gemsByGameId[g.gameId] = g end
      end
    end
    gem = gemsByGameId[gemId]
  end
  if not gem then error("PoB has no gem " .. tostring(gemId)) end
  return gem
end

-- Highest gem level the character can use: PoB's "match character level" rule
-- (levelRequirement <= character level), never above the gem's natural maximum
-- or above `cap` (the level of the gem being replaced, which the player owns).
local function wiGemLevel(bm, gemData, cap)
  local ge = gemData.grantedEffect
  local maxL = gemData.naturalMaxLevel or 1
  if not (ge and ge.levels and ge.levels[maxL]) then maxL = ge and ge.levels and #ge.levels or 1 end
  if cap and cap >= 1 then maxL = math.min(maxL, cap) end
  local cl = tonumber(bm.characterLevel) or 1
  for l = maxL, 1, -1 do
    local lv = ge and ge.levels and ge.levels[l]
    if lv and (lv.levelRequirement or 0) <= cl then return l end
  end
  return 1
end

-- Passive points as PoB's own top bar counts them (Build.lua EstimatePlayerProgress):
-- normal points used / available at level 100 (quest points included), the points the
-- character has at its level (normal_level_max), weapon-set points.
local function wiPoints(bm)
  local used, ascUsed, _, _, w1, w2, w3 = bm.spec:CountAllocNodes()
  local ws = { w1 or 0, w2 or 0, w3 or 0 }
  local count = math.max(bm.itemsTab:GetWeaponSetCount(), ws[3] > 0 and 3 or 2)
  local most = math.max(ws[1], ws[2], ws[3])
  local shared = -most
  for set = 1, count do shared = shared + ws[set] end
  local out = bm.calcsTab.mainOutput or {}
  local maxSets = bm.maxWeaponSets or 0
  local extra = out.ExtraPoints or 0
  local normalMax = 99 + maxSets + extra
  -- PoB's top bar compares against level 100; the points the character has now are
  -- one per level after the first plus every quest point (PoB assumes all of them).
  local acts = bm.acts or {}
  local quest = (acts[bm.maxActs or #acts] or {}).questPoints or maxSets
  local level = math.max(1, math.min(100, tonumber(bm.characterLevel) or 100))
  local levelMax = math.min(normalMax, level - 1 + quest + extra)
  return { normal_used = used - shared, normal_max = normalMax, normal_level_max = levelMax,
           quest_points = quest,
           weapon_set_count = count, weapon_set_used = { ws[1], ws[2], ws[3] }, weapon_set_max = maxSets + (out.PassivePointsToWeaponSetPoints or 0),
           ascendancy_used = ascUsed, ascendancy_max = 8 }
end

-- Put a gem into socket group g, slot k (in place). gemId false or "" takes the gem out,
-- true keeps the gem that is there and changes only its level and quality. Without
-- `quality` a gem keeps the quality the slot has. Returns an undo function.
local function wiSetGem(bm, g, k, gemId, level, quality)
  local group = bm.skillsTab.socketGroupList[g]
  if not group then error("no socket group " .. tostring(g)) end
  local list = group.gemList
  local old = list[k] and copyTable(list[k], true) or nil
  if gemId == false or gemId == "" then
    table.remove(list, k)
    return function() if old then table.insert(list, k, old) end end
  end
  if gemId == true then
    local inst = list[k]
    if not (inst and inst.gemData) then
      error("socket group " .. tostring(g) .. " has no gem in slot " .. tostring(k), 0)
    end
    if tonumber(level) then inst.level = wiGemLevel(bm, inst.gemData, tonumber(level)) end
    if tonumber(quality) then inst.quality = tonumber(quality) end
    return function() list[k] = old end
  end
  local gemData = wiGemData(gemId)
  if not list[k] then
    list[k] = { level = gemData.naturalMaxLevel or 1, quality = 0, count = 1, enabled = true,
      enableGlobal1 = true, enableGlobal2 = true }
  end
  local inst = list[k]
  -- PoB reprocesses a group by data.gems key (gemData.id), not by the saved gameId
  inst.gemId, inst.gemData, inst.nameSpec = gemData.id or gemId, gemData, gemData.name
  inst.skillId = gemData.grantedEffectId
  local cap = nil
  if old and old.gemData and old.gemData.grantedEffect and not old.gemData.grantedEffect.support
      and gemData.grantedEffect and not gemData.grantedEffect.support then
    cap = tonumber(old.level)
  end
  -- an explicit level (e.g. lowered to meet an attribute requirement) is used as the cap
  if tonumber(level) then cap = tonumber(level) end
  inst.level = wiGemLevel(bm, gemData, cap)
  if tonumber(quality) then inst.quality = tonumber(quality) end
  inst.displayEffect = nil
  return function()
    if old then list[k] = old else list[k] = nil end
  end
end

-- Append a new socket group made of the given gem ids. Returns an undo function.
local function wiAddGroup(bm, gemIds)
  local list = bm.skillsTab.socketGroupList
  for _, gemId in ipairs(gemIds) do wiGemData(gemId) end  -- an unknown gem is refused before anything changes
  local group = { label = "", enabled = true, includeInFullDPS = false, gemList = {} }
  table.insert(list, group)
  for k, gemId in ipairs(gemIds) do wiSetGem(bm, #list, k, gemId) end
  bm.skillsTab:ProcessSocketGroup(group)
  return function()
    for i = #list, 1, -1 do if list[i] == group then table.remove(list, i) break end end
  end
end

-- PoB reads some Spirit costs back from the gems themselves: Blasphemy's from the curses its
-- gem supported (`supportEffect`), a spectre's or companion's only once the gem has a
-- `displayEffect`. Only PoB's full calculation writes those, so its fast calculator charged
-- a trial's gems by the build as it was. This has PoB link the changed groups' gems anew
-- (initEnv, the first step of any calculation) and notes its links on the gems, as the full
-- calculation does. Returns an undo function, or nil when no gem there needs it.
local function wiLinkGems(bm, groups, override)
  local before, needed = {}, false
  for _, group in ipairs(groups) do
    for _, gem in ipairs(group.gemList) do
      before[gem] = { support = gem.supportEffect, display = gem.displayEffect }
      local gemData = gem.gemData
      if gemData and not (gemData.grantedEffect and gemData.grantedEffect.support) then
        local name = tostring(gem.nameSpec)
        if name:match("^Spectre:") or name:match("^Companion:") then needed = true end
        for _, effect in ipairs(gemData.additionalGrantedEffects or {}) do
          if effect.support then needed = true end
        end
      end
    end
  end
  if not needed then return nil end
  for gem in pairs(before) do gem.supportEffect, gem.displayEffect = nil, nil end
  local function putBack()
    for gem, was in pairs(before) do gem.supportEffect, gem.displayEffect = was.support, was.display end
  end
  local ok, env = pcall(bm.calcsTab.calcs.initEnv, bm, "CALCULATOR", override)
  if not ok then putBack() error(env, 0) end
  for _, skill in ipairs(env.player.activeSkillList) do
    local gem = skill.activeEffect.srcInstance
    if gem and before[gem] then gem.displayEffect = skill.activeEffect end
    for _, support in ipairs(skill.supportList or {}) do
      if support.srcInstance and before[support.srcInstance] then support.srcInstance.supportEffect = support end
    end
  end
  return putBack
end

-- An unallocated Attribute node carries no stats until a choice is made, so PoB's
-- fast calculator counted it as nothing. Allocating it in PoB picks the last chosen
-- attribute, or Strength (PassiveSpec:AllocNode); build the same chosen node here,
-- the way PassiveSpec:SwitchAttributeNode does, without touching the spec.
local function wiAttrNode(sess, spec, node, attr)
  local idx = spec.attributeIndex or 1
  if type(attr) == "string" then
    local found = spec:GetAttributeIndexForNodeId(node.id, attr)
    if found and found > 0 then idx = found end
  end
  sess.attrCache = sess.attrCache or {}
  local key = node.id .. ":" .. idx
  local cached = sess.attrCache[key]
  if cached then return cached end
  local base = spec.tree.nodes[node.id]
  local copy = copyTableSafe(base, true, true)
  local option = copy.options and copy.options[idx]
  if not option then return node end
  spec:ReplaceNode(copy, option)
  spec.tree:ProcessStats(copy)
  sess.attrCache[key] = copy
  return copy
end

-- attrs: optional { [nodeId] = "Strength"|"Dexterity"|"Intelligence" } for added Attribute nodes
-- Can PoB put this passive into a weapon set? Its AllocNode keeps ascendancy passives
-- (other than weapon-set-only ones), keystones and jewel sockets in the main tree.
local function wiWeaponSetEligible(node)
  if node.isOnlyWeaponSet then return true end  -- free Master at Arms passives
  return not ((node.ascendancyName and not node.isOnlyWeaponSet) or node.type == "Keystone"
    or node.type == "Socket" or node.containJewelSocket or node.type == "ClassStart"
    or node.type == "AscendClassStart" or node.isFreeAllocate)
end

-- alloc_mode of a trial or change: one weapon set (1-3) for every added passive, or
-- { [nodeId] = set } when they go to different places. 0 is the main tree.
local function wiModeOf(modes, id)
  if type(modes) == "table" then return tonumber(modes[tostring(id)] or modes[id]) or 0 end
  return tonumber(modes) or 0
end

local function wiNodeSet(spec, ids, sess, attrs)
  local set, n = {}, 0
  for _, id in ipairs(ids or {}) do
    local node = spec.nodes[tonumber(id)]
    if not node then error("PoB's tree has no node " .. tostring(id)) end
    if sess and node.isAttribute and not node.alloc then
      node = wiAttrNode(sess, spec, node, attrs and (attrs[tostring(node.id)] or attrs[node.id]))
    end
    set[node] = true; n = n + 1
  end
  return n > 0 and set or nil
end

-- Passives a deallocate trial takes away: the asked nodes and every node that would
-- lose its connection to the tree, as PassiveSpec:DeallocNode removes them (each
-- node's `depends`, PoB's list of nodes only connected through it). A node reachable
-- only through more than one asked node, and a weapon-set passive whose path a passive
-- of the main tree carries (PoB drops it, but `depends` does not list it), is found with
-- PoB's own path search (PassiveSpec:FindStartFromNode) while the taken nodes are
-- briefly marked unallocated. A node that is not allocated is refused.
-- Returns the node set (nil if empty) and the orphaned nodes { {id, name} }.
local function wiRemoveSet(spec, ids)
  local set, asked, nAsked = {}, {}, 0
  for _, id in ipairs(ids or {}) do
    local node = spec.nodes[tonumber(id)]
    if not node then error("PoB's tree has no node " .. tostring(id), 0) end
    if not node.alloc then
      error("node " .. tostring(id) .. " (" .. tostring(node.dn) .. ") is not allocated, so it cannot be removed", 0)
    end
    if not asked[node] then asked[node] = true; nAsked = nAsked + 1 end
    for _, dep in ipairs(node.depends or {}) do set[dep] = true end
    set[node] = true
  end
  local weaponSets = false
  for _, node in pairs(spec.allocNodes) do
    if (node.allocMode or 0) > 0 then weaponSets = true break end
  end
  if nAsked > 1 or (nAsked > 0 and weaponSets) then
    local function reaches(node)
      local visited = {}
      local found = spec:FindStartFromNode(node, visited, nil, node.allocMode)
      for _, v in ipairs(visited) do v.visited = false end
      return found
    end
    local function isStart(node) return node.type == "ClassStart" or node.type == "AscendClassStart" end
    -- nodes PoB keeps without a path (none expected) are never called orphaned
    local candidates = {}
    for _, node in pairs(spec.allocNodes) do
      if not set[node] and not isStart(node) and reaches(node) then candidates[#candidates + 1] = node end
    end
    local flipped = {}
    for node in pairs(set) do
      if node.alloc then node.alloc = false; flipped[#flipped + 1] = node end
    end
    local ok, err = pcall(function()
      for _, node in ipairs(candidates) do
        if not reaches(node) then set[node] = true end
      end
    end)
    for _, node in ipairs(flipped) do node.alloc = true end
    if not ok then error(err, 0) end
  end
  local orphaned = {}
  for node in pairs(set) do
    if not asked[node] then orphaned[#orphaned + 1] = { id = node.id, name = node.dn } end
  end
  table.sort(orphaned, function(a, b) return a.id < b.id end)
  return next(set) and set or nil, orphaned
end

-- The item slot a remove_item change empties: an equipment or jewel slot with an item.
local function wiItemSlot(bm, slotName)
  local slot = bm.itemsTab.slots[tostring(slotName)]
  if not slot or (bm.itemsTab.runeSlots and bm.itemsTab.runeSlots[tostring(slotName)]) then
    error("PoB has no item slot called '" .. tostring(slotName) .. "'", 0)
  end
  if not bm.itemsTab.items[slot.selItemId] then error("there is no item in " .. tostring(slotName) .. " to remove", 0) end
  return slot
end

-- PoB's own node-power cache key (CalcsTab.lua powerCacheKey): nodes with the same
-- key give the same result, so a single-node trial is calculated once per key.
local function wiNodeKey(bm, node)
  local key = (node.modKey or "") .. "|" .. node.type .. (node.isAttribute and "|attribute" or "")
    .. (node.ascendancyName and "|" .. node.ascendancyName or "") .. "|" .. (node.allocMode or 0)
  local env = bm.calcsTab.mainEnv
  for index, rad in ipairs(env and env.radiusJewelList or {}) do
    if rad.nodes[node.id] then key = key .. "|" .. index end
  end
  return key
end

-- Custom modifier lines (the Configuration tab's "Custom Modifiers"), parsed by PoB's
-- own modLib.parseMod. A line PoB cannot read is refused, never skipped silently.
local function wiParseMods(lines)
  local list = {}
  for _, line in ipairs(lines or {}) do
    local text = tostring(line):match("^%s*(.-)%s*$")
    local mods, extra = modLib.parseMod(text)
    if not mods or extra then error("PoB does not understand the modifier '" .. text .. "'", 0) end
    for _, mod in ipairs(mods) do
      if mod then list[#list + 1] = modLib.setSource(copyTable(mod), "Custom:pob2-mcp") end
    end
  end
  return list
end

-- Add custom modifier lines to build `bm` on top of its own Configuration tab, the way
-- ConfigTab:BuildModList adds custom modifiers. Returns an undo function.
local function wiAddMods(bm, lines)
  local mods = wiParseMods(lines)
  bm.configTab:BuildModList()
  for _, mod in ipairs(mods) do bm.configTab.modList:AddMod(mod) end
  return function() bm.configTab:BuildModList() end
end

-- Set Configuration options of build `bm` ({ var = value }). Returns an undo function.
local function wiSetConfig(bm, config)
  local tab, before = bm.configTab, {}
  for var, value in pairs(config) do
    before[var] = { value = tab.input[var] }
    tab.input[var] = value
  end
  tab:BuildModList()
  return function()
    for var, was in pairs(before) do tab.input[var] = was.value end
    tab:BuildModList()
  end
end

-- Cached skill data of PoB's calculator mode (the job's own copy while a job runs):
-- cleared around a trial that changes modifiers, so no result built with other
-- modifiers is reused.
local function wiClearCalculatorCache()
  local store = GlobalCache and GlobalCache.cachedData
  if store then store.CALCULATOR = {} end
end

local function wiItem(text)
  local item = new("Item"):Item(text)
  if not item or not item.base then error("PoB could not read this item text") end
  return item
end

-- The item in `slotName` anointed with `nodeRef` (id or name) in enchant slot `index`,
-- built the way PoB's ItemsTab:anointItem does: copy, replace that enchant line with
-- "Allocates <node>", re-parse. The original item is not touched.
local function wiAnointItem(bm, slotName, nodeRef, index)
  local slot = bm.itemsTab.slots[slotName or "Amulet"]
  if not slot then error("PoB has no item slot called '" .. tostring(slotName) .. "'", 0) end
  local current = bm.itemsTab.items[slot.selItemId]
  if not current then error("there is no item in " .. tostring(slotName) .. " to anoint", 0) end
  if not (current.canBeAnointed or (current.base and current.base.type == "Amulet")) then
    error(tostring(current.name) .. " cannot be anointed", 0)
  end
  local nodes = bm.spec.tree.nodes
  local node = nodes[tonumber(nodeRef) or -1]
  if not node then
    local want = tostring(nodeRef):lower()
    for _, n in pairs(nodes) do
      if type(n) == "table" and n.type == "Notable" and tostring(n.dn):lower() == want then node = n break end
    end
  end
  if not node then error("PoB's tree has no notable " .. tostring(nodeRef), 0) end
  local item = new("Item"):Item(current:BuildRaw())
  item.id = current.id
  index = math.max(1, tonumber(index) or 1)
  if #item.enchantModLines >= index then table.remove(item.enchantModLines, index) end
  table.insert(item.enchantModLines, math.min(index, #item.enchantModLines + 1),
               { enchant = true, line = "Allocates " .. node.dn })
  item:BuildAndParseRaw()
  return item
end

function handlers.wi_open(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local visible = buildMode()
  local bm = hiddenBuild("pob2-mcp-whatif", req.xml)
  restoreVisible(visible)
  -- keep at most 4 sessions; drop the least recently used
  local count, oldestId, oldestT = 0, nil, math.huge
  for id, sess in pairs(M.sessions) do
    count = count + 1
    if sess.used < oldestT then oldestId, oldestT = id, sess.used end
  end
  if count >= 4 and oldestId then M.sessions[oldestId] = nil end
  M.sessionSeq = M.sessionSeq + 1
  local id = "wi" .. M.sessionSeq
  local sess = { bm = bm, used = os.clock() }
  -- Optional configuration for the measurement (e.g. a regular monster instead
  -- of PoB's default pinnacle boss). The originals are put back on export.
  if type(req.config) == "table" and bm.configTab then
    sess.origConfig = {}
    for k, v in pairs(req.config) do
      sess.origConfig[k] = bm.configTab.input[k] == nil and false or bm.configTab.input[k]
      bm.configTab.input[k] = v
    end
    bm.configTab:BuildModList()
    wiFullCalc(bm)
  end
  wiCalculator(sess)
  wiSettle(sess)
  local flags = M.shared.flags and M.shared.flags(bm) or nil
  M.sessions[id] = sess
  restoreVisible(visible)
  local used, ascUsed = bm.spec:CountAllocNodes()
  return { session = id, base = pickFields(sess.base, req.fields), baseline_gap = sess.baselineGap, points_used = used, points = wiPoints(bm),
           flags = flags, ascendancy_points_used = ascUsed, groups = wiGroups(bm), main_group = bm.mainSocketGroup,
           trial_keys = { "config", "gem_quality" } }  -- what trials take since bridge 1.34
end

-- full_dps: true to also have PoB add up its Full DPS for each trial (slower: it calculates
--           every skill marked for it); otherwise FullDPS is missing from the results
-- trials: list of { add = {ids}, remove = {ids}, attributes = {[id] = name},
--                   gems = {{group, slot, id, level, quality}} (see wiSetGem), item = {slot, text},
--                   remove_item = slot, anoint = {slot, node, index}, config = { [var] = value },
--                   mods = {"custom modifier line", ...} }
-- req.dedupe: single-node trials with the same PoB node key are calculated once.
-- req.offset: how many trials of the same batch earlier requests carried; with
-- req.dedupe_keep the session remembers node keys across those requests, so
-- `same_as` (1-based) counts across the whole batch.
-- Runs as a frame-sliced job (M.jobHandlers): PoB keeps drawing between trials.
local function wiEvalRun(req, job)
  local sess = wiSession(req)
  sess.busy = job and true or nil
  if job then
    job.session = req.session
    job.done = function() sess.busy = nil end
  end
  local bm, results = sess.bm, {}
  local started = os.clock()
  local offset = tonumber(req.offset) or 0
  if not (req.dedupe_keep and sess.dedupe) then sess.dedupe = {} end
  local seen = sess.dedupe
  for i, trial in ipairs(req.trials or {}) do
    local dedupeKey
    if req.dedupe and type(trial.add) == "table" and #trial.add == 1 and not trial.remove
       and not trial.item and not trial.anoint and not trial.gems and not trial.groups and not trial.attributes
       and not trial.mods and not trial.remove_item and not trial.config then
      local node = bm.spec.nodes[tonumber(trial.add[1])]
      if node and not node.alloc then dedupeKey = wiNodeKey(bm, node) .. "|ws" .. wiModeOf(trial.alloc_mode, node.id) end
    end
    local orphaned
    local undo, touched, changed = {}, {}, {}
    local settings = (type(trial.config) == "table" and next(trial.config))
      or (type(trial.mods) == "table" and #trial.mods > 0)
    local ok, out = pcall(function()
      if dedupeKey and seen[dedupeKey] then return nil end
      local override = {}
      override.addNodes = wiNodeSet(bm.spec, trial.add, sess, trial.attributes)
      if trial.remove then override.removeNodes, orphaned = wiRemoveSet(bm.spec, trial.remove) end
      if trial.remove_item then
        if trial.item or trial.anoint then error("give remove_item or item/anoint, not both", 0) end
        wiItemSlot(bm, trial.remove_item)
        override.repSlotName = tostring(trial.remove_item)
        override.repItem = nil
      elseif trial.item then
        override.repSlotName = trial.item.slot
        override.repItem = wiItem(trial.item.text)
      elseif trial.anoint then
        override.repSlotName = trial.anoint.slot or "Amulet"
        override.repItem = wiAnointItem(bm, override.repSlotName, trial.anoint.node, trial.anoint.index)
      end
      -- new groups first (they are appended), so gem changes may address them by index
      for _, ids in ipairs(trial.groups or {}) do
        undo[#undo + 1] = wiAddGroup(bm, ids)
        changed[#changed + 1] = bm.skillsTab.socketGroupList[#bm.skillsTab.socketGroupList]
        touched[0] = true
      end
      for _, g in ipairs(trial.gems or {}) do
        undo[#undo + 1] = wiSetGem(bm, g[1], g[2], g[3], g[4], g[5])
        touched[g[1]] = true
      end
      -- options and custom modifiers live in the Configuration tab's mod list, which PoB's
      -- calculator copies when it is built: a fresh calculator is needed, like for gem changes
      if settings then
        if trial.config then undo[#undo + 1] = wiSetConfig(bm, trial.config) end
        if trial.mods then undo[#undo + 1] = wiAddMods(bm, trial.mods) end
        touched[0] = true
        wiClearCalculatorCache()
      end
      -- alloc_mode 1-3: the added passives go into that weapon set, as PoB's AllocNode puts
      -- them (its calculator reads node.allocMode); put back after the calculation
      if trial.alloc_mode and override.addNodes then
        for node in pairs(override.addNodes) do
          local mode = wiModeOf(trial.alloc_mode, node.id)
          if mode > 0 and not node.alloc and wiWeaponSetEligible(node) then
            local previous = node.allocMode
            node.allocMode = mode
            undo[#undo + 1] = function() node.allocMode = previous end
          end
        end
      end
      local calcFunc = sess.calcFunc
      local okCalc, output
      if next(touched) then
        -- Gem changes reach the calculation only after PoB reprocesses the group
        -- and builds a fresh calculator (CalcSetup caches support effects per gem).
        for g in pairs(touched) do
          if g > 0 then
            local group = bm.skillsTab.socketGroupList[g]
            pcall(function() bm.skillsTab:ProcessSocketGroup(group) end)
            if not isValueInArray(changed, group) then changed[#changed + 1] = group end
          end
        end
        undo[#undo + 1] = wiLinkGems(bm, changed, next(override) and override or nil)
        okCalc, output = pcall(function()
          local cf, base = bm.calcsTab.calcs.getMiscCalculator(bm)
          if next(override) then return cf(override, req.full_dps == true) end
          return base
        end)
      else
        okCalc, output = pcall(calcFunc, next(override) and override or nil, req.full_dps == true)
      end
      if not okCalc then error(output) end
      return pickFields(output, req.fields)
    end)
    -- put the session's build back, also when the trial could not be set up completely
    for j = #undo, 1, -1 do undo[j]() end
    if settings then wiClearCalculatorCache() end
    for g in pairs(touched) do
      if g > 0 then pcall(function() bm.skillsTab:ProcessSocketGroup(bm.skillsTab.socketGroupList[g]) end) end
    end
    if ok and dedupeKey then
      local first = seen[dedupeKey]
      if first then
        results[i] = { ok = true, out = first.out, same_as = first.index }
      else
        seen[dedupeKey] = { index = offset + i, out = out }
        results[i] = { ok = true, out = out }
      end
    else
      results[i] = ok and { ok = true, out = out } or { ok = false, error = tostring(out):sub(1, 300) }
    end
    if ok and orphaned and #orphaned > 0 then results[i].orphaned = orphaned end
    -- between trials, never inside one: the session's build is back as it was
    M.yieldIfDue()
  end
  return { results = results, seconds = os.clock() - started }
end

M.jobHandlers.wi_eval = wiEvalRun
-- the same command run in one go (only if the job runner is bypassed)
function handlers.wi_eval(req)
  local visible = buildMode()
  local ok, result = pcall(wiEvalRun, req, nil)
  restoreVisible(visible)
  if not ok then error(result, 0) end
  return result
end

-- change: { add = {ids}, remove = {ids}, gems = {{group, slot, id, level, quality}}, config = { [var] = value }, item = {slot, text}, remove_item = slot,
--           anoint = {slot, node, index}, groups = {{ids}}, mods = {"modifier line", ...},
--           attributes = { [nodeId] = "Strength"|"Dexterity"|"Intelligence" } }
-- Makes the change in build `bm` for real and runs PoB's full calculation.
local function wiApplyChange(bm, change)
  local spec = bm.spec
  local removing = {}
  for _, id in ipairs(change.remove or {}) do
    local node = spec.nodes[tonumber(id)]
    if not node then error("PoB's tree has no node " .. tostring(id), 0) end
    if not node.alloc then
      error("node " .. tostring(id) .. " (" .. tostring(node.dn) .. ") is not allocated, so it cannot be removed", 0)
    end
    removing[#removing + 1] = node
  end
  -- a node an earlier removal already took away (orphaned) is skipped
  for _, node in ipairs(removing) do
    if node.alloc then spec:DeallocNode(node) end
  end
  -- alloc_mode 1-3: allocate as weapon set 1-3 passives (PoB's weapon-set points)
  local okAlloc, allocErr = pcall(function()
    for _, id in ipairs(change.add or {}) do
      local node = spec.nodes[tonumber(id)]
      if not node then error("PoB's tree has no node " .. tostring(id)) end
      spec.allocMode = wiModeOf(change.alloc_mode, node.id)
      if not node.alloc then spec:AllocNode(node) end
    end
  end)
  spec.allocMode = 0
  if not okAlloc then error(allocErr) end
  for _, ids in ipairs(change.groups or {}) do wiAddGroup(bm, ids) end
  for _, g in ipairs(change.gems or {}) do wiSetGem(bm, g[1], g[2], g[3], g[4], g[5]) end
  for id, attr in pairs(change.attributes or {}) do
    local nid = tonumber(id)
    local idx = spec:GetAttributeIndexForNodeId(nid, attr)
    if idx then spec:SwitchAttributeNode(nid, idx) end
  end
  if change.attributes then spec:BuildAllDependsAndPaths() end
  if change.remove_item then
    if change.item or change.anoint then error("give remove_item or item/anoint, not both", 0) end
    wiItemSlot(bm, change.remove_item):SetSelItemId(0)
    wiForgetCharm(bm, tostring(change.remove_item))
    bm.itemsTab:PopulateSlots()
  end
  local item, slotName
  if change.item then
    item, slotName = wiItem(change.item.text), change.item.slot
  elseif change.anoint then
    slotName = change.anoint.slot or "Amulet"
    item = wiAnointItem(bm, slotName, change.anoint.node, change.anoint.index)
    item.id = nil
  end
  if item then
    local slot = bm.itemsTab.slots[slotName]
    if not slot then error("PoB has no item slot " .. tostring(slotName)) end
    bm.itemsTab:AddItem(item, true)
    slot:SetSelItemId(item.id)
    wiForgetCharm(bm, slotName)
    bm.itemsTab:PopulateSlots()
  end
  if type(change.config) == "table" and next(change.config) then wiSetConfig(bm, change.config) end
  if type(change.mods) == "table" and #change.mods > 0 then wiAddMods(bm, change.mods) end
  if change.main_group then bm.mainSocketGroup = tonumber(change.main_group) end
  if bm.skillsTab and bm.skillsTab.socketGroupList then
    for _, group in ipairs(bm.skillsTab.socketGroupList) do pcall(function() bm.skillsTab:ProcessSocketGroup(group) end) end
  end
  wiFullCalc(bm)
end

function handlers.wi_apply(req)
  local sess = wiSession(req)
  local visible = buildMode()
  local bm = sess.bm
  local ok, err = pcall(wiApplyChange, bm, req.change or {})
  if not ok then restoreVisible(visible) error(err, 0) end
  -- an option set for good is no longer one the export puts back
  for var in pairs(sess.origConfig and req.change and req.change.config or {}) do sess.origConfig[var] = nil end
  local flags = M.shared.flags and M.shared.flags(bm) or nil
  wiCalculator(sess)
  restoreVisible(visible)
  local used, ascUsed = bm.spec:CountAllocNodes()
  return { base = pickFields(sess.base, req.fields), points_used = used, ascendancy_points_used = ascUsed,
           points = wiPoints(bm), flags = flags,
           groups = wiGroups(bm), main_group = bm.mainSocketGroup }
end

-- Verify fast-calculator answers: each change is made for real in a fresh hidden copy
-- of the session's build (loaded from its saved XML, so nothing else carries over) and
-- PoB's full calculation runs, the same one behind its sidebar. `full_base` is the full
-- calculation of the session's build itself. About 0.5 s per change.
function handlers.wi_check(req)
  local sess = wiSession(req)
  local xml = handlers.wi_export({ session = req.session }).xml
  local visible = buildMode()
  local started = os.clock()
  local results = {}
  for i, change in ipairs(req.changes or {}) do
    local ok, out = pcall(function()
      local bm = hiddenBuild("pob2-mcp-check", xml)
      if sess.origConfig and bm.configTab then
        for k in pairs(sess.origConfig) do bm.configTab.input[k] = sess.bm.configTab.input[k] end
        bm.configTab:BuildModList()
      end
      wiApplyChange(bm, change)
      return pickFields(bm.calcsTab.mainOutput, req.fields)
    end)
    results[i] = ok and { ok = true, out = out } or { ok = false, error = tostring(out):sub(1, 300) }
  end
  restoreVisible(visible)
  return { results = results, full_base = pickFields(sess.bm.calcsTab.mainOutput, req.fields),
           seconds = os.clock() - started }
end

-- Every socket group's own numbers, for each of its active gem's stat sets
-- (a herald's "Explosion", a skill's second part). Each group is made the main
-- group in turn on the hidden build, like PoB's own skill selector does.
function handlers.wi_groups(req)
  local sess = wiSession(req)
  local visible = buildMode()
  local bm = sess.bm
  local list = bm.skillsTab.socketGroupList or {}
  local main = bm.mainSocketGroup
  local out = {}
  for i, group in ipairs(list) do
    local gem = group.gemList and group.gemList[1]
    local effect = gem and gem.gemData and gem.gemData.grantedEffect
    local sets = effect and effect.statSets or {}
    local nsets = math.max(1, #sets)
    local oldSet = gem and gem.statSet
    for k = 1, nsets do
      if gem then gem.statSet = { [effect.id] = k } end
      pcall(function() bm.skillsTab:ProcessSocketGroup(group) end)
      bm.mainSocketGroup = i
      local ok = pcall(wiFullCalc, bm)
      out[#out + 1] = { group = i, statset = k, label = sets[k] and sets[k].label or "",
        skill = gem and (gem.nameSpec or (gem.gemData and gem.gemData.name)) or "",
        ok = ok, out = ok and pickFields(bm.calcsTab.mainOutput, req.fields) or nil }
    end
    if gem then gem.statSet = oldSet end
    pcall(function() bm.skillsTab:ProcessSocketGroup(group) end)
  end
  bm.mainSocketGroup = main
  pcall(wiFullCalc, bm)
  wiCalculator(sess)
  restoreVisible(visible)
  return { groups = out }
end

-- The session's own passive tree, for a tree search (optimize_tree): what it could add
-- next and what it could take out, from PoB's own path data on the session's spec
-- (PassiveSpec:BuildAllDependsAndPaths keeps node.path / pathDist current after every
-- allocation). Nothing changes.
--   req.max_cost: unallocated nodes whose path needs at most this many points
--   req.types:    node types to offer ({"Normal", "Notable", "Keystone"} by default)
--   req.nodes:    names or ids to look up whatever their distance (`wanted`)
--   req.weapon_sets: true to also offer paths into each weapon set
-- reach: { id, name, type, path = {ids, anchor first}, attr = {attribute node ids on the
--          path}, anchors = {allocated neighbours of the path's first node},
--          weapon_set = the set the path goes into (absent: the main tree) }
-- allocated: { id, name, type, weapon_set, removable } (removable: not an ascendancy or
--          class start passive, of one of `types`, and in the main tree unless
--          req.weapon_sets)
local function wiTreeNode(spec, node)
  return { id = node.id, name = node.dn or node.name, type = node.type }
end

function handlers.wi_tree(req)
  local sess = wiSession(req)
  local spec = sess.bm.spec
  local types = {}
  for _, t in ipairs(req.types or { "Normal", "Notable", "Keystone" }) do types[t] = true end
  local maxCost = tonumber(req.max_cost) or 0
  local skip = { ClassStart = true, AscendClassStart = true, OnlyImage = true }
  local reach, allocated = {}, {}
  -- The path PoB would take for this passive into the main tree (mode 0) or a weapon set.
  -- node.path is the shortest from any allocated passive; when it starts at another weapon
  -- set's passive (or a weapon set cannot take one on the way) PoB looks for another one
  -- (PassiveSpec:GetEffectiveAllocationPath). Into the main tree PoB would then move the
  -- weapon-set branch over, which costs more than the path, so a path from the main tree is
  -- asked for instead.
  local function effectivePath(node, mode)
    local path = node.path
    if not path or not node.pathDist or node.pathDist >= 1000 then return nil end
    if mode == 0 then
      local root = node.pathRoot
      if #(node.intuitiveLeapLikesAffecting or {}) == 0 and root and (root.allocMode or 0) ~= 0 then
        path = spec:GetAllocationPath(node, 0)
      end
      return path
    end
    local previous = spec.allocMode
    spec.allocMode = mode
    local ok, found = pcall(spec.GetEffectiveAllocationPath, spec, node)
    spec.allocMode = previous
    return ok and found or nil
  end
  local function pathOf(node, mode)
    local path = effectivePath(node, mode or 0)
    if not path or #path == 0 then return nil end
    local ids, attr = {}, {}
    for i = #path, 1, -1 do
      local step = path[i]
      ids[#ids + 1] = step.id
      if step.isAttribute then attr[#attr + 1] = step.id end
    end
    local anchors = {}
    for _, other in ipairs(path[#path].linked or {}) do
      if other.alloc and spec:CanPathThroughAllocMode(mode or 0, other) then anchors[#anchors + 1] = other.id end
    end
    return ids, attr, anchors
  end
  local points = wiPoints(sess.bm)
  local function offer(node, mode)
    local ids, attr, anchors = pathOf(node, mode)
    if not ids or #ids > maxCost then return end
    local entry = wiTreeNode(spec, node)
    entry.path, entry.attr, entry.anchors = ids, attr, anchors
    if mode > 0 then entry.weapon_set = mode end
    reach[#reach + 1] = entry
  end
  for id, node in pairs(spec.nodes) do
    -- quest reward passives (isFreeAllocate) cost no points and are earned in the
    -- campaign, so the tree search never offers or removes them
    if type(node) == "table" and node.id and not skip[node.type] and not node.ascendancyName
        and not node.isFreeAllocate then
      if node.alloc then
        allocated[#allocated + 1] = wiTreeNode(spec, node)
        local mode = node.allocMode or 0
        if mode > 0 then allocated[#allocated].weapon_set = mode end
        allocated[#allocated].removable = types[node.type] and (mode == 0 or req.weapon_sets == true) or false
      elseif types[node.type] and node.pathDist and node.pathDist <= maxCost then
        offer(node, 0)
        if req.weapon_sets and wiWeaponSetEligible(node) then
          for set = 1, points.weapon_set_count do offer(node, set) end
        end
      end
    end
  end
  table.sort(reach, function(a, b)
    if a.id ~= b.id then return a.id < b.id end
    return (a.weapon_set or 0) < (b.weapon_set or 0)
  end)
  table.sort(allocated, function(a, b) return a.id < b.id end)
  local wanted = {}
  for i, ref in ipairs(req.nodes or {}) do
    local matches = {}
    local byId = spec.nodes[tonumber(ref) or -1]
    local want = tostring(ref):lower()
    for _, node in pairs(spec.nodes) do
      if type(node) == "table" and node.id and not skip[node.type]
          and (node == byId or (not byId and tostring(node.dn or node.name):lower() == want)) then
        local entry = wiTreeNode(spec, node)
        entry.allocated = node.alloc and true or false
        entry.ascendancy = node.ascendancyName
        if not node.alloc then
          local ids, attr, anchors = pathOf(node)
          entry.path, entry.attr, entry.anchors = ids, attr, anchors
        end
        matches[#matches + 1] = entry
      end
    end
    table.sort(matches, function(a, b) return a.id < b.id end)
    wanted[i] = { ref = ref, nodes = matches }
  end
  return { reach = reach, allocated = allocated, wanted = wanted, points = points }
end

function handlers.wi_export(req)
  local sess = wiSession(req)
  local cfg = sess.bm.configTab
  local swapped = {}
  if sess.origConfig and cfg then
    for k, v in pairs(sess.origConfig) do
      swapped[k] = cfg.input[k]
      if v == false then cfg.input[k] = nil else cfg.input[k] = v end
    end
  end
  local okSave, xml = pcall(sess.bm.SaveDB, sess.bm, "pob2-mcp-whatif")
  for k, v in pairs(swapped) do cfg.input[k] = v end
  if not okSave or not xml then error("PoB could not write the build") end
  return { xml = xml }
end

function handlers.wi_close(req)
  for _, job in ipairs(M.jobs) do
    if job.session == req.session then job.cancelled = true end
  end
  M.sessions[req.session] = nil
  if wipeGlobalCache then pcall(wipeGlobalCache) end
  return { closed = true }
end

function M.jobHandlers.reload()
  requireOpen()
  local bm = buildMode()
  if not bm.dbFileName then error("build has no file name; use Save As once in PoB") end
  local fileName, buildName = bm.dbFileName, bm.buildName
  -- Re-initialise the mode instead of calling LoadDBFile on the live instance:
  -- LoadDBFile appends to xmlSectionList and leaves stale entries in
  -- itemsTab.items, which PoB then writes back on the next save.
  local result = openBuild(fileName, buildName)
  result.reloaded = true
  return result
end

-- Build library: list, open, create, save as, move and delete builds and folders
-- in PoB's own build folder (main.buildPath), the same way PoB's build list does.
-- Paths are relative to that folder; ".." and absolute paths are refused.

local function libPath(rel, isFolder)
  rel = tostring(rel or ""):gsub("\\", "/"):gsub("^/+", "")
  if rel:find("..", 1, true) or rel:match("^%a:") then
    error("path must stay inside PoB's build folder: " .. rel)
  end
  if isFolder and rel ~= "" and not rel:match("/$") then rel = rel .. "/" end
  return (main.buildPath or "") .. rel, rel
end

local function buildFile(rel)
  local full, clean = libPath(rel)
  if not clean:lower():match("%.xml$") then full, clean = full .. ".xml", clean .. ".xml" end
  return full, clean
end

local function exists(full)
  local fh = io.open(full, "rb")
  if fh then fh:close() return true end
  return false
end

local function openDirty()
  local bm = buildMode()
  return bm and main.mode == "BUILD" and (bm.unsaved or bm.modFlag) and true or false
end

local function guardUnsaved(req)
  if openDirty() and not req.discard and not hiddenCopyOpen() then
    error("the open build has unsaved changes; save it first, or pass discard=true to drop them")
  end
end

-- The class and level a build file records, from the <Build> line at its top
local function buildFacts(path, entry)
  local file = io.open(path, "r")
  if not file then return entry end
  local head = file:read(2000) or ""
  file:close()
  local line = head:match("<Build%s[^>]*>")
  if line then
    entry.level = tonumber(line:match('%slevel="(%d+)"'))
    local class, ascendancy = line:match('%sclassName="([^"]*)"'), line:match('%sascendClassName="([^"]*)"')
    entry.class = class ~= "" and class or nil
    entry.ascendancy = ascendancy ~= "" and ascendancy ~= "None" and ascendancy or nil
  end
  return entry
end

function handlers.lib_list(req)
  local root, start = libPath(req.folder, true)
  local out = {}
  local function scan(sub, depth)
    local handle = NewFileSearch(root .. sub .. "*.xml")
    while handle do
      local name = handle:GetFileName()
      out[#out + 1] = buildFacts(root .. sub .. name, { kind = "build", name = (name:gsub("%.xml$", "")),
        path = start .. sub .. name, modified = handle:GetFileModifiedTime() })
      if not handle:NextFile() then break end
    end
    local folders = {}
    handle = NewFileSearch(root .. sub .. "*", true)
    while handle do
      folders[#folders + 1] = handle:GetFileName()
      if not handle:NextFile() then break end
    end
    for _, name in ipairs(folders) do
      out[#out + 1] = { kind = "folder", name = name, path = start .. sub .. name .. "/" }
      if req.recursive ~= false and depth < 8 then scan(sub .. name .. "/", depth + 1) end
    end
  end
  scan("", 0)
  local bm = buildMode()
  return { root = main.buildPath, entries = out,
    open = bm and main.mode == "BUILD" and bm.dbFileName or nil }
end

function M.jobHandlers.lib_open(req)
  local full, clean = buildFile(req.path)
  if not exists(full) then error("no such build: " .. clean) end
  guardUnsaved(req)
  return openBuild(full, clean:match("([^/]+)%.[xX][mM][lL]$"))
end

function M.jobHandlers.lib_new(req)
  guardUnsaved(req)
  local name = tostring(req.name or "Unnamed build")
  local xml = type(req.xml) == "string" and req.xml ~= "" and req.xml or nil
  if xml and not xml:find("PathOfBuilding2", 1, true) then error("not a Path of Building 2 build document") end
  local result = openBuild(false, name, xml)
  result.saved = false
  return result
end

function handlers.lib_save_as(req)
  local bm = buildMode()
  if not bm or main.mode ~= "BUILD" then error("no build is open in PoB") end
  local full, clean = buildFile(req.path)
  if exists(full) and not req.overwrite and full ~= bm.dbFileName then
    error("a build already exists at " .. clean .. "; pass overwrite=true to replace it")
  end
  local folder = clean:match("^(.*/)") or ""
  if folder ~= "" then MakeDir(main.buildPath .. folder) end
  bm.dbFileName = full
  bm.buildName = clean:match("([^/]+)%.xml$")
  bm.dbFileSubPath = folder
  bm:SaveDBFile()
  if bm.spec and bm.spec.SetWindowTitleWithBuildClass then pcall(bm.spec.SetWindowTitleWithBuildClass, bm.spec) end
  return { saved = full, size = (fileInfo(full) or {}).size }
end

function handlers.lib_move(req)
  local fromFull, fromClean = buildFile(req.path)
  local toFull, toClean = buildFile(req.to)
  if not exists(fromFull) then error("no such build: " .. fromClean) end
  if exists(toFull) then error("a build already exists at " .. toClean) end
  local folder = toClean:match("^(.*/)")
  if folder then MakeDir(main.buildPath .. folder) end
  local ok, msg = os.rename(fromFull, toFull)
  if not ok then error("could not move: " .. tostring(msg)) end
  local bm = buildMode()
  if bm and bm.dbFileName == fromFull then
    bm.dbFileName = toFull
    bm.buildName = toClean:match("([^/]+)%.xml$")
    bm.dbFileSubPath = folder or ""
  end
  return { moved = fromClean, to = toClean }
end

function handlers.lib_delete(req)
  local full, clean = buildFile(req.path)
  if not exists(full) then error("no such build: " .. clean) end
  local bm = buildMode()
  local ok, msg = os.remove(full)
  if not ok then error("could not delete: " .. tostring(msg)) end
  return { deleted = clean, was_open = bm and bm.dbFileName == full or false }
end

function handlers.lib_new_folder(req)
  local full, clean = libPath(req.path, true)
  if clean == "" then error("folder path missing") end
  MakeDir(full)
  return { created = clean }
end

function handlers.lib_delete_folder(req)
  local full, clean = libPath(req.path, true)
  if clean == "" then error("refusing to delete PoB's build folder itself") end
  full = full:gsub("/$", "")
  if NewFileSearch(full .. "/*") or NewFileSearch(full .. "/*", true) then
    error("folder is not empty: " .. clean .. " (move or delete its builds first)")
  end
  local ok, msg = RemoveDir(full)
  if not ok then error("could not delete folder: " .. tostring(msg)) end
  return { deleted = clean }
end

-- On/off switch: off keeps the bridge loaded but refuses every build command.
function handlers.enable()
  M.enabled = true
  return { enabled = true }
end

function handlers.disable()
  M.enabled = false
  return { enabled = false }
end

-- More commands live next to this file: lua/lookup.lua (look_*, code_*: game
-- data and build codes), lua/character.lua (char_*: PoB's character import) and
-- lua/plan.lua (wi_links, wi_level, wi_gem_groups, lvl_check, party_export: leveling
-- plans, the gem group limit and party play), which uses the what-if helpers below;
-- lua/checks.lua says what PoB flags about a hidden build (shared.flags);
-- lua/skills.lua lists the choices PoB offers for a skill (skill_options, skill_monster);
-- lua/versions.lua compares the data files of two PoB versions (ver_diff);
-- lua/details.lua reads what reserves Spirit, Full DPS's parts and skill notes (shared.details).
M.shared = { session = wiSession, pick = pickFields, restore = restoreVisible, buildMode = buildMode,
             hidden = hiddenBuild, calculator = wiCalculator, gemLevel = wiGemLevel, fullCalc = wiFullCalc,
             points = wiPoints, groupGems = groupGems, jobs = M.jobHandlers, yieldIfDue = function() M.yieldIfDue() end }
do
  local errors = {}
  for _, name in ipairs({ "checks.lua", "lookup.lua", "character.lua", "plan.lua", "skills.lua", "versions.lua" }) do
    local loaded, add = pcall(dofile, M.luaDir .. name)
    if loaded and type(add) == "function" then
      add(handlers, M.shared)
    else
      errors[#errors + 1] = name .. ": " .. tostring(add)
    end
  end
  local loaded, details = pcall(dofile, M.luaDir .. "details.lua")
  if loaded and type(details) == "table" then
    M.shared.details = details
  else
    errors[#errors + 1] = "details.lua: " .. tostring(details)
  end
  M.lookups = #errors == 0
  M.lookupError = #errors > 0 and table.concat(errors, "; ") or nil
end

local ALWAYS_ALLOWED = { ping = true, info = true, enable = true, disable = true }

function handlers.quit()
  -- detach: stop serving but leave PoB running untouched.
  M.stopped = true
  return { stopped = true }
end

-- commands that change the open build, or save it: refused while PoB shows a hidden copy
local CHANGES_BUILD = { write = true, save = true, reload = true, lib_save_as = true, set_switch = true,
                        char_import = true }
-- commands that open a build: later requests wait until PoB has switched
local SWITCHES = { write = true, reload = true, lib_open = true, lib_new = true }

local function checkTarget(req)
  if CHANGES_BUILD[req.cmd] then
    requireOpen()
    if hiddenCopyOpen() then error(HIDDEN_WARNING .. ". Nothing was changed", 0) end
  end
  if type(req.expect) == "string" and req.expect ~= "" then checkExpected(req.expect) end
  if req.open_id and req.open_id ~= openId() then
    error("another build was opened in PoB since this one was read; nothing was changed", 0)
  end
end

local function switching()
  if main.newMode then return true end
  for _, job in ipairs(M.jobs) do
    if job.switch then return true end
  end
  return false
end

local function handleLine(client, line)
  M.lastActivity = os.clock()
  local okDecode, req = pcall(json.decode, line)
  if M.needKey and not client.trusted then
    if not (okDecode and type(req) == "table" and showsKey(req.key)) then
      trace("connection refused: it did not show the key")
      -- the first line may be a web page's; nothing after it is read
      client.closed = true
      return replyErr(client, okDecode and type(req) == "table" and req.id or nil,
        "this connection did not show the pob2-mcp key. Update pob2-mcp to the version Path of Building "
        .. "runs, then restart the app that uses it")
    end
    client.trusted = true
  end
  if not okDecode or type(req) ~= "table" then
    return replyErr(client, nil, "invalid JSON: " .. tostring(okDecode and "not an object" or req))
  end
  local id = req.id
  local handler = handlers[req.cmd or ""] or M.jobHandlers[req.cmd or ""]
  if not handler then
    return replyErr(client, id, "unknown cmd: " .. tostring(req.cmd))
  end
  if not M.enabled and not ALWAYS_ALLOWED[req.cmd] then
    return replyErr(client, id, "the pob2-mcp bridge is switched off (send enable, or use the pob2-mcp button in PoB)")
  end
  M.lastCmd = tostring(req.cmd)
  M.lastCmdAt = os.time()
  trace("cmd=" .. tostring(req.cmd))
  local okTarget, targetErr = pcall(checkTarget, req)
  if not okTarget then
    trace("refused=" .. tostring(targetErr))
    return replyErr(client, id, targetErr)
  end
  if M.jobHandlers[req.cmd] then
    -- a long command: runs as a job a few ms per frame; M:runJobs replies when it ends
    local job = { client = client, id = id, cmd = req.cmd, started = os.clock(), switch = SWITCHES[req.cmd],
                  cache = { MAIN = {}, CALCS = {}, CALCULATOR = {} } }
    local fn = M.jobHandlers[req.cmd]
    job.co = coroutine.create(function() return fn(req, job) end)
    M.jobs[#M.jobs + 1] = job
    return
  end
  local ran, result = pcall(handler, req)
  if not ran then
    trace("error=" .. tostring(result))
    return replyErr(client, id, result)
  end
  replyOk(client, id, result)
end

-- Frame-sliced jobs. PoB has one Lua thread, so a command that runs for a second
-- freezes its window for a second. A job is a coroutine that calls M.yieldIfDue()
-- between steps; each frame the jobs run until M.sliceMs have passed, then PoB
-- draws its frame. A single step longer than the slice (a gem trial that rebuilds
-- PoB's calculator) still runs whole: one step per frame.
-- While a job runs, PoB's calculation caches (GlobalCache.cachedData) are swapped
-- for the job's own, so the build on screen and the job never read each other's
-- cached skill data, and the build on screen needs no recalculation afterwards.
function M.yieldIfDue()
  if M.inJob and os.clock() >= (M.sliceDeadline or 0) then coroutine.yield() end
end

local function swapCaches(cache)
  local store = GlobalCache and GlobalCache.cachedData
  if not (store and cache) then return end
  for _, mode in ipairs({ "MAIN", "CALCS", "CALCULATOR" }) do
    store[mode], cache[mode] = cache[mode], store[mode]
  end
end

function M:runJobs()
  if #self.jobs == 0 then return end
  M.sliceDeadline = os.clock() + (tonumber(M.sliceMs) or 10) / 1000
  local finished = {}
  for _, job in ipairs(self.jobs) do
    local connected = false
    for _, client in ipairs(self.clients) do
      if client == job.client then connected = true break end
    end
    -- a build switch is finished even when its client is gone, so none stays half done
    if (not connected and not job.switch) or job.cancelled then
      job.cancelled = true
      finished[#finished + 1] = job
    else
      swapCaches(job.cache)
      M.inJob = true
      local okResume, okRun, result = pcall(coroutine.resume, job.co)
      M.inJob = false
      swapCaches(job.cache)
      job.frames = (job.frames or 0) + 1
      if not okResume or coroutine.status(job.co) == "dead" then
        if not okResume then okRun, result = false, okRun end
        if job.done then pcall(job.done) end
        if okRun then
          if type(result) == "table" then result.frames = job.frames end
          replyOk(job.client, job.id, result)
        else
          trace("error=" .. tostring(result))
          replyErr(job.client, job.id, result)
        end
        finished[#finished + 1] = job
      end
    end
  end
  for _, job in ipairs(finished) do
    if job.cancelled and job.done then pcall(job.done) end
    for i = #self.jobs, 1, -1 do
      if self.jobs[i] == job then table.remove(self.jobs, i) end
    end
  end
end

function M:poll()
  if self.stopped then
    if self.server then self.server:close(); self.server = nil end
    return
  end

  local okAccept, incoming = pcall(self.server.accept, self.server)
  if okAccept and incoming then
    pcall(function() incoming:settimeout(0) end)
    self.clients[#self.clients + 1] = { sock = incoming, buf = "" }
    trace("client connected")
  elseif not okAccept then
    trace("accept failed: " .. tostring(incoming))
  end

  self.lastPoll = os.time()
  self.frameCount = (self.frameCount or 0) + 1

  -- Iterate a snapshot and remove dead clients afterwards. Mutating self.clients
  -- inside the walk used to be able to skip or double-touch an entry; and any
  -- uncaught raise left the list poisoned, which is how the bridge went deaf
  -- while PoB kept running.
  local dead = {}
  for _, client in ipairs(self.clients) do
    local okClient, why = pcall(function()
      local okRecv, data, err, partial = pcall(client.sock.receive, client.sock, 8192)
      if not okRecv then
        error("receive raised: " .. tostring(data), 0)
      end
      local chunk = data or partial
      if chunk and #chunk > 0 then client.buf = client.buf .. chunk end
      if self.needKey and not client.trusted and #client.buf > 65536 and not client.buf:find("\n", 1, true) then
        error("too much sent without the key", 0)
      end
      -- While PoB is about to open another build, requests wait: they must not land on
      -- the build that is about to go.
      while not switching() do
        local newline = client.buf:find("\n", 1, true)
        if not newline then break end
        local line = client.buf:sub(1, newline - 1)
        client.buf = client.buf:sub(newline + 1)
        if #line > 1 then
          local okHandle, handleErr = pcall(handleLine, client, line)
          if not okHandle then
            error("handler crashed: " .. tostring(handleErr), 0)
          end
          if not flushClient(client) then error("send failed", 0) end
          if client.closed then error("peer closed", 0) end
        end
      end
      if err == "closed" then error("peer closed", 0) end
      -- drain whatever is left of this frame's replies
      if not flushClient(client) then error("send failed", 0) end
    end)
    if not okClient then
      trace("dropping client: " .. tostring(why))
      dead[#dead + 1] = client
    end
  end

  for _, client in ipairs(dead) do
    pcall(function() client.sock:close() end)
    for i = #self.clients, 1, -1 do
      if self.clients[i] == client then table.remove(self.clients, i) end
    end
  end
end

-- Ride along on PoB's frame loop through a call the installer puts *inside*
-- main:OnFrame (Modules/Main.lua). A source-level call survives PoB reloading its
-- modules, which a post-hoc wrapper does not: after a reload the wrapper was gone
-- while the socket kept listening, so the bridge went deaf.
_G.Pob2McpFrame = function()
  _G.__POB2_FRAME_CALLS = (_G.__POB2_FRAME_CALLS or 0) + 1
  if not M.stopped then
    local okPoll, pollErr = pcall(M.poll, M)
    if not okPoll then
      -- A raise here means the poll state (client list, socket) may be
      -- inconsistent. Drop every client so the next frame starts clean; the
      -- listener itself stays up, so external tools just reconnect.
      trace("poll error, resetting clients: " .. tostring(pollErr))
      for i = #M.clients, 1, -1 do
        pcall(function() M.clients[i].sock:close() end)
        M.clients[i] = nil
      end
    end
    local okJobs, jobsErr = pcall(M.runJobs, M)
    if not okJobs then
      M.inJob = false
      trace("job runner error, dropping jobs: " .. tostring(jobsErr))
      for _, job in ipairs(M.jobs) do if job.done then pcall(job.done) end end
      M.jobs = {}
    end
  end
  -- Heartbeat: proves from outside that PoB is still calling this hook. Without
  -- it, a silent bridge (PoB minimised, a modal open, the hook dropped by a PoB
  -- update) looks exactly like a slow one.
  local now = os.time()
  if now - (M.lastBeat or 0) >= 30 then
    M.lastBeat = now
    trace(string.format("heartbeat frames=%d clients=%d", M.frameCount or 0, #M.clients))
  end
  -- While nobody is talking to us and the mouse is not over PoB, pace the frames
  -- that the keep-awake below forces, so a background PoB idles at ~25 frames a
  -- second instead of rendering flat out.
  if socket and socket.sleep and #M.clients == 0
     and os.clock() - (M.lastActivity or 0) > 2 then
    local over = true
    if GetCursorPos and GetScreenSize then
      local okPos, x, y = pcall(GetCursorPos)
      local okSize, w, h = pcall(GetScreenSize)
      if okPos and okSize and x and w then over = x >= 0 and y >= 0 and x < w and y < h end
    end
    if not over then socket.sleep(0.04) end
  end
  local plugin = _G.Pob2Mcp
  if plugin then
    if plugin.InstallHook then pcall(plugin.InstallHook, _G.main) end
    -- run anything the menu queued; never from inside a handler (that would deadlock
    -- the API's own callback into this process)
    if plugin.RunPending then pcall(plugin.RunPending) end
  end
end

-- False "update available" alert. PoB's update check (UpdateCheck.lua) hashes every
-- installed file against the release manifest; our hook lines change
-- Modules/Main.lua, so every check "finds" an update that only re-downloads
-- Main.lua (and would wipe the hooks if applied). When a finished check stages
-- nothing but Modules/Main.lua and the version number does not change, it is our
-- own hook: hide the prompt. Real updates (any other file, or a new version) are
-- left alone. Nothing on disk is changed here; this wraps launch:OnSubFinished in
-- memory only.
local function readAll(path)
  local fh = io.open(path, "rb")
  if not fh then return nil end
  local text = fh:read("*a")
  fh:close()
  return text
end

local function onlyOurHook()
  local root = (GetScriptPath and GetScriptPath()) or installRoot
  root = tostring(root or ""):gsub("\\", "/"):gsub("/$", "") .. "/"
  local ops = readAll(root .. "Update/opFile.txt")
  if not ops then return false end
  local moved = 0
  for line in ops:gmatch("[^\r\n]+") do
    local target = line:match('^move ".-" "(.-)"$')
    if not target then return false end            -- a delete or anything else: real update
    if target:sub(-12) == "manifest.xml" then
      -- fine: the updater always rewrites the manifest
    elseif target:sub(-16) == "Modules/Main.lua" then
      moved = moved + 1
    else
      return false
    end
  end
  if moved ~= 1 then return false end
  local staged = readAll(root .. "Update/manifest.xml") or ""
  local stagedVersion = staged:match('<Version[^>]-number="([^"]+)"')
  return stagedVersion ~= nil and stagedVersion == tostring(launch.versionNumber)
end

if type(launch) == "table" and type(launch.OnSubFinished) == "function" and not _G.__POB2_MCP_UPDATE_WRAPPED
    and not _G.__POBLINK_UPDATE_WRAPPED then  -- the bridge under its old name already wrapped it
  _G.__POB2_MCP_UPDATE_WRAPPED = true
  local originalFinished = launch.OnSubFinished
  launch.OnSubFinished = function(self, id, ...)
    local isUpdate = self.subScripts and self.subScripts[id] and self.subScripts[id].type == "UPDATE"
    local results = { originalFinished(self, id, ...) }
    if isUpdate and (self.updateAvailable == "normal" or self.updateAvailable == "basic") then
      local okCheck, ours = pcall(onlyOurHook)
      if okCheck and ours then
        self.updateAvailable = nil
        M.suppressedUpdates = (M.suppressedUpdates or 0) + 1
        trace("update check flagged only our Main.lua hook; prompt hidden")
      end
    end
    return unpack(results)
  end
end

-- Keep PoB's frame loop running while its window is in the background.
-- PoB's runtime (SimpleGraphic ui_main.cpp, Frame) skips OnFrame entirely when the
-- window is not focused, the mouse is not over it, and no coroutine is suspended,
-- so the bridge went deaf whenever PoB sat behind the browser. PoB's own
-- Common.lua registers every coroutine.create() in coroutine._list(), and the
-- runtime keeps frames running while any of them is suspended. One suspended
-- coroutine of ours is enough; the pacing in Pob2McpFrame keeps it cheap.
if not _G.__POB2_KEEPAWAKE and coroutine and coroutine.create then
  local co = coroutine.create(function() while true do coroutine.yield() end end)
  coroutine.resume(co)
  _G.__POB2_KEEPAWAKE = co
  trace("keep-awake coroutine registered")
end

-- Fallback for a bridge started without the frame patch: wrap once. When the patch inside
-- OnFrame already ran the bridge in this frame, the wrapper does nothing: twice per frame
-- would double the time long jobs and the pacing above take from PoB.
if not _G.__POB2_BRIDGE_WRAPPED and type(main.OnFrame) == "function" then
  _G.__POB2_BRIDGE_WRAPPED = true
  local originalOnFrame = main.OnFrame
  main.OnFrame = function(...)
    local calls = _G.__POB2_FRAME_CALLS
    local results = { originalOnFrame(...) }
    if _G.__POB2_FRAME_CALLS == calls then pcall(_G.Pob2McpFrame) end
    return unpack(results)
  end
  trace("OnFrame wrapped (runs the bridge only in frames where the frame patch did not)")
end

if ConPrintf then
  ConPrintf("pob2-mcp bridge %s listening on %s:%d", M.version, M.host, M.port)
end

-- Hooks written under the project's earlier names (PoE Builder, PoB MCP, PoBLink) call
-- the old globals; keep them working until `inject` rewrites them.
_G.PoeBuilderFrame = _G.Pob2McpFrame
_G.PobMcpFrame = _G.Pob2McpFrame
_G.PobLinkFrame = _G.Pob2McpFrame
_G.Pob2McpBridge = M
_G.PobLinkBridge = M
return true
