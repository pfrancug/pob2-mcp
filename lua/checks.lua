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
  return { warnings = lines, same_family = shared.sameFamily(bm) }
end

end
