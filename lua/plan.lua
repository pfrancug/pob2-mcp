-- pob2-mcp leveling plans and party play --------------------------------------
-- Data for leveling_plan and the Party tab tools, read from PoB's own objects on
-- hidden builds (what-if sessions or fresh hidden copies). Nothing on screen and
-- nothing of PoB's code is changed; every number is PoB's own.
--
-- Loaded by bridge.lua:  dofile(".../lua/plan.lua")(handlers, shared)
-- Commands: wi_links | wi_sockets | wi_level | wi_gem_groups | lvl_check | party_export | wi_party | banner_facts
------------------------------------------------------------------------------

return function(handlers, shared)

local session, pick, restore, buildMode, calculator, gemLevel =
  shared.session, shared.pick, shared.restore, shared.buildMode, shared.calculator, shared.gemLevel
local hidden = shared.hidden
-- PoB's full calculation, putting back charms PoB took off while a change lowered the
-- charm limit (bridge.lua wiFullCalc); plain BuildOutput with an older bridge
local fullCalc = shared.fullCalc or function(bm) bm.calcsTab:BuildOutput() end

-- A node the plan never orders: the class start, ascendancy passives and weapon-set
-- passives (paid from their own points) and quest reward passives (free, earned in the
-- campaign) stay as they are in the build.
local function fixedNode(node)
  return node.type == "ClassStart" or node.type == "AscendClassStart" or node.ascendancyName ~= nil
      or (node.allocMode or 0) ~= 0 or node.isFreeAllocate ~= nil
end

-- Gems of every socket group with PoB's level requirements: the character level at
-- which the gem can be used at level 1, and at the level the build has it.
local function gemList(bm)
  local out = {}
  for g, group in ipairs(bm.skillsTab.socketGroupList or {}) do
    for k, gem in ipairs(group.gemList or {}) do
      local ge = gem.gemData and gem.gemData.grantedEffect
      if ge and ge.levels then
        local lvl = tonumber(gem.level) or 1
        local first = ge.levels[1] and ge.levels[1].levelRequirement or 0
        local atLevel = ge.levels[lvl] and ge.levels[lvl].levelRequirement or nil
        out[#out + 1] = { group = g, slot = k, name = gem.nameSpec or gem.gemData.name, level = lvl,
                          support = ge.support and true or false, enabled = gem.enabled ~= false,
                          group_enabled = group.enabled ~= false,
                          usable_from = first, build_level_from = atLevel }
      end
    end
  end
  return out
end

