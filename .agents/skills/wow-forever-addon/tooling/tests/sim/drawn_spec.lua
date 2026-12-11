-- A shown region with no anchor point is visible, as in the client, but nothing is drawn for it or for regions
-- anchored to it. sim:drawn and sim:expectDrawn catch what IsVisible alone lets pass.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")
local sim = Sim.new({ addon = false })
sim:login()
local G = sim.G

local holder = G.CreateFrame("Frame", "DrawnSpecHolder", G.UIParent)
holder:SetSize(200, 100)
local text = holder:CreateFontString(nil, "OVERLAY", "GameFontNormal")
text:SetPoint("TOPLEFT", holder, "TOPLEFT", 4, -4)
text:SetText("Drawn")

assert(holder:IsVisible(), "a shown unanchored frame is visible")
assert(text:IsVisible(), "its FontString is visible")
assert(not sim:drawn(holder), "an unanchored holder is not drawn")
assert(not sim:drawn(text), "a text anchored to an unanchored holder is not drawn")

local ok, err = pcall(function()
	sim:expectDrawn(text)
end)
assert(not ok, "expectDrawn fails for text anchored to an unanchored holder")
assert(err:find("is not drawn", 1, true), "the error says it is not drawn: " .. tostring(err))
assert(err:find("DrawnSpecHolder has no anchor point", 1, true), "the error names the holder: " .. tostring(err))

holder:SetPoint("CENTER")
assert(holder:IsVisible(), "the holder stays visible")
assert(sim:drawn(holder), "a placed holder is drawn")
assert(sim:drawn(text), "its text is drawn once the holder is placed")
sim:expectDrawn(text)
assert(sim:drawn("DrawnSpecHolder"), "drawn accepts a global name")

local full = G.CreateFrame("Frame", "DrawnSpecFull", G.UIParent)
full:SetAllPoints()
assert(full:GetNumPoints() == 2, "SetAllPoints sets two points")
assert(sim:drawn(full), "SetAllPoints alone places a frame")

local hidden = G.CreateFrame("Frame", "DrawnSpecHidden", G.UIParent)
hidden:SetSize(10, 10)
hidden:SetPoint("CENTER")
hidden:Hide()
assert(not sim:drawn(hidden), "a hidden frame is not drawn")
ok, err = pcall(function()
	sim:expectDrawn(hidden)
end)
assert(not ok, "expectDrawn fails for a hidden frame")
assert(err:find("is not drawn: hidden", 1, true), "the error says hidden: " .. tostring(err))

-- OnUpdate keeps ticking for a shown frame with no anchor: visible is the dispatch rule, as in the client.
local ticks = 0
local timer = G.CreateFrame("Frame")
timer:SetScript("OnUpdate", function()
	ticks = ticks + 1
end)
assert(not sim:drawn(timer), "an unanchored timer frame is not drawn")
sim:advance(0.1)
assert(ticks > 0, "an unanchored frame still gets OnUpdate")

sim:expectNoErrors()
print("drawn_spec: passed")
