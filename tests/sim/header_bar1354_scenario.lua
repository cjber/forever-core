-- luacheck: read globals scenario
-- #1354: a section can hang its own row under its header (Legacy's zone progress bar). Cut to its header, its
-- viewport hides the blocks, but the row stayed and drew over the title of the section below.

local function Section(G, name, rows, order)
	local section = G.ForeverCore.TrackerSection.Create(name, {
		LayoutContents = function(module)
			module:SetHeader(name)
			for index = 1, rows do
				local block = module:GetBlock("row" .. index)
				block:SetHeader(name .. " " .. index)
				module:LayoutBlock(block)
			end
		end,
	}, { order = order })
	G.ForeverCore.TrackerHost.Attach(section)
	return section
end

-- The row is built as Legacy builds its bar, whose StatusBar takes the mouse, so hidden has to mean no input too.
scenario("header_bar1354: a section cut to its header hides what hangs under it, then gives it back", function(sim)
	sim:login({ savedVariables = { ForeverCoreDB = { trackerHost = { stayUnder = true } } } })
	sim:advance(3)
	local G = sim.G
	local section = Section(G, "Zone1354", 3, -7)
	section.fromHeaderOffsetY = -35
	local row = G.CreateFrame("Frame", nil, section.Header, "ObjectiveTrackerProgressBarTemplate")
	row:SetPoint("TOPLEFT", section.Header, "BOTTOMLEFT", 0, -7)
	row:SetPoint("TOPRIGHT", section.Header, "BOTTOMRIGHT", 0, -7)
	row:Show()
	row.Bar:EnableMouse(true)
	local level = row:GetFrameLevel()
	local below = Section(G, "Below1354", 3, -6)
	sim:runAs("Questie", [[CreateFrame("Frame", "Questie_BaseFrame", UIParent)]])
	local questie = assert(G.Questie_BaseFrame)
	questie:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", -200, -260)
	local function listHeight(height)
		questie:SetSize(260, height)
		sim:event("ADDON_LOADED", "Questie")
		sim:advance(3)
		assert(section:IsShown() and below:IsShown(), "both sections are drawn")
	end

	for _, case in ipairs({ { 360, false }, { 400, true }, { 360, false } }) do
		local height, cut = case[1], case[2]
		listHeight(height)
		local label = "list " .. height .. ", section " .. section:GetHeight()
		assert((section:GetHeight() < section.headerHeight + 1) == cut, label)
		assert(row.Bar:IsVisible() == not cut, label .. ": the bar draws and takes the mouse only with room")
		assert(row:IsShown() and row.Bar:IsMouseEnabled(), label .. ": the owner's own state is untouched")
		assert(section.Header.MinimizeButton:IsVisible(), label .. ": the header keeps its button")
		if not cut then
			assert(row:GetParent() == section.Header and row:GetFrameLevel() == level, label .. ": restored")
		end
	end
	sim:expectNoErrors("ForeverCore")
end)
