-- Last Hope Radio: builds the scheduler's ctx from the game and detects one-shot events.
-- API (docs/scheduler_design.md):
--   SRS_Context.poll(md)   -- cheap; call every few real seconds. Updates transition memory + queues events in md.
--   SRS_Context.build(md)  -- returns ctx and drains the queued events. md = global ModData "LastHopeRadio".
-- Every getter is wrapped in pcall; on failure a neutral default is used. Verified getters (see docs/m2_test.md):
--   GameTime.getTimeOfDay() F (hour 0..24), getWorldAgeHours() D, getNightsSurvived() I, getHelicopterDay1() I
--   ClimateManager (getClimateManager()): getRainIntensity/getFogIntensity/getSnowIntensity/getTemperature F,
--     getIsThunderStorming() Z, isRaining() Z, isSnowing() Z, getSeasonName() String (vanilla: == "Winter")
--   IsoWorld.isHydroPowerOn() Z (getWorld())
--   SandboxOptions.getTimeSinceApo() I; SandboxVars.WaterShutModifier (days; vanilla ISButtonPrompt uses the same formula for elec)

require "LastHopeRadio/SRS_Config"

SRS_Context = SRS_Context or {}
local X = SRS_Context

-- thresholds (degrees C from ClimateManager.getTemperature)
local HOT_C, COLD_C = 30, 2
local RAIN_MIN, FOG_MIN, SNOW_MIN = 0.1, 0.25, 0.05
local DAY_EVENTS = {3, 7, 30, 100}

local function try(f, default)
    local ok, v = pcall(f)
    if ok and v ~= nil then return v end
    return default
end

function X.hour()
    return try(function() return getGameTime():getTimeOfDay() end, 12)
end

-- days since the game began. GameTime.getDaysSurvived() uses only *local* players (0 on a dedicated server),
-- so use world age; it starts at 0 on a new game (vanilla ISButtonPrompt uses worldAgeHours/24 the same way).
function X.day()
    return math.floor(try(function() return getGameTime():getWorldAgeHours() / 24 end, 0))
end

