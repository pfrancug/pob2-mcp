-- Details PoB works out beside its numbers: what reserves Spirit and why, the parts
-- of Full DPS, and the notes PoB shows under a skill. Read only; nothing is calculated here.
-- bridge.lua loads this file and calls these through `shared` with a calculated build.

local M = {}

-- The factors PoB shows in its Spirit breakdown, under plain names
local FACTORS = { mult = "support_multiplier", more = "more_or_less", inc = "increased",
                  efficiency = "efficiency", efficiencyMore = "efficiency_more", count = "count" }

-- Every skill that reserves Spirit: what PoB reserves for it, its base, what multiplies
-- the base, and the supports of the skill that change reservation.
function M.spirit(bm)
  local env = bm.calcsTab.calcsEnv
  local player = env and env.player
  local rows = player and player.breakdown and player.breakdown.SpiritReserved
    and player.breakdown.SpiritReserved.reservations
  if not rows then return nil end
  local groupOf = {}
  for i, group in ipairs(bm.skillsTab.socketGroupList or {}) do groupOf[group] = i end
  local out, used = {}, {}
  for _, activeSkill in ipairs(player.activeSkillList or {}) do
    local name = activeSkill.activeEffect.grantedEffect.name
    if activeSkill.skillData.SpiritReservedBase then
      for k, row in ipairs(rows) do
        if not used[k] and row.skillName == name then
          used[k] = true
          local entry = { skill = name, group = groupOf[activeSkill.socketGroup], base = row.base, reserved = row.total }
          for from, to in pairs(FACTORS) do
            if row[from] then entry[to] = row[from] end
          end
          local supports = {}
          for _, effect in ipairs(activeSkill.effectList or {}) do
            local granted = effect.grantedEffect
            local level = granted and granted.support and granted.levels[effect.level]
            local multiplier = level and (level.manaMultiplier or level.reservationMultiplier)
            if multiplier then supports[#supports + 1] = { name = granted.name, percent_more = multiplier } end
          end
          if #supports > 0 then entry.supports = supports end
          out[#out + 1] = entry
          break
        end
      end
    end
  end
  if #out == 0 then return nil end
  return out
end

-- PoB's list behind FullDPS: one row per skill (or damage over time) it adds up
function M.fullDps(bm)
  local out = {}
  for _, row in ipairs(bm.calcsTab.mainOutput.SkillDPS or {}) do
    if type(row.dps) == "number" and row.dps == row.dps then
      out[#out + 1] = { name = row.name, dps = row.dps, count = row.count, part = row.skillPart,
                        trigger = row.trigger ~= "" and row.trigger or nil }
    end
  end
  if #out == 0 then return nil end
  return out
end

-- What PoB writes under the sidebar numbers of the main skill and its minion, such as
-- "Trigger: ..." or "assuming Self-Cast"
function M.skillNotes(env)
  local out, seen = {}, {}
  local function add(text)
    if type(text) == "string" and text ~= "" then
      text = text:gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", "")
      if not seen[text] then
        seen[text] = true
        out[#out + 1] = text
      end
    end
  end
  for _, actor in ipairs({ env and env.player, env and env.minion }) do
    local skill = actor and actor.mainSkill
    if skill then
      add(skill.infoMessage)
      add(skill.infoMessage2)
      if skill.infoTrigger and skill.infoTrigger ~= "" then add("Triggered: " .. tostring(skill.infoTrigger)) end
    end
  end
  if #out == 0 then return nil end
  return out
end

local function picked(from, keys)
  local out
  for to, key in pairs(keys) do
    local v = from and from[key]
    if type(v) == "number" and v == v and v ~= 0 then
      out = out or {}
      out[to] = math.floor(v * 100 + 0.5) / 100
    end
  end
  return out
end

local function empowermentOf(name)
  return data.charmEmpowerments and data.charmEmpowerments[name:lower()]
end

-- What PoB works out about one item (a parsed PoB Item): weapon DPS, defences, flask and
-- charm values, the requirements after its own modifiers and the values its ranges roll.
-- `env` is the calculated build the item is read in, for what depends on the other items.
function M.item(item, env)
  local out = {}
  if item.base.weapon then
    out.weapon = picked(item.weaponData and item.weaponData[1], { total_dps = "TotalDPS", physical_dps = "PhysicalDPS",
      elemental_dps = "ElementalDPS", chaos_dps = "ChaosDPS", attacks_per_second = "AttackRate",
      critical_hit_chance = "CritChance" })
  elseif item.base.armour then
    out.defences = picked(item.armourData, { armour = "Armour", evasion = "Evasion", energy_shield = "EnergyShield",
      ward = "Ward", block_chance = "BlockChance" })
  elseif item.base.flask then
    out.flask = picked(item.flaskData, { life_recovered = "lifeTotal", mana_recovered = "manaTotal",
      duration_seconds = "duration", max_charges = "chargesMax", charges_per_use = "chargesUsed" })
  elseif item.base.charm then
    out.charm = picked(item.charmData, { duration_seconds = "duration", max_charges = "chargesMax",
      charges_per_use = "chargesUsed", increased_effect = "effectInc" }) or {}
    local active, seen = {}, {}
    local function add(line)
      if not seen[line] then
        seen[line] = true
        active[#active + 1] = line
      end
    end
    for _, line in ipairs(item.base.charm.buff or {}) do add(line) end
    for _, modLine in ipairs(item.buffModLines or {}) do add(modLine.line) end
    if #active > 0 then out.charm.while_active = active end
    local unique = item.rarity == "UNIQUE" or item.rarity == "RELIC"
    local key = unique and item.title or item.baseName
    out.charm.wildwood_empowerment = key and empowermentOf(key) or nil
  end
  local req = item.requirements or {}
  out.requirements = picked(req, { level = "level", str = "strMod", dex = "dexMod", int = "intMod" })
  out.spirit = item.spiritValue
  local rolled = {}
  for _, list in ipairs({ item.enchantModLines, item.runeModLines, item.implicitModLines, item.explicitModLines }) do
    for _, modLine in ipairs(list or {}) do
      if modLine.range and modLine.line:find("%(") and item:CheckModLineVariant(modLine) then
        local line = itemLib.applyRange(modLine.line, modLine.range, modLine.valueScalar, modLine.corruptedRange)
        if line ~= modLine.line then rolled[#rolled + 1] = { written = modLine.line, rolled = line } end
      end
      for _, mod in ipairs(modLine.modList or {}) do
        -- "Grants Wildwood Empowerment Bonuses based on your Charms" (Pragmatism)
        if mod.name == "WildwoodEmpowermentsFromCharms" and env and env.charmEmpowerments then
          local granted = {}
          for name, shown in pairs(env.charmEmpowerments) do
            granted[#granted + 1] = { charm = shown, bonuses = empowermentOf(name) }
          end
          table.sort(granted, function(a, b) return a.charm < b.charm end)
          if #granted > 0 then out.empowerments_from_your_charms = granted end
        end
      end
    end
  end
  if #rolled > 0 then out.rolled_values = rolled end
  return out
end

return M
