-- pob2-mcp worker runtime ---------------------------------------------------------
-- Stands in for PoB's window program (SimpleGraphic) so that PoB's own, unchanged Lua
-- files run without a window. Loaded by src/pob2_mcp/engine_worker.py in a process of its
-- own, in the LuaJIT that ships with PoB, never inside the PoB on screen.
--
-- A worker only calculates. It reads PoB's program files and writes nothing: opening a
-- file for writing, deleting, renaming, starting programs, downloads and update checks are
-- all refused here. It does not read the user's Settings.xml (it holds sign-in data); the
-- few settings that change numbers are passed in by the caller.
--
-- A worker starts without a build. `worker_load`, a request only workers know, makes a
-- build the worker's own open one, so the requests that read the open build answer here too.
--
-- Called with { root = PoB's folder, bridge = path of bridge.lua, jewels = { {name, time} } }.
-- Returns serve(line): one bridge request in, its reply line(s) out.
------------------------------------------------------------------------------------
local cfg = ...
local root = cfg.root

arg = {}
package.path = root .. "/lua/?.lua;" .. root .. "/lua/?/init.lua;" .. root .. "/?.lua"
package.cpath = root .. "/?.dll"

-- nothing is written, deleted or started ---------------------------------------------
local realOpen, realDofile = io.open, dofile
function io.open(path, mode)
  if mode and mode:find("[wa+]") then return nil, tostring(path) .. ": a pob2-mcp worker writes no files" end
  if path == "first.run" then return nil, "first.run: No such file or directory" end
  return realOpen(path, mode)
end
local function refused() return nil, "not available in a pob2-mcp worker" end
io.popen, io.output, io.tmpfile, os.remove, os.rename, os.execute, os.tmpname = refused, refused, refused, refused, refused, refused, refused
os.exit = function() error("a pob2-mcp worker was asked to exit", 0) end

-- the program's functions ------------------------------------------------------------
local function nothing() end
for _, name in ipairs({ "RenderInit", "SetClearColor", "SetDrawLayer", "SetViewport", "SetDrawColor", "SetBlendMode",
  "DrawImage", "DrawImageQuad", "DrawImageRotated", "DrawString", "SetWindowTitle", "SetCursorPos", "ShowCursor",
  "Copy", "ConPrintf", "ConPrintTable", "ConExecute", "ConClear", "SetProfiling", "TakeScreenshot", "SetForeground",
  "SetDPIScaleOverridePercent", "SetWorkDir", "AbortSubScript", "OpenURL", "SpawnProcess", "Restart", "Exit",
  "SetCallback", "LaunchSubScript", "Paste", "MakeDir", "RemoveDir" }) do
  _G[name] = nothing
end
local mainObject
function SetMainObject(object) mainObject = object end
function GetScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 0 end
function GetCursorPos() return 0, 0 end
function IsKeyDown() return false end
function GetAsyncCount() return 0 end
function IsSubScriptRunning() return false end
function GetScriptPath() return root end
function GetRuntimePath() return root end
function GetWorkDir() return root end
function GetUserPath() return root .. "/pob2-mcp-worker-has-no-user-folder" end
function GetCloudProvider() return nil end
function GetTime() return os.clock() * 1000 end
function StripEscapes(text) return (text:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "")) end
function DrawStringWidth(height, _, text) return #StripEscapes(tostring(text)) * height / 2 end
function DrawStringCursorIndex() return 1 end
function NewImageHandle()
  return { Load = nothing, Unload = nothing, IsValid = function() return true end, IsLoading = function() return false end,
           SetLoadingPriority = nothing, ImageSize = function() return 1, 1 end }
end

function PCall(fn, ...)
  local out = { pcall(fn, ...) }
  if not out[1] then return tostring(out[2]) end
  return nil, unpack(out, 2, table.maxn(out))
end
local function chunkOf(name)
  return loadfile(name:match("%.lua$") and name or name .. ".lua")
end
function LoadModule(name, ...)
  local chunk, err = chunkOf(name)
  if not chunk then error("LoadModule() error loading '" .. name .. "': " .. tostring(err)) end
  return chunk(...)
end
function PLoadModule(name, ...)
  local chunk, err = chunkOf(name)
  if not chunk then return tostring(err) end
  return PCall(chunk, ...)
end

