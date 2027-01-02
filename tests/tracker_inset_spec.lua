-- A UIParent that does not start at the screen's corner, as when an addon centres the interface on an ultrawide
-- monitor. Frames report their edges from the screen's corner, while an offset from UIParent starts at UIParent's own.
-- The same layout on a full-screen UIParent and on an inset one must give the column the same place inside UIParent.
local harness = dofile("tests/tracker_host_harness.lua")
local checks = 0
local function check(value, message)
	assert(value, message)
	checks = checks + 1
end
local function near(a, b)
	return type(a) == "number" and type(b) == "number" and math.abs(a - b) < 1e-6
end

local INSET = { left = 480, bottom = 60 }

-- A host on a UIParent whose corner is at `inset`, with the game's tracker at `left` inside it.
local function New(inset, settings, left)
	local ctx = harness.new({ hostSettings = settings, inset = inset, deferReady = true })
	local rect = ctx.nativeRect
	rect.left, rect.top, rect.line = (left or 940) + inset.left, 880 + inset.bottom, 760 + inset.bottom
	ctx.inset = inset
	return ctx
end
local function Start(ctx)
	ctx.ready()
	ctx.drain()
	return ctx
end
local function Layout(ctx)
	ctx.host:MarkDirty()
	ctx.drain()
end
local function MoveLine(ctx, line)
	ctx.moveLine(line + ctx.inset.bottom)
	ctx.drain()
end
local function Bar(ctx, name, left, top, width, height)
	ctx.env[name] = {
		IsShown = function()
			return true
		end,
		GetLeft = function()
			return left + ctx.inset.left
		end,
		GetTop = function()
			return top + ctx.inset.bottom
		end,
		GetWidth = function()
			return width
		end,
		GetHeight = function()
			return height
		end,
		GetEffectiveScale = function()
			return 1
		end,
	}
end
local function Placed(ctx)
	local p = ctx.host.point
	return { p[1], p[3], p[4], p[5], ctx.first.available, ctx.host:GetHeight() }
end

-- Runs `case` on a full-screen and on an inset UIParent and compares where the column ends up.
local function Same(message, settings, left, case)
	local results = {}
	for index, inset in ipairs({ { left = 0, bottom = 0 }, INSET }) do
		local copy = {}
		for key, value in pairs(settings) do
			copy[key] = value
		end
		local ctx = New(inset, copy, left)
		case(ctx)
		results[index] = Placed(ctx)
	end
	local full, moved = results[1], results[2]
	for index = 1, 6 do
		local a, b = full[index], moved[index]
		check(
			a == b or near(a, b),
			("%s: %s %s %s,%s instead of %s %s %s,%s"):format(
				message,
				tostring(moved[1]),
				tostring(moved[2]),
				tostring(moved[3]),
				tostring(moved[4]),
				tostring(full[1]),
				tostring(full[2]),
				tostring(full[3]),
				tostring(full[4])
			)
		)
	end
	return full
end

local UNDER = { placement = "under" }

local at = Same("under the tracker at UIParent's right edge", UNDER, 940, Start)
check(at[1] == "TOPLEFT" and at[3] == 940 and at[4] == 760, "the column sits under the tracker")
Same("left of the tracker", { placement = "left" }, 940, Start)
at = Same("a tracker past UIParent's right edge", UNDER, 1000, Start)
check(at[3] == 940, "the column stays inside UIParent")
at = Same("a tracker past UIParent's left edge", UNDER, -40, Start)
check(at[3] == 0, "the column stays inside UIParent on the left")
at = Same("no room below", UNDER, 940, function(ctx)
	Start(ctx)
	MoveLine(ctx, ctx.host:GetHeight() - 1)
end)
check(at[1] == "TOPRIGHT", "the column moves beside the tracker")
at = Same("no room below at the left edge", UNDER, 24, function(ctx)
	Start(ctx)
	MoveLine(ctx, ctx.host:GetHeight() - 1)
end)
check(at[1] == "TOPLEFT" and at[3] == 284, "the column moves to the tracker's right")
Same("always under the tracker", { placement = "under", stayUnder = true }, 940, function(ctx)
	ctx.first.contentHeight = 900
	Start(ctx)
	MoveLine(ctx, 400)
end)
Same("locked under the tracker", { placement = "under", locked = true }, 940, function(ctx)
	Start(ctx)
	MoveLine(ctx, 700)
end)
Same("locked and always under the tracker", { placement = "under", locked = true, stayUnder = true }, 940, function(ctx)
	Start(ctx)
	MoveLine(ctx, 700)
	Layout(ctx)
end)
at = Same("an action bar beside the column", UNDER, 940, function(ctx)
	Bar(ctx, "MultiBarRight", 1150, 880, 40, 800)
	Start(ctx)
end)
check(at[3] == 890, "the column keeps left of the bar")
Same("an action bar under the column", UNDER, 940, function(ctx)
	Bar(ctx, "MainActionBar", 0, 100, 1200, 60)
	Start(ctx)
end)
Same("a larger column", { placement = "under", scale = 1.25 }, 700, Start)
Same("a dragged column", { placement = "under", x = 300, y = -200 }, 940, Start)

-- Dropped at the very bottom, the column keeps the room its first header needs and stays there to be dragged back.
for _, scale in ipairs({ 1, 2 }) do
	local ctx = New(INSET, { placement = "under", scale = scale, x = 300, y = -10000 }, 940)
	ctx.first.contentHeight, ctx.second.contentHeight = 0, 0
	local section = ctx.scrollModule(3, 1, 20)
	Start(ctx)
	check(ctx.host:IsShown() and section:IsShown(), "a column dropped at the bottom stays on show")
end

-- Another addon's quest list is read in the same coordinates.
Same("under Questie's list", UNDER, 940, function(ctx)
	local list = ctx.env.CreateFrame("Frame")
	list.left, list.top, list.width, list.height = 800 + ctx.inset.left, 900 + ctx.inset.bottom, 260, 300
	ctx.env.Questie_BaseFrame = list
	Start(ctx)
end)

-- A drag saves where the column was dropped inside UIParent, so letting go moves it nowhere.
for _, scale in ipairs({ 1, 1.5 }) do
	local ctx = Start(New(INSET, { placement = "under", scale = scale }, 600))
	local toHost = ctx.parent:GetEffectiveScale() / ctx.host:GetEffectiveScale()
	ctx.drag(ctx.first.Header, function()
		ctx.host.left, ctx.host.top = (INSET.left + 300) * toHost, (INSET.bottom + 800) * toHost
	end)
	ctx.host.left, ctx.host.top = nil, nil
	ctx.drain()
	check(near(ctx.hostSettings.x, 300), "a drag saves its distance from UIParent's left: " .. ctx.hostSettings.x)
	check(near(ctx.hostSettings.y, -280), "and from UIParent's top: " .. ctx.hostSettings.y)
	check(
		near(ctx.host:GetLeft(), (INSET.left + 300) * toHost) and near(ctx.host:GetTop(), (INSET.bottom + 800) * toHost),
		"the dropped column stays where it was let go"
	)
	-- While a drag is under way, the sections keep the room they had.
	local room = ctx.first.available
	ctx.drag(ctx.first.Header)
	Layout(ctx)
	check(near(ctx.first.available, room), "a layout during a drag measures the same room")
end

print("tracker_inset_spec: " .. checks .. " checks passed")