-- Story calendar day: days since July 9, 1993 (the default start; Hal's last full day), so July 9 = 0 and
-- July 10 = 1 (Milo's day 1). A custom earlier start gives negative days (Hal, generic). "Months since the
-- apocalypse" adds 30 days per month. Falls back to the world day (a default start) if the date is unavailable.
local function civil(y, m, d)          -- days since 1970-01-01, proleptic Gregorian, m = 1..12
    if m <= 2 then y = y - 1 end
    local era = math.floor(y / 400)
    local yoe = y - era * 400
    local mp = (m + 9) % 12
    local doy = math.floor((153 * mp + 2) / 5) + d - 1
    local doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468
end
local JULY9 = civil(1993, 7, 9)

function X.cal()
    return try(function()
        local gt = getGameTime()
        local c = civil(gt:getYear(), gt:getMonth() + 1, gt:getDay() + 1) - JULY9    -- getMonth/getDay are 0-based
        local apo = try(function() return getSandboxOptions():getTimeSinceApo() end, 1)
        return c + math.max(0, (apo or 1) - 1) * 30
    end, X.day())
end

function X.season()
    local s = string.lower(try(function() return getClimateManager():getSeasonName() end, "summer"))
    if s == "autumn" then return "fall" end
    if s == "spring" or s == "summer" or s == "fall" or s == "winter" then return s end
    return "summer"
end

function X.weather()
    local w = {}
    local cm = try(function() return getClimateManager() end, nil)
    if not cm then w.clear = true; return w end
    local rain = try(function() return cm:getRainIntensity() end, 0)
    local storm = try(function() return cm:getIsThunderStorming() end, false)
    local fog = try(function() return cm:getFogIntensity() end, 0)
    local snow = try(function() return cm:getSnowIntensity() end, 0)
    local temp = try(function() return cm:getTemperature() end, 15)
    local any = false
    if storm then w.storm = true; w.rain = true; any = true
    elseif rain >= RAIN_MIN then w.rain = true; any = true end
    if fog >= FOG_MIN then w.fog = true; any = true end
    if snow >= SNOW_MIN then w.snow = true; any = true end
    if temp >= HOT_C then w.hot = true; any = true end
    if temp <= COLD_C then w.cold = true; any = true end
    if not any then w.clear = true end
    return w
end

function X.power()
    local on = try(function() return getWorld():isHydroPowerOn() end, nil)
    if on == nil then
        -- fallback: vanilla formula from ISButtonPrompt
        on = try(function()
            local m = SandboxVars.ElecShutModifier
            return m > -1 and getGameTime():getWorldAgeHours() / 24 + (getSandboxOptions():getTimeSinceApo() - 1) * 30 < m
        end, true)
    end
    return on and "on" or "off"
end

function X.water()
    local on = try(function()
        local m = SandboxVars.WaterShutModifier
        if m == nil then return true end
        return m > -1 and getGameTime():getWorldAgeHours() / 24 + (getSandboxOptions():getTimeSinceApo() - 1) * 30 < m
    end, true)
    return on and "on" or "off"
end

-- The real-life holiday on this computer's own calendar (local time; in multiplayer the server's), or nil.
-- The game date plays no part. To test: SRS_Context.testHoliday = "christmas" in the debug console.
function X.holiday()
    if X.testHoliday then return X.testHoliday end
    local md = try(function()
        local c = Calendar.getInstance()                       -- as in vanilla ISRunningDebugUI
        return (c:get(Calendar.MONTH) + 1) * 100 + c:get(Calendar.DAY_OF_MONTH)      -- MONTH is 0-based
    end, nil) or try(function() return tonumber(os.date("%m")) * 100 + tonumber(os.date("%d")) end, 0)
    if md == 1225 then return "christmas" end
    return nil
end

-- md.ctx = {power=, water=, storm=, snowSeen=bool, started=bool}; md.fired = {name=true}; md.pending = {names}
local function ensure(md)
    md.ctx = md.ctx or {}
    md.fired = md.fired or {}
    md.pending = md.pending or {}
end

local function fire(md, name)
    if md.fired[name] then return end
    md.fired[name] = true
    md.pending[#md.pending + 1] = name
    SRS_Config.dlog("event " .. name)
end

function X.poll(md)
    ensure(md)
    local s = md.ctx
    local power, water = X.power(), X.water()
    local w = X.weather()
    local day = X.cal() - 1      -- milestone days follow Milo's count (July 10 = day 1)
    if s.started then
        if s.power == "on" and power == "off" then fire(md, "power_off") end
        if s.water == "on" and water == "off" then fire(md, "water_off") end
        if s.storm and not w.storm then fire(md, "storm_over") end
    end
    if w.snow and not md.fired.first_snow and s.started then fire(md, "first_snow") end
    for _, d in ipairs(DAY_EVENTS) do
        if day + 1 >= d then      -- game day = world day + 1 (the first day is day 1)
            local name = "day" .. d
            -- a save loaded far past the milestone should not announce it
            if not md.fired[name] then
                if day + 1 - d <= 1 then fire(md, name) else md.fired[name] = true end
            end
        end
    end
    local nights = try(function() return getGameTime():getNightsSurvived() end, -1)
    local heli = try(function() return getGameTime():getHelicopterDay1() end, -2)
    if s.started and nights >= 0 and nights == heli then fire(md, "helicopter") end
    s.power, s.water, s.storm = power, water, w.storm and true or false
    s.started = true
end

function X.build(md)
    ensure(md)
    X.poll(md)
    local events = md.pending
    md.pending = {}
    return {
        hour = X.hour(),
        day = X.day(),
        cal = X.cal(),
        weather = X.weather(),
        season = X.season(),
        power = X.power(),
        water = X.water(),
        events = events,
        holiday = X.holiday(),
        talk = SRS_Config.talk(),
        sleepMode = SRS_Config.sleepMode(),
    }
end
