-- pob2-mcp lookups ------------------------------------------------------------
-- Read-only searches over the game data Path of Building already has loaded:
-- gems, uniques, item mods and the passive tree. Nothing is copied to disk;
-- every answer comes from PoB's own tables in memory (data.gems,
-- main.uniqueDB, data.itemMods, the tree of the open build).
--
-- Loaded by bridge.lua, which passes its handler table in:
--   dofile(".../lua/lookup.lua")(handlers, shared)
-- Commands: look_gems | look_gem | look_uniques | look_bases | look_mods | look_passives | look_taken | look_unread |
--           look_path | look_route | look_anoints | look_spares | look_crafts | look_spectres | look_spectre | look_config | look_quests | look_runes | look_weapon_set | look_warnings | look_breakdown | set_list | set_switch | code_encode | code_decode | code_site | and tabs.lua, sources.lua
------------------------------------------------------------------------------

return function(handlers, shared)

local function lower(s) return tostring(s or ""):lower() end

-- Every word of the query must appear somewhere in the haystack.
local function matches(query, ...)
  local q = lower(query)
  if q == "" then return true end
  local hay = lower(table.concat({ ... }, "\n"))
  for word in q:gmatch("%S+") do
    if not hay:find(word, 1, true) then return false end
  end
  return true
end

local function limitOf(req, default)
  local n = tonumber(req.limit) or default
  if n < 1 then n = 1 end
  -- the ranking tools ask for whole lists (req.rank); everything else stays small
  local cap = req.rank and 5000 or 200
  if n > cap then n = cap end
  return n
end

-- Rows to skip before the first one returned (paging).
local function offsetOf(req)
  return math.max(0, math.floor(tonumber(req.offset) or 0))
end

