-- Contract for the report's performance section: the client profiler and memory values, the fixed table, the cache
-- that keeps a report to one read, and the one line a client without the API gets.
local checks = 0
local function equal(actual, expected, label)
	checks = checks + 1
	if actual ~= expected then
		error(("%s: expected %s, got %s"):format(label, tostring(expected), tostring(actual)), 2)
	end
end
local function check(value, label)
	checks = checks + 1
	assert(value, label)
end

local function Has(text, needle)
	return text:find(needle, 1, true) ~= nil
end

_G.strtrim = function(text)
	return text:match("^%s*(.-)%s*$")
end
_G.geterrorhandler = function()
	return function() end
end
_G.seterrorhandler = function() end
_G.GetTime = function()
	return 1
end
_G.date = function()
	return "2026-11-13 12:00:00"
end
_G.GetBuildInfo = function()
	return "1.0", "build", "", 16001
end
_G.GetLocale = function()
	return "enUS"
end
_G.UnitClass = function()
	return nil, "Mage"
end
_G.UnitRace = function()
	return nil, "Human"
end
_G.UnitLevel = function()
	return 60
end
_G.UnitFactionGroup = function()
	return "Alliance"
end
_G.C_Map = {
	GetBestMapForUnit = function()
		return nil
	end,
}
_G.canaccessvalue = function(value)
	return value ~= "secret value"
end
-- A fake client clock. Every read advances by clockStep, so one timed call takes exactly that long.
local clockStep = 0
local clockNow = 1000
_G.debugprofilestop = function()
	clockNow = clockNow + clockStep
	return clockNow
end

-- Two loaded addons: ForeverCore and one addon that depends on it.
_G.C_AddOns = {
	GetAddOnMetadata = function(name, key)
		if key == "Dependencies" then
			return name == "ExampleAddon" and "ForeverCore" or nil
		end
		return key == "X-Website" and "https://github.com/cjber/example-addon" or "1.0.0"
	end,
	GetNumAddOns = function()
		return 2
	end,
	GetAddOnInfo = function(index)
		return index == 1 and "ForeverCore" or "ExampleAddon"
	end,
	IsAddOnLoaded = function()
		return true, true
	end,
	GetAddOnDependencies = function(name)
		if name == "ExampleAddon" then
			return "ForeverCore"
		end
	end,
}

-- The client profiler, with one read counter so the spec can prove the report samples once.
local reads = 0
local secretMetric
_G.Enum = {
	AddOnProfilerMetric = {
		SessionAverageTime = 0,
		RecentAverageTime = 1,
		PeakTime = 2,
		LastTime = 3,
		CountTimeOver1Ms = 4,
		CountTimeOver5Ms = 5,
		CountTimeOver10Ms = 6,
		CountTimeOver50Ms = 7,
		CountTimeOver100Ms = 8,
	},
}
_G.C_AddOnProfiler = {
	IsEnabled = function()
		return true
	end,
	GetOverallMetric = function(metric)
		reads = reads + 1
		return 0.1 + metric * 0.01
	end,
	GetApplicationMetric = function(metric)
		reads = reads + 1
		return 0.2 + metric * 0.01
	end,
	GetAddOnMetric = function(name, metric)
		reads = reads + 1
		if metric == secretMetric then
			return "secret value"
		end
		if name == "ExampleAddon" then
			return metric == 1 and 0.5 or 0.25
		end
		return 0.05
	end,
}
local memoryWalks = 0
_G.UpdateAddOnMemoryUsage = function()
	memoryWalks = memoryWalks + 1
end
_G.GetAddOnMemoryUsage = function(name)
	return name == "ExampleAddon" and 1234 or 12
end

-- The shared modules the report window reads through, loaded in the TOC's own order.
local ns = {
	L = setmetatable({}, {
		__index = function(_, key)
			return key
		end,
	}),
	Art = { Icon = function() end },
}
-- Start work runs at once, as in the unwrapped standalone.
ns.AtStart = ns.AtStart or function(work)
	work()
end
assert(loadfile("Core/SafeCall.lua"))("ExampleAddon", ns)
assert(loadfile("Core/Log.lua"))("ExampleAddon", ns)
assert(loadfile("Core/Performance.lua"))("ExampleAddon", ns)
assert(loadfile("UI/Report.lua"))("ExampleAddon", ns)

