-- pob2-mcp configuration sources ----------------------------------------------
-- PoB's Configuration tab lets the player claim nearly anything ("Do you have Onslaught?",
-- "Is the enemy Maimed?"). For each claim that is switched on, this lists the lines of the
-- build's own items, passives, gems and custom modifiers that name that buff or debuff.
-- All text comes from PoB. Nothing is calculated here.
--
-- Loaded by lookup.lua:  dofile(".../lua/sources.lua")(handlers, shared, helpers)
-- Command: look_sources
------------------------------------------------------------------------------

return function(handlers, shared, helpers)

local plain, statLines = helpers.plain, helpers.statLines

-- how a word looks inside other forms ("Chance to Freeze" for Frozen)
local STEMS = { Frozen = { "freez", "frozen" }, Broken = { "break", "broken" }, Stunned = { "stun" },
                Pinned = { "pin", "pinned", "pinning" }, Burning = { "burn", "ignit" },
                -- "inflicts Elemental Exposure" is all three
                Fire = { "fire", "elemental" }, Cold = { "cold", "elemental" }, Lightning = { "lightning", "elemental" } }

-- Claims about an enemy that no buff or debuff text could prove: where it is, what it is, or a
-- state many things lead to.
local NOT_A_STATUS = { Moving = true, FullLife = true, LowLife = true, RareOrUnique = true, HaveEnergyShield = true,
                       Isolated = true, Immobilised = true, Stunned = true, HeavyStunned = true,
                       AffectedByHazardRecently = true, ExitedPresenceRecently = true, FireResZero = true,
                       ColdResZero = true, LightningResZero = true }

-- PoB's word for the chance a hit has to cause it, in its output (<word>ChanceOnHit)
local AILMENTS = { Shocked = "Shock", Chilled = "Chill", ChilledByYourHits = "Chill", Frozen = "Freeze",
                   Ignited = "Ignite", Burning = "Ignite", Electrocuted = "Electrocute", Bleeding = "Bleed",
                   Poisoned = "Poison" }

local function stems(word)
  if STEMS[word] then return STEMS[word] end
  local text = word:lower()
  if #text > 5 then text = text:gsub("ed$", "") end
  return { text }
end

