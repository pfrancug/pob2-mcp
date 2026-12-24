-- pob2-mcp character import ------------------------------------------------------
-- Drives Path of Building's own Import tab (Classes/ImportTab.lua) for the open
-- build: the same login, character list and import functions its buttons call.
-- Nothing of PoB is changed; downloads stay PoB's own (pathofexile.com API with
-- PoB's OAuth token). Every step is asynchronous in PoB, so each command starts a
-- step and returns; `char_status` reports where the Import tab is.
--
-- A character can also be imported without touching the open build or its Import tab:
-- `char_download` has PoB on screen download it, `char_data` hands it over, and
-- `apply_character`, meant for the hidden PoB, imports it into an empty build of its own.
-- None of them reads, logs or returns the login.
--
-- Loaded by bridge.lua:  dofile(".../lua/character.lua")(handlers, shared). It also loads
-- planner.lua (PoB's in-game build planner files) from the same folder.
-- Commands: char_status | char_login | char_list | char_import | char_download | char_data |
--           apply_character (not char_*: those always go to PoB on screen)
------------------------------------------------------------------------------

local dkjson = require("dkjson")

return function(handlers, shared)

local function importTab()
  local bm = main and main.modes and main.modes["BUILD"]
  if not bm or not bm.importTab then error("no build is open in PoB; open or create one first") end
  return bm.importTab, bm
end

local function plain(text)
  if type(text) == "function" then
    local ok, value = pcall(text)
    text = ok and value or ""
  end
  return (tostring(text or ""):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

local function characters(tab)
  local out = {}
  for _, char in ipairs(tab.lastCharList or {}) do
    out[#out + 1] = { name = char.name, class = char.class, level = char.level, league = char.league }
  end
  table.sort(out, function(a, b) return tostring(a.name):lower() < tostring(b.name):lower() end)
  return out
end

function handlers.char_status()
  local tab = importTab()
  local mode = tab.charImportMode
  local busy = mode == "DOWNLOADCHARLIST" or mode == "IMPORTING"
  local info = {
    mode = mode,
    status = plain(tab.charImportStatus),
    logged_in = main.api and main.api.authToken ~= nil or false,
    busy = busy,
    login_pending = tab.mcpLoginStarted and not (main.api and main.api.authToken) or false,
    last_import = tab.mcpLastImport,
  }
  if mode == "SELECTCHAR" or mode == "IMPORTING" then info.characters = characters(tab) end
  return info
end

-- Opens pathofexile.com's login page in the user's browser (PoB's own button).
function handlers.char_login()
  local tab = importTab()
  if main.api and main.api.authToken then
    return { logged_in = true, message = "already logged in to the Path of Exile API" }
  end
  local button = tab.controls.authenticateButton
  if not button or type(button.onClick) ~= "function" then error("PoB's Import tab has no login button") end
  tab.mcpLoginStarted = true
  button.onClick()
  return { logged_in = false, started = true,
           message = "a pathofexile.com login page opened in the browser; the user logs in and allows Path of Building" }
end

function handlers.char_list()
  local tab = importTab()
  if not (main.api and main.api.authToken) then
    error("not logged in to the Path of Exile API; use char_login first")
  end
  if tab.charImportMode == "DOWNLOADCHARLIST" or tab.charImportMode == "IMPORTING" then
    return { started = false, message = "PoB is busy: " .. plain(tab.charImportStatus) }
  end
  tab:DownloadCharacterList()
  return { started = true }
end

-- The tick boxes beside the Import tab's two buttons.
local function setBoxes(tab, req)
  local c = tab.controls
  if req.delete_jewels ~= nil then c.charImportTreeClearJewels.state = req.delete_jewels and true or false end
  if req.delete_skills ~= nil then c.charImportItemsClearSkills.state = req.delete_skills and true or false end
  if req.delete_equipment ~= nil then c.charImportItemsClearItems.state = req.delete_equipment and true or false end
  if req.ignore_weapon_swap ~= nil then
    c.charImportItemsIgnoreWeaponSwap.state = req.ignore_weapon_swap and true or false
  end
end

-- Import one character into the OPEN build, as one of the Import tab's buttons
-- does: part = "tree" ("Passive Tree and Jewels") or "items" ("Items and
-- Skills"), with its tick boxes. Runs in the background; char_status says when
-- it has finished (last_import.done) and what PoB reported.
function handlers.char_import(req)
  local tab = importTab()
  if tab.charImportMode ~= "SELECTCHAR" then
    error("PoB's Import tab is not ready to import (" .. tostring(tab.charImportMode) .. "); load the character list first")
  end
  local part = req.part
  if part ~= "tree" and part ~= "items" then error("part must be \"tree\" or \"items\"") end
  local want = tostring(req.name or ""):lower()
  local select = tab.controls.charSelect
  if tab.BuildCharacterList then tab:BuildCharacterList(nil) end  -- every league
  local index
  for i, entry in ipairs(select.list) do
    if entry.char and tostring(entry.char.name):lower() == want then index = i break end
  end
  if not index then error("no character called '" .. tostring(req.name) .. "' on this account") end
  select.selIndex = index

  setBoxes(tab, req)

  local record = { name = select.list[index].char.name, part = part, done = false, at = os.time() }
  tab.mcpLastImport = record
  -- the functions PoB's two import buttons call (the tree button only adds a
  -- confirmation popup in front of DownloadPassiveTree)
  tab:DownloadCharacter(function(charData)
    if part == "tree" then tab:ImportPassiveTreeAndJewels(charData) else tab:ImportItemsAndSkills(charData) end
    record.done = true
  end)
  return { started = true, character = record.name, part = part }
end

-- The character char_download asked for: PoB's download runs on `tab`, a stand-in.
local download

-- Download one character with PoB's own function and login, for char_data to hand over. PoB
-- writes its progress, and which character was chosen, into the tab it is called on: that is a
-- stand-in here, so neither the Import tab nor the open build changes.
function handlers.char_download(req)
  local tab = importTab()
  if not (main.api and main.api.authToken) then
    error("not logged in to the Path of Exile API; use char_login first", 0)
  end
  local name = tostring(req.name or "")
  -- PoB puts the name into the address it downloads
  if name == "" or name:find("[%c%s/\\?#%%&]") then error("'" .. name .. "' is not a character name", 0) end
  for _, char in ipairs(tab.lastCharList or {}) do
    if tostring(char.name):lower() == name:lower() then name = char.name break end
  end
  local standIn = setmetatable({
    lastLeague = tab.lastLeague or "",  -- else PoB looks it up in the list of leagues, which may not be loaded
    controls = setmetatable({ charSelect = { selIndex = 1, list = { { char = { name = name } } } } },
                            { __index = tab.controls }),
  }, { __index = tab })
  local mine = { tab = standIn, name = name }
  download = mine
  tab.DownloadCharacter(standIn, function(charData)
    mine.done, mine.data = true, charData
  end)
  return { started = true, character = name }
end

-- Where char_download is: `busy`, then the character as JSON in `data` (once), or in `status`
-- why PoB could not download it.
function handlers.char_data()
  local mine = download
  if not mine then error("no character was downloaded; use char_download first", 0) end
  local mode, status = mine.tab.charImportMode, plain(mine.tab.charImportStatus)
  if mode == "IMPORTING" and not mine.done then return { busy = true, logged_in = true, status = status } end
  download = nil
  local logged_in = main.api and main.api.authToken ~= nil or false
  if mode == "AUTHENTICATION" then  -- PoB dropped a login that ran out: its Import tab must offer a new one
    local ok, tab = pcall(importTab)
    if ok then tab.charImportMode, tab.charImportStatus = mode, mine.tab.charImportStatus end
  end
  if mine.done and type(mine.data) ~= "table" then status = "the game's API sent no character" end
  return { busy = false, logged_in = logged_in, status = status, character = mine.name,
           data = type(mine.data) == "table" and dkjson.encode(mine.data) or nil }
end

-- Import a downloaded character (`data`) into a new, empty build that is not shown, with the
-- functions PoB's two import buttons call, and return that build's XML. `tree` and `items` say
-- which of the two; the tick boxes are char_import's.
function handlers.apply_character(req)
  local char = type(req.data) == "string" and dkjson.decode(req.data)
  if type(char) ~= "table" or type(char.name) ~= "string" then error("data is not a character", 0) end
  local visible, popups = shared.buildMode(), #main.popups
  local bm = shared.hidden("pob2-mcp-check")
  local tab = bm.importTab
  setBoxes(tab, req)
  -- what PoB remembers when a character is picked in its lists: the same one is selected next time
  tab.lastRealm = tab.controls.accountRealm:GetSelValueByKey("id")
  tab.lastLeague = char.league
  tab.lastCharacterHash = common.sha1(char.name)

  local imported, messages, xml = {}, {}, nil
  local function import(part, run)
    run(tab, char)
    imported[#imported + 1] = { part = part, pob_says = plain(tab.charImportStatus) }
    if bm.buildFlag then  -- PoB does this in its next frame (buildMode:OnFrame)
      wipeGlobalCache()
      bm.buildFlag = false
      bm.calcsTab:BuildOutput()
    end
  end
  local ok, err = pcall(function()
    if req.tree then import("tree", tab.ImportPassiveTreeAndJewels) end
    if req.items then import("items", tab.ImportItemsAndSkills) end
    xml = bm:SaveDB("pob2-mcp-check")
  end)
  while #main.popups > popups do  -- such as the names of gems PoB does not know
    local lines = {}
    for _, control in ipairs(table.remove(main.popups, 1).controls or {}) do
      if type(control.label) == "string" then lines[#lines + 1] = plain(control.label) end
    end
    messages[#messages + 1] = table.concat(lines, "\n")
  end
  shared.restore(visible)
  if not ok then error("PoB could not import this character: " .. tostring(err):gsub("^.-:%d+: ", ""), 0) end
  if type(xml) ~= "string" then error("PoB could not write the build", 0) end
  return { xml = xml, imported = imported, messages = messages[1] and messages or nil,
           character = { name = char.name, class = char.class, level = char.level, league = char.league } }
end

local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or ""
dofile(here .. "planner.lua")(handlers, shared)

end
