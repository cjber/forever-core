-- Drives a generated ForeverCoreRun.lua (arg[1]) through each way an addon's files can start, with a fake client
-- frame registry, and checks that each frame the files registered gets every loading event it missed exactly once,
-- and that the files run under a frame the addon itself created.
local runPath = assert(arg[1], "usage: luajit run_replay_harness.lua <ForeverCoreRun.lua>")

local function Session(opts)
	local frames, queued = {}, {}
	local env = setmetatable({}, { __index = _G })
	env.CreateFrame = function()
		local frame = { events = {}, scripts = {} }
		function frame:RegisterEvent(event)
			self.events[event] = true
		end
		function frame:UnregisterEvent(event)
			self.events[event] = nil
		end
		function frame:SetScript(name, script)
			self.scripts[name] = script
		end
		function frame:GetScript(name)
			return self.scripts[name]
		end
		frames[#frames + 1] = frame
		return frame
	end
	env.GetFramesRegisteredForEvent = function(event)
		local out = {}
		for _, frame in ipairs(frames) do
			if frame.events[event] then
				out[#out + 1] = frame
			end
		end
		return unpack(out)
	end
	env.C_Timer = {
		After = function(_, callback)
			queued[#queued + 1] = callback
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
	local got = {}
	local order = {}
	-- The frame a file ran under, and the listener a file registers: the client bills a frame to the addon whose
	-- execution context created it, so the files must not run under a frame another addon's code created.
	local record = {}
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
				record.ranUnder = env.dispatching
				local listener = env.CreateFrame()
				record.listener = listener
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
	local chunk = assert(loadfile(runPath))
	setfenv(chunk, env)("Demo", host)
	-- The runner the generated file created during the addon's own load, and every frame that existed then.
	record.runner = frames[1]
	record.framesAtLoad = #frames
	local session = { got = got, order = order, host = host, record = record }
	function session.Activate()
		ready({}, {})
	end
	function session.Fire(event, ...)
		local listeners = { env.GetFramesRegisteredForEvent(event) }
		for _, frame in ipairs(listeners) do
			local script = frame.scripts.OnEvent
			if script then
				local previous = env.dispatching
				env.dispatching = frame
				script(frame, event, ...)
				env.dispatching = previous
			end
		end
	end
	function session.Tick()
		local run = queued
		queued = {}
		for _, callback in ipairs(run) do
			callback()
		end
		for _, frame in ipairs(frames) do
			local script = frame.scripts.OnUpdate
			if script then
				local previous = env.dispatching
				env.dispatching = frame
				script(frame)
				env.dispatching = previous
			end
		end
	end
	return session
end

local function expect(session, wanted, label)
	local text = table.concat(session.got, " ")
	assert(text == wanted, label .. ": expected [" .. wanted .. "], got [" .. text .. "]")
end

-- The generated file created the runner during the addon's own load, and that is the frame the files ran under.
local function expectOwnFrame(session, label)
	assert(
		session.record.framesAtLoad == 1 and session.record.runner ~= nil,
		label .. ": the file creates its runner frame during the addon's own load"
	)
	assert(session.record.ranUnder == session.record.runner, label .. ": the files run from the runner, not the loader")
	assert(session.record.ranUnder ~= session.record.listener, label .. ": the files run outside the listener's frame")
end

-- Activated at PLAYER_LOGIN, the normal login: activation alone runs nothing, and the runner's own PLAYER_LOGIN then
-- runs the files, with the addon's ADDON_LOADED and the login itself, and nothing for a world entry still to come.
local login = Session({})
login.Activate()
assert(#login.order == 0, "activation alone runs no file, got: " .. table.concat(login.order, ", "))
expect(login, "", "activated at login, before PLAYER_LOGIN")
login.Fire("PLAYER_LOGIN")
expect(login, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "activated at login")
expectOwnFrame(login, "activated at login")
-- The client already counts the addon as loaded, so a file waiting for its own load is called by the runner, after
-- the last file and not inside the file that asked.
assert(
	table.concat(login.order, ", ") == "first file, last file, callback",
	"a file's own-load callback runs after every file, got: " .. table.concat(login.order, ", ")
)
assert(login.host.ForeverCoreHostAfter == nil, "the queue is gone once it has run")
assert(login.host.ForeverCoreHostDeferred == true, "files run at activation stay marked as past the login")
assert(login.host.ForeverCoreHostIncomplete == nil, "every wrapped file registered")
login.Fire("PLAYER_LOGIN")
login.Tick()
expect(login, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "a second PLAYER_LOGIN and a tick add nothing")

-- Reversed order: PLAYER_LOGIN reaches the runner before ForeverCore activates it (a reversed dispatch order, an
-- activation held for combat, or a later activation). Activation runs the files at once, as before.
local reversed = Session({})
reversed.Fire("PLAYER_LOGIN")
assert(#reversed.order == 0, "the login alone runs no file, got: " .. table.concat(reversed.order, ", "))
reversed.Activate()
expect(reversed, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "reversed dispatch order")
assert(reversed.host.ForeverCoreHostDeferred == true, "files run at activation stay marked as past the login")

-- Activated but PLAYER_LOGIN never reaches the runner: the next frame runs the files, once.
local bounded = Session({})
bounded.Activate()
assert(#bounded.order == 0, "activation alone runs no file, got: " .. table.concat(bounded.order, ", "))
bounded.Tick()
expect(bounded, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "the next frame runs the files")
expectOwnFrame(bounded, "the next frame runs the files")
bounded.Tick()
expect(bounded, "ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil", "a second frame adds nothing")

-- Activated after the first world entry (a missed login, or after combat): the world entry with its arguments too.
local world = Session({ worldSeen = true, loggedIn = true })
world.Activate()
expect(
	world,
	"ADDON_LOADED:Demo:nil PLAYER_LOGIN:nil:nil PLAYER_ENTERING_WORLD:true:false",
	"activated after the world entry"
)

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
assert(#late.got == 5, "no second delivery")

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
