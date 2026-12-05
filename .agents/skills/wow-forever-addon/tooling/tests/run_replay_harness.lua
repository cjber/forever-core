-- Drives a generated ForeverCoreRun.lua (arg[1]) through each way an addon's files can start, with a fake client
-- frame registry, and checks that each frame the files registered gets every loading event it missed exactly once,
-- and that the files run on the addon's own code path, not the loader's.
--
-- The fake client models the profiler's rule: a frame and every timer belong to the addon whose code path created
-- them, and only an engine dispatch (Fire delivering OnEvent, Tick running a shown frame's OnUpdate or a due timer)
-- switches the path to that frame's or timer's addon. A script fired synchronously by a call (SetAttribute ->
-- OnAttributeChanged, Show -> OnShow) keeps the caller's path.
local runPath = assert(arg[1], "usage: luajit run_replay_harness.lua <ForeverCoreRun.lua>")

local function Session(opts)
	local frames, timers = {}, {}
	local registered = {}
	local env = setmetatable({}, { __index = _G })
	env.current = "Harness"
	env.worldFired = false

	local function dispatch(owner, callback, ...)
		local caller = env.current
		env.current = owner
		callback(...)
		env.current = caller
	end

	env.CreateFrame = function()
		local frame = { owner = env.current, events = {}, scripts = {}, shown = false }
		local function remove(event)
			local list = registered[event]
			if not list then
				return
			end
			for index = #list, 1, -1 do
				if list[index] == frame then
					table.remove(list, index)
				end
			end
		end
		function frame:RegisterEvent(event)
			if self.events[event] then
				return
			end
			self.events[event] = true
			registered[event] = registered[event] or {}
			registered[event][#registered[event] + 1] = self
		end
		function frame:UnregisterEvent(event)
			if self.events[event] then
				self.events[event] = nil
				remove(event)
			end
		end
		function frame:SetScript(name, script)
			self.scripts[name] = script
		end
		function frame:GetScript(name)
			return self.scripts[name]
		end
		-- Both run at once, synchronously, on the caller's path.
		function frame:Show()
			self.shown = true
			if self.scripts.OnShow then
				self.scripts.OnShow(self)
			end
		end
		function frame:Hide()
			self.shown = false
			if self.scripts.OnHide then
				self.scripts.OnHide(self)
			end
		end
		function frame:SetAttribute(name, value)
			if self.scripts.OnAttributeChanged then
				self.scripts.OnAttributeChanged(self, name, value)
			end
		end
		frames[#frames + 1] = frame
		return frame
	end
	env.GetFramesRegisteredForEvent = function(event)
		local out = {}
		for index, frame in ipairs(registered[event] or {}) do
			out[index] = frame
		end
		return unpack(out)
	end
	env.C_Timer = {
		After = function(_, callback)
			timers[#timers + 1] = { owner = env.current, callback = callback }
		end,
	}
	env.IsLoggedIn = function()
		return opts.loggedIn == true
	end
	local ready
	env.ForeverCoreLoader = {
		OnReady = function(callback)
			if opts.inline then
				callback({}, {})
			else
				ready = callback
			end
		end,
		Seen = function(event)
			return event == "PLAYER_ENTERING_WORLD" and opts.worldSeen == true
		end,
		WorldEntry = function()
			if opts.unobserved then
				return
			end
			return true, false
		end,
	}
	local function activate()
		if ready then
			ready({}, {})
		end
	end

	-- The loader's own frame, owned by a different addon, registering PLAYER_LOGIN before the consumer loads.
	env.current = "Loader"
	local loader = env.CreateFrame()
	if opts.activateAtWorld then
		loader:RegisterEvent("PLAYER_ENTERING_WORLD")
	end
	if not opts.runnerFirst then
		loader:RegisterEvent("PLAYER_LOGIN")
	end
	loader:SetScript("OnEvent", function(self, event)
		if event == "PLAYER_LOGIN" then
			self:UnregisterEvent(event)
			if not opts.held then
				activate()
			end
		elseif event == "PLAYER_ENTERING_WORLD" and opts.activateAtWorld then
			activate()
		end
	end)

	local got, order, created = {}, {}, {}
	local ranUnder, worldAtRun
	local host = {
		ForeverCoreHostChunks = {
			-- A file waiting for its own addon's load, as ns.OnFilesLoaded does: on the runner's queue when there is
			-- one, else through the client, which calls back at ADDON_LOADED.
			function(_, ns)
				local function callback()
					order[#order + 1] = "callback"
				end
				if ns.ForeverCoreHostAfter then
					table.insert(ns.ForeverCoreHostAfter, callback)
				else
					order[#order + 1] = "client"
				end
				order[#order + 1] = "first file"
			end,
			function(addon)
				order[#order + 1] = "last file"
				ranUnder = env.current
				worldAtRun = env.worldFired
				local listener = env.CreateFrame()
				created[#created + 1] = listener
				for _, event in ipairs({ "ADDON_LOADED", "PLAYER_LOGIN", "PLAYER_ENTERING_WORLD" }) do
					listener:RegisterEvent(event)
				end
				listener:SetScript("OnEvent", function(_, event, a, b)
					got[#got + 1] = event .. ":" .. tostring(a) .. ":" .. tostring(b)
				end)
				return addon
			end,
		},
	}
	-- The client loads the consumer's files on that addon's own path.
	env.current = "Demo"
	local chunk = assert(loadfile(runPath))
	setfenv(chunk, env)("Demo", host)
	-- The runner is the frame this file creates during that load.
	local runner = frames[#frames]
	if opts.runnerFirst then
		loader:RegisterEvent("PLAYER_LOGIN")
	end

	local session = { got = got, order = order, host = host, runner = runner, created = created }
	function session.Activate()
		dispatch("Loader", activate)
	end
	function session.RanUnder()
		return ranUnder
	end
	function session.WorldAtRun()
		return worldAtRun == true
	end
	function session.Fire(event, ...)
		-- The client's own world entry carries the loader's flags.
		if event == "PLAYER_ENTERING_WORLD" and select("#", ...) == 0 then
			local initialLogin, reloadingUi = env.ForeverCoreLoader.WorldEntry()
			return session.Fire(event, initialLogin == true, reloadingUi == true)
		end
		local listeners = { env.GetFramesRegisteredForEvent(event) }
		local wasWorld = env.worldFired
		if event == "PLAYER_ENTERING_WORLD" then
			env.worldFired = true
		end
		for _, frame in ipairs(listeners) do
			local script = frame.scripts.OnEvent
			if script then
				dispatch(frame.owner, script, frame, event, ...)
			end
		end
		env.worldFired = wasWorld
	end
	function session.Tick()
		local due = timers
		timers = {}
		local shown = {}
		for _, frame in ipairs(frames) do
			if frame.shown and frame.scripts.OnUpdate then
				shown[#shown + 1] = frame
			end
		end
		for _, frame in ipairs(shown) do
			if frame.shown then
				dispatch(frame.owner, frame.scripts.OnUpdate, frame, 0)
			end
		end
		for _, timer in ipairs(due) do
			dispatch(timer.owner, timer.callback)
		end
	end
	return session
end

local function expect(session, wanted, label)
	local text = table.concat(session.got, " ")
	assert(text == wanted, label .. ": expected [" .. wanted .. "], got [" .. text .. "]")
end

local function count(values, wanted)
	local total = 0
	for _, value in ipairs(values) do
		if value == wanted then
			total = total + 1
		end
	end
	return total
end

local function consumerPath(session, label)
	assert(
		session.RanUnder() == "Demo",
		label .. ": the files run on " .. tostring(session.RanUnder()) .. "'s path, not the addon's"
	)
	assert(session.runner.owner == "Demo", label .. ": the runner belongs to " .. tostring(session.runner.owner))
	for _, frame in ipairs(session.created) do
		assert(frame.owner == "Demo", label .. ": a frame the files created belongs to " .. tostring(frame.owner))
	end
end

-- The loader activates in its own PLAYER_LOGIN handler, which runs first; the runner's handler then runs the files
-- in the same login dispatch, on the addon's path and before the world entry.
local login = Session({})
login.Fire("PLAYER_LOGIN")
expect(login, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "login: the files run in the login dispatch")
consumerPath(login, "login")
assert(count(login.order, "last file") == 1, "login: the files ran once")
assert(login.WorldAtRun() == false, "login: the files ran before the world entry")
-- The client already counts the addon as loaded, so a file waiting for its own load is called by the runner, after
-- the last file and not inside the file that asked.
assert(
	table.concat(login.order, ", ") == "first file, last file, callback",
	"login: a file's own-load callback runs after every file, got: " .. table.concat(login.order, ", ")
)
assert(login.host.ForeverCoreHostAfter == nil, "login: the queue is gone once it has run")
assert(login.host.ForeverCoreHostDeferred == true, "login: files run at activation stay marked as past the login")
assert(login.host.ForeverCoreHostIncomplete == nil, "login: every wrapped file registered")
login.Fire("PLAYER_ENTERING_WORLD")
expect(
	login,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:true:false",
	"login: the client delivers the world entry after the files"
)
login.Tick()
assert(count(login.order, "last file") == 1, "login: the runner's OnUpdate does not run the files again")

-- Activated after login and after the world entry, held by combat: the files run on the next Tick, on the addon's
-- path, and the world entry is replayed with the loader's flags.
local held = Session({ held = true, worldSeen = true })
held.Fire("PLAYER_LOGIN")
expect(held, "", "held: login alone runs nothing")
held.Fire("PLAYER_ENTERING_WORLD")
expect(held, "", "held: the world entry alone runs nothing")
held.Activate()
assert(count(held.order, "last file") == 0, "held: activation alone runs nothing")
held.Tick()
expect(
	held,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:true:false",
	"held: the next Tick runs the files and replays the loading events"
)
consumerPath(held, "held")
assert(count(held.order, "last file") == 1, "held: the files ran once")
held.Tick()
assert(count(held.order, "last file") == 1, "held: a later Tick does not run the files again")

-- A world entry without a login: activation arrives during the entry, so the files run on the next Tick and the
-- entry is replayed.
local world = Session({ activateAtWorld = true, worldSeen = true })
world.Fire("PLAYER_ENTERING_WORLD")
assert(count(world.order, "last file") == 0, "world: the entry alone runs nothing")
world.Tick()
expect(
	world,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:true:false",
	"world: the next Tick runs the files and replays the world entry"
)
consumerPath(world, "world")
assert(count(world.order, "last file") == 1, "world: the files ran once")

-- The client dispatches the runner's PLAYER_LOGIN before the loader's: the files wait for the loader to activate,
-- then run on the next Tick, once.
local runnerFirst = Session({ runnerFirst = true })
runnerFirst.Fire("PLAYER_LOGIN")
expect(runnerFirst, "", "runner first: the runner's login alone runs nothing")
assert(count(runnerFirst.order, "last file") == 0, "runner first: nothing runs inside the login dispatch")
runnerFirst.Tick()
expect(
	runnerFirst,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil",
	"runner first: the next Tick runs the files and replays what they missed"
)
consumerPath(runnerFirst, "runner first")
assert(count(runnerFirst.order, "last file") == 1, "runner first: the files ran once")
runnerFirst.Fire("PLAYER_ENTERING_WORLD")
runnerFirst.Tick()
assert(count(runnerFirst.order, "last file") == 1, "runner first: a later Tick does not run the files again")
assert(count(runnerFirst.got, "PLAYER_LOGIN:nil:nil") == 1, "runner first: the login is delivered once")

-- The standalone already running at startup: the files run inline and the client delivers every event itself.
local startup = Session({ inline = true })
assert(table.concat(startup.order, ", ") == "client, first file, last file", "inline, the client's own wait is used")
assert(startup.host.ForeverCoreHostDeferred == nil, "files run inline at startup are not marked")
startup.Fire("ADDON_LOADED", "Demo")
startup.Tick()
expect(startup, "ADDON_LOADED:Demo:nil", "inline at startup misses nothing")

-- A load-on-demand host joining a running copy after login: inline, its own ADDON_LOADED arrives from the client,
-- then the login and world entry it missed follow on the next frame, once.
local late = Session({ inline = true, loggedIn = true, worldSeen = true })
expect(late, "", "nothing is delivered inside the file load")
late.Fire("ADDON_LOADED", "Other")
late.Tick()
expect(late, "ADDON_LOADED:Other:nil", "another addon's load delivers nothing missed")
late.Fire("ADDON_LOADED", "Demo")
expect(late, "ADDON_LOADED:Other:nil ADDON_LOADED:Demo:nil", "the host's own ADDON_LOADED comes from the client")
late.Tick()
expect(
	late,
	"ADDON_LOADED:Other:nil ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:true:false",
	"then the missed login and world entry, once"
)
late.Fire("ADDON_LOADED", "Demo")
late.Tick()
assert(count(late.got, "PLAYER_LOGIN:nil:nil") == 1, "no second login delivery")
assert(count(late.got, "PLAYER_ENTERING_WORLD:true:false") == 1, "no second world entry delivery")

-- An older registry can know the world entry is past without having seen its flags.
local unobserved = Session({ inline = true, loggedIn = true, worldSeen = true, unobserved = true })
unobserved.Fire("ADDON_LOADED", "Demo")
unobserved.Tick()
expect(
	unobserved,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:false:false",
	"late load without an observed world entry"
)

print("run_replay_harness: passed")
