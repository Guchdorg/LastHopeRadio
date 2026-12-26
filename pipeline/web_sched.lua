-- Web player bridge: runs the REAL in-game scheduler (SRS_Scheduler.lua) for the web player.
-- usage: luajit web_sched.lua <catalog.lua> <SRS_Scheduler.lua>
-- Protocol: one request per stdin line, written as a Lua table literal; one JSON object per stdout line.
--   { cmd = "reset", seed = N }            -> {"ok":true}
--   next may carry genres = {"new_wave",...}: only songs of these genres (and no intros of other songs); none = all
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

-- The catalog without the songs of other genres and their intros. The state is kept, so the story goes on.
local function narrowed(genres)
    if #genres == 0 then return SRS_Catalog, 1e9 end
    local want, clips, out, artists, n = {}, {}, {}, {}, 0
    for _, g in ipairs(genres) do want[g] = true end
    local function off(c) return c and c.kind == "song" and not want[c.tags.genre] end
    for id, c in pairs(SRS_Catalog.clips) do
        local about = c.tags and c.tags.for_song
        if not off(c) and not (about and off(SRS_Catalog.clips[about])) then clips[id] = c end
        if c.kind == "song" and not off(c) and not artists[c.tags.artist] then artists[c.tags.artist] = true; n = n + 1 end
    end
    for k, v in pairs(SRS_Catalog) do out[k] = v end
    out.clips = clips
    return out, math.floor(n / 3)
end

local S, state
local filter, artistGap = "", 1e9      -- artistGap: a small selection has too few artists for the usual gap between two songs of one
for line in io.lines() do
    local out
    local f = loadstring("return " .. line)
    local ok, req = pcall(f or error)
    if not ok or type(req) ~= "table" then
        out = { ok = false, error = "bad request" }
    elseif req.cmd == "reset" then
        state = { seed = tonumber(req.seed) or 1 }
        S, filter = SRS_Scheduler.new(SRS_Catalog, state), ""
        out = { ok = true }
    elseif req.cmd == "next" then
        if not S then
            state = { seed = 1 }
            S, filter = SRS_Scheduler.new(SRS_Catalog, state), ""
        end
        local genres = req.genres or {}
        local key = table.concat(genres, ",")
        if key ~= filter then
            local catalog
            catalog, artistGap = narrowed(genres)
            S, filter = SRS_Scheduler.new(catalog, state), key
        end
        if filter ~= "" then while #state.artistHist > artistGap do table.remove(state.artistHist, 1) end end
        -- With one genre the "no long runs of a genre" rule can only be broken by giving up the no-repeat window too.
        if #genres == 1 then state.genreHist = {} end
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
