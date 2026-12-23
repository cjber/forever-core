-- luacheck: read globals scenario ADDON
scenario("native settings section registers from real Core", function(sim)
	sim.impl["C_SettingsUtil.OpenSettingsPanel"] = function(id, element)
		return sim.G.SettingsPanel:OpenToCategory(id, element)
	end
	sim:setGamepad(true)
	sim:login()
	sim.G.CreateSecureDelegate = nil
	local ns = assert(sim.loader.addons[ADDON]).ns
	assert(ns.SettingsSections, "real Core SettingsSections loaded")
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 local category = Settings.RegisterVerticalLayoutCategory("Section integration")
 Settings.RegisterAddOnCategory(category)
 assert(ns.SettingsSections.Register(category, "Native section", "Section tooltip"))
 ns.testCategory = category
 ]],
		ns
	)
	local category = assert(ns.testCategory)
	sim:input(function()
		ns.OpenSettingsPanel(category:GetID())
	end)
	sim:advance(0.2)
	sim:expectNoErrors(ADDON)
	assert(sim.G.SettingsPanel:IsShown(), "settings visible")
	local box = sim.G.SettingsPanel:GetSettingsList().ScrollBox
	assert(box:GetDataProvider():GetSize() == 1, "native header row exists")
	local row = assert(box:FindFrame(box:GetDataProvider():Find(1)), "native header frame exists")
	assert(row.Title:GetText() == "Native section", "native row displays the heading")
	sim.G.SpellCanTargetItem = sim.G.SpellCanTargetItem or function()
		return false
	end
	sim.G.SpellStopTargeting = sim.G.SpellStopTargeting or function() end
	local IBM = sim.G.GamepadSharedUtility.InputBindingManager
	local writes, tainted = 0, {}
	for _, method in ipairs({ "AddBindingSet", "RemoveSet", "SetCoreBindingSet", "ClearBindings" }) do
		local original = IBM[method]
		IBM[method] = function(self, ...)
			writes = writes + 1
			if sim.taint.current then
				tainted[#tainted + 1] = method .. " by " .. sim.taint.current
			end
			return original(self, ...)
		end
	end
	sim:input(function()
		sim.G.SmartNavigation:SelectButton(row)
	end)
	sim:advance(0.05)
	sim:input(function()
		sim.G.SmartNavigation:AttemptClose()
	end)
	sim:input(function()
		sim.G.SettingsPanel:Close()
	end)
	sim:advance(0.2)
	sim:input(function()
		sim.G.SetPreferredGamepadInteractTarget(nil)
	end)
	sim:advance(0.05)
	assert(writes > 0, "navigation exercised the binding stack")
	assert(#tainted == 0, "binding writes remain untainted: " .. table.concat(tainted, "; "))
	sim:advance(0.1)
	sim:expectNoErrors(ADDON)
	sim:expectNoGamepadTaint(ADDON)
end)

scenario("native section groups preserve control order and values", function(sim)
	sim.impl["C_SettingsUtil.OpenSettingsPanel"] = function(id, element)
		return sim.G.SettingsPanel:OpenToCategory(id, element)
	end
	sim:login()
	sim.G.CreateSecureDelegate = nil
	local ns = assert(sim.loader.addons[ADDON]).ns
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 local category = Settings.RegisterVerticalLayoutCategory("Grouped section integration")
 Settings.RegisterAddOnCategory(category)
 ns.testSaved = { first = true, second = false }
 for index, key in ipairs({ "first", "second" }) do
  assert(ns.SettingsSections.Register(category, "Section " .. index, "Section tooltip"))
  local setting = Settings.RegisterProxySetting(category, "SectionTest_" .. key,
   Settings.VarType.Boolean, "Control " .. index, false,
   function() return ns.testSaved[key] end,
   function(value) ns.testSaved[key] = value end)
  Settings.CreateCheckbox(category, setting, "Control tooltip")
 end
 ns.testCategory = category
 ]],
		ns
	)
	sim:input(function()
		ns.OpenSettingsPanel(ns.testCategory:GetID())
	end)
	sim:advance(0.2)
	local box = sim.G.SettingsPanel:GetSettingsList().ScrollBox
	assert(box:GetDataProvider():GetSize() == 4, "both native heading/control groups exist")
	local rows = {}
	for index = 1, 4 do
		rows[index] = assert(box:FindFrame(box:GetDataProvider():Find(index)), "native group row exists")
	end
	assert(rows[1].Title:GetText() == "Section 1", "first heading precedes its control")
	assert(rows[3].Title:GetText() == "Section 2", "second heading follows the first control")
	assert(rows[2].Checkbox and rows[4].Checkbox, "native checkbox controls remain between headings")
	assert(ns.testSaved.first == true and ns.testSaved.second == false, "headings preserve existing values")
	sim:input(function()
		rows[4]:OnCheckboxValueChanged(true)
	end)
	assert(ns.testSaved.first == true and ns.testSaved.second == true, "native control writes only its own setting")
	sim:expectNoErrors(ADDON)
