-- sim:reload() keeps the current player's level instead of resetting it to the fresh client's default, without
-- changing an unrelated fresh simulation.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local sim = Sim.new()
local defaultLevel = sim.world.player.level
sim.world.player.level = 10
sim:login()
assert(sim.G.UnitLevel("player") == 10, "starts at level 10")
sim.world.player.level = 11
assert(sim.G.UnitLevel("player") == 11, "levelled to 11")

local reloaded = sim:reload()
assert(reloaded.G.UnitLevel("player") == 11, "level survives a reload")
reloaded:expectNoErrors()

local fresh = Sim.new()
fresh:login()
assert(fresh.G.UnitLevel("player") == defaultLevel, "a fresh simulation keeps the default level")
fresh:expectNoErrors()
print("reload_level_spec: ok")
