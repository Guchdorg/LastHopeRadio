-- On-screen radio (SRS_RadioPanel, SRS_Player) against a stub of the game.
-- Run from the repo root: luajit pipeline/sim_schedule/panel_test.lua
local ROOT = "mod/Contents/mods/LastHopeRadio/42/media/lua/"
local fails, n = 0, 0
local function check(name, ok, extra)
    n = n + 1
    if not ok then fails = fails + 1 end
    print((ok and "ok    " or "FAIL  ") .. name .. (ok and "" or ("  " .. tostring(extra))))
end
local realRequire = require
local loaded = {}
function require(m)
    if m:match("^LastHopeRadio/") and not loaded[m] then
        loaded[m] = true
        if m == "LastHopeRadio/SRS_Catalog" then
            SRS_Catalog = { clips = {
                s1 = { kind = "song", ms = 60000, tags = { title = "Iron Road", artist_name = "Rust County Line" },
                       segments = { { sound = "S1a", ms = 30000 }, { sound = "S1b", ms = 30000 } }, lines = { { ms = 0, text = "[img=music] la la [img=music]" }, { ms = 31000, text = "second" } } },
                d1 = { kind = "dj", ms = 20000, sound = "D1", tags = {}, lines = { { ms = 0, text = "This is a rather long line from Milo that will have to be wrapped over two rows of the panel and then cut" } } } } }
            return
        end
        for _, d in ipairs({ "shared/", "client/" }) do
            local f = io.open(ROOT .. d .. m .. ".lua")
            if f then f:close(); dofile(ROOT .. d .. m .. ".lua"); return end
        end
    end
end
local handlers = {}
Events = setmetatable({}, { __index = function(t, k)
    handlers[k] = {}
    t[k] = { Add = function(f) table.insert(handlers[k], f) end }
    return t[k]
end })
local function fire(k, ...) for _, f in ipairs(handlers[k] or {}) do f(...) end end
local now = 1000
function getTimestampMs() return now end
function isGamePaused() return false end
function isClient() return false end
function isServer() return false end
function instanceof(o, c) return type(o) == "table" and o.class == c end
local strings = io.open(ROOT .. "shared/Translate/EN/UI.json"):read("*a")
local missing = {}
function getText(k, a, b)
    local v = strings:match('"' .. k .. '": "(.-)"')
    if not v then missing[k] = true; return k end
    return (v:gsub("%%1", tostring(a or "")):gsub("%%2", tostring(b or "")):gsub("%%%%", "%%"))
