-- luacheck: globals hooksecurefunc issecurevariable
local frame = CreateFrame("Frame")
frame:RegisterEvent("PLAYER_ENTERING_WORLD")
frame:SetScript("OnEvent", function()
	hooksecurefunc(WorldMapFrame, "GetMapID", function() end)
	assert(issecurevariable(WorldMapFrame, "GetMapID"), "the hooked method slot must stay secure")
end)
