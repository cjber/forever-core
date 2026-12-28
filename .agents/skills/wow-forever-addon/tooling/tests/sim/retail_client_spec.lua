local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")
local ok, err = pcall(Sim.new, { flavor = "retail", cache = here .. "fixtures" })
assert(not ok and tostring(err):find("fetch.py --flavor retail", 1, true), tostring(err))

local sim = Sim.new({ flavor = "retail" })
local G = sim.G
local version, build, _, interface = G.GetBuildInfo()
assert(version == "12.1.7" and build == "71586" and interface == 120107)
assert(G.WOW_PROJECT_ID == 1 and G.WOW_PROJECT_ID == G.WOW_PROJECT_MAINLINE and G.WOW_PROJECT_CAMELOT == nil)
assert(G.GetGameType() == "standard" and G.GetGameFamily() == "mainline" and G.C_GameRules.IsStandard())
assert(type(G.C_GameModeExpBar.GetCurrentLevel) == "function")
assert(G.C_GameRules.GetActiveGameMode() == G.Enum.GameMode.Standard)
assert(G.NUM_TOTAL_EQUIPPED_BAG_SLOTS == 5)
assert(G.GetFlyoutSlotInfo(1, 1) == 3567)
assert(G.GetCVar("telemetryWowPackage") == nil)
assert(G.Minimap and G.MinimapCluster.InstanceDifficulty and G.Minimap:IsShown())
assert(not G.GamepadMainActionBarFrame)
assert(next(sim.restrictionOverrides) == nil)
assert(sim.docs.applies(sim.restrictionClasses("C_AuctionHouse.PlaceBid"), false, false), "bids need a click")
assert(not sim.docs.applies(sim.restrictionClasses("C_AuctionHouse.PlaceBid"), false, true))
local _, realm = G.UnitName("player")
assert(realm == nil and G.GetRealmName() == "Stormrage" and G.GetRealmID() == 60)
for _, warning in ipairs(sim.templates.errors) do
	assert(not warning:find("does not take script", 1, true), warning)
end
for _, path in ipairs(sim.templates.files) do
	assert(not path:find("/Camelot/", 1, true), path)
end
sim:expectNoErrors()
assert(G.IsSecureCmd("/startattack") and G.IsSecureCmd("/usetoy"))
assert(G.UI_LOCALE == "enUS")
sim.impl["C_LossOfControl.GetActiveLossOfControlData"] = function()
	return { spellID = 123 }
end
assert(sim.api.secretNow(sim.api.byName["C_LossOfControl.GetActiveLossOfControlData"], { 1 }))
sim:addon(here .. "fixtures/SimFlavor", "SimFlavor")
local questID = 630001
local quest = {
	questID = questID,
	title = "Native header fixture",
	questLogIndex = 1,
	level = 10,
	difficultyLevel = 10,
	isOnMap = true,
	questClassification = G.Enum.QuestClassification.Normal,
}
local answers = {
	["C_QuestLog.GetNumQuestLogEntries"] = function()
		return 1, 1
	end,
	["C_QuestLog.GetInfo"] = function(index)
		return index == 1 and quest or nil
	end,
	["C_QuestLog.GetNumQuestWatches"] = function()
		return 1
	end,
	["C_QuestLog.GetQuestIDForQuestWatchIndex"] = function(index)
		return index == 1 and questID or nil
	end,
	["C_QuestLog.GetLogIndexForQuestID"] = function(id)
		return id == questID and 1 or nil
	end,
	["C_QuestLog.GetQuestIDForLogIndex"] = function(index)
		return index == 1 and questID or nil
	end,
	["C_QuestLog.GetTitleForQuestID"] = function()
		return quest.title
	end,
	["C_QuestLog.GetQuestObjectives"] = function()
		return {}
	end,
	["C_QuestLog.GetQuestDifficultyLevel"] = function()
		return 10
	end,
	["C_QuestLog.GetDistanceSqToQuest"] = function()
		return 100, true
	end,
}
for name, fn in pairs(answers) do
	sim.impl[name] = fn
