-- Christmas story: airs only while ctx.holiday == "christmas", never before July 12 (cal 3), whole, once per game day.
-- usage: luajit christmas_test.lua <SRS_Catalog.lua> [seeds]
local here = arg[0]:match("^(.*)/") or "."
dofile(here .. "/../../mod/Contents/mods/LastHopeRadio/42/media/lua/shared/LastHopeRadio/SRS_Scheduler.lua")
dofile(arg[1])
local P = "christmas_01_"
local parts = { "a", "b", "c", "d", "e" }
for i, p in ipairs(parts) do       -- add the clips if this catalog was built before they existed
    local id = P .. p
    if not SRS_Catalog.clips[id] then
        local t = { category = i == 1 and "event" or "longform" }
        if i == 1 then t.event = "christmas"; t.days = { min = 3 } else t.after = P .. parts[i - 1] end
        if i == #parts then t.lead = true end
        SRS_Catalog.clips[id] = { id = id, kind = "dj", ms = 40000, tags = t }
    end
end
local bad = 0
local function check(ok, msg) if not ok then bad = bad + 1; print("FAIL " .. msg) end end
-- run from calendar day c0 for `days`; holiday(t) says whether it is Christmas in real life t game hours in
local function run(seed, c0, h0, days, holiday, name)
    local state = { seed = seed }
    local S, h, aired, want = SRS_Scheduler.new(SRS_Catalog, state), 0, {}, nil
    while h < days * 24 do
        local abs = c0 * 24 + h0 + h
        local cal, hour = math.floor(abs / 24), abs % 24
        local hol = holiday(h) and "christmas" or nil
        local u = S:next({ cal = cal, day = cal, hour = hour, weather = { clear = true }, season = "summer", power = "on",
                           water = "on", events = {}, holiday = hol, talk = 1, sleepMode = "automation" })
        local id = u.id or ""
        if want then check(id == P .. want, name .. " seed " .. seed .. ": expected part " .. want .. ", got " .. id) end
        want = nil
        local p = id:match("^" .. P .. "(%a)$")
        if p then
            check(cal >= 3, name .. " seed " .. seed .. ": aired before July 12 (cal " .. cal .. ")")
            if p == "a" then
                check(hol, name .. " seed " .. seed .. ": aired when it is not Christmas")
                aired[cal] = (aired[cal] or 0) + 1
                check(aired[cal] == 1, name .. " seed " .. seed .. ": twice on one game day")
            end
            for i = 1, 4 do if parts[i] == p then want = parts[i + 1] end end
            if p == "e" then want = nil end
        end
        h = h + (u.ms or 60000) / 3600000 * 24     -- default day length: one real hour
    end
    local n = 0
    for _ in pairs(aired) do n = n + 1 end
    return n, aired
end
local N = tonumber(arg[2]) or 20
for seed = 1, N do
    check(run(seed, 0, 9, 8, function() return false end, "never") == 0, "aired without Christmas")
    local n, a = run(seed, 0, 9, 8, function() return true end, "from July 9")
    check(n >= 4, "from July 9 seed " .. seed .. ": only " .. n .. " airings"); check(a[3], "not on July 12, seed " .. seed)
    n = run(seed, 40, 9, 3, function(h) return h < 6 end, "short session")
    check(n == 1, "six game hours of Christmas, seed " .. seed .. ": " .. n)
    n = run(seed, 0, 9, 6, function(h) return h < 40 end, "Christmas over before July 12")
    check(n == 0, "stale airing, seed " .. seed)
end
print(bad == 0 and ("CHRISTMAS OK (" .. N .. " seeds)") or (bad .. " failures")); os.exit(bad == 0 and 0 or 1)