-- The fixed table: the overall rows, one dependent addon's metrics, and its memory.
local lines = ns.PerformanceLines(true)
local text = table.concat(lines, "\n")
check(Has(text, "Performance (read when this window opened):"), "the section has its heading")
check(Has(text, "All addons"), "the all-addon figures are there")
check(Has(text, "0.100"), "the all-addon figures are the client's values")
check(Has(text, "Application"), "the whole application's figures are there")
check(Has(text, "0.200"), "the application figures are the client's values")
check(Has(text, "ExampleAddon"), "a loaded addon that depends on ForeverCore is there")
check(not Has(text, "ForeverCore "), "ForeverCore itself is not listed as a dependent")
check(Has(text, "0.500"), "the addon's recent time is the client's value")
check(Has(text, "1234"), "the addon's memory is read after the memory walk")
equal(memoryWalks, 1, "the memory walk happens once per section read")

-- The report text carries the table, and a second read of the same report uses the cache.
local report = ns.Report.Text({})
check(Has(report, "Performance (read when this window opened):"), "the report text carries the performance section")
check(Has(report, "ExampleAddon"), "and the addon's row")
local afterFirst = reads
ns.Report.Text({})
equal(reads, afterFirst, "a cached report does not sample the profiler again")
ns.PerformanceLines(true)
check(reads > afterFirst, "opening a report takes one fresh sample")

-- Work ForeverCore runs for a consumer is timed against that consumer's folder. A timed call returns everything the
-- callback returned, and its error is raised again so the caller's handler still sees it.
clockStep = 4
local value, extra = ns.Timed("ExampleAddon", "startup", function()
	return "done", 7
end)
equal(value, "done", "a timed call returns its callback's first result")
equal(extra, 7, "and its remaining results")
local timings = ns.HostTimings()
equal(timings.ExampleAddon.startup.count, 1, "the consumer's startup callback is counted")
equal(timings.ExampleAddon.startup.total, 4, "its time is recorded")
equal(timings.ExampleAddon.startup.peak, 4, "and its peak")
check(timings.ForeverCore == nil, "none of it is billed to ForeverCore")
clockStep = 6
ns.Timed("ExampleAddon", "startup", function() end)
timings = ns.HostTimings()
equal(timings.ExampleAddon.startup.count, 2, "a second callback adds to the count")
equal(timings.ExampleAddon.startup.total, 10, "and to the total")
equal(timings.ExampleAddon.startup.peak, 6, "the peak keeps the slowest call")
timings.ExampleAddon.startup.total = 999
equal(ns.HostTimings().ExampleAddon.startup.total, 10, "HostTimings returns a fresh copy each time")

-- A tracker section's render is its own kind, with its own count, total and peak.
clockStep = 3
ns.Timed("ExampleAddon", "tracker", function() end)
clockStep = 5
ns.Timed("ExampleAddon", "tracker", function() end)
local tracker = ns.HostTimings().ExampleAddon.tracker
equal(tracker.count, 2, "both renders are counted")
equal(tracker.total, 8, "their time adds up")
equal(tracker.peak, 5, "and the slowest render is the peak")

-- An error is timed too, and raised again unchanged.
clockStep = 2
local ok, err = pcall(ns.Timed, "ExampleAddon", "startup", function()
	error("timed failure")
end)
check(not ok, "a failing callback still fails")
check(tostring(err):find("timed failure", 1, true) ~= nil, "and its error reaches the caller")
equal(ns.HostTimings().ExampleAddon.startup.count, 3, "the failed callback is counted as well")
equal(ns.HostTimings().ExampleAddon.startup.total, 12, "its time is recorded")

-- The report carries the host work as its own block, after the profiler rows.
local timedText = table.concat(ns.PerformanceLines(true), "\n")
check(Has(timedText, "Performance: work ForeverCore ran for each addon:"), "the host work block has its heading")
check(Has(timedText, "ExampleAddon: startup"), "each addon's startup time is there")
check(Has(timedText, "12.000"), "with the startup total")
check(Has(timedText, "8.000"), "the tracker total")
check(Has(timedText, "5.000"), "and the tracker peak")

-- Without the client clock there is no timing and no table growth, and every call still runs and returns.
_G.debugprofilestop = nil
clockStep = 0
ns.Timed("ExampleAddon", "startup", function() end)
ns.Timed("UntimedAddon", "startup", function() end)
equal(ns.HostTimings().ExampleAddon.startup.count, 3, "a client without a clock records nothing")
check(ns.HostTimings().UntimedAddon == nil, "and grows no table for it")
_G.debugprofilestop = function()
	clockNow = clockNow + clockStep
	return clockNow
