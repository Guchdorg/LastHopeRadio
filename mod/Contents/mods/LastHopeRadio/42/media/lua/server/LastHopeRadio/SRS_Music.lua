-- Last Hope Radio: the songs of the player's True Music packs, mixed in with the station's own music (optional; nothing
-- here is needed without True Music). Based on Last Hope Radio: True Music by lilBubby (MIT).
-- Runs where the station runs (SP and the server). Every True Music pack registers its songs in the global table
-- GlobalMusic (key = item type = sound name); True Music Radio plays from the same table.
--   SRS_Music.addSongs(clips) -> count    adds one catalog clip per song to `clips` (tags.source = "truemusic", no segments)
--   SRS_Music.lengthMs(clip)  -> ms | nil real length of a song, read from its .ogg once, then kept
-- Everything is guarded: without GlobalMusic, True Music Radio or New Music nothing is added and nothing fails.
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_Scheduler"

if isClient() then return end

SRS_Music = SRS_Music or {}
local M = SRS_Music
local log, dlog = SRS_Config.log, SRS_Config.dlog

local MIN_MS, MAX_MS = 20000, 12 * 60000   -- outside this it is a jingle or a whole album side, not a song
local HEAD = 64                            -- bytes that cover the Vorbis identification header
local TAILS = { 4608, 12288, 70000 }       -- the last Ogg page is nearly always in the first two; a page is at most 65307

---------------------------------------------------------------------------------------------------
-- Names
---------------------------------------------------------------------------------------------------
local CARRIERS = { "Cassette", "Vinyl", "CD" }
local IS_CARRIER = { cassette = true, vinyl = true, cd = true }

-- "Cassette Artist - Title", "Vinyl - Artist - Title", "01 Title - Artist (CD)" -> the name without the carrier
local function cleanName(name)
    local s = name
    local body, last = string.match(s, "^(.-)%s*%(([^()]*)%)%s*$")
    if body and body ~= "" and IS_CARRIER[string.lower(last)] then s = body end
    for _, w in ipairs(CARRIERS) do
        local rest = string.match(s, "^%s*" .. w .. "[%s%-:]+(.+)$")
        if rest then s = rest; break end
    end
    s = string.match(s, "^0%d[%s%.%-_]+(.+)$") or s      -- album track number
    return string.match(s, "^%s*(.-)%s*$")
end

-- A song whose item has no name: "CassetteSomeBandSomeSong" -> "Some Band Some Song"
local function nameFromKey(key)
    local s = key
    for _, w in ipairs(CARRIERS) do
        s = string.match(s, "^" .. w .. "(.+)$") or string.match(s, "^(.+)" .. w .. "$") or s
    end
    s = string.gsub(s, "(%l)(%u)", "%1 %2")
    return s
end

