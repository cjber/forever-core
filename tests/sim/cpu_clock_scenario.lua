-- luacheck: read globals scenario
-- debugprofilestop is the simulator's virtual CPU clock (forever_sim/clock.lua): the simulated frame clock plus the Lua
-- work executed, priced at a fixed rate, so an addon that budgets a frame's work by it stops at the same point on
-- every host. This pins the pricing and the determinism. Before the clock was virtual it returned os.clock(), and a
-- planner slicing by milliseconds did host-dependent work per frame, landing a route on a different frame on a slower
-- runner.
scenario("debugprofilestop prices work, not the host", function(sim)
	local Clock = require("clock")
	local G = sim.G
	local quantum = Clock.PERIOD * Clock.MS_PER_INSTRUCTION

	-- 20,000 iterations of one addition, two VM instructions each: exactly 40,000 instructions.
	local function spin()
		local x = 0
		for i = 1, 20000 do
			x = x + i
		end
		return x
	end

	-- Starts a reading just after a hook firing, so where the reading falls inside the clock's 1,000-instruction
	-- grain does not depend on what ran before it (a host busy-wait, another scenario). The same measurement then
	-- reads the same value wherever it is made.
	local function align()
		local before = Clock.count
		for _ = 1, 5000 do
			if Clock.count ~= before then
				return
			end
		end
		error("the virtual clock did not advance")
	end

	local function measure()
		align()
		local started = G.debugprofilestop()
		spin()
		return G.debugprofilestop() - started
	end

	-- The reading is around a million virtual milliseconds, so its doubles sit on a 1e-10 grid: two deltas of the same
	-- work may land one grid step apart. Anything a host clock adds is milliseconds, far above this.
	local function same(a, b)
		return math.abs(a - b) < 1e-8
	end

	local first = measure()
	-- Exactly 40 periods of 10 us.
	assert(
		math.abs(first - 40 * quantum) < 1e-8,
		"a 40,000 instruction loop is 40 clock periods, got " .. tostring(first)
	)
	assert(same(measure(), first), "the same loop reads the same delta twice")
	-- Real CPU spent around a reading must not reach it: busy-wait 50 ms of host time between two runs.
	local deadline = os.clock() + 0.05
	while os.clock() < deadline do
	end
	assert(os.clock() >= deadline, "the host busy-wait ran")
	assert(same(measure(), first), "a host busy-wait between runs does not change the delta")

	-- The frame clock is priced too: half a second of sim:advance reads 500 ms, plus the work the frames ran.
	local started = G.debugprofilestop()
	sim:advance(0.5)
	local advanced = G.debugprofilestop() - started
	assert(advanced >= 500, "half a second of frame time reads at least 500 ms")
	local periods = (advanced - 500) / quantum
	assert(math.abs(periods - math.floor(periods + 0.5)) < 1e-6, "the frame work is whole clock periods")

	-- Readings never go back.
	local last = G.debugprofilestop()
	for _ = 1, 100 do
		local now = G.debugprofilestop()
		assert(now >= last, "debugprofilestop never goes back")
		last = now
	end

	-- The counter a scenario reads instead of installing a hook: the same loop, the same 40,000 instructions.
	align()
	local before = sim:instructions()
	spin()
	assert(sim:instructions() - before == 40 * Clock.PERIOD, "sim.instructions counts the loop's instructions")

	-- debug.sethook would replace the VM's one hook and freeze the clock; the runner refuses it at the call.
	local ok, err = pcall(debug.sethook, function() end, "", Clock.PERIOD)
	assert(not ok, "a scenario cannot install its own hook")
	assert(tostring(err):find("sim.instructions", 1, true), "the refusal says what to read instead")
	assert(same(measure(), first), "and the clock still runs")

	-- debugprofilestart moves the origin to the current reading every time it is called, the second call included:
	-- what is read right after it is only the work since it, never the frame time of the runs before it.
	G.debugprofilestart()
	sim:advance(1)
	G.debugprofilestart()
	local sinceStart = G.debugprofilestop()
	assert(sinceStart >= 0, "a reading after debugprofilestart is not negative, got " .. tostring(sinceStart))
	assert(
		sinceStart < 1,
		"a reading right after the second debugprofilestart is the work since it, got " .. tostring(sinceStart)
	)
	local startPeriods = sinceStart / quantum
	assert(
		math.abs(startPeriods - math.floor(startPeriods + 0.5)) < 1e-6,
		"the work since the second debugprofilestart is whole clock periods"
	)
end)
