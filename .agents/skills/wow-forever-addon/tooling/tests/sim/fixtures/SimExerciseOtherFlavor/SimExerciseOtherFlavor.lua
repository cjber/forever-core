-- A fixture whose button fails an exercise without allowErrors: only an exercise on the default flavor that still
-- runs proves the declared exercise on Retail did not replace it.
function SimExerciseOtherFlavorOpen()
	C_Map.OpenWorldMap(1454)
end

local button = CreateFrame("Button", "SimExerciseOtherFlavorButton", UIParent)
button:SetSize(100, 20)
button:SetPoint("CENTER")
button:SetScript("OnClick", SimExerciseOtherFlavorOpen)
