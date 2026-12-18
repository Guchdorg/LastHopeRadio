-- Last Hope Radio station: runs in SP and on a dedicated server (never on an MP client).
-- Registers the 100.4 channel, drives the scheduler, and tells clients what is "on air".
-- Audio itself plays on the clients (Lua can't seek, so our songs air as consecutive ~30 s segments).
-- Optional True Music songs (SRS_Music) are mixed in as whole-file songs: one unit as long as the file.
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_Catalog"
require "LastHopeRadio/SRS_Scheduler"
require "LastHopeRadio/SRS_Context"
require "LastHopeRadio/SRS_Music"

if isClient() then return end

SRS_Station = SRS_Station or {}
local S = SRS_Station
local C = SRS_Config
local log, dlog = C.log, C.dlog

C.now()   -- starts the pause-aware clock

local FREQ = C.frequency()
local UUID, EMRG_UUID = C.UUID, C.EMRG_UUID

-- ---------------------------------------------------------------- 1. channel registration
-- Vanilla's emergency channel picks a random frequency in 88000..108000 and would sometimes land on ours.
-- Narrow its range to the larger side that excludes our frequency (100400 -> {88000, 100200}).
if DynamicRadio and DynamicRadio.channels then
    local found = false
    for _, c in ipairs(DynamicRadio.channels) do
        if c.uuid == EMRG_UUID and type(c.freq) == "table" then
            local lo, hi = c.freq[1], c.freq[2]
            if FREQ >= lo - 200 and FREQ <= hi + 200 then
                if FREQ - 200 - lo >= hi - (FREQ + 200) then c.freq = {lo, FREQ - 200}
                else c.freq = {FREQ + 200, hi} end
                log("narrowed emergency channel range to " .. c.freq[1] .. ".." .. c.freq[2])
            end
        end
        if c.uuid == UUID then found = true end
    end
    if not found then
        table.insert(DynamicRadio.channels, {
            name = "Last Hope Radio", freq = FREQ, category = "Radio",
            uuid = UUID, register = true,
        })
        log("registered channel at " .. FREQ .. " (sandbox " .. tostring(C.sv().Frequency) .. ")")
    end
else
    log("ERROR: DynamicRadio.channels not found")
end

if Events.OnLoadRadioScripts then
    Events.OnLoadRadioScripts.Add(function()
        local ok, err = pcall(function()
            local e, s = DynamicRadio.cache[EMRG_UUID], DynamicRadio.cache[UUID]
            dlog("emergency freq=" .. tostring(e and e:GetFrequency()) .. " station freq=" .. tostring(s and s:GetFrequency()))
            if e and s and e:GetFrequency() == s:GetFrequency() then
                log("WARNING: emergency channel collided with our frequency (old save?). Last Hope Radio will be dropped.")
            end
        end)
        if not ok then dlog("collision check error: " .. tostring(err)) end
    end)
end

-- ---------------------------------------------------------------- 2. state
S.seq = 0
S.ready = false
S.unit = nil        -- scheduler unit {id, kind, ms, reason}
S.clip = nil        -- catalog clip for song/dj
S.seg = 0           -- 1-based segment index (songs), 0 otherwise
S.segMs = 0         -- duration of the current segment/unit
S.startClock = 0    -- C.now() at which the current segment/unit started (carries overshoot, so no drift)
local lastPoll, lastCheck = 0, 0
local INIT_RETRY_MS = 10000
local nextInit = 0   -- after a failed init, wait before retrying so an error cannot flood the log every tick

-- The True Music share in force: the one picked from a radio's right-click menu (kept in the save), unless the sandbox
-- option has been changed since; then the sandbox option wins again.
local function sandboxPct() return math.floor(C.trueMusicShare() * 100 + 0.5) end
local function effectivePct()
    local md = S.md or {}
    S.tmChosen = (md.tmMix ~= nil and md.tmMixSandbox == sandboxPct()) or nil   -- picked from the menu, not the sandbox default
    if S.tmChosen then return md.tmMix end
    return sandboxPct()
end

-- What the station may air: SRS_Catalog as it is, or (with True Music songs installed) a catalog with those songs added.
-- They have no segments and no intros of their own, so the scheduler gives them the generic ones. With the share at 0
-- the scheduler never picks them (no random draw is made for them), so the mix can be changed while the game runs.
-- Also counts the songs for the status line the players see (S.ownN, S.tmN, S.tmPct).
local function stationCatalog()
    local own = 0
    for _, c in pairs(SRS_Catalog.clips) do if c.kind == "song" then own = own + 1 end end
    S.ownN = own
    local clips = {}
    for id, c in pairs(SRS_Catalog.clips) do clips[id] = c end
    local n = SRS_Music.addSongs(clips)
    S.tmPct = effectivePct()          -- the chosen mix, kept even without True Music (then only our songs play)
    if n == 0 then return SRS_Catalog end
    S.tmN = n
    local cat = setmetatable({ clips = clips, trueMusicShare = S.tmPct / 100, songMs = SRS_Music.lengthMs }, {__index = SRS_Catalog})
    log("True Music: " .. n .. " songs, share " .. S.tmPct .. "%")
    return cat
end

local function init()
    local ok, err = pcall(function()
        S.md = ModData.getOrCreate(C.MODULE)       -- persisted with the save
        S.md.sched = S.md.sched or {}
        S.md.opts = S.md.opts or {}
        C.overrides = S.md.opts                    -- talk amount / overnight chosen from the radio menu
        S.catalog = stationCatalog()
        S.sched = SRS_Scheduler.new(S.catalog, S.md.sched)
    end)
    if not ok then log("ERROR init: " .. tostring(err)); return false end
    S.ready = true
    log("station ready, frequency " .. FREQ)
    return true
end

function S.snapshot()
    if S.seq == 0 then return nil end
    local freq = FREQ
    pcall(function()   -- an old save may carry a different frequency than the sandbox (DynamicRadio persists it)
        local ch = DynamicRadio.cache[UUID]
        if ch then freq = ch:GetFrequency() end
    end)
    local whole = S.unit.kind == "song" and S.clip and not S.clip.segments
    return {seq = S.seq, id = S.unit.id, kind = S.unit.kind, seg = S.seg, ms = S.segMs, freq = freq,
            whole = whole or nil, title = whole and S.clip.tags and S.clip.tags.title or nil,
            ownN = S.ownN, tmN = S.tmN, tmPct = S.tmPct, tmChosen = S.tmChosen,
            talk = tonumber(C.opt("TalkAmount")) or 2, night = tonumber(C.opt("OvernightMode")) or 1,
            elapsedMs = math.max(0, C.now() - S.startClock)}
end

local function broadcast(args)
    if isServer() then
        local ok, err = pcall(sendServerCommand, C.MODULE, "now", args)
        if not ok then log("sendServerCommand error: " .. tostring(err)) end
    elseif SRS_Player and SRS_Player.onNow then
        SRS_Player.onNow(args)    -- SP: same VM, call the client handler directly
    end
end

-- ---------------------------------------------------------------- 3. unit selection
local function silence(ms, why)
    return {id = nil, kind = "silence", ms = ms or 60000, reason = why or "silence"}
end

local function pickNext()
    local ok, unit = pcall(function() return S.sched:next(SRS_Context.build(S.md)) end)
    if not ok then
        log("ERROR scheduler: " .. tostring(unit))
        return silence(10000, "scheduler error")
    end
    if type(unit) ~= "table" then return silence(10000, "no unit") end
    if unit.kind == "silence" then
        unit.ms = unit.ms or 60000
        return unit
    end
    local clip = unit.id and S.catalog.clips[unit.id]
    if not clip or clip.kind ~= unit.kind then
        log("ERROR unknown clip " .. tostring(unit.id))
        return silence(10000, "unknown clip")
    end
    return unit
end

local function beginUnit()
    S.unit = pickNext()
    S.clip = S.unit.id and S.catalog.clips[S.unit.id] or nil
    S.seg = 0
    if S.unit.kind == "song" then
        S.seg = 1
        S.segMs = S.clip.segments and S.clip.segments[1].ms or S.unit.ms   -- True Music: the whole file
    elseif S.unit.kind == "dj" or S.unit.kind == "jingle" then
        S.segMs = S.clip.ms + (S.unit.padMs or 0)   -- padMs: short pause before the next DJ clip
    else
        S.segMs = S.unit.ms
    end
end

local function announce()
    S.seq = S.seq + 1
    if S.unit.kind == "song" and S.clip and not S.clip.segments then
        dlog("TM air seq=" .. S.seq .. " id=" .. tostring(S.unit.id) .. " ms=" .. tostring(S.segMs) .. " file=" .. tostring(S.clip.file))
    end
    local a = S.snapshot()
    dlog("seq=" .. S.seq .. " kind=" .. tostring(S.unit.kind) .. " id=" .. tostring(S.unit.id) ..
         " seg=" .. S.seg .. (S.clip and S.clip.segments and ("/" .. #S.clip.segments) or "") ..
         " ms=" .. S.segMs .. " reason=" .. tostring(S.unit.reason))
    broadcast(a)
end

local function advance(t)
    -- carry the overshoot so segment boundaries do not drift; if we fell far behind (hitch) restart from now
    S.startClock = S.startClock + S.segMs
    if t - S.startClock > 2000 then S.startClock = t end
    if S.unit.kind == "song" and S.clip.segments and S.seg < #S.clip.segments then
        S.seg = S.seg + 1
        S.segMs = S.clip.segments[S.seg].ms
    else
        beginUnit()
    end
    announce()
end

-- Set the True Music share (percent) from a radio's right-click menu. Kept in the save; tells every player.
function S.setMix(pct)
    pct = math.floor(tonumber(pct) or -1)
    if not S.ready or pct < 0 or pct > 100 then return end
    S.md.tmMix, S.md.tmMixSandbox = pct, sandboxPct()
    S.tmPct, S.tmChosen = pct, true
    if S.tmN then S.catalog.trueMusicShare = pct / 100 end   -- without True Music songs: kept for when they are found
    log("True Music share set to " .. pct .. "% from the radio menu")
    if S.seq > 0 then broadcast(S.snapshot()) end
end

-- Set an enum option from a radio's right-click menu (TalkAmount or OvernightMode, 1..3). Kept in the save; tells every
-- player. The scheduler reads it from the next thing it plans.
local MENU_OPTS = { TalkAmount = 3, OvernightMode = 3 }
function S.setOption(name, v)
    v = math.floor(tonumber(v) or 0)
    if not S.ready or not MENU_OPTS[name] or v < 1 or v > MENU_OPTS[name] then return end
    S.md.opts[name] = { v = v, sb = C.sv()[name] }
    C.overrides = S.md.opts
    log(name .. " set to " .. v .. " from the radio menu")
    if S.seq > 0 then broadcast(S.snapshot()) end
end

-- What the info window shows: song counts per mod, the mix and the DJ options.
function S.info()
    local mods = {}
    for name, n in pairs((S.tmN and SRS_Music.perMod) or {}) do mods[#mods + 1] = { name = name, n = n } end
    table.sort(mods, function(a, b) if a.n ~= b.n then return a.n > b.n end return a.name < b.name end)
    return { freq = C.frequency(), ownN = S.ownN, tmN = S.tmN, tmPct = S.tmPct, tmChosen = S.tmChosen, mods = mods,
             talk = tonumber(C.opt("TalkAmount")) or 2, night = tonumber(C.opt("OvernightMode")) or 1 }
end

-- Skip to the next scheduler unit (radio menu "Next", debug Shift+F9). The current segment/unit is treated as ending
-- now: advance() starts the next one at startClock + segMs, so without this the next unit would be timed from where
-- the skipped one would have ended (dead air for the rest of a skipped song).
function S.skip()
    if S.seq == 0 then return end
    if S.unit.kind == "song" and S.clip.segments then S.seg = #S.clip.segments end
    S.startClock = C.now() - S.segMs
    advance(C.now())
end

local function onTick()
    local t = C.now()
    if not S.ready then
        if not (getGameTime and getGameTime() and getClimateManager and getClimateManager()) then return end
        if t < nextInit then return end
        if not init() then nextInit = t + INIT_RETRY_MS; return end
    end
    if t - lastPoll >= 5000 then
        lastPoll = t
        pcall(SRS_Context.poll, S.md)
    end
    if t - lastCheck < 50 then return end
    lastCheck = t
    if S.seq == 0 then
        beginUnit()
        S.startClock = t
        announce()
    elseif t - S.startClock >= S.segMs then
        advance(t)
    end
end
Events.OnTick.Add(onTick)

Events.OnClientCommand.Add(function(module, command, player, args)
    if module ~= C.MODULE then return end
    if command == "sync" then
        local snap = S.snapshot()
        dlog("sync requested")
        if not snap then return end
        if isServer() then
            pcall(sendServerCommand, player, C.MODULE, "now", snap)
        elseif SRS_Player and SRS_Player.onNow then
            SRS_Player.onNow(snap)
        end
    elseif command == "info" then                 -- anyone may look
        if S.ready then pcall(sendServerCommand, player, C.MODULE, "info", S.info()) end
    elseif command == "setMix" or command == "setOption" or command == "next" then
        -- radio menu: in multiplayer only players allowed to change sandbox options
        local ok, yes = true, true
        if isServer() then ok, yes = pcall(function() return player:getRole():hasCapability(Capability.SandboxOptions) end) end
        if not (ok and yes == true) then
            log(command .. " refused for " .. tostring(player and player:getUsername()))
        elseif command == "setMix" then
            S.setMix(args and args.pct)
        elseif command == "setOption" then
            S.setOption(args and args.name, args and args.v)
        else
            log("next: skipped " .. tostring(S.unit and S.unit.id) .. " from the radio menu")
            S.skip()
        end
    elseif command == "skip" and C.debug() then
        S.skip()
    end
end)

log("station loaded (isServer=" .. tostring(isServer()) .. ")")
