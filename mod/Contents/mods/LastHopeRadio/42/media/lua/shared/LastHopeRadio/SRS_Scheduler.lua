-- SRS_Scheduler: decides what airs next on Last Hope Radio (100.4 FM).
-- Spec: docs/scheduler_design.md. Pure Lua 5.1 (Kahlua-safe): no PZ API, math.random, os, io or require.
-- Everything it remembers lives in the plain `state` table, so ModData can save it.
-- Results never depend on pairs() order: keys are sorted or arrays are walked with ipairs/numeric loops.
--
--   local S = SRS_Scheduler.new(SRS_Catalog, state)
--   local unit = S:next(ctx)   -- { id, kind = "song" | "dj" | "jingle" | "silence", ms, reason }
--
-- Optional True Music songs (see server/SRS_Music.lua): clips with tags.source == "truemusic" and no segments. They carry no
-- other tags, so a rule whose tag is missing is skipped. The catalog may also give
--   catalog.trueMusicShare  0..1: chance a song pick is drawn from the True Music pool (rolled only if that pool is non-empty)
--   catalog.songMs(clip)    the length of a song that has no `ms` yet (called when it is first picked), or nil to drop it
-- Without such clips nothing here changes: no extra random number is drawn and every pick is as before.

SRS_Scheduler = {}
SRS_Scheduler.__index = SRS_Scheduler

