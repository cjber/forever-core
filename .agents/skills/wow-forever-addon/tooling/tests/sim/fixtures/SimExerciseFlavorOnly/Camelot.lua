-- luacheck: globals GetBuildInfo ForeverCore
-- Only the Forever TOC loads this file. If Retail selects it, the interface check catches the wrong TOC; if
-- optional dependencies come from the wrong TOC, the Standard TOC's ForeverCore would leak in.
local _, _, _, interface = GetBuildInfo()
if interface ~= 16001 then
	error("Retail selected the Camelot TOC")
end
if ForeverCore then
	error("ForeverCore came from the Standard TOC on Forever")
end
