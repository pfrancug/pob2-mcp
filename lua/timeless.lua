-- pob2-mcp timeless jewels ----------------------------------------------------
-- What Path of Building itself does with a timeless jewel in a what-if session. PoB
-- replaces the conquered keystones and small passives, but has no table that says which
-- notables a jewel's number gives, so it leaves the notables as they are. It does have
-- every passive a notable can become (tree.legion); a trial puts chosen ones in place,
-- the way PoB's own (switched off) code does with PassiveSpec:ReplaceNode.
--
-- Loaded by bridge.lua:  dofile(".../lua/timeless.lua")(handlers, shared)
-- Commands: tl_data | tl_state;  shared.setPassives is used by wi_eval and wi_apply
------------------------------------------------------------------------------

return function(handlers, shared)

local KEPT = { "overlay", "icon", "dn", "sd", "mods", "modKey", "modList", "keystoneMod",
               "activeEffectImage", "reminderText" }

-- the passive a notable is made into for "": one that gives nothing
local function emptyPassive()
  return { dn = "(nothing)", sd = {}, mods = {}, modKey = "", modList = new("ModList"):ModList() }
end

-- Make passives of build `bm` into others: { [node id] = timeless passive id, or "" for one
-- that gives nothing }. Returns an undo function. PoB forgets the change when it rebuilds
-- the tree, and does not save it.
function shared.setPassives(bm, passives)
  local spec, byId, swaps = bm.spec, {}, {}
  for _, legion in pairs(spec.tree.legion and spec.tree.legion.nodes or {}) do byId[legion.id] = legion end
  for ref, want in pairs(passives) do
    local node = spec.nodes[tonumber(ref) or -1]
    if not node then error("PoB's tree has no passive " .. tostring(ref), 0) end
    if not node.conqueredBy or node.type ~= "Notable" then
      error(tostring(node.dn) .. " is not a notable in the radius of a timeless jewel", 0)
    end
    local with = want == "" and emptyPassive() or byId[want]
    if not with or (want ~= "" and not (with["not"] and
        tostring(want):match("^%a+") == node.conqueredBy.conqueror.type)) then
      error("PoB knows no notable " .. tostring(want) .. " for this timeless jewel", 0)
    end
    swaps[#swaps + 1] = { node = node, with = with }
  end
  for _, swap in ipairs(swaps) do
    swap.was = {}
    for _, key in ipairs(KEPT) do swap.was[key] = swap.node[key] end
    spec:ReplaceNode(swap.node, swap.with)
  end
  return function()
    for _, swap in ipairs(swaps) do
      for _, key in ipairs(KEPT) do swap.node[key] = swap.was[key] end
    end
  end
end

-- lines of a passive PoB cannot read, so its numbers leave them out
local function unread(node)
  local out = {}
  for i, mod in pairs(node.mods or {}) do
    if type(mod) == "table" and not mod.combined and (not mod.list or mod.extra) then
      out[#out + 1] = node.sd and node.sd[i] or nil
    end
  end
  return #out > 0 and out or nil
end

local function isTimeless(item)
  return item and item.base and item.base.subType == "Timeless" or false
end

-- PoB's timeless jewels (one text per name), the notables each kind can give, and the
-- session's jewel sockets.
function handlers.tl_data(req)
  local bm = shared.session(req).bm
  local jewels, outcomes, sockets = {}, {}, {}
  for _, unique in pairs(main.uniqueDB.list) do
    if isTimeless(unique) then
      for i, name in ipairs(unique.variantList or {}) do
        local item = new("Item"):Item(unique.raw)
        item.variant = i
        item:BuildAndParseRaw()
        local by = item.jewelData and item.jewelData.conqueredBy
        if by and by.conqueror then
          jewels[#jewels + 1] = { jewel = item.title, name = name, kind = by.conqueror.type, text = item:BuildRaw() }
        end
      end
    end
  end
  table.sort(jewels, function(a, b)
    if a.jewel ~= b.jewel then return a.jewel < b.jewel end
    return a.name < b.name
  end)
  for _, node in ipairs(bm.spec.tree.legion and bm.spec.tree.legion.nodes or {}) do
    local kind = tostring(node.id):match("^(%a+)_notable")
    if kind and node["not"] then
      outcomes[kind] = outcomes[kind] or {}
      table.insert(outcomes[kind], { id = node.id, name = node.dn, stats = node.sd, not_read = unread(node) })
    end
  end
  for id, node in pairs(bm.spec.nodes) do
    local slot = node.type == "Socket" and bm.itemsTab.slots["Jewel " .. tostring(id)]
    if slot then
      local item = bm.itemsTab.items[bm.spec.jewels[id] or 0]
      sockets[#sockets + 1] = { node = id, slot = slot.slotName, allocated = node.alloc and true or false,
                                item = item and item.name or nil, timeless = isTimeless(item) }
    end
  end
  table.sort(sockets, function(a, b) return a.node < b.node end)
  return { jewels = jewels, outcomes = outcomes, sockets = sockets }
end

-- What the timeless jewel in the session's build conquers, as PoB sees it.
function handlers.tl_state(req)
  local spec = shared.session(req).bm.spec
  local notables, keystones, small, others = {}, {}, {}, 0
  for id, node in pairs(spec.nodes) do
    if type(node) == "table" and node.conqueredBy then
      local own = spec.tree.nodes[id]
      if node.type == "Notable" and node.alloc then
        notables[#notables + 1] = { node = id, name = node.dn, stats = node.sd,
                                    weapon_set = (node.allocMode or 0) > 0 and node.allocMode or nil }
      elseif node.type == "Notable" then
        others = others + 1
      elseif node.type == "Keystone" then
        keystones[#keystones + 1] = { node = id, was = own and own.dn, now = node.dn, stats = node.sd,
                                      allocated = node.alloc and true or false, not_read = unread(node) }
      elseif node.type == "Normal" and node.alloc then
        local key = own and node.sd ~= own.sd and table.concat(node.sd, "; ") or "unchanged"
        small[key] = (small[key] or 0) + 1
      end
    end
  end
  local function byNode(a, b) return a.node < b.node end
  table.sort(notables, byNode)
  table.sort(keystones, byNode)
  return { notables = notables, keystones = keystones, small = small, unallocated_notables = others }
end

end
