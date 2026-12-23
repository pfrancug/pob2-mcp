-- pob2-mcp: what changed in PoB's data between two versions ----------------------
-- Reads the data files of two Path of Building folders and lists the gems, minions,
-- bases, uniques, runes, mods and passives that were added, removed or changed. The files
-- run in an empty environment with stand-ins for PoB's helpers: nothing PoB has loaded
-- is read or changed, and no number is calculated.
--
-- Loaded by bridge.lua:  dofile(".../lua/versions.lua")(handlers, shared)
-- Command (a frame-sliced job): ver_diff { old = dir, new = dir, files = { old = {...},
--   new = {...} }, tree = "1_0" }; the files are paths inside each folder, "/" separated.
------------------------------------------------------------------------------

return function(handlers, shared)

local MAX_FIELDS = 12  -- changes listed per gem, passive, ...; the rest is counted

-- ModFlag.Attack reads as "ModFlag.Attack": names compare the same in every version,
-- PoB's numbers for them do not have to.
local function names(prefix)
  return setmetatable({}, { __index = function(_, key) return prefix .. tostring(key) end })
end

-- A stand-in for mod(), flag() and skill(): keeps the arguments, also the nil ones.
local function recorder(kind)
  return function(...)
    local out = { kind = kind }
    for i = 1, select("#", ...) do out["arg" .. i] = (select(i, ...)) end
    return out
  end
end

local function joined(...)
  local parts = { ... }
  for i, part in ipairs(parts) do parts[i] = tostring(part) end
  table.sort(parts)
  return table.concat(parts, "|")
end

local function copy(t)
  local out = {}
  for k, v in pairs(t) do out[k] = v end
  return out
end

-- One version's folder.
local function newSide(label, dir, files)
  local side = { label = label, dir = dir, has = {}, files = files or {}, sources = {}, unreadable = {} }
  for _, rel in ipairs(side.files) do side.has[rel] = true end
  side.env = {
    SkillType = names(""), ModFlag = names("ModFlag."), KeywordFlag = names("KeywordFlag."),
    bit = { bor = joined, band = joined }, OR64 = joined, AND64 = joined, math = copy(math), table = copy(table),
    pairs = pairs, ipairs = ipairs, tostring = tostring, tonumber = tonumber, type = type,
    data = { uniques = {} },
  }
  return side
end

