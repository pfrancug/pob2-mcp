-- pob2-mcp: PoB's remaining tabs ---------------------------------------------
-- The Compare tab's Power Report, the Configuration tab's boss skill presets and
-- the Items tab's crafting lists (essences, liquid emotions, runeforging). All
-- numbers and texts are PoB's own; work on a build happens on hidden copies.
--
-- Loaded by lookup.lua:  dofile(".../lua/tabs.lua")(handlers, shared, helpers)
-- Commands: power_report | look_bosses | look_crafting
------------------------------------------------------------------------------

return function(handlers, shared, helpers)

local lower, plain, matches, page = helpers.lower, helpers.plain, helpers.matches, helpers.page
local sortedKeys = helpers.sortedKeys

local function openBuild()
  local bm = shared.buildMode()
  if not bm or not bm.calcsTab then return nil end
  return bm
end

local function hiddenCopy()
  return shared.hidden("pob2-mcp-calc", handlers.read({}).xml)
end

-- ------------------------------------------------------- Power Report ----
-- What each thing another build has and the open build lacks would be worth on
-- the open build: PoB's own ComparePowerBuilder (Compare tab), run on a hidden
-- copy of the open build, so nothing on screen changes.

local CATEGORIES = { tree = "treeNodes", items = "items", skill_gems = "skillGems",
                     support_gems = "supportGems", config = "config" }