-- PoB looks for files while calculating only to find its timeless jewel data
function NewFileSearch(spec, folders)
  local pattern = tostring(spec):gsub("\\", "/"):match("/TimelessJewelData/([^/]+)$")
  if folders or not pattern then return nil end
  pattern = "^" .. pattern:gsub("[%-%.%+%[%]%(%)%$%^%%]", "%%%0"):gsub("%*", ".*") .. "$"
  local found, at = {}, 1
  for _, file in ipairs(cfg.jewels or {}) do
    if file[1]:match(pattern) then found[#found + 1] = file end
  end
  if #found == 0 then return nil end
  return { GetFileName = function() return found[at][1] end, GetFileModifiedTime = function() return found[at][2] end,
           GetFileSize = function() return 0 end,
           NextFile = function() at = at + 1; return found[at] ~= nil or nil end }
end

function Deflate() error("a pob2-mcp worker makes no build codes", 0) end
function Inflate(data)
  local ffi = require("ffi")
  pcall(ffi.cdef, "int uncompress(uint8_t *dest, unsigned long *destLen, const uint8_t *source, unsigned long sourceLen);")
  local zlib = ffi.load(root .. "/zlib1.dll")
  local size = math.max(65536, #data * 8)
  for _ = 1, 8 do
    local out, len = ffi.new("uint8_t[?]", size), ffi.new("unsigned long[1]", size)
    local code = zlib.uncompress(out, len, data, #data)
    if code == 0 then return ffi.string(out, len[0]) end
    if code ~= -5 then return nil end  -- anything but "the buffer is too small"
    size = size * 2
  end
end

-- requests go in and replies come out here instead of through a network port -----------
local incoming, outgoing, accepted = "", {}, false
local connection = { settimeout = nothing, close = nothing }
function connection:receive()
  local data = incoming
  incoming = ""
  return nil, "timeout", data
end
function connection:send(data)
  outgoing[#outgoing + 1] = data
  return #data
end
local listener = { setoption = function() return 1 end, bind = function() return 1 end, listen = nothing,
                   settimeout = nothing, close = nothing }
function listener:accept()
  if accepted then return nil, "timeout" end
  accepted = true
  return connection
end
package.preload["lcurl.safe"] = function() return {} end  -- no downloads
package.preload.socket = function() return { tcp4 = function() return listener end, sleep = nothing } end

-- start PoB. Its Main.lua may carry our hook lines, which load the installed bridge: skip
-- them, this worker loads the bridge it was given.
dofile = nothing
assert(loadfile("Launch.lua"))()
mainObject:OnInit()
dofile = realDofile
if launch.promptMsg then
  local why = StripEscapes(tostring(launch.promptMsg)):gsub("^%s*Error:%s*", ""):gsub("%s*\n[^\n]*\n?Press Enter.*$", "")
  error("PoB did not start: " .. why, 0)
end
if not (main and main.modes and main.modes.BUILD) then error("PoB did not start", 0) end
main.newMode = nil  -- PoB wants to open an empty build next; a worker shows none
-- the bridge hands its table of commands to each file it loads: keep it, to add ours
local handlers
function dofile(path)
  local add = realDofile(path)
  if type(add) ~= "function" then return add end
  return function(commands, ...)
    handlers = commands
    return add(commands, ...)
  end
end
realDofile(cfg.bridge)
dofile = realDofile
local bridge = _G.Pob2McpBridge
if not bridge then error("the bridge did not load", 0) end
if bridge.lookupError then error("the bridge did not load completely: " .. bridge.lookupError, 0) end
if not handlers then error("the bridge did not load its commands", 0) end
bridge.sliceMs = math.huge  -- there is no window to keep drawing
bridge.needKey = false  -- requests come from the program that started this worker, not over a port

-- the worker's own open build ---------------------------------------------------------
-- PoB's lists of unique and rare items. PoB fills them in its first frames; an item it reads
-- takes its level requirement from them. They cost about 1.6 s and 150 MB, so only a worker
-- that opens a build has them, and after the caller has set PoB's options, which they use.
local function loadItemLists()
  while main.onFrameFuncs["LoadItems"] do main.onFrameFuncs["LoadItems"]() end
end

-- PoB recalculates the open build in its next frame when buildFlag is set (buildMode:OnFrame);
-- the bridge sets it after every hidden calculation, which uses PoB's shared caches.
local function refresh()
  local bm = main.mode == "BUILD" and main.modes.BUILD
  if not (bm and bm.buildFlag) then return end
  wipeGlobalCache()
  bm.outputRevision = bm.outputRevision + 1
  bm.calcsTab:BuildOutput()
  bm:RefreshStatList()
  bm.buildFlag = false
end

local function closeBuild()
  main.mode, main.newMode, launch.promptMsg = nil, nil, nil
  main.modes.BUILD = LoadModule("Modules/Build")  -- a new object: nothing of the last build is in it
  wipeTable(main.popups)
  wipeGlobalCache()
  wipeTable(GlobalGemAssignments)
  collectgarbage()  -- without it a worker grew to 1 GB over 20 builds
end

local function workerLoad(req)
  local xml, name, file = req.xml, req.name, req.file
  closeBuild()
  if xml == nil or xml == "" then return handlers.info() end
  if type(xml) ~= "string" or not xml:find("PathOfBuilding2", 1, true) then
    error("not a Path of Building 2 build document", 0)
  end
  loadItemLists()
  name = type(name) == "string" and name ~= "" and name or "Unnamed build"
  local bm = bridge.shared.hidden(name, xml)
  if type(file) == "string" and file ~= "" then bm.dbFileName = file end
  bm.modFlag = false  -- PoB marks a build it was given as text as changed
  main.modes.BUILD, main.mode = bm, "BUILD"
  bridge.shared.restore(bm)
  local ok, err = pcall(refresh)
  if not ok then
    closeBuild()
    error("PoB could not calculate this build: " .. tostring(err), 0)
  end
  return handlers.info()
end

-- what-if and calc requests bring their own build; all others may read the open one
for name, run in pairs(handlers) do
  if not name:find("^wi_") and name ~= "calc" and name ~= "ping" then
    handlers[name] = function(req)
      refresh()
      return run(req)
    end
  end
end
handlers.worker_load = workerLoad

-- These save, or make PoB switch builds in its next frame, which a worker does not have.
for _, name in ipairs({ "write", "save", "reload", "lib_open", "lib_new", "lib_save_as", "lib_move", "lib_delete",
                        "lib_new_folder", "lib_delete_folder" }) do
  local function refuse() error("a pob2-mcp worker writes no files and opens builds only with worker_load", 0) end
  handlers[name], bridge.jobHandlers[name] = refuse, nil
end

return function(line)
  incoming, outgoing = line .. "\n", {}
  for _ = 1, 100 do
    _G.Pob2McpFrame()
    if #outgoing > 0 and #bridge.jobs == 0 then break end
  end
  return table.concat(outgoing)
end
