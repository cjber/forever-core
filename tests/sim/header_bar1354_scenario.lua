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

for _, case in ipairs({ { 360, false }, { 400, true } }) do
	local height, cut = case[1], case[2]
	scenario("header_bar1354: under a Questie list " .. height .. " tall", function(sim)
		sim:login({ savedVariables = { ForeverCoreDB = { trackerHost = { stayUnder = true } } } })
		sim:advance(3)
		local G = sim.G
		local section = Section(G, "Zone1354", 3, -7)
		section.fromHeaderOffsetY = -35
		local bar = G.CreateFrame("Frame", nil, section.Header)
		bar:SetHeight(15)
		bar:SetPoint("TOPLEFT", section.Header, "BOTTOMLEFT", 0, -7)
		bar:SetPoint("TOPRIGHT", section.Header, "BOTTOMRIGHT", 0, -7)
		local below = Section(G, "Below1354", 3, -6)
		sim:runAs("Questie", [[CreateFrame("Frame", "Questie_BaseFrame", UIParent)]])
		local questie = assert(G.Questie_BaseFrame)
		questie:SetSize(260, height)
		questie:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", -200, -260)
		sim:event("ADDON_LOADED", "Questie")
		sim:advance(3)
		assert(section:IsShown() and below:IsShown(), "both sections are drawn")
		local isCut = section:GetHeight() < section.headerHeight + 1
		assert(isCut == cut, "section height " .. section:GetHeight())
		assert(bar:GetEffectiveAlpha() == (cut and 0 or 1), "bar alpha " .. bar:GetEffectiveAlpha())
		assert(section.Header.MinimizeButton:GetEffectiveAlpha() == 1, "the header keeps its button")
		sim:expectNoErrors("ForeverCore")
	end)
end
