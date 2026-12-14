-- One-node table taint (cjber/forever-core#1224): a table that has only ever held one string key at a time keeps
-- its taint when the field is set to nil, and the next string key takes the one node, which is why the old field
-- is then secure. Addon code writes the fields through the instrumented helpers; a secure Blizzard chunk reads them.
--
-- Run from tooling/: luajit tests/sim/taint_node_spec.lua
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local ADDON = "NodeTaintProbe"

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

local sim = Sim.new()
sim.taint.registerAddon(ADDON, ADDON)

-- Runs an addon chunk that builds a table, writes its fields and returns it, so the sim's constructor sees `{}`.
-- A client dispatch returns the chunk's values; Sim:run discards them. Trailing arguments reach the chunk's `...`.
local function chunk(source, ...)
	local compiled = assert(sim.templates.compile(source, ADDON .. "/stub.lua"))
	local ok, t = sim.taint.dispatch(nil, compiled, ...)
	assert(ok, "the addon chunk failed")
	assert(type(t) == "table", "the addon chunk returned no table")
	return t
end

-- A secure client chunk: it reads the field through the instrumented getter and reports its own taint before and
-- after that read.
local reader = assert(sim.G.loadstring(
	[[
	return function(t, k)
		local before = issecure()
		local value = t[k]
		return before, issecure(), value
	end
]],
	"Blizzard_Probe/Node.lua"
))()

-- Returns whether the read left execution tainted, and the value read.
local function secureRead(t, k)
	local ok, before, after, value = sim.taint.dispatch(nil, reader, t, k)
	assert(ok, "the secure read failed")
	assert(before, "the reader did not start secure")
	return not after, value
end

test("a field set to nil keeps its taint", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.A = nil
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "nil cleared the taint")
end)

test("a second string key takes the one node, so the first field is secure", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(sim.G.issecurevariable(t, "A"), "the old field stayed tainted")
	local recorded = sim.taint.slotInfo(t, "B")
	assert(recorded and recorded.addon == ADDON, "B's writer was not recorded")
	local tainted, value = secureRead(t, "A")
	assert(value == nil, "t.A is nil")
	assert(not tainted, "a secure read of the nil field tainted execution")
	local taintedB = secureRead(t, "B")
	assert(taintedB, "a secure read of B did not pick up the addon's taint")
end)

test("a second live key stops the table's tracking", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.C = 2
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared while the table held two keys")
end)

test("a table that once held two keys keeps the taint", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.C = 2
		t.C = nil
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after the table had grown")
end)

test("a __newindex metamethod stops the table's tracking", function()
	local t = chunk([[
		local t = setmetatable({}, { __newindex = function(tt, k, v) rawset(tt, k, v) end })
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared through a metamethod")
end)

test("a numeric key stops the table's tracking", function()
	local t = chunk([[
		local t = {}
		t[1] = 1
		t[1] = nil
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after a numeric key")
end)

test("the table library stops the table's tracking", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.A = nil
		table.insert(t, 1)
		table.remove(t)
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after table.insert")
end)

test("a table built with fields is not tracked", function()
	local t = chunk([[
		local t = { A = 1 }
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared on a table built with fields")
end)

test("a literal of nil fields reserves nodes and is not tracked", function()
	local one = chunk([[
		local t = { A = nil }
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(one, "A"), "{ A = nil } was tracked as an empty literal")

	local two = chunk([[
		local t = { A = nil, B = nil }
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(two, "A"), "{ A = nil, B = nil } was tracked as an empty literal")
end)

test("a native write before the first field write stops the table's tracking", function()
	-- The host's own rawset fills the table the way native code would; only the sim's slot helper is bypassed.
	local t = chunk("return {}")
	rawset(t, "X", 1)
	rawset(t, "Y", 2)
	chunk("local t = ...\nt.A = 1\nreturn t", t)
	rawset(t, "X", nil)
	rawset(t, "Y", nil)
	chunk("local t = ...\nt.A = nil\nt.B = 1\nreturn t", t)
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after the table had been filled natively")
end)

test("wipe stops the table's tracking", function()
	local t = chunk([[
		local t = {}
		wipe(t)
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after wipe")
end)

test("table.sort stops the table's tracking", function()
	local t = chunk([[
		local t = {}
		table.sort(t)
		t.A = 1
		t.A = nil
		t.B = 1
		return t
	]])
	assert(not sim.G.issecurevariable(t, "A"), "A was cleared after table.sort")
end)

test("a nil write to an absent key takes the node", function()
	local t = chunk([[
		local t = {}
		t.A = 1
		t.A = nil
		t.B = nil
		t.C = 1
		return t
	]])
	assert(sim.G.issecurevariable(t, "A"), "A stayed tainted after its node moved to B")
	assert(sim.G.issecurevariable(t, "B"), "B stayed tainted after its node moved to C")
	assert(not sim.G.issecurevariable(t, "C"), "C did not keep its writer's taint")
end)

print(string.format("taint_node_spec: %d passed, %d failed", passed, failed))
os.exit(failed == 0 and 0 or 1)
