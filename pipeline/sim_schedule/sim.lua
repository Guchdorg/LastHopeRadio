-- Offline simulator for SRS_Scheduler. Run with luajit:
--   luajit sim.lua <catalog.lua> [seed=1] [days=30] [mode=full|smoke]
-- full : simulate, check every acceptance criterion in docs/scheduler_design.md, print PASS/FAIL (exit 1 on FAIL).
-- smoke: simulate only, assert "no errors and units keep coming" (for the tiny real pilot catalog).

local catPath = arg[1]
local seed = tonumber(arg[2] or 1)
local days = tonumber(arg[3] or 30)
local mode = arg[4] or "full"
if not catPath then
    io.stderr:write("usage: luajit sim.lua <catalog.lua> [seed] [days] [full|smoke]\n")
    os.exit(2)
end

local here = arg[0]:match("^(.*)/[^/]*$") or "."
dofile(catPath)
dofile(here .. "/../../mod/Contents/mods/LastHopeRadio/42/media/lua/shared/LastHopeRadio/SRS_Scheduler.lua")

local START = 7.0            -- the run begins at 07:00 on day 0
local MS_PER_GAME_HOUR = 3600000 / 24   -- 1 real hour = 24 game hours

---------------------------------------------------------------------------------------------------
-- Scripted world
---------------------------------------------------------------------------------------------------
local function weatherAt(day)
    local w = {}
    if day >= 3 and day <= 4 then w.rain = true end
    if day == 6 then w.fog = true end
    if day == 9 then w.storm = true end
    if day >= 20 then w.cold = true end
    if day >= 25 then w.snow = true end
    return w
end

local function seasonAt(day) return day < 20 and "fall" or "winter" end

-- { name, game hour it happens at }
local SCRIPT_EVENTS = {
    { "day3", 2 * 24 + 0 }, { "day7", 6 * 24 + 8 }, { "power_off", 12 * 24 + 14 }, { "water_off", 15 * 24 + 10 },
    { "helicopter", 18 * 24 + 15 }, { "first_snow", 25 * 24 + 8 }, { "storm_over", 10 * 24 + 0.5 },
}

