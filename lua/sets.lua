-- pob2-mcp sets and class -------------------------------------------------------
-- Create, copy, rename and delete the open build's passive trees, item sets, skill
-- sets and config sets, and change its class or ascendancy. Everything goes through
-- PoB's own methods, the ones its set lists and class dropdowns call; nothing of
-- PoB's code is changed.
--
-- Loaded next to the other modules:  dofile(".../lua/sets.lua")(handlers, shared)
-- Commands: set_manage | set_class | set_loadout | set_variant
------------------------------------------------------------------------------

return function(handlers, shared)

local buildMode = shared.buildMode

local function openBuild()
  local bm = buildMode()
  if not bm or not bm.treeTab or not bm.itemsTab or not bm.skillsTab or not bm.configTab then
    error("no build is open in PoB", 0)
  end
  if main.mode ~= "BUILD" then error("PoB is not showing a build", 0) end
  return bm
end

local function touched(bm)
  bm.modFlag = true
  bm.buildFlag = true
end

local function indexOf(list, value)
  for i, v in ipairs(list) do
    if v == value then return i end
  end
  return nil
end

-- ------------------------------------------------------------------ trees ---

local function refreshTreeLists(bm)
  local names = {}
  for i, spec in ipairs(bm.treeTab.specList) do names[i] = spec.title or "Default" end
  local drop = bm.itemsTab.controls.specSelect
  drop:SetList(names)
  drop.selIndex = bm.treeTab.activeSpec
  if (bm.treeTab.activeCompareSpec or 1) > #names then bm.treeTab.activeCompareSpec = #names end
  bm:SyncLoadouts()
end

local trees = {}

function trees.active(bm) return bm.treeTab.activeSpec end
function trees.exists(bm, id) return bm.treeTab.specList[id] ~= nil end
function trees.activate(bm, id) bm.treeTab:SetActiveSpec(id) end

-- PoB's "New" button in the tree manager: an empty tree with the current class
function trees.create(bm, name)
  local spec = new("PassiveSpec"):PassiveSpec(bm, latestTreeVersion)
  spec.title = name
  spec:SelectClass(bm.spec.curClassId)
  spec:SelectAscendClass(bm.spec.curAscendClassId)
  spec:SelectSecondaryAscendClass(bm.spec.curSecondaryAscendClassId)
  table.insert(bm.treeTab.specList, spec)
  return #bm.treeTab.specList
end

function trees.copy(bm, id, name)
  bm.treeTab:CopyTree(id, name)
  return #bm.treeTab.specList
end

function trees.rename(bm, id, name)
  bm.treeTab.specList[id].title = name
end

-- PoB's "Delete" in the tree manager, without its confirm box
function trees.delete(bm, id)
  local tab = bm.treeTab
  if #tab.specList < 2 then error("a build keeps at least one passive tree", 0) end
  table.remove(tab.specList, id)
  if id == tab.activeSpec then
    tab:SetActiveSpec(math.max(1, id - 1))
  else
    tab.activeSpec = indexOf(tab.specList, bm.spec)
  end
end

-- ------------------------------------------- item, skill and config sets ---
-- PoB's own set services, the ones behind its "Manage..." lists.