local function itemList(bm)
  local out = {}
  local runes = bm.itemsTab.runeSlots or {}
  for name, slot in pairs(bm.itemsTab.slots or {}) do
    local item = not runes[name] and bm.itemsTab.items[slot.selItemId]
    if item then
      out[#out + 1] = { slot = name, name = item.name, level = item.requirements and item.requirements.level or 0 }
    end
  end
  table.sort(out, function(a, b) return a.slot < b.slot end)
  return out
end

-- The session's allocated passives with their allocated neighbours (PoB's node.linked),
-- for ordering the tree, plus the build's gems and items with their level requirements.
function handlers.wi_links(req)
  local sess = session(req)
  local bm = sess.bm
  local nodes = {}
  local second = bm.spec.tree and bm.spec.tree.secondaryAscendNameMap or {}
  for id, node in pairs(bm.spec.allocNodes) do
    if type(node) == "table" and node.id then
      local links = {}
      for _, other in ipairs(node.linked or {}) do
        if other.alloc then links[#links + 1] = other.id end
      end
      table.sort(links)
      nodes[#nodes + 1] = { id = node.id, name = node.dn or node.name, type = node.type,
                            fixed = fixedNode(node), ascendancy = node.ascendancyName ~= nil and node.type ~= "AscendClassStart"
                              and not second[node.ascendancyName],
                            weapon_set = (node.allocMode or 0) ~= 0, links = links }
    end
  end
  table.sort(nodes, function(a, b) return a.id < b.id end)
  return { nodes = nodes, level = bm.characterLevel, gems = gemList(bm), items = itemList(bm),
           class = bm.spec.curClassName, ascendancy = bm.spec.curAscendClassName }
end

-- The passive tree's jewel sockets in the session's build, with the jewel in each (its text as
-- PoB writes it). `fits`: PoB lets the jewel of `text` into the socket.
function handlers.wi_sockets(req)
  local bm = session(req).bm
  local tab, jewel, out = bm.itemsTab, nil, {}
  if req.text then
    jewel = new("Item"):Item(req.text)
    if not jewel or not jewel.base then error("PoB could not read this item text", 0) end
  end
  for id, node in pairs(bm.spec.nodes) do
    local slot = type(node) == "table" and node.type == "Socket" and tab.slots["Jewel " .. tostring(id)]
    if slot then
      local item = tab.items[bm.spec.jewels[id] or 0]
      out[#out + 1] = { node = id, slot = slot.slotName, allocated = node.alloc and true or false,
                        item = item and item.name or nil, text = item and item:BuildRaw() or nil,
                        fits = not jewel or (tab:IsItemValidForSlot(jewel, slot.slotName) and true or false) }
    end
  end
  table.sort(out, function(a, b) return a.node < b.node end)
  return { sockets = out, jewel = jewel and { name = jewel.name, type = jewel.type } or nil }
end

-- PoB's gem group limit for the session's build: how many groups PoB counts against it,
-- how many are allowed, and which groups are counted. PoB's own count
-- (SkillsTab:UpdateGlobalGemCountAssignments) is taken with each group switched off in
-- turn, so which groups count stays PoB's decision.
function handlers.wi_gem_groups(req)
  local sess = session(req)
  local visible = buildMode()
  local bm = sess.bm
  local tab = bm.skillsTab
  local function count()
    tab:UpdateGlobalGemCountAssignments()
    return GlobalGemAssignments["GemGroupCount"] or 0
  end
  local total, counted = count(), {}
  for i, group in ipairs(tab.socketGroupList or {}) do
    if group.enabled then
      group.enabled = false
      local ok, without = pcall(count)
      group.enabled = true
      if ok and without < total then counted[#counted + 1] = i end
    end
  end
  local env = bm.calcsTab.mainEnv
  local allowed = env and env.modDB:Sum("BASE", nil, "SkillSlots")
  -- the count is global in PoB: give it back to the build on screen
  restore(visible)
  if visible and visible.skillsTab then pcall(visible.skillsTab.UpdateGlobalGemCountAssignments, visible.skillsTab) end
  return { count = total, allowed = allowed, counted = counted,
           granted = shared.countedGranted and shared.countedGranted(bm) or nil }
end

-- The character level PoB's top bar asks for the tree as it is now ("Required Level",
-- Build.lua EstimatePlayerProgress: points used, quest points per act, extra points).
-- PoB sets that level itself when its level is in auto mode; the caller puts the
-- level back.
local function requiredLevel(bm)
  bm.characterLevelAutoMode = true
  local ok, err = pcall(bm.EstimatePlayerProgress, bm)
  if not ok then error("PoB could not work out the required level: " .. tostring(err), 0) end
  return bm.characterLevel
end

-- PoB's required level for the session's tree as it is, and the points used. The level is
-- put back, so the session's numbers do not change. Ascendancy points are PoB's count too.
function handlers.wi_level(req)
  local sess = session(req)
  local bm = sess.bm
  local auto, level = bm.characterLevelAutoMode, bm.characterLevel
  local ok, need = pcall(requiredLevel, bm)
  bm.characterLevelAutoMode, bm.characterLevel = auto, level
  pcall(function() bm.controls.characterLevel:SetText(level) end)
  bm.configTab:BuildModList()
  if not ok then error(need, 0) end
  local used, ascendancy = bm.spec:CountAllocNodes()
  return { required_level = need, points_used = used, ascendancy_points = ascendancy }
end

-- PoB's full calculation of the build at an earlier character level: a fresh hidden
-- copy of `xml` with the level set, the passives in `remove` taken out, each gem at the
-- highest of its levels (up to the build's own) whose requirement the level meets (a gem
-- whose level 1 needs more is switched off) and items that need a higher level taken off.
-- `export` adds that copy as XML, for a what-if session at that level.
function handlers.lvl_check(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local L = tonumber(req.level)
  if not L or L < 1 or L > 100 then error("level must be 1 to 100", 0) end
  local visible = buildMode()
  local bm = hidden("pob2-mcp-level", req.xml)
  local lowered, disabled, removedItems = {}, {}, {}
  local ok, err = pcall(function()
    local spec = bm.spec
    for _, id in ipairs(req.remove or {}) do
      local node = spec.nodes[tonumber(id)]
      if node and node.alloc then spec:DeallocNode(node) end
    end
    bm.characterLevel = L
    bm.characterLevelAutoMode = false
    pcall(function() bm.controls.characterLevel:SetText(L) end)
    if req.gems ~= false then
      for g, group in ipairs(bm.skillsTab.socketGroupList or {}) do
        for k, gem in ipairs(group.gemList or {}) do
          local ge = gem.gemData and gem.gemData.grantedEffect
          if ge and ge.levels and gem.enabled ~= false then
            local first = ge.levels[1] and ge.levels[1].levelRequirement or 0
            local name = gem.nameSpec or gem.gemData.name
            if first > L then
              gem.enabled = false
              disabled[#disabled + 1] = { group = g, slot = k, name = name, usable_from = first }
            else
              local was = tonumber(gem.level) or 1
              local now = gemLevel(bm, gem.gemData, was)
              if now < was then
                gem.level = now
                lowered[#lowered + 1] = { group = g, slot = k, name = name, from = was, to = now }
              end
            end
          end
        end
      end
    end
    if req.items ~= false then
      local runes = bm.itemsTab.runeSlots or {}
      for name, slot in pairs(bm.itemsTab.slots or {}) do
        local item = not runes[name] and bm.itemsTab.items[slot.selItemId]
        local need = item and item.requirements and item.requirements.level or 0
        if item and need > L then
          slot:SetSelItemId(0)
          removedItems[#removedItems + 1] = { slot = name, name = item.name, level = need }
        end
      end
      bm.itemsTab:PopulateSlots()
      table.sort(removedItems, function(a, b) return a.slot < b.slot end)
    end
    bm.configTab:BuildModList()
    for _, group in ipairs(bm.skillsTab.socketGroupList or {}) do
      pcall(function() bm.skillsTab:ProcessSocketGroup(group) end)
    end
    bm.calcsTab:BuildOutput()
  end)
  restore(visible)
  if not ok then error(err, 0) end
  local used = bm.spec:CountAllocNodes()
  return { xml = req.export and bm:SaveDB("code") or nil, stats = pick(bm.calcsTab.mainOutput, req.fields), level = bm.characterLevel, points_used = used,
           gems_lowered = lowered, gems_off = disabled, items_off = removedItems }
end

-- What a build gives its party, as PoB exports a support character ("Export Support" in
-- the Import/Export tab): a hidden copy is calculated with exporting switched on and each
-- section is read with PartyTab:exportBuffs, the text PoB writes into the build file and
-- another build's Party tab imports. `fields` adds the build's own numbers (`stats`),
-- `flags` what PoB warns about for it (lua/checks.lua).
local SECTIONS = {
  { "PlayerMods", "PartyMemberStats" }, { "Aura", "Aura" }, { "Curse", "Curse" },
  { "Warcry", "Warcry Skills" }, { "Link", "Link Skills" },
  { "EnemyConditions", "EnemyConditions" }, { "EnemyMods", "EnemyMods" },
}

function handlers.party_export(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local visible = buildMode()
  local bm = hidden("pob2-mcp-party", req.xml)
  local sections, buffs, curseLimit, flags = {}, {}, nil, nil
  local ok, err = pcall(function()
    bm.partyTab.enableExportBuffs = true
    fullCalc(bm)
    if req.flags and shared.flags then flags = shared.flags(bm) end
    local exports = bm.partyTab.buffExports or {}
    curseLimit = tonumber(exports.CurseLimit)
    for _, kind in ipairs({ "Aura", "Curse", "Warcry", "Link" }) do
      for name, buff in pairs(exports[kind] or {}) do
        if type(buff) == "table" and name ~= "extraAura" and name ~= "otherEffects" and buff.effectMult then
          buffs[#buffs + 1] = { kind = kind, name = name, effect_percent = buff.effectMult * 100,
                                mark = buff.isMark or nil, modifiers = buff.modList and #buff.modList or 0 }
        end
      end
    end
    table.sort(buffs, function(a, b) return a.kind == b.kind and a.name < b.name or a.kind < b.kind end)
    for _, s in ipairs(SECTIONS) do
      local text = bm.partyTab:exportBuffs(s[1])
      if text and text ~= "" then sections[#sections + 1] = { name = s[2], text = text } end
    end
  end)
  restore(visible)
  if not ok then error(err, 0) end
  return { sections = sections, buffs = buffs, curse_limit = curseLimit, flags = flags,
           stats = req.fields and pick(bm.calcsTab.mainOutput, req.fields) or nil }
end

-- Fill a hidden build's Party tab with `sections`, replacing what it imported: PoB's own
-- "Rebuild All" (new empty lists) and then its loader for the build file's <Party> part.
local function setParty(bm, sections)
  local tab = bm.partyTab
  tab.actor = { Aura = {}, Curse = {}, Warcry = {}, Link = {}, modDB = new("ModDB"):ModDB(), output = {} }
  tab.actor.modDB.actor = tab.actor
  tab.enemyModList = new("ModList"):ModList()
  local text = {}
  for _, s in ipairs(sections or {}) do text[s.name] = s.text end
  local xml = { elem = "Party", attrib = {} }
  for _, s in ipairs(SECTIONS) do
    xml[#xml + 1] = { elem = "ImportedBuffs", attrib = { name = s[2] }, text[s[2]] or "" }
  end
  tab:Load(xml)
end

-- How strong PoB makes each banner of a build, for src/pob2_mcp/banners.py: the increases and
-- multipliers it applies to the banner's aura, and for one in Enduring Legacy the "less aura
-- magnitude" PoB's data has for the skill's level (`legacy_more`), which PoB does not apply.
local LEGACY, LEGACY_STAT = "SupportEnduringLegacyReservationPlayer", "enduring_legacy_aura_effect_+%_final"

-- Is a banner in Enduring Legacy, and how much weaker (percent) that makes it beyond what PoB
-- counts: PoB 0.28 applies the weakness itself (a statMap on the support), 0.27 only lists it.
local function legacyMore(skill)
  for _, effect in ipairs(skill.effectList or {}) do
    local granted = effect.grantedEffect
    if granted and granted.id == LEGACY then
      local set = granted.statSets and granted.statSets[1]
      if set and set.statMap and set.statMap[LEGACY_STAT] then return true, 0 end
      local level = set and set.levels and set.levels[effect.level]
      for i, stat in ipairs(set and set.stats or {}) do
        if stat == LEGACY_STAT and level then return true, level[i] end
      end
      return true, nil
    end
  end
  return false, nil
end

function handlers.banner_facts(req)
  if type(req.xml) ~= "string" or #req.xml < 20 then error("xml parameter missing") end
  local visible = buildMode()
  local bm = hidden("pob2-mcp-banners", req.xml)
  local banners, planted = {}, false
  local ok, err = pcall(function()
    fullCalc(bm)
    planted = bm.configTab.input.bannerPlanted and true or false
    local number = {}
    for i, group in ipairs(bm.skillsTab.socketGroupList or {}) do number[group] = i end
    for _, skill in ipairs(bm.calcsTab.mainEnv.player.activeSkillList or {}) do
      if skill.skillTypes[SkillType.Banner] and skill.skillTypes[SkillType.Aura] then
        local mods, cfg = skill.skillModList, skill.skillCfg
        local legacy, more = legacyMore(skill)
        if legacy and not more then
          error("PoB's data no longer says how much weaker Enduring Legacy's banners are", 0)
        end
        banners[#banners + 1] = {
          name = skill.activeEffect.grantedEffect.name, group = number[skill.socketGroup],
          legacy = legacy, legacy_more = more,
          aura_inc = mods:Sum("INC", cfg, "AuraEffect"), aura_more = mods:More(cfg, "AuraEffect"),
          magnitude_inc = mods:Sum("INC", cfg, "Magnitude"), magnitude_more = mods:More(cfg, "Magnitude"),
        }
      end
    end
  end)
  restore(visible)
  if not ok then error(err, 0) end
  return { banners = banners, planted = planted }
end

-- PoB's full calculation of the session's build with `sections` (party_export's text) in
-- its Party tab. `curse_limit`: how many curses the enemy can have, set as a modifier to
-- PoB's EnemyCurseLimit for this calculation only. Returns the numbers and the curses and
-- marks PoB put on the enemy (`party`: from the Party tab). The session keeps the party.
function handlers.wi_party(req)
  local sess = session(req)
  local visible = buildMode()
  local bm = sess.bm
  local want = tonumber(req.curse_limit)
  local stats, limit
  local curses = {}
  local ok, err = pcall(function()
    setParty(bm, req.sections)
    local function calculate(extra)
      bm.configTab:BuildModList()
      if extra ~= 0 then bm.configTab.modList:NewMod("EnemyCurseLimit", "BASE", extra, "Custom:pob2-mcp") end
      if wipeGlobalCache then wipeGlobalCache() end  -- nothing calculated with another party
      fullCalc(bm)
      return tonumber(bm.calcsTab.mainOutput.EnemyCurseLimit) or 0
    end
    local extra = want and sess.partyCurses or 0
    limit = calculate(extra)
    if want and limit ~= want then
      extra = extra + want - limit
      limit = calculate(extra)
      if limit ~= want then
        error("PoB takes this build's curse limit from something else (" .. limit .. "), so it cannot be set", 0)
      end
      sess.partyCurses = extra
    end
    stats = pick(bm.calcsTab.mainOutput, req.fields)
    for _, curse in ipairs(bm.calcsTab.mainEnv.curseSlots or {}) do
      curses[#curses + 1] = { name = curse.name, mark = curse.isMark and true or false,
                              party = curse.fromPlayer == nil }
    end
  end)
  bm.configTab:BuildModList()
  restore(visible)
  if not ok then error(err, 0) end
  return { stats = stats, curse_limit = limit, curses = curses }
end

-- lua/sets.lua (set_manage, set_class, set_loadout), from this file's folder
local source = debug.getinfo(1, "S").source
dofile((source:match("^@(.*[/\\])") or "") .. "sets.lua")(handlers, shared)

end
