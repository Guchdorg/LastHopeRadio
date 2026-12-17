-- SurvivorRadioSpike station (runs in SP and on a dedicated server, never on an MP client).
require "SurvivorRadioSpike/SRS_Catalog"

if isClient() then return end

SRS_Station = SRS_Station or {}
local S = SRS_Station

local MODULE = "SurvivorRadioSpike"
local FREQ = 100400
local UUID = "SURVIVOR-RADIO-1004"
local EMRG_UUID = "EMRG-711984"

local function log(msg) print("[SRS] [station] " .. tostring(msg)) end

local function nowMs()
    if getTimestampMs then return getTimestampMs() end
    return 0
end

-- state
S.seq = 0
S.idx = 0          -- playlist index
S.seg = 0          -- segment index (1-based) inside a segmented item, else 0
S.startedMs = 0
S.curId = nil      -- clip id currently scheduled (segment id for segmented songs)
S.curMs = 0
S.curItem = nil
S.lastCheck = 0

-- 1. register the channel + keep the emergency channel off 100400
if DynamicRadio and DynamicRadio.channels then
    local found = false
    for _, c in ipairs(DynamicRadio.channels) do
        if c.uuid == EMRG_UUID and type(c.freq) == "table" then
            c.freq = {88000, 100200}
            log("narrowed emergency channel range to 88000..100200")
        end
        if c.uuid == UUID then found = true end
    end
    if not found then
        table.insert(DynamicRadio.channels, {
            name = "Survivor Radio", freq = FREQ, category = "Radio",
            uuid = UUID, register = true,
        })
        log("registered channel at " .. FREQ)
    end
else
    log("ERROR: DynamicRadio.channels not found")
end

local function checkCollision()
    local ok, err = pcall(function()
        local e = DynamicRadio.cache[EMRG_UUID]
        local s = DynamicRadio.cache[UUID]
        log("emergency freq=" .. tostring(e and e:GetFrequency()) .. " survivor freq=" .. tostring(s and s:GetFrequency()))
        if e and e:GetFrequency() == FREQ then
            log("WARNING: emergency channel collided with 100400 (old save?). Survivor Radio will be dropped.")
        end
    end)
    if not ok then log("collision check error: " .. tostring(err)) end
end
if Events.OnLoadRadioScripts then
    -- vanilla handler was added earlier, so by now the cache is filled
    Events.OnLoadRadioScripts.Add(function() checkCollision() end)
end

-- 2. unit selection
local function setUnit()
    local itemId = SRS_Catalog.playlist[S.idx]
    local item = SRS_Catalog.items[itemId]
    S.curItem = itemId
    if #item.segments > 0 then
        S.curId = item.segments[S.seg]
    else
        S.curId = itemId
    end
    S.curMs = SRS_Catalog.clips[S.curId].ms
end

function S.snapshot()
    return {seq = S.seq, id = S.curId, item = S.curItem, seg = S.seg,
            elapsedMs = nowMs() - S.startedMs, durMs = S.curMs}
end

local function airLine(text)
    local ok, err = pcall(function()
        local ch = DynamicRadio.cache[UUID]
        if not ch then log("no cached channel, cannot air line"); return end
        local bc = RadioBroadCast.new("SRS-" .. tostring(S.seq), -1, -1)
        bc:AddRadioLine(RadioLine.new(text, 0.6, 1.0, 0.6))
        ch:setAiringBroadcast(bc)
    end)
    if not ok then log("airLine error: " .. tostring(err)) end
end

local function announce()
    local args = S.snapshot()
    if isServer() then
        local ok, err = pcall(sendServerCommand, MODULE, "now", args)
        if not ok then log("sendServerCommand error: " .. tostring(err)) end
    elseif SRS and SRS.onNow then
        SRS.onNow(args)
    end
end

local function startUnit()
    S.seq = S.seq + 1
    S.startedMs = nowMs()
    setUnit()
    log("seq=" .. S.seq .. " id=" .. tostring(S.curId) .. " ms=" .. S.curMs)
    -- spike v3: text lines off by default (they trigger the radio's own "talk" sound). SRS_Station.airText = true to test.
    if S.airText and S.seg <= 1 then airLine("Survivor Radio: " .. tostring(S.curItem)) end
    announce()
end

function S.advance()
    local item = S.curItem and SRS_Catalog.items[S.curItem]
    if item and #item.segments > 0 and S.seg < #item.segments then
        S.seg = S.seg + 1
    else
        S.idx = S.idx % #SRS_Catalog.playlist + 1
        local nxt = SRS_Catalog.items[SRS_Catalog.playlist[S.idx]]
        S.seg = (#nxt.segments > 0) and 1 or 0
    end
    startUnit()
end

-- skip = jump to start of next playlist item
function S.skip()
    local item = S.curItem and SRS_Catalog.items[S.curItem]
    if item and #item.segments > 0 then S.seg = #item.segments end
    S.advance()
end

local function onTick()
    local t = nowMs()
    if t - S.lastCheck < 200 then return end
    S.lastCheck = t
    if S.seq == 0 then
        S.idx = 1
        local first = SRS_Catalog.items[SRS_Catalog.playlist[1]]
        S.seg = (#first.segments > 0) and 1 or 0
        startUnit()
        return
    end
    if t - S.startedMs >= S.curMs then S.advance() end
end
Events.OnTick.Add(onTick)

Events.OnClientCommand.Add(function(module, command, player, args)
    if module ~= MODULE then return end
    if command == "sync" then
        local snap = S.snapshot()
        log("sync requested")
        if isServer() then
            pcall(sendServerCommand, player, MODULE, "now", snap)
        elseif SRS and SRS.onNow then
            SRS.onNow(snap)
        end
    elseif command == "skip" then
        S.skip()
    end
end)

log("station loaded (isServer=" .. tostring(isServer()) .. ")")
