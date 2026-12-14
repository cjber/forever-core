-- #1226: sim:setScreen sets the simulated screen size in UIParent units so wide windows such as Professions and the
-- bank can stay open side by side, and keeps that size across sim:reload().
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local function assertSize(sim, width, height, label)
	local G = sim.G
	assert(sim.screenWidth == width and sim.screenHeight == height, label .. ": sim.screenWidth/Height")
	assert(G.GetScreenWidth() == width and G.GetScreenHeight() == height, label .. ": GetScreenWidth/Height")
	local uw, uh = G.UIParent:GetSize()
	assert(uw == width and uh == height, label .. ": UIParent:GetSize")
	assert(G.UIParent:GetRight() == width and G.UIParent:GetTop() == height, label .. ": UIParent edges")
	local ww, wh = G.WorldFrame:GetSize()
	assert(ww == width and wh == height, label .. ": WorldFrame:GetSize")
	local wl, wb, wrWidth, wrHeight = G.WorldFrame:GetRect()
	assert(wl == 0 and wb == 0 and wrWidth == width and wrHeight == height, label .. ": WorldFrame:GetRect")
	local rx, ry, rw, rh = sim:rect(G.UIParent)
	assert(rx == 0 and ry == 0 and rw == width and rh == height, label .. ": sim:rect(UIParent)")
	local wx, wy, wrw, wrh = sim:rect(G.WorldFrame)
	assert(wx == 0 and wy == 0 and wrw == width and wrh == height, label .. ": sim:rect(WorldFrame)")
end

local function installBankImpls(sim)
	local G = sim.G
	sim.impl["C_Bank.AreAnyBankTypesViewable"] = function()
		return true
	end
	sim.impl["C_Bank.CanViewBank"] = function(bankType)
		return bankType == G.Enum.BankType.Character
	end
	sim.impl["C_Bank.FetchMaxNumBankTabs"] = function()
		return 1
	end
	sim.impl["C_Bank.FetchNumPurchasedBankTabs"] = function()
		return 1
	end
	sim.impl["C_Bank.FetchPurchasedBankTabData"] = function()
		return {}
	end
	sim.impl["C_Bank.FetchNextPurchasableBankTabData"] = function() end
end

local function openBank(sim)
	sim.events.fire("PLAYER_INTERACTION_MANAGER_FRAME_SHOW", sim.G.Enum.PlayerInteractionType.Banker)
	sim:advance(0.1)
end

local function closeBank(sim)
	local G = sim.G
	sim.events.fire("PLAYER_INTERACTION_MANAGER_FRAME_HIDE", G.Enum.PlayerInteractionType.Banker)
	sim:input(function()
		G.HideUIPanel(G.BankFrame)
	end)
	sim:advance(0.1)
	assert(not G.BankFrame:IsShown(), "the native bank closed")
end

-- Default screen is 1366x768, where opening the bank hides Professions.
local sim = Sim.new({ addon = false })
local G = sim.G
assertSize(sim, 1366, 768, "default")

-- Invalid sizes are rejected and leave the screen unchanged.
for _, bad in ipairs({
	{ 0, 768 },
	{ -100, 768 },
	{ 1366, 0 },
	{ 1366, -1 },
	{ "1920", 768 },
	{ 1920, "1080" },
	{ nil, 768 },
	{ 1920, nil },
	{ 0 / 0, 768 },
	{ math.huge, 768 },
	{ 1920, -math.huge },
}) do
	local ok, err = pcall(function()
		sim:setScreen(bad[1], bad[2])
	end)
	assert(not ok, "setScreen must reject " .. tostring(bad[1]) .. ", " .. tostring(bad[2]))
	assert(
		tostring(err):find("positive", 1, true),
		"rejected size error should explain positive numbers: " .. tostring(err)
	)
end
assertSize(sim, 1366, 768, "unchanged after rejected sizes")

sim.world.professions = {
	{
		skillLineID = 185,
		name = "Cooking",
		skill = 120,
		max = 225,
		categories = { { id = 1, name = "Food" } },
		recipes = {
			{ id = 2539, name = "Spiced Wolf Meat", category = 1, itemID = 2680 },
		},
	},
}
installBankImpls(sim)
sim:login()

sim:openProfessions(185)
assert(G.ProfessionsFrame:IsShown(), "Professions opens on default screen")
openBank(sim)
assert(G.BankFrame:IsShown(), "the native bank opens on default screen")
assert(not G.ProfessionsFrame:IsShown(), "opening the bank hides Professions on the default 1366x768 screen")
closeBank(sim)