end)

scenario("canvas section headings preserve localized controls", function(sim)
	sim.impl["C_SettingsUtil.OpenSettingsPanel"] = function(id, element)
		return sim.G.SettingsPanel:OpenToCategory(id, element)
	end
	sim:login()
	sim.G.CreateSecureDelegate = nil
	local ns = assert(sim.loader.addons[ADDON]).ns
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 ns.testSaved = { enabled = true }
 local category, panel = ns.SettingsPage.Register("Canvas groups", function(target, page)
  ns.testHeader = page.AddHeader(target, "Heading", "Help")
  ns.testCheck = page.AddCheck(target, "Enabled", function() return ns.testSaved.enabled end,
   function(value) ns.testSaved.enabled = value end)
 end, { Heading = "Localized heading", Help = "Localized help" })
 ns.testCategory, ns.testPanel = category, panel
 ]],
		ns
	)
	sim:input(function()
		ns.OpenSettingsPanel(ns.testCategory:GetID())
	end)
	sim:advance(0.2)
	assert(ns.testHeader.Title:GetText() == "Localized heading", "canvas header reads its page locale")
	assert(ns.testCheck:GetChecked(), "saved check is shown beneath the heading")
	sim:input(function()
		ns.testCheck:Click()
	end)
	assert(not ns.testSaved.enabled, "the grouped check writes its own saved value")
	sim:expectNoErrors(ADDON)
end)

scenario("canvas section Defaults button restores defaults", function(sim)
	sim.impl["C_SettingsUtil.OpenSettingsPanel"] = function(id, element)
		return sim.G.SettingsPanel:OpenToCategory(id, element)
	end
	sim:login()
	sim.G.CreateSecureDelegate = nil
	local ns = assert(sim.loader.addons[ADDON]).ns
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 ns.testSaved = { check = true, scale = 1.5, plain = false }
 local category, panel = ns.SettingsPage.Register("Canvas defaults", function(target, page)
  ns.testCheck = page.AddCheck(target, "Default check", function() return ns.testSaved.check end,
   function(value) ns.testSaved.check = value end, nil, true)
  ns.testSlider = page.AddSlider(target, "Default slider", function() return ns.testSaved.scale end,
   function(value) ns.testSaved.scale = value end, 0.5, 2, 0.5, nil, 1)
  ns.testPlain = page.AddCheck(target, "Plain check", function() return ns.testSaved.plain end,
   function(value) ns.testSaved.plain = value end)
 end, nil)
 ns.testCategory, ns.testPanel = category, panel
 ]],
		ns
	)
	sim:input(function()
		ns.OpenSettingsPanel(ns.testCategory:GetID())
	end)
	sim:advance(0.2)
	assert(sim.G.SettingsPanel:IsShown(), "settings visible")
	local button, count
	for _, child in ipairs({ ns.testPanel:GetChildren() }) do
		if child:GetObjectType() == "Button" and child:GetText() == sim.G.SETTINGS_DEFAULTS then
			button = child
			count = (count or 0) + 1
		end
	end
	assert(button and count == 1, "the page has one Defaults button")
	assert(
		button:IsShown()
			and button:GetBottom() > ns.testCheck:GetTop()
			and button:GetLeft() > ns.testPanel.title:GetRight(),
		"the Defaults button sits above the rows and right of the title"
	)
	sim:input(function()
		ns.testCheck:Click()
		ns.testSlider:SetValue(2)
		ns.testPlain:Click()
	end)
	assert(not ns.testSaved.check and not ns.testCheck:GetChecked(), "the check changed through its widget")
	assert(ns.testSaved.scale == 2 and ns.testSlider:GetValue() == 2, "the slider changed through its widget")
	assert(ns.testSaved.plain and ns.testPlain:GetChecked(), "the plain check changed through its widget")
	sim:input(function()
		button:Click()
	end)
	assert(ns.testSaved.check and ns.testCheck:GetChecked(), "Defaults restored the check")
	assert(ns.testSaved.scale == 1 and ns.testSlider:GetValue() == 1, "Defaults restored the slider")
	assert(ns.testSaved.plain and ns.testPlain:GetChecked(), "Defaults left the row without a default alone")
	sim:expectNoErrors(ADDON)
