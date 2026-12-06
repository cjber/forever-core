-- WFA-38 object-form hooksecurefunc policy, kept apart from execution taint (cjber/forever-core#1119).
--
-- A client-owned widget is a policy violation even though the client leaves its method slot secure. An
-- addon-created widget is exempt even when a Blizzard template or parent surrounds it. A table literal is traced
-- to its source chunk. A table with no tracked creation is reported as unsupported.
--
-- Run from tooling/: luajit tests/sim/hook_policy_spec.lua
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local passed, failed = 0, 0
local function test(name, fn)
	local ok, err = xpcall(fn, debug.traceback)
	if ok then
		passed = passed + 1
		print(string.format("ok   %s", name))
	else
		failed = failed + 1
		print(string.format("FAIL %s\n  %s", name, tostring(err):gsub("\n", "\n  ")))
	end
end

local function eq(a, b, label)
	if a ~= b then
		error(string.format("%s: expected %s, got %s", label or "value", tostring(b), tostring(a)), 2)
	end
end

local function fixture()
	local sim = Sim.new()
	sim:login()
	return sim
end

local function onlyEntry(sim, addon, label)
	local entries = sim:objectHooks(addon)
	eq(#entries, 1, label or "one object hook")
	return entries[1]
end

test("a native client widget is a WFA-38 violation and keeps its slot secure", function()
	local sim = fixture()
	sim:runAs(
		"HookProbe",
		[[
		hooksecurefunc(WorldMapFrame, "GetMapID", function() end)
	]]
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "violation", "status")
	eq(entry.receiverKind, "client", "receiver kind")
	eq(entry.method, "GetMapID", "method")
	eq(entry.addon, "HookProbe", "caller")
	assert(entry.file and entry.file:find("HookProbe", 1, true), "the caller is the addon chunk")
	eq(sim.taint.slotInfo(sim.G.WorldMapFrame, "GetMapID"), nil, "the method slot stays secure")

	local ok, err = pcall(sim.expectNoDisallowedHooks, sim, "HookProbe")
	assert(not ok, "the policy assertion passed a client-owned hook")
	assert(tostring(err):find("client-owned", 1, true), tostring(err))
	assert(tostring(err):find("WorldMapFrame", 1, true), tostring(err))
end)

test("a globally named hook is allowed and stays out of the object ledger", function()
	local sim = fixture()
	sim:runAs(
		"HookProbe",
		[[
		hooksecurefunc("GetTime", function() end)
	]]
	)
	eq(#sim:objectHooks("HookProbe"), 0, "no object hook")
	sim:expectNoDisallowedHooks("HookProbe")
end)

test("an addon widget with a Blizzard template and parent is exempt", function()
	local sim = fixture()
	sim:runAs(
		"HookProbe",
		[[
		BlizzardTemplateProbe = CreateFrame("Frame", "BlizzardTemplateProbe", UIParent, "BackdropTemplate")
		hooksecurefunc(BlizzardTemplateProbe, "SetPoint", function() end)
	]]
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "exempt", "status")
	eq(entry.receiverKind, "addon", "receiver kind")
	eq(entry.receiverCreator, "HookProbe", "tracked creator")
	sim:expectNoDisallowedHooks("HookProbe")
end)

test("a foreign addon-owned widget is exempt", function()
	local sim = fixture()
	sim:runAs(
		"OwnerAddon",
		[[
		ForeignProbeFrame = CreateFrame("Frame", "ForeignProbeFrame", UIParent)
	]]
	)
	sim:runAs(
		"HookProbe",
		[[
		hooksecurefunc(ForeignProbeFrame, "Show", function() end)
	]]
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "exempt", "status")
	eq(entry.receiverKind, "addon", "receiver kind")
	eq(entry.receiverCreator, "OwnerAddon", "the receiver keeps its owner")
	eq(#sim:objectHooks("OwnerAddon"), 0, "the hook belongs to its caller")
	sim:expectNoDisallowedHooks("HookProbe")
end)

test("a secure client-created child of an addon template widget is client-owned", function()
	local sim = fixture()
	sim:runAs(
		"OwnerAddon",
		[[
		OwnerTemplateProbe = CreateFrame("Frame", "OwnerTemplateProbe", UIParent, "BackdropTemplate")
	]]
	)
	local child = assert(
		sim.templates.compile(
			[[ return function(parent) ClientChildProbe = CreateFrame("Frame", "ClientChildProbe", parent) end ]],
			"Blizzard_Probe/Child.lua"
		)
	)()
	sim.run(child, sim.G.OwnerTemplateProbe)
	sim:runAs(
		"HookProbe",
		[[
		hooksecurefunc(ClientChildProbe, "Show", function() end)
	]]
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "violation", "the child is client-created")
	eq(entry.receiverKind, "client", "receiver kind")
	eq(entry.receiverCreator, nil, "the child has no addon creator")
	local parent = sim.widgets.state[sim.G.OwnerTemplateProbe]
	eq(parent.creator, "OwnerAddon", "the parent is addon-owned, which is not proof either way")
	local ok, err = pcall(sim.expectNoDisallowedHooks, sim, "HookProbe")
	assert(not ok, "the policy assertion passed a client-created child")
	assert(tostring(err):find("client-owned", 1, true), tostring(err))
end)

test("addon literals and the loader namespace have their creation owner", function()
	local sim = fixture()
	local entry = sim:addon(here .. "fixtures/SimTaintClean", "SimTaintClean")
	sim:runAs(
		"SimTaintClean",
		[[
		local ns = ...
		local empty = {}
		empty.Show = function() end
		local filled = { Show = function() end }
		ns.Show = function() end
		hooksecurefunc(empty, "Show", function() end)
		hooksecurefunc(filled, "Show", function() end)
		hooksecurefunc(ns, "Show", function() end)
		]],
		entry.ns
	)
	local hooks = sim:objectHooks("SimTaintClean")
	eq(#hooks, 3, "all table hooks were recorded")
	for _, hook in ipairs(hooks) do
		eq(hook.status, "exempt", "status")
		eq(hook.receiverCreator, "SimTaintClean", "creator")
	end
	sim:expectNoDisallowedHooks("SimTaintClean")
end)

test("a client literal remains client-owned after an addon writes the first field", function()
	local sim = fixture()
	local chunk = assert(sim.templates.compile([[ return {} ]], "Blizzard_Probe/Table.lua"))
	-- A client function can allocate a table while execution inherits addon taint.
	sim.taint.set("HookProbe", { addon = "HookProbe", kind = "execution" })
	local object = chunk()
	sim.taint.set(nil)
	sim:runAs(
		"HookProbe",
		[[
		local object = ...
		object.Show = function() end
		hooksecurefunc(object, "Show", function() end)
		]],
		object
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "violation", "status")
	eq(entry.receiverKind, "client", "receiver kind")
end)

test("a table with untracked creation stays unsupported after an addon writes it", function()
	local sim = fixture()
	sim:runAs(
		"HookProbe",
		[[
		local object = ...
		object.Show = function() end
		hooksecurefunc(object, "Show", function() end)
		]],
		{}
	)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.status, "unsupported", "status")
	eq(entry.receiverKind, "unsupported", "receiver kind")
	local ok, err = pcall(sim.expectNoDisallowedHooks, sim, "HookProbe")
	assert(not ok, "the policy assertion called an unproven table safe")
	assert(tostring(err):find("unsupported", 1, true), tostring(err))
	assert(tostring(err):find("no tracked", 1, true), tostring(err))
end)

test("the immediate addon chunk attributes the hook, not inherited taint", function()
	local sim = fixture()
	sim.taint.registerAddon("HookProbe", "HookProbe")
	sim.taint.registerAddon("OtherAddon", "OtherAddon")
	sim.taint.set("OtherAddon", { addon = "OtherAddon", kind = "execution" })
	local chunk = assert(
		sim.templates.compile([[ hooksecurefunc(WorldMapFrame, "GetMapID", function() end) ]], "HookProbe/stub.lua")
	)
	chunk()
	sim.taint.set(nil)
	local entry = onlyEntry(sim, "HookProbe")
	eq(entry.addon, "HookProbe", "the calling chunk names the addon")
	eq(#sim:objectHooks("OtherAddon"), 0, "inherited taint is not the caller")
end)

test("a protected call uses the Lua caller behind the C frame", function()
	local sim = fixture()
	sim.taint.registerAddon("HookProbe", "HookProbe")
	local chunk = assert(
		sim.templates.compile(
			[[ assert(pcall(hooksecurefunc, WorldMapFrame, "GetMapID", function() end)) ]],
			"HookProbe/Hook.lua"
		)
	)
	chunk()
	eq(onlyEntry(sim, "HookProbe").status, "violation", "protected call is attributed to its addon")
end)

test("Blizzard code under inherited addon taint is not an addon call", function()
	local sim = fixture()
	local chunk = assert(
		sim.templates.compile(
			[[ hooksecurefunc(WorldMapFrame, "GetMapID", function() end) ]],
			"Blizzard_Probe/Hook.lua"
		)
	)
	sim.taint.set("HookProbe", { addon = "HookProbe", kind = "execution" })
	chunk()
	sim.taint.set(nil)
	eq(#sim:objectHooks("HookProbe"), 0, "the immediate Blizzard chunk owns the call")
end)

print(string.format("hook_policy_spec: %d passed, %d failed", passed, failed))
os.exit(failed == 0 and 0 or 1)
