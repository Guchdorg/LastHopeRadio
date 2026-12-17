-- Last Hope Radio: adds a "Last Hope Radio" preset to every radio the player opens (handheld, world, car stereo).
-- Hooks ISRadioWindow:readFromObject, the same entry point vanilla uses for all radio devices, and edits the
-- device's preset list the way RWMChannel's "Add preset" button does (PresetEntry + transmitPresets in MP).
-- Added once per device: if the player deletes it, a flag in the device's mod data stops it coming back.
require "LastHopeRadio/SRS_Config"
require "RadioCom/ISRadioWindow"

local C = SRS_Config
local PRESET_NAME = "Last Hope Radio"
local FLAG = "LHR_presetAdded"

local function stationFreq()
    if SRS_Player and SRS_Player.freq then return SRS_Player.freq() end
    return C.frequency()
end

local function ensurePreset(deviceObject)
    if C.sv().AddRadioPreset == false then return end
    if not deviceObject or not deviceObject.getDeviceData then return end
    local dd = deviceObject:getDeviceData()
    if not dd or dd:getIsTelevision() then return end

    local md = deviceObject.getModData and deviceObject:getModData()
    if md and md[FLAG] then return end

    local freq = stationFreq()
    if freq < dd:getMinChannelRange() or freq > dd:getMaxChannelRange() then return end

    local dp = dd:getDevicePresets()
    local list = dp and dp:getPresets()
    if not list then return end
    for i = 0, list:size() - 1 do
        if list:get(i):getFrequency() == freq then
            if md then md[FLAG] = true end
            return
        end
    end
    if list:size() >= dp:getMaxPresets() then return end

    list:add(PresetEntry.new(PRESET_NAME, freq))
    if isClient() then dd:transmitPresets() end
    if md then md[FLAG] = true end
    C.dlog("added preset " .. freq .. " to " .. tostring(deviceObject))
end

local orig = ISRadioWindow.readFromObject
function ISRadioWindow:readFromObject(player, deviceObject)
    pcall(ensurePreset, deviceObject)
    return orig(self, player, deviceObject)
end