end)

scenario("core settings pages keep the settings panel secure", function(sim)
	sim.impl["C_SettingsUtil.OpenSettingsPanel"] = function(id, element)
		return sim.G.SettingsPanel:OpenToCategory(id, element)
	end
	sim:login()
	sim.G.CreateSecureDelegate = nil
	local ns = assert(sim.loader.addons[ADDON]).ns
	sim:runAs(
		"OtherAddon",
		[[
 local category = Settings.RegisterCanvasLayoutCategory(CreateFrame("Frame"), "Other addon")
 Settings.RegisterAddOnCategory(category)
 ]]
	)
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 ns.testCanvasSaved = { check = true, scale = 1.5 }
 local category, panel = ns.SettingsPage.Register("Canvas secure", function(target, page)
  page.AddCheck(target, "Default check", function() return ns.testCanvasSaved.check end,
   function(value) ns.testCanvasSaved.check = value end, nil, true)
  page.AddSlider(target, "Default slider", function() return ns.testCanvasSaved.scale end,
   function(value) ns.testCanvasSaved.scale = value end, 0.5, 2, 0.5, nil, 1)
 end, nil)
 ns.testCanvasCategory, ns.testCanvasPanel = category, panel
 ]],
		ns
	)
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 local category = Settings.RegisterVerticalLayoutCategory("Native secure")
 Settings.RegisterAddOnCategory(category)
 assert(ns.SettingsSections.Register(category, "Section", "Section tooltip"))
 ns.testNativeSaved = false
 local setting = Settings.RegisterProxySetting(category, "ForeverCoreSectionsSecure", Settings.VarType.Boolean,
  "Option", false, function() return ns.testNativeSaved end, function(value) ns.testNativeSaved = value end)
 Settings.CreateCheckbox(category, setting, "Option tooltip")
 ns.testNativeCategory = category
 ]],
		ns
	)
	sim:runAs(
		ADDON,
		[[
 local ns = ...
 local category = Settings.RegisterVerticalLayoutCategory("Shown control")
 Settings.RegisterAddOnCategory(category)
 local header = CreateSettingsListSectionHeaderInitializer("Shown control", "Control tooltip")
 header:AddShownPredicate(function() return true end)
 Settings.RegisterInitializer(category, header)
 ns.testShownCategory = category
 ]],
		ns
	)
	local focusCalls, focusTaint = 0, nil
	local focusContainer = sim.G.SettingsPanel.FocusContainer
	sim.G.SettingsPanel.FocusContainer = function(self, ...)
		focusCalls = focusCalls + 1
		focusTaint = sim.taint.current
		return focusContainer(self, ...)
	end
	local function open(category)
		local before = focusCalls
		sim:input(function()
			assert(ns.OpenSettingsPanel(category:GetID()), "OpenSettingsPanel accepts the category")
		end)
		sim:advance(0.2)
		assert(focusCalls > before, "opening ran the panel's FocusContainer")
		return focusTaint
	end
	assert(open(ns.testCanvasCategory) == nil, "a canvas page keeps the panel untainted")
	assert(open(ns.testNativeCategory) == nil, "a native settings row keeps the panel untainted")
	assert(open(ns.testShownCategory) == ADDON, "a shown predicate makes the panel run as the addon")
	sim:expectNoErrors(ADDON)
end)
