-- A SecureActionButtonTemplate button created by an addon runs Blizzard's template OnClick securely when clicked
-- from hardware input; the addon's own scripts stay tainted, and tainted callers remain blocked.
--
-- Run from tooling/: luajit tests/sim/secure_macro_spec.lua
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "./"
local Sim = dofile(here .. "../../forever_sim/sim.lua")

local ADDON = "SecureMacroProbe"
local sim = Sim.new({ addon = false })
local G = sim.G

local calls = {}
G.SecureMacroRecord = function(phase, button, down)
	calls[#calls + 1] = {
		phase = phase,
		button = button,
		down = down,
		taint = sim.taint.current,
	}
end
sim.impl["C_Macro.RunMacroText"] = function(text, button)
	calls[#calls + 1] = {
		phase = "macro",
		text = text,
		button = button,
		taint = sim.taint.current,
	}
end

sim:runAs(
	ADDON,
	[[
	SecureMacroProbeButton = CreateFrame("Button", "SecureMacroProbeButton", UIParent, "SecureActionButtonTemplate")
	SecureMacroProbeButton:RegisterForClicks("AnyDown", "AnyUp")
	SecureMacroProbeButton:SetAttribute("type", "macro")
	SecureMacroProbeButton:SetAttribute("useOnKeyDown", false)
	SecureMacroProbeButton:SetAttribute("macrotext", "/cast Test")
	SecureMacroProbeButton:SetScript("PreClick", function(_, button, down)
		SecureMacroRecord("pre", button, down)
	end)
	SecureMacroProbeButton:SetScript("PostClick", function(_, button, down)
		SecureMacroRecord("post", button, down)
	end)
]]
)
sim:login()
local button = assert(G.SecureMacroProbeButton, "the secure cast button exists")

local actionsBefore = #sim.actions
sim:input(function()
	button:Click("LeftButton", false)
end)
sim:advance(0.05)
sim:expectNoErrors(ADDON)
assert(#sim.actions == actionsBefore, "a secure macro click recorded a protected-action block")
assert(#calls == 3, "expected PreClick, the secure macro and PostClick, got " .. #calls)
assert(calls[1].phase == "pre" and calls[1].button == "LeftButton" and calls[1].down == false)
assert(calls[1].taint == ADDON, "the addon's PreClick runs tainted, got " .. tostring(calls[1].taint))
assert(calls[2].phase == "macro" and calls[2].text == "/cast Test" and calls[2].button == "LeftButton")
assert(calls[2].taint == nil, "Blizzard's template OnClick runs secure, got " .. tostring(calls[2].taint))
assert(calls[3].phase == "post" and calls[3].button == "LeftButton" and calls[3].down == false)
assert(calls[3].taint == ADDON, "the addon's PostClick runs tainted, got " .. tostring(calls[3].taint))

-- An addon clicking its own secure button outside hardware input does not launder its taint into OnClick.
local before = #calls
sim:runAs(ADDON, [[SecureMacroProbeButton:Click("LeftButton", false)]])
local block = sim:expectError("tried to call the protected function 'C_Macro.RunMacroText()'")
assert(block.event == "ADDON_ACTION_BLOCKED", "the insecure click was not blocked")
for i = before + 1, #calls do
	assert(calls[i].phase ~= "macro", "the insecure click still ran the secure macro")
end
sim:takeErrors()

-- Direct addon calls to the macro API stay blocked, with or without hardware input.
for _, viaInput in ipairs({ false, true }) do
	local blockBefore = #sim.actions
	local function macroCall()
		sim:runAs(ADDON, [[C_Macro.RunMacroText("/cast Test", "LeftButton")]])
	end
	if viaInput then
		sim:input(macroCall)
	else
		macroCall()
	end
	local direct = sim:expectError("tried to call the protected function 'C_Macro.RunMacroText()'")
	assert(direct.event == "ADDON_ACTION_BLOCKED", "the direct macro call was not blocked")
	assert(#sim.actions == blockBefore + 1, "the direct macro call did not record one block")
	sim:takeErrors()
end

-- An addon's own virtual template keeps its script taint; only Blizzard's template scripts stay secure.
local TEMPLATE_ADDON = "AddonTemplateProbe"
sim.taint.registerAddon(TEMPLATE_ADDON, TEMPLATE_ADDON)
sim.taint.dispatch(TEMPLATE_ADDON, function()
	assert(sim.templates.loadXML(here .. "template_context.xml", TEMPLATE_ADDON, "template_context.xml"))
end)
sim.run(function()
	G.AddonTemplateContextFrame = G.CreateFrame("Frame", "AddonTemplateContextFrame", nil, "AddonContextTemplate")
end)
local templateSlot = sim.taint.slotInfo(G.AddonTemplateContextFrame, "initialized")
assert(
	templateSlot and templateSlot.addon == TEMPLATE_ADDON,
	"an addon-defined template script did not keep the addon's taint"
)
sim:expectNoErrors()

print("secure_macro_spec: secure template macro click, insecure caller blocks and addon template taint passed")
