-- Contract for the shared report window, issue composer and slash-command dispatch.
local checks = 0
local function equal(actual, expected, label)
	checks = checks + 1
	if actual ~= expected then
		error(("%s: expected %s, got %s"):format(label, tostring(expected), tostring(actual)), 2)
	end
end

local widgets = {}
local function widget(widgetKind, widgetName, parent)
	local value = { kind = widgetKind, name = widgetName, parent = parent, scripts = {}, points = {}, text = "" }
	local methods = {}
	function methods:SetScript(name, callback)
		self.scripts[name] = callback
	end
	function methods:SetText(text)
		self.text = text
		self.highlighted = nil
	end
	function methods:GetText()
		return self.text
	end
	function methods:GetParent()
		return self.parent
	end
	function methods:HighlightText(start)
		if start ~= nil and type(start) ~= "number" then
			error("HighlightText start must be a number")
		end
		self.highlighted = self.text
	end
	function methods:SetWidth(width)
		self.width = width
	end
	function methods:GetStringHeight()
		self.measuredWidth = rawget(self, "width") or 0
		return 24
	end
	function methods.GetLineHeight()
		return 12
	end
	function methods:SetFocus()
		self.focused = true
	end
	function methods:Show()
		self.shown = true
	end
	function methods:Hide()
		self.shown = false
	end
	function methods:SetTitle(text)
		self.title = text
	end
	function methods:GetPortrait()
		self.hasPortrait = true
		return widget("Texture")
	end
	function methods:CreateFontString()
		self.createdFontString = true
		return widget("FontString")
	end
	function methods:SetScrollChild(child)
		self.scrollChild = child
	end
	function methods:SetPoint(...)
		self.points = self.points or {}
		self.points[#self.points + 1] = { ... }
	end
	setmetatable(value, {
		__index = function(_, key)
			return methods[key] or function() end
		end,
	})
	widgets[#widgets + 1] = value
	return value
end

_G.UIParent = {}
_G.UISpecialFrames = {}
_G.CreateFrame = function(kind, name, parent)
	return widget(kind, name, parent)
end
_G.GameFontNormal, _G.ChatFontNormal = {}, {}
_G.C_AddOns = {
	GetAddOnMetadata = function(_, key)
		return key == "X-Website" and "https://github.com/cjber/example-addon" or "1.0.0"
	end,
	GetNumAddOns = function()
		return 0
	end,
	GetAddOnInfo = function() end,
	IsAddOnLoaded = function()
		return false
	end,
}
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

local phrases = setmetatable({}, {
	__index = function(_, key)
		return key
	end,
})
local reportLinesCalls = 0
local ns = {
	L = phrases,
	Art = { Icon = function() end },
	ReportLines = function()
		reportLinesCalls = reportLinesCalls + 1
		return { "addon details" }
	end,
}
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
	return "d"
end
-- Start work runs at once, as in the unwrapped standalone.
ns.AtStart = ns.AtStart or function(work)
	work()
end
assert(loadfile("Core/SafeCall.lua"))("ExampleAddon", ns)
assert(loadfile("Core/Log.lua"))("ExampleAddon", ns)
local chunk = assert(loadfile("UI/Report.lua"))
chunk("ExampleAddon", ns)
ns.ReportTitle = "ExampleAddon report"
local reportText = ns.Report.Text
ns.Report.Text = function(lines)
	return table.concat(lines, "\n")
end
local safe = ns.SafeCallFor("ExampleAddon")
local logContext = ns.LogFor("ExampleAddon")

local longError = ("long error "):rep(30)
-- BugGrabber v12.1.1: the report reads its database directly, and its own error links resolve by table id.
_G.BugGrabber = {
	GetDB = function()
		return { { message = "independent error", counter = 1, session = 1 } }
	end,
	GetSessionId = function()
		return 1
	end,
	GetErrorByID = function()
		return nil
	end,
}
safe:RecordError("test", longError, "stack")
local uniqueText = reportText({})
equal(uniqueText:find("Recent Lua errors (BugGrabber):", 1, true) ~= nil, true, "unique BugGrabber errors are shown")
_G.BugGrabber.GetDB = function()
	return { { message = longError, counter = 1, session = 1 } }
end
local duplicateText = reportText({})
equal(duplicateText:find("Recent Lua errors (BugGrabber):", 1, true), nil, "duplicate BugGrabber errors are omitted")
local caughtErrors = safe.CaughtErrors
safe.CaughtErrors = function()
	return { { label = "test", message = ns.CutText(longError, 300), count = 1, stack = "stack" } }
end
local legacyText = reportText({})
equal(
	legacyText:find("Recent Lua errors (BugGrabber):", 1, true) ~= nil,
	true,
	"ambiguous clipped legacy errors remain visible"
)
safe.CaughtErrors = function()
	return { { label = "test", message = "A", count = 1, stack = "stack" } }
end
_G.BugGrabber.GetDB = function()
	return { { message = "A", counter = 1, session = 1 } }
end
local exactLegacyText = reportText({})
equal(exactLegacyText:find("Recent Lua errors (BugGrabber):", 1, true), nil, "exact short legacy errors deduplicate")
_G.BugGrabber.GetDB = function()
	return { { message = "A suffix", counter = 1, session = 1 } }
end
local shortLegacyText = reportText({})
equal(
	shortLegacyText:find("Recent Lua errors (BugGrabber):", 1, true) ~= nil,
	true,
	"distinct short legacy errors remain visible"
)
safe.CaughtErrors = caughtErrors
local sharedPrefix = ("same prefix "):rep(30)
safe:RecordError("first", sharedPrefix .. "A", "stack")
safe:RecordError("second", sharedPrefix .. "B", "stack")
_G.BugGrabber.GetDB = function()
	return {
		{ message = sharedPrefix .. "A", counter = 1, session = 1 },
		{ message = sharedPrefix .. "C", counter = 1, session = 1 },
	}
end
local distinctText = reportText({})
equal(
	select(2, distinctText:gsub("Recent Lua errors %(BugGrabber%):", "")),
	1,
	"distinct long errors keep one external section"
)

do
	local secretMessage, secretStack = "BugGrabber private message", "BugGrabber private stack"
	_G.canaccessvalue = function(value)
		return value ~= secretMessage and value ~= secretStack
	end
	_G.BugGrabber.GetDB = function()
		return { { message = secretMessage, stack = secretStack, counter = 2, session = 1 } }
	end
	local text = reportText({})
	equal(text:find("- x2 ?", 1, true) ~= nil, true, "a secret BugGrabber message keeps its count")
	equal(text:find(secretMessage, 1, true), nil, "the report omits a secret BugGrabber message")
	equal(text:find(secretStack, 1, true), nil, "the report omits a secret BugGrabber stack")
	_G.canaccessvalue = nil
end

safe:Attach({
	{
		signature = "earlier\n",
		kind = "error",
		message = "error from an earlier session",
		stack = "",
		count = 2,
		firstSeen = 1,
		lastSeen = 2,
	},
})
local earlierText = reportText({})
equal(earlierText:find("Earlier sessions (1):", 1, true) ~= nil, true, "earlier sessions have their own heading")
equal(
	earlierText:find("error from an earlier session", 1, true) ~= nil,
	true,
	"earlier sessions are included in the report"
)

-- The copy carries the newest log lines after the error journal.
local logStore = {}
logContext:Attach({ log = logStore })
logContext:Log("info", "test", "first log line")
logContext:Log("debug", "test", "dropped debug line")
logContext:Log("warn", "test", "second log line")
local loggedText = reportText({})
equal(loggedText:find("Log %(last 2%):", 1) ~= nil, true, "the log has its own heading")
equal(loggedText:find("dropped debug line", 1, true), nil, "a dropped debug line is not in the copy")
local errorAt = loggedText:find("error from an earlier session", 1, true)
local logAt = loggedText:find("first log line", 1, true)
equal(errorAt ~= nil and logAt ~= nil and errorAt < logAt, true, "the log follows the error journal")

safe.CaughtErrors = function()
	return {}
end
_G.BugGrabber = nil
for index = 1, 60 do
	logContext:Log("info", "test", "log-%d", index)
end
local fullText = reportText({})
equal(fullText:find("Log %(last 50%):", 1) ~= nil, true, "the copy shows the newest 50 log lines")
equal(fullText:find("log-10\n", 1, true), nil, "the 51st newest line is left out")
equal(fullText:find("log-11\n", 1, true) ~= nil, true, "the 50th newest line is included")
equal(fullText:find("log-60\n", 1, true) ~= nil, true, "the newest line is included")

-- A log too long for the report keeps the newest lines, not the oldest: the section is built newest-first.
for index = 1, 30 do
	logContext:Log("info", "test", ("long-%02d "):format(index) .. string.rep("x", 110))
end
local longText = reportText({})
equal(longText:find("long-30 ", 1, true) ~= nil, true, "the newest line survives the report cap")
equal(longText:find("long-01 ", 1, true), nil, "the oldest line is dropped for room")

equal(ns.Report.Command("unknown"), false, "unknown command remains for addon handler")
equal(ns.Report.Command("report"), true, "report command handled")
equal(reportLinesCalls, 1, "report command gets addon lines")

local reportBox
for _, value in ipairs(widgets) do
	if value.kind == "EditBox" and value.scripts.OnEditFocusGained then
		reportBox = value
		break
	end
end
equal(reportBox ~= nil, true, "report edit box created")
reportBox.scripts.OnEditFocusGained(reportBox, true)
equal(reportBox.highlighted, "addon details", "focus selects report text")

equal(ns.Report.Command("issue", "feature"), true, "issue command handled")
local issueWindow
for _, value in ipairs(widgets) do
	if value.name == "ExampleAddonIssue" then
		issueWindow = value
	end
end
equal(issueWindow.kind, "feature", "issue argument selects feature request")
local issueBox
for _, value in ipairs(widgets) do
	if value.kind == "EditBox" and value.scripts.OnEditFocusGained and value ~= reportBox then
		issueBox = value
	end
end
equal(issueBox ~= nil, true, "issue output box created")
issueBox.scripts.OnEditFocusGained(issueBox, true)
equal(issueBox.highlighted, issueBox.text, "focus selects issue link")

-- The issue composer's own layout: the buttons follow the wrapping hint instead of a fixed offset, and the details
-- field scrolls instead of being clipped at a fixed height.
equal(issueWindow.bugButton.points[1][2], issueWindow.hint, "the issue buttons are laid out from the hint's bottom")
equal(issueWindow.hint.measuredWidth, 434, "the first hint measurement uses an explicit width")
local detailsScroll = issueWindow.detailsBox:GetParent()
equal(detailsScroll.kind, "ScrollFrame", "the details field sits in a scroll frame")
equal(detailsScroll.scrollChild, issueWindow.detailsBox, "the details field is the scroll frame's child")

assert(detailsScroll.scripts.OnMouseDown, "the details viewport handles clicks")
detailsScroll.scripts.OnMouseDown(detailsScroll, "LeftButton")
equal(issueWindow.detailsBox.focused, true, "clicking the details viewport focuses the edit box")

print(("report_spec: %d checks passed"):format(checks))
