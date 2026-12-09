-- luacheck: read globals scenario ADDON
-- Every Region animates in the client: a tracker row that pulses its own text builds an animation group on a
-- font string as it would on a frame or texture.
scenario("font strings and textures create animation groups", function(sim)
	sim:login()
	sim:runAs(
		ADDON,
		[[
		local frame = CreateFrame("Frame", nil, UIParent)
		for _, region in ipairs({ frame, frame:CreateTexture(), frame:CreateFontString(nil, "OVERLAY", "GameFontNormal") }) do
			local group = region:CreateAnimationGroup()
			group:CreateAnimation("Alpha")
			assert(region:GetAnimationGroups() == group, "the group belongs to its region")
		end
	]]
	)
end)
