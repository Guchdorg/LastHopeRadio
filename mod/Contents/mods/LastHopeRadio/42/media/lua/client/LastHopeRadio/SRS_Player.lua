-- Last Hope Radio player (client; also runs in SP). Plays the unit the station says is on air, on every radio / TV /
-- car stereo tuned to our frequency, and shows timed subtitles. See docs/static_suppression.md for why the
-- placeholder sounds exist.
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_Catalog"
require "RadioCom/ISRadioInteractions"

SRS_Player = SRS_Player or {}
local P = SRS_Player
local C = SRS_Config
local log, dlog = C.log, C.dlog

C.now()

local SCAN_RADIUS = 12
local ROWS_PER_TICK = 5
local REARM_MS = 500         -- min gap between placeholder re-arms per device
local RETRY_ZERO_MS = 5000   -- retry gap for a placeholder name whose playSoundImpl returned 0
local MAX_REARM_LOGS = 20
local SYNC_RETRY_MS = 3000
local JOIN_TOL = C.SEGMENT_JOIN_TOL_MS
local CAR_POLL_MS = 2000
local LATE_SONG_MIN_MS = 20000   -- tuning in mid-way through a whole-file song plays it only if at least this much of its slot is left
local LATE_FADE_MS = 2500        -- such a song is cut off by the next unit, so it fades out over this long
local NOTE_EVERY_MS = 6000       -- whole-file song: a note-only subtitle this often after the title
-- window part id -> weight in the openness score (0 sealed .. 1 fully open to the air)
local CAR_WINDOWS = {Windshield = 0.35, WindshieldRear = 0.35, WindowFrontLeft = 0.15, WindowFrontRight = 0.15,
                     WindowMiddleLeft = 0.15, WindowMiddleRight = 0.15, WindowRearLeft = 0.15, WindowRearRight = 0.15}
local CAR_OUTSIDE_VOL = 0.45   -- stereo level when no local player is inside the car
local CAR_RAMP_MS = 300
local AWAY_MS = C.AWAY_MS    -- a radio we walked away from keeps following the station, silently, this long
local HEAR_MAX, HEAR_FADE = 16, 4   -- tiles: the game cuts a radio off at 16; our sound fades out over the last 4
local SIGNAL_HOLD_MS = 6000  -- keep the talk placeholder this long after our last doReceiveSignal

local FREQ = nil   -- resolved lazily: station-announced frequency, else sandbox
local function freq()
    return (P.cur and P.cur.freq) or FREQ or C.frequency()
end
P.freq = freq

-- ---------------------------------------------------------------- station state
local cur = nil   -- {seq, id, kind, seg, ms, freq, title, whole, elapsed0, recv}
P.cur = nil

local statusShown = false

function P.onNow(args)
    if not args or not args.seq then return end
    if cur and cur.tmPct ~= args.tmPct then statusShown = false end   -- the mix changed: say so again
    cur = {seq = args.seq, id = args.id, kind = args.kind or "silence", seg = args.seg or 0, ms = args.ms or 0,
           freq = args.freq, title = args.title, whole = args.whole, ownN = args.ownN, tmN = args.tmN, tmPct = args.tmPct, tmChosen = args.tmChosen, talk = args.talk, night = args.night, elapsed0 = args.elapsedMs or 0, recv = C.now()}
    P.cur = cur
    dlog("now seq=" .. tostring(cur.seq) .. " kind=" .. cur.kind .. " id=" .. tostring(cur.id) ..
         " seg=" .. cur.seg .. " elapsed=" .. cur.elapsed0)
end

local function elapsed()
    if not cur then return 0 end
    return cur.elapsed0 + (C.now() - cur.recv)
end

