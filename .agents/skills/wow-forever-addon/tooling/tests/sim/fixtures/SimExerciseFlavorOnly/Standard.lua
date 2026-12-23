-- luacheck: globals GetBuildInfo ForeverCore
-- Only the Retail TOC loads this file, and its OptionalDeps line supplies ForeverCore for the automatic exercise.
local _, _, _, interface = GetBuildInfo()
if interface ~= 120107 then
	error("Forever selected the Standard TOC")
end
if not ForeverCore then
	error("ForeverCore was not loaded from the selected Standard TOC")
end
