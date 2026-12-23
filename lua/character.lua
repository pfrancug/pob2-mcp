-- pob2-mcp character import ------------------------------------------------------
-- Drives Path of Building's own Import tab (Classes/ImportTab.lua) for the open
-- build: the same login, character list and import functions its buttons call.
-- Nothing of PoB is changed; downloads stay PoB's own (pathofexile.com API with
-- PoB's OAuth token). Every step is asynchronous in PoB, so each command starts a
-- step and returns; `char_status` reports where the Import tab is.
--
-- Loaded by bridge.lua:  dofile(".../lua/character.lua")(handlers, shared). It also loads
-- planner.lua (PoB's in-game build planner files) from the same folder.
-- Commands: char_status | char_login | char_list | char_import
------------------------------------------------------------------------------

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

  local c = tab.controls
  if req.delete_jewels ~= nil then c.charImportTreeClearJewels.state = req.delete_jewels and true or false end
  if req.delete_skills ~= nil then c.charImportItemsClearSkills.state = req.delete_skills and true or false end
  if req.delete_equipment ~= nil then c.charImportItemsClearItems.state = req.delete_equipment and true or false end
  if req.ignore_weapon_swap ~= nil then c.charImportItemsIgnoreWeaponSwap.state = req.ignore_weapon_swap and true or false end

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

local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or ""
dofile(here .. "planner.lua")(handlers, shared)

end
