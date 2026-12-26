-- Last Hope Radio: right-click a radio (placed, on the ground, or in the inventory), or the radio icon on a car's dashboard,
-- for a "Last Hope Radio" menu:
--   Next            skip what is on the air now (for everyone listening)
--   DJ talk         Less / Normal / More            (sandbox TalkAmount)
--   Overnight       Automation / Dead air / Mix     (sandbox OvernightMode)
--   True Music mix  station only .. True Music only (sandbox TrueMusicShare). Without True Music the choice is kept, a
--                   warning says no True Music songs were found, and only the station's songs play until they are.
--   On-screen radio show or hide the radio you carry on the screen (SRS_RadioPanel; for everyone, unless the sandbox has it off)
--   Info            a window with the song counts (station songs, True Music songs per mod), the mix and the DJ options
-- Shown once the station is on the air. Info is for everyone; in multiplayer the rest only for players allowed to change
-- sandbox options (Capability.SandboxOptions), and the server checks again. Choices are kept in the save and win over the sandbox
-- options until those are changed (SRS_Config.opt, SRS_Station.setOption / setMix).
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_InfoWindow"

local C = SRS_Config
local log = C.log

local MIX_CHOICES = { 0, 30, 50, 70, 100 }   -- True Music percent

local function allowed(player)
    if not isClient() then return true end      -- single player
    local ok, yes = pcall(function() return player:getRole():hasCapability(Capability.SandboxOptions) end)
    return ok and yes == true
end

local function current()
    local cur = SRS_Player and SRS_Player.cur
    return cur and cur.ownN and cur or nil
end

-- to the station: over the network in MP, directly in SP (same VM)
local function send(player, command, args)
    if isClient() then
        sendClientCommand(player, C.MODULE, command, args)
    elseif SRS_Station then
        if command == "setMix" and SRS_Station.setMix then SRS_Station.setMix(args.pct)
        elseif command == "setOption" and SRS_Station.setOption then SRS_Station.setOption(args.name, args.v)
        elseif command == "next" and SRS_Station.skip then SRS_Station.skip() end
    end
end

local function onNext(player) send(player, "next", {}) end
local function onOption(player, name, v) send(player, "setOption", { name = name, v = v }) end
local function onMix(player, pct) send(player, "setMix", { pct = pct }) end

-- ---------------------------------------------------------------- info window (SRS_InfoWindow.lua)
local function showInfo(d)
    if d and SRS_InfoWindow then SRS_InfoWindow.show(d) end
end

local function onInfo(player)
    if isClient() then
        sendClientCommand(player, C.MODULE, "info", {})          -- the answer comes back as the "info" server command
    elseif SRS_Station and SRS_Station.info then
        showInfo(SRS_Station.info())
    end
end

Events.OnServerCommand.Add(function(module, command, args)
    if module == C.MODULE and command == "info" then
        local ok, err = pcall(showInfo, args)
        if not ok then log("info window error: " .. tostring(err)) end
    end
end)

SRS_RadioMenu = { allowed = allowed, next = onNext, info = onInfo }   -- used by SRS_RadioPanel

local function mixLabel(pct)
    if pct == 0 then return getText("UI_LastHopeRadio_MixOwnOnly") end
    if pct == 100 then return getText("UI_LastHopeRadio_MixTMOnly") end
    return getText("UI_LastHopeRadio_MixSplit", tostring(100 - pct), tostring(pct))
end

local function addSub(context, parent, title)
    local opt = parent:addOption(title)
    local sub = parent:getNew(parent)
    context:addSubMenu(opt, sub)
    return sub
end

local function addEnum(context, parent, title, name, prefix, n, value, player)
    local sub = addSub(context, parent, title)
    for v = 1, n do
        local o = sub:addOption(getText(prefix .. v), player, onOption, name, v)
        if v == value then sub:setOptionChecked(o, true) end
    end
end

