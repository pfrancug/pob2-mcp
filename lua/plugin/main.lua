-- PoBLink plugin for Path of Building Community (PoE2)
--
-- PoB has no plugin API. `poblink inject` adds a dofile line for this file (and
-- one for ../bridge.lua) to PoB's Modules/Main.lua. This file then:
--   * adds a "PoBLink" button to the build tab's top bar,
--   * opens a small window from it: bridge status, an on/off switch for the
--     bridge, and a summary of the open build with PoB's own numbers.
--
-- It never writes a file and never computes a number: every value shown comes
-- from PoB's objects (build.calcsTab.mainOutput). Every lookup is guarded, so a
-- PoB update that renames something degrades to "unknown" instead of an error.
--
-- From PoB's console:  PobLink.Run("status") | PobLink.Run("build") | PobLink.Run("toggle")

local PobLink = {}

local unpack = table.unpack or unpack

PobLink.NAME = "PoBLink"
PobLink.VERSION = "2.0.0"

-- ---------------------------------------------------------------------------
-- helpers
-- ---------------------------------------------------------------------------

local function poke(obj, ...)
	if type(obj) ~= "table" then return nil end
	for _, key in ipairs({ ... }) do
		local ok, value = pcall(function() return obj[key] end)
		if ok and value ~= nil then return value end
	end
	return nil
end

local function notify(title, text)
	if type(_G.ConPrintf) == "function" then
		pcall(_G.ConPrintf, "PoBLink [" .. tostring(title) .. "]: " .. tostring(text) .. "\n")
	end
end

local function current_build()
	local main = _G.main
	if type(main) ~= "table" then return nil, "PoB's main object is not available" end
	local modes = rawget(main, "modes")
	local build = type(modes) == "table" and modes["BUILD"] or nil
	if type(build) ~= "table" then return nil, "no build is open in PoB" end
	return build
end

local function pob_version()
	local launch = _G.launch
	return tostring(poke(launch or {}, "versionNumber") or "unknown")
		.. ((poke(launch or {}, "versionBranch") and (" (" .. tostring(launch.versionBranch) .. ")")) or "")
end

local function fmt(value)
	if type(value) ~= "number" then return "unknown" end
	if value ~= value or value == math.huge or value == -math.huge then return "not computable" end
	if math.abs(value) >= 1000 then
		local s = string.format("%.0f", value)
		local out = s:reverse():gsub("(%d%d%d)", "%1,"):reverse()
		return (out:gsub("^,", ""):gsub("^%-,", "-"))
	end
	return string.format("%.4g", value)
end

-- ---------------------------------------------------------------------------
-- commands: each returns ok, text
-- ---------------------------------------------------------------------------

local commands = {}

