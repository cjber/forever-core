-- luacheck: read globals scenario
-- #1352: a section turned on while the column is full had never been built, so it had no floor to reserve. The later
-- sections' floors took the whole column, the new one got no room, and with no room it could never build. A collapsed
-- section had no floor either, so it lost its header to the later ones. Either way the column now draws what it draws
-- when the section was on from login.

local function Section(G, name, header, rows, order, state)
	local section = G.ForeverCore.TrackerSection.Create(name, {
		LayoutContents = function(module)
			if state and not state.on then
				return
			end
			module:SetHeader(header)
			for index = 1, rows do
				local block = module:GetBlock("row" .. index)
				block:SetHeader(header .. " " .. index)
				module:LayoutBlock(block)
			end
		end,
	}, { order = order })
	G.ForeverCore.TrackerHost.Attach(section)
	return section
end

-- The heights the four sections draw at, in column order, with the second one on from login or turned on later.
local function Column(sim, height, late, collapsed)
	sim:login({ savedVariables = { ForeverCoreDB = { trackerHost = { stayUnder = true } } } })
	sim:advance(3)
	local G = sim.G
	local state = { on = not late }
	local sections = {
		Section(G, "Top1352", "Top", 3, -7),
		Section(G, "Earlier1352", "Earlier", 3, -6, state),
		Section(G, "Later1352", "Later", 8, -4),
		Section(G, "Last1352", "Last", 3, -3),
	}
	if collapsed then
		sections[2]:SetCollapsed(true)
	end
	sim:runAs("Questie", [[CreateFrame("Frame", "Questie_BaseFrame", UIParent)]])
	local questie = assert(G.Questie_BaseFrame)
	questie:SetSize(260, height)
	questie:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", -200, -260)
	sim:event("ADDON_LOADED", "Questie")
	sim:advance(3)
	if late then
		state.on = true
		sections[2]:MarkDirty()
		sim:advance(3)
	end
	local drawn = {}
	for index, section in ipairs(sections) do
		drawn[index] = section:IsShown() and math.floor(section:GetHeight() + 0.5) or 0
	end
	sim:expectNoErrors("ForeverCore")
	return drawn
end

for _, case in ipairs({
	{ 311 },
	{ 333 },
	{ 344 },
	{ 355 },
	{ 366 },
	{ 377 },
	{ 311, true },
	{ 322, true },
}) do
	local height, collapsed = case[1], case[2]
	local label = "late1352: under a Questie list " .. height .. " tall, " .. (collapsed and "collapsed, " or "")
	local fromLogin
	scenario(label .. "on from login", function(sim)
		fromLogin = Column(sim, height, false, collapsed)
		assert(fromLogin[2] > 0, "the second section is drawn: " .. table.concat(fromLogin, " "))
	end)
	scenario(label .. "turned on later", function(sim)
		local drawn = Column(sim, height, true, collapsed)
		assert(table.concat(drawn, " ") == table.concat(assert(fromLogin), " "), table.concat(drawn, " "))
	end)
end

-- The build for a floor runs with more room than the section gets, so it must not move a view the player scrolled.
for _, height in ipairs({ 311, 344 }) do
	scenario("late1352: under a Questie list " .. height .. " tall, reopening keeps the scrolled view", function(sim)
		sim:login({ savedVariables = { ForeverCoreDB = { trackerHost = { stayUnder = true } } } })
		sim:advance(3)
		local G = sim.G
		local scrolled = Section(G, "Scrolled1352", "Scrolled", 6, -7)
		Section(G, "Below1352", "Below", 8, -6)
		sim:runAs("Questie", [[CreateFrame("Frame", "Questie_BaseFrame", UIParent)]])
		local questie = assert(G.Questie_BaseFrame)
		questie:SetSize(260, height)
		questie:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", -200, -260)
		sim:event("ADDON_LOADED", "Questie")
		sim:advance(3)
		scrolled:OnTrackerWheel(-1)
		scrolled:OnTrackerWheel(-1)
		local offset = scrolled.scrollOffset
		assert(offset > 0, "the section scrolls")
		scrolled:SetCollapsed(true)
		sim:advance(2)
		scrolled:SetCollapsed(false)
		sim:advance(2)
		assert(scrolled.scrollOffset == offset, offset .. " became " .. scrolled.scrollOffset)
		sim:expectNoErrors("ForeverCore")
	end)
end