-- Run one data file. `into` is passed to a file that returns a function. Returns what the
-- file (or that function) returned; a file that cannot be read is noted, not fatal.
local function load(side, rel, ...)
  if not side.has[rel] then return nil end
  local fh = io.open(side.dir .. rel, "rb")
  local text = fh and fh:read("*a")
  if fh then fh:close() end
  if not text or text:sub(1, 1) == "\27" then
    side.unreadable[#side.unreadable + 1] = rel
    return nil
  end
  local name = side.label .. ":" .. rel
  side.sources[name] = text
  local chunk = loadstring(text, "=" .. name)
  local args = { n = select("#", ...), ... }
  local ok, result = pcall(function()
    local value = setfenv(chunk, side.env)()
    if type(value) == "function" then return value(unpack(args, 1, args.n)) end
    return value
  end)
  shared.yieldIfDue()
  if not ok then
    side.unreadable[#side.unreadable + 1] = rel
    return nil
  end
  return result
end

local function eachFile(side, folder, fn)
  for _, rel in ipairs(side.files) do
    if rel:match("^" .. folder .. "/[^/]+%.lua$") then fn(rel) end
  end
end

-- A function of a data file as its own source text, without indentation.
local function functionText(side, f)
  local info = debug.getinfo(f, "S")
  local source = side.sources[(info.source:gsub("^=", ""))]
  if not source then return "function" end
  if type(source) == "string" then
    local lines = {}
    for line in (source .. "\n"):gmatch("(.-)\r?\n") do lines[#lines + 1] = line end
    side.sources[(info.source:gsub("^=", ""))] = lines
    source = lines
  end
  local out = {}
  for i = info.linedefined, info.lastlinedefined do
    out[#out + 1] = (source[i] or ""):gsub("^%s+", ""):gsub("%s+$", "")
  end
  return table.concat(out, "\n")
end

local function scalar(v)
  if type(v) == "number" then return string.format("%.10g", v) end
  return tostring(v)
end

local function sortedKeys(t)
  local keys = {}
  for k in pairs(t) do keys[#keys + 1] = k end
  table.sort(keys, function(a, b)
    if type(a) == type(b) and (type(a) == "number" or type(a) == "string") then return a < b end
    return tostring(a) < tostring(b)
  end)
  return keys
end

-- Any value as one text, the same for equal values.
local function serialise(side, v)
  if type(v) == "function" then return functionText(side, v) end
  if type(v) ~= "table" then return scalar(v) end
  local parts = {}
  for _, k in ipairs(sortedKeys(v)) do parts[#parts + 1] = scalar(k) .. "=" .. serialise(side, v[k]) end
  return "{" .. table.concat(parts, ",") .. "}"
end

-- { "a", "b" } and { a = true, b = true } both hold a list of texts; nil for other tables.
local function textList(t)
  local list = {}
  for _, k in ipairs(sortedKeys(t)) do
    local v = t[k]
    if type(k) == "number" and type(v) == "string" then
      for line in (v .. "\n"):gmatch("(.-)\n") do list[#list + 1] = line end
    elseif type(k) == "string" and v == true then
      list[#list + 1] = k
    elseif not (type(k) == "string" and v == false) then
      return nil
    end
  end
  return #list > 0 and list or nil
end

-- A record as { path = value }: a text, a list of texts, or { code = text }.
local function flatten(side, v, path, out)
  if type(v) == "function" then
    out[path] = { code = functionText(side, v) }
  elseif type(v) ~= "table" then
    out[path] = scalar(v)
  elseif textList(v) then
    out[path] = textList(v)
  else
    for k, item in pairs(v) do
      flatten(side, item, path == "" and scalar(k) or (path .. "." .. scalar(k)), out)
    end
  end
  return out
end

-- { { "stat", 5 }, ... } as { stat = 5 }
local function statPairs(list, stats)
  local out = {}
  for _, row in ipairs(list or {}) do
    local name = tostring(row[1])
    if stats then stats[name] = true end
    while out[name] ~= nil do name = name .. " (again)" end
    out[name] = row[2]
  end
  return out
end

local SKILL_SKIP = { icon = true, color = true, statSets = true, baseTypeName = true, constantStats = true,
                     qualityStats = true, altQualityStats = true, baseMods = true }
local SET_SKIP = { statMap = true, baseMods = true, constantStats = true, levels = true, notMinionStat = true, label = true,
                   statDescriptionScope = true }

-- One skill: levels with named stats instead of positions, and how PoB reads each stat.
local function flattenSkill(side, skill, prefix, out)
  local plain, stats = {}, {}
  for k, v in pairs(skill) do
    if not SKILL_SKIP[k] then plain[k] = v end
  end
  plain.quality = statPairs(skill.qualityStats, stats)
  plain.altQuality = statPairs(skill.altQualityStats, stats)
  local flat = flatten(side, plain, "", {})
  if skill.baseMods then flat.baseMods = { code = serialise(side, skill.baseMods) } end
  local sets = skill.statSets or {}
  for i, set in ipairs(sets) do
    local where = #sets > 1 and ("part " .. i .. (set.label and " (" .. set.label .. ")" or "") .. ": ") or ""
    local own, used = {}, copy(stats)
    for k, v in pairs(set) do
      if not SET_SKIP[k] then own[k] = v end
    end
    if set.baseMods then flat[where .. "baseMods"] = { code = serialise(side, set.baseMods) } end
    own.constant = statPairs(set.constantStats, used)
    for _, name in ipairs(set.stats or {}) do used[name] = true end
    own.levels = {}
    for level, row in pairs(set.levels or {}) do
      local named = {}
      for k, v in pairs(row) do
        if type(k) == "number" then
          named[set.stats and set.stats[k] or ("value " .. k)] = v
        elseif k ~= "statInterpolation" then
          named[k] = v
        end
      end
      own.levels[level] = named
    end
    for path, value in pairs(flatten(side, own, "", {})) do
      path = where .. path
      if flat[path] ~= nil then path = "skill part: " .. path end
      flat[path] = value
    end
    for name in pairs(used) do
      local reading = set.statMap and set.statMap[name]
      if reading then reading = next(reading) and serialise(side, reading) else reading = side.reads[name] end
      if reading then flat[where .. "how PoB reads " .. name] = { code = reading } end
    end
  end
  for path, value in pairs(flat) do out[prefix .. path] = value end
end

local MINION_SKIP = { spawnLocation = true, monsterTags = true }

local function flattenMinion(side, minion, prefix, out)
  local plain = {}
  for k, v in pairs(minion) do
    if not MINION_SKIP[k] then plain[k] = v end
  end
  for path, value in pairs(flatten(side, plain, "", {})) do out[prefix .. path] = value end
  for _, id in ipairs(minion.skillList or {}) do
    local skill = side.skills[id]
    if skill then flattenSkill(side, skill, prefix .. (skill.name or id) .. ": ", out) end
  end
end

-- The records of one kind: { id = { name = ..., flat = function() } }
local kinds = {}

local GEM_SKIP = { gameId = true, variantId = true, baseTypeName = true, tags = true }

local function loadSkills(side)
  local mod, flag, skill = recorder("mod"), recorder("flag"), recorder("skill")
  side.reads = {}
  for stat, reading in pairs(load(side, "Data/SkillStatMap.lua", mod, flag, skill) or {}) do
    if next(reading) then side.reads[stat] = serialise(side, reading) end
  end
  side.skills, side.gemSkills = {}, {}
  eachFile(side, "Data/Skills", function(rel) load(side, rel, side.skills, mod, flag, skill) end)
  side.minions = load(side, "Data/Minions.lua", mod, flag) or {}
  side.spectres = load(side, "Data/Spectres.lua", mod, flag) or {}
end

function kinds.gems(side)
  local out = {}
  for id, gem in pairs(load(side, "Data/Gems.lua") or {}) do
    local skillIds = { gem.grantedEffectId }
    for _, k in ipairs(sortedKeys(gem)) do
      if tostring(k):match("^additionalGrantedEffectId") or tostring(k):match("^additionalStatSet") then
        skillIds[#skillIds + 1] = gem[k]
      end
    end
    for _, skillId in ipairs(skillIds) do side.gemSkills[skillId] = true end
    out[id] = { name = gem.name, flat = function()
      local plain, flat = {}, {}
      for k, v in pairs(gem) do
        if not GEM_SKIP[k] then plain[k] = v end
      end
      flatten(side, plain, "", flat)
      for i, skillId in ipairs(skillIds) do
        local skill = side.skills[skillId]
        if skill then
          flattenSkill(side, skill, i == 1 and "" or skillId .. ": ", flat)
          for _, minionId in ipairs(skill.minionList or {}) do
            local minion = side.minions[minionId]
            if minion then flattenMinion(side, minion, (minion.name or minionId) .. ": ", flat) end
          end
        end
      end
      return flat
    end }
  end
  return out
end

function kinds.spectres(side)
  local out = {}
  for id, minion in pairs(side.spectres) do
    out[id] = { name = minion.name, flat = function()
      local flat = {}
      flattenMinion(side, minion, "", flat)
      return flat
    end }
  end
  return out
end

-- Skills no gem has: those that items and passives grant.
function kinds.other_skills(side)
  local out = {}
  for id, skill in pairs(side.skills) do
    if not side.gemSkills[id] and side.granted[id] then
      out[id] = { name = skill.name or id, flat = function()
        local flat = {}
        flattenSkill(side, skill, "", flat)
        return flat
      end }
    end
  end
  return out
end

local BASE_SKIP = { tags = true, implicitModTypes = true }

function kinds.bases(side)
  local bases, out = {}, {}
  eachFile(side, "Data/Bases", function(rel) load(side, rel, bases) end)
  for id, base in pairs(bases) do
    local plain = {}
    for k, v in pairs(base) do
      if not BASE_SKIP[k] then plain[k] = v end
    end
    out[id] = { name = base.name or id, flat = function() return flatten(side, plain, "", {}) end }
  end
  return out
end

-- A unique's text as it is now: PoB keeps older rolls of an item as "Version: Pre 1.0.0"
-- (before 0.27 "Variant:") with {version:1,2} in front of the lines only they have.
local function currentLines(lines)
  for _, word in ipairs({ "version", "variant" }) do
    local title = "^" .. word:gsub("^v", "V") .. ": (.*)$"
    local count, current = 0, nil
    for _, line in ipairs(lines) do
      local name = line:match(title)
      if name then
        count = count + 1
        if name == "Current" then current = tostring(count) end
      end
    end
    if current then
      local kept = {}
      for _, line in ipairs(lines) do
        local tag = line:match("{" .. word .. ":([%d,]+)}")
        if not line:match(title) and (not tag or ("," .. tag .. ","):find("," .. current .. ",", 1, true)) then
          kept[#kept + 1] = (line:gsub("{" .. word .. ":[%d,]+}", ""))
        end
      end
      lines = kept
    end
  end
  return lines
end

function kinds.uniques(side)
  local out = {}
  local function add(list)
    for _, text in pairs(type(list) == "table" and list or {}) do
      if type(text) == "string" then
        local lines = {}
        for line in (text .. "\n"):gmatch("(.-)\r?\n") do
          line = line:gsub("{tags:[^}]*}", ""):gsub("^%s+", ""):gsub("%s+$", "")
          if line ~= "" and not line:match("^Implicits: %d+$") then lines[#lines + 1] = line end
        end
        local name, base = lines[1] or "?", lines[2] or "?"
        local id, n = name .. ", " .. base, 1
        while out[id] do n = n + 1; id = name .. ", " .. base .. " (" .. n .. ")" end
        out[id] = { name = name, flat = function() return { text = currentLines(lines) } end }
      end
    end
  end
  eachFile(side, "Data/Uniques", function(rel) add(load(side, rel)) end)
  add(load(side, "Data/Uniques/Special/race.lua"))
  load(side, "Data/Uniques/Special/New.lua")
  add(side.env.data.uniques.new)
  return out
end

function kinds.runes(side)
  local out = {}
  for name, slots in pairs(load(side, "Data/ModRunes.lua") or {}) do
    out[name] = { name = name, flat = function()
      local flat = {}
      for slot, rune in pairs(slots) do
        local lines = {}
        for i, line in ipairs(rune) do lines[i] = line end
        flatten(side, { text = lines, limit = rune.limit, levelReq = rune.levelReq, type = rune.type }, slot, flat)
      end
      return flat
    end }
  end
  return out
end

local MOD_FILES = { "ModItem", "ModItemExclusive", "ModFlask", "ModCharm", "ModJewel", "ModCorrupted", "ModVeiled",
                    "ModBloodmarked", "ModAssassinCoin", "ModIncursionLimb" }

function kinds.mods(side)
  local out = {}
  for _, file in ipairs(MOD_FILES) do
    for id, mod in pairs(load(side, "Data/" .. file .. ".lua") or {}) do
      if type(mod) == "table" then
        local lines = {}
        for i, line in ipairs(mod) do lines[i] = tostring(line) end
        out[file .. "/" .. tostring(id)] = { name = tostring(id), flat = function()
          return flatten(side, { text = lines, level = mod.level, affix = mod.affix, type = mod.type }, "", {})
        end }
      end
    end
  end
  return out
end

function kinds.passives(side, req)
  local out = {}
  local tree = req.tree and load(side, "TreeData/" .. req.tree .. "/tree.lua")
  for id, node in pairs(tree and tree.nodes or {}) do
    if type(node) == "table" and node.name then
      out[scalar(node.skill or id)] = { name = node.name, flat = function()
        local options = {}
        for _, key in ipairs(sortedKeys(node.options or {})) do
          local option = node.options[key]
          local text = table.concat(option.stats or {}, ", ")
          if option.name or text ~= "" then
            options[#options + 1] = (type(key) == "string" and key .. ": " or "") .. (option.name or "")
              .. " (" .. text .. ")"
          end
        end
        local links = {}
        for _, link in pairs(node.connections or {}) do
          links[#links + 1] = scalar(type(link) == "table" and link.id or link)
        end
        return flatten(side, { name = node.name, stats = node.stats, options = options, links = links,
          keystone = node.isKeystone, notable = node.isNotable, ascendancy = node.ascendancyName }, "", {})
      end }
    end
  end
  return out
end

local function show(value)
  if type(value) ~= "table" then return value end
  if value.code then return nil end
  return table.concat(value, "\n")
end

-- Lines of one list that the other does not have (a line can occur more than once).
local function missing(from, other)
  local count, out = {}, {}
  for _, line in ipairs(other) do count[line] = (count[line] or 0) + 1 end
  for _, line in ipairs(from) do
    if (count[line] or 0) > 0 then count[line] = count[line] - 1 else out[#out + 1] = line end
  end
  return #out > 0 and out or nil
end

-- What differs between two flat records, one row per field. A field of a gem's level
-- table is one row for all its levels, shown at level 20 (or the highest one that changed).
local function compare(old, new)
  local rows, perLevel = {}, {}
  local function add(path, a, b)
    local row
    local listA, listB = type(a) == "table" and not a.code and a, type(b) == "table" and not b.code and b
    if (listA or a == nil) and (listB or b == nil) then
      local added, removed = missing(listB or {}, listA or {}), missing(listA or {}, listB or {})
      if not (added or removed) then return end
      row = { field = path, added = added, removed = removed }
    else
      local codeA, codeB = type(a) == "table" and a.code, type(b) == "table" and b.code
      if codeA and codeB and codeA == codeB then return end
      row = { field = path, old = show(a), new = show(b) }
      if codeA or codeB then row.code = (codeA and codeB and "changed") or (codeB and "added") or "removed" end
    end
    local before, level, rest = path:match("^(.-)levels%.(%d+)%.(.+)$")
    if not level then rows[#rows + 1] = row return end
    level = tonumber(level)
    local key = before .. rest
    local seen = perLevel[key]
    if not seen then
      row.field, row.level, row.levels = key, level, 1
      perLevel[key] = row
      rows[#rows + 1] = row
    else
      seen.levels = seen.levels + 1
      if (seen.level ~= 20 and level > seen.level) or level == 20 then
        seen.level, seen.old, seen.new, seen.added, seen.removed = level, row.old, row.new, row.added, row.removed
      end
    end
  end
  for path, a in pairs(old) do
    if a ~= new[path] then add(path, a, new[path]) end
  end
  for path, b in pairs(new) do
    if old[path] == nil then add(path, nil, b) end
  end
  table.sort(rows, function(x, y) return x.field < y.field end)
  return rows
end

-- Records only one version has under this id, but both have under one name: the id changed.
local function pairByName(old, new)
  local function lonely(from, other)
    local byName = {}
    for id, record in pairs(from) do
      if not other[id] then
        byName[record.name] = byName[record.name] == nil and id or false
      end
    end
    return byName
  end
  local inOld, inNew, out = lonely(old, new), lonely(new, old), {}
  for name, id in pairs(inOld) do
    if id and inNew[name] then out[id] = inNew[name] end
  end
  return out
end

-- Kinds whose ids mean something to a build are only matched by id.
local BY_ID_ONLY = { passives = true, mods = true, uniques = true, runes = true }

local function diffKind(old, new, byIdOnly)
  local out = { added = {}, removed = {}, changed = {} }
  local moved = byIdOnly and {} or pairByName(old, new)
  local taken = {}
  for id, record in pairs(old) do
    local newId = new[id] and id or moved[id]
    if not newId then
      out.removed[#out.removed + 1] = { id = id, name = record.name }
    else
      taken[newId] = true
      local rows = compare(record.flat(), new[newId].flat())
      if #rows > 0 then
        local entry = { id = newId, name = new[newId].name, total = #rows, fields = {} }
        if newId ~= id then entry.old_id = id end
        for i = 1, math.min(#rows, MAX_FIELDS) do entry.fields[i] = rows[i] end
        out.changed[#out.changed + 1] = entry
      end
    end
    shared.yieldIfDue()
  end
  for id, record in pairs(new) do
    if not taken[id] then out.added[#out.added + 1] = { id = id, name = record.name } end
  end
  for _, list in pairs(out) do
    table.sort(list, function(a, b)
      if a.name ~= b.name then return tostring(a.name) < tostring(b.name) end
      return a.id < b.id
    end)
  end
  return out
end

local ORDER = { "gems", "spectres", "other_skills", "bases", "uniques", "runes", "mods", "passives" }

-- Skill ids a minion does not own and that are not a gem's: what is left in the skill files
-- apart from the two monster files.
local function grantedSkills(side)
  side.granted = {}
  local monster = {}
  for _, rel in ipairs({ "Data/Skills/minion.lua", "Data/Skills/spectre.lua" }) do
    local mod, flag, skill = recorder("mod"), recorder("flag"), recorder("skill")
    load(side, rel, monster, mod, flag, skill)
  end
  for id in pairs(side.skills) do side.granted[id] = not monster[id] or nil end
end

shared.jobs.ver_diff = function(req)
  local files = req.files or {}
  local sides = { newSide("old", tostring(req.old), files.old), newSide("new", tostring(req.new), files.new) }
  for _, side in ipairs(sides) do
    loadSkills(side)
    grantedSkills(side)
  end
  local result = {}
  for _, kind in ipairs(ORDER) do
    local old = kinds[kind](sides[1], req)
    local new = kinds[kind](sides[2], req)
    -- a kind one version has no readable file for cannot be compared
    if next(old) and next(new) then result[kind] = diffKind(old, new, BY_ID_ONLY[kind]) end
  end
  return { kinds = result, unreadable = { old = sides[1].unreadable, new = sides[2].unreadable } }
end

end
