-- luacheck: read globals scenario
-- #1271: with little room under Questie, the column keeps the earlier-ordered section and drops the later one first.
-- Two sections at orders -6 and -4 sit under a Questie list tall enough to leave room for one header only. The old
-- layout reserved the later section's header first, so the earlier section hid while the later one kept its room.

local function Section(G, name, header, rows, order)
	local section = G.ForeverCore.TrackerSection.Create(name, {
		LayoutContents = function(module)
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

for _, height in ipairs({ 440, 460 }) do
	scenario("order1271: the earlier section keeps its header under a Questie list " .. height .. " tall", function(sim)
		sim:login({ savedVariables = { ForeverCoreDB = { trackerHost = { stayUnder = true } } } })
		sim:advance(3)
		local G = sim.G
		local earlier = Section(G, "Earlier1271", "Earlier", 3, -6)
		local later = Section(G, "Later1271", "Later", 4, -4)
		sim:runAs("Questie", [[CreateFrame("Frame", "Questie_BaseFrame", UIParent)]])
		local questie = assert(G.Questie_BaseFrame)
		questie:SetSize(260, height)
		questie:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", -200, -260)
		sim:event("ADDON_LOADED", "Questie")
		sim:advance(3)
		assert(earlier:IsShown() and earlier:GetHeight() > 0, "the earlier section keeps its header")
		assert(not later:IsShown(), "the later section is dropped first")
		sim:expectNoErrors("ForeverCore")
	end)
end