-- One page of a full list.
local function page(list, req, default)
  local offset, out = offsetOf(req), {}
  for i = offset + 1, math.min(offset + limitOf(req, default), #list) do out[#out + 1] = list[i] end
  return out
end

local function plain(text)
  if type(text) == "function" then
    local ok, value = pcall(text)
    text = ok and value or ""
  end
  return (tostring(text or ""):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

local function sortedKeys(t)
  local keys = {}
  for k in pairs(t) do keys[#keys + 1] = k end
  table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
  return keys
end

local function buildMode()
  return main and main.modes and main.modes["BUILD"] or nil
end

-- The open build's tree spec (nil when no build is open).
local function openSpec()
  local bm = buildMode()
  return bm and bm.spec or nil
end

local function currentTree()
  local spec = openSpec()
  if spec and spec.tree then return spec.tree end
  if main and main.tree then
    if latestTreeVersion and main.tree[latestTreeVersion] then return main.tree[latestTreeVersion] end
    for _, tree in pairs(main.tree) do return tree end
  end
  error("Path of Building has no passive tree loaded")
end

-- ---------------------------------------------------------------- gems ----

local skillTypeNames
local function typeNames(types)
  if type(types) ~= "table" then return nil end
  if not skillTypeNames and type(SkillType) == "table" then
    skillTypeNames = {}
    for name, id in pairs(SkillType) do skillTypeNames[id] = name end
  end
  local out = {}
  if type(types[1]) == "number" then
    -- a list (support requirements), possibly with AND/OR/NOT entries: keep the order.
    -- A skill's own types are a set ({ [id] = true }), which `#` can also count.
    for _, id in ipairs(types) do
      out[#out + 1] = (skillTypeNames and skillTypeNames[id]) or tostring(id)
    end
    return out
  end
  for id, on in pairs(types) do
    if on then out[#out + 1] = (skillTypeNames and skillTypeNames[id]) or tostring(id) end
  end
  table.sort(out)
  return out
end

-- What PoB's gem tooltip says a skill does at a level: its own stats for each stat set,
-- turned into text by PoB's stat describer. `actorLevel` is the monster level of a
-- minion's skill; gems take theirs from the level. `not_counted` holds the lines PoB's gem
-- tooltip shows as unsupported: it has no rule for their stat (PoB's own test).
local function statLines(effect, level, quality, actorLevel)
  local sets = {}
  for _, statSet in ipairs(effect.statSets or {}) do
    local ok, lines = pcall(function()
      local stats = calcLib.buildSkillInstanceStats(
        { level = level, quality = quality or 0, actorLevel = actorLevel }, effect, statSet)
      local descriptions, lineMap = data.describeStats(stats, statSet.statDescriptionScope)
      local out, missing = {}, {}
      for _, line in ipairs(descriptions) do
        out[#out + 1] = plain(line)
        local stat = (lineMap or {})[line]
        if not (stat and ((statSet.statMap or {})[stat] or (data.skillStatMap or {})[stat])) then
          missing[#missing + 1] = plain(line)
        end
      end
      return { lines = out, not_counted = missing[1] and missing or nil }
    end)
    local level1 = statSet.levels and (statSet.levels[level] or statSet.levels[1]) or {}
    sets[#sets + 1] = {
      name = statSet.label, lines = ok and lines.lines or nil, not_counted = ok and lines.not_counted or nil,
      could_not_describe = not ok and tostring(lines) or nil,
      attack_damage_percent = level1.baseMultiplier and math.floor(level1.baseMultiplier * 100 + 0.5) or nil,
      crit_chance = level1.critChance,
    }
  end
  return sets
end

-- The numbers PoB keeps for one level of a skill (cost, cooldown, level requirement, ...).
local function levelValues(effect, level)
  local out = {}
  for key, value in pairs(effect.levels and effect.levels[level] or {}) do
    if type(key) == "string" and (type(value) == "number" or key == "cost") then out[key] = value end
  end
  return out
end

local function gemSummary(gem)
  local effect = gem.grantedEffect or {}
  return {
    name = gem.name,
    id = gem.id,
    type = gem.gemType,
    support = effect.support and true or false,
    tags = gem.tagString,
    max_level = tonumber(gem.naturalMaxLevel),
    tier = tonumber(gem.Tier),
    families = effect.support and effect.gemFamily or nil,
    lineage = effect.isLineage and true or nil,
    -- a skill that stays on and holds back part of a pool, Spirit for most
    reserves = SkillType and effect.skillTypes and effect.skillTypes[SkillType.HasReservation] and true or nil,
    -- the gem's share of each attribute requirement, not points: see gem_info's `level`
    attribute_percent = { str = tonumber(gem.reqStr), dex = tonumber(gem.reqDex), int = tonumber(gem.reqInt) },
    weapons = gem.weaponRequirements,
  }
end

local function findGem(name)
  if type(name) ~= "string" or name == "" then error("give a gem name") end
  if data.gems[name] then return data.gems[name] end
  local want = lower(name)
  -- PoB has gems that share a name ("Spark" is also a skill a unique triggers): the plain gem's
  -- variantId is its name without spaces, and the first in order otherwise
  local plain, same = want:gsub("[^%w]", ""), nil
  for _, key in ipairs(sortedKeys(data.gems)) do
    local gem = data.gems[key]
    if lower(gem.id) == want or lower(gem.variantId) == want then return gem end
    if lower(gem.name) == want and (not same or lower(gem.variantId) == plain and lower(same.variantId) ~= plain) then
      same = gem
    end
  end
  if same then return same end
  local candidates = {}
  for _, gem in pairs(data.gems) do
    if lower(gem.name):find(want, 1, true) then candidates[#candidates + 1] = gem.name end
  end
  table.sort(candidates)
  if #candidates == 1 then return findGem(candidates[1]) end
  if #candidates > 0 then
    error("several gems match '" .. name .. "': " .. table.concat(candidates, ", ", 1, math.min(#candidates, 15)))
  end
  error("no gem named '" .. name .. "'")
end

function handlers.look_gems(req)
  local wantSupport = req.support
  local out, total = {}, 0
  for _, key in ipairs(sortedKeys(data.gems)) do
    local gem = data.gems[key]
    local effect = gem.grantedEffect or {}
    local isSupport = effect.support and true or false
    if (wantSupport == nil or wantSupport == isSupport)
        and matches(req.query, gem.name, gem.tagString, gem.gemType, req.in_description and effect.description or "") then
      total = total + 1
      out[#out + 1] = gemSummary(gem)
    end
  end
  table.sort(out, function(a, b) if a.name ~= b.name then return a.name < b.name end return tostring(a.id) < tostring(b.id) end)
  return { total = total, gems = page(out, req, 30) }
end

function handlers.look_gem(req)
  local gem = findGem(req.name)
  local effect = gem.grantedEffect or {}
  local info = gemSummary(gem)
  info.description = effect.description
  info.cast_time = effect.castTime
  info.skill_types = typeNames(effect.skillTypes)
  if effect.support then
    info.supports_skill_types = typeNames(effect.requireSkillTypes)
    info.excludes_skill_types = typeNames(effect.excludeSkillTypes)
  end
  local levels = 0
  if type(effect.levels) == "table" then for _ in pairs(effect.levels) do levels = levels + 1 end end
  info.levels_known = levels
  local extra = {}
  for _, other in ipairs(gem.additionalGrantedEffects or {}) do
    if type(other) == "table" and other.name then extra[#extra + 1] = other.name end
  end
  if #extra > 0 then info.also_grants = extra end
  local level = math.floor(tonumber(req.level) or 0)
  if level > 0 then
    if not (effect.levels and effect.levels[level]) then
      error(gem.name .. " has no level " .. level .. " in PoB's data (it has 1 to " .. levels .. ")", 0)
    end
    local quality = math.max(0, tonumber(req.quality) or 0)
    local at = levelValues(effect, level)
    at.level, at.quality = level, quality
    local needed = at.levelRequirement
    if needed then
      local supp = effect.support and true or false
      at.requires = { str = calcLib.getGemStatRequirement(needed, gem.reqStr, supp),
                      dex = calcLib.getGemStatRequirement(needed, gem.reqDex, supp),
                      int = calcLib.getGemStatRequirement(needed, gem.reqInt, supp) }
    end
    at.stats = statLines(effect, level, quality)
    -- what the gem's other skills do, at the same gem level
    for _, other in ipairs(gem.additionalGrantedEffects or {}) do
      if type(other) == "table" and other.name and other.levels then
        at.also_grants = at.also_grants or {}
        at.also_grants[#at.also_grants + 1] = { name = other.name, description = other.description,
          stats = statLines(other, other.levels[level] and level or 1, quality) }
      end
    end
    info.at_level = at
  end
  return { gem = info }
end

-- ------------------------------------------------------------- uniques ----

local function activeLines(item, lines)
  local out = {}
  for _, line in ipairs(lines or {}) do
    -- PoB's own test: the line belongs to the selected version, variant and base
    if line.line and item:CheckModLineVariant(line) then out[#out + 1] = line.line end
  end
  return out
end

local function uniqueSummary(item, full)
  local req = item.requirements or {}
  local info = {
    name = item.title or item.name,
    base = item.baseName,
    type = item.type,
    level = tonumber(req.level),
    implicits = activeLines(item, item.implicitModLines),
    mods = activeLines(item, item.explicitModLines),
  }
  if full then
    info.requires = { str = req.str, dex = req.dex, int = req.int }
    local variants = {}
    for i, name in ipairs(item.variantList or {}) do variants[i] = name end
    if #variants > 0 then info.variants = variants; info.current_variant = variants[item.variant] end
    local text = item.raw or ""
    if not text:find("^Rarity:") then text = "Rarity: UNIQUE\n" .. text end
    info.text = text
  end
  return info
end

-- Item kinds PoB sorts another way from version to version, by the tag their bases keep: 0.28
-- split the type Shield into Buckler, Targe, Crest Shield and Tower Shield, and took Quarterstaff
-- (before: Staff with the sub type Warstaff) out of Staff.
local KIND_TAGS = { shield = "shield", buckler = "buckler", targe = "targe", ["crest shield"] = "crest",
                    quarterstaff = "warstaff", warstaff = "warstaff" }

local function isKind(base, wanted)
  local tag = KIND_TAGS[wanted]
  return tag ~= nil and base ~= nil and base.tags ~= nil and base.tags[tag] == true
end

function handlers.look_uniques(req)
  local list = main.uniqueDB and main.uniqueDB.list
  if type(list) ~= "table" then error("Path of Building's unique list is not loaded") end
  if main.uniqueDB.loading then
    error("Path of Building is still loading its unique items (it does this in the background after starting); try again in a few seconds")
  end
  local out, total = {}, 0
  local limit, offset = limitOf(req, 20), offsetOf(req)
  for _, key in ipairs(sortedKeys(list)) do
    local item = list[key]
    local typeOk = not req.slot or lower(item.type):find(lower(req.slot), 1, true)
        or lower(item.baseName):find(lower(req.slot), 1, true) or isKind(item.base, lower(req.slot))
    if typeOk then
      local text = req.in_mods == false and "" or table.concat(activeLines(item, item.explicitModLines), "\n")
      if matches(req.query, item.title, item.baseName, item.type, text) then
        total = total + 1
        if total > offset and #out < limit then out[#out + 1] = uniqueSummary(item, req.full) end
      end
    end
  end
  return { total = total, uniques = out }
end

-- --------------------------------------------------------------- bases ----

local function numbers(t)
  if type(t) ~= "table" then return nil end
  local out = {}
  for key, value in pairs(t) do
    if type(value) == "number" then out[key] = value end
  end
  return next(out) and out or nil
end

function handlers.look_bases(req)
  if type(data.itemBases) ~= "table" then error("Path of Building's item bases are not loaded", 0) end
  local wanted = lower(req.type)
  local found = {}
  for id, base in pairs(data.itemBases) do
    local kind, sub = lower(base.type), lower(base.subType)
    if not base.hidden
        and (wanted == "" or kind == wanted or sub == wanted or kind .. " " .. sub == wanted
             or isKind(base, wanted))
        and matches(req.query, base.name, base.type, base.subType, base.implicit) then
      found[#found + 1] = { base = base, id = id, type = tostring(base.type), sub = tostring(base.subType or ""),
                            level = tonumber(base.req and base.req.level) or 0 }
    end
  end
  table.sort(found, function(a, b)
    if a.type ~= b.type then return a.type < b.type end
    if a.sub ~= b.sub then return a.sub < b.sub end
    if a.level ~= b.level then return a.level < b.level end
    if a.base.name ~= b.base.name then return a.base.name < b.base.name end
    return a.id < b.id
  end)
  local out = {}
  for i, entry in ipairs(page(found, req, 30)) do
    local base = entry.base
    out[i] = { name = base.name, type = base.type, sub_type = base.subType, requires = numbers(base.req),
               armour = numbers(base.armour), weapon = numbers(base.weapon), implicit = base.implicit,
               spirit = tonumber(base.spirit), charm_slots = tonumber(base.charmLimit),
               socket_limit = tonumber(base.socketLimit) }
  end
  return { total = #found, bases = out }
end

-- ---------------------------------------------------------------- mods ----

local function modText(mod)
  local lines = {}
  for i = 1, 20 do
    if mod[i] == nil then break end
    lines[#lines + 1] = tostring(mod[i])
  end
  return table.concat(lines, " / ")
end

local function modItemTypes(mod)
  local out, never, pending = {}, {}, {}
  for i, key in ipairs(mod.weightKey or {}) do
    local weight = (mod.weightVal or {})[i]
    if weight and weight > 0 then
      out[#out + 1] = key
      for _, name in ipairs(pending) do never[#never + 1] = name end
      pending = {}
    else
      -- the first key an item has decides, so a 0 here rules the item out for the keys after it
      pending[#pending + 1] = key
    end
  end
  return out, never
end

-- Names people use for item types that PoB calls something else.
local TYPE_NAMES = { quarterstaff = "warstaff", helm = "helmet", chest = "body armour", body = "body armour",
                     ["chest armour"] = "body armour", necklace = "amulet" }

-- PoB's bases of the item type a caller named, with those that allow the same mods put
-- together: { { tags, pool (the mod list PoB offers for them), base, name (the first), names } }, and how
-- many bases there are. The name is an item type, a sub type, a base or one of PoB's tags.
local function basesOf(wanted)
  local text = lower(wanted):gsub("[_%-]", " "):gsub("armor", "armour"):gsub("^%s+", ""):gsub("%s+$", "")
  local function find(name)
    name = TYPE_NAMES[name] or name
    local tag = name:gsub(" ", "_")
    local levels = { {}, {}, {} }
    for id, base in pairs(data.itemBases) do
      local baseName = base.name or id
      local kind, sub, tags = lower(base.type), lower(base.subType or ""), base.tags or {}
      if not tags.demigods then
        local level
        if lower(baseName) == name then level = 1
        -- PoB files quarterstaves under Staff
        elseif kind == name and not (name == "staff" and sub == "warstaff") then level = 2
        elseif sub ~= "" and (sub == name or sub .. " " .. kind == name or kind .. " " .. sub == name)
            or tags[tag] and tag ~= "default" then level = 3 end
        if level then table.insert(levels[level], { name = baseName, base = base }) end
      end
    end
    for level = 1, 3 do if #levels[level] > 0 then return levels[level] end end
  end
  local found = find(text) or find((text:gsub("s$", "")))
  if not found then return nil end
  table.sort(found, function(a, b) return a.name < b.name end)
  -- one entry per base name: PoB lists a base again for its runeforged and other versions
  local names, distinct = {}, 0
  for _, entry in ipairs(found) do
    if not names[entry.name] then names[entry.name] = true; distinct = distinct + 1 end
  end
  local groups, byKey = {}, {}
  for _, entry in ipairs(found) do
    local base, tags = entry.base, {}
    for key in pairs(base.tags or {}) do tags[#tags + 1] = key end
    table.sort(tags)
    local pool = itemLib.getAffixPool(base)
    local key = base.type .. "|" .. tostring(pool) .. "|" .. table.concat(tags, ",")
    if not byKey[key] then
      byKey[key] = { tags = base.tags or {}, pool = pool, base = base, names = {},
                     name = entry.name }
      groups[#groups + 1] = byKey[key]
    end
    byKey[key].names[entry.name] = true
  end
  return groups, distinct
end

-- Can this mod spawn on a base with these tags? The first of its keys the base has decides
-- (Item.lua GetModSpawnWeight).
local function spawnsOn(mod, tags)
  for i, key in ipairs(mod.weightKey or {}) do
    if tags[key] then return ((mod.weightVal or {})[i] or 0) > 0 end
  end
  return false
end

-- Runes, soul cores and idols: data.itemMods.Runes is { name = { slot type = mod } }, one
-- mod per kind of item it goes into, with `bonded` lines on the side.
local function runeText(mod)
  local lines = {}
  for i = 1, 20 do
    if mod[i] == nil then break end
    lines[#lines + 1] = tostring(mod[i])
  end
  for _, line in ipairs(mod.bonded or {}) do lines[#lines + 1] = "Bonded: " .. tostring(line) end
  return table.concat(lines, " / ")
end

local function runeRows()
  local rows = {}
  local runes = data.itemMods.Runes or {}
  for _, name in ipairs(sortedKeys(runes)) do
    for _, slot in ipairs(sortedKeys(runes[name])) do
      local mod = runes[name][slot]
      rows[#rows + 1] = { id = name, list = "Runes", text = runeText(mod), affix = mod.type,
                          level = tonumber(mod.levelReq), item_types = { slot }, limit = tonumber(mod.limit) }
    end
  end
  return rows
end

function handlers.look_mods(req)
  local groups = data.itemMods
  local kinds = {}
  if req.kind then
    local found
    for name in pairs(groups) do if lower(name) == lower(req.kind) then found = name end end
    if not found then error("no mod list called '" .. tostring(req.kind) .. "'; there are: " .. table.concat(sortedKeys(groups), ", ")) end
    kinds = { found }
  else
    kinds = { "Item", "Jewel", "Flask", "Charm", "Runes", "Corruption", "Desecrated" }
  end
  local out, total = {}, 0
  local limit, offset = limitOf(req, 30), offsetOf(req)
  -- PoB gives these no spawn weight, so their item types come from elsewhere: hand-wrap
  -- mods only go on Fists of Stone (PoB's item reader); for alloys PoB records none.
  local wantedType = req.item_type and lower(req.item_type)
  local unplaced = 0
  local wraps = wantedType and (wantedType == "fists of stone" or wantedType:find("^hand ?wraps?$")) and true or false
  local bases, baseCount, pools, runeTypes = {}, 0, {}, {}
  if wantedType and not wraps then
    bases, baseCount = basesOf(wantedType)
    if not bases then
      local types = {}
      for _, base in pairs(data.itemBases) do types[base.type] = true end
      error("PoB has no item type, base or tag called '" .. tostring(req.item_type) .. "'; item types are: "
            .. table.concat(sortedKeys(types), ", "), 0)
    end
    for _, base in pairs(data.itemBases) do pools[itemLib.getAffixPool(base)] = true end
    -- PoB's own rule for the runes an item takes ("armour" and "boots", "weapon" and "bow", ...)
    local probe = new("Item")
    for _, group in ipairs(bases) do
      probe.base = group.base
      for _, slot in pairs({ probe:GetSocketedAugmentTypes() }) do if slot then runeTypes[slot] = true end end
    end
  end
  local function add(row)
    total = total + 1
    if total > offset and #out < limit then out[#out + 1] = row end
  end
  for _, kind in ipairs(kinds) do
    local mods = kind ~= "Runes" and groups[kind] or {}
    if kind == "Runes" then
      for _, row in ipairs(runeRows()) do
        if (not req.affix or lower(row.affix) == lower(req.affix))
            and (not wantedType or runeTypes[lower(row.item_types[1])])
            and matches(req.query, row.text, row.id, row.affix) then
          add(row)
        end
      end
    end
    for _, id in ipairs(sortedKeys(mods)) do
      local mod = mods[id]
      local text = modText(mod)
      local itemTypes, neverOn = modItemTypes(mod)
      local handWrap = id:find("^HandWraps") ~= nil
      local alloy = id:find("^Alloy") ~= nil and #itemTypes == 0
      if handWrap then itemTypes = { "Fists of Stone" } end
      local typeOk = not req.affix or lower(mod.type) == lower(req.affix)
      local slotOk, fits, fitting = true, 0, {}
      if wantedType then
        if handWrap or wraps then
          slotOk = handWrap and wraps
        else
          for _, group in ipairs(bases) do
            -- a list PoB offers for some item types only (jewels, flasks, ...) stays with them
            if (not pools[mods] or group.pool == mods) and spawnsOn(mod, group.tags) then
              for name in pairs(group.names) do
                if not fitting[name] then fitting[name] = true; fits = fits + 1 end
              end
            end
          end
          slotOk = fits > 0
        end
      end
      if alloy and wantedType and typeOk and matches(req.query, text, mod.affix, mod.group) then
        unplaced = unplaced + 1
      end
      if typeOk and slotOk and matches(req.query, text, mod.affix, mod.group) then
        add({
          id = id, list = kind, text = text, affix_name = mod.affix, affix = mod.type,
          level = tonumber(mod.level), group = mod.group, item_types = itemTypes,
          not_on = not handWrap and #neverOn > 0 and neverOn or nil,
          only_some_bases = fits > 0 and fits < baseCount and { count = fits, of = baseCount, such_as = { unpack(sortedKeys(fitting), 1, 3) } } or nil,
          item_type_unknown = alloy or nil,
        })
      end
    end
  end
  return { total = total, mods = out, alloy_mods_left_out = unplaced > 0 and unplaced or nil }
end

-- ------------------------------------------------------------- passives ----

local SKIP_TYPES = { OnlyImage = true, ClassStart = true, AscendClassStart = true }

local function nodeInfo(node, spec)
  local info = {
    id = node.id,
    name = node.dn or node.name,
    type = node.type,
    stats = node.sd,
    ascendancy = node.ascendancyName,
    attribute = node.isAttribute or nil,
    quest_reward = node.isQuestReward or nil,
  }
  local live = spec and spec.nodes and spec.nodes[node.id]
  if live then
    info.allocated = live.alloc and true or false
    if live.alloc then
      -- the open build's own copy: the option chosen for a pick-one passive or an
      -- attribute passive, and what a jewel turned the passive into
      info.name = live.dn or info.name
      info.stats = live.sd or info.stats
      if info.name ~= (node.dn or node.name) then info.tree_name = node.dn or node.name end
      if (live.allocMode or 0) ~= 0 then info.weapon_set = live.allocMode end
      -- costs no passive point (PassiveSpec:CountAllocNodes leaves these out)
      if live.isFreeAllocate ~= nil and not live.isOnlyWeaponSet then info.free = true end
    end
    if not live.alloc and live.pathDist and live.pathDist < 1000 then
      -- quest reward passives stand alone and cost no points (PassiveSpec:CountAllocNodes)
      info.points_needed = live.isFreeAllocate and 0 or live.pathDist
    end
  end
  return info
end

-- What an allocated passive gives in the open build, when that is not the tree's own text.
local function chosenText(node, spec)
  local live = spec and spec.nodes and spec.nodes[node.id]
  if not live or not live.alloc or live.sd == node.sd then return "" end
  return tostring(live.dn or "") .. "\n" .. table.concat(live.sd or {}, "\n")
end

-- The open build's passives by name, for get_build: points, and what is taken by kind. Small
-- passives are counted; look_passives with `taken` lists every one with its stats.
function handlers.look_taken(_req)
  local spec = openSpec()
  if not spec then error("no build is open in PoB", 0) end
  local bm = buildMode()
  local out = { keystones = {}, notables = {}, ascendancy = {}, sockets = {}, free = {}, small = 0, total = 0 }
  for _, id in ipairs(sortedKeys(spec.allocNodes)) do
    local live = spec.allocNodes[id]
    if not SKIP_TYPES[live.type] then
      local info = nodeInfo(spec.tree.nodes[id] or live, spec)
      local entry = { id = id, name = info.name, tree_name = info.tree_name, weapon_set = info.weapon_set }
      out.total = out.total + 1
      local list = info.free and out.free or info.ascendancy and out.ascendancy or live.type == "Keystone" and out.keystones
          or live.type == "Notable" and out.notables or live.type == "Socket" and out.sockets
      if list then
        if info.free then entry.stats = info.stats end
        list[#list + 1] = entry
      else
        out.small = out.small + 1
      end
    end
  end
  -- passives an item grants (an anoint): PoB counts them without a point being spent
  local env = bm.calcsTab and bm.calcsTab.mainEnv
  out.granted_by_items = {}
  for _, id in ipairs(sortedKeys(env and env.grantedPassives or {})) do
    local node = spec.nodes[id] or spec.tree.nodes[id]
    if node then out.granted_by_items[#out.granted_by_items + 1] = { id = id, name = node.dn or node.name } end
  end
  local used, ascUsed, _, _, w1, w2, w3 = spec:CountAllocNodes()
  if shared.points then
    out.points = shared.points(bm)
  else
    out.points = { normal_used = used, ascendancy_used = ascUsed, weapon_set_used = { w1 or 0, w2 or 0, w3 or 0 } }
  end
  return out
end

function handlers.look_passives(req)
  local tree = currentTree()
  local spec = openSpec()
  if req.taken and not spec then error("no build is open in PoB, so no passive is taken", 0) end
  local out, total = {}, 0
  local wantType = req.type and lower(req.type)
  for _, id in ipairs(sortedKeys(tree.nodes)) do
    local node = tree.nodes[id]
    if type(node) == "table" and node.id and not SKIP_TYPES[node.type]
        and (not wantType or lower(node.type) == wantType)
        and (req.ascendancy == nil or lower(node.ascendancyName or "") == lower(req.ascendancy)
             or (req.ascendancy == false and not node.ascendancyName))
        and matches(req.query, node.dn or node.name, table.concat(node.sd or {}, "\n"), chosenText(node, spec)) then
      local info = nodeInfo(node, spec)
      if (not req.unallocated or info.allocated == false) and (not req.taken or info.allocated) then
        total = total + 1
        out[#out + 1] = info
      end
    end
  end
  -- nearest first when a build is open, so "closest Life notable" is the top hit
  table.sort(out, function(a, b)
    local da, db = a.points_needed or (a.allocated and 0) or 9999, b.points_needed or (b.allocated and 0) or 9999
    if da ~= db then return da < db end
    if tostring(a.name) ~= tostring(b.name) then return tostring(a.name) < tostring(b.name) end
    return a.id < b.id
  end)
  return { total = total, passives = page(out, req, 25), build_open = spec ~= nil }
end

function handlers.look_path(req)
  -- req.nodes: many targets in one request; each answer as for a single node, or
  -- { node = <ref>, error = ... }
  if type(req.nodes) == "table" then
    local paths = {}
    for i, ref in ipairs(req.nodes) do
      local ok, res = pcall(handlers.look_path, { node = ref })
      paths[i] = ok and res or { node = ref, error = tostring(res) }
    end
    return { paths = paths }
  end
  local spec = openSpec()
  if not spec then error("no build is open in PoB; a path is counted from the open build's tree") end
  local tree = spec.tree
  local target = tree.nodes[tonumber(req.node) or -1]
  if not target then
    local want, best = lower(req.node), nil
    for _, node in pairs(tree.nodes) do
      if type(node) == "table" and lower(node.dn or node.name) == want then
        local live = spec.nodes[node.id]
        local dist = live and (live.alloc and 0 or live.pathDist) or 9999
        if not best or dist < best.dist then best = { node = node, dist = dist } end
      end
    end
    target = best and best.node
  end
  if not target then error("no passive called '" .. tostring(req.node) .. "' (give its name or id)") end
  local live = spec.nodes[target.id]
  if live.alloc then
    return { node = nodeInfo(target, spec), allocated = true, points_needed = 0, path = {} }
  end
  if not live.path or not live.pathDist or live.pathDist >= 1000 then
    return { node = nodeInfo(target, spec), allocated = false, reachable = false,
             reason = "not reachable from the allocated tree (another class's start or an ascendancy you do not have)" }
  end
  local path = {}
  for i = #live.path, 1, -1 do
    local step = live.path[i]
    path[#path + 1] = { id = step.id, name = step.dn or step.name, type = step.type, stats = step.sd,
                        attribute = step.isAttribute or nil }
  end
  return { node = nodeInfo(target, spec), allocated = false, reachable = true,
           points_needed = live.isFreeAllocate and 0 or live.pathDist, path = path }
end

-- Route to a passive that must pass through some nodes and keep clear of others.
-- Same walking rules as PoB's own path finder (BuildNodePathsToRootNodes), run on
-- a private copy of the state: nothing in the open build is touched.
local function resolveNode(spec, ref)
  local tree = spec.tree
  local node = tree.nodes[tonumber(ref) or -1]
  if node then return node end
  local want, best = lower(ref), nil
  for _, n in pairs(tree.nodes) do
    if type(n) == "table" and n.id and lower(n.dn or n.name) == want then
      local live = spec.nodes[n.id]
      local dist = live and (live.alloc and 0 or live.pathDist) or 9999
      if not best or dist < best.dist then best = { node = n, dist = dist } end
    end
  end
  if not best then error("no passive called '" .. tostring(ref) .. "' (give its name or id)") end
  return best.node
end

-- 0-1 BFS from every node in `have` to `goal`, never entering a node in `avoid`.
-- Returns the new nodes in walking order, or nil when no route exists.
local function walkTo(spec, have, avoid, goal)
  if have[goal.id] then return {} end
  local dist, prev, queue = {}, {}, {}
  local head, tail = 1, 0
  for id in pairs(have) do
    dist[id] = 0
    tail = tail + 1
    queue[tail] = spec.nodes[id]
  end
  while head <= tail do
    local node = queue[head]
    head = head + 1
    if node.id == goal.id then break end
    if node.type ~= "Mastery" then
      for _, other in ipairs(node.linked or {}) do
        local free = have[other.id]
        local d = dist[node.id] + (free and 0 or 1)
        if (dist[other.id] == nil or d < dist[other.id])
            and not avoid[other.id]
            and other.type ~= "ClassStart" and other.type ~= "AscendClassStart" and other.type ~= "Mastery"
            and (node.ascendancyName == other.ascendancyName or (dist[node.id] == 0 and not other.ascendancyName)) then
          dist[other.id] = d
          prev[other.id] = node.id
          if free then
            head = head - 1
            queue[head] = other
          else
            tail = tail + 1
            queue[tail] = other
          end
        end
      end
    end
  end
  if dist[goal.id] == nil then return nil end
  local out, id = {}, goal.id
  while id and not have[id] do
    table.insert(out, 1, spec.nodes[id])
    id = prev[id]
  end
  return out
end

function handlers.look_route(req)
  local spec = openSpec()
  if not spec then error("no build is open in PoB; a route is counted from the open build's tree") end
  local target = resolveNode(spec, req.node)
  local have, avoid = {}, {}
  for id, n in pairs(spec.nodes) do
    if n.alloc then have[id] = true end
  end
  for _, ref in ipairs(req.avoid or {}) do
    local n = resolveNode(spec, ref)
    if have[n.id] then error("'" .. tostring(n.dn or n.name) .. "' is already allocated, so it cannot be avoided") end
    avoid[n.id] = true
  end
  if spec.nodes[target.id] and spec.nodes[target.id].isFreeAllocate and #(target.linked or {}) == 0 then
    -- a quest reward passive stands alone: it is taken on its own, for no points
    return { node = nodeInfo(target, spec), reachable = true, points_needed = 0, unconstrained_points = 0,
             path = spec.nodes[target.id].alloc and {} or { { id = target.id, name = target.dn or target.name,
             type = target.type, stats = target.sd } },
             note = "a quest reward passive: it stands alone on the tree and costs no passive points" }
  end
  local goals = {}
  for _, ref in ipairs(req.via or {}) do goals[#goals + 1] = resolveNode(spec, ref) end
  goals[#goals + 1] = target
  for _, goal in ipairs(goals) do
    if avoid[goal.id] then error("'" .. tostring(goal.dn or goal.name) .. "' is both a target and on the avoid list") end
  end
  local function plan(skip, goals)
    local owned, route = {}, {}
    for id in pairs(have) do owned[id] = true end
    for _, goal in ipairs(goals) do
      local steps = walkTo(spec, owned, skip, goal)
      if not steps then return nil, goal end
      for _, n in ipairs(steps) do
        owned[n.id] = true
        route[#route + 1] = n
      end
    end
    return route
  end
  local route, blocked = plan(avoid, goals)
  local free = plan({}, { target })
  local function step(n)
    return { id = n.id, name = n.dn or n.name, type = n.type, stats = n.sd }
  end
  local out = { node = nodeInfo(target, spec) }
  if free then out.unconstrained_points = #free end
  if not route then
    out.reachable = false
    out.reason = "no route reaches '" .. tostring(blocked.dn or blocked.name)
      .. "' with those via and avoid nodes (the avoided passives may block every way in)"
    return out
  end
  out.reachable = true
  out.points_needed = #route
  out.path = {}
  for i, n in ipairs(route) do out.path[i] = step(n) end
  if free then out.extra_points = #route - #free end
  if req.render then
    out.shape = { have = {}, route = {}, avoid = {}, target = target.id }
    local function pt(n) return { id = n.id, x = n.x, y = n.y, type = n.type, name = n.dn or n.name, links = {} } end
    local seen = {}
    local function add(list, n)
      if n.x and n.y and not seen[n.id] then seen[n.id] = true; list[#list + 1] = pt(n) end
    end
    for _, n in ipairs(route) do add(out.shape.route, n) end
    for _, goal in ipairs(goals) do add(out.shape.route, goal) end
    for id in pairs(have) do add(out.shape.have, spec.nodes[id]) end
    for id in pairs(avoid) do add(out.shape.avoid, spec.nodes[id]) end
    local edges, n = {}, 0
    local drawn = {}
    for _, list in pairs({ out.shape.have, out.shape.route, out.shape.avoid }) do
      for _, p in ipairs(list) do drawn[p.id] = true end
    end
    for id in pairs(drawn) do
      for _, o in ipairs(spec.nodes[id].linked or {}) do
        if drawn[o.id] and id < o.id then n = n + 1; edges[n] = { id, o.id } end
      end
    end
    out.shape.edges = edges
  end
  return out
end

-- Anoint candidates for an item slot of the open build. PoB's own Anoint popup
-- (NotableDBControl) offers the notables that have an emotion recipe in the
-- tree data; has_list is false when the build's tree version carries none.
function handlers.look_anoints(req)
  local bm = buildMode()
  if not (bm and bm.spec and bm.itemsTab) then error("no build is open in PoB", 0) end
  local slotName = req.slot or "Amulet"
  local slot = bm.itemsTab.slots[slotName]
  if not slot then error("PoB has no item slot called '" .. tostring(slotName) .. "'", 0) end
  local item = bm.itemsTab.items[slot.selItemId]
  local out = { slot = slotName, tree = bm.spec.treeVersion, has_list = false, candidates = {} }
  if item then
    local anoints = {}
    for _, mod in ipairs(item.enchantModLines or {}) do
      local name = tostring(mod.line or ""):match("^Allocates (.+)$")
      if name then anoints[#anoints + 1] = name end
    end
    out.item = { name = item.name, anointable = (item.canBeAnointed or (item.base and item.base.type == "Amulet")) and true or false,
                 anoints = anoints, enchants = #(item.enchantModLines or {}) }
  end
  local current = {}
  for _, name in ipairs(out.item and out.item.anoints or {}) do current[lower(name)] = true end
  local spec = bm.spec
  for _, id in ipairs(sortedKeys(spec.tree.nodes)) do
    local node = spec.tree.nodes[id]
    if type(node) == "table" and node.recipe and #node.recipe >= 1 then
      out.has_list = true
      local live = spec.nodes[id]
      if not (live and live.alloc) and not current[lower(node.dn)]
          and matches(req.query, node.dn, table.concat(node.sd or {}, "\n")) then
        out.candidates[#out.candidates + 1] = { id = node.id, name = node.dn, stats = node.sd, recipe = node.recipe }
      end
    end
  end
  return out
end

-- ------------------------------------------------ spare items and crafts ----
-- Items the open build stores but does not wear (spares), and mods that could be added
-- to a worn item (crafts): PoB's own slot rules, affix lists and item text.

-- Item ids worn in the active item set (any slot, jewel sockets included).
local function wornIds(bm)
  local worn = {}
  for _, slot in pairs(bm.itemsTab.slots or {}) do
    if slot.selItemId and slot.selItemId ~= 0 then worn[slot.selItemId] = true end
  end
  return worn
end

local function itemTitle(item)
  if item.title then return item.title .. ", " .. tostring(item.baseName) end
  return tostring(item.name or item.baseName)
end

-- look_spares: { slots = {"Helmet", "Weapon 1", ...}, level = n }
-- Each stored item not worn now, with the asked slots PoB lets it go in. Items whose
-- level requirement is above `level` are listed under `too_high`.
function handlers.look_spares(req)
  local bm = buildMode()
  if not (bm and bm.itemsTab) then error("no build is open in PoB", 0) end
  local itemsTab = bm.itemsTab
  local worn = wornIds(bm)
  local level = tonumber(req.level) or 100
  local out, tooHigh = {}, {}
  for _, id in ipairs(itemsTab.itemOrderList or sortedKeys(itemsTab.items)) do
    local item = itemsTab.items[id]
    if item and not worn[id] and item.base then
      local fits = {}
      for _, slotName in ipairs(req.slots or {}) do
        local slot = itemsTab.slots[slotName]
        if slot and itemsTab:IsItemValidForSlot(item, slotName) then fits[#fits + 1] = slotName end
      end
      if #fits > 0 then
        local reqLevel = item.requirements and item.requirements.level or 0
        local entry = { id = id, name = itemTitle(item), rarity = item.rarity, type = item.type, slots = fits,
                        level = reqLevel, text = item.raw or item:BuildRaw() }
        if reqLevel > level then tooHigh[#tooHigh + 1] = { id = id, name = entry.name, level = reqLevel }
        else out[#out + 1] = entry end
      end
    end
  end
  return { spares = out, too_high = tooHigh }
end

-- A mod line's stat with every number taken out, to tell which stats an item already has.
local function statShape(line)
  local s = lower(line):gsub("%(%-?[%d%.]+%-%-?[%d%.]+%)", "#"):gsub("%-?[%d%.]+", "#")
  return (s:gsub("^%+", ""):gsub("%s+", " "))
end

-- look_crafts: { slot, level = character level, roll = 0..1, query }
-- Mods PoB's affix list for the item in `slot` allows (spawn weight above 0 on its base),
-- one per mod group: the highest tier the item level and the character level allow,
-- leaving out groups whose stat the item already has. Each comes with the item's text
-- after that one mod is added (PoB builds it: Craft() for items PoB tracks affixes on,
-- otherwise the line is appended at `roll` within its range).
function handlers.look_crafts(req)
  local bm = buildMode()
  if not (bm and bm.itemsTab) then error("no build is open in PoB", 0) end
  local slotName = tostring(req.slot or "")
  local slot = bm.itemsTab.slots[slotName]
  if not slot then error("PoB has no item slot called '" .. slotName .. "'", 0) end
  local item = bm.itemsTab.items[slot.selItemId]
  if not item then return { slot = slotName, skipped = "there is no item in " .. slotName } end
  local info = { slot = slotName, item = itemTitle(item), rarity = item.rarity, item_level = item.itemLevel }
  if item.rarity ~= "RARE" and item.rarity ~= "MAGIC" then
    info.skipped = "only magic and rare items take another mod"
    return info
  end
  if item.corrupted or item.mirrored or item.sanctified then
    info.skipped = "the item is " .. (item.corrupted and "corrupted" or item.mirrored and "mirrored" or "sanctified")
    return info
  end
  if not item.affixes then info.skipped = "PoB has no affix list for this item's base" return info end
  local roll = tonumber(req.roll) or main.defaultItemAffixQuality or 0.5
  if roll < 0 then roll = 0 elseif roll > 1 then roll = 1 end
  local level = tonumber(req.level) or 100
  local itemLevel = tonumber(item.itemLevel) or 100
  local limit = item.rarity == "MAGIC" and 1 or 3
  -- open prefix / suffix slots: known when PoB tracks the item's affixes, else unknown
  local open, known = { Prefix = 0, Suffix = 0 }, false
  local haveGroups, haveShapes = {}, {}
  if item.crafted and item.prefixes and item.suffixes then
    known = true
    for kind, list in pairs({ Prefix = item.prefixes, Suffix = item.suffixes }) do
      for i = 1, (list.limit or limit) do
        local affix = list[i]
        local mod = affix and item.affixes[affix.modId]
        if mod then haveGroups[mod.group or affix.modId] = true else open[kind] = open[kind] + 1 end
      end
    end
  end
  local explicit = 0
  for _, line in ipairs(item.explicitModLines or {}) do
    if not (line.rune or line.enchant or line.custom or line.implicit) and line.line then
      explicit = explicit + 1
      haveShapes[statShape(line.line)] = true
    end
  end
  if not known then
    -- PoB does not know which lines are prefixes: offer both while there are fewer mod
    -- lines than the item can hold
    local free = math.max(0, limit * 2 - explicit)
    open.Prefix, open.Suffix = math.min(free, limit), math.min(free, limit)
  end
  info.affixes_known = known
  info.open = { prefix = open.Prefix, suffix = open.Suffix }
  info.roll = roll
  if open.Prefix + open.Suffix == 0 then
    info.skipped = known and "the item has no open prefix or suffix"
                   or "the item already has as many mod lines as it can hold"
    return info
  end
  -- best allowed tier per mod group
  local best = {}
  for modId, mod in pairs(item.affixes) do
    local kind = mod.type
    if (kind == "Prefix" or kind == "Suffix") and open[kind] > 0 and item:GetModSpawnWeight(mod) > 0
        and (mod.level or 0) <= itemLevel and math.floor((mod.level or 0) * 0.8) <= level then
      local group = mod.group or modId
      local clash = haveGroups[group]
      for i = 1, 10 do
        if mod[i] == nil then break end
        if haveShapes[statShape(mod[i])] then clash = true end
      end
      if not clash and (not best[group] or (mod.level or 0) > (best[group].mod.level or 0)) then
        best[group] = { id = modId, mod = mod }
      end
    end
  end
  local out = {}
  for _, group in ipairs(sortedKeys(best)) do
    local pick = best[group]
    local mod = pick.mod
    local lines = {}
    for i = 1, 10 do
      if mod[i] == nil then break end
      lines[#lines + 1] = itemLib.applyRange(mod[i], roll)
    end
    local text = table.concat(lines, " / ")
    if matches(req.query, text, mod.affix, group) then
      local copy = new("Item"):Item(item:BuildRaw())
      local okCraft = pcall(function()
        if known then
          local list = mod.type == "Prefix" and copy.prefixes or copy.suffixes
          for i = 1, (list.limit or limit) do
            if not list[i] or not copy.affixes[list[i].modId] then
              list[i] = { modId = pick.id, range = roll }
              break
            end
          end
          copy:Craft()
        else
          for _, line in ipairs(lines) do
            table.insert(copy.explicitModLines, { line = line, [mod.type:lower()] = true })
          end
          copy:BuildAndParseRaw()
        end
      end)
      if okCraft and copy.base then
        out[#out + 1] = { id = pick.id, mod = text, affix = mod.type, name = mod.affix, level = mod.level,
                          group = group, text = copy:BuildRaw() }
      end
    end
  end
  table.sort(out, function(a, b) return a.id < b.id end)
  info.crafts = out
  return info
end

-- --------------------------------------------------------------- runes ----
-- look_runes: { slot, socket = n, level = character level, query }
-- The runes PoB's own socket dropdown offers for the item in `slot`, each with the item's
-- text after it is put into one socket (PoB rebuilds the item's rune lines).
function handlers.look_runes(req)
  local bm = buildMode()
  if not (bm and bm.itemsTab) then error("no build is open in PoB", 0) end
  local itemsTab = bm.itemsTab
  local slotName = tostring(req.slot or "")
  local slot = itemsTab.slots[slotName]
  if not slot then error("PoB has no item slot called '" .. slotName .. "'", 0) end
  local item = itemsTab.items[slot.selItemId]
  if not item then error("there is no item in " .. slotName, 0) end
  local count = tonumber(item.itemSocketCount) or 0
  if count < 1 then error(itemTitle(item) .. " in " .. slotName .. " has no augment sockets", 0) end
  local held = {}
  for i = 1, count do held[i] = item.runes[i] or "None" end
  local valid = itemsTab:GetValidRunesForItem(item)
  local function bound(name) return itemsTab:IsSocketBoundRune(item, name, valid) end

  local socket = tonumber(req.socket) or 0
  if socket == 0 then
    -- the first empty socket, else the first one whose rune can be taken out
    for i = count, 1, -1 do if not bound(held[i]) then socket = i end end
    for i = count, 1, -1 do if held[i] == "None" then socket = i end end
    if socket == 0 then error("every socket of " .. itemTitle(item) .. " holds a rune that cannot be replaced", 0) end
  end
  if socket < 1 or socket > count or socket ~= math.floor(socket) then
    error(itemTitle(item) .. " has sockets 1 to " .. count, 0)
  end
  if bound(held[socket]) then error(held[socket] .. " in socket " .. socket .. " cannot be replaced", 0) end

  -- how many of each rune the other sockets and worn items hold, for the limited ones
  local used = {}
  for id in pairs(wornIds(bm)) do
    local other = itemsTab.items[id]
    if other then
      for i = 1, tonumber(other.itemSocketCount) or 0 do
        local name = other.runes[i]
        if name and name ~= "None" and not (other == item and i == socket) then
          used[name] = (used[name] or 0) + 1
        end
      end
    end
  end

  local level = tonumber(req.level) or 100
  local out, tooHigh, atLimit = {}, {}, {}
  for _, rune in ipairs(valid) do
    local lines = table.concat(rune.lines or {}, " / ")
    if rune.name ~= "None" and rune.name ~= held[socket] and matches(req.query, rune.name, lines, rune.type) then
      if (tonumber(rune.req) or 0) > level then
        tooHigh[#tooHigh + 1] = { rune = rune.name, level = rune.req }
      elseif rune.limit and (used[rune.name] or 0) >= rune.limit then
        atLimit[#atLimit + 1] = { rune = rune.name, limit = rune.limit }
      else
        local copy = new("Item"):Item(item:BuildRaw())
        local done = pcall(function()
          for i = 1, count do copy.runes[i] = held[i] end
          copy.runes[socket] = rune.name
          copy:UpdateRunes()
          copy:BuildAndParseRaw()
        end)
        if done and copy.base then
          out[#out + 1] = { rune = rune.name, type = rune.type, mods = rune.lines, level = tonumber(rune.req),
                            limit = tonumber(rune.limit), bound = rune.isSocketBound or nil, text = copy:BuildRaw() }
        end
      end
    end
  end
  table.sort(out, function(a, b) return a.rune < b.rune end)
  return { slot = slotName, item = itemTitle(item), sockets = held, socket = socket, runes = out,
           too_high = tooHigh, at_limit = atLimit }
end

-- ------------------------------------------------------------ spectres ----
-- PoB's spectre and beast library (data.spectres, with the stats in
-- data.minions): what PoB's own library popup lists, searchable.

local function spectreSkills(minion)
  local names = {}
  for _, id in ipairs(minion.skillList or {}) do
    local skill = data.skills and data.skills[id]
    local name = skill and skill.name
    if name and name ~= "" then
      local seen = false
      for _, n in ipairs(names) do if n == name then seen = true break end end
      if not seen then names[#names + 1] = name end
    end
  end
  return names
end

-- What each of a spectre's skills does: PoB's skill data and stat text, at a monster level.
local function spectreSkillDetails(minion, level)
  local out, seen = {}, {}
  for _, id in ipairs(minion.skillList or {}) do
    local skill = data.skills and data.skills[id]
    if skill and not seen[id] then
      seen[id] = true
      local first = skill.levels and skill.levels[1] and 1 or (skill.levels and next(skill.levels))
      local values = first and levelValues(skill, first) or {}
      values.levelRequirement = nil
      local weapons = {}
      for name in pairs(skill.weaponTypes or {}) do weapons[#weapons + 1] = name end
      table.sort(weapons)
      out[#out + 1] = {
        id = id, name = skill.name, description = skill.description, cast_time = skill.castTime,
        skill_types = typeNames(skill.skillTypes), weapons = #weapons > 0 and weapons or nil,
        values = next(values) and values or nil,
        stats = first and statLines(skill, first, 0, level) or nil,
      }
    end
  end
  return out
end

local function spectreSummary(id, minion, full)
  local flags = minion.extraFlags or {}
  local info = {
    id = id,
    name = minion.name,
    category = minion.monsterCategory,
    life = minion.life,
    damage = minion.damage,
    attack_time = minion.attackTime,
    crit_chance = minion.critChance,
    spectre_reservation = minion.spectreReservation,
    companion_reservation = minion.companionReservation,
    locations = minion.spawnLocation,
    recommended_spectre = flags.recommendedSpectre and true or false,
    recommended_beast = flags.recommendedBeast and true or false,
  }
  if full then
    info.armour = minion.armour
    info.evasion = minion.evasion
    info.energy_shield = minion.energyShield
    info.accuracy = minion.accuracy
    info.attack_range = minion.attackRange
    info.movement_speed = minion.baseMovementSpeed
    info.resists = { fire = minion.fireResist, cold = minion.coldResist,
                     lightning = minion.lightningResist, chaos = minion.chaosResist }
    info.companion_resists = { fire = minion.companionFireResist, cold = minion.companionColdResist,
                               lightning = minion.companionLightningResist, chaos = minion.companionChaosResist }
    info.tags = minion.monsterTags
    info.skills = spectreSkills(minion)
  end
  return info
end

function handlers.look_spectres(req)
  if type(data.spectres) ~= "table" then error("Path of Building's spectre list is not loaded", 0) end
  local category = lower(req.category)
  local out = {}
  -- req.summoned: the minions skills summon (skeletons and so on) instead of the library
  local ids = data.spectres
  if req.summoned then
    ids = {}
    for id in pairs(data.minions) do
      if not data.spectres[id] then ids[id] = true end
    end
  end
  for _, id in ipairs(sortedKeys(ids)) do
    local minion = data.minions[id]
    if minion and (category == "" or lower(minion.monsterCategory) == category)
        and (not req.recommended or (minion.extraFlags and (minion.extraFlags.recommendedSpectre or minion.extraFlags.recommendedBeast)))
        and matches(req.query, minion.name, id, minion.monsterCategory, table.concat(minion.spawnLocation or {}, "\n"),
                    table.concat(spectreSkills(minion), "\n")) then
      out[#out + 1] = spectreSummary(id, minion, false)
    end
  end
  table.sort(out, function(a, b) if a.name ~= b.name then return a.name < b.name end return a.id < b.id end)
  return { total = #out, spectres = page(out, req, 30) }
end

function handlers.look_spectre(req)
  if type(data.spectres) ~= "table" then error("Path of Building's spectre list is not loaded", 0) end
  local want = lower(req.name)
  if want == "" then error("give a spectre name", 0) end
  local exact, partial, sameName = nil, {}, {}
  for _, id in ipairs(sortedKeys(data.spectres)) do
    local minion = data.minions[id]
    if minion then
      if lower(minion.name) == want or lower(id) == want then
        if exact then sameName[#sameName + 1] = id else exact = id end
      elseif lower(minion.name):find(want, 1, true) then partial[#partial + 1] = minion.name .. " (" .. id .. ")" end
    end
  end
  if not exact then
    -- not in the spectre library: a minion a skill summons
    local summoned = {}
    for _, id in ipairs(sortedKeys(data.minions)) do
      local minion = data.minions[id]
      if not data.spectres[id] and (lower(minion.name) == want or lower(id) == want) then summoned[#summoned + 1] = id end
    end
    if #summoned > 0 then
      exact = summoned[1]
      for i = 2, #summoned do sameName[#sameName + 1] = summoned[i] end
    end
  end
  if not exact then
    if #partial == 0 then error("PoB has no spectre called '" .. tostring(req.name) .. "'", 0) end
    error("'" .. tostring(req.name) .. "' matches several spectres: " .. table.concat(partial, ", ", 1, math.min(#partial, 10)), 0)
  end
  local spectre = spectreSummary(exact, data.minions[exact], true)
  local level = math.floor(tonumber(req.level) or 80)
  if level < 1 or level > 100 then error("level is a monster level, 1 to 100", 0) end
  -- several monsters can share a name; this is the first, ask for another by its id
  if #sameName > 0 then
    spectre.others_with_this_name = {}
    for i, id in ipairs(sameName) do spectre.others_with_this_name[i] = spectreSummary(id, data.minions[id], false) end
  end
  local noData = {}
  for _, id in ipairs(data.minions[exact].skillList or {}) do
    if not (data.skills and data.skills[id]) then noData[#noData + 1] = id end
  end
  if #noData > 0 then spectre.skills_without_data = noData end
  spectre.skill_level_shown = level
  spectre.skill_details = spectreSkillDetails(data.minions[exact], level)
  return { spectre = spectre }
end


-- -------------------------------------------------------------- config ----

-- PoB's own option list (the module ConfigTab requires).
local function configOptions()
  local list = package.loaded["Modules.ConfigOptions"]
  if type(list) ~= "table" then list = require("Modules.ConfigOptions") end
  return list
end

-- Which lines of these item texts PoB cannot read (req.texts), one list per text. The items
-- are parsed on their own; no build is touched.
function handlers.look_unread(req)
  local out = {}
  for i, text in ipairs(req.texts or {}) do
    local item = new("Item")
    local ok, err = pcall(item.ParseRaw, item, text)
    if ok and item.base then
      out[i] = { lines = shared.unreadLines(item) }
    else
      out[i] = { lines = {}, error = ok and "PoB does not know this item's base type" or tostring(err) }
    end
  end
  return { items = out }
end

-- look_item: what PoB works out about one item text (lua/details.lua), read in the open
-- build for what depends on its other items. Nothing is changed.
function handlers.look_item(req)
  local item = new("Item")
  local ok = pcall(item.ParseRaw, item, req.text)
  if not (ok and item.base) then return { details = {} } end
  local bm = shared.buildMode()
  return { details = shared.details.item(item, bm and bm.calcsTab and bm.calcsTab.mainEnv) }
end

local NUMBER_OPTIONS = { count = true, integer = true, countAllowZero = true, float = true }

function handlers.look_config(req)
  local bm = buildMode()
  if not bm or not bm.configTab then error("no build is open in PoB; config belongs to a build") end
  local tab = bm.configTab
  local wanted
  if type(req.vars) == "table" then
    wanted = {}
    for _, var in ipairs(req.vars) do wanted[var] = true end
  end
  local out, total, section = {}, 0, nil
  local limit, offset = limitOf(req, 60), offsetOf(req)
  -- what PoB fills in where the player chose nothing (grey in its boxes); it counts
  local set = tab.configSets and tab.configSets[tab.activeConfigSetId]
  local placeholder = set and set.placeholder or {}
  for _, opt in ipairs(configOptions()) do
    if opt.section then section = opt.section end
    if opt.var and opt.type ~= "text" and (not wanted or wanted[opt.var]) then
      local control = tab.varControls and tab.varControls[opt.var]
      -- "relevant": PoB shows the option for this build (ifCond, ifSkill, ... hold)
      local relevant = true
      if control and type(control.shown) == "function" then
        local ok, shown = pcall(control.shown)
        relevant = not ok or (shown and true or false)
      elseif control and control.shown == false then
        relevant = false
      end
      local value = tab.input[opt.var]
      local default = opt.defaultState
      if opt.defaultIndex and opt.list and opt.list[opt.defaultIndex] then default = opt.list[opt.defaultIndex].val end
      -- the value PoB calculates with (ConfigTab:BuildModList): the player's, else its own
      local applied, filled = value, nil
      if NUMBER_OPTIONS[opt.type] then
        if (value == nil or value == 0 and opt.type == "count") and placeholder[opt.var] ~= nil then
          applied, filled = placeholder[opt.var], true
        end
      elseif value == nil then
        applied = default
      end
      if applied == nil and opt.type == "check" then applied = false end
      local changed = value ~= nil and value ~= default and not (opt.type == "check" and default == nil and value == false)
      local label = plain(opt.label)
      if (wanted or ((not req.relevant_only or relevant) and (not req.changed_only or changed)))
          and matches(req.query, label, opt.var, section) then
        total = total + 1
        if total > offset and #out < limit then
          local item = { var = opt.var, label = label, section = section, type = opt.type,
                         value = value, default = default, applied = applied, filled_in_by_pob = filled,
                         relevant = relevant }
          if type(opt.tooltip) == "string" then
            local tip = plain(opt.tooltip):gsub("%s+", " ")
            item.info = #tip > 200 and (tip:sub(1, 197) .. "...") or tip
          end
          if opt.list then
            item.options = {}
            for i, entry in ipairs(opt.list) do item.options[i] = { value = entry.val, label = plain(entry.label) } end
          end
          out[#out + 1] = item
        end
      end
    end
  end
  -- custom modifiers are typed in blocks, not options, so they are listed apart
  local custom = not wanted and shared.customModifiers and shared.customModifiers(bm) or nil
  return { total = total, options = out, custom_modifiers = custom and #custom > 0 and custom or nil }
end


-- ------------------------------------------------------------- warnings ----
-- What PoB itself flags about the open build: the lines of its red "Warnings"
-- badge (unmet requirements, too many points, negative unreserved pools, DPS
-- over the game limit, ...) and, from its own numbers, resistances below their
-- cap and the reservation pools. Nothing is computed here.

local ELEMENTS = { "Fire", "Cold", "Lightning", "Chaos" }
local POOLS = { { "Life", "LifeUnreserved", "LifeReserved" }, { "Mana", "ManaUnreserved", "ManaReserved" },
                { "Spirit", "SpiritUnreserved", "SpiritReserved" } }

-- Quest reward passives (PoB 0.27+: tree nodes flagged isQuestReward, free to take and
-- standing alone). A pick-one reward (isMultipleChoiceVariant) gives nothing until one
-- of its options is chosen (PassiveSpec:SwitchVariantNode, saved as a VariantOverride).
local function questRewards(bm)
  local spec = bm and bm.spec
  if not spec or not spec.tree then return {} end
  local out = {}
  for _, id in ipairs(sortedKeys(spec.tree.nodes)) do
    local node = spec.tree.nodes[id]
    if type(node) == "table" and node.isQuestReward then
      local live = spec.nodes[id] or node
      local chosen = spec.hashOverrides and spec.hashOverrides[id]
      local entry = { id = id, name = node.dn or node.name, allocated = live.alloc and true or false }
      if node.isMultipleChoiceVariant then
        entry.options = {}
        for i, option in ipairs(node.options or {}) do
          entry.options[i] = { effect_id = option.effectId, name = option.dn or option.name, stats = option.sd }
          if chosen and chosen.variantEffectId == option.effectId then entry.chosen = entry.options[i].name end
        end
      else
        entry.stats = node.sd
      end
      out[#out + 1] = entry
    end
  end
  return out
end

function handlers.look_quests(_req)
  local bm = buildMode()
  if not bm or not bm.spec then error("no build is open in PoB", 0) end
  -- passives PoB only takes into a weapon set (PassiveSpec:AllocNode, isOnlyWeaponSet)
  local only = {}
  for _, id in ipairs(sortedKeys(bm.spec.tree.nodes)) do
    local node = bm.spec.tree.nodes[id]
    if type(node) == "table" and node.isOnlyWeaponSet then
      only[#only + 1] = { id = id, name = node.dn or node.name, ascendancy = node.ascendancyName }
    end
  end
  return { quest_rewards = questRewards(bm), weapon_set_only = only }
end

-- Can these passives go into a weapon set? PoB's AllocNode keeps ascendancy passives (other
-- than isOnlyWeaponSet ones), keystones and jewel sockets in the main tree, and its loader
-- would put them anywhere a file says, so the edit tools ask first.
function handlers.look_weapon_set(req)
  local bm = buildMode()
  if not bm or not bm.spec then error("no build is open in PoB", 0) end
  local out = {}
  for _, raw in ipairs(req.ids or {}) do
    local id = tonumber(raw)
    local node = id and bm.spec.nodes[id]
    if not node then
      out[#out + 1] = { id = id or raw, exists = false }
    else
      local mainOnly = (node.ascendancyName ~= nil and not node.isOnlyWeaponSet) or node.type == "Keystone"
          or node.type == "Socket" or node.containJewelSocket == true or node.type == "ClassStart"
          or node.type == "AscendClassStart" or (node.isFreeAllocate and not node.isOnlyWeaponSet)
      -- a weapon-set-only passive hangs off a parent; PoB keeps one of them per parent and set
      local parents = {}
      if node.isOnlyWeaponSet then
        for _, other in ipairs(node.linked or {}) do
          if not other.isOnlyWeaponSet then parents[#parents + 1] = other.id end
        end
      end
      out[#out + 1] = { id = id, exists = true, name = node.dn or node.name, allocated = node.alloc == true,
                        weapon_set = node.allocMode or 0, only_weapon_set = node.isOnlyWeaponSet == true,
                        can_weapon_set = not mainOnly, parents = parents }
    end
  end
  return { nodes = out, weapon_set_count = bm.itemsTab:GetWeaponSetCount() }
end

function handlers.look_warnings(_req)
  local bm = buildMode()
  if not bm or not bm.calcsTab or not bm.calcsTab.mainOutput then error("no build is open in PoB", 0) end
  local out = bm.calcsTab.mainOutput
  local lines = {}
  local source = bm.controls and bm.controls.warnings and bm.controls.warnings.lines
  if type(source) == "table" then
    for _, line in pairs(source) do lines[#lines + 1] = plain(line) end
    table.sort(lines)
  end
  local resists, reservation = {}, {}
  for _, elem in ipairs(ELEMENTS) do
    local value = out[elem .. "Resist"]
    if type(value) == "number" then
      resists[#resists + 1] = { type = elem, value = value, missing = out["Missing" .. elem .. "Resist"],
                                over_cap = out[elem .. "ResistOverCap"] }
    end
  end
  for _, pool in ipairs(POOLS) do
    local total, unreserved, reserved = out[pool[1]], out[pool[2]], out[pool[3]]
    if type(total) == "number" and type(unreserved) == "number" then
      reservation[#reservation + 1] = { pool = pool[1], total = total, unreserved = unreserved, reserved = reserved }
    end
  end
  return { warnings = lines, resists = resists, reservation = reservation, quest_rewards = questRewards(bm),
           same_family = shared.sameFamily and shared.sameFamily(bm) or nil,
           unread_item_lines = shared.unreadItems and shared.unreadItems(bm) or nil,
           custom_modifiers = shared.customModifiers and shared.customModifiers(bm) or nil,
           idle_gems = shared.idleSupports and shared.idleSupports(bm) or nil,
           granted_groups_counted = shared.countedGranted and shared.countedGranted(bm) or nil }
end


-- ------------------------------------------------------------ breakdown ----
-- How PoB arrived at a number: the rows of its Calcs tab that show the stat, each
-- with the value PoB displays and the breakdown PoB pops up when the row is
-- hovered (formula lines, per-source tables, the modifiers with where they come
-- from). PoB's own CalcBreakdownControl builds the tables, on a private instance,
-- so the Calcs tab on screen is untouched; nothing is computed here.
-- The rows are read from PoB's main calculation (mainEnv, the one behind the sidebar and
-- its hover breakdowns), not from the Calcs tab's own one, which follows the skill picked
-- in that tab. Another skill is explained on a hidden copy where it is the main skill.

local breakdownControl

local function outputRefs(format)
  local refs = {}
  for ref in tostring(format or ""):gmatch("output:([%a%.:]+)") do refs[#refs + 1] = ref end
  return refs
end

local function cellSources(colData)
  local names = {}
  for _, entry in ipairs(colData) do
    if type(entry) == "table" then
      if entry.breakdown then names[#names + 1] = entry.breakdown end
      if type(entry.modName) == "table" then
        for _, name in ipairs(entry.modName) do names[#names + 1] = name end
      elseif entry.modName then
        names[#names + 1] = entry.modName
      end
    end
  end
  return names
end

-- How a Calcs-tab cell relates to a stat (`wanted`: lower case, no spaces), best first.
-- "MainHand.CritChance" counts as CritChance, just below a cell without a hand.
local MATCH_KINDS = { [6] = "shows", [5] = "shows", [4] = "breakdown", [3] = "modifiers", [1] = "enemy modifiers" }

local function statScore(colData, wanted)
  if wanted == "" then return 0 end
  local function same(name, full, perHand)
    name = lower(name)
    if name == wanted then return full end
    return name:match("%.(%a+)$") == wanted and perHand or 0
  end
  local score = 0
  for _, ref in ipairs(outputRefs(colData.format)) do score = math.max(score, same(ref, 6, 5)) end
  for _, entry in ipairs(colData) do
    if type(entry) == "table" then
      if entry.breakdown then score = math.max(score, same(entry.breakdown, 4, 4)) end
      local names = type(entry.modName) == "table" and entry.modName or { entry.modName }
      -- modifiers on the enemy: the enemy's own crit chance is not the player's
      local value = entry.enemy and 1 or 3
      for _, name in ipairs(names) do score = math.max(score, same(name, value, 0)) end
    end
  end
  return score
end

local function effectName(skill)
  local effect = skill and skill.activeEffect
  return effect and effect.grantedEffect and effect.grantedEffect.name or nil
end

-- The names of a socket group's active skills, in PoB's order. PoB lists them only for
-- groups it calculated (switched on, same weapon set); for the others the gems tell.
local function groupSkills(group)
  local names = {}
  for _, skill in ipairs(group.displaySkillList or {}) do names[#names + 1] = effectName(skill) end
  if #names == 0 then
    for _, gem in ipairs(group.gemList or {}) do
      local effect = gem.gemData and gem.gemData.grantedEffect or gem.grantedEffect
      if effect and not effect.support then names[#names + 1] = effect.name end
    end
  end
  return names
end

-- The socket group and skill a caller means: by name, by group number, or both. An exact
-- name wins over a part of one, then the sidebar's group, then groups that are switched on.
-- Returns the group number, the skill's name, its place in the group and the other groups
-- that have the same skill.
local function pickSkill(groups, mainGroup, wantedSkill, wantedGroup)
  if wantedGroup and not groups[wantedGroup] then
    error("there is no skill group " .. tostring(wantedGroup) .. "; the build has " .. #groups, 0)
  end
  local wanted = lower(wantedSkill)
  local best, found, known = nil, {}, {}
  for i, group in ipairs(groups) do
    if not wantedGroup or i == wantedGroup then
      for place, name in ipairs(groupSkills(group)) do
        local label = i .. ": " .. name
        if known[#known] ~= label then known[#known + 1] = label end
        local score = 0
        if wanted == "" then
          score = place == (group.mainActiveSkill or 1) and 100 or 10
        elseif lower(name) == wanted then
          score = 100
        elseif lower(name):find(wanted, 1, true) then
          score = 10
        end
        if score > 0 then
          if i == mainGroup then score = score + 2 end
          if group.enabled ~= false then score = score + 1 end
          local entry = { group = i, name = name, place = place, score = score }
          found[#found + 1] = entry
          if not best or score > best.score then best = entry end
        end
      end
    end
  end
  if not best then
    error("the build has no skill " .. (wanted ~= "" and "'" .. tostring(wantedSkill) .. "'" or "")
          .. (wantedGroup and " in group " .. wantedGroup or "") .. "; its skills (group: skill) are "
          .. (#known > 0 and table.concat(known, ", ") or "none"), 0)
  end
  local others = {}
  for _, entry in ipairs(found) do
    if entry.name == best.name and entry.group ~= best.group and others[#others] ~= entry.group then
      others[#others + 1] = entry.group
    end
  end
  return best.group, best.name, best.place, others
end

-- A hidden copy of the open build with the given skill as its main skill, calculated by
-- PoB. The caller puts the visible build back (shared.restore) when done with it.
local function hiddenWithMainSkill(groupIndex, name, place)
  local bm = LoadModule("Modules/Build")
  local ok, err = pcall(bm.Init, bm, false, "pob2-mcp-explain", handlers.read({}).xml)
  if not ok then error("PoB could not load a copy of this build: " .. tostring(err), 0) end
  local group = bm.skillsTab and bm.skillsTab.socketGroupList[groupIndex]
  if not group then error("PoB's copy of this build has no skill group " .. groupIndex, 0) end
  local fullCalc = shared.fullCalc or function(b) b.calcsTab:BuildOutput() end
  bm.mainSocketGroup = groupIndex
  group.mainActiveSkill = place
  bm.calcsTab.input.skill_number = groupIndex
  group.mainActiveSkillCalcs = place
  fullCalc(bm)
  local function current() return effectName(bm.calcsTab.mainEnv.player.mainSkill) end
  if current() ~= name then
    -- the place came from the gems (a group PoB had not calculated yet): look again
    for i, skill in ipairs(group.displaySkillList or {}) do
      if effectName(skill) == name then
        group.mainActiveSkill = i
        group.mainActiveSkillCalcs = i
        fullCalc(bm)
        break
      end
    end
  end
  if current() ~= name then
    error("PoB does not calculate " .. name .. " in group " .. groupIndex .. " (it uses "
          .. tostring(current()) .. " instead)", 0)
  end
  return bm
end

local function cellText(value)
  if type(value) == "number" then
    if value ~= value or value == math.huge or value == -math.huge then return tostring(value) end
    return value
  end
  if value == nil then return nil end
  local text = plain(value):gsub("^%s+", ""):gsub("%s+$", "")
  if text == "" then return nil end
  return text
end

-- The sections PoB's breakdown control built for one Calcs-tab cell, as plain data.
local function readBreakdown(calcsTab, envName, colData, forceActor, maxRows)
  if not breakdownControl then
    breakdownControl = new("CalcBreakdownControl"):CalcBreakdownControl(calcsTab)
    breakdownControl.clearDisplayFunc = function() end
  end
  breakdownControl.calcsTab = calcsTab
  breakdownControl.envName = envName
  breakdownControl.sourceData = nil
  breakdownControl:SetBreakdownData(colData, false, forceActor)
  local parts = {}
  if not breakdownControl.shown then return parts end
  for _, section in ipairs(breakdownControl.sectionList or {}) do
    if section.type == "TEXT" then
      local lines = {}
      for _, line in ipairs(section.lines or {}) do lines[#lines + 1] = cellText(line) or "" end
      parts[#parts + 1] = { kind = "lines", lines = lines }
    elseif section.type == "TABLE" then
      local columns, rows = {}, {}
      for _, col in ipairs(section.colList or {}) do columns[#columns + 1] = plain(col.label) end
      for i, row in ipairs(section.rowList or {}) do
        if i > maxRows then break end
        local out = {}
        for _, col in ipairs(section.colList or {}) do
          local value = cellText(row[col.key])
          if value ~= nil then out[plain(col.label)] = value end
        end
        rows[#rows + 1] = out
      end
      parts[#parts + 1] = { kind = "table", label = section.label and plain(section.label) or nil,
                            columns = columns, rows = rows, total_rows = #(section.rowList or {}),
                            footer = section.footer and plain(section.footer) or nil }
    elseif section.type == "RADIUS" then
      parts[#parts + 1] = { kind = "radius", radius = section.radius }
    end
  end
  return parts
end

-- The breakdown of one stat for the main skill of `calcsTab`'s build.
local function explain(calcsTab, req, mainName)
  mainName = mainName or "mainEnv"
  local env = calcsTab[mainName]
  local minion = req.minion and true or false
  if minion and not env.minion then
    error((effectName(env.player.mainSkill) or "the main skill") .. " has no minion", 0)
  end
  local actor = minion and env.minion or env.player
  local forceActor = minion and "minion" or "player"
  local stat = tostring(req.stat or "")
  local wanted = lower(stat):gsub("%s", "")
  local limit = limitOf(req, 6)
  local maxRows = tonumber(req.max_rows) or 40

  -- every Calcs-tab cell PoB currently shows (its flags hold for this skill)
  local cells, order = {}, 0
  for _, section in ipairs(calcsTab.sectionList or {}) do
    if section.subSection and calcsTab:CheckFlag(section, actor, env.player) then
      local group = plain(section.subSection[1].label)
      for _, subSec in ipairs(section.subSection) do
        for _, rowData in ipairs(subSec.data or {}) do
          if type(rowData) == "table" and rowData.label and calcsTab:CheckFlag(rowData, actor, env.player) then
            for _, colData in ipairs(rowData) do
              if type(colData) == "table" and colData.format then
                order = order + 1
                cells[#cells + 1] = { section = group, subsection = plain(subSec.label), row = plain(rowData.label),
                                      colData = colData, calcSection = section,
                                      score = statScore(colData, wanted), order = order }
              end
            end
          end
        end
      end
    end
  end

  -- `exact`: a row shows the stat itself or its breakdown, not only modifiers of that name.
  -- Rows that only read it on the enemy are left out when there is a better one.
  local picked, best = {}, 0
  for _, cell in ipairs(cells) do best = math.max(best, cell.score) end
  local exact = best >= 4
  for _, cell in ipairs(cells) do
    if cell.score > 0 and (cell.score > 1 or best == 1) then picked[#picked + 1] = cell end
  end
  if #picked == 0 and wanted ~= "" then
    for _, cell in ipairs(cells) do
      if matches(stat, cell.section, cell.subsection, cell.row) then picked[#picked + 1] = cell end
    end
  end
  table.sort(picked, function(a, b)
    if a.score ~= b.score then return a.score > b.score end
    return a.order < b.order
  end)

  local result = { stat = stat, actor = forceActor, skill = effectName(env.player.mainSkill), total = #picked,
                   exact = exact, rows = {} }
  if type(actor.output[stat]) == "number" then result.value = actor.output[stat] end
  for i, cell in ipairs(picked) do
    if i > limit then break end
    -- PoB lists the active buffs, combat buffs and curses only in the Calcs tab's own calculation
    local envName = cell.calcSection.id == "SkillSelect" and "calcsEnv" or mainName
    local rowActor = calcsTab[envName][forceActor] or actor
    -- that calculation is for the skill picked in the Calcs tab, which may be another one
    local rowSkill = envName ~= mainName and effectName(calcsTab[envName].player.mainSkill) or nil
    if rowSkill == result.skill then rowSkill = nil end
    local ok, shown = pcall(cell.calcSection.FormatStr, cell.calcSection, cell.colData.format, rowActor, cell.colData)
    local ok2, parts = pcall(readBreakdown, calcsTab, envName, cell.colData, forceActor, maxRows)
    result.rows[#result.rows + 1] = {
      section = cell.section, subsection = cell.subsection ~= cell.section and cell.subsection or nil,
      row = cell.row, match = MATCH_KINDS[cell.score] or "label", for_skill = rowSkill,
      shows = ok and cellText(shown) or nil, stats = outputRefs(cell.colData.format),
      sources = cellSources(cell.colData), breakdown = ok2 and parts or nil,
      breakdown_error = not ok2 and tostring(parts) or nil,
    }
  end
  if wanted == "" or #picked == 0 then
    -- nothing asked or nothing found: list what the Calcs tab shows, to pick from
    local rows = {}
    for _, cell in ipairs(cells) do
      if #rows >= 300 then break end
      rows[#rows + 1] = { section = cell.section, row = cell.row, stats = outputRefs(cell.colData.format),
                          sources = cellSources(cell.colData) }
    end
    result.available = rows
    if #cells > #rows then result.available_total = #cells end
  end
  return result
end

-- PoB's Calcs tab has its own "Mode" (buffs off, buffs, in combat, effective DPS);
-- the sidebar and the rows above are always Effective DPS.
local BUFF_MODES = { { "unbuffed", "UNBUFFED" }, { "buffed", "BUFFED" }, { "combat", "COMBAT" },
                     { "effective", "EFFECTIVE" } }

local function buffMode(name)
  for _, mode in ipairs(BUFF_MODES) do
    if mode[1] == name then return mode[2] end
  end
  error("buff_mode is unbuffed, buffed, combat, effective or all", 0)
end

local function setBuffMode(bm, mode)
  bm.calcsTab.input.misc_buffMode = mode
  local fullCalc = shared.fullCalc or function(b) b.calcsTab:BuildOutput() end
  fullCalc(bm)
end

-- One stat in each of the Calcs tab's modes, on a hidden copy.
local function byBuffMode(bm, stat, minion)
  local out = {}
  for _, mode in ipairs(BUFF_MODES) do
    setBuffMode(bm, mode[2])
    local actor = minion and bm.calcsTab.calcsEnv.minion or bm.calcsTab.calcsEnv.player
    local value = actor and actor.output[stat]
    if type(value) == "number" then out[mode[1]] = cellText(value) end
  end
  return out
end

--   req.buff_mode: a Calcs tab mode to explain in, or "all" for the stat in every mode.
--   req.skill: the skill to explain (a name or part of one); req.group: its group number.
--   Without either, the sidebar's main skill.
function handlers.look_breakdown(req)
  local visible = buildMode()
  local calcsTab = visible and visible.calcsTab
  if not calcsTab or not calcsTab.mainEnv then error("no build is open in PoB", 0) end
  local mainSkill, mainGroup = effectName(calcsTab.mainEnv.player.mainSkill), visible.mainSocketGroup
  local wantedGroup = tonumber(req.group)
  if wantedGroup == 0 then wantedGroup = nil end

  local groupIndex, name, place, others = mainGroup, mainSkill, nil, nil
  if wantedGroup or tostring(req.skill or "") ~= "" then
    groupIndex, name, place, others = pickSkill(visible.skillsTab.socketGroupList, mainGroup, req.skill, wantedGroup)
  end
  local wantedMode = lower(req.buff_mode)
  if wantedMode ~= "" and wantedMode ~= "all" then buffMode(wantedMode) end
  if wantedMode == "all" and tostring(req.stat or "") == "" then error("buff_mode all needs a stat", 0) end
  local inMode = wantedMode ~= "" and wantedMode ~= "all"
  local result
  if groupIndex == mainGroup and name == mainSkill and wantedMode == "" then
    result = explain(calcsTab, req)
  else
    if not place then
      place = visible.skillsTab.socketGroupList[groupIndex].mainActiveSkill or 1
    end
    local ok, answer = pcall(function()
      local bm = hiddenWithMainSkill(groupIndex, name, place)
      local found
      if inMode then
        setBuffMode(bm, buffMode(wantedMode))
        found = explain(bm.calcsTab, req, "calcsEnv")
        found.buff_mode = wantedMode
      else
        found = explain(bm.calcsTab, req)
        if wantedMode == "all" then found.by_buff_mode = byBuffMode(bm, req.stat, req.minion) end
      end
      return found
    end)
    if breakdownControl then
      -- do not keep the hidden copy alive
      breakdownControl:SetBreakdownData()
      breakdownControl.sectionList = {}
      breakdownControl.calcsTab = calcsTab
    end
    shared.restore(visible)
    if not ok then error(answer, 0) end
    result = answer
  end
  result.group = groupIndex
  result.main_skill, result.main_group = mainSkill, mainGroup
  if others and #others > 0 then result.same_skill_in_groups = others end
  return result
end


-- ------------------------------------------------------------------ sets ----
-- The open build's passive trees, item sets, skill sets and config sets, and
-- PoB's loadouts (sets that share a name). Switching goes through PoB's own
-- SetActive* functions, exactly what its dropdowns call.

local SET_KINDS = { tree = true, items = true, skills = true, config = true }

local function setLists(bm)
  local lists = {}
  local specs = {}
  for id, spec in ipairs(bm.treeTab.specList) do
    local used, ascUsed = spec:CountAllocNodes()
    specs[#specs + 1] = { id = id, name = spec.title or "Default", active = id == bm.treeTab.activeSpec,
                          class = spec.curClassName, ascendancy = spec.curAscendClassName,
                          tree_version = spec.treeVersion, points_used = used, ascendancy_points_used = ascUsed }
  end
  lists.tree = specs
  local function plainSets(order, sets, activeId)
    local out = {}
    for _, id in ipairs(order) do
      out[#out + 1] = { id = id, name = sets[id].title or "Default", active = id == activeId }
    end
    return out
  end
  lists.items = plainSets(bm.itemsTab.itemSetOrderList, bm.itemsTab.itemSets, bm.itemsTab.activeItemSetId)
  lists.skills = plainSets(bm.skillsTab.skillSetOrderList, bm.skillsTab.skillSets, bm.skillsTab.activeSkillSetId)
  lists.config = plainSets(bm.configTab.configSetOrderList, bm.configTab.configSets, bm.configTab.activeConfigSetId)
  return lists
end

local function openBuildMode()
  local bm = buildMode()
  if not bm or not bm.treeTab or not bm.itemsTab or not bm.skillsTab or not bm.configTab then
    error("no build is open in PoB", 0)
  end
  return bm
end

function handlers.set_list(_req)
  local bm = openBuildMode()
  local out = setLists(bm)
  local loadouts = {}
  if bm.GetLoadoutByName and bm.treeTab.GetSpecList then
    for _, name in ipairs(bm.treeTab:GetSpecList()) do
      local ok, loadout = pcall(bm.GetLoadoutByName, bm, name)
      if ok and loadout then loadouts[#loadouts + 1] = name end
    end
  end
  out.loadouts = loadouts
  return out
end

-- Pick one entry of a list by id (number) or name (exact, then case-insensitive, then unique word match).
local function pickSet(list, which, kind)
  if type(which) == "number" or tonumber(which) then
    local id = tonumber(which)
    for _, entry in ipairs(list) do if entry.id == id then return entry end end
  end
  local text = lower(which)
  for _, entry in ipairs(list) do if entry.name == which then return entry end end
  for _, entry in ipairs(list) do if lower(entry.name) == text then return entry end end
  local found
  for _, entry in ipairs(list) do
    if lower(entry.name):find(text, 1, true) then
      if found then error("more than one " .. kind .. " matches '" .. tostring(which) .. "'; use its id", 0) end
      found = entry
    end
  end
  if found then return found end
  local names = {}
  for _, entry in ipairs(list) do names[#names + 1] = entry.id .. " " .. entry.name end
  error("no " .. kind .. " matches '" .. tostring(which) .. "'; the build has: " .. table.concat(names, ", "), 0)
end

function handlers.set_switch(req)
  local bm = openBuildMode()
  if main.mode ~= "BUILD" then error("PoB is not showing a build", 0) end
  local lists = setLists(bm)
  local changed = {}
  local function change(kind, which)
    local entry = pickSet(lists[kind], which, kind == "tree" and "passive tree" or (kind .. " set"))
    if entry.active then return end
    if kind == "tree" then bm.treeTab:SetActiveSpec(entry.id)
    elseif kind == "items" then bm.itemsTab:SetActiveItemSet(entry.id)
    elseif kind == "skills" then bm.skillsTab:SetActiveSkillSet(entry.id)
    else bm.configTab:SetActiveConfigSet(entry.id) end
    changed[#changed + 1] = kind
  end
  if req.loadout and req.loadout ~= "" then
    local loadout = bm:GetLoadoutByName(tostring(req.loadout))
    if not loadout then error("no loadout named '" .. tostring(req.loadout) .. "'", 0) end
    bm:SetActiveLoadout(loadout)
    changed[1] = "loadout"
  else
    local any = false
    for kind in pairs(SET_KINDS) do
      if req[kind] ~= nil and req[kind] ~= "" then any = true; change(kind, req[kind]) end
    end
    if not any then error("name what to switch: tree, items, skills, config or loadout", 0) end
  end
  if #changed > 0 then bm.modFlag = true; bm.buildFlag = true end
  local out = setLists(bm)
  out.changed = changed
  return out
end


-- ---------------------------------------------------------- build codes ----
-- Build codes exactly as PoB's Import/Export tab makes and reads them, and
-- PoB's own list of build sites (how a link maps to its raw-code address).

local function toCode(xml)
  return (common.base64.encode(Deflate(xml)):gsub("+", "-"):gsub("/", "_"))
end

function handlers.code_encode(req)
  if type(req.xml) == "string" and req.xml ~= "" then
    return { code = toCode(req.xml) }
  end
  local bm = buildMode()
  if not bm or not bm.SaveDB then error("no build is open in PoB", 0) end
  return { code = toCode(bm:SaveDB("code")), name = bm.buildName }
end

function handlers.code_decode(req)
  local code = tostring(req.code or ""):gsub("%s", "")
  if code == "" then error("give a build code") end
  local xml = Inflate(common.base64.decode(code:gsub("-", "+"):gsub("_", "/")))
  if not xml or xml == "" or not xml:find("<PathOfBuilding") then
    error("that is not a Path of Building build code")
  end
  return { xml = xml }
end

function handlers.code_site(req)
  local sites = buildSites and buildSites.websiteList
  if type(sites) ~= "table" then error("Path of Building's build-site list is not loaded") end
  local link = tostring(req.link or ""):gsub("^%s+", ""):gsub("%s+$", "")
  local names = {}
  for _, site in ipairs(sites) do
    names[#names + 1] = site.label
    if req.label and lower(site.label) == lower(req.label) then
      return { label = site.label, post_url = site.postUrl, post_fields = site.postFields, code_out = site.codeOut }
    end
    if link ~= "" and site.matchURL and link:match(site.matchURL) then
      return { label = site.label, download_url = "https://" .. link:gsub("^https?://", ""):gsub(site.regexURL, site.downloadURL) }
    end
  end
  if req.label then error("PoB knows no build site '" .. tostring(req.label) .. "'; it knows: " .. table.concat(names, ", ")) end
  return { label = nil, sites = names }
end

-- PoB's remaining tabs: the Compare tab's Power Report, boss skills, crafting.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or ""
dofile(here .. "tabs.lua")(handlers, shared,
  { lower = lower, plain = plain, matches = matches, page = page, sortedKeys = sortedKeys })
-- Which of the Configuration tab's claims something in the build can cause (look_sources).
dofile(here .. "sources.lua")(handlers, shared, { plain = plain, statLines = statLines, configOptions = configOptions })

end
