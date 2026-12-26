-- Does the "Last Hope Radio" submenu survive the Viewpoint mod's first-person interaction menu?
-- Runs our real SRS_RadioMenu.lua through Viewpoint's real filter (its installed Viewpoint_Interact.lua), with a stubbed game.
-- luajit pipeline/sim_schedule/viewpoint_menu_test.lua [SRS_RadioMenu.lua]      (from the repo root)
local MENU = arg[1] or "mod/Contents/mods/LastHopeRadio/42/media/lua/client/LastHopeRadio/SRS_RadioMenu.lua"
local VP = os.getenv("HOME") .. "/.local/share/Steam/steamapps/workshop/content/108600/3809306528/mods/Viewpoint/42/media/lua/client/"
local fails = 0
local function check(name, ok) print((ok and "ok    " or "FAIL  ") .. name); if not ok then fails = fails + 1 end end

local handlers = {}
Events = setmetatable({}, { __index = function(t, k)
    local e = { Add = function(f) handlers[k] = f end }; rawset(t, k, e); return e end })
local player = { cls = "IsoGameCharacter" }
function instanceof(o, c)
    if type(o) ~= "table" or not o.cls then return false end
    return o.cls == c or (c == "IsoWaveSignal" and o.cls == "IsoRadio")
        or (c == "IsoObject" and (o.cls == "IsoRadio" or o.cls == "IsoWorldInventoryObject"))
end
function getText(k, ...) return k end
function getPlayer() return player end
function getSpecificPlayer() return player end
function getTexture() return nil end
function isClient() return true end
Capability = { SandboxOptions = 1 }
local admin = false
function player:getRole() return { hasCapability = function() return admin end } end
local sent = {}
function sendClientCommand(_, _, cmd, args) sent[#sent + 1] = { cmd, args } end
local errors = {}
local mode, toggled = 2, 0
SRS_Config = { MODULE = "LastHopeRadio", log = function(m) errors[#errors + 1] = m end, onScreen = function() return mode end }
SRS_Player = { cur = { ownN = 10, talk = 2, night = 1, tmPct = 0 } }
SRS_RadioPanel = { toggle = function() toggled = toggled + 1 end, isShown = function() return false end }
SRS_InfoWindow = { show = function() end }
ISWorldObjectContextMenu, ISContextMenu = {}, {}
require = function() end

local Menu = {}; Menu.__index = Menu
local function newMenu() return setmetatable({ options = {}, numOptions = 1, subs = {} }, Menu) end
function Menu:addOption(name, target, onSelect, ...)
    local p = { ... }
    local o = { name = name, target = target, onSelect = onSelect }
    for i = 1, 10 do o["param" .. i] = p[i] end
    self.options[self.numOptions] = o; self.numOptions = self.numOptions + 1
    return o
end
function Menu:getNew() local m = newMenu(); m.subs = self.subs; return m end
function Menu:addSubMenu(opt, sub) self.subs[#self.subs + 1] = sub; opt.subOption = #self.subs end
function Menu:getSubMenu(n) return self.subs[n] end
function Menu:isEmpty() return self.numOptions == 1 end
function Menu:setOptionChecked() end

dofile(MENU)
dofile(VP .. "Viewpoint_Interact.lua")

local function look(object, worldobjects)
    local ctx = newMenu()
    handlers.OnFillWorldObjectContextMenu(0, ctx, worldobjects, false)
    local out = {}
    ViewpointInteract.collect(ctx, 0, nil, out, { skip = {}, own = {}, first = {}, rank = {}, object = object, worldobjects = worldobjects })
    local byName = {}
    for _, a in ipairs(out) do byName[a.name] = a end
    return out, byName, ctx
end
local function radio(tv)
    return { cls = "IsoRadio", getDeviceData = function() return { getIsTelevision = function() return tv end } end, getSquare = function() end }
end
-- puts the objects on one tile
local function tile(...)
    local list = { ... }
    local sq = { getObjects = function() return { size = function() return #list end, get = function(_, i) return list[i + 1] end } end }
    for _, o in ipairs(list) do o.getSquare = function() return sq end end
    return ...
end

local r = radio(false)
local out, by, ctx = look(r, { r })
check("placed radio: the normal menu has our submenu", ctx.numOptions == 2)
check("placed radio: Viewpoint shows Info", by.UI_LastHopeRadio_Info ~= nil)
check("placed radio: Viewpoint shows On-screen radio", by.UI_LastHopeRadio_OnScreen ~= nil)
check("a normal player gets no admin entries", #out <= 2)
for _, a in ipairs(out) do a.fn(unpack(a.args, 1, a.n)) end
check("running them works: info asked, panel toggled once", #sent == 1 and sent[1][1] == "info" and toggled == 1)

local w = { cls = "IsoWorldInventoryObject", getItem = function() return { cls = "Radio" } end }
out, by = look(w, { w })
check("dropped radio: Viewpoint shows On-screen radio", by.UI_LastHopeRadio_OnScreen ~= nil)

admin = true
out, by = look(r, { r })
check("an admin also gets Next", by.UI_LastHopeRadio_Next ~= nil)
check("an admin also gets the nested choices", #out == 2 + 1 + 3 + 3 + 5)
sent = {}
for _, a in ipairs(out) do if a.name:find("Night2") then a.fn(unpack(a.args, 1, a.n)) end end
check("a nested choice sends the right option", #sent == 1 and sent[1][1] == "setOption" and sent[1][2].name == "OvernightMode" and sent[1][2].v == 2)

local tv = radio(true)
out, by, ctx = look(tv, { tv })
check("a television still gets no menu", ctx.numOptions == 1)
local r2 = radio(false)
out, by, ctx = look(r2, { r, r2 })
check("two radios on a square: one submenu, kept for either", ctx.numOptions == 2 and by.UI_LastHopeRadio_OnScreen ~= nil)
local tbl = tile({ cls = "IsoObject" }, radio(false))
out, by, ctx = look(tbl, { tbl })
check("the table under a radio: the normal menu has our submenu", ctx.numOptions == 2)
check("the table under a radio: Viewpoint shows On-screen radio", by.UI_LastHopeRadio_OnScreen ~= nil)
local floor = tile({ cls = "IsoObject" }, { cls = "IsoWorldInventoryObject", getItem = function() return { cls = "Radio" } end })
out, by, ctx = look(floor, { floor })
check("the floor under a dropped radio: On-screen radio in both", ctx.numOptions == 2 and by.UI_LastHopeRadio_OnScreen ~= nil)
local bare = tile({ cls = "IsoObject" }, { cls = "IsoObject" })
out, by, ctx = look(bare, { bare })
check("a table without a radio gets no menu", ctx.numOptions == 1)
local tvt = tile({ cls = "IsoObject" }, radio(true))
out, by, ctx = look(tvt, { tvt })
check("a table with only a television gets no menu", ctx.numOptions == 1)
local nosq = { cls = "IsoObject", getSquare = function() end }
out, by, ctx = look(nosq, { nosq })
check("an object without a tile is fine", ctx.numOptions == 1)
check("no menu errors logged", #errors == 0)
for _, e in ipairs(errors) do print(e) end
print(fails == 0 and "ALL PASSED" or (fails .. " FAILED"))
os.exit(fails == 0 and 0 or 1)
