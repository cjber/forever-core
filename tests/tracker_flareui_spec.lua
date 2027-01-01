-- FlareUI's custom Objective Tracker draws the player's quest list in FlareUI_ObjectiveTracker while parking Blizzard's
-- ObjectiveTrackerFrame at scale 0.001 and alpha 0 without hiding it. The shared column follows FlareUI's visible list,
-- holds its last corner while FlareUI hides the list with Blizzard's tracker still parked, and falls back to Blizzard's
-- tracker when FlareUI's tracker is off or Blizzard's tracker returns at normal scale. Nothing is written to or hooked
-- onto FlareUI's frame.
local harness = dofile("tests/tracker_host_harness.lua")

local function UnderList(ctx, list)
	local point = ctx.host.point
	local toHost = (list.scale or 1) / (ctx.host.scale or 1)
	return point[1] == "TOPLEFT"
		and point[2] == ctx.parent
		and point[3] == "BOTTOMLEFT"
		and math.abs(point[4] - list.left * toHost) < 0.01
		and math.abs(point[5] - (list.top - list.height) * toHost) < 0.01
end

local function Sample(ctx)
	ctx.stepUpdates()
	ctx.drain()
end

-- The attached column sits under FlareUI's list (with scale conversion), not under Blizzard's parked tracker.
local t = harness.new({ hostSettings = { attached = true, placement = "under" } })
local list = t.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", t.parent)
list.left, list.top, list.height, list.scale = 720, 688, 160, 1.25
t.nativeRect.scale = 0.001
t.env.FlareUI_ObjectiveTracker = list
t.tickDelayed()
t.check(UnderList(t, list), "the attached column sits under FlareUI's tracker with scale conversion")
t.check(t.ns.TrackerHost.Debug():find("list=flareui", 1, true) ~= nil, "and the diagnostic names flareui")
t.check(t.host.point[4] ~= t.nativeRect.left, "and not at the parked game tracker's place")

-- Growing and shrinking (collapse/expand) moves the column without laying out sections or hooking FlareUI's frame.
local updates = t.first.updates
list.height = 240
t.recheck("QUEST_LOG_UPDATE")
t.check(UnderList(t, list), "and follows its bottom edge as the list grows")
t.check(t.first.updates == updates, "following it lays out no section")

local before = t.host.point[5]
list.height = 120
Sample(t)
t.check(UnderList(t, list), "a shrink with no client event moves the column up")
t.check(t.host.point[5] ~= before, "and it really moved")
t.check(
	list.scripts.OnSizeChanged == nil and list.scripts.OnShow == nil and list.scripts.OnHide == nil,
	"nothing is hooked onto FlareUI's frame"
)

-- Locked column follows FlareUI's list both up (collapse) and down (expand).
local locked = harness.new({ hostSettings = { attached = true, placement = "under" } })
local lockedList = locked.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", locked.parent)
lockedList.left, lockedList.top, lockedList.height = 900, 860, 240
locked.nativeRect.scale = 0.001
locked.env.FlareUI_ObjectiveTracker = lockedList
locked.tickDelayed()
locked.check(UnderList(locked, lockedList), "the column sits under FlareUI's list before locking")
locked.ns.TrackerHost.SetLocked(true)
lockedList.height = 120
Sample(locked)
locked.check(UnderList(locked, lockedList), "a locked column rises when FlareUI's list collapses")
lockedList.height = 260
Sample(locked)
locked.check(UnderList(locked, lockedList), "and follows it back down when it expands")

-- Temporary hide (empty log / auto-hide / button minimize) while Blizzard's tracker stays parked at scale 0.001:
-- the column keeps the corner it last saw instead of dropping onto the parked tracker.
list.shown = false
Sample(t)
t.check(UnderList(t, list), "a temporarily hidden FlareUI list holds its cached corner while Blizzard is parked")
t.check(t.ns.TrackerHost.Debug():find("list=flareui", 1, true) ~= nil, "and the diagnostic keeps list=flareui")

-- Same when Blizzard's tracker is hidden outright.
t.showTracker(false)
t.recheck("QUEST_LOG_UPDATE")
t.check(UnderList(t, list), "a hidden FlareUI list also holds its corner when Blizzard's tracker is hidden")

