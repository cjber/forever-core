-- sim:reload() keeps the Blizzard addons a scenario loaded before login, which stand for addons the client loads on
-- every boot (the player frame for an addon that hooks it), and drops one loaded after login, which a reload unloads
-- until it is asked for again.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local sim = Sim.new({ addon = false })
assert(sim.G.PlayerFrame_ToPlayerArt == nil, "the boot skips the unit frames")
sim:loadBlizzard("Blizzard_UnitFrame")
sim:login()
sim:loadBlizzard("Blizzard_ZoneAbility")
assert(type(sim.G.PlayerFrame_ToPlayerArt) == "function", "loaded by name before login")

local reloaded = sim:reload()
assert(type(reloaded.G.PlayerFrame_ToPlayerArt) == "function", "a Blizzard addon loaded before login survives a reload")
assert(
	#reloaded.bootBlizzard == 1 and reloaded.bootBlizzard[1] == "Blizzard_UnitFrame",
	"only the boot set is replayed"
)
assert(reloaded:reload().G.PlayerFrame_ToPlayerArt, "and every reload after it")
print("reload_blizzard: ok")
