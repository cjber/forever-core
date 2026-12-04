-- luacheck: read globals scenario ADDON
-- #1158: the issue composer's own text fits the window in every shipped locale, and its details field scrolls.
-- The hint wraps at the frame's width, so its height depends on the locale: it already takes two lines in enUS and
-- deDE, and three in ruRU. The buttons are laid out from its measured bottom, and the window takes any height past the
-- two base lines, so the hint never runs into them. The details field is a multiline edit box inside a scroll frame,
-- so text past the inset's height scrolls into view instead of being clipped.

local function equal(actual, expected, label)
	if actual ~= expected then
		error(("%s: expected %s, got %s"):format(label, tostring(expected), tostring(actual)), 3)
	end
end

-- Put one locale's own phrases on the running client, so the window lays out that locale's real hint text. The locale
-- file selects itself with GetLocale, which this chunk answers with `locale` instead of the client's own.
local function UseLocaleText(sim, locale)
	local ns = assert(sim.loader.addons.ForeverCore, "ForeverCore loaded").ns
	local chunk = assert(loadfile("Locales/" .. locale .. ".lua"))
	local env = setmetatable({
		GetLocale = function()
			return locale
		end,
	}, { __index = sim.env })
	setfenv(chunk, env)
	chunk(ADDON, ns)
	return ns
end

local function OpenIssue(sim, locale)
	sim:login()
	local ns = locale and UseLocaleText(sim, locale) or assert(sim.loader.addons.ForeverCore).ns
	assert(ns and ns.Report, "ForeverCore exposes its report")
	ns.Report.Compose("bug")
	sim:advance(0.1)
	local frame = assert(sim.G.ForeverCoreIssue, "the issue window opens")
	return frame
end

local function Check(sim, frame, locale)
	local hint, bug = frame.hint, frame.bugButton
	-- The hint is GameFontNormal above the buttons: every line of it has to end clear of their top edge.
	local gap = hint:GetBottom() - bug:GetTop()
	assert(gap >= 8, ("%s: the hint runs into the buttons by %.1f units"):format(locale, 8 - gap))

	local left, bottom, width, height = sim:rect(frame)
	assert(left, locale .. ": the issue window is on screen")
	local right, top = left + width, bottom + height
	local controls = {
		hint = hint,
		bug = bug,
		feature = frame.featureButton,
		title = frame.titleBox,
		copyLink = frame.copyLinkButton,
		copyReport = frame.copyReportButton,
		details = frame.detailsBox:GetParent(),
		output = frame.outputBox:GetParent(),
	}
	for name, control in pairs(controls) do
		local x, y, w, h = sim:rect(control)
		assert(x, ("%s: %s is not placed"):format(locale, name))
		assert(
			x >= left - 0.5 and y >= bottom - 0.5 and x + w <= right + 0.5 and y + h <= top + 0.5,
			("%s: %s runs outside the issue window"):format(locale, name)
		)
	end

	-- A multiline EditBox grows with its text, as the client's own boxes do; the scroll frame measures that grown
	-- box. The old field was one fixed 72-high box with no scroll frame, so the rest of a 1000-character report was
	-- clipped.
	local details = frame.detailsBox
	local scroll = details:GetParent()
	assert(scroll and scroll:GetObjectType() == "ScrollFrame", locale .. ": the details field sits in a scroll frame")
	assert(scroll:GetScrollChild() == details, locale .. ": the details field is the scroll frame's child")
	equal(details:GetMaxLetters(), 1000, locale .. ": the details field still takes 1000 characters")
	details:SetText(("The path from Stormwind to Ironforge is wrong at the tram. "):rep(20):sub(1, 1000))
	details:SetHeight(400)
	assert(scroll:GetVerticalScrollRange() > 0, locale .. ": longer details have somewhere to scroll")
	scroll:SetVerticalScroll(scroll:GetVerticalScrollRange())
	assert(scroll:GetVerticalScroll() > 0, locale .. ": the details field scrolls to its end")

	-- Typing at the bottom scrolls the caret into view, as the client's own multiline boxes do.
	local onCursorChanged = details:GetScript("OnCursorChanged")
	assert(onCursorChanged, locale .. ": the details field follows the caret")
	scroll:SetVerticalScroll(0)
	onCursorChanged(details, 0, -300, 0, 14)
	assert(scroll:GetVerticalScroll() > 0, locale .. ": typing at the bottom keeps the caret in view")
	onCursorChanged(details, 0, 0, 0, 14)
	equal(scroll:GetVerticalScroll(), 0, locale .. ": typing at the top scrolls back to it")
end

scenario("issue window: enUS fits its own text", function(sim)
	Check(sim, OpenIssue(sim), "enUS")
end)

scenario("issue window: deDE fits its own text", { locale = "deDE" }, function(sim)
	Check(sim, OpenIssue(sim), "deDE")
end)

-- The sim's client data is fetched for enUS and deDE only, so the ruRU case loads that locale's own phrases into the
-- enUS client: the only layout input that differs is the text.
scenario("issue window: ruRU's hint clears the buttons", function(sim)
	Check(sim, OpenIssue(sim, "ruRU"), "ruRU")
end)
