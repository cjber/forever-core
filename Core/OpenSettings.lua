-- luacheck: globals C_SettingsUtil securecallfunction
local _, ns = ...

-- This is the client's own entry point. It still enters the gamepad focus code after showing the page, so a page
-- whose data an addon wrote (see docs/api.md) can still print a blocked-action message.
---@param categoryID? integer
---@param element? string
---@return boolean
function ns.OpenSettingsPanel(categoryID, element)
	if InCombatLockdown() or type(securecallfunction) ~= "function" then
		return false
	end
	local open = C_SettingsUtil and C_SettingsUtil.OpenSettingsPanel
	if type(open) ~= "function" then
		return false
	end
	securecallfunction(open, categoryID, element)
	return true
end
