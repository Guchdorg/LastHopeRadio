-- True Music mix tests for SRS_Scheduler. Run with luajit:
--   luajit tm_test.lua <catalog.lua> dump <scheduler.lua> [seed] [days]   print every unit (for before/after diffs)
--   luajit tm_test.lua <catalog.lua> test [seed] [days]                   check the True Music share (30 fake songs, share 30)
local catPath, mode = arg[1], arg[2]
local here = arg[0]:match("^(.*)/[^/]*$") or "."
dofile(catPath)

local MS_PER_GAME_HOUR = 3600000 / 24
local function ctxAt(t)
    local day = math.floor(t / 24)
    return { hour = t - day * 24, day = day, cal = day + 1, weather = (day % 5 == 3) and { rain = true } or {},
             season = "fall", power = "on", water = "on", events = {}, talk = 1.0, sleepMode = "automation" }
end

local function run(seed, days, opts)
    opts = opts or {}
    local state = opts.state or { seed = seed, story = "milo", arcStep = { hal1 = 10, hal2 = 4, milo0 = 3 } }
    local S = SRS_Scheduler.new(opts.catalog or SRS_Catalog, state)
    local t, endT, out = 7.0, 7.0 + days * 24, {}
    while t < endT do
        local u = S:next(ctxAt(t))
        out[#out + 1] = u
        t = t + u.ms / MS_PER_GAME_HOUR
    end
    return out, state, S
end

if mode == "dump" then
    dofile(arg[3])
    local seed, days = tonumber(arg[4] or 1), tonumber(arg[5] or 10)
    local out = run(seed, days, arg[6] == "hal" and { state = { seed = seed } } or nil)
    for _, u in ipairs(out) do print(u.kind, tostring(u.id), u.ms, tostring(u.padMs), u.reason) end
    return
end

dofile(here .. "/../../mod/Contents/mods/LastHopeRadio/42/media/lua/shared/LastHopeRadio/SRS_Scheduler.lua")
local seed, days = tonumber(arg[3] or 1), tonumber(arg[4] or 30)
local fails = 0
local function check(name, ok, text)
    print((ok and "PASS " or "FAIL ") .. name .. "  " .. text)
    if not ok then fails = fails + 1 end
end

-- 30 fake True Music songs by 6 artists: no tags but title/artist, lengths unknown until songMs is asked.
local function makeCatalog(nTM, share, lengths, artists)
    local clips = {}
    for id, c in pairs(SRS_Catalog.clips) do clips[id] = c end
    for i = 1, nTM do
        local id = "TM_Song" .. i
        clips[id] = { id = id, kind = "song", tags = { title = "Band " .. (i % artists) .. " - Song " .. i,
                      source = "truemusic", artist = "band " .. (i % artists) } }
    end
    local asked = {}
    return { clips = clips, genreShare = SRS_Catalog.genreShare, trueMusicShare = share,
             songMs = function(c)
                 asked[c.id] = true
                 if lengths[c.id] == false then return nil end
                 local ms = 150000 + (tonumber(c.id:match("%d+")) or 0) * 1000
                 c.ms = ms
                 return ms
             end }, asked
end

local cat = makeCatalog(30, 0.30, {}, 6)
local out, state = run(seed, days, { catalog = cat })
local songs, tm, immediate, introBad, prevSong, prevWasSong = 0, 0, 0, 0, nil, false
local tmIntro, tmWithIntro, genericIntro = 0, 0, 0
for i, u in ipairs(out) do
    if u.kind == "song" then
        songs = songs + 1
        local isTM = cat.clips[u.id].tags.source == "truemusic"
        if isTM then
            tm = tm + 1
            local p = out[i - 1]
            if p and p.kind == "dj" then
                tmWithIntro = tmWithIntro + 1
                if cat.clips[p.id].tags.for_song then introBad = introBad + 1 end
            end
        end
        if prevSong == u.id then immediate = immediate + 1 end
        prevSong = u.id
    end
end
local pct = 100 * tm / songs
check("TM share near 30%", math.abs(pct - 30) <= 4, string.format("%d of %d songs (%.1f%%)", tm, songs, pct))
check("TM songs never get a for_song intro", introBad == 0, tmWithIntro .. " TM songs preceded by a DJ clip, " .. introBad .. " for_song")
check("TM songs do get generic intros", tmWithIntro > 0, tmWithIntro .. " of " .. tm .. " TM songs introduced")
check("no immediate song repeats", immediate == 0, immediate .. " repeats")
-- no TM song repeats inside a window of half the pool
local lastAt, tight = {}, 0
local k = 0
for _, u in ipairs(out) do
    if u.kind == "song" and cat.clips[u.id].tags.source == "truemusic" then
        k = k + 1
        if lastAt[u.id] and k - lastAt[u.id] < 10 then tight = tight + 1 end
        lastAt[u.id] = k
    end
end
check("TM pool cycles before repeating (gap >= 10 TM plays)", tight == 0, tight .. " close repeats")
check("every TM unit has a length", (function() for _, u in ipairs(out) do if u.kind == "song" and (not u.ms or u.ms <= 0) then return false end end return true end)(), "ok")

-- a single-artist pack of 3 songs cannot repeat back to back
local c3 = makeCatalog(3, 1.0, {}, 1)
local o3 = run(seed, 3, { catalog = c3 })
local rep3, p3 = 0, nil
for _, u in ipairs(o3) do if u.kind == "song" then if u.id == p3 then rep3 = rep3 + 1 end p3 = u.id end end
check("single-artist 3-song pack, share 100: no immediate repeat", rep3 == 0, rep3 .. " repeats")

-- unreadable songs are dropped
local lens = { TM_Song1 = false, TM_Song2 = false }
local cd = makeCatalog(30, 1.0, lens, 6)
local od = run(seed, 2, { catalog = cd })
local bad = 0
for _, u in ipairs(od) do if u.id == "TM_Song1" or u.id == "TM_Song2" then bad = bad + 1 end end
check("songs without a length are dropped", bad == 0, bad .. " aired")

-- removed pack: reload the saved state with a catalog that has no TM songs
local st2 = {}
for kk, v in pairs(state) do st2[kk] = v end
local o4 = run(seed, 1, { catalog = SRS_Catalog, state = state })
local stale = 0
for _, id in ipairs(state.songHist) do if id:find("^TM_") then stale = stale + 1 end end
for id in pairs(state.playCount) do if id:find("^TM_") then stale = stale + 1 end end
check("removed pack: state loads, stale TM ids dropped", #o4 > 0 and stale == 0, #o4 .. " units, " .. stale .. " stale ids")

-- share 0 with TM songs present: identical to no TM songs
local c0 = makeCatalog(30, 0, {}, 6)
local a = run(seed, 5, { catalog = c0 })
local b = run(seed, 5, {})
local same = #a == #b
if same then for i = 1, #a do if a[i].id ~= b[i].id or a[i].ms ~= b[i].ms then same = false break end end end
check("share 0 == no True Music (same units)", same, #a .. " units")

print(fails == 0 and "ALL PASS" or ("FAILED: " .. fails))
os.exit(fails == 0 and 0 or 1)