end
Keyboard = { KEY_NONE = 0, KEY_F7 = 65, KEY_F9 = 67, KEY_LSHIFT = 42, KEY_RSHIFT = 54 }
UIFont = { Small = 1, Medium = 2 }
SandboxVars = { LastHopeRadio = {} }
local sb = SandboxVars.LastHopeRadio
function getTextManager() return { MeasureStringX = function(_, _, s) return #s * 7 end, getFontFromEnum = function() return { getLineHeight = function() return 16 end } end } end
local musicVol = 1
function getSoundManager() return { setMusicVolume = function(_, v) musicVol = v end } end
function getCore() return { getScreenWidth = function() return 1920 end, getScreenHeight = function() return 1080 end, getOptionMusicVolume = function() return 10 end } end
local worldObjs = {}
function getCell() return { getGridSquare = function(_, x, y, z)
    for _, o in ipairs(worldObjs) do if o.x == x and o.y == y and o.z == z then return o.sq end end
end } end
-- ui stubs
local function class(base) local c = {}; c.__index = c; return setmetatable(c, { __index = base }) end
ISPanel = class()
function ISPanel:derive() local c = class(self); return c end
function ISPanel:new(x, y, w, h) return { x = x, y = y, width = w, height = h } end
for _, m in ipairs({ "initialise", "instantiate", "createChildren", "prerender", "render", "addChild", "addToUIManager", "removeFromUIManager", "setVisible", "drawText", "drawTextRight" }) do ISPanel[m] = function() end end
function ISPanel:instantiate() if self.createChildren then self:createChildren() end end
function ISPanel:getX() return self.x end
function ISPanel:getY() return self.y end
function ISPanel:setX(v) self.x = v end
function ISPanel:setY(v) self.y = v end
function ISPanel:getWidth() return self.width end
function ISPanel:getHeight() return self.height end
function ISPanel:setWidth(v) self.width = v end
function ISPanel:setHeight(v) self.height = v end
ISButton = class(ISPanel)
function ISButton:new(x, y, w, h, title, target, fn) return setmetatable({ x = x, y = y, width = w, height = h, title = title, target = target, fn = fn, enable = true }, ISButton) end
function ISButton:setTitle(t) self.title = t end
function ISButton:setEnable(b) self.enable = b end
function ISButton:click() if self.enable then self.fn(self.target) end end
PZAPI = { ModOptions = { create = function() return { addKeyBind = function() return { getValue = function() return 38 end } end } end } }
local actions = {}
ISRadioAction = { new = function(_, mode, p, dev, v) return { mode = mode, dev = dev, v = v } end }
ISTimedActionQueue = { add = function(a) actions[#actions + 1] = a end }
luautils = { walkAdj = function() return true end }
-- sound stubs. `strict`: a character's emitter only takes an IsoObject, a radio's gets a square here
local function emitter(wantObj)
    local e = { playing = {}, vol = {}, h = 0, log = {} }
    function e:playSoundImpl(name, at)
        assert(at and (at.class == "IsoPlayer") == wantObj, "wrong argument for this emitter")
        self.h = self.h + 1; self.playing[self.h] = name; self.log[#self.log + 1] = name; return self.h
    end
    function e:isPlaying(h) return self.playing[h] ~= nil end
    function e:stopSound(h) self.playing[h] = nil end
    function e:stopSoundByName() end
    function e:setVolume(h, v) self.vol[h] = v end
    function e:setPos() end
    function e:heard() for h, s in pairs(self.playing) do if (self.vol[h] or 1) > 0 then return s, self.vol[h] end end end
    return e
end
-- the world's emitters: what the placed radios are heard on
local worldEms = {}
function getWorld() return { getFreeEmitter = function() local e = emitter(false); worldEms[#worldEms + 1] = e; return e end } end
local function worldPlays(audible)
    for _, e in ipairs(worldEms) do for h, s in pairs(e.playing) do if not audible or (e.vol[h] or 1) > 0 then return s, h, e end end end
end
local function newPlayer(x)
    local p = { class = "IsoPlayer", x = x, em = emitter(true), md = {}, dead = false }
    function p:getX() return self.x end
    function p:getY() return 0 end
    function p:getZ() return 0 end
    function p:getEmitter() return self.em end
    function p:getModData() return self.md end
    function p:isDead() return self.dead end
    function p:getVehicle() end
    function p:getPrimaryHandItem() end
    function p:getSecondaryHandItem() end
    function p:getSquare() return { getX = function() return x end } end
    function p:getInventory() return { getItems = function() return { size = function() return 0 end } end } end
    return p
end
local player = newPlayer(0)
function getPlayer() return player end
function getSpecificPlayer(i) return i == 0 and player or nil end
local function placedRadio(x)
    local sq = { getX = function() return x end, getY = function() return 0 end, getZ = function() return 0 end }
    local o = { class = "IsoWaveSignal", x = x, y = 0, z = 0, sq = sq, getSquare = function() return sq end }
    function o:AddDeviceText() end
    sq.getObjects = function() return { size = function() return 1 end, get = function() return o end } end
    local dd = { on = true, ch = 100400, vol = 0.6, em = emitter(false) }
    function dd:getIsTurnedOn() return self.on end
    function dd:getChannel() return self.ch end
    function dd:canBePoweredHere() return true end
    function dd:getPower() return 1 end
    function dd:getDeviceVolume() return self.vol end
    function dd:getDeviceVolumeRange() return 15 end
    function dd:getEmitter() return self.em end
    function dd:getParent() return o end
    function dd:doReceiveSignal() end
    for _, m in ipairs({ "getIsTelevision", "isVehicleDevice", "isInventoryDevice", "isEmergencyBroadcast" }) do dd[m] = function() return false end end
    function o:getDeviceData() return dd end
    worldObjs[#worldObjs + 1] = o
    return dd
end
local skipped = 0
SRS_Station = { skip = function() skipped = skipped + 1 end, info = function() end, snapshot = function() end }
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_RadioPanel"
local P, W = SRS_Player, SRS_RadioPanel
local function run(ms)
    for _ = 1, ms / 50 do
        now = now + 50
        fire("OnTickEvenPaused"); fire("OnTick")
        if W.instance then W.instance:prerender(); W.instance:render() end
    end
end
local seq = 0
local function air(id, kind, seg, ms, el) seq = seq + 1; P.onNow({ seq = seq, id = id, kind = kind, seg = seg, ms = ms, elapsedMs = el or 0, freq = 100400, ownN = 1708 }) end
fire("OnGameStart")

print("-- the right-click menu")
local function menuFor(objs)
    local m = { opts = {}, checked = {} }
    function m:addOption(t, a, f, b, c) local o = { t = t, a = a, f = f, b = b, c = c }; self.opts[#self.opts + 1] = o; return o end
    function m:getNew() local x = setmetatable({ opts = self.opts }, { __index = m }); return x end
    function m:addSubMenu() end
    function m:setOptionChecked(o, v) o.checked = v end
    fire("OnFillWorldObjectContextMenu", 0, m, objs)
    for _, o in ipairs(m.opts) do m[o.t] = o end
    return m
end
local r = placedRadio(3); r.on = false; player.x = 60
local radioObj = r:getParent()
air("s1", "song", 1, 30000, 5000); run(500)
check("nothing on screen by default", not W.isShown() and not W.instance)
sb.OnScreenRadio = 1
check("sandbox off: not in the menu", menuFor({ radioObj })["On-screen radio"] == nil)
fire("OnKeyPressed", 38); run(200); check("sandbox off: key does nothing", W.instance == nil)
sb.OnScreenRadio = nil
check("no entry on bare ground", #menuFor({}).opts == 0)
local o = menuFor({ radioObj })["On-screen radio"]
check("in a radio's menu, unchecked", o ~= nil and not o.checked)
o.f(o.a); run(500)
check("one click: up and switched on, no radio near", W.instance ~= nil and P.virtual.on)
check("checked now", menuFor({ radioObj })["On-screen radio"].checked)
check("waits for the next segment", W.instance.status == "tuning" and player.em:heard() == nil, W.instance.status)
air("s1", "song", 2, 30000); run(500)
check("title and artist", W.instance.top == "Iron Road" and W.instance.sub == "Rust County Line", W.instance.top)
W.instance.next:click(); check("next", skipped == 1)
W.instance.power:click(); run(200)
check("turn off: silent, still on screen", player.em:heard() == nil and W.instance.status == "off" and W.instance.power.title == "Turn on")
W.instance.power:click(); run(500)
air("d1", "dj", 0, 20000); run(1000)
local s, v = player.em:heard()
check("plays on the player", s == "D1" and v == 1.0, tostring(s) .. " " .. tostring(v))
check("caption wrapped to 2 rows", #W.instance.caption == 2, #W.instance.caption)
run(3000); check("game music ducked", musicVol < 0.2, musicVol)
W.instance.quieter:click(); run(100)
check("volume is immediate", select(2, player.em:heard()) == 0.8)
air("s1", "song", 1, 30000); run(500)
check("next unit follows", player.em:heard() == "S1a")
run(2000)   -- past the join window, so the real radio has to wait
print("-- hand-over")
r.on = true; player.x = 0; run(3000)
check("real radio nearby still tuning: on-screen keeps playing", player.em:heard() == "S1a")
air("s1", "song", 2, 30000); run(500)
check("real radio takes over", worldPlays(true) == "S1b" and player.em:heard() == nil)
check("panel says so", W.instance.status == "elsewhere", W.instance.status)
player.x = 60; run(3000)
check("back at once when out of range", player.em:heard() == "S1b" and W.instance.status == "playing", W.instance.status)
print("-- out of range and back")
-- like the game: past 16 tiles the radio's emitter and all on it is gone, nearer there is a new one
local function go(x) player.x = x; if math.abs(x - 3) > 16 then r.em = nil else r.em = r.em or emitter(false) end end
local function song() seq = seq + 1; P.onNow({ seq = seq, id = "TM1", kind = "song", whole = true, title = "T", seg = 0, ms = 400000, elapsedMs = 0, freq = 100400 }) end
GameSounds = { isKnownSound = function() return true end }
go(0); song(); run(1000)
local s0, h0, e0 = worldPlays(true)
check("whole song plays on the radio", s0 == "TM1", s0)
go(17); run(1000); check("14 tiles: quieter, same playback", select(2, worldPlays(true)) == h0 and e0.vol[h0] < 0.6 and e0.vol[h0] > 0, e0.vol[h0])
go(60); run(60000)
check("away: silent, still running", worldPlays(true) == nil and worldPlays() == "TM1")
go(0); run(1000)
local s1, h1, e1 = worldPlays(true)
check("back after a minute: same playback, not from the top", s1 == "TM1" and h1 == h0 and e1 == e0)
go(60); run(119000); check("still kept at 1:59", worldPlays() == "TM1")
run(3000); check("given up after 2 minutes", worldPlays() == nil)
go(0); run(3000); check("then it starts again", worldPlays(true) == "TM1")
go(60); run(5000); r.on = false; run(200); check("switched off while away: stops", worldPlays() == nil); r.on = true
go(0); air("s1", "song", 1, 30000); run(500); go(60); run(20000); air("s1", "song", 2, 30000); run(10000)
check("our song: next segment runs silently", worldPlays() == "S1b" and worldPlays(true) == nil)
go(0); run(500); check("our song: heard at once on return", worldPlays(true) == "S1b")
go(60); run(5000)
local obj = r:getParent(); local r2 = placedRadio(3); table.remove(worldObjs)   -- area reloaded: new object, new DeviceData
local obj2 = r2:getParent(); for i, o in ipairs(worldObjs) do if o == obj then worldObjs[i] = obj2 end end
r2.em = nil; run(1000); player.x = 0; r2.em = emitter(false); run(500)
check("area reloaded: carries on", worldPlays(true) == "S1b")
obj2.sq.getObjects = function() return { size = function() return 0 end } end   -- an empty square
run(3000); check("radio picked up: stops", worldPlays() == nil)
player.x = 60; air("s1", "song", 2, 30000); run(500)
print("-- closing, saving, dying")
W.instance.closeBtn:click(); run(200)
check("closing stops the sound", player.em:heard() == nil and not W.instance)
check("saved with the character", player.md.LastHopeRadioPanel.shown == false and player.md.LastHopeRadioPanel.vol == 0.4)
W.toggle(); run(200)
player.dead = true; run(200)
check("death: panel and sound gone", W.instance == nil and player.em:heard() == nil)
player = newPlayer(60); run(500)
check("new character keeps the settings", W.instance ~= nil and P.virtual.on and P.virtual.vol == 0.4)
air("s1", "song", 1, 30000); run(300)
check("plays on the new character", player.em:heard() == "S1a")
sb.OnScreenRadio = 1; run(300)
check("sandbox switched off: gone", player.em:heard() == nil and W.instance == nil)
print("-- on from the start")
fire("OnMainMenuEnter"); sb.OnScreenRadio = 3; player = newPlayer(60); run(200)
air("s1", "song", 1, 30000); run(300)
check("up and playing by itself", W.instance ~= nil and player.em:heard() == "S1a")
W.instance.closeBtn:click(); run(200)
local again = menuFor({})["Show on-screen radio"]
check("closed: can be reopened from the ground menu", again ~= nil)
again.f(again.a); run(200); check("reopened", W.instance ~= nil and P.virtual.on)
local ms = {}; for k in pairs(missing) do ms[#ms + 1] = k end
check("all texts exist", #ms == 0, table.concat(ms, " "))
print(n - fails .. " of " .. n .. " passed"); os.exit(fails == 0 and 0 or 1)