-- Restoring FlareUI's list at a new spot carries the column there.
list.left, list.top, list.height = 680, 660, 140
list.shown = true
Sample(t)
t.check(UnderList(t, list), "a moved FlareUI list carries the column with it")

-- Mid-session disable: FlareUI hides its frame and Blizzard's tracker returns at normal scale.
list.shown = false
t.showTracker(true)
t.nativeRect.scale = 1
Sample(t)
t.check(
	t.host.point[1] == "TOPLEFT" and t.host.point[4] == t.nativeRect.left and t.host.point[5] == t.nativeRect.line,
	"falling back when FlareUI hides and Blizzard's tracker returns at normal scale"
)
t.check(t.ns.TrackerHost.Debug():find("list=list", 1, true) ~= nil, "and the diagnostic names Blizzard's list")

-- Reload with FlareUI's tracker off (frame absent): Blizzard's tracker is read directly.
list.shown = true
t.nativeRect.scale = 0.001
Sample(t)
t.check(UnderList(t, list), "re-enabling FlareUI follows it again")
t.env.FlareUI_ObjectiveTracker = nil
t.nativeRect.scale = 1
t.showTracker(true)
t.recheck("QUEST_LOG_UPDATE")
t.check(
	t.host.point[1] == "TOPLEFT" and t.host.point[4] == t.nativeRect.left and t.host.point[5] == t.nativeRect.line,
	"with FlareUI's frame gone the column returns under Blizzard's tracker"
)

-- Scale change while hidden drops the cached corner rather than reusing stale units.
local scaled = harness.new({ hostSettings = { attached = true, placement = "under" } })
local scaledList = scaled.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", scaled.parent)
scaledList.left, scaledList.top, scaledList.height = 900, 860, 200
scaled.showTracker(false)
scaled.env.FlareUI_ObjectiveTracker = scaledList
scaled.tickDelayed()
scaled.check(UnderList(scaled, scaledList), "the column follows FlareUI before any rescale")
scaledList.shown = false
scaledList.scale = 1.5
scaled.tickDelayed()
scaled.check(
	scaled.host.point[4] == scaled.nativeRect.left,
	"a rescaled FlareUI list that hides drops its cached corner"
)

-- Late ADDON_LOADED("FlareUI") discovery after the initial discovery window has already closed.
local late = harness.new({ hostSettings = { attached = true, placement = "under" } })
for _ = 1, 10 do
	late.tickDelayed()
end
local lateList = late.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", late.parent)
lateList.left, lateList.top, lateList.height = 880, 840, 190
late.nativeRect.scale = 0.001
late.env.FlareUI_ObjectiveTracker = lateList
late.fire("ADDON_LOADED", "FlareUI")
Sample(late)
Sample(late)
late.check(UnderList(late, lateList), "late ADDON_LOADED for FlareUI discovers and follows its tracker")

-- A list never seen placed this session leaves Blizzard's tracker in charge.
local unseen = harness.new({ hostSettings = { attached = true, placement = "under" } })
local hidden = unseen.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", unseen.parent)
hidden.left, hidden.top, hidden.height = 900, 860, 200
hidden.shown = false
unseen.env.FlareUI_ObjectiveTracker = hidden
unseen.tickDelayed()
unseen.check(
	unseen.host.point[1] == "TOPLEFT"
		and unseen.host.point[4] == unseen.nativeRect.left
		and unseen.host.point[5] == unseen.nativeRect.line,
	"a FlareUI list never seen shown leaves Blizzard's tracker in charge"
)

-- A dragged free column runs no sampler; re-attaching restarts it.
local idle = harness.new({ hostSettings = { attached = false, x = 100, y = -200 } })
local idleList = idle.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", idle.parent)
idleList.left, idleList.top, idleList.height = 900, 860, 200
idle.env.FlareUI_ObjectiveTracker = idleList
idle.tickDelayed()
local function Settle(ctx)
	for _ = 1, 120 do
		ctx.stepUpdates()
		ctx.drain()
	end
	return #ctx.updateFrames()
end
idle.check(Settle(idle) == 0, "a dragged column runs no sampler")
idle.ns.TrackerHost.SetPlacement("under")
idle.drain()
idle.check(Settle(idle) == 1, "picking a place starts the sampler again")

