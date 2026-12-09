-- A tracker replacement that shrinks the shared tracker fonts (EllesmereUI sets them to 1 px and drops their shadow)
-- must not shrink core's sections: their text keeps readable fallback fonts, and follows the shared font again once
-- it is readable (#1099).
local harness = dofile("tests/tracker_host_harness.lua")

local t = harness.new({ hostSettings = { x = 30, y = -40 } })
local check = t.check
local env = t.env

local function NewFont(name, size, face)
	local font = { name = name, size = size }
	function font:GetFont() -- luacheck: ignore 212
		return face or "Fonts\\FRIZQT__.TTF", self.size, ""
	end
	function font:SetFont(_, newSize)
		self.size = newSize
	end
	function font.SetShadowColor() end
	function font:SetShadowOffset(x, y)
		self.shadow = { x, y }
	end
	return font
end
env.ObjectiveTrackerLineFont = NewFont("ObjectiveTrackerLineFont", 1)
env.ObjectiveTrackerHeaderFont = NewFont("ObjectiveTrackerHeaderFont", 1)
-- The chat font is Arial Narrow on Roman locales; the game's own tracker fonts and GameFontNormal are Friz Quadrata.
env.ChatFontNormal = NewFont("ChatFontNormal", 14, "Fonts\\ARIALN.TTF")
env.GameFontNormal = NewFont("GameFontNormal", 12)
env.CreateFont = function(name)
	local font = NewFont(name, 0)
	env[name] = font
	return font
end

local function NewText(font, fontEnv)
	local text = { font = font, justify = {} }
	function text:GetFont()
		return (self.font or font):GetFont()
	end
	function text:SetFontObject(name)
		self.font = (fontEnv or env)[name]
	end
	function text:SetJustifyH(value)
		self.justify.h = value
	end
	function text:SetJustifyV(value)
		self.justify.v = value
	end
	return text
end

local module = t.scrollModule(1, 1, 20)
module.Header.Text = NewText(env.ObjectiveTrackerHeaderFont)
local line = { Text = NewText(env.ObjectiveTrackerLineFont), Dash = NewText(env.ObjectiveTrackerLineFont) }
local block = { HeaderText = NewText(env.ObjectiveTrackerLineFont), usedLines = { a = line } }
module.usedBlocks = { Block = { [1] = block } }
t.ready()
t.drain()
t.host:MarkDirty()
t.drain()

local lineFallback, headerFallback = env.ForeverCoreTrackerLineFont, env.ForeverCoreTrackerHeaderFont
check(lineFallback and lineFallback.size == 12, "line text falls back to the game's 12 px minimum")
check(headerFallback and headerFallback.size == 14, "section header falls back to the 14 px minimum")
check(headerFallback and select(1, headerFallback:GetFont()) == "Fonts\\FRIZQT__.TTF", "the fallback keeps the UI face")
check(lineFallback and lineFallback.shadow and lineFallback.shadow[2] == -1, "the fallback carries a shadow")
check(line.Text.font == lineFallback and line.Dash.font == lineFallback, "a line's text and dash use the fallback")
check(block.HeaderText.font == lineFallback, "a block header uses the fallback")
check(module.Header.Text.font == headerFallback, "the section header uses the fallback")
check(line.Text.justify.h == "LEFT" and line.Text.justify.v == "TOP", "fallback text keeps the left and top edge")

-- The shared fonts become readable again (Edit Mode or the replacement is turned off): the text follows them.
env.ObjectiveTrackerLineFont.size, env.ObjectiveTrackerHeaderFont.size = 14, 16
t.host:MarkDirty()
t.drain()
check(line.Text.font == env.ObjectiveTrackerLineFont, "text returns to the shared line font once it is readable")
check(module.Header.Text.font == env.ObjectiveTrackerHeaderFont, "the header returns to the shared font")

-- A replacement that shrinks the shared fonts after the first layout reaches a manually placed column, which lays out
-- for no placement change: the next quest log update still rebuilds the text.
env.ObjectiveTrackerLineFont.size = 1
local before = module.updates
t.recheck("QUEST_LOG_UPDATE")
check(line.Text.font == lineFallback, "a font shrunk after the first layout falls back without a placement change")
t.drain()
check(module.updates > before, "the shrunk font lays the section out again")

-- Edit Mode scales the stock 14 pt header to 13.999999046326, a 32-bit float short of 14: still readable, so the
-- text stays on the shared font, and a fallback follows it back (#1134).
env.ObjectiveTrackerHeaderFont.size = 13.999999046326
env.ObjectiveTrackerLineFont.size = 11.999999046326
module.Header.Text.font, line.Text.font = env.ObjectiveTrackerHeaderFont, env.ObjectiveTrackerLineFont
t.host:MarkDirty()
t.drain()
check(module.Header.Text.font == env.ObjectiveTrackerHeaderFont, "a float-rounded 14 pt header keeps the shared font")
check(line.Text.font == env.ObjectiveTrackerLineFont, "a float-rounded 12 pt line stays on the shared font")
env.ObjectiveTrackerHeaderFont.size = 1
module.Header.Text.font = env.ObjectiveTrackerHeaderFont
t.host:MarkDirty()
t.drain()
check(module.Header.Text.font == headerFallback, "a shrunk header still falls back")
env.ObjectiveTrackerHeaderFont.size = 13.999999046326
t.host:MarkDirty()
t.drain()
check(module.Header.Text.font == env.ObjectiveTrackerHeaderFont, "a fallback header follows a float-rounded 14 pt font")

-- Blizzard's AutoScalingFontStringMixin, which ObjectiveTrackerModuleHeaderTemplate mixes onto Header.Text, caches the
-- line height on its first ScaleTextToFit and scales every later title against that cache. A section header set while
-- the shared font is 1 px caches a 1 px baseline, so after the readable fallback a longer title clamps its scale to
-- 12 and draws three giant dots in a 200 px box (#1182). The stub below keeps the mixin's clamp and shrink loop.
local MIXIN_MIN_LINE_HEIGHT = 12 -- the header template's minLineHeight

local function NewScalingText(textFont, width, fontEnv)
	local text = NewText(textFont, fontEnv)
	text.width, text.textScale, text.minLineHeight = width, 1, MIXIN_MIN_LINE_HEIGHT
	function text:GetText()
		return self.text
	end
	function text:SetText(value)
		self.text = value
		self:ScaleTextToFit()
	end
	function text:GetTextScale()
		return self.textScale
	end
	function text:SetTextScale(value)
		self.textScale = value
	end
	function text:GetLineHeight()
		return (select(2, self:GetFont()))
	end
	function text:GetWidth()
		return self.width
	end
	-- The client's unbounded width already carries the text scale, which ScaleTextToFit divides back out.
	function text:GetUnboundedStringWidth()
		return #(self.text or "") * select(2, self:GetFont()) * 0.85 * self.textScale
	end
	function text:IsTruncated()
		return self:GetUnboundedStringWidth() > self.width
	end
	function text:ScaleTextToFit()
		if not self.baseLineHeight then
			self.baseLineHeight = math.floor(self:GetLineHeight() + 0.5)
		end
		local baseLineHeight = self.baseLineHeight
		local tryHeight = baseLineHeight
		local minLineHeight = self.minLineHeight
		local stringWidth = self:GetUnboundedStringWidth() / self:GetTextScale()
		if stringWidth > 0 then
			local targetScale = self:GetWidth() / stringWidth
			if targetScale >= 1 then
				tryHeight = baseLineHeight
			else
				tryHeight = math.floor(targetScale * baseLineHeight + 0.5)
				if tryHeight < minLineHeight then
					tryHeight = minLineHeight
				end
			end
		end
		while tryHeight >= minLineHeight do
			local scale = tryHeight / baseLineHeight
			self:SetTextScale(scale)
			if self:IsTruncated() then
				tryHeight = tryHeight - 1
			else
				break
			end
		end
	end
	return text
end

local scaled = harness.new({ hostSettings = { x = 30, y = -40 }, deferReady = true })
local scaledEnv = scaled.env
scaledEnv.ObjectiveTrackerHeaderFont = NewFont("ObjectiveTrackerHeaderFont", 1)
scaledEnv.GameFontNormal = NewFont("GameFontNormal", 12)
scaledEnv.CreateFont = function(name)
	local font = NewFont(name, 0)
	scaledEnv[name] = font
	return font
end
local scaledModule = scaled.scrollModule(1, 1, 20)
local scalingHeader = NewScalingText(scaledEnv.ObjectiveTrackerHeaderFont, 200, scaledEnv)
scaledModule.Header.Text = scalingHeader
scalingHeader:SetText("Journey")
check(scalingHeader.baseLineHeight == 1, "a title set at 1 px caches the 1 px line height, as the mixin does")
scaled.ready()
scaled.drain()
scaled.host:MarkDirty()
scaled.drain()
check(
	scalingHeader.font == scaledEnv.ForeverCoreTrackerHeaderFont,
	"the section header takes the readable fallback at 1 px"
)
scalingHeader:SetText("Journey  16:20 · 17.5 km")
check(scalingHeader.textScale <= 1, "a longer title keeps a scale of 1 or less on the readable header")
check(scalingHeader.baseLineHeight >= 14, "the cached line height is recomputed at the readable font")

-- A cache taken at an unreadable height is cleared even when the text is already on a readable font.
scaledEnv.ObjectiveTrackerHeaderFont.size = 16
scaled.host:MarkDirty()
scaled.drain()
check(
	scalingHeader.font == scaledEnv.ObjectiveTrackerHeaderFont,
	"the header follows the shared font once it is readable again"
)
scalingHeader.baseLineHeight = 1
scaled.host:MarkDirty()
scaled.drain()
check(scalingHeader.baseLineHeight >= 14, "a stale cached line height is recomputed while on a readable font")
check(scalingHeader.textScale <= 1, "a readable font never keeps the stale scale")

-- GetLineHeight() returning 0 (pre-layout / hidden) or nil must not crash or trigger a per-frame layout loop,
-- and a readable 14 pt font whose measured line height rounds to 13 must settle after one repair.
local measuredLineHeight = 0
function scalingHeader.GetLineHeight()
	return measuredLineHeight
end
scalingHeader.baseLineHeight = 0
local beforeZero = scaledModule.updates
scaled.host:MarkDirty()
scaled.drain()
check(scaledModule.updates == beforeZero + 1, "a zero line height before layout does not schedule a second layout pass")

measuredLineHeight = nil
scalingHeader.baseLineHeight = 1
local beforeNil = scaledModule.updates
scaled.host:MarkDirty()
scaled.drain()
check(scaledModule.updates == beforeNil + 1, "a nil line height skips ScaleTextToFit without throwing or looping")

scaledEnv.ObjectiveTrackerHeaderFont.size = 14
measuredLineHeight = 13
scalingHeader.baseLineHeight = 1
scaled.host:MarkDirty()
scaled.drain()
check(scalingHeader.baseLineHeight == 13, "a 14 pt font with a 13 px line height repairs a stale 1 px cache")
local beforeSettled = scaledModule.updates
scaled.host:MarkDirty()
scaled.drain()
check(scaledModule.updates == beforeSettled + 1, "a 14 pt font whose line height rounds to 13 settles without looping")

print("tracker_fonts_spec: " .. (t.checks() + scaled.checks()) .. " checks passed")
