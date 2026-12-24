-- pob2-mcp in-game build planner files ------------------------------------------
-- PoB reads and writes the .build files of Path of Exile 2's in-game build planner
-- itself (Modules/BuildExportPoE2.lua and its Import/Export tab). This only calls
-- those functions on the open build; the file format is wholly PoB's.
--
-- Loaded by character.lua:  dofile(".../lua/planner.lua")(handlers, shared)
-- Commands: planner_list | planner_export | planner_import
------------------------------------------------------------------------------

return function(handlers, shared)

local function exporter()
  local ok, mod = pcall(require, "Modules.BuildExportPoE2")
  if not ok or type(mod) ~= "table" then error("this Path of Building version has no build planner export", 0) end
  return mod
end

local function openBuild()
  local bm = shared.buildMode()
  if not bm or main.mode ~= "BUILD" or not bm.targetVersion or not (bm.treeTab and bm.skillsTab
      and bm.itemsTab and bm.importTab) then
    error("no build is open in PoB; open or create one first", 0)
  end
  if not bm.dbFileName and tostring(bm.buildName):match("^pob2%-mcp%-") then
    error("PoB is showing one of pob2-mcp's hidden copies, not a build of yours; open your build again", 0)
  end
  return bm
end

local function given(value)
  if value == nil or value == "" then return nil end
  return value
end

local function folder(req, Export)
  local dir = given(req.folder) or Export.DefaultDir()
  if not dir:match("[/\\]$") then dir = dir .. "\\" end
  return dir
end

local function exists(path)
  local fh = io.open(path, "rb")
  if fh then fh:close() end
  return fh ~= nil
end

