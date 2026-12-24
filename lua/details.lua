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

return M
