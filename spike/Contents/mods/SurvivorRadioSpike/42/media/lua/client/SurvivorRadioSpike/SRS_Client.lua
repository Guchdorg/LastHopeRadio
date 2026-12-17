-- SurvivorRadioSpike client: plays the station on any device tuned to 100.4.
require "SurvivorRadioSpike/SRS_Catalog"

SRS = SRS or {}
SRS.debug = true
SRS.fmt = "s16oggq5"
SRS.subtitles = true         -- Shift+F11 toggles timed subtitle lines

local MODULE = "SurvivorRadioSpike"
local FREQ = 100400
local SCAN_RADIUS = 12
local ROWS_PER_TICK = 5
local REARM_MS = 500        -- min gap between placeholder re-arms per device
local RETRY_ZERO_MS = 5000   -- retry gap for a placeholder name whose playSoundImpl returned 0
local MAX_REARM_LOGS = 20
local SUB_R, SUB_G, SUB_B = 0.85, 0.95, 1.0   -- light blue-white (0..1 floats) for SayRadio
-- Kahlua resolves AddDeviceText to the (String,int,int,int,...) overload, which divides by 255:
-- 0..1 floats became near-black. Pass 0..255 values to AddDeviceText.
local DEV_R, DEV_G, DEV_B = 217, 242, 255

local function log(msg) print("[SRS] " .. tostring(msg)) end
local function dlog(msg) if SRS.debug then print("[SRS] " .. tostring(msg)) end end

local function nowMs()
    if getTimestampMs then return getTimestampMs() end
    return 0
end

-- ---------------------------------------------------------------- station state
local cur = nil   -- {seq, id, item, elapsed0, recvMs, fmt}

function SRS.onNow(args)
    if not args then return end
    cur = {seq = args.seq, id = args.id, item = args.item,
           elapsed0 = args.elapsedMs or 0, recvMs = nowMs(), fmt = SRS.fmt}
    dlog("now seq=" .. tostring(cur.seq) .. " id=" .. tostring(cur.id) .. " elapsed=" .. tostring(cur.elapsed0) .. " fmt=" .. cur.fmt)
end

local function elapsed()
    if not cur then return 0 end
    return cur.elapsed0 + (nowMs() - cur.recvMs)
end

-- Hotkey order and speech-bubble labels. s16* are baked 16-sine "B" versions of the songs only.
local FORMATS = {"s16oggq5", "ogg", "mp3", "mp3lo", "s16mp3", "s16mp3lo", "s16ogg"}
local FORMAT_LABELS = {
    ogg = "Vorbis q0 22k (normal)", mp3 = "MP3 16k (normal)", mp3lo = "MP3 8k (normal)",
    s16mp3 = "16-sine MP3 16k", s16mp3lo = "16-sine MP3 8k", s16ogg = "16-sine Vorbis q0", s16oggq5 = "16-sine OGG high quality",
}

-- Song-only formats fall back (per SRS_Catalog.fallback) for clips that are not songs (DJ, bed).
local function soundName(id, fmt)
    local clip = SRS_Catalog.clips[id]
    local fb = SRS_Catalog.fallback[fmt]
    if fb and not (clip and SRS_Catalog.songKinds[clip.kind]) then fmt = fb end
    return "SRS_" .. id .. "_" .. fmt
end

-- ---------------------------------------------------------------- devices
local records = setmetatable({}, {__mode = "k"})   -- deviceData -> {handle,id,seq,emitter,bed,...}
local recentText = setmetatable({}, {__mode = "k"}) -- deviceData -> last ms on our freq
local candidates = {}
local worldFound = {}
local scan = {row = 0, pending = {}, px = 0, py = 0, pz = 0, valid = false}
local lastRebuild = 0

