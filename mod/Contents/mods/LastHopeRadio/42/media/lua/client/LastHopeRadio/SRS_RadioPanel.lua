-- Last Hope Radio on-screen radio: a small panel that is itself a radio (SRS_Player.virtual). It plays the station wherever
-- the player is, with no radio item, battery or power, and stays up until it is closed. Closing it also stops the sound.
-- Sandbox OnScreenRadio: off / players turn it on (default) / on from the start.
-- Shown or hidden from a radio's right-click menu ("On-screen radio") or with a key (Options > Mods; no key by default).
-- Position, volume and on/off are kept with the character. First local player only.
require "ISUI/ISPanel"
require "ISUI/ISButton"
require "LastHopeRadio/SRS_Config"
require "LastHopeRadio/SRS_Player"
require "LastHopeRadio/SRS_RadioMenu"

SRS_RadioPanel = ISPanel:derive("SRS_RadioPanel")
local W = SRS_RadioPanel
local C = SRS_Config
local P = SRS_Player

local KEY = "LastHopeRadioPanel"      -- in the player's ModData
local PAD = 8
local FONT = UIFont.Small
local REFRESH_MS = 250
local CAPTION_ROWS = 2
local VOL_STEP = 0.1

local function tr(k, ...) return getText("UI_LastHopeRadio_" .. k, ...) end
local function measure(s) return getTextManager():MeasureStringX(FONT, s) end
local function lineH() return getTextManager():getFontFromEnum(FONT):getLineHeight() end

local function fit(s, maxW)
    if measure(s) <= maxW then return s end
    local n = #s
    while n > 0 and measure(string.sub(s, 1, n) .. "...") > maxW do n = n - 1 end
    return string.sub(s, 1, n) .. "..."
end

