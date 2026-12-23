-- Contract for the shared settings-page chrome: the category it registers, the four row kinds, where each row lands
-- on the canvas, and that every phrase goes through the addon's ns.L rather than a string written in the module. The
-- client is stubbed the way the other specs stub it: frames remember what the module sets and the spec reads it back.
local checks = 0
local function equal(actual, expected, label)
	checks = checks + 1
	if actual ~= expected then
		error(("%s: expected %s, got %s"):format(label, tostring(expected), tostring(actual)), 2)
	end
end
local function check(value, message)
	checks = checks + 1
	assert(value, message)
end

-- The client's frame: a table of what was set on it, its children, its scripts and its anchors.
local function widget(kind, parent, template)
	local frame = { kind = kind, parent = parent, template = template, scripts = {}, children = {}, points = {} }
	local methods = {}
	function methods:SetPoint(point, first, second, third, fourth)
		local anchor = {
			point = point,
			first = first,
			second = second,
			third = third,
			fourth = fourth,
		}
		local replaced = false
		for index, existing in ipairs(self.points) do
			if existing.point == point then
				self.points[index] = anchor
				replaced = true
			end
		end
		if not replaced then
			self.points[#self.points + 1] = anchor
		end
		-- Only a canvas position is a y: a point anchored to another frame is placed relative to that frame, so the
		-- page's cursor is not what put it there.
		if type(first) == "number" and type(second) == "number" then
			self.y = second
		end
	end
	function methods:HookScript(name, callback)
		self.scripts[name] = callback
	end
	function methods:SetScript(name, callback)
		self.scripts[name] = callback
	end
	function methods:SetChecked(checked)
		self.checked = checked
	end
	function methods:GetChecked()
		return self.checked
	end
	function methods:SetText(text)
		self.text = text
	end
	function methods:GetText()
		return self.text
	end
	function methods:SetHeight(height)
		self.height = height
	end
	function methods:SetWordWrap(wrap)
		self.wordWrap = wrap
	end
	function methods:SetJustifyH(justify)
		self.justifyH = justify
	end
	function methods:SetShown(shown)
		self.shown = shown
	end
	function methods:GetStringHeight()
		return self.stringHeight or 20
	end
	function methods:Init(initializer)
		self.initializer = initializer
		self.Title:SetText(initializer.name)
	end
	function methods:SetWidth(width)
		self.width = width
	end
	function methods:SetSize(width, height)
		self.width, self.height = width, height
	end
	function methods:SetMinMaxValues(minimum, maximum)
		self.minimum, self.maximum = minimum, maximum
	end
	function methods:SetValueStep(step)
		self.step = step
	end
	function methods:SetObeyStepOnDrag(obey)
		self.obeyStepOnDrag = obey
	end
	function methods:SetValue(value)
		local changed = self.value ~= value
		self.value = value
		if changed and self.scripts.OnValueChanged then
			self.scripts.OnValueChanged(self, value)
		end
	end
	function methods:GetValue()
		return self.value
	end
	function methods:CreateFontString(_, _, font)
		local text = widget("FontString", self)
		text.font = font
		return text
	end
	-- A client frame answers a method it has and nothing else: reading a field it never had gives nil, as the client
	-- does, so a value the page keeps on the panel is the page's own and not a stub's.
	setmetatable(frame, {
		__index = methods,
	})
	if parent then
		parent.children[#parent.children + 1] = frame
	end
	return frame
end

-- The client's Settings API: every call is recorded so the spec can read the page back.
local calls = { categories = {}, initializers = {} }
_G.CreateFrame = function(kind, _, parent, template)
	local frame = widget(kind, parent, template)
	if template == "SettingsListSectionHeaderTemplate" then
		frame.Title = frame:CreateFontString(nil, "OVERLAY", "GameFontHighlightLarge")
	end
	return frame
end
_G.CreateSettingsListSectionHeaderInitializer = function(name, tooltip)
	return { name = name, tooltip = tooltip }
end
_G.Settings = {
	RegisterCanvasLayoutCategory = function(panel, name)
		local category = { panel = panel, name = name }
		calls.canvas = category
		return category
	end,
	RegisterAddOnCategory = function(category)
		calls.categories[#calls.categories + 1] = category
	end,
}
_G.SETTINGS_DEFAULTS = "Client Defaults"
-- An addon's L: the phrases it translated, and English for the rest, exactly as Locales/enUS.lua answers.
local function Locale(phrases)
	return setmetatable(phrases, {
		__index = function(_, phrase)
			return phrase
		end,
	})
end

local function Load(phrases)
	calls = { categories = {}, initializers = {} }
	local ns = { L = phrases and Locale(phrases) or nil }
	assert(loadfile("UI/SettingsPage.lua"))("ExampleAddon", ns)
	return ns.SettingsPage, ns
end

-- Children of a kind, in the order the page made them.
local function Children(frame, kind)
	local found = {}
	for _, child in ipairs(frame.children) do
		if child.kind == kind then
			found[#found + 1] = child
		end
	end
	return found
end

local function DefaultsButtons(frame)
	local found = {}
	for _, child in ipairs(frame.children) do
		if child.kind == "Button" and child.template == "UIPanelButtonTemplate" then
			found[#found + 1] = child
		end
	end
	return found
end

-- A page with one of everything, the way an addon's own Core/Settings.lua builds it.
local saved = { enabled = true, scale = 1.5 }
local Page, pageNs = Load({ ["Example options"] = "Options d'exemple", ["Tick"] = "Cocher", ["Wide"] = "Large" })
local seen = {}
local category, panel = Page.Register("Example options", function(target, page)
	seen.target, seen.page = target, page
	page.AddCheck(target, "Tick", function()
		return saved.enabled
	end, function(checked)
		saved.enabled = checked
	end, "Wide")
	page.AddSlider(target, "Tick", function()
		return saved.scale
	end, function(value)
		saved.scale = value
	end, 0.5, 2, 0.5)
	page.AddButton(target, "Tick", function()
		saved.pressed = true
	end)
end, pageNs.L)

-- Register: one canvas category, registered by name, and the panel the rows are drawn on.
check(seen.page == Page, "the builder gets the module to draw with")
check(seen.target == panel, "and the panel it draws on")
equal(category.name, "Options d'exemple", "the category is named through ns.L")
equal(panel.name, "Options d'exemple", "and so is the frame, as the client's search reads it")
check(calls.categories[1] == category and #calls.categories == 1, "the category is registered once, by the page")
check(calls.canvas.panel == panel, "the canvas is the panel")
equal(panel.title.text, "Options d'exemple", "the page has its title, translated")
equal(panel.title.font, "GameFontHighlightHuge", "in the font Blizzard's own settings pages title theirs with")

-- AddCheck: checked from the getter, writes the setter, carries its tooltip.
local check_ = Children(panel, "CheckButton")[1]
check(check_ ~= nil, "the page has its tick box")
check(check_.template == "InterfaceOptionsCheckButtonTemplate", "on the client's own template")
check(check_.checked == true, "it shows the saved setting")
equal(check_.children[1].text, "Cocher", "its label is translated")
equal(check_.tooltipText, "Large", "and so is its tooltip")
check_.checked = false
check_.scripts.OnClick(check_)
equal(saved.enabled, false, "unticking writes the setting")
check_.checked = true
check_.scripts.OnClick(check_)
equal(saved.enabled, true, "ticking writes it back")

-- AddSlider: the saved value, the range, and a write per move.
local sliders = Children(panel, "Slider")
equal(#sliders, 1, "the page has its slider")
local slider = sliders[1]
equal(slider.template, "OptionsSliderTemplate", "on the client's slider template")
equal(slider.value, 1.5, "it starts at the saved value")
equal(slider.minimum, 0.5, "and knows its range")
equal(slider.maximum, 2, "both ends")
equal(slider.step, 0.5, "and its step")
slider:SetValue(2)
equal(saved.scale, 2, "moving it writes the setting")

-- AddButton: the label, and the callback behind it.
local button = Children(panel, "Button")[1]
check(button ~= nil and button.template == "SharedButtonSmallTemplate", "the page has its button")
equal(button.text, "Cocher", "its label is translated")
equal(button.width, 180, "and it is the page's button width")
button.scripts.OnClick(button)
equal(saved.pressed, true, "clicking runs the addon's callback")

-- The rows stack down the canvas in the order they were added, each below the one before it, and none of them
-- overlapping the title.
local rows = {}
for _, child in ipairs(panel.children) do
	if child.y then
		rows[#rows + 1] = child
	end
end
check(#rows == 4, "the title and the three rows are placed on the canvas")
check(rows[1] == panel.title and panel.title.y == -16, "the title sits at the top")
for index = 2, #rows do
	check(rows[index].y < rows[index - 1].y, "row " .. index .. " sits below row " .. (index - 1))
end

-- A second page is its own: a new panel, its own category, and no rows left over from the one before.
local only = Load(nil)
local second, secondPanel = only.Register("Plain", function(target, page)
	page.AddButton(target, "Untranslated", function() end)
end)
check(secondPanel ~= panel, "a new page is a new panel")
equal(second.name, "Plain", "with its own name")
equal(Children(secondPanel, "Button")[1].text, "Untranslated", "no ns.L at all: the phrase reads as English")
equal(#Children(secondPanel, "CheckButton"), 0, "and it has none of the first page's rows")
check(calls.categories[1] == second, "registered in its own right")

-- A section uses the native heading and leaves space before the next saved-value control.
local heading
local _, grouped = Page.Register("Grouped", function(target, page)
	heading = page.AddHeader(target, "Tick", "Wide")
	page.AddCheck(target, "Tick", function()
		return saved.enabled
	end, function(value)
		saved.enabled = value
	end)
end, pageNs.L)
check(heading ~= nil, "the builder can add a heading")
equal(heading.template, "SettingsListSectionHeaderTemplate", "the heading uses the client's template")
equal(heading.Title.text, "Cocher", "heading text reads through the page's L")
equal(heading.initializer.tooltip, "Large", "heading tooltip reads through the page's L")
local following = Children(grouped, "CheckButton")[1]
check(following.y <= heading.y - heading.height, "the next row clears the entire heading")
check(following.checked, "a check after the heading reads its saved value")
following.checked = false
following.scripts.OnClick(following)
equal(saved.enabled, false, "a check after the heading writes its saved value")

heading.Title.stringHeight = 60
local previousY = following.y
grouped.scripts.OnSizeChanged(grouped)
check(heading.height >= 86, "a wrapped heading reserves its full text height")
check(following.y < previousY, "resizing moves the following row with the wrapped heading")
check(following.y <= heading.y - heading.height, "wrapped text cannot overlap the next check")

-- Every row callback runs in the addon's SafeCall when Register was given one, so a failure stays in its journal.
local safeCalls = {}
local safeModule, safeNs = Load({ ["Safe"] = "Safe" })
local _, safePanel = safeModule.Register(
	"Safe",
	function(target, page)
		page.AddCheck(target, "Safe", function()
			error("the addon's getter failed")
		end, function()
			error("the addon's setter failed")
		end)
		page.AddButton(target, "Safe", function()
			error("the addon's button failed")
		end)
	end,
	safeNs.L,
	function(label, fn, ...)
		safeCalls[#safeCalls + 1] = label
		return pcall(fn, ...)
	end
)
check(safePanel ~= nil, "a page with a SafeCall registers")
local safeCheck = Children(safePanel, "CheckButton")[1]
check(safeCheck and safeCheck.checked == false, "a failed getter leaves the box unchecked")
safeCheck.checked = true
safeCheck.scripts.OnClick(safeCheck)
Children(safePanel, "Button")[1].scripts.OnClick(Children(safePanel, "Button")[1])
local seenLabels = {}
for _, label in ipairs(safeCalls) do
	seenLabels[label] = true
end
check(seenLabels["settings page"], "the page builder runs in the addon's SafeCall")
check(seenLabels["settings checkbox"], "a checkbox getter and setter run in its SafeCall")
check(seenLabels["settings button"], "a button callback runs in its SafeCall")

-- A client without the Settings API: the addon keeps its options off the interface instead of erroring on load.
local bare = Load(nil)
local noSettings = _G.Settings
_G.Settings = nil
local none, nonePanel = bare.Register("Plain", function()
	error("the builder must not run without a page to build on")
end)
check(none == nil and nonePanel == nil, "no Settings API, no page")
_G.Settings = noSettings

-- Defaults: no row with a default leaves no button; one row with several adds one native Defaults button.
equal(#DefaultsButtons(panel), 0, "a page with no defaults has no Defaults button")
equal(#DefaultsButtons(secondPanel), 0, "and neither does another page with no defaults")

local defaultsSaved = { on = true, off = true, scale = 1.5 }
local defaultsCalls = { on = 0, off = 0, scale = 0 }
local defaultsModule, defaultsNs = Load({ ["Defaults page"] = "Page par défaut" })
local _, defaultsPanel = defaultsModule.Register("Defaults page", function(target, page)
	page.AddCheck(target, "On", function()
		return defaultsSaved.on
	end, function(checked)
		defaultsCalls.on = defaultsCalls.on + 1
		defaultsSaved.on = checked
	end, "Tip", true)
	page.AddCheck(target, "Off", function()
		return defaultsSaved.off
	end, function(checked)
		defaultsCalls.off = defaultsCalls.off + 1
		defaultsSaved.off = checked
	end, nil, false)
	page.AddSlider(target, "Scale", function()
		return defaultsSaved.scale
	end, function(value)
		defaultsCalls.scale = defaultsCalls.scale + 1
		defaultsSaved.scale = value
	end, 0.5, 2, 0.5, "Tip", 1)
end, defaultsNs.L)
local defaultButtons = DefaultsButtons(defaultsPanel)
equal(#defaultButtons, 1, "one Defaults button serves several rows with defaults")
local defaultButton = defaultButtons[1]
equal(defaultButton.template, "UIPanelButtonTemplate", "it uses the client's button template")
equal(defaultButton.width, 96, "at the native width")
equal(defaultButton.height, 22, "and native height")
equal(defaultButton.text, "Client Defaults", "labelled with the client's own Defaults string")
local defaultPoint = defaultButton.points[1]
check(
	defaultPoint
		and defaultPoint.point == "TOPRIGHT"
		and defaultPoint.first == defaultsPanel
		and defaultPoint.second == "TOPRIGHT"
		and defaultPoint.third == -36
		and defaultPoint.fourth == -16,
	"anchored to the page's top right at the native offset"
)

-- A row added after build shares the one button and joins its reset.
local afterSaved = { value = true }
local afterCalls = 0
defaultsModule.AddCheck(defaultsPanel, "After", function()
	return afterSaved.value
end, function(checked)
	afterCalls = afterCalls + 1
	afterSaved.value = checked
end, nil, false)
equal(#DefaultsButtons(defaultsPanel), 1, "a row added after build reuses the one Defaults button")

local defaultsBoxes = Children(defaultsPanel, "CheckButton")
local onBox, offBox, afterBox = defaultsBoxes[1], defaultsBoxes[2], defaultsBoxes[3]
local defaultSlider = Children(defaultsPanel, "Slider")[1]
onBox.checked = false
onBox.scripts.OnClick(onBox)
defaultSlider:SetValue(2)
defaultsCalls.on, defaultsCalls.off, defaultsCalls.scale = 0, 0, 0
afterCalls = 0
defaultButton.scripts.OnClick(defaultButton)
equal(defaultsSaved.on, true, "Defaults restores a check to its true default")
equal(onBox.checked, true, "and shows it on the check")
equal(defaultsSaved.off, false, "false is a valid check default")
equal(offBox.checked, false, "and shows false on the check")
equal(defaultsSaved.scale, 1, "Defaults restores a slider")
equal(defaultSlider.value, 1, "and shows it on the slider")
equal(afterSaved.value, false, "a row added after build resets too")
equal(afterBox.checked, false, "and its widget follows")
equal(defaultsCalls.on, 1, "the check setter runs once per row")
equal(defaultsCalls.off, 1, "the false-default check setter runs once per row")
equal(defaultsCalls.scale, 1, "the slider setter runs once, not twice, when SetValue changes it")
equal(afterCalls, 1, "the after-build setter runs once")

defaultsCalls.on, defaultsCalls.off, defaultsCalls.scale = 0, 0, 0
afterCalls = 0
defaultButton.scripts.OnClick(defaultButton)
equal(defaultsCalls.scale, 1, "an unchanged slider still calls its setter once")
equal(defaultsCalls.on, 1, "and unchanged checks still run their setters once")
equal(defaultsCalls.off, 1, "including the false default")
equal(afterCalls, 1, "and the after-build check")

-- Rows without a default are left alone.
local keptSaved = { check = false, scale = 2, reset = false }
local keptCalls, keptResetCalls = 0, 0
local _, keptPanel = defaultsModule.Register("Defaults page", function(target, page)
	page.AddCheck(target, "Keep", function()
		return keptSaved.check
	end, function(checked)
		keptCalls = keptCalls + 1
		keptSaved.check = checked
	end)
	page.AddSlider(target, "Keep scale", function()
		return keptSaved.scale
	end, function(value)
		keptCalls = keptCalls + 1
		keptSaved.scale = value
	end, 0.5, 2, 0.5)
	page.AddCheck(target, "Reset", function()
		return keptSaved.reset
	end, function(checked)
		keptResetCalls = keptResetCalls + 1
		keptSaved.reset = checked
	end, nil, true)
end, defaultsNs.L)
local keptButton = DefaultsButtons(keptPanel)[1]
check(keptButton ~= nil, "a page with one default has its Defaults button")
keptButton.scripts.OnClick(keptButton)
equal(keptCalls, 0, "rows without a default never run their setters")
equal(keptSaved.check, false, "and their check is untouched")
equal(keptSaved.scale, 2, "as is their slider")
equal(Children(keptPanel, "CheckButton")[1].checked, false, "the untouched check still shows its value")
equal(Children(keptPanel, "Slider")[1].value, 2, "and the untouched slider shows its value")
equal(keptSaved.reset, true, "the row with a default resets")
equal(keptResetCalls, 1, "once")

-- A throwing setter lands in the addon's SafeCall journal, does not stop later rows, and redraws from the row's get.
local throwOrder, throwJournal = {}, {}
local throwSaved = { first = false, second = false, scale = 2 }
local _, throwPanel = defaultsModule.Register(
	"Defaults page",
	function(target, page)
		page.AddCheck(target, "First", function()
			return throwSaved.first
		end, function()
			throwOrder[#throwOrder + 1] = "first"
			error("the first default setter failed")
		end, nil, true)
		page.AddCheck(target, "Second", function()
			return throwSaved.second
		end, function(checked)
			throwOrder[#throwOrder + 1] = "second"
			throwSaved.second = checked
		end, nil, true)
		page.AddSlider(target, "Scale", function()
			return throwSaved.scale
		end, function()
			throwOrder[#throwOrder + 1] = "scale"
			error("the slider default setter failed")
		end, 0.5, 3, 0.5, nil, 1)
	end,
	defaultsNs.L,
	function(label, fn, ...)
		local ok, err = pcall(fn, ...)
		if not ok then
			throwJournal[#throwJournal + 1] = label
		end
		return ok, err
	end
)
local throwButton = DefaultsButtons(throwPanel)[1]
throwButton.scripts.OnClick(throwButton)
equal(throwOrder[1], "first", "the failing check runs first")
equal(throwOrder[2], "second", "the row after it still runs")
equal(throwOrder[3], "scale", "the failing slider runs after it")
equal(throwJournal[1], "settings checkbox", "the check failure is reported to the addon's journal")
equal(throwJournal[2], "settings slider", "the slider failure is reported to the addon's journal")
equal(throwSaved.second, true, "the later row resets")
local throwBoxes = Children(throwPanel, "CheckButton")
equal(throwBoxes[1].checked, false, "a throwing check setter leaves the check showing its saved value")
equal(throwBoxes[2].checked, true, "the later check shows its default")
equal(throwSaved.scale, 2, "a throwing slider setter leaves the saved value")
equal(Children(throwPanel, "Slider")[1].value, 2, "and the slider shows its saved value")

-- The debug capture notice keeps clear of the Defaults button, even with a long translated title.
local longTitle = "Paramètres très longs de l'addon qui dépassent largement la largeur de la page"
local noticeModule, noticeNs = Load({ ["Long title"] = longTitle })
noticeNs.DebugCaptureShortNotice = function()
	return "Debug capture is on: /forever debug off stops it."
end
local _, noticePanel = noticeModule.Register("Long title", function(target, page)
	page.AddCheck(target, "Reset", function()
		return false
	end, function() end, nil, true)
end, noticeNs.L)
local noticeLine
for _, child in ipairs(Children(noticePanel, "FontString")) do
	if child.font == "GameFontDisableSmall" then
		noticeLine = child
	end
end
local noticeButton = DefaultsButtons(noticePanel)[1]
check(noticeLine ~= nil, "the debug capture notice is drawn")
check(noticeButton ~= nil, "and so is the Defaults button")
equal(noticePanel.title.text, longTitle, "with the long translated title")
equal(#noticeLine.points, 2, "the notice keeps its title anchor and replaces only its right anchor")
local noticeLeft, noticeRight
for _, point in ipairs(noticeLine.points) do
	if point.point == "LEFT" then
		noticeLeft = point
	elseif point.point == "RIGHT" then
		noticeRight = point
	end
end
check(
	noticeLeft and noticeLeft.first == noticePanel.title and noticeLeft.second == "RIGHT" and noticeLeft.third == 12,
	"its left edge follows the title with the 12-unit gap"
)
check(
	noticeRight and noticeRight.first == noticeButton and noticeRight.second == "LEFT" and noticeRight.third == -8,
	"its right edge stops before the button's left edge"
)

print(("settings_page_spec: %d checks passed"):format(checks))
