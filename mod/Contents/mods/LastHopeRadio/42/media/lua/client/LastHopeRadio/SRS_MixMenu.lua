-- Last Hope Radio: right-click a radio (on the ground, placed, or in the inventory) to set the True Music mix.
-- Shown on every radio once the station is on the air, with or without True Music: without it the choice is kept, a
-- warning says no True Music songs were found, and only the station's songs play until they are. In multiplayer only players allowed to change sandbox options
-- (Capability.SandboxOptions) see it; the server checks again. The choice is kept in the save and wins over the
-- sandbox option until the sandbox option itself is changed (see SRS_Station.setMix / effectiveShare).
require "LastHopeRadio/SRS_Config"

local C = SRS_Config
local log = C.log

local CHOICES = { 0, 30, 50, 70, 100 }   -- True Music percent

local function allowed(player)
    if not isClient() then return true end      -- single player
    local ok, yes = pcall(function() return player:getRole():hasCapability(Capability.SandboxOptions) end)
    return ok and yes == true
end

local function current()
    local cur = SRS_Player and SRS_Player.cur
    return cur and cur.ownN and cur or nil
end

local function setMix(player, pct)
    if isClient() then
        sendClientCommand(player, C.MODULE, "setMix", { pct = pct })
    elseif SRS_Station and SRS_Station.setMix then
        SRS_Station.setMix(pct)                  -- SP: same VM
    end
end

local function label(pct)
    local own = 100 - pct
    if pct == 0 then return getText("UI_LastHopeRadio_MixOwnOnly") end
    if pct == 100 then return getText("UI_LastHopeRadio_MixTMOnly") end
    return getText("UI_LastHopeRadio_MixSplit", tostring(own), tostring(pct))
end

local function addMenu(context, player)
    local cur = current()
    if not cur or not allowed(player) then return end
    local opt = context:addOption(getText("UI_LastHopeRadio_MixMenu"))
    local sub = context:getNew(context)
    context:addSubMenu(opt, sub)
    for _, pct in ipairs(CHOICES) do
        local o = sub:addOption(label(pct), player, setMix, pct)
        if pct == (cur.tmPct or 0) then sub:setOptionChecked(o, true) end
    end
end

Events.OnFillWorldObjectContextMenu.Add(function(playerNum, context, worldObjects, test)
    if test then return end
    local ok, err = pcall(function()
        local player = getSpecificPlayer(playerNum)
        for _, o in ipairs(worldObjects) do
            if (instanceof(o, "IsoWaveSignal") and not (o:getDeviceData() and o:getDeviceData():getIsTelevision())) or (instanceof(o, "IsoWorldInventoryObject") and instanceof(o:getItem(), "Radio")) then
                addMenu(context, player)
                return
            end
        end
    end)
    if not ok then log("mix menu error: " .. tostring(err)) end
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
    if not ok then log("mix menu error: " .. tostring(err)) end
end)