end

-- A consumer's ready callback is timed by the loader against that consumer's folder.
_G.ForeverCoreLoader = nil
_G.ForeverCore = nil
assert(loadfile("Core/Loader.lua"))("ForeverCore", ns)
local loader = _G.ForeverCoreLoader
local ran = false
loader.OnReady("ExampleAddon", function(core)
	ran = core ~= nil
end)
local copy = loader.Begin("ExampleAddon", 1000000, "digest", 1)
copy:Define(function(_, namespace)
	namespace.Start = function() end
	namespace.Login = function() end
	namespace.Timed = ns.Timed
	namespace.ForeverCore = {
		API = 2,
		Register = function() end,
		TrackerLine = { SetInteractive = function() end, template = "Example_Line" },
	}
end)
copy:Seal()
clockStep = 9
loader.Activate()
check(ran, "the consumer's ready callback runs")
equal(ns.HostTimings().ExampleAddon.startup.count, 4, "the loader records the callback against the consumer")
equal(ns.HostTimings().ExampleAddon.startup.total, 21, "with its time")
equal(ns.HostTimings().ExampleAddon.startup.peak, 9, "and its peak")

-- A callback that errors is timed as well, and its error still reaches the client's handler.
local handled
_G.geterrorhandler = function()
	return function(message)
		handled = tostring(message)
	end
end
clockStep = 2
loader.OnReady("ExampleAddon", function()
	error("ready failure")
end)
check(handled ~= nil and handled:find("ready failure", 1, true) ~= nil, "the error reaches the handler")
check(loader.CallbackError() ~= nil, "and is recorded as a callback error")
equal(ns.HostTimings().ExampleAddon.startup.count, 5, "the failed callback is counted")
equal(ns.HostTimings().ExampleAddon.startup.total, 23, "its time is recorded")
_G.geterrorhandler = function()
	return function() end
end
_G.ForeverCoreLoader = nil
_G.ForeverCore = nil

-- A value the client holds secret is not formatted as a number.
secretMetric = 1
local secretText = table.concat(ns.PerformanceLines(true), "\n")
check(not Has(secretText, "secret value"), "a secret metric never reaches the report text")
check(Has(secretText, "-"), "the secret metric reads as an unknown")

-- The host work block does not need the client's profiler: it is core's own numbers.
_G.C_AddOnProfiler.IsEnabled = function()
	return false
end
local off = table.concat(ns.PerformanceLines(true), "\n")
check(Has(off, "Performance: the client's add-on profiler is off."), "a client with the profiler off gets the line")
check(Has(off, "Performance: work ForeverCore ran for each addon:"), "and still gets the host work block")
check(Has(off, "ExampleAddon: startup"), "with each addon's own work")
_G.C_AddOnProfiler.IsEnabled = function()
	return true
end

-- A client without the profiler gets one line, not an error.
secretMetric = nil
_G.C_AddOnProfiler = nil
local missing = table.concat(ns.PerformanceLines(true), "\n")
check(Has(missing, "Performance: not available on this client."), "a client without C_AddOnProfiler gets the line")
check(Has(missing, "Performance: work ForeverCore ran for each addon:"), "and still gets the host work block")
check(Has(missing, "ExampleAddon: startup"), "with each addon's own work")
local missingReport = ns.Report.Text({})
check(Has(missingReport, "Performance: not available on this client."), "and the report text carries it")

-- A table longer than its share of the report keeps whole rows and counts the rest, so no number is cut short.
local real = ns.PerformanceLines
local long = { "Performance (read when this window opened):" }
for index = 1, 20 do
	long[#long + 1] = ("Addon%02d"):format(index) .. (" 0.123"):rep(16)
end
ns.PerformanceLines = function()
	return long
end
local cut = ns.Report.Text({})
ns.PerformanceLines = real
local shownRows, lastRow = 0, nil
for row in cut:gmatch("Addon%d%d[^\n]*") do
	shownRows = shownRows + 1
	lastRow = row
end
check(shownRows > 0 and shownRows < 20, "a long table keeps only the rows that fit")
equal(lastRow, ("Addon%02d"):format(shownRows) .. (" 0.123"):rep(16), "the last row shown is whole")
check(Has(cut, ("%d more rows not shown."):format(20 - shownRows)), "the rows left out are counted")

print(("performance_spec: %d checks passed"):format(checks))