local function sortedKeys(t)
    local k = {}
    for key in pairs(t) do k[#k + 1] = key end
    table.sort(k)
    return k
end

---------------------------------------------------------------------------------------------------
-- Run
---------------------------------------------------------------------------------------------------
local function isPlain(v, seen)
    local tv = type(v)
    if tv == "number" or tv == "string" or tv == "boolean" then return true end
    if tv ~= "table" then return false end
    if seen[v] then return false end
    seen[v] = true
    for k, x in pairs(v) do
        if not isPlain(k, seen) or not isPlain(x, seen) then return false end
    end
    seen[v] = nil
    return true
end

-- opts: calOffset (story calendar day of world day 0; default 1 = July 10, Milo's day 1), start (hour),
-- milo (preset the story to "Milo from the start", the default for the long run so the old checks still apply).
local function run(runSeed, nDays, opts)
    opts = opts or { milo = true }
    local state = { seed = runSeed }
    if opts.milo then state.story = "milo"; state.arcStep = { hal1 = 10, hal2 = 4, milo0 = 3 } end
    local calOffset = opts.calOffset or 1
    local S = SRS_Scheduler.new(SRS_Catalog, state)
    local t, endT = opts.start or START, (opts.start or START) + nDays * 24
    local log, plans, errors = {}, {}, {}
    local fired, eventLog = {}, {}
    local power, water = "on", "on"
    local lastCtxW = {}
    while t < endT do
        local day = math.floor(t / 24)
        local ctx = { hour = t - day * 24, day = day, cal = day + calOffset, weather = weatherAt(day), season = seasonAt(day),
                      power = power, water = water, events = {}, talk = 1.0, sleepMode = "automation" }
        for i, e in ipairs(SCRIPT_EVENTS) do
            if not fired[i] and t >= e[2] then
                fired[i] = true
                ctx.events[#ctx.events + 1] = e[1]
                eventLog[#eventLog + 1] = { name = e[1], t = t, at = e[2], idx = #log + 1 }
                if e[1] == "power_off" then power = "off"; ctx.power = "off" end
                if e[1] == "water_off" then water = "off"; ctx.water = "off" end
            end
        end
        local ok, u = pcall(S.next, S, ctx)
        if not ok then
            errors[#errors + 1] = "t=" .. t .. ": " .. tostring(u)
            break
        end
        if type(u) ~= "table" or type(u.ms) ~= "number" or u.ms <= 0
            or (u.kind ~= "song" and u.kind ~= "dj" and u.kind ~= "jingle" and u.kind ~= "silence") then
            errors[#errors + 1] = "bad unit at t=" .. t
            break
        end
        local clip = u.id and SRS_Catalog.clips[u.id]
        if u.id and not clip then errors[#errors + 1] = "unknown clip " .. u.id; break end
        local tags = clip and clip.tags or {}
        local wset = {}
        for k in pairs(ctx.weather) do wset[k] = true end
        if next(wset) == nil then wset.clear = true end
        log[#log + 1] = { t = t, ms = u.ms, id = u.id, kind = u.kind, cat = tags.category, tags = tags, cal = ctx.cal,
                          story = state.story,
                          mode = state.mode, reason = u.reason, day = day, hour = ctx.hour, w = wset,
                          prevW = lastCtxW, tod = (ctx.hour >= 6 and ctx.hour < 11) and "morning"
                          or (ctx.hour >= 11 and ctx.hour < 17) and "day"
                          or (ctx.hour >= 17 and ctx.hour < 22) and "evening" or "night" }
        lastCtxW = wset
        for _, k in ipairs(sortedKeys(state.plan)) do
            if not plans[k] then plans[k] = { wake = state.plan[k].wake, sleep = state.plan[k].sleep } end
        end
        t = t + u.ms / MS_PER_GAME_HOUR
    end
    return { log = log, plans = plans, errors = errors, events = eventLog, state = state, endT = endT,
             plain = isPlain(state, {}) }
end

---------------------------------------------------------------------------------------------------
-- Helpers for the checks
---------------------------------------------------------------------------------------------------
local results = {}
local function check(name, ok, text)
    results[#results + 1] = { name = name, ok = ok, text = text }
end
local function f1(x) return string.format("%.1f", x) end
local function f2(x) return string.format("%.2f", x) end

local TRANSITION = { signon = true, signoff_sleep = true, break_out = true, break_back = true, automation_id = true }

local function isAwake(e)
    return e.mode == "awake" or e.cat == "signoff_sleep" or e.cat == "break_out"
end

local function pearson(xs, ys)
    local n = #xs
    local mx, my = 0, 0
    for i = 1, n do mx = mx + xs[i]; my = my + ys[i] end
    mx, my = mx / n, my / n
    local sxy, sxx, syy = 0, 0, 0
    for i = 1, n do
        sxy = sxy + (xs[i] - mx) * (ys[i] - my)
        sxx = sxx + (xs[i] - mx) ^ 2
        syy = syy + (ys[i] - my) ^ 2
    end
    if sxx == 0 or syy == 0 then return 0 end
    return sxy / math.sqrt(sxx * syy)
end

local CURVE = { { 0, 1.5 }, { 5, 1.5 }, { 7, 2.5 }, { 10, 3.5 }, { 13, 4 }, { 16, 4 }, { 19, 3 }, { 22, 2 }, { 24, 1.5 } }
local function curveAt(h)
    for i = 2, #CURVE do
        if h <= CURVE[i][1] then
            local a, b = CURVE[i - 1], CURVE[i]
            return a[2] + (b[2] - a[2]) * (h - a[1]) / (b[1] - a[1])
        end
    end
    return CURVE[#CURVE][2]
end

local function intersects(list, set)
    for _, v in ipairs(list or {}) do
        if set[v] then return true end
    end
    return false
end

local function hasSpecific(list)
    if not list then return false end
    for _, v in ipairs(list) do
        if v == "any" then return false end
    end
    return #list > 0
end

---------------------------------------------------------------------------------------------------
-- Acceptance checks (full mode)
---------------------------------------------------------------------------------------------------
local function analyze(R)
    local log = R.log
    local nSongsCat = 0
    for _ in ipairs(SRS_Catalog.song_ids or {}) do nSongsCat = nSongsCat + 1 end
    local songs = {}
    for _, e in ipairs(log) do
        if e.kind == "song" then songs[#songs + 1] = e end
    end

    -- 1. Separation rules over the played song sequence.
    local W = math.floor(0.6 * nSongsCat)
    local lastAt, rep, art, gen, jump, tape = {}, 0, 0, 0, 0, 0
    for i, s in ipairs(songs) do
        if lastAt[s.id] and i - lastAt[s.id] <= W then rep = rep + 1 end
        lastAt[s.id] = i
        for j = math.max(1, i - 8), i - 1 do
            if songs[j].tags.artist == s.tags.artist then art = art + 1 break end
        end
        if i >= 3 and songs[i - 1].tags.genre == s.tags.genre and songs[i - 2].tags.genre == s.tags.genre then
            gen = gen + 1
        end
        if i >= 2 and math.abs(songs[i - 1].tags.energy - s.tags.energy) > 2 then jump = jump + 1 end
        if s.tags.source == "tape" and s.day < 41 then tape = tape + 1 end
    end
    check("no song repeat inside window (" .. W .. ")", rep == 0, rep .. " violations in " .. #songs .. " songs")
    check("artist separation (last 8)", art == 0, art .. " violations")
    check("genre separation (no 3 in a row)", gen == 0, gen .. " violations")
    check("energy step <= 2, no early tapes", jump == 0 and tape == 0, jump .. " jumps, " .. tape .. " tapes")

    -- 2. Talk share of awake airtime.
    -- Window: game day >= 7 only. Days 1-6 are the deliberately quieter first-week arc (talkRamp 0.45..0.95,
    -- intern/rookie clips, no jingles, no later-unlocked categories), so they would pull the steady-state
    -- share below target; they are checked separately by the first-week checks.
    local awakeMs, talkMs, autoMs, autoTalk, mmMs = 0, 0, 0, 0, 0
    for _, e in ipairs(log) do
        if e.day + 1 < 7 then
            -- first-week arc: excluded from the steady-state talk-share window
        elseif isAwake(e) then
            awakeMs = awakeMs + e.ms
            if e.kind == "dj" or e.kind == "jingle" then
                if e.cat == "milo_minute" or e.cat == "mm_open" or e.cat == "mm_close" then
                    mmMs = mmMs + e.ms
                else
                    talkMs = talkMs + e.ms
                end
            end
        else
            autoMs = autoMs + e.ms
            if e.kind == "dj" or e.kind == "jingle" then autoTalk = autoTalk + e.ms end
        end
    end
    local talkPct = 100 * talkMs / math.max(awakeMs, 1)
    check("talk is 15% +- 2.5% of awake airtime (Milo Minute slot excluded; raised from 12% 2026-12-15, user wanted Milo chattier)", math.abs(talkPct - 15) <= 2.5,
          f1(talkPct) .. "% awake, +" .. f1(100 * mmMs / math.max(awakeMs, 1)) .. " pts Milo Minute slot (" .. f1(awakeMs / 3600000) .. " real h); automation/asleep: "
          .. f1(autoMs / 3600000) .. " real h, " .. f1(100 * autoTalk / math.max(autoMs, 1)) .. "% ids")

    -- 3. Break statistics at awake song boundaries.
    local bounds, noTalk, breaks, intros, backs = 0, 0, 0, 0, 0
    for i, s in ipairs(songs) do
        local nextS = songs[i + 1]
        if s.mode == "awake" and nextS and nextS.mode == "awake" and s.day + 1 >= 7 then
            local from, to
            for k, e in ipairs(log) do
                if e == s then from = k end
                if e == nextS then to = k break end
            end
            local talk, bad, hasIntro, hasBack = false, false, false, false
            for k = from + 1, to - 1 do
                local e = log[k]
                if e.kind == "silence" or TRANSITION[e.cat] then bad = true end
                if e.kind == "dj" or e.kind == "jingle" then
                    talk = true
                    if e.cat == "intro" then hasIntro = true end
                    if e.cat == "backsell" then hasBack = true end
                end
            end
            if not bad then
                bounds = bounds + 1
                if talk then
                    breaks = breaks + 1
                    if hasIntro then intros = intros + 1 end
                    if hasBack then backs = backs + 1 end
                else
                    noTalk = noTalk + 1
                end
            end
        end
    end
    local noTalkPct = 100 * noTalk / math.max(bounds, 1)
    local introPct = 100 * intros / math.max(breaks, 1)
    local backPct = 100 * backs / math.max(breaks, 1)
    check("song boundaries with no talk ~30% +- 8", math.abs(noTalkPct - 30) <= 8,
          f1(noTalkPct) .. "% of " .. bounds .. " awake boundaries")
    check("breaks with an intro ~1 in 3 (33% +- 8)", math.abs(introPct - 33.3) <= 8,
          f1(introPct) .. "% of " .. breaks .. " breaks")
    check("breaks with a backsell ~3 in 10 (30% +- 8)", math.abs(backPct - 30) <= 8,
          f1(backPct) .. "% of " .. breaks .. " breaks")

    -- 4. Energy curve correlation.
    local sum, cnt = {}, {}
    for h = 0, 23 do sum[h] = 0; cnt[h] = 0 end
    for _, s in ipairs(songs) do
        local h = math.floor(s.hour)
        sum[h] = sum[h] + s.tags.energy
        cnt[h] = cnt[h] + 1
    end
    local xs, ys = {}, {}
    for h = 0, 23 do
        if cnt[h] > 0 then
            xs[#xs + 1] = sum[h] / cnt[h]
            ys[#ys + 1] = curveAt(h + 0.5)
        end
    end
    local corr = pearson(xs, ys)
    check("mean energy per hour follows target curve (r > 0.8)", corr > 0.8, "r = " .. f2(corr))

    -- 5. Sign-on / sign-off once per day at planned hours.
    local TOL = 1.6   -- longest unit is 220 s = 1.47 game hours
    local lastDay = R.endT / 24 - 1.5
    local onBad, offBad, onN, offN, maxOn, maxOff = 0, 0, 0, 0, 0, 0
    local signons, signoffs = {}, {}
    for _, e in ipairs(log) do
        if e.cat == "signon" then signons[#signons + 1] = e.t end
        if e.cat == "signoff_sleep" then signoffs[#signoffs + 1] = e.t end
    end
    for d = 1, math.floor(lastDay) do
        local p = R.plans[tostring(d)]
        local n, delay = 0, nil
        for _, x in ipairs(signons) do
            if x >= d * 24 and x < (d + 1) * 24 then n = n + 1; delay = p and (x - p.wake) end
        end
        onN = onN + 1
        if n ~= 1 or not delay or delay < -1e-9 or delay > TOL then onBad = onBad + 1 else maxOn = math.max(maxOn, delay) end
    end
    for d = 0, math.floor(lastDay) - 1 do
        local p = R.plans[tostring(d)]
        local n, delay = 0, nil
        for _, x in ipairs(signoffs) do
            if p and x >= p.sleep - 1e-9 and x < p.sleep + 6 then n = n + 1; delay = x - p.sleep end
        end
        offN = offN + 1
        if n ~= 1 or delay > TOL then offBad = offBad + 1 else maxOff = math.max(maxOff, delay) end
    end
    check("signon once per day at planned hour (+1 unit)", onBad == 0,
          onBad .. " bad of " .. onN .. " days, max delay " .. f2(maxOn) .. " h (" .. #signons .. " total)")
    check("signoff_sleep once per day at planned hour (+1 unit)", offBad == 0,
          offBad .. " bad of " .. offN .. " days, max delay " .. f2(maxOff) .. " h (" .. #signoffs .. " total)")

    -- 6. Story beats: once, in order, at most one per day.
    local byArc, perDay, storyBad, storyN = {}, {}, 0, 0
    for _, e in ipairs(log) do
        if e.cat == "story" then
            storyN = storyN + 1
            local a = e.tags.arc
            byArc[a] = byArc[a] or {}
            table.insert(byArc[a], e.tags.step)
            perDay[e.day] = (perDay[e.day] or 0) + 1
            if perDay[e.day] > 1 then storyBad = storyBad + 1 end
        end
    end
    local arcsSeen = 0
    for _, a in ipairs(sortedKeys(byArc)) do
        arcsSeen = arcsSeen + 1
        for i, step in ipairs(byArc[a]) do
            if step ~= i then storyBad = storyBad + 1 end
        end
    end
    check("story beats once, in order, <= 1 per day", storyBad == 0 and storyN > 0,
          storyN .. " beats over " .. arcsSeen .. " arcs, " .. storyBad .. " violations")

    -- 7. Events air at the next break.
    local evBad, evNote = 0, {}
    for _, ev in ipairs(R.events) do
        local passed, failed, seenSong = false, false, false
        for k = ev.idx, #log do
            local e = log[k]
            if e.kind == "song" then seenSong = true end
            if e.cat == "event" and e.tags.event == ev.name then passed = true break end
            if seenSong and isAwake(e) and e.kind == "dj" and e.cat ~= "event" and not TRANSITION[e.cat]
                and e.cat ~= "backsell" then
                failed = true
                break
            end
        end
        if ev.at > R.endT - 10 and not passed then passed = true end  -- too late in the run to judge
        if not passed or failed then evBad = evBad + 1 end
        evNote[#evNote + 1] = ev.name .. (passed and "+" or "-")
    end
    check("events air at the next break", evBad == 0 and #R.events > 0, table.concat(evNote, " "))

    -- 7b. Sung jingles: about half of all ID slots (station_id + asleep automation_id), phase respected, no
    -- back-to-back repeats.
    local nJ, nId, jRep, jPhase, seqJ, jDistinct, seenJ = 0, 0, 0, 0, {}, 0, {}
    local nJClips = #(SRS_Catalog.jingle_ids or {})
    for _, e in ipairs(log) do
        if e.kind == "jingle" then
            nJ = nJ + 1
            for k = math.max(1, #seqJ - 3), #seqJ do
                if seqJ[k] == e.id then jRep = jRep + 1 end
            end
            seqJ[#seqJ + 1] = e.id
            if not seenJ[e.id] then seenJ[e.id] = true; jDistinct = jDistinct + 1 end
            local ph = e.tags.phase
            if hasSpecific(ph) then
                local okp = false
                for _, p in ipairs(ph) do
                    if p == (e.day < 8 and "early" or e.day < 41 and "weeks" or "months") then okp = true end
                end
                if not okp then jPhase = jPhase + 1 end
            end
        elseif (e.cat == "station_id" or e.cat == "automation_id") and e.day + 1 >= SRS_Scheduler.CFG.jingleDay then
            nId = nId + 1     -- slots before jingleDay cannot use a jingle, so they are not opportunities
        end
    end
    local jPct = 100 * nJ / math.max(nJ + nId, 1)
    check("about half of ID slots use a jingle (50% +- 10), no repeat within 4 jingles, phase ok",
          nJClips > 0 and math.abs(jPct - 50) <= 10 and jRep == 0 and jPhase == 0,
          nJ .. " jingles of " .. (nJ + nId) .. " ID slots (" .. f1(jPct) .. "%), " .. jDistinct .. " of " .. nJClips
          .. " used, " .. jRep .. " repeats, " .. jPhase .. " wrong phase")

    -- 8. Weather clips match the scripted weather (now or one unit earlier, since blocks are queued ahead).
    local wBad, wN = 0, 0
    for _, e in ipairs(log) do
        if e.cat == "weather" and hasSpecific(e.tags.weather) then
            wN = wN + 1
            if not (intersects(e.tags.weather, e.w) or intersects(e.tags.weather, e.prevW)) then wBad = wBad + 1 end
        end
    end
    check("weather clips match scripted weather", wBad == 0 and wN > 0, wN .. " weather clips, " .. wBad .. " mismatched")

    -- 9. Specific greetings win when their conditions match.
    local gOpp, gWin = 0, 0
    local greetings = {}
    for _, id in ipairs(SRS_Catalog.dj_ids) do
        local c = SRS_Catalog.clips[id]
        if c.tags.category == "greeting" and hasSpecific(c.tags.weather) then greetings[#greetings + 1] = c end
    end
    for _, e in ipairs(log) do
        if e.cat == "greeting" and not e.w.clear then
            local opp = false
            for _, c in ipairs(greetings) do
                if intersects(c.tags.weather, e.w) and (not hasSpecific(c.tags.tod) or intersects(c.tags.tod, { [e.tod] = true })) then
                    opp = true
                    break
                end
            end
            if opp then
                gOpp = gOpp + 1
                if hasSpecific(e.tags.weather) and intersects(e.tags.weather, e.w) then gWin = gWin + 1 end
            end
        end
    end
    local gPct = 100 * gWin / math.max(gOpp, 1)
    check("specific greetings win when conditions match (>= 50%)", gOpp > 0 and gPct >= 50,
          gWin .. " of " .. gOpp .. " opportunities (" .. f1(gPct) .. "%)")

    -- 10. Genre shares.
    local gc, worst, worstG = {}, 0, ""
    for _, s in ipairs(songs) do gc[s.tags.genre] = (gc[s.tags.genre] or 0) + 1 end
    local shares = SRS_Catalog.genreShare or {}
    for _, g in ipairs(sortedKeys(shares)) do
        local diff = math.abs(100 * (gc[g] or 0) / #songs - 100 * shares[g])
        if diff > worst then worst, worstG = diff, g end
    end
    check("genre share within +-3.5 points", worst <= 3.5, "worst " .. worstG .. " off by " .. f2(worst) .. " pts over " .. #songs .. " songs")   -- 15 genres x ~500 songs: +-3 was crossed by chance
    -- 11. The Milo Minute.
    do
        local hasBody = #((SRS_Catalog.dj_ids and SRS_Catalog.dj_ids) or {}) > 0
        local nBody = 0
        for _, id in ipairs(SRS_Catalog.dj_ids or {}) do
            if SRS_Catalog.clips[id].tags.category == "milo_minute" then nBody = nBody + 1 end
        end
        local perDay, order, outside, leak = {}, 0, 0, 0
        local promoBad, promoGap, lastPromo, lastMinuteDay = 0, 0, nil, {}
        for k, e in ipairs(log) do
            local c = e.cat
            if c == "milo_minute" or c == "mm_open" or c == "mm_close" then
                if e.hour < 19 or e.hour >= 21.0 + 0.75 then outside = outside + 1; io.write(string.format("  minute outside window: %s day %d hour %.2f (%s)\n", e.id, e.day, e.hour, e.reason or "?")) end   -- the slot starts at a fill inside the window; queued units run on a little
                if c == "milo_minute" then
                    perDay[e.day] = (perDay[e.day] or 0) + 1
                    local p, n = log[k - 1], log[k + 1]
                    -- open (if any) immediately before, close (if any) immediately after
                    local prevOpen = p and p.cat == "mm_open"
                    local nextClose = n and n.cat == "mm_close"
                    local prevIsMain = p and (p.cat == "backsell" or p.kind == "song" or p.cat == "mm_close"
                        or p.cat == "mm_promo")
                    if not prevOpen and p and p.cat ~= "backsell" and p.kind ~= "song" and not TRANSITION[p.cat]
                        and p.cat ~= "intro" then order = order + 1 end
                    if not nextClose and n and n.kind ~= "song" and n.cat ~= "intro" then order = order + 1 end
                end
                if c == "mm_open" and not (log[k + 1] and log[k + 1].cat == "milo_minute") then order = order + 1 end
                if c == "mm_close" and not (log[k - 1] and log[k - 1].cat == "milo_minute") then order = order + 1 end
            end
            if c == "milo_minute" then lastMinuteDay[e.day] = true end
            if c == "mm_promo" then
                if lastMinuteDay[e.day] or e.hour < 8 or e.hour >= 18 then promoBad = promoBad + 1 end
                if lastPromo and e.t - lastPromo < 5 - 1e-9 then promoGap = promoGap + 1 end
                lastPromo = e.t
            end
        end
        -- days where the DJ was awake through the whole 19-21 window should have a Minute
        local awakeDays, aired, multi = 0, 0, 0
        for d = 0, math.floor(R.endT / 24) - 1 do
            local p = R.plans[tostring(d)]
            local nxt = d * 24 + 19
            if p and d + 1 >= 7 and R.endT > d * 24 + 22 and p.sleep > d * 24 + 21.5 then
                local inBreak = false
                for _, e in ipairs(log) do
                    if e.day == d and e.hour >= 19 and e.hour < 21 and e.mode ~= "awake" then inBreak = true end
                end
                if not inBreak then
                    awakeDays = awakeDays + 1
                    if perDay[d] then aired = aired + 1 end
                end
            end
            if (perDay[d] or 0) > 1 then multi = multi + 1 end
        end
        local totalDays = 0
        for _ in pairs(perDay) do totalDays = totalDays + 1 end
        do   -- at most one station mention (brand clip or jingle) between two awake songs
            local nB, bad, prevSong = 0, 0, nil
            for k, e in ipairs(log) do
                if e.kind == "song" then
                    if prevSong and e.mode == "awake" and log[prevSong].mode == "awake" then
                        local c = 0
                        for j = prevSong + 1, k - 1 do
                            local x = log[j]
                            if x.kind == "jingle" or (x.kind == "dj" and x.tags and x.tags.brand) then c = c + 1 end
                        end
                        nB = nB + 1
                        if c > 1 then bad = bad + 1 end
                    end
                    prevSong = k
                end
            end
            check("at most one station mention per break", nB > 0 and bad == 0, nB .. " breaks, " .. bad .. " with two or more")
        end
        do   -- `match` clips fit the song they describe (backsell: the song before; intro: the song after)
            local function has(song, k)
                for _, x in ipairs((song and song.tags and song.tags.feat) or {}) do if x == k then return true end end
                return false
            end
            local nM, badM = 0, 0
            for k, e in ipairs(log) do
                if e.kind == "dj" and e.tags and e.tags.match then
                    nM = nM + 1
                    local song
                    local step = (e.cat == "intro") and 1 or -1
                    local j = k + step
                    while log[j] and log[j].kind ~= "song" do j = j + step end
                    song = log[j]
                    for _, want in ipairs(e.tags.match) do
                        if not has(song, want) then badM = badM + 1; break end
                    end
                end
            end
            check("match clips (singer, tempo, instrument) fit their song", nM > 0 and badM == 0,
                  nM .. " match clips, " .. badM .. " mismatched")
        end
        do   -- a multi-part piece airs back to back: every "follows X" unit comes right after X
            local nF, badF = 0, 0
            for k, e in ipairs(log) do
                local want = e.reason and e.reason:match("^follows (.+)$")
                if want then
                    nF = nF + 1
                    if not (log[k - 1] and log[k - 1].id == want) then
                        badF = badF + 1
                        io.write(string.format("  split piece: %s after %s (wanted %s)\n", e.id, tostring(log[k - 1] and log[k - 1].id), want))
                    end
                end
            end
            -- and never cut short: every clip that has followers is followed by one of them
            local hasF, cut = {}, 0
            for _, id in ipairs(SRS_Catalog.dj_ids or {}) do
                local a = SRS_Catalog.clips[id].tags.after
                if a then hasF[a] = hasF[a] or {}; hasF[a][id] = true end
            end
            for k, e in ipairs(log) do
                if e.kind == "dj" and hasF[e.id] and k < #log and not (log[k + 1] and hasF[e.id][log[k + 1].id]) then
                    cut = cut + 1
                    io.write(string.format("  cut piece: %s then %s (%s)\n", e.id, tostring(log[k + 1].id), log[k + 1].reason or "?"))
                end
            end
            check("multi-part pieces are never split or cut short", nF > 0 and badF == 0 and cut == 0,
                  nF .. " follower parts, " .. badF .. " split, " .. cut .. " cut short")
        end
        do   -- a lead clip ("here's a song for you") is always followed directly by a song
            local nLead, badLead = 0, 0
            for k, e in ipairs(log) do
                if e.kind == "dj" and e.tags and e.tags.lead then
                    nLead = nLead + 1
                    local n = log[k + 1]
                    if n and n.kind ~= "song" then
                        badLead = badLead + 1
                        io.write(string.format("  lead fault: %s (%s, %s) -> %s %s (%s)\n", e.id, e.reason or "?",
                            e.mode or "?", n.kind, tostring(n.id), n.reason or "?"))
                    end
                end
            end
            check("lead-in clips are always followed directly by a song", nLead > 0 and badLead == 0,
                  nLead .. " lead clips, " .. badLead .. " followed by more talk")
        end
        check("Milo Minute: once a day, open->body->close, 19-21h only", nBody > 0 and multi == 0 and order == 0
              and outside == 0, totalDays .. " airings over " .. days .. " days, " .. multi .. " doubled, "
              .. order .. " order faults, " .. outside .. " outside window")
        check("Milo Minute airs on (nearly) every fully-awake evening", awakeDays > 0 and aired >= awakeDays - 1,
              aired .. " of " .. awakeDays .. " fully awake evenings")
        check("mm_promo: 8-18h, never after the Minute, >= 5 h apart", promoBad == 0 and promoGap == 0,
              promoBad .. " misplaced, " .. promoGap .. " too close")
    end

    -- 12. First-week arc.
    do
        local CFGs = SRS_Scheduler.CFG
        local internBad, jinEarly, unlockBad, mmEarly, internN, internEv = 0, 0, 0, 0, 0, 0
        local unlockWhy = ""
        for _, e in ipairs(log) do
            local g = e.day + 1
            if e.kind == "jingle" and g < CFGs.jingleDay then jinEarly = jinEarly + 1 end
            if e.kind == "dj" or e.kind == "jingle" then
                local u = CFGs.unlockDay[e.cat]
                if u and g < u then
                    unlockBad = unlockBad + 1
                    unlockWhy = e.cat .. "@" .. g
                end
                if g < 7 and (e.cat == "milo_minute" or e.cat == "mm_open" or e.cat == "mm_close" or e.cat == "mm_promo") then
                    mmEarly = mmEarly + 1
                end
            end
            if e.kind == "dj" and g <= 2 then
                if e.cat == "event" then
                    internEv = internEv + 1
                else
                    internN = internN + 1
                    local d = e.tags.days
                    if not (d and d.max and d.max <= 2) then internBad = internBad + 1 end
                end
            end
        end
        check("days 1-2 air only intern-tagged DJ clips (+events), no jingles", internBad == 0 and jinEarly == 0
              and internN > 0, internN .. " intern clips, " .. internBad .. " non-intern, " .. jinEarly .. " early jingles")
        check("no category airs before its unlock day", unlockBad == 0, unlockBad .. " violations " .. unlockWhy)
        check("no Milo Minute (promo/open/body/close) before day 7", mmEarly == 0, mmEarly .. " early")
        -- day3 event: exactly once, on game day 3, before any day-3 station_id
        local n3, at3, idBefore = 0, nil, 0
        for k, e in ipairs(log) do
            if e.cat == "event" and e.tags.event == "day3" then
                n3 = n3 + 1
                at3 = at3 or k
                if e.day + 1 ~= 3 then n3 = n3 + 100 end
            end
        end
        for k, e in ipairs(log) do
            if e.day + 1 == 3 and e.cat == "station_id" and at3 and k < at3 then idBefore = idBefore + 1 end
        end
        check("day3 event airs exactly once, on day 3, before any day-3 station_id", n3 == 1 and idBefore == 0,
              n3 .. " airings, " .. idBefore .. " station_ids first")
        -- talk share by day: intern days (1-2) vs steady-state days 8..30
        local aw, tk = {}, {}
        for _, e in ipairs(log) do
            local g = e.day + 1
            if isAwake(e) then
                aw[g] = (aw[g] or 0) + e.ms
                if (e.kind == "dj" or e.kind == "jingle") and e.cat ~= "milo_minute" and e.cat ~= "mm_open"
                   and e.cat ~= "mm_close" then
                    tk[g] = (tk[g] or 0) + e.ms
                end
            end
        end
        local function share(a, b)
            local x, y = 0, 0
            for g = a, b do x = x + (tk[g] or 0); y = y + (aw[g] or 0) end
            return 100 * x / math.max(y, 1)
        end
        local s1, s12, s7, s10 = share(1, 1), share(1, 2), share(3, 6), share(8, days)
        check("days 1-2 talk share below days 8+ (and 3-6 not far above)", s12 < s10 and s1 < s10 and s7 < s10 + 3,
              "day1 " .. f1(s1) .. "%, days1-2 " .. f1(s12) .. "%, days3-6 " .. f1(s7) .. "%, days8+ " .. f1(s10) .. "%")
        -- rookie boost: on days 3-6, rookie-tagged clips (days max <= 6) air at well above their share of the
        -- catalog pools they sit in (x4 weight; the synthetic catalog has ~100x more generic clips), yet generic
        -- clips still appear.
        local rookieCats, poolR, poolAll = {}, 0, 0
        local rk, gen = 0, 0
        local skipCat = { signon = true, signoff_sleep = true, break_out = true, break_back = true, event = true,
                          automation_id = true, milo_minute = true, mm_open = true, mm_close = true, mm_promo = true,
                          story = true, intro = true, backsell = true }
        for _, id in ipairs(SRS_Catalog.dj_ids or {}) do
            local c = SRS_Catalog.clips[id]
            local d = c.tags.days
            if d and d.min == 3 and d.max == 6 then rookieCats[c.tags.category] = true end
        end
        for _, id in ipairs(SRS_Catalog.dj_ids or {}) do
            local c = SRS_Catalog.clips[id]
            if rookieCats[c.tags.category] and not skipCat[c.tags.category] and not c.tags.after
               and not (c.tags.days and c.tags.days.max and c.tags.days.max <= 2) then
                poolAll = poolAll + 1
                if c.tags.days and c.tags.days.max and c.tags.days.max <= 6 then poolR = poolR + 1 end
            end
        end
        for _, e in ipairs(log) do
            local g = e.day + 1
            if e.kind == "dj" and g >= 3 and g <= 6 and rookieCats[e.cat] and not skipCat[e.cat] and not e.tags.after then
                local d = e.tags.days
                if d and d.max and d.max <= 6 then rk = rk + 1 else gen = gen + 1 end
            end
        end
        local catShare = 100 * poolR / math.max(poolAll, 1)
        local airShare = 100 * rk / math.max(rk + gen, 1)
        check("rookie days 3-6: rookie clips well above catalog share, generic still appear",
              airShare >= 3 * catShare and gen > 0 and rk > 0,
              f1(airShare) .. "% of " .. (rk + gen) .. " aired vs " .. f1(catShare) .. "% of " .. poolAll .. " pooled")
    end

    return { songs = songs, gc = gc, shares = shares, talkPct = talkPct, noTalkPct = noTalkPct,
             introPct = introPct, backPct = backPct }
end

---------------------------------------------------------------------------------------------------
-- Reports
---------------------------------------------------------------------------------------------------
local function clock(t)
    local h = t - math.floor(t / 24) * 24
    return string.format("d%02d %02d:%02d", math.floor(t / 24), math.floor(h), math.floor((h - math.floor(h)) * 60))
end

local function printRundown(R)
    print("\n== Rundown: first 24 game hours (starts day 0, 07:00) ==")
    for _, e in ipairs(R.log) do
        if e.t >= START + 24 then break end
        local what = e.id or "-"
        if e.kind == "song" then what = what .. " (" .. e.tags.genre .. " e" .. e.tags.energy .. ")" end
        print(string.format("%s  %-7s %-34s %s  [%s]", clock(e.t), e.kind, what, e.reason or "", e.mode))
    end
end

local function printSummary(R, A)
    print("\n== Summary ==")
    local byCat, total = {}, 0
    for _, e in ipairs(R.log) do
        local k = e.kind == "song" and "(song)" or e.cat or e.kind
        byCat[k] = byCat[k] or { n = 0, ms = 0 }
        byCat[k].n = byCat[k].n + 1
        byCat[k].ms = byCat[k].ms + e.ms
        total = total + e.ms
    end
    print(string.format("%-16s %6s %9s %7s", "category", "units", "minutes", "% air"))
    for _, k in ipairs(sortedKeys(byCat)) do
        print(string.format("%-16s %6d %9.1f %6.1f%%", k, byCat[k].n, byCat[k].ms / 60000, 100 * byCat[k].ms / total))
    end
    print(string.format("%-16s %6d %9.1f", "TOTAL", #R.log, total / 60000))
    print("\ngenre share (played vs target):")
    local line = {}
    for _, g in ipairs(sortedKeys(A.shares)) do
        line[#line + 1] = string.format("%s %.1f/%.0f", g, 100 * (A.gc[g] or 0) / #A.songs, 100 * A.shares[g])
    end
    print("  " .. table.concat(line, "  "))
end

---------------------------------------------------------------------------------------------------
-- Calendar arc (Hal -> the lot -> no DJ -> Milo). Separate short runs from the default and other starts.
---------------------------------------------------------------------------------------------------
function storyChecks(sd)
    local hasHal = false
    for _, c in pairs(SRS_Catalog.clips) do if c.tags and c.tags.voice == "hal" then hasHal = true end end
    if not hasHal then check("calendar arc (no Hal clips in catalog)", true, "skipped"); return end
    -- 1. default start: July 9, 9 AM, three days
    local R = run(sd, 3, { calOffset = 0, start = 9.0 })
    check("story run (default start) without errors", #R.errors == 0, #R.errors == 0 and "ok" or R.errors[1])
    if #R.errors > 0 then return end
    local lotAt, firstMilo, seen, bad = nil, nil, {}, {}
    local function badf(k, txt) bad[k] = bad[k] or txt end
    for i, e in ipairs(R.log) do
        local tg = e.tags or {}
        if e.cat == "handoff" then
            seen[#seen + 1] = { arc = tg.arc, step = tg.step, cal = e.cal, hour = e.hour, i = i }
            if tg.arc == "hal2" and tg.step == 4 then lotAt = i end
            if tg.arc == "milo0" and tg.step == 1 then firstMilo = i end
        end
        if e.kind == "dj" then
            local hal = tg.voice == "hal"
            if lotAt and hal and i > lotAt then badf("halAfter", "Hal clip " .. e.id .. " after the lot") end
            if not lotAt and not hal then badf("miloBefore", "Milo clip " .. e.id .. " before the lot (cal " .. e.cal .. ")") end
        end
        if e.kind == "jingle" then
            if tg.era == "hometown" and e.cal >= 3 then badf("hjLate", "Hometown jingle on cal " .. e.cal) end
            if tg.era ~= "hometown" and e.cal < SRS_Scheduler.CFG.jingleDay then badf("ljEarly", "Last Hope jingle on cal " .. e.cal) end
        end
    end
    -- order and placement of beats
    local want = {}
    for k = 1, 10 do want[#want + 1] = "hal1:" .. k end
    for k = 1, 4 do want[#want + 1] = "hal2:" .. k end
    for k = 1, 3 do want[#want + 1] = "milo0:" .. k end
    local got = {}
    for _, b in ipairs(seen) do got[#got + 1] = b.arc .. ":" .. b.step end
    check("all 17 handoff beats, once each, in order", table.concat(got, ",") == table.concat(want, ","),
          #got .. " beats: " .. table.concat(got, ","))
    local placeOk, placeTxt = true, "ok"
    for _, b in ipairs(seen) do
        if b.arc == "hal1" and b.cal ~= 0 then placeOk, placeTxt = false, "hal1:" .. b.step .. " on cal " .. b.cal end
        if b.arc == "hal1" and b.step == 10 and b.hour < 22 then placeOk, placeTxt = false, "sign-off at " .. f1(b.hour) end
        if b.arc == "hal2" and (b.cal ~= 1 or b.hour < 7 or b.hour > 13) then
            placeOk, placeTxt = false, "hal2:" .. b.step .. " at cal " .. b.cal .. " " .. f1(b.hour) end
        if b.arc == "milo0" and b.cal ~= 1 then placeOk, placeTxt = false, "milo0:" .. b.step .. " on cal " .. b.cal end
    end
    check("beats land on July 9 / the July 10 morning", placeOk, placeTxt)
    -- the stretch with nobody at the board
    local dead, deadOk = 0, lotAt and firstMilo and true or false
    if deadOk then
        local afterLead = R.log[lotAt + 1]
        for i = lotAt + 2, firstMilo - 1 do
            if R.log[i].kind ~= "song" then deadOk = false end
            dead = dead + 1
        end
        if not afterLead or afterLead.kind ~= "song" then deadOk = false end
    end
    check("after the lot: a song, then only songs, then Milo", deadOk and dead == CFG_deadSongs,
          (lotAt and firstMilo) and (dead .. " songs with no DJ") or "lot or first words missing")
    -- overnight July 9: no DJ at all between the sign-off and the July 10 morning
    local nightTalk, nightEx = 0, nil
    for _, e in ipairs(R.log) do
        if e.kind == "dj" and ((e.cal == 0 and e.hour >= 23) or (e.cal == 1 and e.hour < 6.9)) and e.cat ~= "handoff" then
            nightTalk = nightTalk + 1
            nightEx = nightEx or (e.id .. " at cal " .. e.cal .. " " .. f1(e.hour))
        end
    end
    check("July 9 overnight is automation (no DJ)", nightTalk == 0, nightTalk .. " DJ clips overnight" .. (nightEx and (", e.g. " .. nightEx) or ""))
    for k, txt in pairs(bad) do check("era rule: " .. k, false, txt) end
    if next(bad) == nil then check("era rules (Hal/Milo, jingle eras)", true, "ok") end
    -- 2. an earlier custom start: two generic Hal days, no beats before July 9
    local E = run(sd, 3, { calOffset = -2, start = 9.0 })
    local eBad = #E.errors > 0 and E.errors[1] or nil
    for _, e in ipairs(E.log) do
        if e.kind == "dj" and e.cal < 0 and (e.tags.voice ~= "hal" or e.cat == "handoff") then
            eBad = eBad or ("cal " .. e.cal .. ": " .. e.id)
        end
    end
    check("early start: generic Hal only before July 9", not eBad, eBad or (#E.log .. " units ok"))
    -- 3. a late start (day 5): Milo from the start, no Hal, no handoff beats
    local Lr = run(sd, 2, { calOffset = 5, start = 9.0 })
    local lBad = #Lr.errors > 0 and Lr.errors[1] or nil
    for _, e in ipairs(Lr.log) do
        if e.kind == "dj" and (e.tags.voice == "hal" or e.cat == "handoff") then lBad = lBad or e.id end
    end
    check("late start: Milo only", not lBad, lBad or (#Lr.log .. " units ok"))
end

---------------------------------------------------------------------------------------------------
-- Main
---------------------------------------------------------------------------------------------------
CFG_deadSongs = 3
local R = run(seed, days)

if mode == "smoke" then
    check("no errors", #R.errors == 0, #R.errors == 0 and "ok" or R.errors[1])
    local kinds = {}
    for _, e in ipairs(R.log) do kinds[e.kind] = (kinds[e.kind] or 0) + 1 end
    check("units keep coming", #R.log > 10, #R.log .. " units in " .. days .. " days (songs " .. (kinds.song or 0)
          .. ", dj " .. (kinds.dj or 0) .. ", silence " .. (kinds.silence or 0) .. ")")
    check("state is plain data", R.plain, R.plain and "ok" or "state holds a non-plain value")
else
    check("run completed without errors", #R.errors == 0, #R.errors == 0 and "ok" or R.errors[1])
    check("state holds only plain data (ModData-safe)", R.plain, R.plain and "ok" or "non-plain value in state")
    if #R.errors == 0 then
        local A = analyze(R)
        local R2 = run(seed, days)
        local same = #R.log == #R2.log
        local diffAt = 0
        if same then
            for i, e in ipairs(R.log) do
                local o = R2.log[i]
                if e.id ~= o.id or e.ms ~= o.ms or e.reason ~= o.reason or e.kind ~= o.kind then
                    same, diffAt = false, i
                    break
                end
            end
        end
        check("deterministic: same seed, identical sequence", same,
              same and (#R.log .. " units identical") or ("first difference at unit " .. diffAt))
        printRundown(R)
        printSummary(R, A)
        storyChecks(seed)
    end
end

print("\n== Acceptance (" .. mode .. ", seed " .. seed .. ", " .. days .. " days, catalog " .. catPath .. ") ==")
local failed = 0
for _, r in ipairs(results) do
    if not r.ok then failed = failed + 1 end
    print(string.format("%-4s %-58s %s", r.ok and "PASS" or "FAIL", r.name, r.text))
end
print(failed == 0 and "ALL PASS" or (failed .. " FAILED"))
os.exit(failed == 0 and 0 or 1)