local function powerStat(wanted)
  local key = lower(wanted):gsub("%s", "")
  local names = {}
  for _, entry in ipairs(data.powerStatList) do
    if entry.stat then
      if lower(entry.stat) == key or lower(entry.label):gsub("%s", "") == key then return entry end
      names[#names + 1] = entry.stat
    end
  end
  error("PoB's Power Report ranks by one of: " .. table.concat(names, ", "), 0)
end

local function report(req, visible)
  local stat = powerStat(req.stat or "CombinedDPS")
  local categories = {}
  local asked = type(req.categories) == "table" and #req.categories > 0 and req.categories
    or { "tree", "items", "skill_gems", "support_gems", "config" }
  for _, name in ipairs(asked) do
    local key = CATEGORIES[name]
    if not key then error("unknown category '" .. tostring(name) .. "'; use " ..
                          table.concat(sortedKeys(CATEGORIES), ", "), 0) end
    categories[key] = true
  end

  local mine = hiddenCopy()
  local other = new("CompareEntry"):CompareEntry(req.xml, "other build")
  if not (other.calcsTab and other.calcsTab.mainOutput) then
    error("PoB could not load the build to compare with", 0)
  end
  new("CompareTab") -- loads the class
  local tab = setmetatable({
    primaryBuild = mine,
    calcs = LoadModule("Modules/Calcs"),
    configOptions = LoadModule("Modules/ConfigOptions"),
    comparePowerProgress = 0,
  }, { __index = common.classes.CompareTab })
  local _, base = tab.calcs.getMiscCalculator(mine)
  local baseValue = data.powerStatList.GetFromOutput(base, stat)
  tab:ComparePowerBuilder(other, stat, categories)

  local rows = {}
  for _, entry in ipairs(tab.comparePowerResults or {}) do
    rows[#rows + 1] = {
      category = entry.category, name = plain(entry.name), impact = entry.impact,
      impact_percent = entry.impactPercent ~= 0 and entry.impactPercent or nil,
      node_id = entry.nodeId, points = entry.pathDist, impact_per_point = entry.perPoint,
    }
  end
  table.sort(rows, function(a, b)
    if a.impact ~= b.impact then return a.impact > b.impact end
    return a.name < b.name
  end)
  return { stat = stat.stat, label = stat.label, base = baseValue, total = #rows, changes = page(rows, req, 30) }
end

function handlers.power_report(req)
  local visible = openBuild()
  if not visible then error("no build is open in PoB", 0) end
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing", 0) end
  local ok, answer = pcall(report, req, visible)
  shared.restore(visible)
  if not ok then error(answer, 0) end
  return answer
end

-- ---------------------------------------------------------- boss skills ----
-- PoB's "Boss Skill Preset" list, and what each preset makes the enemy hit for:
-- the values PoB fills into the Configuration tab, read from a hidden copy.

local TIERS = { boss = "Boss", pinnacle = "Pinnacle", uber = "Uber" }
local ENEMY_VARS = { "enemyPhysicalDamage", "enemyFireDamage", "enemyColdDamage", "enemyLightningDamage",
                     "enemyChaosDamage", "enemyPhysicalOverwhelm", "enemyFirePen", "enemyColdPen",
                     "enemyLightningPen", "enemySpeed", "enemyCritChance", "enemyCritDamage" }

local function presetEnemy(bm, preset, tier)
  local config = bm.configTab
  config.input.presetBossSkills = preset
  if tier then config.input.enemyIsBoss = tier end
  config:UpdateControls()
  config:BuildModList()
  local enemy, yours = {}, {}
  for _, var in ipairs(ENEMY_VARS) do
    local control = config.varControls[var]
    if control then enemy[var] = tonumber(control.placeholder) end
    if tonumber(config.input[var]) then yours[var] = tonumber(config.input[var]) end
  end
  return enemy, next(yours) and yours or nil, config.input.enemyDamageType, config.enemyLevel
end

function handlers.look_bosses(req)
  local rows = {}
  local tier = req.tier and TIERS[lower(req.tier)]
  if req.tier and not tier then error("tier is boss, pinnacle or uber", 0) end
  for _, entry in ipairs(data.bossSkillsList) do
    local boss = data.bossSkills[entry.val]
    if boss and matches(req.query, entry.val, boss.tooltip) then
      rows[#rows + 1] = {
        name = entry.val, damage_type = boss.DamageType, damage = sortedKeys(boss.DamageMultipliers or {}),
        notes = boss.tooltip and plain(boss.tooltip) or nil, uber_from_pinnacle = boss.earlierUber or nil,
      }
    end
  end
  local out = { total = #rows, presets = page(rows, req, 10) }
  local visible = openBuild()
  if visible and #out.presets > 0 then
    local ok, err = pcall(function()
      local bm = hiddenCopy()
      out.enemy_is_boss = tier or bm.configTab.input.enemyIsBoss or "Pinnacle"
      for _, row in ipairs(out.presets) do
        row.enemy, row.your_config_overrides, row.enemy_damage_type, out.enemy_level =
          presetEnemy(bm, row.name, tier)
      end
    end)
    shared.restore(visible)
    if not ok then error(err, 0) end
  end
  return out
end

-- ------------------------------------------------------------- crafting ----
-- The essences, liquid emotions and runeforged bases PoB knows.

local function modLines(mod)
  if not mod then return nil end
  local lines = {}
  for _, line in ipairs(mod) do lines[#lines + 1] = plain(line) end
  return lines
end

local function squashed(text) return (lower(text):gsub("[%s_%-]", "")) end

-- PoB's names for one item type differ between its lists ("Warstaff" for essences, "Quarterstaff"
-- for bases), and from 0.28 on two kinds of shield no longer have "Shield" in their name.
local ALSO = { shield = { buckler = true, targe = true }, quarterstaff = { warstaff = true },
               warstaff = { quarterstaff = true } }

local function typeFits(itemType, wanted)
  local name = squashed(itemType)
  return wanted == "" or name:find(wanted, 1, true) ~= nil or (ALSO[wanted] or {})[name] == true
end

-- Item types that get the same modifier, listed once.
local function groupMods(byType)
  local groups, order = {}, {}
  for _, itemType in ipairs(sortedKeys(byType)) do
    local entry = byType[itemType]
    local key = table.concat(entry.text or { entry.mod_id }, "\n") .. "|" .. tostring(entry.affix)
    if not groups[key] then
      groups[key] = { item_types = {}, text = entry.text, affix = entry.affix, level = entry.level,
                      mod_id = not entry.text and entry.mod_id or nil }
      order[#order + 1] = groups[key]
    end
    table.insert(groups[key].item_types, itemType)
  end
  return order
end

local function modEntry(modId, mod, affix)
  return { mod_id = modId, text = modLines(mod), affix = affix or (mod and mod.type),
           level = mod and mod.level or nil }
end

local function essenceRows(wanted, rows)
  for _, essence in pairs(data.essences) do
    local byType = {}
    for itemType, modId in pairs(essence.mods) do
      if typeFits(itemType, wanted) then
        byType[itemType] = modEntry(modId, data.itemMods.Item[modId] or data.itemMods.Exclusive[modId])
      end
    end
    if next(byType) then
      rows[#rows + 1] = { kind = "essence", name = essence.name, type = essence.type,
                          tier_level = essence.tierLevel, mods = groupMods(byType) }
    end
  end
end

local function emotionRows(wanted, rows)
  for _, emotion in pairs(data.emotions) do
    local byType = {}
    for colour, affixes in pairs(emotion.mods) do
      local jewel = emotion.radiusJewel and "Time-Lost " .. colour or colour
      for affix, modId in pairs(affixes) do
        if wanted == "" or wanted == "jewel" or typeFits(jewel, wanted) then
          byType[jewel .. (next(affixes, next(affixes)) and " " .. affix or "")] =
            modEntry(modId, data.itemMods.Jewel[modId], affix)
        end
      end
    end
    if next(byType) then
      rows[#rows + 1] = { kind = "liquid_emotion", name = emotion.name, tier_level = emotion.tierLevel,
                          radius_jewel = emotion.radiusJewel or nil, mods = groupMods(byType) }
    end
  end
end

local function runeforgeRows(wanted, rows)
  -- the crafts are keyed by base name, PoB's bases by id
  local byName = {}
  for _, info in pairs(data.itemBases) do
    if info.name and not info.hidden then byName[info.name] = info end
  end
  for base, variants in pairs(data.runeforgingCrafts or {}) do
    local info = byName[base]
    if wanted == "" or (info and typeFits(info.type, wanted)) then
      local names, seen = {}, {}
      for _, variant in ipairs(variants) do
        if not seen[variant.name] then
          seen[variant.name] = true
          names[#names + 1] = variant.name
        end
      end
      table.sort(names)
      rows[#rows + 1] = { kind = "runeforge", name = base, type = info and info.type or nil, becomes = names }
    end
  end
end

local CRAFTS = { essence = essenceRows, liquid_emotion = emotionRows, runeforge = runeforgeRows }

function handlers.look_crafting(req)
  local kind = req.kind and lower(req.kind) or nil
  if kind and not CRAFTS[kind] then error("kind is essence, liquid_emotion or runeforge", 0) end
  local wanted = req.item_type and squashed(req.item_type) or ""
  local rows = {}
  for _, name in ipairs({ "essence", "liquid_emotion", "runeforge" }) do
    if not kind or kind == name then CRAFTS[name](wanted, rows) end
  end
  local found = {}
  for _, row in ipairs(rows) do
    local words = { row.name, row.kind, row.type or "" }
    for _, group in ipairs(row.mods or {}) do
      for _, line in ipairs(group.text or {}) do words[#words + 1] = line end
    end
    for _, name in ipairs(row.becomes or {}) do words[#words + 1] = name end
    if matches(req.query, unpack(words)) then found[#found + 1] = row end
  end
  table.sort(found, function(a, b)
    if a.kind ~= b.kind then return a.kind < b.kind end
    if (a.type or "") ~= (b.type or "") then return (a.type or "") < (b.type or "") end
    if (a.tier_level or 0) ~= (b.tier_level or 0) then return (a.tier_level or 0) < (b.tier_level or 0) end
    return a.name < b.name
  end)
  return { total = #found, crafts = page(found, req, 20) }
end

end
