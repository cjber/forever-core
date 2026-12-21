-- Native Blizzard chat frames load before login with no addon.
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")
local sim = Sim.new()
assert(#sim.loader.addons == 0, "control loads no addon")
sim:loadBlizzard("Blizzard_ChatFrameBase")
sim:expectNoErrors()
sim:login()
local G = sim.G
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
assert(G.ChatAdditionalColors.DISCORD_PLAYER_NAME.id ~= nil)
assert(G.GetDefaultLanguage() == G.GetLanguageByIndex(1))
local shown = select(7, G.GetChatWindowInfo(1))
G.SetChatWindowShown(1, not shown)
assert(select(7, G.GetChatWindowInfo(1)) == not shown)
G.SetChatWindowShown(1, shown)
assert(select(7, G.GetChatWindowInfo(1)) == shown)
sim:expectNoErrors()
print("native_chat_spec: zero addons passed")
