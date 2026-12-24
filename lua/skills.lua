-- pob2-mcp: the choices PoB's sidebar offers for a skill.
--
-- skill_options  { xml, group?, gem? }  what can be chosen in each skill group of a hidden
--                copy: the group's skills, each skill's parts (PoB calls them stat sets),
--                stages, the minion and the minion's skill, with what is chosen now. The
--                same lists buildMode:RefreshSkillSelectControls fills its dropdowns from.
--                `gem` counts as switched on, so its choices can be read while it is off.
-- skill_monster  { name, library = "spectre" | "beast", known = { ids } }  the monster of
--                PoB's spectre or beast library with that name or id. `known` are the ids
--                the build already uses: they win when several monsters share a name.
--
-- Loaded by bridge.lua:  dofile(".../lua/skills.lua")(handlers, shared)

return function(handlers, shared)

local function lower(s) return tostring(s or ""):lower() end

local function minionEntry(id)
  local minion = data.minions[id]
  return { id = id, name = minion and minion.name or id }
end

-- Which library a skill takes its minion from (CalcActiveSkill.lua goes by these names).
local function libraryOf(granted)
  if not granted.minionList then return nil end
  local name = tostring(granted.name or "")
  return name:match("^Spectre") and "spectre" or name:match("^Companion") and "beast" or nil
end

local function describeSkill(bm, group, place, skill)
  local effect = skill.activeEffect
  local granted, src = effect.grantedEffect, effect.srcInstance or {}
  local out = { index = place, name = bm.calcsTab.calcs.getActiveSkillDisplayName(skill),
                effect_id = granted.id, selected = place == (group.mainActiveSkill or 1) }
  for i, gem in ipairs(group.gemList or {}) do
    if gem == src then out.gem = i end
  end
  if granted.statSets and #granted.statSets > 1 then
    out.parts = {}
    for i, set in ipairs(granted.statSets) do out.parts[i] = tostring(set.label or "") end
    out.part = src.statSet and src.statSet[granted.id] or 1
  end
  local flags = effect.statSet and effect.statSet.skillFlags or {}
  if flags.multiStage then
    out.stages = src.skillStageCount or 1
    local key = "Multiplier:" .. tostring(granted.name):gsub("%s+", "") .. "MaxStages"
    local ok, most = pcall(function() return skill.skillModList:Sum("BASE", skill.skillCfg, key) end)
    out.max_stages = ok and most or nil
  end
  out.library = libraryOf(granted)
  if skill.minionList and skill.minionList[1] then
    out.minions = {}
    for i, id in ipairs(skill.minionList) do out.minions[i] = minionEntry(id) end
  end
  local minion = skill.minion
  if minion then
    out.minion = minion.type and minionEntry(minion.type) or nil
    if minion.activeSkillList and minion.activeSkillList[1] then
      out.minion_skills = {}
      for i, minionSkill in ipairs(minion.activeSkillList) do
        out.minion_skills[i] = minionSkill.activeEffect.grantedEffect.name
      end
      out.minion_skill = src.skillMinionSkill or 1
      local shown = minion.activeSkillList[out.minion_skill] or minion.activeSkillList[1]
      local sets = shown.activeEffect.grantedEffect.statSets
      if sets and #sets > 1 then
        out.minion_parts = {}
        for i, set in ipairs(sets) do out.minion_parts[i] = tostring(set.label or "") end
        local lookup = src.skillMinionSkillStatSetIndexLookup and src.skillMinionSkillStatSetIndexLookup[granted.id]
        out.minion_part = lookup and lookup[out.minion_skill] or 1
      end
    end
  end
  return out
end

local function describeGroup(bm, index, group)
  local out = { index = index, label = group.label or "", enabled = group.enabled ~= false,
                full_dps = group.includeInFullDPS and true or false, source = group.source,
                gems = {}, skills = {} }
  for i, gem in ipairs(group.gemList or {}) do out.gems[i] = gem.skillId or "" end
  for place, skill in ipairs(group.displaySkillList or {}) do
    if skill.activeEffect then out.skills[#out.skills + 1] = describeSkill(bm, group, place, skill) end
  end
  return out
end

function handlers.skill_options(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing", 0) end
  local visible = shared.buildMode()
  local bm = shared.hidden("pob2-mcp-check", req.xml)
  local groups = {}
  local ok, err = pcall(function()
    local list = bm.skillsTab.socketGroupList
    local only = tonumber(req.group)
    if only and not list[only] then
      error("PoB's copy of this build has no skill group " .. only .. "; it has " .. #list, 0)
    end
    for index = only or 1, only or #list do
      local group = list[index]
      local gem = only and group.gemList[tonumber(req.gem) or 0]
      if gem then gem.enabled = true end
      -- PoB lists the skills of the main group even when the group is switched off
      bm.mainSocketGroup = index
      shared.fullCalc(bm)
      groups[#groups + 1] = describeGroup(bm, index, group)
    end
  end)
  shared.restore(visible)
  if not ok then error(err, 0) end
  return { groups = groups }
end

local function skillNames(minion)
  local names = {}
  for _, id in ipairs(minion.skillList or {}) do
    local skill = data.skills[id]
    if skill and skill.name and skill.name ~= "" then names[#names + 1] = skill.name end
  end
  return table.concat(names, ", ")
end

function handlers.skill_monster(req)
  local beast = req.library == "beast"
  local want = lower(req.name)
  if want == "" then error("give the monster's name or id", 0) end
  local exact, partial = {}, {}
  for id in pairs(data.spectres) do
    local minion = data.minions[id]
    -- PoB's beast library lists beasts only
    if minion and (not beast or minion.monsterCategory == "Beast") then
      if lower(id) == want then return { monster = minionEntry(id) } end
      if lower(minion.name) == want then exact[#exact + 1] = id
      elseif lower(minion.name):find(want, 1, true) then partial[#partial + 1] = id end
    end
  end
  local found = #exact > 0 and exact or partial
  table.sort(found)
  if #found == 0 then
    error("PoB's " .. (beast and "beast" or "spectre") .. " library has no '" .. tostring(req.name)
          .. "' (find_spectres searches it)", 0)
  end
  if #found > 1 then
    for _, id in ipairs(req.known or {}) do
      for _, other in ipairs(found) do
        if id == other then return { monster = minionEntry(id) } end
      end
    end
    local lines = {}
    for i = 1, math.min(#found, 12) do
      local minion = data.minions[found[i]]
      lines[i] = found[i] .. " (" .. minion.name .. ": " .. skillNames(minion) .. ")"
    end
    error(#found .. " monsters match '" .. tostring(req.name) .. "'; give one of these ids: "
          .. table.concat(lines, "; ") .. (#found > 12 and "; ..." or ""), 0)
  end
  return { monster = minionEntry(found[1]) }
end

end