-- Widening after login fires DISPLAY_SIZE_CHANGED and both roots' OnSizeChanged untainted, and lets both panels
-- stay open.
local displayEvents = 0
local listener = G.CreateFrame("Frame")
listener:RegisterEvent("DISPLAY_SIZE_CHANGED")
listener:SetScript("OnEvent", function()
	displayEvents = displayEvents + 1
end)

local sizeCalls = { UIParent = {}, WorldFrame = {} }
for _, name in ipairs({ "UIParent", "WorldFrame" }) do
	G[name]:SetScript("OnSizeChanged", function(_, width, height)
		sizeCalls[name][#sizeCalls[name] + 1] = {
			width = width,
			height = height,
			taint = sim.taint.current,
		}
	end)
end
-- Record sizePass's baseline for the anchored WorldFrame before resizing.
sim:advance(0.1)
assert(#sizeCalls.UIParent == 0 and #sizeCalls.WorldFrame == 0, "baseline tick fires no OnSizeChanged")

sim.taint.set("ForeignAddon", { addon = "ForeignAddon", kind = "execution" })
local returned = sim:setScreen(2200, 1200)
sim.taint.set(nil)
assert(returned == sim, "setScreen returns sim")
assertSize(sim, 2200, 1200, "widened after login")
assert(displayEvents == 1, "widening after login fires DISPLAY_SIZE_CHANGED once")
assert(#sizeCalls.UIParent == 1, "UIParent OnSizeChanged fires once during setScreen")
assert(
	sizeCalls.UIParent[1].width == 2200 and sizeCalls.UIParent[1].height == 1200,
	"UIParent OnSizeChanged receives the new size"
)
assert(
	sizeCalls.UIParent[1].taint == nil,
	"UIParent OnSizeChanged runs untainted, got " .. tostring(sizeCalls.UIParent[1].taint)
)
assert(#sizeCalls.WorldFrame == 0, "WorldFrame OnSizeChanged waits for the next sizePass")

sim:advance(0.1)
assert(#sizeCalls.UIParent == 1, "UIParent OnSizeChanged does not re-fire on the next frame")
assert(#sizeCalls.WorldFrame == 1, "WorldFrame OnSizeChanged fires once on the next frame")
assert(
	sizeCalls.WorldFrame[1].width == 2200 and sizeCalls.WorldFrame[1].height == 1200,
	"WorldFrame OnSizeChanged receives the new size"
)
assert(
	sizeCalls.WorldFrame[1].taint == nil,
	"WorldFrame OnSizeChanged runs untainted, got " .. tostring(sizeCalls.WorldFrame[1].taint)
)

-- Calling setScreen with the same size is a no-op for DISPLAY_SIZE_CHANGED and OnSizeChanged.
sim:setScreen(2200, 1200)
sim:advance(0.1)
assert(displayEvents == 1, "unchanged setScreen does not re-fire DISPLAY_SIZE_CHANGED")
for _, name in ipairs({ "UIParent", "WorldFrame" }) do
	assert(#sizeCalls[name] == 1, name .. " OnSizeChanged does not re-fire when size is unchanged")
end

local farRight = G.CreateFrame("Frame", "ScreenSizeSpecFarRight", G.UIParent)
farRight:SetSize(100, 100)
farRight:SetPoint("BOTTOMLEFT", G.UIParent, "BOTTOMLEFT", 1800, 100)
sim:expectOnScreen(farRight)

sim:openProfessions(185)
assert(G.ProfessionsFrame:IsShown(), "Professions opens on widened screen")
openBank(sim)
assert(G.BankFrame:IsShown(), "the native bank opens on widened screen")
assert(G.ProfessionsFrame:IsShown(), "Professions stays shown beside the bank on a wide screen")
closeBank(sim)
sim:closeProfessions()
sim:expectNoErrors()

-- Screen size survives sim:reload().
local reloaded = sim:reload()
assertSize(reloaded, 2200, 1200, "after reload")
reloaded:expectNoErrors()

-- setScreen is also callable before sim:login() and survives login and reload.
local pre = Sim.new({ addon = false })
pre:setScreen(1920, 900)
assertSize(pre, 1920, 900, "before login")
pre:login()
assertSize(pre, 1920, 900, "after login from pre-login setScreen")
local preReloaded = pre:reload()
assertSize(preReloaded, 1920, 900, "after reload from pre-login setScreen")
pre:expectNoErrors()
preReloaded:expectNoErrors()

print("screen_size_spec: passed")