local function serviceKind(spec)
  local kind = {}
  local function tab(bm) return bm[spec.tab] end
  local function service(bm)
    local object = new(spec.service)
    return object[spec.service](object, tab(bm))
  end
  local function newest(bm)
    local order = tab(bm)[spec.order]
    return order[#order]
  end
  function kind.active(bm) return tab(bm)[spec.active] end
  function kind.exists(bm, id) return tab(bm)[spec.sets][id] ~= nil end
  function kind.activate(bm, id) spec.activate(tab(bm), id) end
  function kind.create(bm, name)
    local s = service(bm)
    s["New" .. spec.method](s, name)
    return newest(bm)
  end
  function kind.copy(bm, id, name)
    local s = service(bm)
    s["Copy" .. spec.method](s, id, name)
    return newest(bm)
  end
  function kind.rename(bm, id, name)
    local s = service(bm)
    s["Rename" .. spec.method](s, id, name)
  end
  function kind.delete(bm, id)
    local order = tab(bm)[spec.order]
    if #order < 2 then error("a build keeps at least one " .. spec.what, 0) end
    local s = service(bm)
    s["Delete" .. spec.method](s, id, indexOf(order, id))
  end
  return kind
end

local KINDS = {
  tree = trees,
  items = serviceKind({ tab = "itemsTab", service = "ItemSetService", method = "ItemSet", what = "item set",
                        order = "itemSetOrderList", sets = "itemSets", active = "activeItemSetId",
                        activate = function(tab, id) tab:SetActiveItemSet(id) end }),
  skills = serviceKind({ tab = "skillsTab", service = "SkillsSetService", method = "SkillSet", what = "skill set",
                         order = "skillSetOrderList", sets = "skillSets", active = "activeSkillSetId",
                         activate = function(tab, id) tab:SetActiveSkillSet(id) end }),
  config = serviceKind({ tab = "configTab", service = "ConfigSetService", method = "ConfigSet", what = "config set",
                         order = "configSetOrderList", sets = "configSets", active = "activeConfigSetId",
                         activate = function(tab, id) tab:SetActiveConfigSet(id) end }),
}

-- The XML of `xml` with other sets active, switched on a hidden copy the way PoB's
-- dropdowns switch them: a tree can take off items it has no room for, which a plain
-- load of the file would keep.
function handlers.set_variant(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local visible = buildMode()
  local bm = shared.hidden("pob2-mcp-calc", req.xml)
  local xml
  local ok, err = pcall(function()
    for _, name in ipairs({ "tree", "items", "skills", "config" }) do
      local kind, id = KINDS[name], tonumber(req[name])
      if id then
        if not kind.exists(bm, id) then error("the build has no such set", 0) end
        if kind.active(bm) ~= id then kind.activate(bm, id) end
      end
    end
    bm.calcsTab:BuildOutput()
    xml = bm:SaveDB("code")
  end)
  shared.restore(visible)
  if not ok then error(err, 0) end
  return { xml = xml }
end

-- kind: tree | items | skills | config; action: create | copy | rename | delete;
-- set: the set to copy, rename or delete (from set_list); name: the new name.
-- A new or copied set becomes the active one only when activate is true.
function handlers.set_manage(req)
  local bm = openBuild()
  local kind = KINDS[req.kind]
  if not kind then error("kind must be tree, items, skills or config", 0) end
  local action, id, name = req.action, tonumber(req.set), req.name
  if action ~= "create" and (not id or not kind.exists(bm, id)) then
    error("the build has no such set", 0)
  end
  if action ~= "delete" and (type(name) ~= "string" or not name:match("%S")) then
    error("give a name for the set", 0)
  end
  local result = {}
  if action == "create" or action == "copy" then
    local before = kind.active(bm)
    local made
    if action == "create" then made = kind.create(bm, name) else made = kind.copy(bm, id, name) end
    local want = req.activate and made or before
    if kind.active(bm) ~= want then kind.activate(bm, want) end
    result.set_id = made
  elseif action == "rename" then
    kind.rename(bm, id, name)
    result.set_id = id
  elseif action == "delete" then
    kind.delete(bm, id)
  else
    error("action must be create, copy, rename or delete", 0)
  end
  if req.kind == "tree" then refreshTreeLists(bm) end
  touched(bm)
  return result
end

-- --------------------------------------------------------- class change -------

local function sameName(a, b) return tostring(a):lower() == tostring(b):lower() end

local function findClass(tree, name)
  local names = {}
  for classId, class in pairs(tree.classes) do
    if sameName(class.name, name) then return classId, class end
    names[#names + 1] = class.name
  end
  table.sort(names)
  error("no class called '" .. tostring(name) .. "'; PoB has: " .. table.concat(names, ", "), 0)
end

local function ascendancyIn(class, name)
  if sameName(name, "None") then return 0 end
  for ascendId, ascend in pairs(class.classes) do
    if sameName(ascend.name, name) then return ascendId end
  end
  return nil
end

local function ascendancyNames(class)
  local names = {}
  for ascendId, ascend in pairs(class.classes) do
    if ascendId ~= 0 then names[#names + 1] = ascend.name end
  end
  table.sort(names)
  return table.concat(names, ", ")
end

local function points(spec)
  local used, ascendancy = spec:CountAllocNodes()
  return { class = spec.curClassName, ascendancy = spec.curAscendClassName,
           points_used = used, ascendancy_points_used = ascendancy }
end

-- class and/or ascendancy by name, for the active tree. PoB asks before a class change
-- that would drop passives; here that needs reset (drop them) or connect (PoB's
-- "Connect Path": first allocate the path to the new class's start).
function handlers.set_class(req)
  local bm = openBuild()
  local spec = bm.spec
  local tree = spec.tree
  local wantClass = req.class ~= nil and req.class ~= "" and req.class or nil
  local wantAscend = req.ascendancy ~= nil and req.ascendancy ~= "" and req.ascendancy or nil
  if not wantClass and not wantAscend then error("give a class or an ascendancy", 0) end

  local classId, class
  if wantClass then
    classId, class = findClass(tree, wantClass)
  elseif not sameName(wantAscend, "None") then
    for id, candidate in pairs(tree.classes) do
      if ascendancyIn(candidate, wantAscend) then classId, class = id, candidate end
    end
    if not class then error("no ascendancy called '" .. tostring(wantAscend) .. "'", 0) end
  else
    classId, class = spec.curClassId, spec.curClass
  end
  local ascendId
  if wantAscend then
    ascendId = ascendancyIn(class, wantAscend)
    if not ascendId then
      error(class.name .. " has no ascendancy '" .. tostring(wantAscend) .. "'; it has: " .. ascendancyNames(class), 0)
    end
  end

  local before = points(spec)
  if classId ~= spec.curClassId then
    if spec:CountAllocNodes() > 0 and not spec:IsClassConnected(classId) then
      if req.connect then
        if not spec:ConnectToClass(classId) then
          error("PoB found no path to the " .. class.name .. " start; nothing was changed", 0)
        end
      elseif not req.reset then
        error("changing to " .. class.name .. " would reset the passive tree (" .. before.points_used
          .. " points). Pass reset_tree=true to accept that, or connect=true to first allocate the path to the "
          .. class.name .. " start. Nothing was changed", 0)
      end
    end
    spec:SelectClass(classId)
  end
  if ascendId and ascendId ~= spec.curAscendClassId then spec:SelectAscendClass(ascendId) end
  spec:AddUndoState()
  spec:SetWindowTitleWithBuildClass()
  touched(bm)
  return { before = before, after = points(spec) }
end

-- The set ids PoB would switch to for a loadout, without switching.
function handlers.set_loadout(req)
  local bm = openBuild()
  local loadout = bm:GetLoadoutByName(tostring(req.name or ""))
  if not loadout or not loadout.specId then error("no loadout named '" .. tostring(req.name) .. "'", 0) end
  return { tree = loadout.specId, items = loadout.itemSetId, skills = loadout.skillSetId,
           config = loadout.configSetId }
end

end
