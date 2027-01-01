-- EQ Objective Tracker hides the game's tracker and draws its own list. Its window can be taller than its quests and
-- can hide by alpha alone, so the column goes by the public GetListBounds() (UIParent units, nil while nothing is
-- drawn) and never reads the window itself.
local harness = dofile("tests/tracker_host_harness.lua")

local function Eqot(ctx, bounds)
	local eqot = { bounds = bounds, native = false, raises = false }
	local api = {}
	function api.GetListBounds(self)
		assert(self == api, "GetListBounds is a method")
		if eqot.raises then
			error("EQOT raised")
		end
		local b = eqot.bounds
		if b then
			return b.left, b.right, b.top, b.bottom
		end
	end
	function api.UsesBlizzardTracker()
		return eqot.native
	end
	ctx.env.EQObjectiveTracker = {
		GetModule = function(_, name)
			return name == "API" and api or nil
		end,
	}
	ctx.env.EQOTTrackerFrame = setmetatable({}, {
		__index = function(_, key)
			error("the host read EQOT's window: " .. tostring(key))
		end,
	})
	eqot.api = api
	return eqot
end

local function Under(ctx, bounds)
	local point = ctx.host.point
	local toHost = ctx.parent:GetEffectiveScale() / ctx.host:GetEffectiveScale()
	return point[1] == "TOPLEFT"
		and point[2] == ctx.parent
		and point[3] == "BOTTOMLEFT"
		and math.abs(point[4] - bounds.left * toHost) < 0.01
		and math.abs(point[5] - bounds.bottom * toHost) < 0.01
end

local function LeftOf(ctx, bounds)
	local point = ctx.host.point
	local toHost = ctx.parent:GetEffectiveScale() / ctx.host:GetEffectiveScale()
	return point[1] == "TOPRIGHT"
		and math.abs(point[4] - bounds.left * toHost) < 0.01
		and math.abs(point[5] - bounds.top * toHost) < 0.01
end

local function UnderGame(ctx)
	local point = ctx.host.point
	return point[1] == "TOPLEFT" and point[4] == ctx.nativeRect.left and point[5] == ctx.nativeRect.line
end

local function Sample(ctx)
	ctx.stepUpdates()
	ctx.drain()
end

local function Kind(ctx)
	return ctx.ns.TrackerHost.Debug():match("list=(%S+)")
end

local function New(settings, bounds)
	local ctx = harness.new({ hostSettings = settings })
	local eqot = Eqot(ctx, bounds)
	ctx.showTracker(false)
	ctx.tickDelayed()
	return ctx, eqot
end

local START = { left = 500, right = 815, top = 800, bottom = 600 }

-- The menu's three choices go by EQOT's list rather than the hidden game tracker's old corner.
local t, eqot = New({ attached = false, placement = "left", x = 100, y = -300 }, START)
local host = t.ns.TrackerHost
host.SetPlacement("under")
t.drain()
t.check(Under(t, START), "Under the quest tracker puts the column under EQOT's last line")
t.check(Kind(t) == "eqot", "and the diagnostic names eqot")
host.SetPlacement("left")
t.drain()
t.check(LeftOf(t, START), "Left of the quest tracker pins it to EQOT's top left corner")

