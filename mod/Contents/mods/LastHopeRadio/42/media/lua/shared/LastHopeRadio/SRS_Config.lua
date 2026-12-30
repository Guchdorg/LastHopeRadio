-- Last Hope Radio: shared config, sandbox readers, logging and the pause-aware clock.
-- Loaded on server, client and SP. Pure helpers; no side effects except registering the clock tick once.

SRS_Config = SRS_Config or {}
local C = SRS_Config

C.MODULE = "LastHopeRadio"          -- sendServerCommand / sendClientCommand module name, and global ModData key
C.UUID = "LAST-HOPE-RADIO-1004"
C.EMRG_UUID = "EMRG-711984"         -- vanilla Automated Emergency Broadcast channel (random freq in 88000..108000)
C.DEFAULT_FREQ = 100400
C.SEGMENT_JOIN_TOL_MS = 1500        -- a device activating this far into a unit waits for the next one
C.AWAY_MS = 120000                -- walk out of a radio's range and back within this: the song carries on, not from the top

local function sv()
    local s = SandboxVars and SandboxVars.LastHopeRadio
    if type(s) == "table" then return s end
    return {}
end
C.sv = sv

-- Choices made from a radio's right-click menu (server side; set by SRS_Station from the save's ModData):
-- C.overrides[name] = { v = value, sb = the sandbox value when it was chosen }. One wins over the sandbox option until the
-- sandbox option itself is changed.
C.overrides = C.overrides or {}
local function opt(name)
    local s = sv()[name]
    local o = C.overrides[name]
    if o and o.sb == s then return o.v end
    return s
end
C.opt = opt

function C.debug()
    return sv().Debug == true
end

-- [LHR] logging. dlog only when SandboxVars.LastHopeRadio.Debug; log (info/errors) always, but kept rare.
function C.log(msg) print("[LHR] " .. tostring(msg)) end
function C.dlog(msg) if sv().Debug == true then print("[LHR] " .. tostring(msg)) end end

-- Frequency: sandbox is a double in MHz (e.g. 100.4). Radio channels are integer kHz (100400).
function C.frequency()
    local f = tonumber(sv().Frequency)
    if not f or f < 80 or f > 120 then return C.DEFAULT_FREQ end
    return math.floor(f * 1000 + 0.5)
end

-- TalkAmount enum (1 Less, 2 Normal, 3 More) -> multiplier
function C.talk()
    local v = tonumber(opt("TalkAmount")) or 2
    if v == 1 then return 0.6 elseif v == 3 then return 1.5 end
    return 1.0
end

-- OvernightMode enum (1 Automation, 2 Dead air, 3 Mix) -> scheduler string
function C.sleepMode()
    local v = tonumber(opt("OvernightMode")) or 1
    if v == 2 then return "deadair" elseif v == 3 then return "mix" end
    return "automation"
end

-- TrueMusicShare (percent of song picks from the player's True Music packs; 0 = off) -> 0..1
function C.trueMusicShare()
    local v = tonumber(sv().TrueMusicShare)
    if not v then return 0.30 end
    return math.max(0, math.min(100, v)) / 100
end

-- TrueMusicVolume (percent): the gain on True Music songs, which are mastered louder than our clips -> 0.1..1
function C.trueMusicGain()
    local v = tonumber(sv().TrueMusicVolume)
    if not v then return 0.40 end
    return math.max(10, math.min(100, v)) / 100
end

-- EaseBoredom: listening lowers boredom like any vanilla broadcast (default on)
function C.easeBoredom()
    return sv().EaseBoredom ~= false
end

-- OnScreenRadio enum: the on-screen radio, which plays the station anywhere without a radio, battery or power.
-- 1 Off, 2 Players can turn it on by right-clicking a radio (default), 3 On from the start
function C.onScreen()
    local v = sv().OnScreenRadio
    if v == 1 or v == 3 then return v end
    return 2
end

-- SubtitleColor enum (1 White, 2 Amber) -> r,g,b 0..255 (AddDeviceText uses the int overload; SayRadio wants /255)
function C.subtitleColor()
    local v = tonumber(sv().SubtitleColor) or 1
    if v == 2 then return 255, 191, 64 end
    return 255, 255, 255
end

-- ---------------------------------------------------------------- pause-aware clock
-- C.now() = real milliseconds that elapsed while the game was NOT paused. Used by the station and the player so
-- that a paused SP game freezes both the song timeline and our subtitle/segment logic.
-- isGamePaused() is a Lua global (LuaManager$GlobalObject.isGamePaused -> GameTime.isGamePaused()):
--   dedicated server: true when no players and ServerOptions.pauseEmpty; MP client: GameClient.IsClientPaused();
--   SP: UIManager.getSpeedControls():getCurrentGameSpeed() == 0.
-- OnTick does not fire while paused, but Events.OnTickEvenPaused does, so the clock is advanced from that event.
local clock = 0
local lastReal = nil
local registered = false

local function realMs()
    if getTimestampMs then return getTimestampMs() end
    return 0
end

local function advance()
    local r = realMs()
    local dt = lastReal and (r - lastReal) or 0
    lastReal = r
    if dt < 0 then dt = 0 end
    local paused = false
    if isGamePaused then
        local ok, p = pcall(isGamePaused)
        paused = ok and p == true
    end
    if not paused then clock = clock + dt end
end

function C.now()
    if not registered then
        registered = true
        local ev = Events.OnTickEvenPaused or Events.OnTick
        ev.Add(advance)
    end
    return clock
end

function C.isPaused()
    if isGamePaused then
        local ok, p = pcall(isGamePaused)
        return ok and p == true
    end
    return false
end