end
G.ObjectiveTrackerFrame:SetPoint("TOPRIGHT", G.UIParent, "TOPRIGHT", 0, -100)
G.ObjectiveTrackerFrame:SetHeight(400)
sim:login()
sim:event("QUEST_LOG_UPDATE")
sim:advance(0.2)
sim:expectNoErrors()
assert(
	table.concat(G.SimFlavorTrace, ",")
		== "shared,family:Mainline,game:Standard,Standard,Mainline,NotCamelot,NotClassic"
)
assert(G.C_Minimap.GetUiMapID() == 85)
assert(G.MinimapZoneText:GetText() == "Orgrimmar")
local block = G.QuestObjectiveTracker:GetExistingBlock(questID)
assert(block and block:IsShown() and block.HeaderButton, "watched quest missing")
sim:input(function()
	G.ShowUIPanel(G.SettingsPanel)
end)
sim:expectNoErrors()
assert(G.SettingsPanel:IsShown())
sim:input(function()
	G.SettingsPanel:Close(true)
end)
sim:advance(0.1)
local map = sim:openWorldMap(85)
sim:expectNoErrors()
assert(map:IsShown() and map:GetMapID() == 85)
sim:openQuestLog()
sim:expectNoErrors()
assert(G.QuestMapFrame:IsVisible())
local point = G.UiMapPoint.CreateFromCoordinates(85, 0.25, 0.5)
assert(G.C_Map.SetUserWaypoint(point))
assert(not G.C_Map.SetUserWaypoint(G.UiMapPoint.CreateFromCoordinates(1454, 0.25, 0.5)))
assert(G.C_Map.HasUserWaypoint() and G.C_Map.GetUserWaypoint().uiMapID == 85)
local x, y = G.C_Map.GetUserWaypointPositionForMap(85):GetXY()
assert(x == 0.25 and y == 0.5)
local changes = 0
local observer = G.CreateFrame("Frame")
observer:RegisterEvent("SUPER_TRACKING_CHANGED")
observer:SetScript("OnEvent", function()
	changes = changes + 1
end)
G.C_SuperTrack.SetSuperTrackedUserWaypoint(true)
G.C_SuperTrack.ClearAllSuperTracked()
assert(not G.C_SuperTrack.IsSuperTrackingAnything())
G.C_SuperTrack.SetSuperTrackedUserWaypoint(true)
G.C_SuperTrack.SetSuperTrackedQuestID(questID)
sim:advance(0.1)
assert(changes == 1)
assert(G.C_SuperTrack.GetSuperTrackedQuestID() == questID and G.C_SuperTrack.IsSuperTrackingQuest())
assert(G.C_SuperTrack.GetHighestPrioritySuperTrackingType() == G.Enum.SuperTrackingType.Quest)
G.C_SuperTrack.SetSuperTrackedQuestID(0)
sim:advance(0.1)
assert(changes == 2 and not G.C_SuperTrack.IsSuperTrackingQuest())
assert(G.C_SuperTrack.IsSuperTrackingUserWaypoint())
assert(G.C_SuperTrack.GetHighestPrioritySuperTrackingType() == G.Enum.SuperTrackingType.UserWaypoint)
assert(map:GetNumActivePinsByTemplate("WaypointLocationPinTemplate") == 1)
G.C_Map.ClearUserWaypoint()
sim:advance(0.1)
assert(not G.C_Map.HasUserWaypoint() and not G.C_SuperTrack.IsSuperTrackingUserWaypoint())
assert(map:GetNumActivePinsByTemplate("WaypointLocationPinTemplate") == 0)
assert(changes == 3)
sim:closeQuestLog()
sim:expectNoErrors()

-- A client without Blizzard's own Lua still reads its waypoint back.
local bare = Sim.new({ flavor = "retail", blizzard = {} }).G
assert(bare.C_Map.SetUserWaypoint({ uiMapID = 85, position = { x = 0.25, y = 0.5 } }))
assert(bare.C_Map.GetUserWaypoint().position.x == 0.25)
assert(Sim.new({ flavor = "forever", blizzard = {} }).G.GetGameType == nil)

-- A listed documentation file that is missing would leave its calls unchecked.
local root = os.tmpname()
os.remove(root)
local folder = root .. "/Interface/AddOns/Blizzard_APIDocumentationGenerated"
assert(os.execute("mkdir -p '" .. folder .. "'") == 0)
local toc = assert(io.open(folder .. "/Blizzard_APIDocumentationGenerated.toc", "w"))
toc:write("MissingDocumentation.lua\n")
toc:close()
ok, err = pcall(require("docs").load, root, true)
os.execute("rm -r '" .. root .. "'")
assert(not ok and tostring(err):find("fetch.py --flavor retail", 1, true), tostring(err))
print("retail_client_spec: passed")
