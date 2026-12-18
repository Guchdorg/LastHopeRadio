-- Last Hope Radio info window (right-click a radio -> Last Hope Radio -> Info).
-- A summary on top (frequency, song counts, mix, DJ options), then a scrolling list of the True Music mods with their
-- song counts: long mod names are cut to fit with "..." (the full name shows as a tooltip), counts are right-aligned.
--   SRS_InfoWindow.show(data)   data = SRS_Station.info()
require "ISUI/ISPanel"
require "ISUI/ISButton"
require "ISUI/ISScrollingListBox"
require "LastHopeRadio/SRS_Config"

SRS_InfoWindow = ISPanel:derive("SRS_InfoWindow")
local W = SRS_InfoWindow

local WIDTH = 480
local PAD = 16
local MAX_ROWS = 10           -- the list grows to this many rows, then scrolls
local FONT = UIFont.Small

local function tm() return getTextManager() end
local function lineH(font) return tm():getFontFromEnum(font):getLineHeight() end

-- cut `s` so it fits in `maxW` pixels, ending in "..."
local function fit(s, maxW, font)
    if tm():MeasureStringX(font, s) <= maxW then return s, false end
    local lo, hi = 0, #s
    while lo < hi do                      -- longest prefix that fits with "..."
        local mid = math.floor((lo + hi + 1) / 2)
        if tm():MeasureStringX(font, string.sub(s, 1, mid) .. "...") <= maxW then lo = mid else hi = mid - 1 end
    end
    return string.gsub(string.sub(s, 1, lo), "%s+$", "") .. "...", true
end

local function summaryLines(d)
    local lines = {}
    local f = (SRS_Player and SRS_Player.cur and SRS_Player.cur.freq) or d.freq or SRS_Config.DEFAULT_FREQ
    lines[#lines + 1] = getText("UI_LastHopeRadio_InfoFreq", string.format("%.1f", f / 1000))
    lines[#lines + 1] = ""
    lines[#lines + 1] = getText("UI_LastHopeRadio_InfoOwn", tostring(d.ownN or 0))
    local pct = d.tmPct or 0
    if d.tmN then
        lines[#lines + 1] = getText("UI_LastHopeRadio_InfoTM", tostring(d.tmN))
        lines[#lines + 1] = getText("UI_LastHopeRadio_InfoMix", tostring(100 - pct), tostring(pct))
    else
        lines[#lines + 1] = getText("UI_LastHopeRadio_InfoNoTM")
        if pct > 0 and d.tmChosen then
            lines[#lines + 1] = getText("UI_LastHopeRadio_InfoMixNoTM", tostring(100 - pct), tostring(pct))
        end
    end
    lines[#lines + 1] = getText("UI_LastHopeRadio_InfoTalk", getText("UI_LastHopeRadio_Talk" .. tostring(d.talk or 2)))
    lines[#lines + 1] = getText("UI_LastHopeRadio_InfoNight", getText("UI_LastHopeRadio_Night" .. tostring(d.night or 1)))
    return lines
end

-- one row of the mod list: the (possibly cut) name on the left, the count on the right
local function drawModRow(list, y, item, alt)
    local h = list.itemheight
    if alt then list:drawRect(0, y, list:getWidth(), h, 0.15, 0.3, 0.3, 0.3) end
    local pad = (h - lineH(FONT)) / 2
    local countX = list:getWidth() - 10 - ((list:isVScrollBarVisible() and 13) or 0)
    list:drawText(item.item.label, 10, y + pad, 0.9, 0.9, 0.9, 1, FONT)
    list:drawTextRight(item.item.count, countX, y + pad, 0.9, 0.9, 0.9, 1, FONT)
    return y + h
end

function W:createChildren()
    ISPanel.createChildren(self)
    local y = PAD + lineH(UIFont.Medium) + 8 + #self.lines * lineH(FONT) + 8
    local mods = self.data.tmN and self.data.mods or {}
    if #mods > 0 then
        self.listTop = y
        y = y + lineH(FONT) + 4                       -- the list's own heading
        local rowH = lineH(FONT) + 6
        local listH = math.min(#mods, MAX_ROWS) * rowH
        local list = ISScrollingListBox:new(PAD, y, self.width - PAD * 2, listH)
        list:initialise()
        list:instantiate()
        list.itemheight = rowH
        list.font = FONT
        list.selected = 0
        list.drawBorder = true
        list.doDrawItem = drawModRow
        self:addChild(list)
        -- the count column: as wide as the widest count, so every name is cut at the same place
        local countW = 0
        for _, m in ipairs(mods) do countW = math.max(countW, tm():MeasureStringX(FONT, tostring(m.n))) end
        local nameW = list:getWidth() - 20 - countW - 16 - ((#mods > MAX_ROWS) and 13 or 0)
        for _, m in ipairs(mods) do
            local full = (m.name == "?") and getText("UI_LastHopeRadio_InfoUnknownMod") or m.name
            local label, cut = fit(full, nameW, FONT)
            list:addItem(label, { label = label, count = tostring(m.n) }, cut and full or nil)
        end
        self.list = list
        y = y + listH + 8
    end
    local btnH = math.max(25, lineH(FONT) + 6)
    self.ok = ISButton:new(self.width / 2 - 50, y + 4, 100, btnH, getText("UI_Ok"), self, W.close)
    self.ok:initialise()
    self.ok:instantiate()
    self:addChild(self.ok)
    self:setHeight(y + 4 + btnH + PAD)
end

function W:render()
    ISPanel.render(self)
    local y = PAD
    self:drawTextCentre(getText("UI_LastHopeRadio_InfoTitle"), self.width / 2, y, 1, 1, 1, 1, UIFont.Medium)
    y = y + lineH(UIFont.Medium) + 8
    for _, s in ipairs(self.lines) do
        self:drawText(s, PAD, y, 0.9, 0.9, 0.9, 1, FONT)
        y = y + lineH(FONT)
    end
    if self.list then
        self:drawText(getText("UI_LastHopeRadio_InfoModsHeader"), PAD, self.listTop, 1, 1, 1, 1, FONT)
        self:drawTextRight(getText("UI_LastHopeRadio_InfoSongsHeader"), self.width - PAD - 10, self.listTop, 1, 1, 1, 1, FONT)
    end
end

function W:close()
    self:setVisible(false)
    self:removeFromUIManager()
    if W.instance == self then W.instance = nil end
end

function W:new(data)
    local o = ISPanel:new(getCore():getScreenWidth() / 2 - WIDTH / 2, getCore():getScreenHeight() / 2 - 200, WIDTH, 400)
    setmetatable(o, self)
    self.__index = self
    o.data = data
    o.lines = summaryLines(data)
    o.backgroundColor = {r = 0, g = 0, b = 0, a = 0.9}
    o.borderColor = {r = 0.4, g = 0.4, b = 0.4, a = 1}
    o.moveWithMouse = true
    return o
end

function W.show(data)
    if not data then return end
    if W.instance then W.instance:close() end
    local win = W:new(data)
    win:initialise()
    win:instantiate()
    win:setY(getCore():getScreenHeight() / 2 - win:getHeight() / 2)
    win:addToUIManager()
    win:setVisible(true)
    W.instance = win
end