---------------------------------------------------------------------------------------------------
-- The song list
---------------------------------------------------------------------------------------------------
-- Registered song keys, sorted. With True Music Radio installed its own playlist is used, so its sandbox options
-- (theme songs, holiday songs...) and its in-game blacklist apply here too.
local function songKeys()
    if type(GlobalMusic) ~= "table" then return {} end
    local keys = nil
    if TMRadioServer and TMRadioServer.CreatePlaylist then
        local ok, list = pcall(TMRadioServer.CreatePlaylist)
        if ok and type(list) == "table" then keys = list else log("True Music Radio playlist error: " .. tostring(list)) end
    end
    if not keys then
        keys = {}
        for k in pairs(GlobalMusic) do keys[#keys + 1] = k end
    end
    local banned = {}
    pcall(function()      -- the saved blacklist; True Music Radio itself only loads it once a client asks for it
        if ModData.exists("TMRadioBlacklist") then
            for _, v in pairs(ModData.get("TMRadioBlacklist")) do banned[v] = true end
        end
    end)
    local out = {}
    for _, k in ipairs(keys) do
        if type(k) == "string" and not banned[k] then out[#out + 1] = k end
    end
    return SRS_Scheduler.sort(out)
end

-- song key -> the display name of its item
local function itemNames()
    local names = {}
    local ok, err = pcall(function()
        local items = getScriptManager():getAllItems()
        for i = 0, items:size() - 1 do
            local it = items:get(i)
            local key = it:getName()
            if GlobalMusic[key] then names[key] = it:getDisplayName() end
        end
    end)
    if not ok then log("True Music song names unavailable: " .. tostring(err)) end
    return names
end

-- Album tracks of packs made for New Music: NMTrackCatalog.entries[item] = { tracks = { { sound =, label = }, ... } }.
-- An album's item has no sound of its own, so it is not in songKeys' reach.
local function albumTracks()
    local out = {}
    local ok, err = pcall(function()
        if type(NMTrackCatalog) ~= "table" or type(NMTrackCatalog.entries) ~= "table" then return end
        local items = {}
        for item in pairs(NMTrackCatalog.entries) do items[#items + 1] = tostring(item) end
        for _, item in ipairs(SRS_Scheduler.sort(items)) do
            for _, t in ipairs(NMTrackCatalog.entries[item].tracks or {}) do
                if type(t.sound) == "string" then
                    out[#out + 1] = { key = t.sound, name = t.label ~= t.sound and t.label or nil }
                end
            end
        end
    end)
    if not ok then log("True Music album tracks unavailable: " .. tostring(err)) end
    return out
end

-- Adds a clip per True Music song to `clips` (a clip id that is already there is never replaced). Returns how many.
function M.addSongs(clips)
    local ok, n = pcall(M.addTrueMusic, clips)
    if not ok then log("True Music songs not added: " .. tostring(n)); return 0 end
    return n
end

function M.addTrueMusic(clips)
    local songs, keys = {}, songKeys()
    local names = #keys > 0 and itemNames() or {}
    for _, key in ipairs(keys) do songs[#songs + 1] = { key = key, name = names[key] } end
    for _, t in ipairs(albumTracks()) do songs[#songs + 1] = t end
    if #songs == 0 then return 0 end
    local seenFile, seenName = {}, {}
    local n, noSound, copies, own = 0, 0, 0, 0
    for _, song in ipairs(songs) do
        local key, name = song.key, song.name
        -- isKnownSound first: getSound() invents an entry for an unknown name
        local file = nil
        if not clips[key] and GameSounds.isKnownSound(key) then
            file = GameSounds.getSound(key):getRandomClip():getFile()
        end
        if clips[key] then
            copies = copies + 1
        elseif file and string.find(string.lower(file), "media/music/", 1, true) then
            own = own + 1                           -- the game's soundtrack on a cassette: horde and death music is no radio song
        elseif not file or file == "" then
            noSound = noSound + 1
        else
            local title = (name and name ~= "") and cleanName(name) or nameFromKey(key)
            local same = string.gsub(string.lower(title), "[%s%p]", "")
            if same == "" then same = key end
            local lfile = string.lower(file)
            if seenFile[lfile] or seenName[same] then
                copies = copies + 1                 -- the same song on cassette, vinyl and CD counts once
            else
                seenFile[lfile], seenName[same] = true, true
                local artist = string.match(title, "^(.-)%s+%-%s+.+$")
                clips[key] = { id = key, kind = "song", file = file,
                               tags = { title = title, artist = artist and string.lower(artist) or nil, source = "truemusic" } }
                n = n + 1
            end
        end
    end
    log("True Music: " .. n .. " songs (" .. copies .. " duplicate copies and " .. noSound .. " items without a song file left out" .. (own > 0 and ", and " .. own .. " pieces of the game's own soundtrack" or "") .. ")")
    return n
end

---------------------------------------------------------------------------------------------------
-- Song length. The station runs on a clock (a dedicated server cannot hear a song end), so it needs the real length.
-- An Ogg Vorbis file gives it: sample rate in the first page, total samples in the last page's granule position.
---------------------------------------------------------------------------------------------------
local function u32(b, i) return b[i] + b[i + 1] * 256 + b[i + 2] * 65536 + b[i + 3] * 16777216 end
local function isPage(b, i) return b[i] == 79 and b[i + 1] == 103 and b[i + 2] == 103 and b[i + 3] == 83 end   -- "OggS"

local POW = { 16777216, 65536, 256, 1 }

local function readOgg(path, tail)
    local f = getGameFilesInput(path)
    if not f then return nil, "file not found" end
    local size = f:available()
    if size < 4096 then return nil, "file too small" end
    local b = {}
    for i = 1, HEAD do b[i] = f:readUnsignedByte() end
    local p = 28 + b[27]                                                  -- first packet, after the segment table
    if not isPage(b, 1) or b[p] ~= 1 or b[p + 1] ~= 118 then return nil, "not an Ogg Vorbis file" end
    local rate = u32(b, p + 12)
    if rate <= 0 then return nil, "bad sample rate" end
    local n = math.min(tail, size - HEAD)
    f:skipBytes(size - HEAD - n)
    -- Read four bytes per call: calls into Java are what costs time here.
    local w, count = {}, math.floor(n / 4)
    for i = 1, count do
        local v = f:readInt()
        w[i] = v < 0 and v + 4294967296 or v
    end
    local function at(k)                                                  -- byte k of the tail, from 0
        return math.floor(w[math.floor(k / 4) + 1] / POW[k % 4 + 1]) % 256
    end
    for i = count - 1, 1, -1 do                                           -- "OggS" starts in word i, at any of its 4 bytes
        local v, nx, off = w[i], w[i + 1], nil
        if v == 1332176723 then off = 0
        elseif v % 256 == 79 and math.floor(nx / 256) == 6776659 then off = 3
        elseif v % 65536 == 20327 and math.floor(nx / 65536) == 26451 then off = 2
        elseif v % 16777216 == 5203815 and math.floor(nx / 16777216) == 83 then off = 1 end
        local k = off and (i - 1) * 4 + off
        if k and k + 13 < count * 4 then
            local lo = at(k + 6) + at(k + 7) * 256 + at(k + 8) * 65536 + at(k + 9) * 16777216
            local hi = at(k + 10) + at(k + 11) * 256 + at(k + 12) * 65536 + at(k + 13) * 16777216
            if hi < 65536 then return math.floor((hi * 4294967296 + lo) * 1000 / rate) end   -- else -1: no packet ends here
        end
    end
    return nil, "no last page"
end

function M.oggMs(path)
    local ms, why
    for _, tail in ipairs(TAILS) do
        local ok, a, b = pcall(readOgg, path, tail)
        pcall(endFileInput)
        if ok then ms, why = a, b else ms, why = nil, a end
        if ms or why ~= "no last page" then break end
    end
    return ms, why
end

-- A song never changes length, so each file is measured once, ever. LastHopeRadio_songs.txt (in Zomboid/Lua, or this mod's
-- mod_storage folder) keeps the lengths for every save: one "<ms> <file>" line per song.
local DB_FILE = "LastHopeRadio_songs.txt"
local known = nil

function M.lengths()
    if known then return known end
    known = {}
    local ok, err = pcall(function()
        local r = getFileReader(DB_FILE, true)
        if not r then return end
        local line = r:readLine()
        while line do
            local ms, file = string.match(line, "^(%d+) (.+)$")
            if ms then known[file] = tonumber(ms) end
            line = r:readLine()
        end
        r:close()
    end)
    if not ok then log("song lengths not read: " .. tostring(err)) end
    return known
end

local function saveLength(file, ms)
    local ok, err = pcall(function()
        local w = getFileWriter(DB_FILE, true, true)      -- create, append
        w:write(string.format("%d", ms) .. " " .. file .. "\n")
        w:close()
    end)
    if not ok then log("song length not saved: " .. tostring(err)) end
end

-- The catalog.songMs hook: the length of a True Music song, or nil (the scheduler then drops the song).
function M.lengthMs(clip)
    if clip.ms then return clip.ms end
    local ms, why = nil, nil
    local ok, err = pcall(function()
        local db = M.lengths()
        ms = db[clip.file]
        if not ms then
            ms, why = M.oggMs(clip.file)
            if ms then db[clip.file] = ms; saveLength(clip.file, ms) end
        end
    end)
    if not ok then ms, why = nil, err end
    if ms and (ms < MIN_MS or ms > MAX_MS) then ms, why = nil, "length " .. math.floor(ms / 1000) .. " s" end
    if not ms then
        log("True Music song left out: " .. tostring(clip.id) .. " (" .. tostring(why) .. ")")
        return nil
    end
    dlog("song length " .. clip.id .. " = " .. ms .. " ms")
    clip.ms = ms
    return ms
end