-- Left placement pins beside FlareUI's left edge.
local side = harness.new({ hostSettings = { placement = "left" } })
local visible = side.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", side.parent)
visible.left, visible.top, visible.height = 640, 840, 260
side.nativeRect.scale = 0.001
side.env.FlareUI_ObjectiveTracker = visible
side.tickDelayed()
side.check(
	side.host.point[1] == "TOPRIGHT" and side.host.point[4] == 640,
	"the left placement pins to FlareUI's left edge"
)

-- FlareUI is read before Questie when both are on screen.
local both = harness.new({ hostSettings = { attached = true, placement = "under" } })
local flare = both.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", both.parent)
flare.left, flare.top, flare.height = 900, 860, 200
local questie = both.env.CreateFrame("Frame", nil, both.parent)
questie.left, questie.top, questie.height = 900, 700, 100
both.nativeRect.scale = 0.001
both.env.FlareUI_ObjectiveTracker, both.env.Questie_BaseFrame = flare, questie
both.tickDelayed()
both.check(UnderList(both, flare), "FlareUI's list is read before Questie's")

-- After the post-event settle burst drains, customWatcher alone (0.25 s interval) catches both silent resizes and a
-- mid-session Blizzard tracker unpark with no client events firing.
local polled = harness.new({ hostSettings = { attached = true, placement = "under" } })
local polledList = polled.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", polled.parent)
polledList.left, polledList.top, polledList.height = 900, 860, 200
polled.nativeRect.scale = 0.001
polled.env.FlareUI_ObjectiveTracker = polledList
polled.tickDelayed()
polled.check(Settle(polled) == 1, "only customWatcher stays armed once settle drains")
polledList.height = 130
polled.advanceUpdates(16)
polled.drain()
polled.check(UnderList(polled, polledList), "customWatcher catches silent resizes after settle drains")
polledList.shown = false
polled.advanceUpdates(16)
polled.drain()
polled.check(UnderList(polled, polledList), "customWatcher holds cached corner while Blizzard stays parked")
polled.nativeRect.scale = 1
polled.showTracker(true)
polled.advanceUpdates(16)
polled.drain()
polled.check(
	polled.host.point[1] == "TOPLEFT"
		and polled.host.point[4] == polled.nativeRect.left
		and polled.host.point[5] == polled.nativeRect.line,
	"customWatcher detects Blizzard tracker unparking via blizzVisible diff with no events"
)

-- A restricted replacement can regain readable geometry without a quest event. Each sample must be safe,
-- including consecutive samples that return distinct secret values for the same edge.
local restricted = harness.new({ hostSettings = { attached = true, placement = "under" } })
local veil = dofile(".agents/skills/wow-forever-addon/tooling/forever_sim/veil.lua")
veil.install(restricted.env)
veil.taintedBy = function()
	return "ForeverCore"
end
local restrictedList = restricted.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", restricted.parent)
restrictedList.left, restrictedList.top, restrictedList.height = 900, 860, 200
restricted.env.FlareUI_ObjectiveTracker = restrictedList
restricted.tickDelayed()
restricted.check(UnderList(restricted, restrictedList), "the column follows readable FlareUI geometry")
local getRight = restrictedList.GetRight
local right = getRight(restrictedList)
restrictedList.GetRight = function()
	return veil.wrap(right)
end
Sample(restricted)
Sample(restricted)
restricted.check(UnderList(restricted, restrictedList), "a secret optional edge leaves placement usable")

restrictedList.GetRight = function()
	return right
end
local getLeft, getScale = restrictedList.GetLeft, restrictedList.GetEffectiveScale
local function UnderNative()
	return restricted.host.point[4] == restricted.nativeRect.left
		and restricted.host.point[5] == restricted.nativeRect.line
end
restrictedList.GetLeft = function()
	return veil.wrap(900)
end
Sample(restricted)
restricted.check(UnderNative(), "a secret required edge falls back to Blizzard")
restrictedList.GetLeft = getLeft
restrictedList.GetEffectiveScale = function()
	return veil.wrap(1)
end
Sample(restricted)
restricted.check(UnderNative(), "a secret scale falls back to Blizzard")
restrictedList.GetEffectiveScale = getScale
restrictedList.GetRight = getRight
Sample(restricted)
restricted.check(UnderList(restricted, restrictedList), "readable geometry resumes following FlareUI")