local function plain(text)
  return (tostring(text or ""):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

-- One set by id or name: exact, then ignoring case, then the only one containing the text.
local function pickSet(entries, which, kind)
  local id = tonumber(which)
  local text = tostring(which):lower()
  local matches = { {}, {}, {} }
  for _, entry in ipairs(entries) do
    if id and entry.id == id then return entry.id end
    local name = entry.name:lower()
    if entry.name == which then table.insert(matches[1], entry) end
    if name == text then table.insert(matches[2], entry) end
    if name:find(text, 1, true) then table.insert(matches[3], entry) end
  end
  for _, found in ipairs(matches) do
    if #found == 1 then return found[1].id end
    if #found > 1 then error("more than one " .. kind .. " matches '" .. tostring(which) .. "'; use its id", 0) end
  end
  local names = {}
  for _, entry in ipairs(entries) do names[#names + 1] = entry.id .. " " .. entry.name end
  error("no " .. kind .. " matches '" .. tostring(which) .. "'; the build has: " .. table.concat(names, ", "), 0)
end

local function treeSets(bm)
  local out = {}
  for id, spec in ipairs(bm.treeTab.specList) do out[#out + 1] = { id = id, name = spec.title or "Default" } end
  return out
end

local function orderedSets(order, sets)
  local out = {}
  for _, id in ipairs(order) do out[#out + 1] = { id = id, name = sets[id].title or "Default" } end
  return out
end

-- The sets to export: the named ones, else the active ones.
local function selection(bm, req)
  local skills, items = bm.skillsTab, bm.itemsTab
  return {
    specIndex = given(req.tree) and pickSet(treeSets(bm), req.tree, "passive tree") or bm.treeTab.activeSpec,
    skillSetId = given(req.skills) and pickSet(orderedSets(skills.skillSetOrderList, skills.skillSets),
                                               req.skills, "skill set") or skills.activeSkillSetId,
    itemSetId = given(req.items) and pickSet(orderedSets(items.itemSetOrderList, items.itemSets),
                                             req.items, "item set") or items.activeItemSetId,
  }
end

-- What a passive tree has that a .build file has no place for: the jewels in its sockets and
-- the options taken on pick-one passives (quest rewards). PoB's import leaves both empty.
local function treeExtras(bm, spec)
  local jewels, choices = {}, {}
  for id, itemId in pairs(spec and spec.jewels or {}) do
    local item = bm.itemsTab.items[itemId]
    if item and spec.allocNodes[id] then jewels[#jewels + 1] = item.name end
  end
  for id, override in pairs(spec and spec.hashOverrides or {}) do
    if override.variantEffectId and spec.allocNodes[id] then choices[#choices + 1] = { id = id, name = override.dn } end
  end
  table.sort(jewels)
  table.sort(choices, function(a, b) return a.id < b.id end)
  return jewels, choices
end

local function names(choices)
  local out = {}
  for _, choice in ipairs(choices) do out[#out + 1] = choice.name end
  return out
end

local function notInFile(bm, spec)
  local jewels, choices = treeExtras(bm, spec)
  if #jewels == 0 and #choices == 0 then return nil end
  return { tree_jewels = #jewels > 0 and jewels or nil, pick_one_choices = #choices > 0 and names(choices) or nil }
end

-- The file says which attribute an Attribute passive gives only as a note ("Allocate
-- Intelligence"). PoB's import looks that word up in lower case, finds nothing and takes
-- Strength, so set the noted attribute afterwards with PoB's own functions.
local function setAttributes(spec, passives)
  local ids, count = spec.tree.nodeIdByStringId or {}, 0
  for _, passive in ipairs(passives) do
    local id = type(passive) == "table" and ids[passive.id]
    local note = id and type(passive.additional_text) == "string" and passive.additional_text
    -- notes marked by colour are read right by PoB itself
    if note and spec.allocNodes[id] and not note:match("<rgb%(") then
      local lower = note:lower()
      local word = lower:match("strength") or lower:match("dexterity") or lower:match("intelligence")
      local name = word and word:sub(1, 1):upper() .. word:sub(2)
      local index = name and spec:GetAttributeIndexForNodeId(id, name) or 0
      if index > 0 then
        spec:SwitchAttributeNode(id, index)
        if spec.hashOverrides[id] then spec:ReplaceNode(spec.nodes[id], spec.hashOverrides[id]) end
        if spec.nodeNotes and spec.nodeNotes[id] == "Allocate " .. name then spec.nodeNotes[id] = nil end
        count = count + 1
      end
    end
  end
  return count
end

-- What a written file holds, read back with PoB's own reader.
local function summary(Export, path)
  local t = Export.ReadFile(path)
  if not t then return { path = path } end
  return { path = path, name = t.name, ascendancy = t.ascendancy, passives = #(t.passives or {}),
           skills = #(t.skills or {}), items = #(t.inventory_slots or {}) }
end

function handlers.planner_list(req)
  local Export = exporter()
  local dir = folder(req, Export)
  local files = {}
  for _, f in ipairs(Export.ListBuildFiles(dir)) do files[#files + 1] = { name = f.label, path = f.path } end
  return { folder = dir, files = files }
end

-- A hidden copy of PoB writes no files. With `collect` the exporter runs as it is, but what it
-- writes is kept (as the bytes PoB on screen would leave: text mode ends lines with CR LF) and
-- goes back in the reply, for pob2-mcp to write.
local function collecting(run)
  local written, bytes = {}, {}
  local open, makeDir = io.open, MakeDir
  io.open = function(path, mode)
    if mode and mode:find("^w") then
      local parts = {}
      return {
        write = function(file, ...)
          for i = 1, select("#", ...) do parts[#parts + 1] = tostring((select(i, ...))) end
          return file
        end,
        close = function()
          written[path] = table.concat(parts)
          local out = mode:find("b") and written[path] or written[path]:gsub("\n", "\r\n")
          bytes[path] = out:gsub(".", function(c) return string.format("%02x", c:byte()) end)
          return true
        end,
      }
    end
    local text = written[path]
    if text then return { read = function() return text end, close = function() return true end } end
    return open(path, mode)
  end
  MakeDir = function() end
  local ok, result = pcall(run)
  io.open, MakeDir = open, makeDir
  if not ok then error(result, 0) end
  for _, entry in ipairs(result.files) do entry.bytes = bytes[entry.path] end
  return result
end

local function export(req)
  local Export = exporter()
  local bm = openBuild()
  local dir = folder(req, Export)
  local meta = { name = given(req.name) or bm.buildName, author = given(req.author),
                 description = given(req.description), useGeneratedItemText = req.item_text ~= false }
  local chosen, loadouts, paths = nil, nil, {}
  if req.all_loadouts then
    if given(req.tree) or given(req.skills) or given(req.items) then
      error("all_loadouts exports every loadout; do not name sets with it", 0)
    end
    loadouts = Export.GetLoadouts(bm)
    if #loadouts == 0 then error("this build has no loadouts to export", 0) end
    local base = Export.BuildPath(meta.name, nil, dir)
    for _, loadout in ipairs(loadouts) do
      local spec = Export.ResolveSelection(bm, loadout)
      paths[#paths + 1] = Export.LoadoutPath(base, loadout.fileName or loadout.name, spec and spec.treeVersion)
    end
  else
    chosen = selection(bm, req)
    local spec = Export.ResolveSelection(bm, chosen)
    paths[1] = Export.BuildPath(meta.name, spec and spec.treeVersion, dir)
  end
  if not req.overwrite then
    local there = {}
    for _, path in ipairs(paths) do
      if exists(path) then there[#there + 1] = path end
    end
    if #there > 0 then
      error("already there, nothing was written (overwrite=true replaces): " .. table.concat(there, ", "), 0)
    end
  end
  -- PoB names each loadout's file after it, so the sets are matched to files by path
  local specs = {}
  if loadouts then
    for i, loadout in ipairs(loadouts) do specs[paths[i]] = (Export.ResolveSelection(bm, loadout)) end
  else
    specs[paths[1]] = (Export.ResolveSelection(bm, chosen))
  end
  local written, errors = {}, {}
  if loadouts then
    written, errors = Export.WriteAllLoadouts(bm, Export.BuildPath(meta.name, nil, dir), meta, loadouts)
  else
    local path, err = Export.WriteFile(bm, paths[1], meta, chosen)
    if path then written[1] = path else errors[1] = err end
  end
  if #written == 0 then error("PoB could not write the file: " .. table.concat(errors, "; "), 0) end
  local files = {}
  for _, path in ipairs(written) do
    local entry = summary(Export, path)
    entry.not_in_file = notInFile(bm, specs[path])
    files[#files + 1] = entry
  end
  return { files = files, errors = #errors > 0 and errors or nil }
end

function handlers.planner_export(req)
  if req.collect then return collecting(function() return export(req) end) end
  return export(req)
end

function handlers.planner_import(req)
  local Export = exporter()
  local bm = openBuild()
  local file = given(req.file)
  if not file then error("name the .build file to import", 0) end
  if not file:lower():match("%.build$") then file = file .. ".build" end
  local path = (file:match("^%a:") or file:find("[/\\]")) and file or folder(req, Export) .. file
  if not exists(path) then error("no such file: " .. path, 0) end
  -- everything that can be refused is refused before the build is touched
  local content, err = Export.ReadFile(path)
  if not content then error(err, 0) end
  if not (req.tree or req.skills) then error("nothing to import: ask for the tree, the skills or both", 0) end
  if req.tree and not (type(content.passives) == "table" and #content.passives > 0) then
    error("the file has no passive tree", 0)
  end
  if req.skills and not (type(content.skills) == "table" and #content.skills > 0) then
    error("the file has no skills", 0)
  end

  local jewels, choices = {}, {}
  if req.tree then jewels, choices = treeExtras(bm, bm.treeTab.specList[bm.treeTab.activeSpec]) end

  -- PoB reports what it skipped in popups: collect their text instead of leaving them open
  local notes = {}
  local popup = rawget(main, "OpenMessagePopup")
  main.OpenMessagePopup = function(_, title, text) notes[#notes + 1] = plain(title) .. ": " .. plain(text) end
  local ok, failure = pcall(function()
    if req.tree then
      bm.importTab:ImportBuildPlannerTree(path)
      setAttributes(bm.treeTab.specList[bm.treeTab.activeSpec], content.passives)
    end
    if req.skills then bm.importTab:ImportBuildPlannerSkills(path) end
  end)
  main.OpenMessagePopup = popup
  if not ok then error("PoB could not import the file: " .. tostring(failure), 0) end
  bm.modFlag, bm.buildFlag = true, true

  local out = { path = path, name = content.name, warnings = #notes > 0 and notes or nil }
  if req.tree then
    local spec = bm.treeTab.specList[bm.treeTab.activeSpec]
    out.tree = { id = bm.treeTab.activeSpec, name = spec.title or "Default", class = spec.curClassName,
                 ascendancy = spec.curAscendClassName, points_used = (spec:CountAllocNodes()) }
    -- what the tree that was active had and the imported one does not
    local unchosen = {}
    for _, choice in ipairs(choices) do
      if spec.allocNodes[choice.id] and not (spec.hashOverrides or {})[choice.id] then
        unchosen[#unchosen + 1] = choice.name
      end
    end
    if #jewels > 0 or #unchosen > 0 then
      out.lost = { tree_jewels = #jewels > 0 and jewels or nil,
                   pick_one_choices = #unchosen > 0 and unchosen or nil }
    end
  end
  if req.skills then
    local id = bm.skillsTab.activeSkillSetId
    local set = bm.skillsTab.skillSets[id]
    out.skills = { id = id, name = set.title or "Default", groups = #set.socketGroupList }
  end
  return out
end

end