---------------------------------------------------------------------------------------------------
-- Tunable constants
---------------------------------------------------------------------------------------------------
local CFG = {
    -- Daily plan (game hours).
    wakeMin = 7.0, wakeMax = 9.0,
    sleepMin = 23.0, sleepMax = 26.0,
    breakStartMin = 10.0, breakStartMax = 20.0,
    breakLenMin = 0.5, breakLenMax = 1.5,
    maxShortBreaks = 2,
    planKeepDays = 3,
    greetBlockH = 2.0,          -- no greeting this long after a sign-on
    sleepAutomationP = 0.7,     -- "mix" sleep mode: chance of automation
    autoEveryMin = 3, autoEveryMax = 5, -- songs between automation_id clips while asleep
    silenceMs = 60000,
    talkGapMs = 750,            -- pause between two back-to-back DJ clips (user 2026-12-15), held after the first

    -- Breaks while awake. Index = songs since the last talk (3 means 3 or more).
    breakP = { [0] = 0.0, 0.65, 0.9, 1.0 },
    backsellP = 0.3,
    introP = 0.5,               -- lowered from 0.6 when generic intros became a fallback for every song
    chatP = 0.3,                -- extra banter/humor after the main segment, so Milo's personality comes through
    chatDay = 3,                -- ...from this game day (the intern days stay sparse)
    chatHumorP = 0.25,          -- share of chat picks that are humor instead of banter
    genericIntroP = 0.15,       -- a song with its own intro still gets a generic one this often (variety)
    noOwnIntroP = 0.5,          -- a song with no intro of its own gets a generic one this often
    idGapH = 6.0,               -- station ID due after this many game hours
    idAfterP = 1.0,             -- chance a due ID follows another main segment
    weatherGapH = 16.0,
    tradeGapH = 6.0,            -- trading_post airs at most this often (game hours), day or evening only
    kitchenGapH = 6.0,
    longformGapH = 5.0,         -- a long-form piece (1-2 min) airs at most this often (game hours)          -- kitchen (cooking tips) airs at most this often (game hours)
    donationGapH = 10.0,        -- donation (pledge drive) airs at most this often (game hours)
    mmHour = 19.0,              -- the Milo Minute airs once per game day, from this hour...
    mmLateH = 2.0,              -- ...until this many hours later (window end = 21:00); a missed window is skipped
    mmPromoGapH = 5.0,          -- mm_promo (daytime teaser) airs at most this often, 8:00 to mmHour-1, before the Minute
    greetP = 0.4,               -- chance a time-of-day change gets a greeting (a skipped chance is spent)
    storyP = 0.5,
    -- Weighted pick for the main segment (an array, so the order is fixed).
    mainWeights = {
        { "banter", 40 }, { "tip", 15 }, { "roof_report", 10 }, { "ham", 10 },
        { "humor", 10 }, { "lore", 8 }, { "dedication", 7 }, { "trading_post", 8 },
        { "kitchen", 8 }, { "donation", 6 },
        { "longform", 25 },      -- 1-2 min multi-part pieces (head clip + `after` parts), spaced by longformGapH
        { "mm_promo", 20 },      -- milo_minute / mm_open / mm_close are deliberately NOT here: scheduled slot only
    },

    -- Song picking.
    noRepeatFrac = 0.6,
    artistGap = 8,
    genreRun = 2,
    energyJump = 2,
    tapeMinDay = 41,
    fit = {                     -- { match, mismatch }
        tod = { 1.5, 0.3 }, weather = { 1.6, 0.5 }, season = { 1.3, 0.6 }, phase = { 1.3, 0.25 },
    },
    energyCurve = { { 0, 1.5 }, { 5, 1.5 }, { 7, 2.5 }, { 10, 3.5 }, { 13, 4 }, { 16, 4 },
                    { 19, 3 }, { 22, 2 }, { 24, 1.5 } },
    autoEnergyDrop = 0.5,
    energyJumpPenalty = 0.5,
    genreClampLo = 0.3, genreClampHi = 5.0,
    noveltyK = 0.5,
    -- Fallback targets, used only when the catalog has no genreShare.
    genreShare = { country = 0.14, classic_rock = 0.12, soft_rock = 0.08, folk = 0.08, pop80s = 0.08,
                   soul_rnb = 0.07, alt_rock = 0.07, heartland_rock = 0.06, blues = 0.06, bluegrass = 0.05,
                   new_wave = 0.05, jazz_lounge = 0.04, instrumental = 0.04, gospel = 0.03, hiphop = 0.03 },
    unknownGenreShare = 0.05,

    -- DJ clip picking and history ring caps.
    specificityBase = 2.0,
    recentPenalty = 0.05,
    djHistCap = 150,
    otherHistCap = 100,
    genreHistCap = 250,         -- window for the genre balance (spec: 100; longer is steadier over 30 days)
    followerDepth = 4,

    -- Sung jingles replace a station_id / (asleep) automation_id slot with this chance, when one is eligible.
    jingleP = 0.5,
    jingleNoRepeat = 4,         -- the last N jingles aired are never picked again while others are eligible
    jingleHistCap = 20,

    -- First-week arc. "Game day" G = ctx.day + 1 (the first day is 1); `days` tags are compared against G too.
    -- talkRamp[G] multiplies the break probability on days 1..6; from day 7 on it is 1.0.
    talkRamp = { 0.45, 0.55, 0.7, 0.8, 0.9, 0.95 },
    -- Categories that do not exist before this game day (the Milo Minute itself is not due before milo_minute).
    unlockDay = { kitchen = 4, trading_post = 5, donation = 5, milo_minute = 7, mm_open = 7, mm_close = 7,
                  mm_promo = 7, longform = 3, ham = 3, roof_report = 3, story = 3, lore = 3, humor = 3, dedication = 3 },
    jingleDay = 3,              -- no sung jingles before this game day (the rename: Milo starts using his cut-down jingles)
    renameDay = 3,
    -- Calendar arc (bible: "Hal Whitaker and the handoff"). cal = days since July 9, 1993 (July 10 = Milo's day 1).
    halDayStart = 7.0,          -- Hal on the air from this hour (generic days before July 9, and July 10)
    halDayEnd = 22.75,          -- ...until this hour; overnight is automation (music + Hometown jingles)
    hal1Due = { 9.0, 9.8, 11.0, 12.5, 14.0, 15.5, 17.5, 19.0, 20.5, 22.75 },   -- July 9 beats (step 10 = sign-off)
    hal2Due = { 7.0, 8.0, 9.0, 10.0 },                                           -- July 10 morning (step 4 = the lot)
    halSkipLate = 1.0,          -- a beat is skipped when the next one is overdue by this many hours (late start)
    halTalk = { [0] = 0.0, 0.6, 1.0 },   -- Hal break chance by songs since his last talk (1, 2+)
    deadSongs = 3,              -- songs with no DJ after the lot, before Milo's first words
    milo0Gap = { 1.5, 3.0 },    -- game hours after the previous milo0 beat before steps 2 and 3
              -- the station becomes Last Hope Radio; "era=hometown" jingles air only before it
    holidays = { "christmas" }, -- real-life dates the station knows (SRS_Context.holiday); clips tagged event=<name>
    internLastDay = 2,          -- days 1..2: only DJ clips tagged days=..-N with N <= 2 (plus event clips)
    rookieLastDay = 6,          -- days 3..6: clips whose days tag ends <= 6 get rookieBoost
    rookieBoost = 4.0,
}
SRS_Scheduler.CFG = CFG

---------------------------------------------------------------------------------------------------
-- RNG: Park-Miller minimal standard. Exact in doubles. Never math.random.
---------------------------------------------------------------------------------------------------
local function rand(S)
    local s = (S.state.seed * 16807) % 2147483647
    S.state.seed = s
    return (s - 1) / 2147483646
end

local function randRange(S, a, b)
    return a + (b - a) * rand(S)
end

-- Weighted draw from an array of items that carry a `w` field. Returns the item, or nil if there is no weight.
local function draw(S, items)
    local total = 0
    for i = 1, #items do total = total + items[i].w end
    if total <= 0 then return nil end
    local r = rand(S) * total
    for i = 1, #items do
        r = r - items[i].w
        if r < 0 then return items[i] end
    end
    return items[#items]
end

---------------------------------------------------------------------------------------------------
-- Small helpers
---------------------------------------------------------------------------------------------------
-- Iterative bottom-up merge sort with `<`. Kahlua's table.sort is a recursive quicksort that overflows the
-- coroutine stack on the full catalog (~6,000 keys), so large key lists must not go through it.
local function mergeSort(a)
    local n = #a
    local src, dst = a, {}
    local width = 1
    while width < n do
        local i = 1
        while i <= n do
            local mid = math.min(i + width, n + 1)
            local hi = math.min(i + 2 * width, n + 1)
            local l, r, k = i, mid, i
            while l < mid and r < hi do
                if src[r] < src[l] then dst[k] = src[r]; r = r + 1 else dst[k] = src[l]; l = l + 1 end
                k = k + 1
            end
            while l < mid do dst[k] = src[l]; l = l + 1; k = k + 1 end
            while r < hi do dst[k] = src[r]; r = r + 1; k = k + 1 end
            i = i + 2 * width
        end
        src, dst = dst, src
        width = width * 2
    end
    if src ~= a then for i = 1, n do a[i] = src[i] end end
    return a
end

local function sortedKeys(t)
    local keys = {}
    for k in pairs(t) do keys[#keys + 1] = k end
    return mergeSort(keys)
end

local function ringPush(list, v, cap)
    list[#list + 1] = v
    while #list > cap do table.remove(list, 1) end
end

local function clamp(x, lo, hi)
    if x < lo then return lo end
    if x > hi then return hi end
    return x
end

local function removeValue(list, v)
    for i = 1, #list do
        if list[i] == v then table.remove(list, i) return end
    end
end

local function todOf(hour)
    if hour >= 6 and hour < 11 then return "morning" end
    if hour >= 11 and hour < 17 then return "day" end
    if hour >= 17 and hour < 22 then return "evening" end
    return "night"
end

local function phaseOf(day)
    if day < 8 then return "early" end
    if day < 41 then return "weeks" end
    return "months"
end

-- Tag matching. A tag is a list of values, or absent. Any "any" in the list means unconstrained.
-- Returns nil (unconstrained), true (matches) or false (mismatch).
local function matchVal(list, val)
    if list == nil then return nil end
    if type(list) ~= "table" then list = { list } end
    for i = 1, #list do
        if list[i] == "any" then return nil end
    end
    for i = 1, #list do
        if list[i] == val then return true end
    end
    return false
end

local function matchSet(list, set)
    if list == nil then return nil end
    if type(list) ~= "table" then list = { list } end
    for i = 1, #list do
        if list[i] == "any" then return nil end
    end
    for i = 1, #list do
        if set[list[i]] then return true end
    end
    return false
end

---------------------------------------------------------------------------------------------------
-- State, catalog index and per-call view
---------------------------------------------------------------------------------------------------
local function fillState(st)
    local seed = math.floor(tonumber(st.seed) or 20240607) % 2147483647
    if seed == 0 then seed = 1 end
    st.seed = seed
    st.jingleSeed = math.floor(tonumber(st.jingleSeed) or (seed * 48271 + 11) % 2147483646) % 2147483647
    if st.jingleSeed == 0 then st.jingleSeed = 1 end
    local tables = { "plan", "queue", "songHist", "djHist", "playCount", "artistHist", "genreHist",
                     "arcStep", "onceDone", "last", "pendingEvents", "jingleHist" }
    for _, k in ipairs(tables) do
        if type(st[k]) ~= "table" then st[k] = {} end
    end
    st.songsSinceBreak = st.songsSinceBreak or 0
    st.autoCount = st.autoCount or 0
    st.autoNext = st.autoNext or 4
    st.last.milo_minute_day = st.last.milo_minute_day or -1   -- old saves: the Minute has not aired yet
end

-- Sorted index of the catalog: song list, DJ pools by category, intro/follower/event lookups, arc steps.
local function buildIndex(catalog)
    local idx = { songs = {}, tmSongs = {}, tm = {}, jingles = {}, byCat = {}, forSong = {}, afterOf = {}, byEvent = {}, arcSteps = {}, share = nil }
    local arcSeen = {}
    for _, id in ipairs(sortedKeys(catalog.clips)) do
        local c = catalog.clips[id]
        local tags = c.tags or {}
        if c.kind == "song" and tags.source == "truemusic" then
            idx.tmSongs[#idx.tmSongs + 1] = c
            idx.tm[c.id] = true
        elseif c.kind == "song" then
            idx.songs[#idx.songs + 1] = c
        elseif c.kind == "jingle" then
            idx.jingles[#idx.jingles + 1] = c
        elseif c.kind == "dj" then
            local cat = tags.category
            if tags.arc and tags.step then
                arcSeen[tags.arc] = arcSeen[tags.arc] or {}
                arcSeen[tags.arc][tags.step] = true
            end
            if tags.for_song then
                if cat == "intro" then
                    idx.forSong[tags.for_song] = idx.forSong[tags.for_song] or {}
                    local l = idx.forSong[tags.for_song]
                    l[#l + 1] = c
                end
            elseif tags.after then
                idx.afterOf[tags.after] = idx.afterOf[tags.after] or {}
                local l = idx.afterOf[tags.after]
                l[#l + 1] = c
            elseif cat then
                idx.byCat[cat] = idx.byCat[cat] or {}
                local l = idx.byCat[cat]
                l[#l + 1] = c
                if cat == "event" and tags.event then
                    idx.byEvent[tags.event] = idx.byEvent[tags.event] or {}
                    local e = idx.byEvent[tags.event]
                    e[#e + 1] = c
                end
            end
        end
    end
    for _, arc in ipairs(sortedKeys(arcSeen)) do
        local steps = {}
        for _, s in ipairs(sortedKeys(arcSeen[arc])) do steps[#steps + 1] = s end
        idx.arcSteps[arc] = steps
    end
    idx.share = catalog.genreShare or CFG.genreShare
    idx.tmN = #idx.tmSongs      -- at build time: tells whether any True Music song exists at all
    return idx
end

local function makeView(ctx)
    local w, n = {}, 0
    for k, v in pairs(ctx.weather or {}) do
        if v then w[k] = true; n = n + 1 end
    end
    if n == 0 then w.clear = true end
    local wkey = table.concat(sortedKeys(w), "+")
    local cal = math.floor(ctx.cal or ctx.day or 0)
    local hour = ctx.hour or 0
    local gday = math.max(1, cal)            -- Milo's day count: July 10 = day 1 (Hal's era also counts as day 1)
    local day = gday - 1
    return {
        hour = hour, day = day, gday = gday, cal = cal, t = (cal - 1) * 24 + hour,   -- t = day * 24 + hour in Milo's era
        tod = todOf(hour), phase = phaseOf(day),
        weather = w, wkey = wkey,
        season = ctx.season or "", power = ctx.power or "on", water = ctx.water or "on",
        talk = ctx.talk or 1.0, sleepMode = ctx.sleepMode or "automation",
    }
end

---------------------------------------------------------------------------------------------------
-- DJ clip eligibility and picking
---------------------------------------------------------------------------------------------------
-- Next unplayed step of an arc, or nil when the arc is finished.
local function nextArcStep(S, arc)
    local steps = S.idx.arcSteps[arc]
    if not steps then return nil end
    local last = S.state.arcStep[arc]
    for i = 1, #steps do
        if last == nil or steps[i] > last then return steps[i] end
    end
    return nil
end

-- Do the clip's condition tags match the view? Returns nil if not, else the number of specific (non-any) matches.
local function condScore(tags, view, pend)
    local spec = 0
    local r = matchVal(tags.tod, view.tod)
    if r == false then return nil elseif r then spec = spec + 1 end
    r = matchSet(tags.weather, view.weather)
    if r == false then return nil elseif r then spec = spec + 1 end
    r = matchVal(tags.season, view.season)
    if r == false then return nil elseif r then spec = spec + 1 end
    r = matchVal(tags.phase, view.phase)
    if r == false then return nil elseif r then spec = spec + 1 end
    if tags.power and tags.power ~= "any" then
        if tags.power ~= view.power then return nil end
        spec = spec + 1
    end
    if tags.water and tags.water ~= "any" then
        if tags.water ~= view.water then return nil end
        spec = spec + 1
    end
    if tags.days then
        local d = view.gday
        if d < (tags.days.min or 0) then return nil end
        if tags.days.max and d > tags.days.max then return nil end
        spec = spec + 1
    end
    if tags.event then
        if not pend[tags.event] then return nil end
        spec = spec + 1
    end
    return spec
end

-- Eligible clips of a pool as { c = clip, w = weight } entries.
local function eligible(S, pool)
    local out = {}
    if not pool then return out end
    local st = S.state
    for i = 1, #pool do
        local c = pool[i]
        local tags = c.tags or {}
        local ok = not S.blocked[c.id]
        -- one station mention per break: once a clip has named the station, skip others that do
        if ok and S.breakBrand and (c.kind == "jingle" or tags.brand) then ok = false end
        if ok and tags.match then    -- describes the adjacent song: needs every listed feature (S.matchFeat)
            local f = S.matchFeat
            if not f then ok = false else
                for _, k in ipairs(tags.match) do
                    local has = false
                    for _, x in ipairs(f) do if x == k then has = true end end
                    if not has then ok = false end
                end
            end
        end
        if ok and c.kind == "dj" then
            if S.halEra then
                ok = tags.voice == "hal" and tags.category ~= "handoff"
            elseif tags.voice == "hal" or tags.category == "handoff" then
                ok = false
            end
        end
        if ok and tags.once and st.onceDone[c.id] then ok = false end
        if ok and tags.arc and tags.step ~= nextArcStep(S, tags.arc) then ok = false end
        -- First-week arc: category unlock days, no jingles before jingleDay, intern-only clips on days 1-2.
        local g = S.view.gday
        if ok and c.kind == "jingle" then
            if tags.era == "hometown" then ok = S.halEra and true or false  -- Hometown 100.4 package: Hal's era only
            elseif g < CFG.jingleDay then ok = false end
        end
        if ok and tags.category and CFG.unlockDay[tags.category] and g < CFG.unlockDay[tags.category] then ok = false end
        if ok and not S.halEra and g <= CFG.internLastDay and c.kind == "dj" and tags.category ~= "event" then
            if not (tags.days and tags.days.max and tags.days.max <= CFG.internLastDay) then ok = false end
        end
        if ok then
            local spec = condScore(tags, S.view, S.pend)
            if spec then
                local w = (tags.weight or 1) * (CFG.specificityBase ^ spec)
                if S.djRecent[c.id] then w = w * CFG.recentPenalty end
                if g > CFG.internLastDay and g <= CFG.rookieLastDay and tags.days and tags.days.max
                   and tags.days.max <= CFG.rookieLastDay then
                    w = w * CFG.rookieBoost
                end
                out[#out + 1] = { c = c, w = w }
            end
        end
    end
    return out
end

local function pickFrom(S, pool)
    local it = draw(S, eligible(S, pool))
    return it and it.c
end

local function pickDJ(S, cat)
    return pickFrom(S, S.idx.byCat[cat])
end

local function newUnit(clip, reason, cat)
    local tags = clip.tags or {}
    return { id = clip.id, kind = clip.kind, ms = clip.ms, reason = reason,
             cat = cat or tags.category, once = tags.once, ev = tags.event, arc = tags.arc, step = tags.step,
             lead = tags.lead }
end

-- Queue a DJ clip, then any `after` followers (chained up to followerDepth).
local function pushClip(S, clip, reason, depth, cat)
    local q = S.state.queue
    if S.inBreak and (clip.kind == "jingle" or (clip.tags and clip.tags.brand)) then S.breakBrand = true end
    q[#q + 1] = newUnit(clip, reason, cat)
    S.blocked[clip.id] = true
    depth = depth or 1
    if depth <= CFG.followerDepth then
        local f = pickFrom(S, S.idx.afterOf[clip.id])
        if f then pushClip(S, f, "follows " .. clip.id, depth + 1) end
    end
end

local function pushPick(S, cat, reason)
    local c = pickDJ(S, cat)
    if c then pushClip(S, c, reason) end
    return c
end

-- Pick an eligible jingle (phase etc. respected, recency like DJ clips, plus the last few jingles excluded).
-- Jingle choices use their own RNG stream (state.jingleSeed), so adding jingles to a catalog does not reshuffle the
-- song and DJ picks that come from the main stream.
local function jrand(S)
    local st = S.state
    local s = (st.jingleSeed * 16807) % 2147483647
    st.jingleSeed = s
    return (s - 1) / 2147483646
end

local function pickJingle(S)
    local items = eligible(S, S.idx.jingles)
    local hist = S.state.jingleHist
    local fresh = {}
    for i = 1, #items do
        local recent = false
        for k = math.max(1, #hist - CFG.jingleNoRepeat + 1), #hist do
            if hist[k] == items[i].c.id then recent = true end
        end
        if not recent then fresh[#fresh + 1] = items[i] end
    end
    if #fresh > 0 then items = fresh end
    local total = 0
    for i = 1, #items do total = total + items[i].w end
    if total <= 0 then return nil end
    local r = jrand(S) * total
    for i = 1, #items do
        r = r - items[i].w
        if r < 0 then return items[i].c end
    end
    return items[#items].c
end

-- A station-ID slot (cat = "station_id" or "automation_id"): a sung jingle with chance jingleP, else a spoken clip.
-- The jingle unit carries the slot's category, so the ID timers behave exactly as for a spoken ID.
local function pushIdSlot(S, cat, reason)
    if #S.idx.jingles > 0 and jrand(S) < CFG.jingleP then
        local j = pickJingle(S)
        if j then
            pushClip(S, j, reason .. " (jingle)", 1, cat)
            return j
        end
    end
    return pushPick(S, cat, reason)
end

---------------------------------------------------------------------------------------------------
-- Song picking
---------------------------------------------------------------------------------------------------
local function energyTarget(hour, auto)
    local pts = CFG.energyCurve
    local v = pts[#pts][2]
    for i = 2, #pts do
        if hour <= pts[i][1] then
            local a, b = pts[i - 1], pts[i]
            v = a[2] + (b[2] - a[2]) * (hour - a[1]) / (b[1] - a[1])
            break
        end
    end
    if auto then v = v - CFG.autoEnergyDrop end
    return v
end

local function fitFactor(r, pair)
    if r == nil then return 1.0 end
    if r then return pair[1] end
    return pair[2]
end

-- Relaxation ladder when the hard exclusions leave nothing. { windowFraction, energy, genre, artist, notLast }
local SONG_LEVELS = {
    { 1.0, true, true, true, false },
    { 0.5, true, true, true, false },
    { 0.0, true, true, true, false },
    { 0.0, false, true, true, false },
    { 0.0, false, false, true, false },
    { 0.0, false, false, false, true },
    { 0.0, false, false, false, false },
}

-- The True Music pool is small and may be one artist: no relaxation may ever trade away "not the last song", and the
-- artist rule goes before the no-repeat window.
local TM_LEVELS = {
    { 1.0, false, true, true, false },
    { 1.0, false, false, true, false },
    { 1.0, false, false, false, true },
    { 0.5, false, false, false, true },
    { 0.0, false, false, false, true },
    { 0.0, false, false, false, false },
}

local function pickSong(S, auto, songs, levels)
    local st, v = S.state, S.view
    local n = #songs
    if n == 0 then return nil end
    local isTM = levels == TM_LEVELS
    local hist = st.songHist
    local fullWindow = math.floor(CFG.noRepeatFrac * n)
    local lastId = hist[#hist]

    local artists = {}
    for i = math.max(1, #st.artistHist - CFG.artistGap + 1), #st.artistHist do
        artists[st.artistHist[i]] = true
    end
    local gh = st.genreHist
    local runGenre = nil
    if #gh >= CFG.genreRun then
        runGenre = gh[#gh]
        for i = #gh - CFG.genreRun + 1, #gh do
            if gh[i] ~= runGenre then runGenre = nil break end
        end
    end
    local lastE = st.lastEnergy

    local cands = {}
    for _, lv in ipairs(levels) do
        local recent = {}
        local win = math.floor(fullWindow * lv[1])
        if S.idx.tmN == 0 then
            for i = math.max(1, #hist - win + 1), #hist do recent[hist[i]] = true end
        else    -- the window counts only this pool's songs
            local left = win
            for i = #hist, 1, -1 do
                if left <= 0 then break end
                if (S.idx.tm[hist[i]] == true) == isTM then recent[hist[i]] = true; left = left - 1 end
            end
        end
        cands = {}
        for i = 1, n do
            local c = songs[i]
            local tags = c.tags or {}
            local ok = not (tags.source == "tape" and v.day < CFG.tapeMinDay)
            if ok and win > 0 and recent[c.id] then ok = false end
            if ok and lv[2] and lastE and tags.energy and math.abs(tags.energy - lastE) > CFG.energyJump then ok = false end
            if ok and lv[3] and runGenre and tags.genre == runGenre then ok = false end
            if ok and lv[4] and tags.artist and artists[tags.artist] then ok = false end
            if ok and lv[5] and c.id == lastId then ok = false end
            if ok then cands[#cands + 1] = c end
        end
        if #cands > 0 then break end
    end
    if #cands == 0 then return nil end

    -- Weights.
    local target = energyTarget(v.hour, auto)
    local counts, total = {}, #gh
    for i = 1, #gh do counts[gh[i]] = (counts[gh[i]] or 0) + 1 end
    local items = {}
    for i = 1, #cands do
        local c = cands[i]
        local tags = c.tags or {}
        local w = fitFactor(matchVal(tags.tod, v.tod), CFG.fit.tod)
        w = w * fitFactor(matchSet(tags.weather, v.weather), CFG.fit.weather)
        w = w * fitFactor(matchVal(tags.season, v.season), CFG.fit.season)
        w = w * fitFactor(matchVal(tags.phase, v.phase), CFG.fit.phase)
        local e = tags.energy
        if e == nil and not isTM then e = 3 end
        if e then
            w = w * math.exp(-((e - target) ^ 2) / 2)
            if lastE and math.abs(e - lastE) == CFG.energyJump then w = w * CFG.energyJumpPenalty end
        end
        if not isTM then
            local share = S.idx.share[tags.genre] or CFG.unknownGenreShare
            local recentShare = share
            if total > 0 then recentShare = (counts[tags.genre] or 0) / total end
            w = w * clamp(math.sqrt(share / math.max(recentShare, 0.01)), CFG.genreClampLo, CFG.genreClampHi)
        end
        w = w / (1 + CFG.noveltyK * (st.playCount[c.id] or 0))
        items[#items + 1] = { c = c, w = w }
    end
    local it = draw(S, items)
    return it and it.c
end

-- The next song: from the True Music pool with probability catalog.trueMusicShare (the roll is only made when that pool has
-- songs), else from our own; the other pool if the chosen one is empty.
local function pushSong(S, auto, label)
    local q = S.state.queue
    local idx, songMs = S.idx, S.catalog.songMs
    local song, ms
    while true do
        local first, second = idx.songs, idx.tmSongs
        local share = tonumber(S.catalog.trueMusicShare) or 0
        if #idx.tmSongs > 0 and share > 0 and rand(S) < share then first, second = idx.tmSongs, idx.songs end
        if #idx.tmSongs > 0 and share > 0 then
            song = pickSong(S, auto, first, first == idx.tmSongs and TM_LEVELS or SONG_LEVELS)
            if not song and #second > 0 then
                song = pickSong(S, auto, second, second == idx.tmSongs and TM_LEVELS or SONG_LEVELS)
            end
        else
            song = pickSong(S, auto, idx.songs, SONG_LEVELS)
        end
        if not song then
            q[#q + 1] = { kind = "silence", ms = CFG.silenceMs, reason = "no song available" }
            return nil
        end
        ms = song.ms
        if not ms and songMs then ms = songMs(song) end
        if ms then break end
        if idx.tm[song.id] then removeValue(idx.tmSongs, song) else removeValue(idx.songs, song) end   -- unusable file: forget it
    end
    local tags = song.tags or {}
    q[#q + 1] = { id = song.id, kind = "song", ms = ms,
                  reason = label .. " " .. tostring(tags.genre) .. " e" .. tostring(tags.energy) }
    return song
end

---------------------------------------------------------------------------------------------------
-- Daily plan and DJ mode transitions
---------------------------------------------------------------------------------------------------
-- Plan for calendar day d, made on first use. Times are absolute game hours (day * 24 + hour).
local function dayPlan(S, d)
    local key = tostring(d)
    local plan = S.state.plan
    if plan[key] then return plan[key] end
    local base = d * 24
    local p = { wake = base + randRange(S, CFG.wakeMin, CFG.wakeMax),
                sleep = base + randRange(S, CFG.sleepMin, CFG.sleepMax), breaks = {} }
    local n = math.floor(rand(S) * (CFG.maxShortBreaks + 1))
    local raw = {}
    for i = 1, n do
        local s = base + randRange(S, CFG.breakStartMin, CFG.breakStartMax)
        raw[i] = { s = s, e = s + randRange(S, CFG.breakLenMin, CFG.breakLenMax), done = false }
    end
    table.sort(raw, function(a, b) return a.s < b.s end)
    for i = 1, #raw do
        local prev = p.breaks[#p.breaks]
        if not prev or raw[i].s >= prev.e + 0.25 then p.breaks[#p.breaks + 1] = raw[i] end
    end
    plan[key] = p
    for _, k in ipairs(sortedKeys(plan)) do
        if tonumber(k) < d - CFG.planKeepDays then plan[k] = nil end
    end
    return p
end

local function chooseSleepStyle(S)
    local m = S.view.sleepMode
    if m == "mix" then
        m = (rand(S) < CFG.sleepAutomationP) and "automation" or "deadair"
    end
    S.state.sleepStyle = m
    S.state.autoCount = 0
    S.state.autoNext = 4
end

-- Is part of a Milo Minute still waiting in the queue? (a short break must not start in the middle of it)
local function minuteQueued(st)
    for i = 1, #st.queue do
        local c = st.queue[i].cat
        if c == "mm_open" or c == "milo_minute" or c == "mm_close" then return true end
    end
    return false
end

-- Apply every due transition at the start of a call. A long gap applies each transition once and
-- only the last sequence (sign-off, sign-on, break-out, break-back) is queued, so nothing is replayed.
local function updateMode(S)
    local st, t = S.state, S.view.t
    local today = dayPlan(S, S.view.day)
    local out = nil
    if st.mode == nil then
        if t < today.wake then
            st.mode = "asleep"
            st.shiftDay = S.view.day - 1
            st.wakeAt = today.wake
            chooseSleepStyle(S)
        else
            st.mode = "awake"
            st.shiftDay = S.view.day
        end
    end
    local guard = 0
    while guard < 200 do
        guard = guard + 1
        if st.mode == "asleep" then
            if t >= st.wakeAt then
                st.shiftDay = math.floor(st.wakeAt / 24)
                st.mode = "awake"
                out = "signon"
            else
                break
            end
        elseif st.mode == "break" then
            if t >= dayPlan(S, st.shiftDay).sleep then
                st.mode = "awake"                      -- the sleep check below takes over
            elseif t >= st.breakEnd then
                st.mode = "awake"
                out = "break_back"
            else
                break
            end
        else -- awake
            local plan = dayPlan(S, st.shiftDay)
            if t >= plan.sleep then
                local nextWake = dayPlan(S, st.shiftDay + 1).wake
                if t >= nextWake then                  -- the whole sleep was missed
                    st.shiftDay = st.shiftDay + 1
                    out = "signon"
                else
                    st.mode = "asleep"
                    st.wakeAt = nextWake
                    chooseSleepStyle(S)
                    out = "signoff_sleep"
                end
            else
                local started = false
                for i = 1, #plan.breaks do
                    local b = plan.breaks[i]
                    if not b.done and t >= b.s and not minuteQueued(st) then
                        b.done = true
                        if t < b.e then
                            st.mode = "break"
                            st.breakEnd = b.e
                            out = "break_out"
                            started = true
                            break
                        end
                    end
                end
                if not started then break end
            end
        end
    end
    if out then
        -- a multi-part piece already on air finishes first: keep its remaining parts, drop everything else
        local keep = {}
        for _, u in ipairs(st.queue) do
            if u.reason and u.reason:sub(1, 8) == "follows " then keep[#keep + 1] = u else break end
        end
        st.queue = keep
        -- the piece (or the clip that just aired) promised a song ("here's one for you"): keep the promise first
        local promised = (#keep > 0) and keep[#keep].lead or (#keep == 0 and st.lastLead)
        if promised then pushSong(S, false, "song (after lead-in)") end
        local reason = "transition: " .. out
        if out == "signon" then
            -- Prefer clips whose conditions match (specificity weighting does that).
            pushPick(S, "signon", reason)
        else
            pushPick(S, out, reason)
        end
    end
end

---------------------------------------------------------------------------------------------------
-- Breaks while awake
---------------------------------------------------------------------------------------------------
local function absorbEvents(S, ctx)
    local st = S.state
    for _, e in ipairs(ctx.events or {}) do
        local have = false
        for _, p in ipairs(st.pendingEvents) do
            if p == e then have = true end
        end
        if not have then st.pendingEvents[#st.pendingEvents + 1] = e end
    end
    -- Real-life holidays (ctx.holiday): pending only while the real date lasts, and at most once per game day.
    for _, h in ipairs(CFG.holidays) do
        removeValue(st.pendingEvents, h)
        if ctx.holiday == h and st.last[h] ~= S.view.day then st.pendingEvents[#st.pendingEvents + 1] = h end
    end
    S.pend = {}
    for _, p in ipairs(st.pendingEvents) do S.pend[p] = true end
end

-- Eligible event clips for event e. Drops the event if nothing can ever air for it.
local function eventItems(S, e)
    local items = eligible(S, S.idx.byEvent[e])
    if #items == 0 then
        removeValue(S.state.pendingEvents, e)
        S.pend[e] = nil
    end
    return items
end

local function hasPendingEvent(S)
    local list = {}
    for i, e in ipairs(S.state.pendingEvents) do list[i] = e end
    for _, e in ipairs(list) do
        if #eventItems(S, e) > 0 then return true end
    end
    return false
end

-- Weighted pick over the ordinary categories. Returns the clip or nil.
local function weightedMain(S)
    local daytime = (S.view.tod == "morning" or S.view.tod == "day")
    local cats = {}
    for _, e in ipairs(CFG.mainWeights) do
        local skip = (e[1] == "roof_report" and not daytime)
        if e[1] == "trading_post" then
            local lt = S.state.last.trading_post
            skip = (S.view.tod == "night" or S.view.tod == "morning"
                    or (lt ~= nil and S.view.t - lt < CFG.tradeGapH))
        end
        if e[1] == "kitchen" then
            local lk = S.state.last.kitchen
            skip = (lk ~= nil and S.view.t - lk < CFG.kitchenGapH)
        end
        if e[1] == "longform" then
            local ll = S.state.last.longform
            skip = (ll ~= nil and S.view.t - ll < CFG.longformGapH)
        end
        if e[1] == "donation" then
            local ld = S.state.last.donation
            skip = (ld ~= nil and S.view.t - ld < CFG.donationGapH)
        end
        if e[1] == "mm_promo" then
            local lp = S.state.last.mm_promo
            skip = (S.view.hour < 8 or S.view.hour >= CFG.mmHour - 1
                    or S.state.last.milo_minute_day == S.view.day
                    or (lp ~= nil and S.view.t - lp < CFG.mmPromoGapH))
        end
        if not skip then
            local items = eligible(S, S.idx.byCat[e[1]])
            if #items > 0 then cats[#cats + 1] = { w = e[2], items = items } end
        end
    end
    local cat = draw(S, cats)
    if not cat then return nil end
    local it = draw(S, cat.items)
    return it and it.c
end

-- Main segment, by priority: event, greeting, station ID, weather, story beat, weighted pick.
local function pushMain(S)
    local st, v = S.state, S.view
    local last = st.last
    local idDue = (last.station_id == nil) or (v.t - last.station_id >= CFG.idGapH)
    local done = false
    local mainStart = #st.queue + 1

    local events = {}
    for i, e in ipairs(st.pendingEvents) do events[i] = e end
    for _, e in ipairs(events) do
        local it = draw(S, eventItems(S, e))
        if it then
            pushClip(S, it.c, "main: event " .. e)
            done = true
            break
        end
    end
    if not done and v.tod ~= st.lastTod and (last.signon == nil or v.t - last.signon >= CFG.greetBlockH) then
        if rand(S) < CFG.greetP then
            done = pushPick(S, "greeting", "main: greeting " .. v.tod) ~= nil
        else
            st.lastTod = v.tod
        end
    end
    if not done and (v.wkey ~= st.lastWeatherKey or last.weather == nil
                     or v.t - last.weather >= CFG.weatherGapH) then
        done = pushPick(S, "weather", "main: weather " .. v.wkey) ~= nil
    end
    if not done and last.story ~= v.day then
        local items = eligible(S, S.idx.byCat.story)
        if #items > 0 and rand(S) < CFG.storyP then
            local it = draw(S, items)
            pushClip(S, it.c, "main: story beat")
            done = true
        end
    end
    if not done then
        local c = weightedMain(S)
        if c then
            pushClip(S, c, "main: " .. tostring(c.tags and c.tags.category))
            done = true
        end
    end
    -- Station ID: when due it rides along after the main segment (breaks come about every 2 game hours, so
    -- a standalone ID at priority 3 would starve everything below it). It stands alone only if nothing else aired.
    if idDue and not S.breakBrand and (not done or rand(S) < CFG.idAfterP) then   -- else: stays due
        -- a lead clip ("here's a song for you") must stay last before the song, so the ID goes in front of it
        local q = st.queue
        local lastU = done and q[#q] or nil
        if lastU and lastU.lead and lastU.reason and lastU.reason:sub(1, 8) == "follows " then
            -- a multi-part piece ending in a lead: the ID goes in front of the whole piece, never between its parts
            local n0 = #q
            pushIdSlot(S, "station_id", "station id before main")
            local moved = {}
            for i = n0 + 1, #q do moved[#moved + 1] = q[i] end
            for _ = n0 + 1, #q do table.remove(q) end
            for k = #moved, 1, -1 do table.insert(q, mainStart, moved[k]) end
        else
            local tail = (lastU and lastU.lead) and table.remove(q) or nil
            pushIdSlot(S, "station_id", done and "station id after main" or "main: station id")
            if tail then q[#q + 1] = tail end
        end
    end
end

-- Features of a song (for `match` clips), or nil.
local function songFeat(S, id)
    local c = id and S.catalog.clips[id]
    return c and c.tags and c.tags.feat or nil
end

-- A song, with an optional intro placed before it.
local function pushSongIntro(S)
    local st = S.state
    local song = pushSong(S, false, "song")
    -- Intro: the song is picked first, so a named intro can match it. Move the intro before the song.
    if song and rand(S) < CFG.introP then
        local clip, reason
        local function generic()
            S.matchFeat = songFeat(S, song.id)
            local c = pickDJ(S, "intro")
            S.matchFeat = nil
            return c
        end
        local function own()
            local it = draw(S, eligible(S, S.idx.forSong[song.id]))
            return it and it.c
        end
        if rand(S) < CFG.genericIntroP then
            clip, reason = generic(), "generic intro"
            if not clip then clip, reason = own(), "intro for song" end
        else
            clip, reason = own(), "intro for song"
            if not clip and rand(S) < CFG.noOwnIntroP then clip, reason = generic(), "generic intro" end
        end
        if clip then
            local q = st.queue
            local songUnit = table.remove(q)
            pushClip(S, clip, reason)
            q[#q + 1] = songUnit
        end
    end
end

local function pushBacksell(S)
    local h = S.state.songHist
    S.matchFeat = songFeat(S, h[#h])
    pushPick(S, "backsell", "backsell")
    S.matchFeat = nil
end

local function pushBreak(S)
    S.inBreak, S.breakBrand = true, false
    if rand(S) < CFG.backsellP then pushBacksell(S) end
    pushMain(S)
    local q = S.state.queue
    if q[#q] and q[#q].lead then           -- the main clip handed off to the song: no more talk after it
        pushSong(S, false, "song (after lead-in)")
        S.inBreak, S.breakBrand = nil, nil
        return
    end
    if S.view.gday >= CFG.chatDay and rand(S) < CFG.chatP then
        local cat = rand(S) < CFG.chatHumorP and "humor" or "banter"
        local items = {}
        for _, e in ipairs(eligible(S, S.idx.byCat[cat])) do
            if not (e.c.tags and e.c.tags.lead) then items[#items + 1] = e end
        end
        local it = draw(S, items)
        if it then pushClip(S, it.c, "chat") end
    end
    pushSongIntro(S)
    S.inBreak, S.breakBrand = nil, nil
end

-- 0.75 s pause between two back-to-back DJ clips, set once the order is final (held after the first one).
local function setPads(q)
    for i = 1, #q do
        local u, n = q[i], q[i + 1]
        if u.kind == "dj" then u.padMs = (n and n.kind == "dj") and CFG.talkGapMs or nil end
    end
end

-- The Milo Minute is due: awake, inside the evening window, and it has not aired on this game day.
local function minuteDue(S)
    local v = S.view
    return S.state.mode == "awake" and v.gday >= CFG.unlockDay.milo_minute and v.hour >= CFG.mmHour and v.hour < CFG.mmHour + CFG.mmLateH
        and S.state.last.milo_minute_day ~= v.day
end

-- Forced slot: [backsell] open, body, close, song. Returns false (queueing nothing) if no body is eligible.
local function pushMinute(S)
    local body = draw(S, eligible(S, S.idx.byCat.milo_minute))
    if not body then return false end
    body = body.c
    if rand(S) < CFG.backsellP then pushBacksell(S) end
    S.blocked[body.id] = true               -- keep an open/close from ever being the body itself
    pushPick(S, "mm_open", "milo minute: open")
    S.blocked[body.id] = nil
    pushClip(S, body, "milo minute")
    pushPick(S, "mm_close", "milo minute: close")
    local q = S.state.queue
    if q[#q] and q[#q].lead then pushSong(S, false, "song (after lead-in)") else pushSongIntro(S) end
    return true
end

local function fillAwake(S)
    local st, v = S.state, S.view
    local forced = hasPendingEvent(S)
    if not forced and minuteDue(S) and pushMinute(S) then return end   -- events win; the Minute follows on a later fill
    local q = st.queue
    if not forced and q[#q] and q[#q].lead then
        pushSong(S, false, "song (after lead-in)")
        return
    end
    local k = math.min(st.songsSinceBreak, 3)
    local p = math.min(1.0, CFG.breakP[k] * v.talk * (CFG.talkRamp[v.gday] or 1.0))
    local roll = rand(S)
    if forced or roll < p then
        pushBreak(S)
    else
        pushSong(S, false, "song (no talk)")
    end
end

local function fillAutomation(S)
    local st = S.state
    if st.mode == "asleep" and st.autoCount >= st.autoNext then
        pushIdSlot(S, "automation_id", "automation id")
        st.autoCount = 0
        st.autoNext = CFG.autoEveryMin + math.floor(rand(S) * (CFG.autoEveryMax - CFG.autoEveryMin + 1))
    end
    pushSong(S, true, "automation")
end

---------------------------------------------------------------------------------------------------
-- The calendar arc: Hal Whitaker's era, the lot, the songs with no DJ, Milo's first words
---------------------------------------------------------------------------------------------------
local function handoffClip(S, arc, step)
    for _, c in ipairs(S.idx.byCat.handoff or {}) do
        if c.tags and c.tags.arc == arc and c.tags.step == step then return c end
    end
    return nil
end

-- Queue one arc beat (and the song it hands off to, if it is a lead-in). Returns true if something was queued.
local function pushBeat(S, arc, step, reason)
    local st = S.state
    local c = handoffClip(S, arc, step)
    if not c then st.arcStep[arc] = step; return false end
    pushClip(S, c, reason)
    st.songsSinceBreak = 0
    if c.tags.lead then pushSong(S, false, "song (after " .. arc .. ":" .. step .. ")") end
    return true
end

-- Next due beat of a time-table arc (hal1 / hal2), skipping beats that a late start has clearly passed.
local function dueBeat(S, arc, due, hour, keepLast)
    local st = S.state
    local k = (st.arcStep[arc] or 0) + 1
    while k < #due and hour >= due[k + 1] + CFG.halSkipLate and not (keepLast and k + 1 == #due) do
        st.arcStep[arc] = k
        k = k + 1
    end
    if k <= #due and hour >= due[k] then return k end
    return nil
end

-- Decide where the story is. Story states: "hal" -> "dead" (after the lot) -> "milo".
local function storyUpdate(S)
    local st, v = S.state, S.view
    if not st.story then
        -- a start after July 10 mid-morning goes straight to Milo, with his arc already under way
        if v.cal > 1 or (v.cal == 1 and v.hour >= CFG.hal2Due[#CFG.hal2Due] + 2) then
            st.story = "milo"
            st.arcStep.hal1, st.arcStep.hal2, st.arcStep.milo0 = 10, 4, 3
        else
            st.story = "hal"
        end
    end
    S.halEra = (st.story == "hal" or st.story == "dead")
end

local function halAwake(S)
    local st, v = S.state, S.view
    if v.cal == 0 then
        return (st.arcStep.hal1 or 0) < #CFG.hal1Due and v.hour >= CFG.halDayStart
    end
    return v.hour >= CFG.halDayStart and v.hour < CFG.halDayEnd
end

local HAL_MAIN = { { "bulletin", 25 }, { "banter", 20 }, { "weather", 15 }, { "station_id", 15 },
                   { "tip", 10 }, { "greeting", 15 } }

local function pushHalBreak(S)
    local st = S.state
    S.inBreak, S.breakBrand = true, false
    if rand(S) < CFG.backsellP then pushPick(S, "backsell", "hal backsell") end
    local total = 0
    for _, e in ipairs(HAL_MAIN) do total = total + e[2] end
    local r, main = rand(S) * total, nil
    for _, e in ipairs(HAL_MAIN) do
        r = r - e[2]
        if r < 0 then main = e[1]; break end
    end
    if main == "station_id" then pushIdSlot(S, "station_id", "hal station id") else pushPick(S, main, "hal " .. main) end
    local q = st.queue
    if not (q[#q] and q[#q].lead) then
        local song = pushSong(S, false, "song")
        if song and rand(S) < CFG.introP then
            local c = pickDJ(S, "intro")
            if c then
                local songUnit = table.remove(q)
                pushClip(S, c, "hal intro")
                q[#q + 1] = songUnit
            end
        end
    else
        pushSong(S, false, "song (after lead-in)")
    end
    S.inBreak, S.breakBrand = nil, nil
end

local function fillHal(S)
    local st, v = S.state, S.view
    local q = st.queue
    if st.story == "dead" then                     -- after the lot: songs, nobody at the board
        st.mode = "awake"
        if (st.deadLeft or 0) > 0 then
            st.deadLeft = st.deadLeft - 1
            pushSong(S, true, "song (no one at the board)")
        else
            st.story = "milo"
            S.halEra = false
            st.milo0At = v.t
            st.mode, st.shiftDay = "awake", v.day        -- Milo's first shift starts now
            pushBeat(S, "milo0", 1, "Milo's first words")
        end
        return
    end
    -- July 10: the morning, then the lot (forced once it is overdue, whatever else is going on)
    if v.cal >= 1 then
        st.mode = "awake"
        local k = dueBeat(S, "hal2", CFG.hal2Due, v.cal > 1 and 99 or v.hour, true)
        if k then
            pushBeat(S, "hal2", k, "July 10, Hal " .. k)
            if k == #CFG.hal2Due then st.story = "dead"; st.deadLeft = CFG.deadSongs end
            return
        end
    elseif v.cal == 0 then
        local k = dueBeat(S, "hal1", CFG.hal1Due, v.hour, true)
        if k then
            st.mode = "awake"
            pushBeat(S, "hal1", k, "July 9, Hal " .. k)
            return
        end
    end
    if halAwake(S) then
        st.mode = "awake"
        if q[#q] and q[#q].lead then pushSong(S, false, "song (after lead-in)"); return end
        local k = math.min(st.songsSinceBreak, 2)
        if rand(S) < CFG.halTalk[k] * v.talk then pushHalBreak(S) else pushSong(S, false, "song (no talk)") end
    else
        st.mode = "asleep"                          -- Hal's overnight: automation, Hometown jingles only
        if st.autoCount >= st.autoNext then
            local j = pickJingle(S)
            if j then pushClip(S, j, "overnight jingle", 1, "automation_id") end
            st.autoCount = 0
            st.autoNext = CFG.autoEveryMin + math.floor(rand(S) * (CFG.autoEveryMax - CFG.autoEveryMin + 1))
        end
        pushSong(S, true, "automation (Hal era)")
    end
end

-- Milo's first day: steps 2 and 3 of milo0 as break segments, a while after his first words.
local function pushMilo0(S)
    local st, v = S.state, S.view
    local done = st.arcStep.milo0 or 0
    if done < 1 or done >= 3 then return false end
    if v.t < (st.milo0At or 0) + CFG.milo0Gap[done] then return false end
    st.milo0At = v.t
    return pushBeat(S, "milo0", done + 1, "Milo, first day " .. (done + 1))
end


local function fillQueue(S)
    local st = S.state
    if st.mode == "awake" then
        local q = st.queue
        if not (q[#q] and q[#q].lead) and st.songsSinceBreak >= 1 and pushMilo0(S) then
            setPads(st.queue)
            return
        end
        fillAwake(S)
    elseif st.mode == "break" then
        fillAutomation(S)
    elseif st.sleepStyle == "deadair" then
        st.queue[#st.queue + 1] = { kind = "silence", ms = CFG.silenceMs, reason = "dead air (asleep)" }
    else
        fillAutomation(S)
    end
    setPads(st.queue)
end

---------------------------------------------------------------------------------------------------
-- Commit: histories and "last" times are updated when a unit is actually handed out
---------------------------------------------------------------------------------------------------
local function commit(S, u)
    local st, v = S.state, S.view
    st.lastLead = (u.kind == "dj" and u.lead) and true or nil
    if u.kind == "song" then
        local c = S.catalog.clips[u.id]
        local tags = c.tags or {}
        local cap = math.floor(CFG.noRepeatFrac * #S.idx.songs)
        if S.idx.tmN > 0 then cap = cap + math.floor(CFG.noRepeatFrac * #S.idx.tmSongs) end
        ringPush(st.songHist, u.id, math.max(1, cap))
        ringPush(st.artistHist, tags.artist, CFG.otherHistCap)
        ringPush(st.genreHist, tags.genre, CFG.genreHistCap)
        st.playCount[u.id] = (st.playCount[u.id] or 0) + 1
        if S.idx.tm[u.id] then st.lastEnergy = nil else st.lastEnergy = tags.energy or 3 end
        if st.mode == "awake" then
            st.songsSinceBreak = st.songsSinceBreak + 1
        elseif st.mode == "asleep" then
            st.autoCount = st.autoCount + 1
        end
    elseif u.kind == "dj" or u.kind == "jingle" then
        ringPush(st.djHist, u.id, CFG.djHistCap)
        if u.kind == "jingle" then ringPush(st.jingleHist, u.id, CFG.jingleHistCap) end
        if u.once then st.onceDone[u.id] = true end
        if u.arc and u.step then st.arcStep[u.arc] = u.step end
        local cat = u.cat
        if cat == "greeting" then
            st.last.greeting = v.t; st.lastTod = v.tod
        elseif cat == "station_id" then
            st.last.station_id = v.t
        elseif cat == "weather" then
            st.last.weather = v.t; st.lastWeatherKey = v.wkey
        elseif cat == "trading_post" then
            st.last.trading_post = v.t
        elseif cat == "kitchen" then
            st.last.kitchen = v.t
        elseif cat == "longform" then
            st.last.longform = v.t
        elseif cat == "mm_promo" then
            st.last.mm_promo = v.t
        elseif cat == "mm_open" or cat == "milo_minute" or cat == "mm_close" then
            st.last.milo_minute_day = v.day     -- marked on the first unit out, so a cut-off Minute is not repeated
        elseif cat == "donation" then
            st.last.donation = v.t
        elseif cat == "story" then
            st.last.story = v.day
        elseif cat == "signon" then
            st.last.signon = v.t; st.lastTod = v.tod
        elseif cat == "event" and u.ev then
            removeValue(st.pendingEvents, u.ev)
            for _, h in ipairs(CFG.holidays) do
                if u.ev == h then st.last[h] = v.day end
            end
        end
        if cat ~= "automation_id" then st.songsSinceBreak = 0 end
    end
end

---------------------------------------------------------------------------------------------------
-- Public API
---------------------------------------------------------------------------------------------------
-- A save can name clips that are gone (a removed True Music pack, an older version of the mod): forget them.
local function dropUnknown(catalog, st)
    for _, k in ipairs({ "songHist", "djHist", "jingleHist" }) do
        local keep = {}
        for _, id in ipairs(st[k]) do
            if catalog.clips[id] then keep[#keep + 1] = id end
        end
        st[k] = keep
    end
    local queue, count = {}, {}
    for _, u in ipairs(st.queue) do
        if not u.id or catalog.clips[u.id] then queue[#queue + 1] = u end
    end
    for id, n in pairs(st.playCount) do
        if catalog.clips[id] then count[id] = n end
    end
    st.queue, st.playCount = queue, count
end

SRS_Scheduler.sort = mergeSort

function SRS_Scheduler.new(catalog, state)
    state = state or {}
    fillState(state)
    dropUnknown(catalog, state)
    local S = setmetatable({ catalog = catalog, state = state, idx = buildIndex(catalog) }, SRS_Scheduler)
    return S
end

function SRS_Scheduler:next(ctx)
    local st = self.state
    self.view = makeView(ctx)
    self.blocked = {}
    self.djRecent = {}
    for _, id in ipairs(st.djHist) do self.djRecent[id] = true end
    absorbEvents(self, ctx)
    storyUpdate(self)
    if self.halEra then
        if #st.queue == 0 then fillHal(self); setPads(st.queue) end
    else
        updateMode(self)
        if #st.queue == 0 then fillQueue(self) end
    end
    local u = table.remove(st.queue, 1)
    if not u then
        u = { kind = "silence", ms = CFG.silenceMs, reason = "nothing to air" }
    end
    commit(self, u)
    return { id = u.id, kind = u.kind, ms = u.ms, reason = u.reason, padMs = u.padMs }
end

return SRS_Scheduler