restrictedList.shown = false
restricted.nativeRect.scale = veil.wrap(1)
Sample(restricted)
restricted.check(UnderList(restricted, restrictedList), "an unreadable native scale leaves the cached FlareUI corner")
restricted.nativeRect.scale = 1
Sample(restricted)
restricted.check(UnderNative(), "a readable native scale resumes following Blizzard")

-- A click moves the list and its place is followed at once, then the list moves back with no client event.
local returned = harness.new({ hostSettings = { attached = true, placement = "under" } })
local returnedList = returned.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", returned.parent)
returnedList.left, returnedList.top, returnedList.height = 900, 860, 240
returned.showTracker(false)
returned.env.FlareUI_ObjectiveTracker = returnedList
returned.tickDelayed()
local foldedLine = returned.moveAndReturn(function()
	returnedList.height = 40
end, function()
	returnedList.height = 240
end)
returned.check(foldedLine == 820, "a click that folds FlareUI's list moves the column")
returned.check(UnderList(returned, returnedList), "and unfolding before the next sample moves it back")

-- A click that only repositions the column still gets the layout its sections need: one pinned beside a low list had
-- little height, and a list moved up leaves room for all of them.
local raised = harness.new({ hostSettings = { attached = false, placement = "left" } })
local raisedList = raised.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", raised.parent)
raisedList.left, raisedList.top, raisedList.height = 700, 210, 100
raised.nativeRect.scale = 0.001
raised.env.FlareUI_ObjectiveTracker = raisedList
for order = 3, 6 do
	raised.scrollModule(order, 6, 25, 1000)
end
raised.tickDelayed()
raised.settle()
raised.pollList()
local lowHeight = raised.host:GetHeight()
raisedList.top = 1060
raised.fire("GLOBAL_MOUSE_UP")
raised.advanceUpdates(6)
raised.check(raised.host.point[5] == 1060, "the click moves the column up with the list")
raised.pollList()
local raisedHeight = raised.host:GetHeight()
raised.check(raisedHeight > lowHeight, "and the next sample lays its sections out in the new room")
raised.host:MarkDirty()
raised.drain()
raised.check(raised.host:GetHeight() == raisedHeight, "as tall as an explicit layout makes it")
local raisedUpdates = raised.first.updates
for _ = 1, 20 do
	raised.pollList()
end
raised.check(raised.first.updates == raisedUpdates, "then a still list lays out nothing more")

-- While combat or a header drag defers the placement, one reading of the list asks for one layout, not one a sample.
for _, deferral in ipairs({ "combat", "a header drag" }) do
	local deferred = harness.new({ hostSettings = { attached = true, placement = "under" } })
	local deferredList = deferred.env.CreateFrame("Frame", "FlareUI_ObjectiveTracker", deferred.parent)
	deferredList.left, deferredList.top, deferredList.height = 500, 800, 100
	deferred.nativeRect.scale = 0.001
	deferred.env.FlareUI_ObjectiveTracker = deferredList
	deferred.tickDelayed()
	deferred.settle()
	deferred.pollList()
	local asked, markDirty = 0, deferred.host.MarkDirty
	deferred.host.MarkDirty = function(...)
		asked = asked + 1
		return markDirty(...)
	end
	if deferral == "combat" then
		deferred.setCombat(true)
	else
		deferred.drag(deferred.first.Header)
	end
	for reading, height in ipairs({ 150, 180 }) do
		deferredList.height = height
		for _ = 1, 20 do
			deferred.pollList()
		end
		deferred.check(asked == reading, "in " .. deferral .. " reading " .. reading .. " asks once")
	end
	deferred.env.FlareUI_ObjectiveTracker = nil
	for _ = 1, 20 do
		deferred.pollList()
	end
	deferred.check(asked == 3, "in " .. deferral .. " a list that goes away asks once")
	deferred.env.FlareUI_ObjectiveTracker = deferredList
	if deferral == "combat" then
		deferred.pollList()
		deferred.setCombat(false)
		deferred.fire("PLAYER_REGEN_ENABLED")
		deferred.drain()
		deferred.check(UnderList(deferred, deferredList), "and the end of combat puts the column under the list")
	end
end
