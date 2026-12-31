-- pob2-mcp: is a build allowed? What PoB itself flags about a hidden build.
--
-- `shared.flags(bm)` has PoB fill its red "Warnings" badge for a hidden build it has just
-- calculated (buildMode:RefreshStatList) and returns the badge's lines, plus supports of
-- the same family in one socket group, which PoB replaces silently (CalcSetup.lua
-- addBestSupport). Nothing is computed here, and the open build is never touched.
--
-- Loaded by bridge.lua:  dofile(".../lua/checks.lua")(handlers, shared)

return function(_handlers, shared)

local function plain(text)
  return (tostring(text or ""):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

-- Do two supports exclude each other on one skill? PoB's own test: the same support, a
-- shared family, or one being the "plus" version of the other.
local function sameKind(a, b)
  if a.id ~= nil and a.id == b.id then return a.name end
  if type(a.gemFamily) == "table" and type(b.gemFamily) == "table" then
    for _, family in ipairs(a.gemFamily) do
      for _, other in ipairs(b.gemFamily) do
        if family == other then return family end
      end
    end
    return nil
  end
  if (a.plusVersionOf ~= nil and a.plusVersionOf == b.id) or (b.plusVersionOf ~= nil and b.plusVersionOf == a.id) then
    return a.name
  end
end

-- Supports in one switched-on socket group of which PoB counts only one:
-- { group, label, family, supports = { names } }
function shared.sameFamily(bm)
  local out = {}
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    local found = {}
    if group.enabled ~= false then
      local supports = {}
      for _, gem in ipairs(group.gemList or {}) do
        local effect = gem.gemData and gem.gemData.grantedEffect or gem.grantedEffect
        if effect and effect.support and gem.enabled ~= false then
          supports[#supports + 1] = { name = gem.nameSpec or effect.name, effect = effect }
        end
      end
      for i = 1, #supports do
        for j = i + 1, #supports do
          local family = sameKind(supports[i].effect, supports[j].effect)
          if family then
            local entry = found[family]
            if not entry then
              entry = { group = index, label = plain(group.displayLabel or group.label), family = family,
                        supports = {}, seen = {} }
              found[family] = entry
              out[#out + 1] = entry
            end
            for _, k in ipairs({ i, j }) do
              if not entry.seen[k] then
                entry.seen[k] = true
                entry.supports[#entry.supports + 1] = supports[k].name
              end
            end
          end
        end
      end
    end
  end
  for _, entry in ipairs(out) do entry.seen = nil end
  return out
end

-- Lines of the worn items (tree jewels included) PoB cannot read: it keeps them on the item
-- and leaves them out of every number (Item.lua, modLine.extra). When a charm triggers and
-- what a base can roll are texts without a number, so those are not listed.
function shared.unreadLines(item)
  local out = {}
  for _, key in ipairs({ "runeModLines", "enchantModLines", "implicitModLines", "explicitModLines" }) do
    for _, modLine in ipairs(item[key] or {}) do
      local line = plain(modLine.line)
      if modLine.extra and not modLine.disabled and not modLine.bonded and item:CheckModLineVariant(modLine)
          and not line:find("^Used when ") and not line:find("^Can roll ") and not line:find("^Bonded: ") then
        out[#out + 1] = line
      end
    end
  end
  return out
end

function shared.unreadItems(bm)
  local tab, out = bm.itemsTab, {}
  for _, slot in ipairs(tab and tab.orderedSlots or {}) do
    local item = tab.items[slot.selItemId]
    if item and item.base and not (slot.nodeId and slot.inactive) then
      local lines = shared.unreadLines(item)
      if #lines > 0 then out[#out + 1] = { slot = slot.slotName, item = item.name, lines = lines } end
    end
  end
  return out
end

-- The active config set's custom modifiers, block by block, and the lines PoB cannot read
-- (ConfigTab:BuildModList skips those without a word).
function shared.customModifiers(bm)
  local tab, out = bm.configTab, {}
  local set = tab and tab.configSets and tab.configSets[tab.activeConfigSetId]
  for _, block in ipairs(set and set.customModsList or {}) do
    if block.text and block.text:find("%S") then
      local entry = { title = block.title, enabled = block.enabled ~= false, lines = {}, not_read = {} }
      for raw in (block.text .. "\n"):gmatch("([^\n]*)\n") do
        local line = plain(raw):match("^%s*(.-)%s*$")
        if line ~= "" then
          entry.lines[#entry.lines + 1] = line
          local mods, extra = modLib.parseMod(line)
          if not mods or extra then entry.not_read[#entry.not_read + 1] = line end
        end
      end
      out[#out + 1] = entry
    end
  end
  return out
end

-- Gems in switched-on groups that change nothing, with PoB's reason (bridge.lua groupGems).
function shared.idleSupports(bm)
  local out = {}
  if not shared.groupGems then return out end
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    if group.enabled ~= false then
      for _, gem in ipairs((shared.groupGems(group))) do
        if gem.inactive_reason and gem.inactive_reason ~= "disabled" then
          out[#out + 1] = { group = index, label = plain(group.displayLabel or group.label), gem = gem.name,
                            reason = gem.inactive_reason }
        end
      end
    end
  end
  return out
end

-- Skills in switched-on groups that PoB switched off, with its reason, such as "Main Hand
-- weapon is not usable with this skill" (CalcActiveSkill.lua, disableReason).
function shared.skillsOff(bm)
  local out = {}
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    if group.enabled ~= false then
      for _, skill in ipairs(group.displaySkillList or {}) do
        local effect = skill.activeEffect and skill.activeEffect.grantedEffect
        if skill.disableReason and effect then
          out[#out + 1] = { group = index, skill = effect.name, reason = plain(skill.disableReason) }
        end
      end
    end
  end
  return out
end

-- Groups whose skill comes from an item or a passive and that PoB still counts against its
-- gem group limit, because they hold another skill gem of the player's (SkillsTab.lua
-- UpdateGlobalGemCountAssignments), such as banners in Enduring Legacy.
function shared.countedGranted(bm)
  local out = {}
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    if group.enabled ~= false and group.source then
      local own = {}
      for _, gem in ipairs(group.gemList or {}) do
        local effect = gem.grantedEffect or gem.gemData and gem.gemData.grantedEffect
        if gem.enabled ~= false and effect and not effect.support and not (gem.fromItem or gem.fromTree
            or effect.fromItem or effect.fromTree) then
          own[#own + 1] = gem.nameSpec
        end
      end
      if #own > 0 then
        local first = group.gemList[1]
        out[#out + 1] = { group = index, granted = first and first.nameSpec, gems = own }
      end
    end
  end
  return out
end

-- One line per socket group that says which one it is: a change can make PoB drop groups, and
-- then the numbers of the others move.
function shared.groupNames(bm)
  local out = {}
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    local names = { plain(group.label), tostring(group.source or ""), tostring(group.slot or "") }
    for _, gem in ipairs(group.gemList or {}) do names[#names + 1] = tostring(gem.nameSpec or gem.skillId or "") end
    out[index] = table.concat(names, "|")
  end
  return out
end

-- What PoB flags about hidden build `bm`, whose full calculation must just have run with
-- PoB's gem counts brought up to date for it (shared.countGems).
function shared.flags(bm)
  -- with an automatic character level PoB's progress check would also move the level
  local auto = bm.characterLevelAutoMode
  bm.characterLevelAutoMode = false
  local ok, err = pcall(bm.RefreshStatList, bm)
  bm.characterLevelAutoMode = auto
  if not ok then return { error = tostring(err):sub(1, 300) } end
  local lines = {}
  for _, line in ipairs(bm.controls.warnings.lines or {}) do lines[#lines + 1] = plain(line) end
  table.sort(lines)
  local granted
  for _, line in ipairs(lines) do
    if line:find("too many gem groups", 1, true) then granted = shared.countedGranted(bm) end
  end
  return { warnings = lines, same_family = shared.sameFamily(bm), groups = shared.groupNames(bm),
           granted_groups_counted = granted and #granted > 0 and granted or nil }
end

end
