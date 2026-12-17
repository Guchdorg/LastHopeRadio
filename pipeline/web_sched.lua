-- Web player bridge: runs the REAL in-game scheduler (SRS_Scheduler.lua) for the web player.
-- usage: luajit web_sched.lua <catalog.lua> <SRS_Scheduler.lua>
-- Protocol: one request per stdin line, written as a Lua table literal; one JSON object per stdout line.
--   { cmd = "reset", seed = N }            -> {"ok":true}
--   { cmd = "next", ctx = { cal, hour, weather = {rain=true,...}, season, power, water, events = {...}, talk } }
--                                          -> {"ok":true,"id":..,"kind":..,"ms":..,"reason":..,"padMs":..,"mode":..,"story":..}
dofile(arg[1])
dofile(arg[2])

local function jstr(s)
    return '"' .. tostring(s):gsub('[%c"\\]', function(c)
        if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
        return string.format("\\u%04x", c:byte())
    end) .. '"'
end

local function json(t)
    local parts = {}
    for k, v in pairs(t) do
        local tv = type(v)
        local enc = (tv == "number" and tostring(v)) or (tv == "boolean" and tostring(v)) or
                    (tv == "string" and jstr(v)) or "null"
        parts[#parts + 1] = jstr(k) .. ":" .. enc
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

local S, state
for line in io.lines() do
    local out
    local f = loadstring("return " .. line)
    local ok, req = pcall(f or error)
    if not ok or type(req) ~= "table" then
        out = { ok = false, error = "bad request" }
    elseif req.cmd == "reset" then
        state = { seed = tonumber(req.seed) or 1 }
        S = SRS_Scheduler.new(SRS_Catalog, state)
        out = { ok = true }
    elseif req.cmd == "next" then
        if not S then
            state = { seed = 1 }
            S = SRS_Scheduler.new(SRS_Catalog, state)
        end
        local ok2, u = pcall(S.next, S, req.ctx or {})
        if ok2 and type(u) == "table" then
            out = { ok = true, id = u.id, kind = u.kind, ms = u.ms, reason = u.reason, padMs = u.padMs,
                    mode = state.mode, story = state.story }
        else
            out = { ok = false, error = tostring(u) }
        end
    else
        out = { ok = false, error = "unknown cmd" }
    end
    io.write(json(out), "\n")
    io.flush()
end
