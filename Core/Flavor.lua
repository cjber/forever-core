-- The WoW client flavor this copy of ForeverCore is running on: Forever, Retail, Mists Classic, Anniversary or
-- Classic Era. Detection uses WOW_PROJECT_ID when the client provides it, with the interface number from
-- GetBuildInfo as the fallback and as the way to recognise early Forever builds that reported WOW_PROJECT_MAINLINE.
-- Addons read ForeverCore.flavor instead of branching on WOW_PROJECT_ID or an interface number themselves.

local _, ns = ...

local FLAVORS = {
	forever = { key = "forever", name = "Forever", interface = 16001, project = 18 },
	retail = { key = "retail", name = "Retail", interface = 120107, project = 1 },
	mists = { key = "mists", name = "Mists Classic", interface = 50504, project = 19 },
	anniversary = { key = "anniversary", name = "Anniversary", interface = 20506, project = 5 },
	classic = { key = "classic", name = "Classic Era", interface = 11509, project = 2 },
}

-- The game type each WOW_PROJECT_ID names. Wrath (11) and Cataclysm (14) are deliberately not listed: they are not
-- flavors this core knows, so they answer nil rather than being guessed from an interface range.
---@param project any
---@return string?
local function FromProject(project)
	if project == 18 then
		return "forever"
	elseif project == 1 then
		return "retail"
	elseif project == 19 then
		return "mists"
	elseif project == 5 then
		return "anniversary"
	elseif project == 2 then
		return "classic"
	end
end

-- Interface numbers move every patch within a flavor's major version, so these are the current ranges rather than one
-- exact value. Forever's 1.60 series is 16xxx and Classic Era's 1.15 series is 11xxx; retail is 12xxxx.
---@param interface any
---@return string?
local function FromInterface(interface)
	if type(interface) ~= "number" then
		return nil
	elseif interface >= 16000 and interface < 17000 then
		return "forever"
	elseif interface >= 120000 and interface < 130000 then
		return "retail"
	elseif interface >= 50000 and interface < 60000 then
		return "mists"
	elseif interface >= 20000 and interface < 30000 then
		return "anniversary"
	elseif interface >= 10000 and interface < 12000 then
		return "classic"
	end
end

-- Detects the flavor from the two client values, or nil on a client core does not know. Exposed on the namespace so
-- a spec can test every combination without a client.
---@param project any
---@param interface any
---@return string?
function ns.DetectFlavor(project, interface)
	local byProject = FromProject(project)
	if byProject == "retail" and FromInterface(interface) == "forever" then
		return "forever"
	end
	if byProject ~= nil then
		return byProject
	end
	if project == nil then
		return FromInterface(interface)
	end
end

local project = rawget(_G, "WOW_PROJECT_ID")
if type(project) ~= "number" then
	project = nil
end
local interface
local getBuildInfo = rawget(_G, "GetBuildInfo")
if type(getBuildInfo) == "function" then
	local ok, _, _, _, version = pcall(getBuildInfo)
	if ok and type(version) == "number" then
		interface = version
	end
end

local id = ns.DetectFlavor(project, interface)
local flavor = id and FLAVORS[id] or nil

ns.Flavor = {
	id = id,
	name = flavor and flavor.name or nil,
	interface = interface or (flavor and flavor.interface) or nil,
	project = project or (flavor and flavor.project) or nil,
}