-- Growing, shrinking and moving are followed with no client event, by the sampler alone.
host.SetPlacement("under")
t.drain()
t.settle()
t.check(#t.updateFrames() == 1, "only the list's sampler still runs")
for _, bounds in ipairs({
	{ left = 500, right = 815, top = 800, bottom = 450 },
	{ left = 500, right = 815, top = 800, bottom = 780 },
	{ left = 300, right = 615, top = 900, bottom = 700 },
}) do
	eqot.bounds = bounds
	t.pollList()
	t.check(Under(t, bounds), "the column follows EQOT's list to " .. bounds.left .. "," .. bounds.bottom)
end

local folded = { left = 300, right = 615, top = 900, bottom = 880 }
local unfolded = eqot.bounds
local followed = t.moveAndReturn(function()
	eqot.bounds = folded
end, function()
	eqot.bounds = unfolded
end)
t.check(followed == folded.bottom, "a click that folds the list moves the column")
t.check(Under(t, unfolded), "and unfolding it by key before the next sample moves it back")

-- Turning on EQOT's option for the game's tracker gives the column back to it, with no client event.
t.settle()
eqot.native = true
t.showTracker(true)
t.pollList()
t.check(UnderGame(t), "the column returns under the game's tracker")
eqot.native = false
t.showTracker(false)
t.recheck("QUEST_LOG_UPDATE")
t.check(Under(t, unfolded), "and back under EQOT's list with the option off")

-- With no room under the list the column goes beside it, and Always stay under keeps it below.
local low = { left = 500, right = 815, top = 800, bottom = 20 }
eqot.bounds = low
Sample(t)
Sample(t)
t.check(LeftOf(t, low), "with no room below, Under falls back beside EQOT's list")
host.SetStayUnder(true)
t.drain()
t.check(Under(t, low), "Always stay under keeps the column under EQOT's list")

-- The bounds are in UIParent's units, whatever the two scales are.
local WIDE = { left = 300, right = 615, top = 800, bottom = 600 }
local scaled = harness.new({ hostSettings = { attached = true, placement = "under", scale = 1.5 } })
Eqot(scaled, WIDE)
scaled.parent.effectiveScale = 0.5
scaled.showTracker(false)
scaled.tickDelayed()
scaled.check(scaled.host:GetEffectiveScale() ~= scaled.parent:GetEffectiveScale(), "the two scales differ")
scaled.check(Under(scaled, WIDE), "the column converts EQOT's bounds to its own scale")

-- A locked column follows the list both ways, with Always stay under on or off.
for _, stayUnder in ipairs({ false, true }) do
	local locked, lockedEqot = New({ attached = true, placement = "under", stayUnder = stayUnder }, START)
	locked.ns.TrackerHost.SetLocked(true)
	for _, bottom in ipairs({ 700, 500 }) do
		lockedEqot.bounds = { left = 500, right = 815, top = 800, bottom = bottom }
		Sample(locked)
		locked.check(Under(locked, lockedEqot.bounds), "a locked column follows EQOT's last line to " .. bottom)
	end
end

-- Hidden by its own rules (combat, instances), EQOT answers nil and the column holds its place, beside EllesmereUI's
-- hidden list too, which EQOT keeps off screen.
local held, heldEqot = New({ attached = true, placement = "under" }, START)
local ellesmere = held.env.CreateFrame("Frame", "EUI_CustomQuestTracker", held.parent)
ellesmere.left, ellesmere.top, ellesmere.height, ellesmere.shown = 50, 400, 100, false
held.env.EUI_CustomQuestTracker = ellesmere
heldEqot.bounds = nil
Sample(held)
held.recheck("QUEST_LOG_UPDATE")
held.check(Under(held, START), "a hidden EQOT list keeps the column where it was")
held.check(Kind(held) == "eqot", "and still names eqot")
held.showTracker(true)
Sample(held)
held.check(UnderGame(held), "the game's tracker back on screen takes the column")

-- With EQOT's option for the game's tracker on, EQOT is not a source.
local native, nativeEqot = New({ attached = true, placement = "under" }, nil)
nativeEqot.native = true
native.showTracker(true)
native.recheck("QUEST_LOG_UPDATE")
native.check(UnderGame(native) and Kind(native) == "list", "EQOT on the game's tracker leaves the column under it")
ellesmere = native.env.CreateFrame("Frame", "EUI_CustomQuestTracker", native.parent)
ellesmere.left, ellesmere.top, ellesmere.height = 700, 700, 100
native.env.EUI_CustomQuestTracker = ellesmere
native.recheck("QUEST_LOG_UPDATE")
native.check(Kind(native) == "ellesmere", "and EllesmereUI's list is followed as without EQOT")
ellesmere.shown = false
native.recheck("QUEST_LOG_UPDATE")
native.check(Kind(native) == "ellesmere", "its place held while EllesmereUI hides it")

-- An EQOT that raises, or one from before GetListBounds, never breaks the column.
local broken, brokenEqot = New({ attached = true, placement = "under" }, START)
brokenEqot.raises = true
Sample(broken)
broken.check(Under(broken, START), "a raise reads as a hidden list")
brokenEqot.api.GetListBounds = nil
broken.showTracker(true)
Sample(broken)
broken.recheck("QUEST_LOG_UPDATE")
broken.check(UnderGame(broken), "an EQOT without GetListBounds leaves the game's tracker in charge")
ellesmere = broken.env.CreateFrame("Frame", "EUI_CustomQuestTracker", broken.parent)
ellesmere.left, ellesmere.top, ellesmere.height = 700, 700, 100
broken.env.EUI_CustomQuestTracker = ellesmere
broken.recheck("QUEST_LOG_UPDATE")
ellesmere.shown = false
broken.recheck("QUEST_LOG_UPDATE")
broken.check(Kind(broken) == "ellesmere", "and takes nothing from EllesmereUI's held place")

-- With EQOT drawing nothing, EllesmereUI hiding its own list still holds that list's place.
local both, bothEqot = New({ attached = true, placement = "under" }, START)
bothEqot.bounds = nil
ellesmere = both.env.CreateFrame("Frame", "EUI_CustomQuestTracker", both.parent)
ellesmere.left, ellesmere.top, ellesmere.height = 700, 700, 100
both.env.EUI_CustomQuestTracker = ellesmere
both.recheck("QUEST_LOG_UPDATE")
local heldX, heldY = both.host.point[4], both.host.point[5]
both.check(heldX == 700 and Kind(both) == "ellesmere", "the column sits under EllesmereUI's list")
ellesmere.shown = false
both.recheck("QUEST_LOG_UPDATE")
both.check(Kind(both) == "ellesmere", "a hidden EQOT does not take over from it")
both.check(both.host.point[4] == heldX and both.host.point[5] == heldY, "and the column stays put")

-- A dragged column reads nothing once the login burst has settled: not on a timer, a click or an Edit Mode frame.
local dragged, draggedEqot = New({ attached = false, placement = "under", x = 100, y = -300 }, START)
dragged.settle()
local reads = 0
local bounds = draggedEqot.api.GetListBounds
draggedEqot.api.GetListBounds = function(self)
	reads = reads + 1
	return bounds(self)
end
dragged.settle()
dragged.check(reads == 0, "a dragged column does not read EQOT's list")
dragged.fire("GLOBAL_MOUSE_UP")
dragged.settle()
dragged.check(reads == 0, "nor after a click")
dragged.editMode("EditMode.Enter")
dragged.settle()
dragged.check(reads == 0, "nor while Edit Mode is open")
dragged.editMode("EditMode.Exit")
dragged.settle()
dragged.check(reads == 0, "nor after it closes")
dragged.ns.TrackerHost.SetPlacement("under")
dragged.drain()
Sample(dragged)
dragged.check(reads > 0 and Under(dragged, START), "and picking a place reads it again")
