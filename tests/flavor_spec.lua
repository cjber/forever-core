-- ForeverCore.flavor: detect the client flavor from WOW_PROJECT_ID and the GetBuildInfo interface number, including
-- early Forever builds whose WOW_PROJECT_ID was WOW_PROJECT_MAINLINE, and leave unknown clients as nil.
local checks = 0
local function check(value, message)
	assert(value, message)
	checks = checks + 1
end
local function equal(actual, expected, label)
	checks = checks + 1
	if actual ~= expected then
		error(("%s: expected %s, got %s"):format(label, tostring(expected), tostring(actual)), 2)
	end
end

local function Load(client)
	local env = {
		WOW_PROJECT_ID = client.project,
		GetBuildInfo = function()
			return "1.60.1", "70425", "Oct 16 2026", client.interface, "", "", client.interface
		end,
	}
	env._G = env
	setmetatable(env, { __index = _G })
	local ns = {}
	local chunk = assert(loadfile("Core/Flavor.lua"))
	setfenv(chunk, env)
	chunk("ForeverCore", ns)
	return ns.Flavor
end

local cases = {
	{ project = 18, interface = 16001, id = "forever", name = "Forever" },
	{ project = 1, interface = 120107, id = "retail", name = "Retail" },
	{ project = 1, interface = 16001, id = "forever", name = "Forever" },
	{ project = 19, interface = 50504, id = "mists", name = "Mists Classic" },
	{ project = 5, interface = 20506, id = "anniversary", name = "Anniversary" },
	{ project = 2, interface = 11509, id = "classic", name = "Classic Era" },
	{ project = nil, interface = 16002, id = "forever", name = "Forever" },
	{ project = nil, interface = 120200, id = "retail", name = "Retail" },
	{ project = nil, interface = 50504, id = "mists", name = "Mists Classic" },
	{ project = nil, interface = 20506, id = "anniversary", name = "Anniversary" },
	{ project = nil, interface = 11509, id = "classic", name = "Classic Era" },
	{ project = 11, interface = 30405, id = nil, name = nil },
	{ project = nil, interface = nil, id = nil, name = nil },
}
for _, case in ipairs(cases) do
	local flavor = Load(case)
	local label = ("project %s, interface %s"):format(tostring(case.project), tostring(case.interface))
	equal(flavor.id, case.id, label .. " id")
	equal(flavor.name, case.name, label .. " name")
	equal(flavor.interface, case.interface, label .. " interface")
	if case.project ~= nil then
		equal(flavor.project, case.project, label .. " project")
	end
end

-- The pure detector answers without a client for every known project and interface range.
local ns = {}
local chunk = assert(loadfile("Core/Flavor.lua"))
setfenv(chunk, setmetatable({ _G = {}, GetBuildInfo = function() end }, { __index = _G }))
chunk("ForeverCore", ns)
local detect = ns.DetectFlavor
equal(detect(18, 16001), "forever", "Forever project")
equal(detect(1, 16001), "forever", "early Forever interface over the mainline project")
equal(detect(1, 120107), "retail", "Retail project")
equal(detect(19, 50504), "mists", "Mists project")
equal(detect(5, 20506), "anniversary", "Anniversary project")
equal(detect(2, 11509), "classic", "Classic Era project")
equal(detect(nil, 16001), "forever", "Forever interface fallback")
equal(detect(nil, 120107), "retail", "Retail interface fallback")
equal(detect(nil, 50504), "mists", "Mists interface fallback")
equal(detect(nil, 20506), "anniversary", "Anniversary interface fallback")
equal(detect(nil, 11509), "classic", "Classic Era interface fallback")
equal(detect(11, 30405), nil, "an unlisted project stays unknown")
check(detect(nil, 30405) == nil, "an unlisted interface stays unknown")

print(("flavor_spec: %d checks passed"):format(checks))
