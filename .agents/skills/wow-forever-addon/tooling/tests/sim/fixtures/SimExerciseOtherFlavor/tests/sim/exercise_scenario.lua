-- luacheck: read globals scenario
-- This exercise runs on Retail while the runner's default flavor is Forever, so it cannot replace the automatic
-- exercise on Forever.
scenario("an exercise on Retail", { flavor = "retail", allowErrors = true }, function(sim)
	sim:exercise({ allowErrors = true })
end)
