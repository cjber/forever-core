-- Native Blizzard chat frames load before login with no addon.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")
local sim = Sim.new()
local previousChatFrame1 = sim.G.ChatFrame1
local sayIndexBeforeLoad = sim.G.GetChatTypeIndex("SAY")
assert(sayIndexBeforeLoad ~= nil, "SAY index available before loading chat")
assert(#sim.loader.addons == 0, "control loads no addon")
sim:loadBlizzard("Blizzard_ChatFrameBase")
sim:expectNoErrors()
sim:login()
local G = sim.G
local chatFrame1 = G.ChatFrame1
assert(chatFrame1 and chatFrame1 ~= previousChatFrame1, "chat load installs replacement ChatFrame1")
sim:expectNoErrors()
for i = 1, G.Constants.ChatFrameConstants.MaxChatWindows do
	local chatFrame = G["ChatFrame" .. i]
	local editBox = G["ChatFrame" .. i .. "EditBox"]
	local clickAnywhereButton = G["ChatFrame" .. i .. "ClickAnywhereButton"]
	assert(chatFrame and editBox and clickAnywhereButton, "chat window " .. i .. " exists")
	assert(editBox:GetParent() == G.UIParent, "chat window " .. i .. " edit box parent")
	assert(editBox.chatFrame == chatFrame, "chat window " .. i .. " edit box chatFrame")
	assert(chatFrame.editBox == editBox, "chat window " .. i .. " chatFrame editBox")
	assert(clickAnywhereButton:GetParent() == chatFrame, "chat window " .. i .. " click button parent")
end
local insertLink = G.ChatFrameUtil and G.ChatFrameUtil.InsertLink
assert(type(insertLink) == "function", "ChatFrameUtil.InsertLink exists")
local insertLinkSource = debug.getinfo(insertLink, "S").source
assert(
	insertLinkSource:find("Blizzard_ChatFrameBase/Mainline/ChatFrameUtilOverrides.lua", 1, true),
	"ChatFrameUtil.InsertLink is the pinned UI function"
)
assert(G.ChatTypeInfo.SAY.id ~= G.ChatTypeInfo.SYSTEM.id)
assert(G.ChatTypeInfo.SAY.id == G.GetChatTypeIndex("SAY"))
assert(G.GetChatTypeIndex("SAY") == sayIndexBeforeLoad, "SAY index stable after chat load")
for _, chatType in ipairs({ "PING", "GUILD_ITEM_LOOTED", "SYSTEM" }) do
	assert(G.GetChatTypeIndex(chatType) ~= nil, chatType .. " is indexed")
end
assert(G.ChatAdditionalColors.DISCORD_PLAYER_NAME.id ~= nil)
assert(
	G.GetChatTypeIndex("DISCORD_PLAYER_NAME") == G.ChatAdditionalColors.DISCORD_PLAYER_NAME.id,
	"DISCORD_PLAYER_NAME is indexed"
)
assert(G.GetChatTypeIndex("NOT_A_CHAT_TYPE") == nil, "unknown chat type has no index")
local function assertLanguage(name, id)
	assert(G.GetNumLanguages() == 1)
	assert(G.GetAlternativeDefaultLanguage() == nil)
	local defaultName, defaultId = G.GetDefaultLanguage()
	local indexedName, indexedId = G.GetLanguageByIndex(1)
	assert(defaultName == name and defaultId == id, "default language " .. name)
	assert(indexedName == name and indexedId == id, "language by index " .. id)
	assert(G.C_ChatInfo.CanPlayerSpeakLanguage(id), "can speak language " .. id)
end
sim.world.player.faction = "Horde"
assertLanguage("Orcish", 1)
sim.world.player.faction = "Alliance"
assertLanguage("Common", 7)
sim.world.player.faction = "Horde"
sim:event("UPDATE_CHAT_WINDOWS")
sim:expectNoErrors()
assert(G.ChatFrame1:IsEventRegistered("CHAT_MSG_SAY"))
assert(G.GetChatWindowInfo(1) == G.GENERAL and G.GENERAL ~= nil)
local shown = select(7, G.GetChatWindowInfo(1))
G.SetChatWindowShown(1, not shown)
assert(select(7, G.GetChatWindowInfo(1)) == not shown)
G.SetChatWindowShown(1, shown)
assert(select(7, G.GetChatWindowInfo(1)) == shown)
G.SetChatWindowSavedDimensions(4, 450, 190)
G.SetChatWindowSavedPosition(4, "TOPLEFT", 0.1, -0.1)
local previousG = G
sim = sim:reload()
G = sim.G
local width, height = G.GetChatWindowSavedDimensions(4)
local point, x, y = G.GetChatWindowSavedPosition(4)
assert(width == 450 and height == 190, "saved dimensions survive reload")
assert(point == "TOPLEFT" and x == 0.1 and y == -0.1, "saved position survives reload")
G.SetChatWindowSavedDimensions(4, 320, 140)
G.SetChatWindowSavedPosition(4, "BOTTOMRIGHT", 0.2, 0.2)
local oldWidth, oldHeight = previousG.GetChatWindowSavedDimensions(4)
local oldPoint, oldX, oldY = previousG.GetChatWindowSavedPosition(4)
assert(oldWidth == 450 and oldHeight == 190, "reloaded dimensions copy is independent")
assert(oldPoint == "TOPLEFT" and oldX == 0.1 and oldY == -0.1, "reloaded position copy is independent")
sim:expectNoErrors()
print("native_chat_spec: zero addons passed")