-- sound script name and subtitle lines of the current unit. A whole-file song (True Music) is not in SRS_Catalog: the station
-- sends its title, its id is its sound name, and its lines are the title, then a music note every few seconds.
local function soundFor(u)
    if u.kind == "song" and u.whole then
        local lines = {{ms = 500, text = "[img=music] " .. tostring(u.title or "") .. " [img=music]"}}
        for ms = 500 + NOTE_EVERY_MS, (u.ms or 0) - 3000, NOTE_EVERY_MS do lines[#lines + 1] = {ms = ms, text = "[img=music]"} end
        return u.id, lines
    end
    local clip = u.id and SRS_Catalog.clips[u.id]
    if not clip then return nil end
    if u.kind == "song" then
        local g = clip.segments and clip.segments[u.seg]
        return g and g.sound, clip.lines
    end
    return clip.sound, clip.lines
end

-- a whole-file song whose sound this client does not have (a True Music pack the server has and we lack): treated as silence
local function unplayable(u)
    return u.kind == "song" and u.whole and not (GameSounds and GameSounds.isKnownSound(u.id))
end

-- song-relative start (ms) of segment `seg`
local function segOffset(clip, seg)
    local off = 0
    if clip.segments and seg and seg > 1 then
        for i = 1, seg - 1 do off = off + clip.segments[i].ms end
    end
    return off
end

-- ---------------------------------------------------------------- devices
local records = setmetatable({}, {__mode = "k"})    -- deviceData -> per-device playback record
local recentText = setmetatable({}, {__mode = "k"}) -- deviceData -> last ms (C.now) a line on our freq was shown
local candidates = {}

-- The on-screen radio (sandbox OnScreenRadio, controlled by SRS_RadioPanel): a stand-in for a DeviceData that plays on the
-- local player's own emitter. While a real radio on the station is audible it keeps running at volume 0, so the two are
-- never heard together and it takes over without a gap when the real one is out of range or switched off.
-- Its 100% is twice the level of a real radio's 100% (+6 dB; the user found 1.0 too quiet). FMOD amplifies above 1.0 and
-- the game does not clamp it; our clips peak at about -2 to -7 dB, so much more than this would distort.
local VIRTUAL_GAIN = 2.0
local virtual = { on = false, vol = 0.5, muted = false }
P.virtual = virtual
local vdev = {
    getIsTurnedOn = function() return virtual.on end,
    getChannel = function() return P.freq() end,
    getDeviceVolume = function() return virtual.muted and 0 or virtual.vol * VIRTUAL_GAIN end,
    isVehicleDevice = function() return false end,
    isInventoryDevice = function() return false end,
    getParent = function() return nil end,
    getVehicle = function() return nil end,
    doReceiveSignal = function() end,
}
local worldFound = {}
local scan = {row = 0, pending = {}, px = 0, py = 0, pz = 0, valid = false}
local lastRebuild = 0

local function addCand(list, seen, dd)
    if dd and not seen[dd] then seen[dd] = true; list[#list + 1] = dd end
end

-- devices the local player carries/wears (inventory) or sits next to in a vehicle; used for the music duck
local ownDevs = setmetatable({}, {__mode = "k"})

local function inventoryDevices(player, list, seen)
    pcall(function()
        local items = player:getInventory():getItems()
        for i = 0, items:size() - 1 do
            local it = items:get(i)
            if instanceof(it, "Radio") then
                local dd = it:getDeviceData()
                addCand(list, seen, dd)
                if dd then ownDevs[dd] = "inv" end
            end
        end
    end)
    pcall(function()
        local a, b = player:getPrimaryHandItem(), player:getSecondaryHandItem()
        if a and instanceof(a, "Radio") then local dd = a:getDeviceData(); addCand(list, seen, dd); if dd then ownDevs[dd] = "inv" end end
        if b and instanceof(b, "Radio") then local dd = b:getDeviceData(); addCand(list, seen, dd); if dd then ownDevs[dd] = "inv" end end
    end)
    pcall(function()
        local v = player:getVehicle()
        if v then
            local part = v:getPartById("Radio")
            if part then
                local dd = part:getDeviceData()
                addCand(list, seen, dd)
                if dd then ownDevs[dd] = "veh" end
            end
        end
    end)
end

local function scanRows(player)
    local cell = getCell()
    if not cell then return end
    if scan.row == 0 then
        scan.px, scan.py, scan.pz = math.floor(player:getX()), math.floor(player:getY()), math.floor(player:getZ())
        scan.pending = {}
    end
    for _ = 1, ROWS_PER_TICK do
        if scan.row > SCAN_RADIUS * 2 then break end
        local y = scan.py - SCAN_RADIUS + scan.row
        for x = scan.px - SCAN_RADIUS, scan.px + SCAN_RADIUS do
            local sq = cell:getGridSquare(x, y, scan.pz)
            if sq then
                local objs = sq:getObjects()
                for i = 0, objs:size() - 1 do
                    local o = objs:get(i)
                    if instanceof(o, "IsoWaveSignal") then
                        local dd = o:getDeviceData()
                        if dd then scan.pending[#scan.pending + 1] = dd end
                    end
                end
            end
        end
        scan.row = scan.row + 1
    end
    if scan.row > SCAN_RADIUS * 2 then
        worldFound = scan.pending
        scan.row = 0
        scan.valid = true
    end
end

-- Is a radio we have a record for still in the world? Placed radio: still on its square. When its area was unloaded and
-- loaded again the game has made a new DeviceData for it; returned second, so that the record can move over.
local function stillThere(dd, rec)
    if rec.car then
        local ok, item = pcall(function() return dd:getParent():getInventoryItem() end)
        return not (ok and item == nil)      -- stereo taken out
    end
    rec.unloaded = nil
    if not rec.x then return true end
    local sq = getCell():getGridSquare(math.floor(rec.x), math.floor(rec.y), rec.z)
    if not sq then rec.unloaded = true; return true end
    local objs, other = sq:getObjects(), nil
    for i = 0, objs:size() - 1 do
        local o = objs:get(i)
        if instanceof(o, "IsoWaveSignal") then
            local d = o:getDeviceData()
            if d == dd then return true end
            other = other or d
        end
    end
    return false, other
end

-- Radios already playing stay candidates when the scan no longer sees them (further than SCAN_RADIUS, another floor).
local function keepKnown(list, seen)
    local known = {}
    for dd, rec in pairs(records) do
        if rec.world and rec.seq then known[#known + 1] = dd end
    end
    for _, dd in ipairs(known) do
        local rec = records[dd]
        local ok, there, other = pcall(stillThere, dd, rec)
        if ok and there then
            addCand(list, seen, dd)
        elseif ok and other and not (records[other] and records[other].seq) then
            records[dd], records[other] = nil, rec
            addCand(list, seen, other)
        end
    end
end

local function rebuildCandidates(player, t)
    local list, seen = {}, {}
    inventoryDevices(player, list, seen)
    for _, dd in ipairs(worldFound) do addCand(list, seen, dd) end
    for dd, ts in pairs(recentText) do
        if t - ts < 10000 then addCand(list, seen, dd) end
    end
    keepKnown(list, seen)
    candidates = list
end

-- returns active, reason, emitter
local function evalDevice(dd)
    if not dd:getIsTurnedOn() then return false, "off" end
    if dd:getChannel() ~= freq() then return false, "channel" end
    local powered = true
    local ok, res = pcall(function() return dd:canBePoweredHere() or dd:getPower() > 0 end)
    if ok then powered = res end
    if not powered then return false, "nopower" end
    if dd:getDeviceVolume() <= 0 then return false, "mute" end
    local em = dd:getEmitter()
    if not em then return false, "noemitter" end
    return true, "ok", em
end

-- The square the device sits on: world object -> its square; vehicle -> vehicle square; held/inventory -> player square.
-- Kahlua resolves playSoundImpl(name, nil) to the (String, IsoGridSquare) overload and NPEs, so always pass a real square.
local function deviceSquare(dd)
    local sq = nil
    pcall(function()
        local parent = dd:getParent()
        if parent and parent.getSquare then sq = parent:getSquare() end
    end)
    if not sq then pcall(function() local v = dd:getVehicle(); if v then sq = v:getSquare() end end) end
    if not sq then pcall(function() sq = getPlayer():getSquare() end) end
    return sq
end

-- `sq`: the device's square; for the on-screen radio the player (a character's emitter takes an IsoObject, not a square).
local function playOn(em, name, sq)
    if not sq then log("no square for " .. name); return 0 end
    local ok, res = pcall(function() return em:playSoundImpl(name, sq) end)
    if ok and res and res ~= 0 then return res end
    log("FAILED playSoundImpl(" .. name .. ", square) ok=" .. tostring(ok) .. " res=" .. tostring(res))
    return 0
end

local function isPlaying(em, h)
    if not h or h == 0 then return false end
    local ok, r = pcall(function() return em:isPlaying(h) end)
    return ok and r
end

-- rec.emitter: the device's own emitter (placeholders). rec.out: the emitter our audio (rec.handle) plays on.
local function stopHandle(rec, key)
    local h = rec[key]
    local em = rec.emitter
    if key == "handle" then em = rec.out end
    if h and h ~= 0 and em then
        local ok, err = pcall(function() em:stopSound(h) end)
        dlog("stop " .. key .. " handle=" .. tostring(h) .. " ok=" .. tostring(ok) .. (ok and "" or (" err=" .. tostring(err))))
    end
    rec[key] = nil
end

-- take down our placeholders so the radio's own static/talk can play again
local function dropPlaceholders(rec)
    if rec.phStat or rec.phTalk then
        stopHandle(rec, "phStat"); stopHandle(rec, "phTalk")
    end
    rec.armed = false
    rec.lastArm = nil
end

local function stopAllOn(rec, why)
    if rec.handle or rec.phStat or rec.phTalk or rec.seq then dlog("deactivate device (" .. tostring(why) .. ")") end
    stopHandle(rec, "handle")
    dropPlaceholders(rec)
    rec.seq = nil
    rec.waiting = false
    rec.lineIdx = nil
    rec.clipId = nil
    rec.lines = nil
    rec.late = nil
    rec.carF = nil
    rec.carPoll = nil
    rec.carT = nil
    rec.zero = nil
    rec.wasPlaying = nil
    rec.out = nil
    rec.away = nil
end

-- the game has thrown the device's emitter away, and our placeholders with it
local function forgetEmitter(rec)
    rec.emitter, rec.phStat, rec.phTalk, rec.sigT, rec.lastArm = nil, nil, nil, nil, nil
    rec.armed = false
end

-- Where our audio plays. The game destroys a device's emitter, and every sound on it, once the player is 16 tiles away, and
-- Lua cannot restart a song in the middle. So placed radios and car stereos get an emitter of the world's for each sound.
-- The world updates it, and takes it back when the sound ends: a sound must be started on it at once, and it must not be
-- moved after the sound has ended. Handheld radios and the on-screen one are always at the player: their own emitter.
local function outputFor(dd, rec, em)
    if rec.world and rec.x then
        local ok, w = pcall(function() return getWorld():getFreeEmitter(rec.x, rec.y, rec.z) end)
        if ok and w then return w end
        log("no world emitter: " .. tostring(w))
    end
    return em
end

-- keep rec.x/y/z up to date (they stay as they were when the radio's area is unloaded)
local function locate(dd, rec)
    pcall(function()
        if rec.car then
            local v = dd:getParent():getVehicle()
            local x, y, z = v:getX(), v:getY(), math.floor(v:getZ())
            rec.x, rec.y, rec.z = x, y, z
        else
            local sq = dd:getParent():getSquare()
            local x, y, z = sq:getX() + 0.5, sq:getY() + 0.5, sq:getZ()
            rec.x, rec.y, rec.z = x, y, z
        end
    end)
end

-- 1 near the radio, fading to 0 where the game would cut it off
local function hearing(rec)
    if not rec.x then return 1 end
    local best = nil
    for i = 0, 3 do
        local pl = getSpecificPlayer(i)
        if pl then
            local dx, dy, dz = pl:getX() - rec.x, pl:getY() - rec.y, (pl:getZ() - rec.z) * 3
            local d = math.sqrt(dx * dx + dy * dy + dz * dz)
            if not best or d < best then best = d end
        end
    end
    if not best then return 1 end
    return math.max(0, math.min(1, (HEAR_MAX - best) / HEAR_FADE))
end

-- ---------------------------------------------------------------- placeholder suppression
-- DeviceData only starts RadioStatic/RadioTalk when emitter:isPlaying(name) is false. We keep a silent
-- instance of each name alive on the device's emitter so it never starts its own. See docs/static_suppression.md.
local rearmLogs = 0

local namesLogged = setmetatable({}, {__mode = "k"})
local function flag(dd, method)
    local ok, v = pcall(function() return dd[method](dd) end)
    if ok then return v and true or false end
    return "ERR"
end
local function placeholderNames(dd)
    local tv, veh, emrg = flag(dd, "getIsTelevision"), flag(dd, "isVehicleDevice"), flag(dd, "isEmergencyBroadcast")
    local stat = (tv == true) and "TelevisionTestBeep" or "RadioStatic"
    local talk = "RadioTalk"
    if veh == true then stat = "VehicleRadioStatic"; talk = "VehicleRadioProgram" end
    if emrg == true then talk = "BroadcastEmergency" end
    if not namesLogged[dd] then
        namesLogged[dd] = true
        dlog("device type: tv=" .. tostring(tv) .. " vehicle=" .. tostring(veh) .. " emergency=" .. tostring(emrg) ..
             " inventory=" .. tostring(flag(dd, "isInventoryDevice")) .. " -> placeholders " .. stat .. " + " .. talk)
    end
    return stat, talk
end

-- replace the real (or stale placeholder) instance with a silent one. Returns handle or 0.
local function occupy(rec, em, name, sq, t, zkey)
    pcall(function() em:stopSoundByName(name) end)
    local ok, h = pcall(function() return em:playSoundImpl(name, sq) end)
    if not ok then
        log("placeholder playSoundImpl(" .. name .. ") error: " .. tostring(h))
        h = 0
    end
    if h and h ~= 0 then
        pcall(function() em:setVolume(h, 0) end)
        return h
    end
    rec.zero = rec.zero or {}
    local z = rec.zero[zkey]
    if not z then
        log("placeholder " .. name .. " returned 0 (sound script missing?), retrying only every " .. RETRY_ZERO_MS .. " ms")
        z = {}
        rec.zero[zkey] = z
    end
    z.nextTry = t + RETRY_ZERO_MS
    return 0
end

local function keepPlaceholders(dd, rec, em, t, fresh)
    local need = {}
    local stat, talk = placeholderNames(dd)
    local items = {{"phStat", stat}, {"phTalk", talk}}
    for _, it in ipairs(items) do
        local key = it[1]
        local z = rec.zero and rec.zero[key]
        local blocked = z and z.nextTry and t < z.nextTry
        if not blocked and (fresh or not isPlaying(em, rec[key])) then need[#need + 1] = it end
    end
    if #need == 0 then return end
    if rec.lastArm and t - rec.lastArm < REARM_MS then return end
    rec.lastArm = t
    local sq = deviceSquare(dd)
    if not sq then return end
    for _, it in ipairs(need) do
        local key, name = it[1], it[2]
        rec[key] = occupy(rec, em, name, sq, t, key)
        if rearmLogs < MAX_REARM_LOGS then
            rearmLogs = rearmLogs + 1
            dlog("placeholder re-arm " .. name .. " handle=" .. tostring(rec[key]) .. (fresh and " (fresh)" or "") ..
                 (rearmLogs == MAX_REARM_LOGS and " [further re-arm logs suppressed]" or ""))
        end
    end
end

-- ---------------------------------------------------------------- subtitles
-- AddDeviceText resolves to the (String,int,int,int,...) overload: colours are 0..255. SayRadio takes 0..1 floats.
local subFailLogged = false
local listenFailLogged = false

-- Listening eases boredom, like any vanilla broadcast: each line goes through the game's own radio-effect code with
-- BOR-1 (ISRadioInteractions: players within 5 tiles of the radio, same floor, both inside or both outside; a handheld
-- radio counts for the player carrying it; the game's own cooldown and "Boredom" halo note apply).
local LISTEN_CODES = "BOR-1"
local function listenEffects(dd, text)
    if not C.easeBoredom() or not ISRadioInteractions then return end
    local inst = ISRadioInteractions:getInstance()
    if dd:isInventoryDevice() then
        local p = nil
        pcall(function() p = dd:getParent():getPlayer() end)
        p = p or getPlayer()
        if p and not p:isDead() then inst.checkPlayer(p, nil, LISTEN_CODES, -1, -1, -1, text) end
    else
        local sq = deviceSquare(dd)
        if sq then inst.OnDeviceText(nil, LISTEN_CODES, sq:getX(), sq:getY(), sq:getZ(), text) end
    end
end

local function showLine(dd, text)
    if dd == vdev then   -- the panel shows it; nothing over the player's head, no boredom effect
        virtual.line = text
        return
    end
    local r, g, b = C.subtitleColor()
    local ok, err = pcall(function()
        local parent = dd:getParent()
        if dd:isInventoryDevice() then
            local p = nil
            pcall(function() p = parent:getPlayer() end)
            p = p or getPlayer()
            if p then p:SayRadio(text, r / 255, g / 255, b / 255, UIFont.Medium, dd:getDeviceVolumeRange(), dd:getChannel(), "radio") end
        else
            parent:AddDeviceText(text, r, g, b, nil, nil, -1)
        end
    end)
    if not ok and not subFailLogged then
        subFailLogged = true
        log("subtitle show failed: " .. tostring(err))
    end
    local ok2, err2 = pcall(listenEffects, dd, text)
    if not ok2 and not listenFailLogged then
        listenFailLogged = true
        log("listening effect failed: " .. tostring(err2))
    end
    dlog("subtitle (" .. (dd:isInventoryDevice() and "SayRadio" or "AddDeviceText") .. " ok=" .. tostring(ok) .. "): " .. text)
end

-- Lines are song-relative (or clip-relative for DJ). Position = segment offset + time since OUR audio started.
local function tickSubtitles(dd, rec, t)
    if not rec.handle or rec.handle == 0 or not rec.lines or not rec.audioStart then return end
    local lines = rec.lines
    local pos = rec.segOff + (t - rec.audioStart)
    local idx = rec.lineIdx or 1
    local due = nil
    while lines[idx] and pos >= lines[idx].ms do
        due = lines[idx]
        idx = idx + 1
    end
    rec.lineIdx = idx
    if due and not rec.away then showLine(dd, due.text) end
end

-- ---------------------------------------------------------------- per-device step
-- 0 (sealed) .. 1 (open): windshields 0.35 each, side windows 0.15 each. A window is open to the air when its part is
-- missing/uninstalled (getInventoryItem()==nil), broken (VehicleWindow.isDestroyed(): health 0, or part condition 0)
-- or an open openable window (VehicleWindow.isOpen()).
local function carOpenness(dd)
    local veh = dd:getParent():getVehicle()
    local score = 0
    for id, w in pairs(CAR_WINDOWS) do
        local part = veh:getPartById(id)
        if part then
            local open = (part:getInventoryItem() == nil) or part:getCondition() <= 0
            if not open then
                local win = part:getWindow()
                open = win and (win:isDestroyed() or win:isOpen()) and true or false
            end
            if open then score = score + w end
        end
    end
    return math.min(1.0, score)
end

local function pollCar(dd, rec, t)
    if rec.carPoll and t - rec.carPoll < CAR_POLL_MS then return end
    rec.carPoll = t
    local ok, score = pcall(carOpenness, dd)
    if not ok then score = 0 end
    if rec.score ~= score then dlog(string.format("car windows score=%.2f", score)) end
    rec.score = score
end

local function startUnitOn(dd, rec, em, t, joining)
    stopHandle(rec, "handle")
    local clip = cur.id and SRS_Catalog.clips[cur.id]
    local name, lines = soundFor(cur)
    rec.lines = lines
    rec.segOff = (clip and not cur.whole) and segOffset(clip, cur.seg) or 0
    rec.audioStart = t
    rec.late = joining and cur.whole and elapsed() > JOIN_TOL or nil
    local newClip = (rec.clipId ~= cur.id) or (cur.seg or 0) <= 1
    rec.clipId = cur.id
    if joining or newClip or not rec.lineIdx then
        -- skip lines whose time has already passed at join
        local idx = 1
        while lines and lines[idx] and lines[idx].ms < rec.segOff do idx = idx + 1 end
        rec.lineIdx = idx
    end
    if not name then log("no sound for unit id=" .. tostring(cur.id) .. " seg=" .. tostring(cur.seg)); return end
    -- vehicle stereos play the normal sound; the window score only sets the volume heard outside the car.
    if rec.car then pollCar(dd, rec, t) end
    rec.out = outputFor(dd, rec, em)
    if not rec.out then return end
    local at = rec.virtual and getPlayer() or nil
    if not at and rec.world and rec.x and not rec.car then   -- away: deviceSquare could fall back to the player's square
        at = getCell():getGridSquare(math.floor(rec.x), math.floor(rec.y), rec.z)
    end
    rec.handle = playOn(rec.out, name, at or deviceSquare(dd))
    rec.wasPlaying = nil
    if cur.whole then   -- True Music: debug log
        local known = nil
        pcall(function() known = GameSounds.isKnownSound(name) end)
        dlog("TM start " .. tostring(name) .. " handle=" .. tostring(rec.handle) .. " known=" .. tostring(known) ..
            " ms=" .. tostring(cur.ms) .. " elapsed=" .. tostring(elapsed()) .. (joining and " (join)" or "") ..
            " car=" .. tostring(rec.car) .. " devVol=" .. tostring(dd:getDeviceVolume()))
    end
    dlog("start " .. name .. " handle=" .. tostring(rec.handle) .. " seq=" .. tostring(cur.seq) ..
         (joining and " (join)" or ""))
end

-- true when a local player sits in the vehicle that owns this stereo
local function playerInVehicleOf(dd)
    local inside = false
    pcall(function()
        local veh = dd:getParent():getVehicle()
        for i = 0, 3 do
            local pl = getSpecificPlayer(i)
            if pl and veh and pl:getVehicle() == veh then inside = true; return end
        end
    end)
    return inside
end

-- Lua cannot start a song in the middle. A radio tuned in mid-way through a whole-file song plays it from the top until the
-- station moves on, unless little of the slot is left, or another radio already plays it (two copies out of step sound awful).
-- Segmented songs (ours) never do this: they wait for the next segment.
local function canJoinSong(rec)
    if not cur.whole or cur.kind ~= "song" or (cur.ms or 0) - elapsed() < LATE_SONG_MIN_MS then return false end
    for _, other in pairs(records) do
        -- the on-screen radio does not count: it is muted while a real radio is audible
        -- nor does one we walked away from: it is silent
        if other ~= rec and not rec.virtual and not other.virtual and not other.away and other.seq == cur.seq and other.handle and other.handle ~= 0 then return false end
    end
    return true
end

-- "[Last Hope Radio: 1759 songs]", plus the True Music songs and the mix (ours/theirs, e.g. 70/30%) when any are installed
local function statusText()
    local own = tostring(cur.ownN)
    if not cur.tmN then
        local pct = cur.tmPct or 0
        -- warn only about a mix someone picked from the menu; the sandbox default (30%) must not nag players without True Music
        if pct > 0 and cur.tmChosen then return getText("UI_LastHopeRadio_StatusNoTM", own, tostring(100 - pct), tostring(pct)) end
        return getText("UI_LastHopeRadio_Status", own)
    end
    if (cur.tmPct or 0) <= 0 then return getText("UI_LastHopeRadio_StatusTMOff", own, tostring(cur.tmN)) end
    return getText("UI_LastHopeRadio_StatusTM", own, tostring(cur.tmN), tostring(100 - cur.tmPct), tostring(cur.tmPct))
end

-- `em` nil: we are out of the radio's range (see outOfRange); it follows the station silently, so that it is still in the
-- same place in the song when we come back.
local function stepDevice(dd, em)
    local rec = records[dd]
    if not rec then
        rec = {virtual = (dd == vdev), car = (flag(dd, "isVehicleDevice") == true)}
        rec.world = not rec.virtual and (rec.car or flag(dd, "isInventoryDevice") == false)
        records[dd] = rec
    end
    if rec.emitter and rec.emitter ~= em then
        if rec.world then forgetEmitter(rec) else stopAllOn(rec, "emitter changed") end
    end
    rec.emitter = em
    if em then rec.away = nil end
    if rec.world then locate(dd, rec) end
    rec.activeTick = true
    if not cur then return end
    local t = C.now()
    local silent = (cur.kind == "silence") or unplayable(cur)
    if cur.whole and rec.tmLoggedSeq ~= cur.seq then
        rec.tmLoggedSeq = cur.seq
        dlog("TM unit seq=" .. tostring(cur.seq) .. " id=" .. tostring(cur.id) .. " unplayable=" .. tostring(unplayable(cur)) ..
            " recSeq=" .. tostring(rec.seq) .. " waiting=" .. tostring(rec.waiting) .. " elapsed=" .. tostring(elapsed()))
    end
    local needPlay, joining = false, false

    if rec.seq == nil then
        -- device just became active
        rec.seq = cur.seq
        if silent then
            rec.waiting = false
        elseif elapsed() > JOIN_TOL then
            rec.waiting = true   -- late join: vanilla static plays until the next segment/unit boundary
            dlog("late join " .. tostring(elapsed()) .. " ms into seq " .. cur.seq .. ": waiting for the next boundary")
        else
            rec.waiting = false; needPlay = true; joining = true
        end
    elseif rec.seq ~= cur.seq then
        rec.seq = cur.seq
        if silent then
            rec.waiting = false
        elseif rec.waiting and elapsed() > JOIN_TOL then
            -- the boundary message itself arrived late; wait for the following one
            dlog("boundary seen too late (" .. tostring(elapsed()) .. " ms), still waiting")
        else
            needPlay = true
            joining = rec.waiting
            rec.waiting = false
        end
    end

    if rec.waiting and not silent and canJoinSong(rec) then
        rec.waiting = false; needPlay = true; joining = true
    end

    if silent or rec.waiting then
        -- let the real static play: no placeholders, nothing of ours
        stopHandle(rec, "handle")
        -- we kept DeviceData.signalCounter at 300 while playing; until it runs out (~4 s) vanilla would start its
        -- garbled RadioTalk the moment our talk placeholder goes. Keep that one a little longer, drop the static one now.
        if rec.sigT and t - rec.sigT < SIGNAL_HOLD_MS and rec.phTalk then
            stopHandle(rec, "phStat")
            rec.armed = false
            rec.lastArm = nil
        else
            dropPlaceholders(rec)
            rec.sigT = nil
        end
        rec.lines = nil
        rec.late = nil
        rec.clipId = nil
        return
    end

    local fresh = not rec.armed
    rec.armed = em ~= nil
    if not rec.virtual and em then pcall(keepPlaceholders, dd, rec, em, t, fresh) end
    if needPlay then startUnitOn(dd, rec, em, t, joining) end
    -- once per session, the first time the station is heard (and again after the mix changes): the song count and the mix
    if cur.ownN and not statusShown and not rec.away and rec.handle and rec.handle ~= 0 then
        statusShown = true
        showLine(dd, statusText())
    end

    if rec.handle and rec.handle ~= 0 then
        local playing = isPlaying(rec.out, rec.handle) and true or false
        if playing ~= rec.wasPlaying and cur.whole then
            dlog("TM handle " .. tostring(rec.handle) .. " playing=" .. tostring(playing) .. " at elapsed=" .. tostring(elapsed()))
        end
        if playing ~= rec.wasPlaying then
            dlog("handle " .. tostring(rec.handle) .. " playing=" .. tostring(playing) .. " at elapsed=" .. tostring(elapsed()))
            rec.wasPlaying = playing
        end
        local vol = dd:getDeviceVolume()
        if cur.whole then
            vol = vol * C.trueMusicGain()    -- True Music is mastered much louder than our clips
            if rec.late then vol = vol * math.max(0, math.min(1, ((cur.ms or 0) - elapsed()) / LATE_FADE_MS)) end
        end
        if rec.car then
            -- quieter when nobody is inside the car; ramp ~0.3 s so getting in/out does not click
            pollCar(dd, rec, t)
            local outside = CAR_OUTSIDE_VOL + (1.0 - CAR_OUTSIDE_VOL) * (rec.score or 0)  -- open windows: louder outside
            local target = playerInVehicleOf(dd) and 1.0 or outside
            local f = rec.carF or target
            local dt = rec.carT and (t - rec.carT) or 0
            rec.carT = t
            if dt < 0 or dt > 1000 then dt = 0 end
            local step = (1.0 - CAR_OUTSIDE_VOL) * dt / CAR_RAMP_MS  -- full-range rate; fine for any smaller change
            if f < target then f = math.min(target, f + step) else f = math.max(target, f - step) end
            rec.carF = f
            vol = vol * f
        end
        if rec.away then
            vol = 0
        elseif rec.world then
            vol = vol * hearing(rec)
        end
        pcall(function()
            rec.out:setVolume(rec.handle, vol)
            if rec.car and playing and rec.x and rec.out ~= em then rec.out:setPos(rec.x, rec.y, rec.z) end   -- the car moves
        end)
        -- keep vanilla's signal timer topped up so it never emits its own <bzzt>/<wzzt> text while our unit plays.
        -- DeviceData.doReceiveSignal(int) is public; the talk placeholder above absorbs the RadioTalk it enables.
        if em then
            pcall(function() dd:doReceiveSignal(-1) end)
            rec.sigT = t
        end
    end
    pcall(tickSubtitles, dd, rec, t)
end


-- ---------------------------------------------------------------- game music duck
-- Lowers the game's own soundtrack while our station is audible to the local player.
-- Method: SoundManager.setMusicVolume(float) sets only the FMOD VCA "vca:/Settings_Music" (+ a field). It does NOT
-- touch Core options (Core.setOptionMusicVolume is what saves them), so nothing is persisted. The game itself
-- reapplies the saved option at startup/main menu (GameWindow, MainScreenState). Base level = the user's current
-- option (Core.getOptionMusicVolume() / 10), read live, so we never need to remember a stale value.
local DUCK_LEVEL = 0.10
local DUCK_DOWN_MS = 2000
local DUCK_UP_MS = 3000
local DUCK_RANGE = 12
local duck = {f = 1.0, applied = false, last = 0, on = false, audible = false}

local function musicBase()
    local v = getCore():getOptionMusicVolume()
    return (v or 10) / 10
end

local function duckRestore(why)
    local was = duck.applied
    duck.f = 1.0
    duck.audible = false
    if was then
        pcall(function() getSoundManager():setMusicVolume(musicBase()) end)
        duck.applied = false
    end
    if duck.on then
        duck.on = false
        dlog("duck off (" .. tostring(why) .. ") method=SoundManager.setMusicVolume")
    end
end
P.duckRestore = duckRestore

local function duckEnabled()
    return C.sv().DuckGameMusic ~= false
end

-- called for a device that stepDevice just ran on (it is on, tuned to us, powered, has an emitter)
local function markAudible(p, dd)
    if duck.audible or not cur or cur.kind == "silence" then return end
    local rec = records[dd]
    if not rec or rec.waiting or not rec.handle or rec.handle == 0 or rec.wasPlaying == false then return end
    local own = ownDevs[dd]
    if own == "inv" then duck.audible = true; return end
    if own == "veh" and p:getVehicle() then duck.audible = true; return end
    local sq = deviceSquare(dd)
    if not sq then return end
    local dx, dy = sq:getX() + 0.5 - p:getX(), sq:getY() + 0.5 - p:getY()
    local d = math.sqrt(dx * dx + dy * dy)
    local range = dd:getDeviceVolumeRange() or DUCK_RANGE
    if d <= DUCK_RANGE and d <= range then duck.audible = true end
end

local function duckStep(p, t)
    if not duckEnabled() or p:isDead() then
        if duck.applied then duckRestore("disabled or dead") end
        return
    end
    local dt = t - duck.last
    duck.last = t
    if dt < 0 or dt > 1000 then dt = 0 end
    local span = 1.0 - DUCK_LEVEL
    if duck.audible then
        if not duck.on then
            duck.on = true
            dlog("duck on method=SoundManager.setMusicVolume (VCA vca:/Settings_Music, not persisted) base=" .. tostring(musicBase()))
        end
        duck.f = math.max(DUCK_LEVEL, duck.f - span * dt / DUCK_DOWN_MS)
    else
        if duck.f >= 1.0 then
            if duck.applied then duckRestore("not audible") end
            return
        end
        duck.f = math.min(1.0, duck.f + span * dt / DUCK_UP_MS)
        if duck.f >= 1.0 then duckRestore("not audible"); return end
    end
    duck.applied = true
    getSoundManager():setMusicVolume(musicBase() * duck.f)
end

-- after the real radios: duck.audible then says whether one of them is heard
local function stepVirtual(p)
    if not virtual.on or C.onScreen() == 1 or p:isDead() then
        virtual.muted, virtual.line = false, nil
        return                                   -- its record is stopped by onTick ("gone")
    end
    virtual.muted = duck.audible
    if cur and virtual.lineSeq ~= cur.id then virtual.lineSeq = cur.id; virtual.line = nil end
    stepDevice(vdev, p:getEmitter())
    local rec = records[vdev]
    if not virtual.muted and virtual.vol > 0 and cur and cur.kind ~= "silence" and rec and rec.handle and rec.handle ~= 0
        and rec.wasPlaying ~= false then duck.audible = true end
end

-- ---------------------------------------------------------------- for the panel (SRS_RadioPanel)
-- what the on-screen radio is doing: "off", "nostation", "silence" (dead air), "elsewhere" (muted because a real radio
-- plays), "tuning" (waiting for the next segment) or "playing"
function P.virtualState()
    if not virtual.on then return "off" end
    if not cur then return "nostation" end
    if cur.kind == "silence" or unplayable(cur) then return "silence" end
    if virtual.muted then return "elsewhere" end
    local rec = records[vdev]
    if not rec or rec.waiting or not rec.handle or rec.handle == 0 then return "tuning" end
    return "playing"
end

-- title and artist of what is on the air; for talk and jingles nil
function P.nowPlaying()
    if not cur or cur.kind ~= "song" then return nil end
    if cur.whole then return cur.title, nil end
    local clip = SRS_Catalog.clips[cur.id]
    local tags = clip and clip.tags
    if tags then return tags.title, tags.artist_name end
end

Events.OnPlayerDeath.Add(function() pcall(duckRestore, "player death") end)
Events.OnMainMenuEnter.Add(function() pcall(duckRestore, "main menu") end)
Events.OnDisconnect.Add(function() pcall(duckRestore, "disconnect") end)

-- ---------------------------------------------------------------- tick
local synced = false
local lastSync = 0

local function requestSync(p, t)
    lastSync = t
    if isClient() then
        local ok = pcall(sendClientCommand, p, C.MODULE, "sync", {})
        dlog("sync sent ok=" .. tostring(ok))
    elseif SRS_Station and SRS_Station.snapshot then
        local snap = SRS_Station.snapshot()
        if snap then P.onNow(snap) end
    end
end

-- A radio that was following the station and now has no emitter: we are more than 16 tiles away (or its area is unloaded,
-- where power cannot be checked). True for AWAY_MS from then on.
local function outOfRange(rec, why, t)
    if not rec or not rec.world or not rec.seq then return false end
    if why ~= "noemitter" and not (why == "nopower" and rec.unloaded) then return false end
    if not rec.away then rec.away = t; dlog("out of range: keeping our place for " .. AWAY_MS .. " ms") end
    return t - rec.away < AWAY_MS
end

local function onTick()
    local p = getPlayer()
    if not p then return end
    local t = C.now()
    if not FREQ then FREQ = C.frequency() end
    -- ask for the current unit until we have one; ask again if the station seems to have gone quiet
    if (not cur or elapsed() > (cur.ms or 0) + 2500) and t - lastSync > SYNC_RETRY_MS then requestSync(p, t) end

    pcall(scanRows, p)
    if t - lastRebuild >= 500 then
        lastRebuild = t
        pcall(rebuildCandidates, p, t)
    end

    for _, rec in pairs(records) do rec.activeTick = false end
    duck.audible = false
    for _, dd in ipairs(candidates) do
        pcall(function()
            local active, why, em = evalDevice(dd)
            if active then
                stepDevice(dd, em)
                markAudible(p, dd)
            else
                local rec = records[dd]
                if outOfRange(rec, why, t) then
                    stepDevice(dd, nil)
                elseif rec and (rec.handle or rec.phStat or rec.phTalk or rec.seq) then stopAllOn(rec, why) end
            end
        end)
    end
    local okV, errV = pcall(stepVirtual, p)
    if not okV and not virtual.errLogged then virtual.errLogged = true; log("on-screen radio error: " .. tostring(errV)) end
    for dd, rec in pairs(records) do
        if not rec.activeTick and (rec.handle or rec.phStat or rec.phTalk or rec.seq) then stopAllOn(rec, "gone") end
    end
end
Events.OnTick.Add(onTick)

-- True Music Radio sets the game's music volume itself on every tick. Registering the duck on OnGameStart puts it after
-- TMR's tick, so ours holds. Harmless without TMR. (Registered once, however often a game is started.)
local duckRegistered = false
local function duckTick()
    local p = getPlayer()
    if not p then return end
    local ok, err = pcall(duckStep, p, C.now())
    if not ok then
        duckRestore("error")
        if not duck.errLogged then duck.errLogged = true; log("duck error, music restored: " .. tostring(err)) end
    end
end
Events.OnGameStart.Add(function()
    if duckRegistered then return end
    duckRegistered = true
    Events.OnTick.Add(duckTick)
end)

Events.OnServerCommand.Add(function(module, command, args)
    if module == C.MODULE and command == "now" then P.onNow(args) end
end)

-- a device that shows one of our lines (or any line on our frequency) is a candidate even if the scan missed it
Events.OnDeviceText.Add(function(guid, codes, x, y, z, line, device)
    pcall(function()
        if device then
            local dd = device:getDeviceData()
            if dd and dd:getChannel() == freq() then recentText[dd] = C.now() end
        end
    end)
end)

-- ---------------------------------------------------------------- debug console API + hotkeys (Debug sandbox only)
function P.skip()
    if isClient() then
        sendClientCommand(getPlayer(), C.MODULE, "skip", {})
    elseif SRS_Station then
        SRS_Station.skip()
    end
end

function P.status()
    log("status: debug=" .. tostring(C.debug()) .. " freq=" .. tostring(freq()))
    if cur then
        log("current seq=" .. tostring(cur.seq) .. " kind=" .. cur.kind .. " id=" .. tostring(cur.id) ..
            " seg=" .. cur.seg .. " elapsed=" .. tostring(elapsed()) .. "/" .. tostring(cur.ms))
    else
        log("no station state yet")
    end
    log("songs: " .. tostring(cur and cur.ownN) .. " own; True Music: " .. (cur and cur.tmN and (cur.tmN .. " songs, share " .. tostring(cur.tmPct) .. "%") or "none found"))
    log("candidates=" .. #candidates .. " worldFound=" .. #worldFound)
    for _, dd in ipairs(candidates) do
        pcall(function()
            local active, why = evalDevice(dd)
            local rec = records[dd]
            log("  device on=" .. tostring(dd:getIsTurnedOn()) .. " ch=" .. tostring(dd:getChannel()) ..
                " vol=" .. tostring(dd:getDeviceVolume()) .. " active=" .. tostring(active) .. "(" .. why .. ")" ..
                " handle=" .. tostring(rec and rec.handle) .. " waiting=" .. tostring(rec and rec.waiting) ..
                " seq=" .. tostring(rec and rec.seq))
        end)
    end
end

local function note(text)
    log(text)
    local p = getPlayer()
    if p then pcall(function() p:Say(text) end) end
end

-- Shift+F7 status, Shift+F9 skip to the next unit. Ignored unless LastHopeRadio.Debug is on.
Events.OnKeyPressed.Add(function(key)
    if not C.debug() then return end
    local shift = isKeyDown(Keyboard.KEY_LSHIFT) or isKeyDown(Keyboard.KEY_RSHIFT)
    if not shift then return end
    if key == Keyboard.KEY_F7 then
        P.status()
        note("SR: " .. (cur and (cur.kind .. " " .. tostring(cur.id)) or "no station") .. " devices=" .. #candidates)
    elseif key == Keyboard.KEY_F9 then
        P.skip()
        note("SR: skip")
    end
end)

dlog("client loaded")