function commands.status()
	local bridge = _G.PobLinkBridge
	local lines = { "Path of Building version: " .. pob_version(), "Plugin version: " .. PobLink.VERSION }
	if type(bridge) ~= "table" then
		lines[#lines + 1] = "Bridge: not loaded (run `poblink inject`, then restart PoB)"
		return true, table.concat(lines, "\n")
	end
	lines[#lines + 1] = string.format("Bridge %s on %s:%d: %s", tostring(bridge.version), tostring(bridge.host),
		tonumber(bridge.port) or 0,
		bridge.stopped and "stopped (restart PoB to start it again)"
			or (bridge.enabled and "ON, MCP clients can read and edit the open build"
				or "OFF, MCP clients are refused"))
	lines[#lines + 1] = string.format("Connected clients: %d", #(bridge.clients or {}))
	if bridge.lastCmd then
		lines[#lines + 1] = string.format("Last command: %s at %s", bridge.lastCmd,
			os.date("%H:%M:%S", bridge.lastCmdAt or os.time()))
	else
		lines[#lines + 1] = "Last command: none since PoB started"
	end
	return true, table.concat(lines, "\n")
end

function commands.toggle()
	local bridge = _G.PobLinkBridge
	if type(bridge) ~= "table" then return false, "the bridge is not loaded" end
	bridge.enabled = not bridge.enabled
	return true, "bridge switched " .. (bridge.enabled and "ON" or "OFF")
end

function commands.build()
	local build, err = current_build()
	if not build then return false, err end
	local output = poke(poke(build, "calcsTab") or {}, "mainOutput") or {}
	local spec = poke(build, "spec") or {}
	local lines = {
		string.format("%s: level %s %s%s", tostring(poke(build, "buildName") or "Unnamed build"),
			tostring(poke(build, "characterLevel") or "?"), tostring(poke(spec, "curClassName") or "?"),
			poke(spec, "curAscendClassName") and poke(spec, "curAscendClassName") ~= "None"
				and (" (" .. tostring(spec.curAscendClassName) .. ")") or ""),
		"Numbers below are Path of Building's own, for the selected main skill:",
		"  Total damage per second: " .. fmt(output.TotalDPS),
		"  Full damage per second (all skills marked for it): " .. fmt(output.FullDPS),
		"  Life: " .. fmt(output.Life) .. "    Energy shield: " .. fmt(output.EnergyShield)
			.. "    Mana: " .. fmt(output.Mana),
		"  Effective health pool: " .. fmt(output.TotalEHP),
		string.format("  Resistances: fire %s%%, cold %s%%, lightning %s%%, chaos %s%%",
			fmt(output.FireResist), fmt(output.ColdResist), fmt(output.LightningResist), fmt(output.ChaosResist)),
	}
	if poke(build, "unsaved") then lines[#lines + 1] = "This build has unsaved changes in PoB." end
	return true, table.concat(lines, "\n")
end

PobLink.commands = commands

function PobLink.Run(id, ...)
	local command = commands[id]
	if not command then return false, "unknown command '" .. tostring(id) .. "'" end
	local ran, ok, text = pcall(command, ...)
	if not ran then
		notify("error", ok)
		return false, tostring(ok)
	end
	notify(id, tostring(text))
	return ok and true or false, text
end

-- ---------------------------------------------------------------------------
-- PoB window
-- ---------------------------------------------------------------------------

local function split_rows(text, width)
	local rows = {}
	for line in (tostring(text) .. "\n"):gmatch("(.-)\n") do
		while #line > width do
			local cut = line:sub(1, width):match("^(.*)%s") or line:sub(1, width)
			rows[#rows + 1] = cut
			line = line:sub(#cut + 1):gsub("^%s+", "")
		end
		rows[#rows + 1] = line
	end
	return rows
end

--- The window behind the top-bar button: status, on/off switch, build summary.
function PobLink.ShowWindow()
	local main = _G.main
	if type(main) ~= "table" or type(main.OpenPopup) ~= "function" or type(_G.new) ~= "function" then
		return false, "PoB popup system unavailable"
	end
	local _, status = commands.status()
	local okBuild, build = commands.build()
	local text = status .. "\n\n" .. (okBuild and build or ("Build: " .. tostring(build)))
	local rows = split_rows(text, 96)

	local width, rowHeight = 720, 17
	local height = 20 + #rows * rowHeight + 44
	local controls = {}
	local y = 10
	for _, line in ipairs(rows) do
		controls[#controls + 1] = _G.new("LabelControl"):LabelControl({ "TOPLEFT", nil, "TOPLEFT" },
			{ 12, y, width - 24, 14 }, line)
		y = y + rowHeight
	end
	local bridge = _G.PobLinkBridge
	if type(bridge) == "table" and not bridge.stopped then
		controls[#controls + 1] = _G.new("ButtonControl"):ButtonControl({ "BOTTOMLEFT", nil, "BOTTOMLEFT" },
			{ 10, -8, 170, 20 }, bridge.enabled and "Switch bridge OFF" or "Switch bridge ON", function()
				main:ClosePopup()
				local live = _G.PobLink or PobLink
				live.Run("toggle")
				live.ShowWindow()
			end)
	end
	controls[#controls + 1] = _G.new("ButtonControl"):ButtonControl({ "BOTTOMRIGHT", nil, "BOTTOMRIGHT" },
		{ -10, -8, 70, 20 }, "Close", function() main:ClosePopup() end)
	local ok, err = pcall(function() main:OpenPopup(width, height, PobLink.NAME, controls, nil, nil, "close") end)
	if not ok then return false, tostring(err) end
	return true, "shown"
end

--- Put the "PoBLink" button on a build tab's top bar (PoB rebuilds controls on Init).
function PobLink.AttachTopBar(host)
	if type(host) ~= "table" then return false, "no build tab" end
	host.controls = host.controls or {}
	if host.controls.pobLink then return true, "already attached" end
	local anchor = host.controls.characterLevel or host.controls.saveAs
	if not anchor then return false, "top bar controls not found" end
	if type(_G.new) ~= "function" then return false, "PoB control system (new) unavailable" end
	local built, button = pcall(function()
		return _G.new("ButtonControl"):ButtonControl({ "LEFT", anchor, "RIGHT" }, { 10, 0, 90, 20 }, "PoBLink", function()
			-- resolve through the global: a reload replaces _G.PobLink, the button outlives it
			local live = _G.PobLink or PobLink
			live.ShowWindow()
		end)
	end)
	if not built or not button then return false, "could not create the button: " .. tostring(button) end
	host.controls.pobLink = button
	return true, "attached"
end

--- Wrap the build tab's Init so the button survives PoB rebuilding its controls.
-- Called every frame by the bridge's frame hook; cheap once hooked.
function PobLink.InstallHook(main)
	local build = current_build()
	if not build then return false, "no build tab open yet" end
	if build.__pobLinkHooked then
		if not (build.controls and build.controls.pobLink) then pcall(PobLink.AttachTopBar, build) end
		return true, "already hooked"
	end
	local original = build.Init
	if type(original) ~= "function" then return false, "build tab has no Init method" end
	build.Init = function(self, ...)
		local results = { original(self, ...) }
		local live = _G.PobLink or PobLink
		pcall(live.AttachTopBar, self)
		return unpack(results)
	end
	build.__pobLinkHooked = true
	if build.controls then pcall(PobLink.AttachTopBar, build) end
	return true, "hooked"
end

_G.PobLink = PobLink
return PobLink