local function addCand(list, seen, dd)
    if dd and not seen[dd] then seen[dd] = true; list[#list + 1] = dd end
end

local function inventoryDevices(player, list, seen)
    pcall(function()
        local items = player:getInventory():getItems()
        for i = 0, items:size() - 1 do
            local it = items:get(i)
            if instanceof(it, "Radio") then addCand(list, seen, it:getDeviceData()) end
        end
    end)
    pcall(function()
        local a, b = player:getPrimaryHandItem(), player:getSecondaryHandItem()
        if a and instanceof(a, "Radio") then addCand(list, seen, a:getDeviceData()) end
        if b and instanceof(b, "Radio") then addCand(list, seen, b:getDeviceData()) end
    end)
    pcall(function()
        local v = player:getVehicle()
        if v then
            local part = v:getPartById("Radio")
            if part then addCand(list, seen, part:getDeviceData()) end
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

local function rebuildCandidates(player, t)
    local list, seen = {}, {}
    inventoryDevices(player, list, seen)
    for _, dd in ipairs(worldFound) do addCand(list, seen, dd) end
    for dd, ts in pairs(recentText) do
        if t - ts < 10000 then addCand(list, seen, dd) end
    end
    candidates = list
end

-- returns active, reason, emitter
local function evalDevice(dd)
    if not dd:getIsTurnedOn() then return false, "off" end
    if dd:getChannel() ~= FREQ then return false, "channel" end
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

local function playOn(em, name, sq)
    if not sq then log("no square for " .. name); return 0 end
    local ok, res = pcall(function() return em:playSoundImpl(name, sq) end)
    if ok and res and res ~= 0 then
        SRS.playMode = "impl(square)"; return res
    end
    log("FAILED playSoundImpl(" .. name .. ", square) ok=" .. tostring(ok) .. " res=" .. tostring(res))
    return 0
end

local function isPlaying(em, h)
    if not h or h == 0 then return false end
    local ok, r = pcall(function() return em:isPlaying(h) end)
    return ok and r
end

local function stopHandle(rec, key)
    local h = rec[key]
    if h and h ~= 0 and rec.emitter then
        local ok, err = pcall(function() rec.emitter:stopSound(h) end)
        dlog("stop " .. key .. " handle=" .. tostring(h) .. " ok=" .. tostring(ok) .. (ok and "" or (" err=" .. tostring(err))))
    end
    rec[key] = nil
end

local function stopAllOn(rec, why)
    if rec.handle or rec.bed or rec.tuned then dlog("deactivate device (" .. tostring(why) .. ")") end
    stopHandle(rec, "handle"); stopHandle(rec, "bed")
    stopHandle(rec, "phStat"); stopHandle(rec, "phTalk")
    rec.seq = nil; rec.id = nil
    rec.tuned = false
    rec.lineIdx = nil
    rec.zero = nil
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
        log("device type: tv=" .. tostring(tv) .. " vehicle=" .. tostring(veh) .. " emergency=" .. tostring(emrg) ..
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
        local key, name = it[1], it[2]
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
            log("placeholder re-arm " .. name .. " handle=" .. tostring(rec[key]) .. (fresh and " (fresh)" or "") ..
                (rearmLogs == MAX_REARM_LOGS and " [further re-arm logs suppressed]" or ""))
        end
    end
end

-- ---------------------------------------------------------------- subtitles
local subLogs, subFailLogged = 0, false

local function showLine(dd, text)
    local ok, err = pcall(function()
        local parent = dd:getParent()
        if dd:isInventoryDevice() then
            local p = nil
            pcall(function() p = parent:getPlayer() end)
            p = p or getPlayer()
            if p then p:SayRadio(text, SUB_R, SUB_G, SUB_B, UIFont.Medium, dd:getDeviceVolumeRange(), dd:getChannel(), "radio") end
        else
            parent:AddDeviceText(text, DEV_R, DEV_G, DEV_B, nil, nil, -1)
        end
    end)
    if not ok and not subFailLogged then
        subFailLogged = true
        log("subtitle show failed: " .. tostring(err))
    end
    if subLogs < 10 then
        subLogs = subLogs + 1
        log("subtitle (" .. (dd:isInventoryDevice() and "SayRadio" or "AddDeviceText") .. " rgb=" ..
            SUB_R .. "," .. SUB_G .. "," .. SUB_B .. " ok=" .. tostring(ok) .. "): " .. text)
    end
end

local function tickSubtitles(dd, rec, t)
    if not SRS.subtitles or not rec.id or not rec.unitStart then return end
    local clip = SRS_Catalog.clips[rec.id]
    local lines = clip and clip.lines
    if not lines then return end
    local el = t - rec.unitStart
    local idx = rec.lineIdx or 1
    local due = nil
    while lines[idx] and el >= lines[idx].ms do
        due = lines[idx]
        idx = idx + 1
    end
    rec.lineIdx = idx
    if due then showLine(dd, due.text) end
end

local function stepDevice(dd, em)
    local rec = records[dd]
    if not rec then rec = {}; records[dd] = rec end
    if rec.emitter and rec.emitter ~= em then
        stopAllOn(rec, "emitter changed")
    end
    rec.emitter = em
    rec.activeTick = true
    local t = nowMs()
    local fresh = not rec.tuned
    rec.tuned = true
    pcall(keepPlaceholders, dd, rec, em, t, fresh)
    if not cur then return end

    local vol = dd:getDeviceVolume()
    if rec.seq ~= cur.seq then
        stopHandle(rec, "handle")
        rec.seq = cur.seq
        rec.id = cur.id
        rec.unitStart = t
        rec.lineIdx = 1
        -- spike v3: no static bed. A late joiner just starts the clip from the top (unsynced) so we can listen.
        stopHandle(rec, "bed")
        local fmt = cur.fmt
        local name = soundName(cur.id, fmt)
        rec.handle = playOn(em, name, deviceSquare(dd))
        rec.fmt = fmt
        rec.wasPlaying = nil
        log("start " .. name .. " handle=" .. tostring(rec.handle) .. " seq=" .. tostring(cur.seq) ..
            (elapsed() >= 1500 and (" (late join, " .. tostring(elapsed()) .. " ms in, playing from top)") or ""))
    end
    -- stutter diagnostics: log every change in our handle's playing state
    if rec.handle and rec.handle ~= 0 then
        local playing = isPlaying(em, rec.handle) and true or false
        if playing ~= rec.wasPlaying then
            log("handle " .. tostring(rec.handle) .. " playing=" .. tostring(playing) .. " at elapsed=" .. tostring(elapsed()))
            rec.wasPlaying = playing
        end
    end
    if rec.handle then pcall(function() em:setVolume(rec.handle, vol) end) end
    if rec.bed then pcall(function() em:setVolume(rec.bed, vol) end) end
    pcall(tickSubtitles, dd, rec, t)
end

-- ---------------------------------------------------------------- stress test
local stress = nil

local function stressTick(t)
    if not stress then return end
    local p = getPlayer()
    if stress.live and t - stress.liveT >= 1000 then
        pcall(function() stress.live.em:stopSound(stress.live.h) end)
        pcall(function() stress.live.em:stopAll() end)
        log("stress stopped " .. stress.live.name)
        stress.live = nil
    end
    if t - stress.lastStart >= 2000 then
        if stress.i >= #SRS_Catalog.stress then
            log("stress done (" .. stress.i .. " clips)")
            stress = nil
            return
        end
        local id = SRS_Catalog.stress[stress.i + 1]
        local name = soundName(id, "ogg")
        local ok, err = pcall(function()
            local em = getWorld():getFreeEmitter(p:getX(), p:getY(), p:getZ())
            local h = em:playSoundImpl(name, p:getSquare())
            pcall(function() em:setVolume(h, 0.01) end)
            stress.live = {em = em, h = h, name = name}
            log("stress " .. (stress.i + 1) .. "/" .. #SRS_Catalog.stress .. " " .. name .. " handle=" .. tostring(h))
        end)
        if not ok then log("stress error: " .. tostring(err)) end
        stress.i = stress.i + 1
        stress.lastStart = t
        stress.liveT = t
    end
end

-- ---------------------------------------------------------------- tick
local synced = false
local lastSync = 0
local tickCount = 0

local lastTickT = nil
local function onTick()
    local t = nowMs()
    if lastTickT and t - lastTickT > 150 then log("frame gap " .. tostring(t - lastTickT) .. " ms") end
    lastTickT = t
    local p = getPlayer()
    if not p then return end
    if not synced and t - lastSync > 3000 then
        lastSync = t
        if isClient() then
            local ok, err = pcall(sendClientCommand, p, MODULE, "sync", {})
            log("sync sent ok=" .. tostring(ok))
        elseif SRS_Station then
            SRS.onNow(SRS_Station.snapshot())
        end
    end
    if cur then synced = true end

    pcall(scanRows, p)
    if t - lastRebuild >= 500 then
        lastRebuild = t
        pcall(rebuildCandidates, p, t)
    end

    for _, rec in pairs(records) do rec.activeTick = false end
    for _, dd in ipairs(candidates) do
        pcall(function()
            local active, why, em = evalDevice(dd)
            if active then
                stepDevice(dd, em)
            else
                local rec = records[dd]
                if rec and (rec.handle or rec.bed or rec.tuned) then stopAllOn(rec, why) end
            end
        end)
    end
    for dd, rec in pairs(records) do
        if not rec.activeTick and (rec.handle or rec.bed or rec.tuned) then stopAllOn(rec, "gone") end
    end
    pcall(stressTick, t)
end
Events.OnTick.Add(onTick)

Events.OnServerCommand.Add(function(module, command, args)
    if module == MODULE and command == "now" then SRS.onNow(args) end
end)

Events.OnDeviceText.Add(function(guid, codes, x, y, z, line, device)
    pcall(function()
        if device then
            local dd = device:getDeviceData()
            if dd and dd:getChannel() == FREQ then recentText[dd] = nowMs() end
        end
    end)
end)

-- ---------------------------------------------------------------- console API
function SRS.setFormat(f)
    if not FORMAT_LABELS[f] then log("format must be one of: " .. table.concat(FORMATS, "|")); return end
    SRS.fmt = f
    if cur then cur.fmt = f end   -- applies to the next item (current handles keep playing)
    log("format set to " .. f .. " (effective from the next item)")
end

function SRS.skip()
    if isClient() then
        sendClientCommand(getPlayer(), MODULE, "skip", {})
    elseif SRS_Station then
        SRS_Station.skip()
    end
end

function SRS.status()
    log("status: fmt=" .. SRS.fmt .. " playMode=" .. tostring(SRS.playMode) .. " debug=" .. tostring(SRS.debug))
    if cur then
        log("current seq=" .. tostring(cur.seq) .. " id=" .. tostring(cur.id) .. " elapsed=" .. tostring(elapsed()))
    else
        log("no station state yet")
    end
    log("candidates=" .. #candidates .. " worldFound=" .. #worldFound)
    for _, dd in ipairs(candidates) do
        pcall(function()
            local active, why = evalDevice(dd)
            local rec = records[dd]
            local playing = rec and rec.emitter and isPlaying(rec.emitter, rec.handle)
            log("  device on=" .. tostring(dd:getIsTurnedOn()) .. " ch=" .. tostring(dd:getChannel()) ..
                " vol=" .. tostring(dd:getDeviceVolume()) .. " headphones=" .. tostring(dd:getHeadphoneType()) ..
                " active=" .. tostring(active) .. "(" .. why .. ")" ..
                " handle=" .. tostring(rec and rec.handle) .. " bed=" .. tostring(rec and rec.bed) ..
                " id=" .. tostring(rec and rec.id) .. " playing=" .. tostring(playing))
        end)
    end
end

function SRS.stress()
    if stress then log("stress already running"); return end
    stress = {i = 0, lastStart = nowMs() - 2000}
    log("stress start: " .. #SRS_Catalog.stress .. " clips, one per 2s. Watch RSS.")
end

-- ---------------------------------------------------------------- hotkeys (no debug mode needed)
-- Shift+F7 status, Shift+F8 cycle format, Shift+F9 skip, Shift+F10 memory stress test
local function note(text)
    log(text)
    local p = getPlayer()
    if not p then return end
    pcall(function() p:Say(text) end)
end

Events.OnKeyPressed.Add(function(key)
    local shift = isKeyDown(Keyboard.KEY_LSHIFT) or isKeyDown(Keyboard.KEY_RSHIFT)
    if not shift then return end
    if key == Keyboard.KEY_F7 then
        SRS.status()
        note("SRS: " .. (cur and tostring(cur.id) or "no station") .. " fmt=" .. SRS.fmt .. " devices=" .. #candidates)
    elseif key == Keyboard.KEY_F8 then
        local nextFmt = FORMATS[1]
        for i, f in ipairs(FORMATS) do
            if f == SRS.fmt then nextFmt = FORMATS[i % #FORMATS + 1] end
        end
        SRS.setFormat(nextFmt)
        note("SRS format: " .. FORMAT_LABELS[nextFmt] .. " (from next clip)")
    elseif key == Keyboard.KEY_F9 then
        SRS.skip()
        note("SRS: skip")
    elseif key == Keyboard.KEY_F11 then
        SRS.subtitles = not SRS.subtitles
        note("SRS: subtitles = " .. tostring(SRS.subtitles))
    elseif key == Keyboard.KEY_F12 then
        -- icon diagnostics: numbered variants on the first device tuned to us, plus the player's own speech
        local sent = false
        for _, dd in ipairs(candidates) do
            if not sent and dd:getIsTurnedOn() and dd:getChannel() == FREQ then
                local parent = dd:getParent()
                local variants = {
                    "1 [img=music] music tag [img=music]",
                    "2 [img=media/ui/ArrowUp.png] arrow png",
                    "3 [img=Icon_music_notes] full icon name",
                    "4 [col=255,100,100]colored bbcode[/] test",
                }
                for _, v in ipairs(variants) do
                    local ok, err = pcall(function() parent:AddDeviceText(v, DEV_R, DEV_G, DEV_B, nil, nil, -1) end)
                    log("icon test AddDeviceText ok=" .. tostring(ok) .. " " .. (ok and "" or tostring(err)) .. " :: " .. v)
                end
                sent = true
            end
        end
        if not sent then log("icon test: no device tuned to 100.4 in range") end
        local p = getPlayer()
        if p then
            local ok, err = pcall(function() p:Say("5 [img=music] player say [img=music]") end)
            log("icon test Say ok=" .. tostring(ok) .. " " .. tostring(err))
        end
    elseif key == Keyboard.KEY_F10 then
        SRS.stress()
        note("SRS: stress test started (40 s)")
    end
end)

log("client loaded")
