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
