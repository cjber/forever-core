-- Run from tooling/ with luajit tests/sim/transform_local_limit_spec.lua.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
package.path = here .. "../../forever_sim/?.lua;" .. package.path

local Transform = require("transform")
local Taint = require("taint")

for _, count in ipairs({ 199, 200 }) do
	local lines = { "local t = { update = function(self, ...) self.x, self[2] = ... end }" }
	for i = 2, count do
		lines[#lines + 1] = "local v" .. i
	end
	lines[#lines + 1] = "function t:append(...) self[#self + 1], self[#self + 2] = ... end"
	lines[#lines + 1] = "t.x = 3"
	lines[#lines + 1] = "t[1], t.x, v2 = t.x, ..."
	lines[#lines + 1] = "t:update(v2, t.x)"
	lines[#lines + 1] = "t:append(7, 8)"
	lines[#lines + 1] = "return t[1], t[2], t[3], t[4], t.x, v2"
	local src = table.concat(lines, "\n")
	local name = "=chunk with " .. count .. " locals"
	local original = assert(loadstring(src, name))
	local rewritten = assert(loadstring(Transform.rewrite(src, "X"), name))
	local env = { __fst = function() end }
	Taint.installHelpers(env)
	setfenv(rewritten, env)
	local expected = { original(4, 5) }
	local actual = { rewritten(4, 5) }
	assert(#actual == #expected, name .. " returned the wrong number of values")
	for i, value in ipairs(expected) do
		assert(actual[i] == value, name .. " changed return value " .. i)
	end
end

print("transform_local_limit_spec: 199- and 200-local chunks compile and execute")

local function rewrite(src, env)
	env.__fst = function() end
	Taint.installHelpers(env)
	return setfenv(assert(loadstring(Transform.rewrite(src, "X"), "@massign.lua")), env)
end

local failed = 0
local function test(label, fn)
	local ok, err = pcall(fn)
	if not ok then
		failed = failed + 1
		print("FAIL " .. label .. ": " .. tostring(err))
	end
end

test("an RHS can change the environment for a global target", function()
	local old, new, t = {}, {}, {}
	local function rhs()
		setfenv(2, new)
		return 3, 4
	end
	rewrite("local t, rhs = ...; t[1], g = rhs()", old)(t, rhs)
	assert(t[1] == 3 and new.g == 4 and old.g == nil, "global written to the wrong environment")
end)

test("61 local Name targets need no generated upvalues", function()
	local names = {}
	for i = 1, 61 do
		names[i] = "v" .. i
	end
	local list = table.concat(names, ", ")
	local src = "local t = {}; local " .. list .. "; t[1], " .. list .. " = 1, ...; return t[1], v1, v61"
	local input = { [1] = 2, [61] = 62 }
	local a, b, c = rewrite(src, {})(unpack(input, 1, 61))
	assert(a == 1 and b == 2 and c == 62, "wide assignment lost values")
end)

test("an addon local can share a former parameter name", function()
	local src = "local t, __fsi_o2 = {}, 0; __fsi_o2, t[1] = 3, 4; return __fsi_o2, t[1]"
	local a, b = rewrite(src, {})()
	assert(a == 3 and b == 4, "assignment shadowed the addon local")
end)

test("mixed assignments preserve nils and adjust the RHS to the target count", function()
	local src = [[
local t, a, b, c = { 9 }, 9, 9, 9
t[1], a, t[2], b, c = ...
return t[1], a, t[2], b, c
]]
	local chunk = rewrite(src, {})
	local a, b, c, d, e = chunk(nil, nil, 3, 4)
	assert(a == nil and b == nil and c == 3 and d == 4 and e == nil, "missing values were not padded")
	a, b, c, d, e = chunk(1, nil, 3, 4, 5, 6)
	assert(a == 1 and b == nil and c == 3 and d == 4 and e == 5, "extra values were not truncated")
end)

test("a multiline table operand keeps its source line", function()
	local src = "local g\n(... + 1)[1],\n g = 1, 2"
	local ok, err = pcall(rewrite(src, {}))
	assert(not ok and tostring(err):find("massign.lua:2:", 1, true), tostring(err))
end)

test("both append indices are computed before the first write", function()
	local src = "local t = {}; t[#t + 1], t[#t + 2] = 1, 2; return t[1], t[2], #t"
	local a, b, n = rewrite(src, {})()
	assert(a == 1 and b == 2 and n == 2, "append left a hole")
end)

assert(failed == 0, failed .. " multiple assignment regressions")
print("transform_local_limit_spec: multiple assignment regressions pass")