-- What an option claims: a list of words that must all be in a line (each a list of its
-- forms), and the ailment it stands for. nil: not a buff or debuff that a line would name.
local function claimOf(var)
  if var:find("^override") then return nil end  -- the amount of another option
  local charge = var:match("^use(%a+)Charges$") or var:match("^minionsUse(%a+)Charges$")
  if charge then return { { charge:lower() .. " charge", "random charge" } }, nil, charge .. " Charges" end
  local name = var:match("^buff(%u%a+)$") or var:match("^minion[Bb]uff(%u%a+)$") or var:match("^multiplier(Rage)$")
    or var:match("^multiplierMinion(Rage)$") or var:match("^multiplier(Tailwind)$")
  if not name then
    name = var:match("^conditionEnemy(%u%a+)$")
    if not name or NOT_A_STATUS[name] then return nil end
  end
  local words, shown = {}, {}
  for word in (name:gsub("ByYourHits$", "")):gmatch("%u%l*") do
    shown[#shown + 1] = word
    if #word > 2 then words[#words + 1] = stems(word) end
  end
  return words, AILMENTS[name], table.concat(shown, " ")
end

-- "shock" also stands in Shocks, Shocked and Shocking, not in Shockwave
local ENDINGS = { [""] = true, s = true, e = true, es = true, d = true, ed = true, en = true, ing = true }

local function has(text, form)
  local from = 1
  while true do
    local _, last = text:find("%f[%a]" .. form, from)
    if not last then return false end
    if ENDINGS[text:match("^%a*", last + 1)] then return true end
    from = last + 1
  end
end

local function names(line, words)
  local text = line:lower()
  for _, forms in ipairs(words) do
    local found = false
    for _, form in ipairs(forms) do
      if has(text, form) then found = true end
    end
    if not found then return false end
  end
  return true
end

-- Does the line only build on the buff or debuff, so that it cannot be where it comes from?
-- `mods`: PoB's reading of the line, when it could read all of it.
local USES = { "%f[%a]while ", "%f[%a]against ", "%f[%a]per ", "%f[%a]for each ", "%f[%a]if you", "%f[%a]if the",
               "%f[%a]consum", "%f[%a]cannot ", "%f[%a]immun", "%f[%a]on you%f[%A]", "%f[%a]you become ", "threshold" }
local AMOUNTS = { increased = true, reduced = true, more = true, less = true }
-- `active`: a skill's own line. "300% more Magnitude of Chill inflicted" there says that it chills.
local function onlyUses(line, mods, active)
  local text = line:lower():gsub("^%s*supported [%a ]- have ", "")
  if not active and AMOUNTS[text:match("^%s*[%d%.%-%(%)%%]+ (%a+) ")] then return true end
  for _, pattern in ipairs(USES) do
    if text:find(pattern) then return true end
  end
  if type(mods) ~= "table" or #mods == 0 then return false end
  for _, mod in ipairs(mods) do
    if mod.type ~= "INC" and mod.type ~= "MORE" then return false end
  end
  return true
end

-- Every line the build's own things have: { from, line, mods }
local function buildLines(bm)
  local out = {}
  local function add(from, line, mods, active)
    line = plain(line)
    if line ~= "" then out[#out + 1] = { from = from, line = line, mods = mods, active = active } end
  end
  local tab = bm.itemsTab
  for _, slot in ipairs(tab and tab.orderedSlots or {}) do
    local item = tab.items[slot.selItemId]
    if item and item.base and not (slot.nodeId and slot.inactive) then
      for _, key in ipairs({ "runeModLines", "enchantModLines", "implicitModLines", "explicitModLines" }) do
        for _, modLine in ipairs(item[key] or {}) do
          if not modLine.disabled and item:CheckModLineVariant(modLine) then
            add(slot.slotName .. ": " .. tostring(item.name), modLine.line, not modLine.extra and modLine.modList or nil)
          end
        end
      end
    end
  end
  local env = bm.calcsTab and bm.calcsTab.mainEnv
  local taken = {}
  for id, node in pairs(bm.spec and bm.spec.allocNodes or {}) do taken[id] = node end
  for id in pairs(env and env.grantedPassives or {}) do taken[id] = taken[id] or bm.spec.nodes[id] end
  for _, node in pairs(taken) do
    for i, line in ipairs(node.sd or {}) do
      local mod = node.mods and node.mods[i]
      add("passive " .. tostring(node.dn), line, type(mod) == "table" and not mod.extra and mod.list or nil)
    end
  end
  for index, group in ipairs(bm.skillsTab and bm.skillsTab.socketGroupList or {}) do
    if group.enabled ~= false then
      for _, gem in ipairs(group.gemList or {}) do
        local effect = gem.gemData and gem.gemData.grantedEffect or gem.grantedEffect
        if gem.enabled ~= false and effect then
          local from = "group " .. index .. ": " .. tostring(effect.name)
          local effects = { effect }
          for _, other in ipairs(gem.gemData and gem.gemData.additionalGrantedEffects or {}) do
            if type(other) == "table" then effects[#effects + 1] = other end
          end
          for _, one in ipairs(effects) do
            add(from, tostring(one.name or ""))
            if one.description then add(from, one.description) end
            local level = one.levels and one.levels[gem.level] and gem.level or 1
            for _, set in ipairs(one.levels and statLines(one, level, gem.quality) or {}) do
              for _, line in ipairs(set.lines or {}) do add(from, line, nil, not one.support) end
            end
          end
          if gem.gemData and gem.gemData.tagString then add(from, "Tags: " .. gem.gemData.tagString) end
        end
      end
    end
  end
  for _, block in ipairs(shared.customModifiers and shared.customModifiers(bm) or {}) do
    if block.enabled then
      for _, line in ipairs(block.lines) do add("custom modifiers", line) end
    end
  end
  table.sort(out, function(a, b)
    if a.from ~= b.from then return a.from < b.from end
    return a.line < b.line
  end)
  return out
end

-- The first few lines, each once, cut to a readable length
local function some(list)
  local out, seen = {}, {}
  for _, entry in ipairs(list) do
    local line = entry.line:gsub("%s+", " ")
    if #line > 200 then line = line:sub(1, 197) .. "..." end
    local key = entry.from .. "|" .. line
    if not seen[key] and #out < 4 then
      seen[key] = true
      out[#out + 1] = { from = entry.from, line = line }
    end
  end
  return #out > 0 and out or nil
end

-- look_sources: { checked = {{var, label, value, claims, ailment, sources, used_by}}, not_checked = {{var, label, value}} }
-- for the options of the combat and enemy sections the player switched on.
function handlers.look_sources(_req)
  local bm = shared.buildMode()
  if not bm or not bm.configTab then error("no build is open in PoB; config belongs to a build", 0) end
  local tab, section, lines = bm.configTab, nil, nil
  local checked, other = {}, {}
  for _, opt in ipairs(helpers.configOptions()) do
    if opt.section then section = opt.section end
    local value = opt.var and tab.input[opt.var]
    local default = opt.defaultState
    if opt.defaultIndex and opt.list and opt.list[opt.defaultIndex] then default = opt.list[opt.defaultIndex].val end
    if (section == "When In Combat" or section == "For Effective DPS")
        and (value == true or type(value) == "number" and value ~= 0) and value ~= default then
      local entry = { var = opt.var, label = plain(opt.label), value = value }
      local words, ailment, claims = claimOf(opt.var)
      if words then
        lines = lines or buildLines(bm)
        local gives, uses = {}, {}
        for _, line in ipairs(lines) do
          if names(line.line, words) then
            -- "after killing a Shocked enemy" needs one that is shocked already
            local rest = line.line:lower():gsub("%a+ed enem%a+", ""):gsub("%a+en enem%a+", ""):gsub("%a+ing enem%a+", "")
            local list = (onlyUses(line.line, line.mods, line.active) or not names(rest, words)) and uses or gives
            list[#list + 1] = line
          end
        end
        entry.claims, entry.ailment = claims, ailment
        entry.sources, entry.used_by = some(gives), some(uses)
        checked[#checked + 1] = entry
      elseif not opt.var:find("^override") then
        other[#other + 1] = entry
      end
    end
  end
  return { checked = checked, not_checked = other }
end

end
