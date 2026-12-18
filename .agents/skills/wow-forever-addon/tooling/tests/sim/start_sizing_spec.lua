-- Frame:StartSizing exists, honours IsResizable, and StopMovingOrSizing clamps the size to the resize bounds.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local sim = Sim.new({ addon = false })
sim:login()
local G = sim.G

local function grip(frame, width, height)
	frame:StartSizing("BOTTOMRIGHT", true)
	frame:SetSize(width, height)
	frame:StopMovingOrSizing()
	local w, h = frame:GetSize()
	return w, h
end

local frame = G.CreateFrame("Frame", nil, G.UIParent)
frame:SetSize(300, 200)
frame:SetResizeBounds(200, 150, 400, 300)

-- A frame that is not resizable ignores the grip: the size set between press and release is kept as set.
local w, h = grip(frame, 900, 10)
assert(w == 900 and h == 10, "a frame that is not resizable is not clamped, got " .. w .. "x" .. h)

frame:SetSize(300, 200)
frame:SetResizable(true)
w, h = grip(frame, 900, 10)
assert(w == 400 and h == 150, "oversized width and undersized height clamp to the bounds, got " .. w .. "x" .. h)

w, h = grip(frame, 250, 220)
assert(w == 250 and h == 220, "a size inside the bounds is kept, got " .. w .. "x" .. h)

-- Without a maximum, only the minimum applies; the release ends the sizing, so a later release does not clamp.
local open = G.CreateFrame("Frame", nil, G.UIParent)
open:SetResizable(true)
open:SetResizeBounds(100, 100)
w, h = grip(open, 50, 5000)
assert(w == 100 and h == 5000, "no maximum leaves the size alone, got " .. w .. "x" .. h)
open:SetSize(10, 10)
open:StopMovingOrSizing()
w, h = open:GetSize()
assert(w == 10 and h == 10, "StopMovingOrSizing outside a sizing does nothing, got " .. w .. "x" .. h)

sim:expectNoErrors()
print("start_sizing_spec: passed")