-- `flat`: put the entries straight into `context` (the car dashboard's own right-click menu) instead of a submenu
-- `clicked`: the world objects clicked on. Our functions ignore it; the Viewpoint mod's first-person menu only keeps a submenu
-- when one of its options is given the object looked at, and drops ours without it.
local function addMenu(context, player, flat, clicked)
    local cur = current()
    if not cur then return end
    local menu = flat and context or addSub(context, context, getText("UI_LastHopeRadio_Menu"))
    menu:addOption(getText("UI_LastHopeRadio_Info"), player, onInfo, clicked)
    if SRS_RadioPanel and C.onScreen() ~= 1 and player == getPlayer() then
        local o = menu:addOption(getText("UI_LastHopeRadio_OnScreen"), nil, SRS_RadioPanel.toggle)
        if SRS_RadioPanel.isShown() then menu:setOptionChecked(o, true) end
    end
    if not allowed(player) then return end
    menu:addOption(getText("UI_LastHopeRadio_Next"), player, onNext)
    addEnum(context, menu, getText("UI_LastHopeRadio_TalkMenu"), "TalkAmount", "UI_LastHopeRadio_Talk", 3, cur.talk, player)
    addEnum(context, menu, getText("UI_LastHopeRadio_NightMenu"), "OvernightMode", "UI_LastHopeRadio_Night", 3, cur.night, player)
    local mix = addSub(context, menu, getText("UI_LastHopeRadio_MixMenu"))
    for _, pct in ipairs(MIX_CHOICES) do
        local o = mix:addOption(mixLabel(pct), player, onMix, pct)
        if pct == (cur.tmPct or 0) then mix:setOptionChecked(o, true) end
    end
end

-- Car stereo: right-click the radio icon on the vehicle dashboard (left-click still turns the radio on and off).
local function hookDashboard()
    if not ISVehicleDashboard or ISVehicleDashboard.LHR_hooked then return end
    ISVehicleDashboard.LHR_hooked = true
    local orig = ISVehicleDashboard.createChildren
    function ISVehicleDashboard:createChildren(...)
        orig(self, ...)
        if not self.radioTex then return end
        self.radioTex.onRightMouseUp = function(img, x, y)
            local ok, err = pcall(function()
                local dash = img.target or img.parent
                local veh = dash and dash.vehicle
                if not veh or not veh:getPartById("Radio") or not current() then return end
                local player = getSpecificPlayer(dash.playerNum)
                local context = ISContextMenu.get(dash.playerNum, getMouseX(), getMouseY())
                addMenu(context, player, true)
            end)
            if not ok then log("dashboard radio menu error: " .. tostring(err)) end
            return true
        end
    end
end
pcall(function() require "Vehicles/ISUI/ISVehicleDashboard" end)
hookDashboard()
Events.OnGameStart.Add(hookDashboard)

local function isRadio(o)
    if instanceof(o, "IsoWaveSignal") then return not (o:getDeviceData() and o:getDeviceData():getIsTelevision()) end
    return instanceof(o, "IsoWorldInventoryObject") and instanceof(o:getItem(), "Radio")
end

-- The game hands over only the object under the mouse, often the table, shelf or floor the radio is on. Look at everything
-- on its tile, as the game does for its own Device Options. Only what is on a radio's tile (or is one) is returned.
local function clickedByRadio(worldObjects)
    local found = {}
    for _, o in ipairs(worldObjects) do
        local hit = isRadio(o)
        local sq = not hit and o:getSquare()
        if sq then
            local objs = sq:getObjects()
            for i = 0, objs:size() - 1 do
                if isRadio(objs:get(i)) then hit = true; break end
            end
        end
        if hit then found[#found + 1] = o end
    end
    return found
end

Events.OnFillWorldObjectContextMenu.Add(function(playerNum, context, worldObjects, test)
    if test then return end
    local ok, err = pcall(function()
        local player = getSpecificPlayer(playerNum)
        local clicked = clickedByRadio(worldObjects)
        if #clicked > 0 then
            addMenu(context, player, false, clicked)
            return
        end
        -- on from the start: there may be no radio to right-click, so a closed one can be reopened from anywhere
        if C.onScreen() == 3 and SRS_RadioPanel and player == getPlayer() and not SRS_RadioPanel.isShown() then
            context:addOption(getText("UI_LastHopeRadio_ShowPlayer"), nil, SRS_RadioPanel.toggle)
        end
    end)
    if not ok then log("radio menu error: " .. tostring(err)) end
end)

Events.OnFillInventoryObjectContextMenu.Add(function(playerNum, context, items)
    local ok, err = pcall(function()
        local player = getSpecificPlayer(playerNum)
        for _, v in ipairs(items) do
            local item = v
            if type(v) == "table" and v.items then item = v.items[1] end
            if item and instanceof(item, "Radio") then
                addMenu(context, player)
                return
            end
        end
    end)
    if not ok then log("radio menu error: " .. tostring(err)) end
end)