-- word wrap into at most `rows` lines; the last one is cut with "..."
local function wrap(s, maxW, rows)
    local out, line = {}, ""
    for word in string.gmatch(s, "%S+") do
        local try = (line == "") and word or (line .. " " .. word)
        if line == "" or #out == rows - 1 or measure(try) <= maxW then
            line = try
        else
            out[#out + 1] = line
            line = word
        end
    end
    if line ~= "" then out[#out + 1] = line end
    for i = 1, #out do out[i] = fit(out[i], maxW) end
    return out
end

-- ---------------------------------------------------------------- saved state
local state = nil      -- { shown, on, vol, x, y }
local owner = nil      -- the character `state` belongs to

local function save()
    if owner and state then owner:getModData()[KEY] = state end
end

local function attach(p)
    local old = state                       -- a new character after a death keeps the last one's settings
    owner = p
    state = p:getModData()[KEY]
    if type(state) ~= "table" then
        local start = C.onScreen() == 3
        state = { shown = start, on = start, vol = 0.5 }
        if old then for k, v in pairs(old) do state[k] = v end end
    end
end

function W:onPower()
    state.on = not state.on
    save()
    self.nextRefresh = 0
end

function W:changeVolume(by)
    state.vol = math.max(0, math.min(1, math.floor((state.vol + by) * 10 + 0.5) / 10))
    save()
    self.nextRefresh = 0
end
function W:onQuieter() self:changeVolume(-VOL_STEP) end
function W:onLouder() self:changeVolume(VOL_STEP) end
function W:onNext() SRS_RadioMenu.next(getPlayer()) end
function W:onInfo() SRS_RadioMenu.info(getPlayer()) end
function W:onClose() W.setShown(false) end

-- ---------------------------------------------------------------- the panel
function W:button(x, y, w, h, title, fn)
    local b = ISButton:new(x, y, w, h, title, self, fn)
    b:initialise()
    b:instantiate()
    b.borderColor = { r = 0.4, g = 0.4, b = 0.4, a = 1 }
    self:addChild(b)
    return b
end

function W:createChildren()
    ISPanel.createChildren(self)
    local lh = lineH()
    local bh = lh + 6
    self.closeBtn = self:button(self.width - PAD - bh, PAD / 2, bh, bh, "X", W.onClose)
    self.textY = PAD / 2 + bh + 4
    self.captionY = self.textY + lh * 2 + 2
    local y = self.captionY + lh * CAPTION_ROWS + 4
    local pw = math.max(measure(tr("PanelOn")), measure(tr("PanelOff"))) + 12
    local x = PAD
    self.power = self:button(x, y, pw, bh, tr("PanelOn"), W.onPower); x = x + pw + 4
    self.quieter = self:button(x, y, bh, bh, "-", W.onQuieter); x = x + bh + 4
    self.louder = self:button(x, y, bh, bh, "+", W.onLouder); x = x + bh + 4
    local nw, iw = measure(tr("Next")) + 12, measure(tr("Info")) + 12
    self.info = self:button(x, y, iw, bh, tr("Info"), W.onInfo); x = x + iw + 4
    self.next = self:button(x, y, nw, bh, tr("Next"), W.onNext); x = x + nw
    if x + PAD > self.width then
        self:setWidth(x + PAD)
        self.closeBtn:setX(self.width - PAD - bh)
    end
    self:setHeight(y + bh + PAD)
end

-- work out what to show; a few times per second is plenty
function W:refresh()
    local status, vol = P.virtualState(), state.vol
    self.status = status
    local maxW = self.width - PAD * 2

    local top, sub = "", ""
    if status == "nostation" then
        top = tr("InfoWaiting")
    elseif status == "playing" or status == "elsewhere" then
        local title, artist = P.nowPlaying()
        top, sub = title or tr("PanelTalk"), artist or ""
        if status == "elsewhere" then sub = tr("State_elsewhere") end
    else
        top = tr("State_" .. status)
    end
    self.top, self.sub = fit(top, maxW), fit(sub, maxW)

    local head = tr("PanelTitle", string.format("%.1f", P.freq() / 1000))
    self.volText = tr("PanelVol", tostring(math.floor(vol * 100 + 0.5)))
    self.head = fit(head, self.closeBtn:getX() - PAD * 3 - measure(self.volText))

    local text = status == "playing" and P.virtual.line or nil
    if text ~= self.captionText then
        self.captionText = text
        self.caption = text and wrap((string.gsub(text, "%[img=music%]", "")), maxW, CAPTION_ROWS) or {}
    end

    self.power:setTitle(tr(state.on and "PanelOff" or "PanelOn"))
    self.quieter:setEnable(vol > 0)
    self.louder:setEnable(vol < 1)
    self.next:setVisible(SRS_RadioMenu.allowed(getPlayer()))
    self.next:setEnable(P.cur ~= nil)

    if not self.moving and (state.x ~= self:getX() or state.y ~= self:getY()) then
        state.x, state.y = self:getX(), self:getY()
        save()
    end
end

function W:prerender()
    ISPanel.prerender(self)
    local t = getTimestampMs()
    if t < (self.nextRefresh or 0) and (self.nextRefresh - t) <= REFRESH_MS then return end
    self.nextRefresh = t + REFRESH_MS
    local ok, err = pcall(self.refresh, self)
    if not ok and not W.errLogged then W.errLogged = true; C.log("on-screen radio error: " .. tostring(err)) end
end

function W:render()
    ISPanel.render(self)
    if not self.head then return end
    local lh = lineH()
    self:drawText(self.head, PAD, PAD / 2 + 3, 1, 0.75, 0.25, 1, FONT)
    self:drawTextRight(self.volText, self.closeBtn:getX() - PAD, PAD / 2 + 3, 0.7, 0.7, 0.7, 1, FONT)
    self:drawText(self.top, PAD, self.textY, 1, 1, 1, 1, FONT)
    self:drawText(self.sub, PAD, self.textY + lh, 0.7, 0.7, 0.7, 1, FONT)
    for i, s in ipairs(self.caption or {}) do
        self:drawText(s, PAD, self.captionY + (i - 1) * lh, 0.85, 0.85, 0.85, 1, FONT)
    end
end

function W:new(x, y)
    local o = ISPanel:new(x, y, math.max(280, lineH() * 17), 100)
    setmetatable(o, self)
    self.__index = self
    o.backgroundColor = { r = 0, g = 0, b = 0, a = 0.75 }
    o.borderColor = { r = 0.4, g = 0.4, b = 0.4, a = 1 }
    o.moveWithMouse = true
    return o
end

-- ---------------------------------------------------------------- show / hide
local function hide()
    local w = W.instance
    if not w then return end
    W.instance = nil
    w:setVisible(false)
    w:removeFromUIManager()
end

local function show()
    hide()
    local core = getCore()
    local win = W:new(state.x or 80, state.y or 120)
    win:initialise()
    win:instantiate()
    -- the screen may be smaller than when the position was saved
    win:setX(math.max(0, math.min(win:getX(), core:getScreenWidth() - win:getWidth())))
    win:setY(math.max(0, math.min(win:getY(), core:getScreenHeight() - win:getHeight())))
    win:addToUIManager()
    win:setVisible(true)
    W.instance = win
end

function W.isShown() return state ~= nil and state.shown == true and C.onScreen() ~= 1 end

function W.setShown(yes)
    if not state then return end
    state.shown = yes and true or false
    if yes then state.on = true end          -- bringing it up starts it: one click and it plays
    save()
end

function W.toggle() W.setShown(not W.isShown()) end

-- keeps the panel and its sound in line with the saved state, the character and the sandbox option
local function onTick()
    local p = getPlayer()
    if not p then return end
    if p ~= owner then attach(p) end
    local want = W.isShown() and not p:isDead()
    local w = W.instance
    if want and not w then show()
    elseif w and not want then hide() end
    P.virtual.on = (want and state.on) == true
    P.virtual.vol = state.vol or 0.5
end
Events.OnTick.Add(onTick)

Events.OnMainMenuEnter.Add(function()
    hide()
    state, owner = nil, nil
    P.virtual.on = false
end)

local keyOption = nil
pcall(function()
    require "PZAPI/ModOptions"
    local options = PZAPI.ModOptions:create("LastHopeRadio", "Last Hope Radio")
    keyOption = options:addKeyBind("togglePanel", tr("PanelKey"), Keyboard.KEY_NONE, tr("PanelKey_tooltip"))
end)

Events.OnKeyPressed.Add(function(key)
    local k = keyOption and keyOption:getValue()
    if k and k ~= Keyboard.KEY_NONE and key == k and C.onScreen() ~= 1 then W.toggle() end
end)
