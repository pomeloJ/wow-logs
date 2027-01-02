-- AdventureCollector (Phase 1): character snapshot + location events.
-- Data is only written to SavedVariables; the AdventureSync agent uploads it.
local ADDON_NAME, ns = ...
ADDON_NAME = ADDON_NAME or "AdventureCollector"
ns = ns or {}

local VERSION = "0.4.22"
local DEFAULTS = {
    enabled = true,
    locationEnabled = true,
    locationInterval = 10, -- seconds between position checks (15 up to 0.4.8)
    minMove = 0.5,         -- map percent points before a new sample is stored
    heartbeat = 60,        -- seconds; store a sample anyway after this long
    maxEvents = 5000,      -- oldest events are dropped beyond this
    showButton = true,     -- on-screen "save now" button
    showCleanButton = false, -- an on-screen 乾淨截圖 button of its own (shown from the gear menu or /adventure cleanbutton)
    requestPlayed = true,  -- ask for /played once per login (prints two chat lines)
    combatLogRemind = true, -- say so in chat when the game's combat log is off
    combatLogAuto = true,   -- switch the game's combat log on at login instead of only saying so
    aiShotDelay = 0.2,      -- seconds between showing the AI screenshot panel and taking the picture
    aiFontSize = 15,        -- panel text size (unscaled UI units; about 21 px at 1080p)
    autoShot = false,       -- 自動截圖 (BETA): a picture taken by itself at the moments that matter
    autoShotLevel = "some", -- how many: "big" 大事件, "some" 偶爾, "often" 經常
    autoShotClean = "auto", -- the interface on it: "auto" decided by the moment, "ui" always kept, "clean" always hidden
    autoShotAt = 0,         -- when those three were last chosen (epoch seconds), here or, through Settings.lua, elsewhere
}

local db, charId, myGuid
-- Current group, rebuilt on every roster change (not saved): member guid -> name, member name
-- -> unit token, and pet guid -> owner name ("" for the player's own pet).
local groupGuids, groupUnits, petOwners = {}, {}, {}
local sessionEvents = 0
local last = { map = nil, x = nil, y = nil, t = 0 }
local ticker
local saveButton

local combatLogOn, combatLogPopup   -- defined with the combat log reminder below
local function updateButton()
    if saveButton then saveButton:SetText("存檔 (" .. sessionEvents .. ")") end
end

-- ------------------------------------------------------------ helpers
local function isSecret(v)
    return type(issecretvalue) == "function" and issecretvalue(v) or false
end

-- Call an API that may be missing, restricted or erroring. Returns nil on failure.
local function safe(fn, ...)
    if type(fn) ~= "function" then return nil end
    local r = { pcall(fn, ...) }
    if not r[1] then return nil end
    return unpack(r, 2, table.maxn(r))
end

-- Only plain, serialisable, non-secret scalars are ever stored.
local function plain(v)
    if v == nil or isSecret(v) then return nil end
    local t = type(v)
    if t == "string" or t == "number" or t == "boolean" then return v end
    return nil
end

local function now()
    local t = plain(safe(GetServerTime))
    if type(t) ~= "number" then t = time() end
    return t
end

local function say(msg)
    print("|cff33ff99AdventureCollector|r: " .. tostring(msg))
end

-- ------------------------------------------------------------ combat log reminder
-- Damage figures and kills inside dungeons come from the file the game writes while its own
-- combat log is on (/combatlog). Nothing else tells the player it is off, and a session
-- played without it has no figures at all, so say so on coming into the game.
-- Only then: seen in the game, a while after the log is switched on the client answers "off"
-- although the file is being written, so nothing may keep asking and nagging during play.
-- Saving reloads the interface, which is not coming into the game: no reminder after that.
local combatLogAsked, reloaded

-- true or false; nil when the client does not say (no such call, or it was refused).
function combatLogOn()
    if not db or db.settings.combatLogCheck == false or type(LoggingCombat) ~= "function" then return nil end
    local ok, on = pcall(LoggingCombat)
    if not ok or isSecret(on) then return nil end
    return (on or (combatLogAsked and now() - combatLogAsked < 10)) and true or false
end

-- Switch the game's combat log on. true: it is on. false: the game refused, the player has to
-- type the command. Seen in the game: the switch works, yet asking straight afterwards still
-- answers "off" -- and typing /combatlog then switches it off again. So a switch the game took
-- without complaint counts as on for the next few seconds, whatever it answers; after that the
-- game's own answer is believed again, which is how a log the player switches off shows up.
local function switchCombatLogOn()
    local ok, answer = pcall(LoggingCombat, true)
    local read = combatLogOn()
    if db and type(db.debug) == "table" then      -- what this client really answers, to read back later
        db.debug.combat_log_switch = { ok = ok, answer = isSecret(answer) and "secret" or tostring(answer),
                                       read = tostring(read), at = now() }
    end
    if not ok or db.settings.combatLogCheck == false then return false end
    combatLogAsked = now()
    return true
end

-- A line of chat scrolls away in a busy group, so the same thing is also put up as a dialog
-- with a button that switches the combat log on. Nothing here may stop the reminder itself.
local POPUP = "ADVENTURECOLLECTOR_COMBATLOG"
function combatLogPopup()
    if type(UIErrorsFrame) == "table" and type(UIErrorsFrame.AddMessage) == "function" then
        pcall(UIErrorsFrame.AddMessage, UIErrorsFrame, "請確認戰鬥紀錄已開啟", 1, 0.82, 0)
    end
    if type(StaticPopupDialogs) ~= "table" or type(StaticPopup_Show) ~= "function" then return end
    StaticPopupDialogs[POPUP] = StaticPopupDialogs[POPUP] or {
        -- Asked, not asserted: this client's answer is not always right, the log may well be on.
        -- The button only ever switches it on; the command would switch a running log off.
        text = "請確認戰鬥紀錄是否已開啟。\n\n傷害統計、技能分析與副本內的擊殺都靠它，沒開就不會記錄。"
            .. "\n\n按「確認開啟」就會開著，已經開著也沒關係。\n\n"
            .. "自己輸入 |cffffff00/combatlog|r 是切換：原本開著會變成關閉。",
        button1 = "確認開啟", button2 = "略過", button3 = "不再提醒",
        OnAccept = function()
            if switchCombatLogOn() then say("戰鬥紀錄已確認開啟，不用再輸入指令。") return end
            -- This client will not let an addon switch it on: put the command in the chat box,
            -- so that all that is left to do is press Enter.
            if type(ChatFrame_OpenChat) == "function" and pcall(ChatFrame_OpenChat, "/combatlog") then
                say("插件沒辦法代你開啟：指令已經放進聊天輸入框，|cffffff00按 Enter|r 就會開啟。")
            else
                say("插件沒辦法代你開啟，請在聊天輸入框輸入 |cffffff00/combatlog|r 再按 Enter。")
            end
        end,
        OnAlt = function()
            if db then db.settings.combatLogRemind = false end
            say("進遊戲時不再提醒確認戰鬥紀錄。要恢復：|cffffff00/adventure combatlog quiet|r")
        end,
        timeout = 0, whileDead = true, hideOnEscape = true, preferredIndex = 3,
    }
    pcall(StaticPopup_Show, POPUP)
end

local function checkCombatLog(again)
    local on = combatLogOn()
    -- Switched on every time, whatever the game answers: its answer is not always right, and
    -- switching on a log that is already on changes nothing (only the /combatlog command toggles).
    if db.settings.combatLogAuto and switchCombatLogOn() then
        if not reloaded or again then say("戰鬥紀錄已開啟（每次登入自動開），這次遊玩會有傷害統計。") end
        return true
    end
    if on ~= false then return on end
    if not db.settings.combatLogRemind or (reloaded and not again) then return false end
    say("|cffffd100請確認戰鬥紀錄是否已開啟|r，沒開就不會有傷害統計。按視窗上的「確認開啟」；"
        .. "想要每次登入自動開，輸入 |cffffff00/adventure combatlog on|r")
    combatLogPopup()
    return false
end
ns.checkCombatLog = checkCombatLog

local function newInstallationId()
    local function hex() return string.format("%08x", math.random(0, 2147483646)) end
    return string.format("%x", now()) .. hex() .. hex()
end

-- ------------------------------------------------------------ storage
local function initDB()
    if type(AdventureCollectorDB) ~= "table" then AdventureCollectorDB = {} end
    db = AdventureCollectorDB
    db.schemaVersion = 1
    -- A missing id or counter means we cannot continue the old sequence safely,
    -- so start a fresh namespace instead of risking duplicate event ids.
    if type(db.installationId) ~= "string" or db.installationId == ""
        or type(db.nextSequence) ~= "number" then
        db.installationId = newInstallationId()
        db.nextSequence = 1
    end
    if type(db.settings) ~= "table" then db.settings = {} end
    if type(db.characters) ~= "table" then db.characters = {} end
    if type(db.events) ~= "table" then db.events = {} end
    for k, v in pairs(DEFAULTS) do
        if type(db.settings[k]) ~= type(v) then db.settings[k] = v end
    end
    if ns.auto then pcall(ns.auto.fromRemote) end
    -- Up to 0.3.0 the switch was off by default, and that default was stored like a choice. A
    -- logout for being idle came back without the log, so now it is on for everyone; only a
    -- choice made with the command from now on (combatLogAutoChosen) is kept.
    if not db.settings.combatLogAutoChosen then db.settings.combatLogAuto = true end
    -- 0.4.9: positions every 10 s, not 15, each with the way walked since the one before (trail);
    -- the 15 stored as a default up to 0.4.8 is that default, not a choice
    if db.settings.locationInterval == 15 then db.settings.locationInterval = 10 end
    if type(db.settings.chat) ~= "table" then db.settings.chat = {} end -- per-channel, all off
end

local function trimEvents()
    local max = db.settings.maxEvents
    local n = #db.events
    if n <= max + 200 then return end
    local kept = {}
    for i = n - max + 1, n do kept[#kept + 1] = db.events[i] end
    db.events = kept
end

local function addEvent(eventType, payload)
    if not db or not charId or not db.settings.enabled then return nil end
    local seq = db.nextSequence
    db.nextSequence = seq + 1
    local ev = {
        event_id = db.installationId .. ":" .. string.format("%010d", seq),
        character_id = charId,
        event_type = eventType,
        ts = now(),
        payload = payload or {},
    }
    db.events[#db.events + 1] = ev
    sessionEvents = sessionEvents + 1
    trimEvents()
    updateButton()
    if ns.auto and eventType ~= "AUTO_SCREENSHOT" then pcall(ns.auto.consider, eventType, ev.payload) end
    return ev
end

-- ------------------------------------------------------------ game data
-- Returns mapID, x, y where x/y are 0-100 percentages on that map (2 decimals).
-- x/y are nil where the client does not expose a position (e.g. instances).
local function getPosition()
    if type(C_Map) ~= "table" then return nil end
    local mapID = plain(safe(C_Map.GetBestMapForUnit, "player"))
    if type(mapID) ~= "number" then return nil end
    local pos = safe(C_Map.GetPlayerMapPosition, mapID, "player")
    local x, y
    if pos ~= nil and not isSecret(pos) and type(pos) == "table" and pos.GetXY then
        x, y = safe(pos.GetXY, pos)
        x, y = plain(x), plain(y)
    end
    if type(x) ~= "number" or type(y) ~= "number" then return mapID, nil, nil end
    return mapID, math.floor(x * 10000 + 0.5) / 100, math.floor(y * 10000 + 0.5) / 100
end

-- Inside some buildings (inns: 獅王之傲旅店, 血鴉旅店) the game's zone text is the building's own
-- name. Out in the world the map the player is on names the zone (a map of the zone kind, 3);
-- in an instance, or on any other kind of map, the zone text is still the word.
local function zoneName()
    if type(C_Map) == "table" and not plain(safe(IsInInstance)) then
        local mapID = plain(safe(C_Map.GetBestMapForUnit, "player"))
        local info = type(mapID) == "number" and safe(C_Map.GetMapInfo, mapID) or nil
        if type(info) == "table" and not isSecret(info) and plain(info.mapType) == 3 then
            local name = plain(info.name)
            if type(name) == "string" and name ~= "" then return name end
        end
    end
    return plain(safe(GetRealZoneText)) or plain(safe(GetZoneText))
end

-- What a unit looks like, for drawing it: its race in the game's own word ("Tauren") and
-- whether it is male or female (nil when the game does not say).
local SEX = { [2] = "male", [3] = "female" }
local function looks(unit)
    local _, raceFile = safe(UnitRace, unit)
    return plain(raceFile), SEX[plain(safe(UnitSex, unit))]
end

-- The time of day in the game world ("21:05"), which is not the computer's clock.
local function gameTime()
    local h, m = safe(GetGameTime)
    h, m = plain(h), plain(m)
    if type(h) ~= "number" or type(m) ~= "number" then return nil end
    return string.format("%02d:%02d", h, m)
end

-- Which mount the player is on: { name, spell }, found once a ride (kept until off it). Asked of the
-- mount journal where the client has one (the mount marked active, or the buff it knows as a mount),
-- else the buff without an end whose name the mount's item in the bags carries (棕色馬 in 棕色馬的韁繩).
-- Each mount ridden is kept per character (db.mounts[character]: name -> { spell, last }; the snapshot
-- is made anew each time, so not in it). Not on a flight.
ns.mount = {}
function ns.mount.buffs()
    local out = {}
    for i = 1, 40 do
        local name, spell, duration
        if type(C_UnitAuras) == "table" and type(C_UnitAuras.GetBuffDataByIndex) == "function" then
            local a = safe(C_UnitAuras.GetBuffDataByIndex, "player", i)
            if type(a) ~= "table" or isSecret(a) then break end
            name, spell, duration = plain(a.name), plain(a.spellId), plain(a.duration)
        elseif type(UnitBuff) == "function" then
            local n, _, _, _, d, _, _, _, _, id = safe(UnitBuff, "player", i)
            if not n then break end
            name, spell, duration = plain(n), plain(id), plain(d)
        else break end
        if type(name) == "string" then out[#out + 1] = { name = name, spell = spell, duration = duration } end
    end
    return out
end

function ns.mount.find()
    local J = C_MountJournal
    if type(J) == "table" and type(J.GetMountIDs) == "function" and type(J.GetMountInfoByID) == "function" then
        local ids = safe(J.GetMountIDs)
        for _, id in ipairs(type(ids) == "table" and not isSecret(ids) and ids or {}) do
            local name, spell, _, active = safe(J.GetMountInfoByID, plain(id))
            if plain(active) and type(plain(name)) == "string" then return { name = plain(name), spell = plain(spell) } end
        end
    end
    local buffs = ns.mount.buffs()
    if type(J) == "table" and type(J.GetMountFromSpell) == "function" then
        for _, b in ipairs(buffs) do
            if b.spell and plain(safe(J.GetMountFromSpell, b.spell)) then return { name = b.name, spell = b.spell } end
        end
    end
    local items = {}
    for bag = 0, 4 do
        local n = type(C_Container) == "table" and plain(safe(C_Container.GetContainerNumSlots, bag)) or 0
        for slot = 1, type(n) == "number" and n or 0 do
            local info = safe(C_Container.GetContainerItemInfo, bag, slot)
            local nm = type(info) == "table" and plain(info.itemName)
            if type(nm) == "string" then items[#items + 1] = nm end
        end
    end
    for _, b in ipairs(buffs) do
        if (b.duration or 0) == 0 and #b.name >= 3 then
            for _, nm in ipairs(items) do
                if nm:find(b.name, 1, true) then return { name = b.name, spell = b.spell } end
            end
        end
    end
    return nil
end

function ns.mount.seen()
    if not db or not charId then return nil end
    if type(db.mounts) ~= "table" then db.mounts = {} end
    if type(db.mounts[charId]) ~= "table" then db.mounts[charId] = {} end
    return db.mounts[charId]
end

function ns.mount.current()
    if not plain(safe(IsMounted)) or plain(safe(UnitOnTaxi, "player")) then ns.mount.cur = nil return nil end
    if ns.mount.cur == nil then
        ns.mount.cur = safe(ns.mount.find) or false
        local m = ns.mount.cur
        if m then
            local all = ns.mount.seen()
            if all then all[m.name] = { spell = m.spell, last = now() } end
        end
    end
    return ns.mount.cur or nil
end

-- How the player is getting about. Only what is so is written, so a sample on foot carries
-- nothing more; the second value is the same as a short word, to see that it changed.
local function getAbout()
    local out, word = {}, ""
    for _, k in ipairs({ { "mounted", IsMounted }, { "swimming", IsSwimming }, { "flying", IsFlying },
                         { "resting", IsResting } }) do
        if plain(safe(k[2])) then
            out[k[1]] = true
            word = word .. k[1]:sub(1, 1)
        end
    end
    local _, form = ns.trail.form()
    out.form = form
    local m = out.mounted and safe(ns.mount.current)
    if m then
        out.mount, out.mount_spell = m.name, m.spell
        local seen = ns.mount.seen()
        if seen and seen[m.name] then seen[m.name].last = now() end
    end
    return out, word
end

-- A pet (one's own "pet", a member's "partypet1"...): its name and kind of beast (狼, 豹...).
local function petOf(unit)
    local name = plain(safe(UnitName, unit))
    if type(name) ~= "string" or name == "" or name == UNKNOWNOBJECT then return nil end
    return { name = name, family = plain(safe(UnitCreatureFamily, unit)) }
end

-- The weather around the player (this client has C_Weather; older ones do not: nil then).
-- Returns a name (clear, rain, snow, sandstorm, other), the game's number for it, and how
-- strong it is (as the game gives it, 2 decimals).
local WEATHER = { [0] = "clear", [1] = "rain", [2] = "snow", [3] = "sandstorm", [4] = "other" }
local WEATHER_TEXT = { clear = "晴", rain = "雨", snow = "雪", sandstorm = "沙塵暴", other = "其他" }
local function currentWeather()
    if type(C_Weather) ~= "table" then return nil end
    local info = safe(C_Weather.GetCurrentWeather)
    if type(info) ~= "table" or isSecret(info) then return nil end
    local kind, strength = plain(info.type), plain(info.intensity)
    if type(kind) == "string" then                    -- an enum given by name instead of number
        for n, name in pairs(WEATHER) do if name == kind:lower() then kind = n end end
    end
    if type(kind) ~= "number" then return nil end
    if type(strength) == "number" then strength = math.floor(strength * 100 + 0.5) / 100 else strength = nil end
    return WEATHER[kind] or "other", kind, strength
end

-- GetRealmName() returns "" on some clients; never store an empty realm.
local function realmName()
    local realm = plain(safe(GetRealmName))
    if type(realm) ~= "string" or realm == "" then realm = plain(safe(GetNormalizedRealmName)) end
    if type(realm) ~= "string" or realm == "" then return nil end
    return realm
end

-- The name as the game shows it. On this client UnitName gives the name in two parts ("亞克",
-- "斯迪": seen in the game with /adventure names), which GetUnitName joins with a space.
local function fullName(unit)
    local first, second = safe(UnitName, unit)
    first, second = plain(first), plain(second)
    if type(first) ~= "string" or first == "" then return nil end
    if type(second) == "string" and second ~= "" then return first .. " " .. second end
    return first
end

local function resolveCharacterId()
    local guid = plain(safe(UnitGUID, "player"))
    if type(guid) == "string" and guid ~= "" then return guid, guid end
    local name = plain(safe(UnitName, "player")) or "Unknown"
    local realm = realmName() or "UnknownRealm"
    return realm .. ":" .. name, nil
end

-- ------------------------------------------------------------ extended data
-- Bags, equipment, quests and professions are only rescanned after the game
-- reports a change (dirty flag), not on every snapshot.
local dirty = { equipment = true, bags = true, quests = true, professions = true, reputations = true, stats = true,
                quests_done = true, spells = true, equipment_sets = true }
local cache = {}
local questTitles = {}
local scanners = {}

local function itemName(link, id)
    if type(link) == "string" then
        local n = link:match("%[(.-)%]")
        if n and n ~= "" then return n end
    end
    if id and type(C_Item) == "table" then return plain(safe(C_Item.GetItemNameByID, id)) end
    return nil
end

-- What a vendor pays for one of this item, in copper (nil when the client has not loaded
-- the item yet, 0 for things that cannot be sold).
local function sellPrice(id)
    local fn = type(C_Item) == "table" and C_Item.GetItemInfo or GetItemInfo
    local price = plain((select(11, safe(fn, id))))
    return type(price) == "number" and price or nil
end

-- What the client knows about an item: vendor price, level, slot, type, how it binds
-- (bind_type: 0 none, 1 拾取後綁定, 2 裝備後綁定, 3 使用後綁定, 4 任務物品) and, for gear, its
-- stats. `ref` is an item link when there is one (random-suffix gear needs the link to give
-- its real stats) or an item id. Everything is nil until the client has loaded the item.
local function itemDetails(ref)
    local fn = type(C_Item) == "table" and C_Item.GetItemInfo or GetItemInfo
    local _, _, _, ilvl, minLevel, itemType, subType, _, equipLoc, _, price, _, _, bindType = safe(fn, ref)
    local function num(v) v = plain(v) return type(v) == "number" and v or nil end
    local function str(v) v = plain(v) return type(v) == "string" and v ~= "" and v or nil end
    local out = { sell_price = num(price), item_level = num(ilvl), req_level = num(minLevel),
                  item_type = str(itemType), item_subtype = str(subType), equip_loc = str(equipLoc),
                  bind_type = num(bindType) }
    if out.equip_loc and type(ref) == "string" then
        local statsFn = type(C_Item) == "table" and C_Item.GetItemStats or GetItemStats
        local stats = safe(statsFn, ref)
        if type(stats) == "table" then
            local s, any = {}, false
            for key, value in pairs(stats) do
                value = plain(value)
                if type(key) == "string" and type(value) == "number" then
                    -- ITEM_MOD_STAMINA_SHORT -> stamina; RESISTANCE0_NAME is armor
                    local short = key == "RESISTANCE0_NAME" and "armor"
                        or key:gsub("^ITEM_MOD_", ""):gsub("_SHORT$", ""):gsub("_NAME$", ""):lower()
                    s[short] = math.floor(value * 100 + 0.5) / 100     -- weapon DPS has long fractions
                    any = true
                end
            end
            if any then out.stats = s end
        end
    end
    return out
end

-- An enchant on an item, worn or in a bag or the bank: its id from the link (item:<id>:<enchant>:...), and
-- its words as the tooltip says them (附魔 +8 敏捷). Read from the tooltip data where the client has it (the
-- line it marks as a permanent enchant), else from a hidden tooltip: the green lines the item shows and the
-- bare item not. Where it is: { slot = n } worn, { bag = b, slot = n } in a container.
ns.enchant = {}
function ns.enchant.id(link)
    local e = type(link) == "string" and tonumber(link:match("item:%-?%d+:(%d*)") or "") or nil
    return e and e > 0 and e or nil
end

function ns.enchant.read(at, id, link)
    local e = ns.enchant.id(link)
    if not e then return nil end
    local out = { enchant_id = e }
    local T = C_TooltipInfo
    local fn = type(T) == "table" and (at.bag and T.GetBagItem or T.GetInventoryItem) or nil
    if type(fn) == "function" then
        local data
        if at.bag then data = safe(fn, at.bag, at.slot) else data = safe(fn, "player", at.slot) end
        if type(data) == "table" and not isSecret(data) and type(data.lines) == "table" then
            for _, line in ipairs(data.lines) do
                local text = type(line) == "table" and plain(line.leftText)
                if plain(line.type) == 15 and type(text) == "string" and text ~= "" then out.enchant = text break end
            end
            if out.enchant then return out end
        end
    end
    out.enchant = safe(ns.enchant.byTooltip, at, id)
    return out
end

function ns.enchant.lines(set)
    local tip = ns.enchant.tip
    if not tip then
        if type(CreateFrame) ~= "function" then return nil end
        tip = CreateFrame("GameTooltip", "AdventureCollectorScanTip", UIParent, "GameTooltipTemplate")
        ns.enchant.tip = tip
    end
    tip:SetOwner(UIParent, "ANCHOR_NONE")
    tip:ClearLines()
    set(tip)
    local out = {}
    for i = 1, (plain(tip:NumLines()) or 0) do
        local fs = _G["AdventureCollectorScanTipTextLeft" .. i]
        local text = fs and plain(fs:GetText())
        if type(text) == "string" and text ~= "" then
            local r, g, b = fs:GetTextColor()
            local rs = _G["AdventureCollectorScanTipTextRight" .. i]
            local right = rs and rs:IsShown() and plain(rs:GetText()) or nil
            out[#out + 1] = { text = text, green = (plain(g) or 0) > 0.9 and (plain(r) or 1) < 0.3 and (plain(b) or 1) < 0.3,
                              right = type(right) == "string" and right ~= "" and right or nil,
                              color = ns.tip.hex({ r = r, g = g, b = b }) }
        end
    end
    tip:Hide()
    return out
end

function ns.enchant.byTooltip(at, id)
    local worn = ns.enchant.lines(function(tip)
        if at.bag then tip:SetBagItem(at.bag, at.slot) else tip:SetInventoryItem("player", at.slot) end
    end)
    local bare = ns.enchant.lines(function(tip) tip:SetItemByID(id) end)
    if type(worn) ~= "table" or type(bare) ~= "table" or #bare == 0 then return nil end
    local seen = {}
    for _, l in ipairs(bare) do seen[l.text] = true end
    local found = {}
    for _, l in ipairs(worn) do
        if l.green and not seen[l.text] then found[#found + 1] = l.text end
    end
    return #found > 0 and table.concat(found, "；") or nil
end

-- The words an item's tooltip shows (黑暗威脅 / 單手 匕首 / 31 - 58傷害 速度 1.50 / 擊中時可能：…), line by line
-- with the right-hand words and the colour of each: { l = left, r = right or nil, c = "rrggbb" }. Read from
-- the tooltip data by the item's link where the client has it, else from the hidden tooltip; kept for the
-- session once the client has the item loaded, so each item is read once.
ns.tip = { cache = {}, MAX = 30 }
function ns.tip.hex(c)
    if type(c) ~= "table" then return nil end
    local r, g, b = plain(c.r), plain(c.g), plain(c.b)
    if type(r) ~= "number" or type(g) ~= "number" or type(b) ~= "number" then return nil end
    local function n(v) return math.max(0, math.min(255, math.floor(v * 255 + 0.5))) end
    return string.format("%02x%02x%02x", n(r), n(g), n(b))
end

function ns.tip.read(link, id)
    local key = type(link) == "string" and link:match("item:[%-%d:]+") or id
    if not key then return nil end
    if ns.tip.cache[key] then return ns.tip.cache[key] end
    local out = {}
    local function add(l, r, c)
        if type(l) == "string" and l ~= "" and #out < ns.tip.MAX then
            out[#out + 1] = { l = l:sub(1, 300), r = type(r) == "string" and r ~= "" and r:sub(1, 100) or nil, c = c }
        end
    end
    local T = C_TooltipInfo
    if type(T) == "table" and type(T.GetHyperlink) == "function" and type(link) == "string" then
        local data = safe(T.GetHyperlink, link)
        if type(data) == "table" and not isSecret(data) and type(data.lines) == "table" then
            for _, line in ipairs(data.lines) do
                if type(line) == "table" then add(plain(line.leftText), plain(line.rightText), ns.tip.hex(line.leftColor)) end
            end
        end
    end
    if #out == 0 then
        local lines = safe(ns.enchant.lines, function(tip)
            if type(link) == "string" then tip:SetHyperlink(link) else tip:SetItemByID(id) end
        end)
        for _, l in ipairs(type(lines) == "table" and lines or {}) do add(l.text, l.right, l.color) end
    end
    if #out == 0 then return nil end
    local fn = type(C_Item) == "table" and C_Item.GetItemInfo or GetItemInfo
    if plain((safe(fn, link or id))) then ns.tip.cache[key] = out end   -- not yet loaded: read again next time
    return out
end

-- Whether the piece worn in this slot is bound to the character (nil where the client cannot say).
function ns.boundWorn(slot)
    if type(C_Item) ~= "table" or type(C_Item.IsBound) ~= "function" or type(ItemLocation) ~= "table" then return nil end
    local loc = safe(ItemLocation.CreateFromEquipmentSlot, ItemLocation, slot)
    if not loc then return nil end
    local bound = plain(safe(C_Item.IsBound, loc))
    if bound == nil then return nil end
    return bound and true or false
end

function scanners.equipment()
    local out = {}
    for slot = 1, 19 do
        local id = plain(safe(GetInventoryItemID, "player", slot))
        if type(id) == "number" then
            local link = plain(safe(GetInventoryItemLink, "player", slot))
            local cur, max = safe(GetInventoryItemDurability, slot)
            local _, _, quality = safe(type(C_Item) == "table" and C_Item.GetItemInfo or nil, id)
            local e = itemDetails(link or id)
            e.slot, e.item_id, e.name, e.quality = slot, id, itemName(link, id), plain(quality)
            e.durability, e.durability_max = plain(cur), plain(max)
            local ench = safe(ns.enchant.read, { slot = slot }, id, link)
            if type(ench) == "table" then e.enchant_id, e.enchant = ench.enchant_id, ench.enchant end
            e.tip = safe(ns.tip.read, link, id)
            e.bound = ns.boundWorn(slot)
            out[#out + 1] = e
        end
    end
    return out
end

-- The equipment manager's sets (the character pane's 裝備管理員): each set's name, icon, whether it is
-- worn now, how many of its pieces are worn, in the bags or lost, and the item of each slot it keeps.
function scanners.equipment_sets()
    local E = C_EquipmentSet
    if type(E) ~= "table" or type(E.GetEquipmentSetIDs) ~= "function" then return nil end
    local ids = safe(E.GetEquipmentSetIDs)
    if type(ids) ~= "table" or isSecret(ids) then return nil end
    local out = {}
    for _, id in ipairs(ids) do
        id = plain(id)
        local name, icon, _, worn, total, onBody, inBags, lost = safe(E.GetEquipmentSetInfo, id)
        name = plain(name)
        if type(id) == "number" and type(name) == "string" then
            local set = { set_id = id, name = name, icon = plain(icon), equipped = plain(worn) and true or false,
                          pieces = plain(total), worn = plain(onBody), in_bags = plain(inBags), lost = plain(lost), slots = {} }
            local items = safe(E.GetItemIDs, id)
            if type(items) == "table" and not isSecret(items) then
                for slot = 1, 19 do
                    local item = plain(items[slot])
                    if type(item) == "number" and item > 0 then
                        set.slots[#set.slots + 1] = { slot = slot, item_id = item, name = itemName(nil, item) }
                    end
                end
            end
            out[#out + 1] = set
        end
    end
    return out
end

-- What is in these containers: stacks of one item added up.
local function scanContainers(first, final, list)
    if type(C_Container) ~= "table" then return nil end
    local byId, items, total, free = {}, {}, 0, 0
    for i = first, final do
        local bag = list and list[i] or i
        local n = plain(safe(C_Container.GetContainerNumSlots, bag))
        if type(n) == "number" then
            total = total + n
            local f = plain(safe(C_Container.GetContainerNumFreeSlots, bag))
            if type(f) == "number" then free = free + f end
            for slot = 1, n do
                local info = safe(C_Container.GetContainerItemInfo, bag, slot)
                local id = type(info) == "table" and plain(info.itemID) or nil
                if type(id) == "number" then
                    -- an enchanted piece is kept apart from the bare ones of the same item, and a bound
                    -- one from those that are not (an unbound 裝備後綁定 piece can still be sold or given)
                    local link = plain(info.hyperlink)
                    local enchant = ns.enchant.id(link)
                    local bound = plain(info.isBound)
                    if bound ~= nil then bound = bound and true or false end
                    local key = (enchant and id .. ":" .. enchant or tostring(id)) .. (bound and "#bound" or "")
                    local e = byId[key]
                    if not e then
                        e = itemDetails(type(link) == "string" and link or id)
                        e.item_id, e.count, e.quality, e.bound = id, 0, plain(info.quality), bound
                        e.name = plain(info.itemName) or itemName(link, id)
                        e.tip = safe(ns.tip.read, link, id)
                        if enchant then
                            local ench = safe(ns.enchant.read, { bag = bag, slot = slot }, id, link)
                            e.enchant_id = enchant
                            e.enchant = type(ench) == "table" and ench.enchant or nil
                        end
                        byId[key] = e
                        items[#items + 1] = e
                    end
                    local c = plain(info.stackCount)
                    e.count = e.count + (type(c) == "number" and c or 1)
                end
            end
        end
    end
    return { slots = total, free = free, items = items }
end

function scanners.bags() return scanContainers(0, 4) end

-- Every quest this character has ever turned in (ids, sorted), including ones done before
-- the addon was installed. The client offers this under one of two names.
function scanners.quests_done()
    local out = {}
    local ids = type(C_QuestLog) == "table" and safe(C_QuestLog.GetAllCompletedQuestIDs) or nil
    if type(ids) == "table" then
        for _, id in ipairs(ids) do
            id = plain(id)
            if type(id) == "number" then out[#out + 1] = id end
        end
    else
        local done = safe(GetQuestsCompleted)        -- older form: { [questID] = true }
        if type(done) ~= "table" then return nil end
        for id, flag in pairs(done) do
            if type(id) == "number" and flag then out[#out + 1] = id end
        end
    end
    table.sort(out)
    return out
end

function scanners.quests()
    if type(C_QuestLog) ~= "table" then return nil end
    local n = plain(safe(C_QuestLog.GetNumQuestLogEntries))
    if type(n) ~= "number" then return nil end
    local out, header = {}, nil
    for i = 1, n do
        local info = safe(C_QuestLog.GetInfo, i)
        if type(info) == "table" then
            local title, id = plain(info.title), plain(info.questID)
            if info.isHeader then
                header = title
            elseif not info.isHidden and type(id) == "number" then
                questTitles[id] = title
                local objectives = {}
                local list = safe(C_QuestLog.GetQuestObjectives, id)
                if type(list) == "table" then
                    for _, o in ipairs(list) do
                        local text = plain(o.text)
                        if text then
                            objectives[#objectives + 1] = {
                                text = text, finished = plain(o.finished) and true or false,
                            }
                        end
                    end
                end
                out[#out + 1] = {
                    quest_id = id, title = title, level = plain(info.level), category = header,
                    complete = plain(safe(C_QuestLog.IsComplete, id)) and true or false,
                    objectives = objectives,
                }
            end
        end
    end
    return out
end

function scanners.professions()
    local out = {}
    local idx = { safe(GetProfessions) }
    for i = 1, table.maxn(idx) do
        local index = plain(idx[i])
        if type(index) == "number" then
            local name, _, rank, maxRank = safe(GetProfessionInfo, index)
            name = plain(name)
            if name then out[#out + 1] = { name = name, rank = plain(rank), max_rank = plain(maxRank) } end
        end
    end
    return out
end

-- The spell book: what the character can cast or has always on (passive), by its tab (skill
-- line: 一般, 武器, 防禦 …). Spells not learned yet, flyouts, pet actions and hidden or guild
-- lines are left out. Each: id, name, rank (the book's subtext, 等級 3), line, passive.
function scanners.spells()
    local book = C_SpellBook
    if type(book) ~= "table" or type(book.GetNumSpellBookSkillLines) ~= "function" then return nil end
    local lines = plain(safe(book.GetNumSpellBookSkillLines))
    if type(lines) ~= "number" then return nil end
    local bank = type(Enum) == "table" and type(Enum.SpellBookSpellBank) == "table" and Enum.SpellBookSpellBank.Player or 0
    local out = {}
    for l = 1, lines do
        local info = safe(book.GetSpellBookSkillLineInfo, l)
        if type(info) == "table" and not isSecret(info) and not plain(info.shouldHide) and not plain(info.isGuild)
            and not plain(info.offSpecID) then
            local first, count = plain(info.itemIndexOffset), plain(info.numSpellBookItems)
            if type(first) == "number" and type(count) == "number" then
                for i = first + 1, first + count do
                    local item = safe(book.GetSpellBookItemInfo, i, bank)
                    if type(item) == "table" and not isSecret(item) and plain(item.itemType) == 1 then
                        local id, name = plain(item.spellID) or plain(item.actionID), plain(item.name)
                        local rank = plain(item.subName)
                        if type(id) == "number" and type(name) == "string" then
                            out[#out + 1] = { id = id, name = name, line = plain(info.name),
                                rank = type(rank) == "string" and rank ~= "" and rank or nil,
                                passive = plain(item.isPassive) and true or nil }
                        end
                    end
                end
            end
        end
    end
    return out
end

function scanners.reputations()
    if type(C_Reputation) ~= "table" then return nil end
    local n = plain(safe(C_Reputation.GetNumFactions))
    if type(n) ~= "number" then return nil end
    local out = {}
    for i = 1, n do
        local f = safe(C_Reputation.GetFactionDataByIndex, i)
        if type(f) == "table" and (not f.isHeader or f.isHeaderWithRep) then
            local name = plain(f.name)
            if name then
                out[#out + 1] = {
                    faction_id = plain(f.factionID), name = name, standing = plain(f.reaction),
                    value = plain(f.currentStanding), floor = plain(f.currentReactionThreshold),
                    ceiling = plain(f.nextReactionThreshold), at_war = plain(f.atWarWith) and true or false,
                }
            end
        end
    end
    return out
end

-- Skipped in combat, where the client hides some of these values.
function scanners.stats()
    if type(InCombatLockdown) == "function" and InCombatLockdown() then return nil end
    local out = {}
    for i, key in ipairs({ "strength", "agility", "stamina", "intellect", "spirit" }) do
        local _, effective = safe(UnitStat, "player", i)
        out[key] = plain(effective)
    end
    local _, armor = safe(UnitArmor, "player")
    out.armor = plain(armor)
    out.health_max = plain(safe(UnitHealthMax, "player"))
    out.power_max = plain(safe(UnitPowerMax, "player"))
    return out
end

local function takeSnapshot(levelOverride)
    if not db or not charId then return end
    local _, classFile = safe(UnitClass, "player")
    local _, raceFile, raceId = safe(UnitRace, "player")
    local mapID, x, y = getPosition()
    db.characters[charId] = {
        captured_at = now(),
        data = {
            name = plain(safe(UnitName, "player")),
            full_name = fullName("player"),
            realm = realmName(),
            guid = plain(safe(UnitGUID, "player")),
            race = plain(raceFile),
            race_id = plain(raceId),
            class = plain(classFile),
            faction = plain(safe(UnitFactionGroup, "player")),
            level = levelOverride or plain(safe(UnitLevel, "player")),
            money = plain(safe(GetMoney)),
            map_id = mapID,
            zone_name = zoneName(),
            sub_zone = plain(safe(GetSubZoneText)),
            x = x,
            y = y,
            addon_version = VERSION,
            xp = plain(safe(UnitXP, "player")),
            xp_max = plain(safe(UnitXPMax, "player")),
            rested_xp = plain(safe(GetXPExhaustion)),
            resting = plain(safe(IsResting)),
            bind_location = plain(safe(GetBindLocation)),
            guild = plain(safe(GetGuildInfo, "player")),
            mounted = plain(safe(IsMounted)),
        },
    }
    local data = db.characters[charId].data
    local m = data.mounted and safe(ns.mount.current)
    data.mount = m and m.name or nil
    local rides = {}
    for name, r in pairs(ns.mount.seen() or {}) do
        rides[#rides + 1] = { name = name, spell = r.spell, last = r.last }
    end
    table.sort(rides, function(a, b) return (a.last or 0) > (b.last or 0) end)
    data.mounts = #rides > 0 and rides or nil
    data.weather, _, data.weather_intensity = currentWeather()
    _, data.sex = looks("player")
    data.game_time = gameTime()
    data.swimming = plain(safe(IsSwimming)) or nil
    data.pet = petOf("pet")
    for key, scan in pairs(scanners) do
        if dirty[key] then
            -- A failed scan (restricted or secret data) keeps the previous result.
            local result = safe(scan)
            if result ~= nil then
                cache[key] = result
                dirty[key] = false
            end
        end
        data[key] = cache[key]
    end
    if type(db.extra) == "table" and type(db.extra[charId]) == "table" then
        for key, value in pairs(db.extra[charId]) do data[key] = value end
    end
end

-- Maps 1411-1461 have backgrounds from the wiki map set; anything else (new
-- Forever zones) needs a one-off /adventure mapshot. Remind once per session.
local reminded = {}

local function remindMapBackground(mapID)
    if (mapID >= 1411 and mapID <= 1461) or reminded[mapID] then return end
    reminded[mapID] = true
    if type(db.mapShots) == "table" and db.mapShots[mapID] then return end
    say("這張地圖（" .. tostring(zoneName() or mapID) .. "）在 Dashboard 還沒有底圖，輸入 /adventure mapshot 可以補上")
end

-- Where a map lies in its continent's world coordinates (yards), asked of the client once
-- per map. With it the server turns map percent into real distances and joins zones.
local function recordMapRect(mapID)
    if type(db.mapRects) ~= "table" then db.mapRects = {} end
    if db.mapRects[mapID] or type(C_Map) ~= "table" or type(C_Map.GetWorldPosFromMapPos) ~= "function"
        or type(CreateVector2D) ~= "function" then return end
    local function corner(u, v)
        local continent, pos = safe(C_Map.GetWorldPosFromMapPos, mapID, CreateVector2D(u, v))
        if type(pos) ~= "table" or isSecret(pos) then return nil end
        local wx, wy
        if pos.GetXY then wx, wy = safe(pos.GetXY, pos) else wx, wy = pos.x, pos.y end
        wx, wy = plain(wx), plain(wy)
        if type(wx) ~= "number" or type(wy) ~= "number" then return nil end
        return plain(continent), math.floor(wx * 100 + 0.5) / 100, math.floor(wy * 100 + 0.5) / 100
    end
    local c0, x0, y0 = corner(0, 0)
    local c1, x1, y1 = corner(1, 1)
    if type(c0) ~= "number" or c0 ~= c1 or not x1 or x0 == x1 or y0 == y1 then return end
    local info = safe(C_Map.GetMapInfo, mapID)
    info = type(info) == "table" and info or {}
    if addEvent("MAP_RECT", { map_id = mapID, map_name = plain(info.name), parent_map_id = plain(info.parentMapID),
            map_type = plain(info.mapType), continent_id = c0,
            world_x0 = x0, world_y0 = y0, world_x1 = x1, world_y1 = y1 }) then
        db.mapRects[mapID] = true
    end
end

-- ------------------------------------------------------------ the way walked between samples
-- Looked at with the ground (every FAST s; twice a second here): how far the player went, in
-- yards, by how (walk, mount, swim, taxi, ghost: running back to the body), and where the way
-- turned. Of walk, the yards gone clearly faster than running (a cat or travel form, a ghost wolf,
-- a sprint) are also counted as walk_fast: a part of walk, not more of it. A position sample carries what was gathered since the one before: `moved` (yards by
-- how, those not 0) and `path` (the turns between, x1, y1, x2, y2... in map percent, at most
-- trail.MAX), so a winding way is not drawn and counted as one straight line. Nothing is stored
-- by itself: it waits for the next sample. Yards come from the map's size in the world.
-- (In ns, its settings and functions with it: the file is at Lua's 200 locals.)
ns.trail = { n = 0, sizes = {}, moved = {}, path = {},
    EVERY = 2,                          -- looks at the ground per look at the way (0.5 s)
    TURN = math.rad(20),                -- going more than this off the way it left the last point: a point
    GAP = 8,                            -- yards at least between two kept points
    MAX = 12,                           -- points at most with one sample (evenly thinned past it)
    FAST = 8.4 }                        -- yards a second on foot past which it is walk_fast (running is 7: 120% of it)

function ns.trail.mapSize(mapID)
    local trail = ns.trail
    local got = trail.sizes[mapID]
    if got ~= nil then return got or nil end
    trail.sizes[mapID] = false
    if type(C_Map) ~= "table" or type(C_Map.GetWorldPosFromMapPos) ~= "function" or type(CreateVector2D) ~= "function" then return nil end
    local function corner(u, v)
        local continent, pos = safe(C_Map.GetWorldPosFromMapPos, mapID, CreateVector2D(u, v))
        if type(pos) ~= "table" or isSecret(pos) then return nil end
        local wx, wy
        if pos.GetXY then wx, wy = safe(pos.GetXY, pos) else wx, wy = pos.x, pos.y end
        wx, wy = plain(wx), plain(wy)
        if type(wx) ~= "number" or type(wy) ~= "number" then return nil end
        return plain(continent), wx, wy
    end
    local c0, x0, y0 = corner(0, 0)
    local c1, x1, y1 = corner(1, 1)
    if type(c0) ~= "number" or c0 ~= c1 or not x1 or x0 == x1 or y0 == y1 then return nil end
    got = { w = math.abs(y1 - y0), h = math.abs(x1 - x0) }   -- across (map x) and down (map y), yards
    trail.sizes[mapID] = got
    return got
end

-- What made the player fast on foot (walk_fast), as parts of it: walk_travel (旅行形態, 幽魂之狼), walk_cat
-- (獵豹形態) by the form, and walk_dash by a speed buff (疾奔, 疾跑, 獵豹守護…); a cat dashing is both.
-- Asked only when fast, and kept a second, so the buffs are not looked through twice a second.
ns.trail.FORMS = { [783] = "walk_travel", [2645] = "walk_travel", [768] = "walk_cat" }
ns.trail.DASH = { [1850] = true, [9821] = true, [33357] = true, [2983] = true, [8696] = true, [11305] = true,
                  [5118] = true, [13159] = true }
function ns.trail.form()
    local i = plain(safe(GetShapeshiftForm))
    if type(i) ~= "number" or i == 0 then return nil, nil end
    local _, second, _, fourth = safe(GetShapeshiftFormInfo, i)
    local spell = plain(fourth)
    local name = type(plain(second)) == "string" and plain(second) or (type(spell) == "number" and ns.spellName and ns.spellName(spell)) or nil
    return spell, name
end

function ns.trail.fastBy()
    local trail = ns.trail
    if trail.byAt and trail.n - trail.byAt < 4 then return trail.by end     -- looked at within a second
    local out = {}
    local spell = trail.form()
    if spell and trail.FORMS[spell] then out[#out + 1] = trail.FORMS[spell] end
    for _, b in ipairs(safe(ns.mount.buffs) or {}) do
        if b.spell and trail.DASH[b.spell] then out[#out + 1] = "walk_dash" break end
    end
    trail.by, trail.byAt = out, trail.n
    return out
end

function ns.trail.how()
    local trail = ns.trail
    if plain(safe(UnitOnTaxi, "player")) then return "taxi" end
    if plain(safe(UnitIsDeadOrGhost, "player")) then return "ghost" end
    if plain(safe(IsSwimming)) then return "swim" end
    if plain(safe(IsMounted)) then return "mount" end
    return "walk"
end

function ns.trail.tick()
    local trail = ns.trail
    trail.n = trail.n + 1
    if trail.n % trail.EVERY ~= 0 or not db or not charId or not db.settings.locationEnabled then return end
    local mapID, x, y = getPosition()
    if not mapID or not x then trail.map = nil return end
    if trail.map ~= mapID then                         -- a new map: the way starts again here
        trail.map, trail.x, trail.y, trail.kx, trail.ky, trail.kh = mapID, x, y, x, y, nil
        trail.path = {}
        return
    end
    local size = trail.mapSize(mapID)
    if not size then trail.x, trail.y = x, y return end
    local dx, dy = (x - trail.x) / 100 * size.w, (y - trail.y) / 100 * size.h
    local d = math.sqrt(dx * dx + dy * dy)
    if d < 0.5 then return end                         -- standing (and the map's rounding): not moved
    if d > 40 then                                     -- 80 yards a second: a jump (a portal, a summon), not a way
        trail.x, trail.y, trail.kx, trail.ky, trail.kh = x, y, x, y, nil
        return
    end
    local how = trail.how()
    trail.moved[how] = (trail.moved[how] or 0) + d
    if how == "walk" then
        -- how fast now: the game's own speed, else the step itself (looked at every half second)
        local speed = plain(safe(GetUnitSpeed, "player"))
        if type(speed) ~= "number" or speed <= 0 then speed = d * 2 end
        if speed > trail.FAST then
            trail.moved.walk_fast = (trail.moved.walk_fast or 0) + d
            for _, k in ipairs(trail.fastBy()) do trail.moved[k] = (trail.moved[k] or 0) + d end
        end
    end
    if how ~= "taxi" then                              -- a flight's way is the flight master's, not kept
        -- the way it is going now (this half second) against the way it left the last kept point (kh): a sharp
        -- turn keeps the corner, a long bend a point each TURN of it. A short step (stopping, starting) says
        -- too little of a way to be taken as one.
        if d >= 2 then
            local step = math.atan2(dy, dx)
            if not trail.kh then
                trail.kh = step
            else
                local turn = math.abs(step - trail.kh)
                if turn > math.pi then turn = 2 * math.pi - turn end
                local bx, by = (trail.x - trail.kx) / 100 * size.w, (trail.y - trail.ky) / 100 * size.h
                if turn > trail.TURN and math.sqrt(bx * bx + by * by) >= trail.GAP then
                    local path = trail.path
                    path[#path + 1] = math.floor(trail.x * 100 + 0.5) / 100
                    path[#path + 1] = math.floor(trail.y * 100 + 0.5) / 100
                    trail.kx, trail.ky, trail.kh = trail.x, trail.y, step
                end
            end
        end
    end
    trail.x, trail.y = x, y
end

-- What a sample carries of the way since the one before; taken, it starts again.
function ns.trail.take(mapID)
    local trail = ns.trail
    local moved, path = nil, nil
    for how, yards in pairs(trail.moved) do
        if yards >= 1 then
            moved = moved or {}
            moved[how] = math.floor(yards * 10 + 0.5) / 10
        end
    end
    local p = trail.path
    if trail.map == mapID and #p >= 2 then
        local n = #p / 2
        if n > trail.MAX then                          -- too many turns (circling about): thinned evenly
            local kept = {}
            for i = 1, trail.MAX do
                local k = math.floor((i - 0.5) * n / trail.MAX)
                kept[#kept + 1], kept[#kept + 2] = p[2 * k + 1], p[2 * k + 2]
            end
            p = kept
        end
        path = p
    end
    trail.moved, trail.path = {}, {}
    return moved, path
end

local function samplePosition(force)
    if not db or not db.settings.locationEnabled then return end
    local mapID, x, y = getPosition()
    if not mapID or not x then return end
    local t = now()
    local s = db.settings
    local about, word = getAbout()
    local moved = last.map ~= mapID or not last.x
        or math.abs(x - last.x) >= s.minMove or math.abs(y - last.y) >= s.minMove
        or word ~= (last.about or "")              -- got on a mount, into the water... where they stood
    if not (force or moved or (t - last.t) >= s.heartbeat) then return end
    local sample = { map_id = mapID, x = x, y = y, zone_name = zoneName() }
    for k, v in pairs(about) do sample[k] = v end
    sample.moved, sample.path = ns.trail.take(mapID)
    if addEvent("LOCATION_SAMPLE", sample) then
        last.map, last.x, last.y, last.t, last.about = mapID, x, y, t, word
        takeSnapshot() -- keep the snapshot current while position data is valid
        remindMapBackground(mapID)
        pcall(recordMapRect, mapID)
    end
end

-- ------------------------------------------------------------ the ground
-- What the ground is like, for routes: what only being there tells (the game gives no heights
-- and no walls to an addon). One kind of event, TERRAIN, its `kind` saying what was found:
--   fall       fell for a while, not a hop: where it began (x, y) and ended (to_x, to_y), for how
--              long (seconds), about how far down (drop_yards, reckoned as a step off an edge, so a
--              jump or a slow fall makes it less), health lost (hurt) and landing in water (water).
--              A cliff edge, and how high it is.
--   blocked    running and not getting anywhere for two seconds: a wall, a fence, a slope too steep.
--              facing (radians, 0 north, turning left) is the way that was blocked. Once a spot.
--   breath     went under water (the breath bar): the water is deep here. surfaced: came up again,
--              after seconds.
--   fatigue    swam out too far (the fatigue bar): the open sea begins here. fatigue_end: back.
--   subzone    came into a named place, or out of one (from, to): edges of villages, camps, caves.
--   indoors, outdoors   went under a roof or out again: doors of caves and buildings.
-- Not while flying or on a flight path, and only where the client gives a position.
local FAST = 0.25                       -- seconds between looks at the ground
local GRAVITY, TERMINAL = 19.29, 60.15  -- the game's fall: yards/s² and yards/s at most
local FALL_SHORTEST = 1.25              -- a jump on flat ground is in the air about 0.8 s
local STILL, BLOCKED_AFTER = 0.05, 2    -- map points moved at most, seconds running
local ground = { blocked = {}, told = {} }
local fastTicker

local function clock()
    local t = plain(safe(GetTime))
    if type(t) == "number" then return t end
    ground.fake = (ground.fake or 0) + FAST       -- no clock: count the looks
    return ground.fake
end

local function dropYards(s)
    local full = TERMINAL / GRAVITY
    if s <= full then return 0.5 * GRAVITY * s * s end
    return 0.5 * GRAVITY * full * full + TERMINAL * (s - full)
end

local function round(v, n)
    local m = 10 ^ (n or 0)
    return math.floor(v * m + 0.5) / m
end

local function terrainNote(kind, payload)
    payload = payload or {}
    if payload.map_id == nil then
        local mapID, x, y = getPosition()
        if not mapID or not x then return nil end
        payload.map_id, payload.x, payload.y = mapID, x, y
    end
    payload.kind, payload.zone_name = kind, zoneName()
    if plain(safe(IsSwimming)) then payload.swimming = true end
    return addEvent("TERRAIN", payload)
end

-- Some notes come in bursts (diving again and again): not the same kind twice within this long.
local function quiet(kind, seconds)
    local t = now()
    if ground.told[kind] and t - ground.told[kind] < seconds then return false end
    ground.told[kind] = t
    return true
end

-- A named place counts once the player has been in it a while (ground.HOLD), so walking along the
-- edge of a village does not note it again and again.
ground.HOLD = 3                         -- seconds (main chunk is at Lua's 200-local limit)
local function checkSubzone()
    if not charId then return end
    local sub = plain(safe(GetSubZoneText))
    if type(sub) ~= "string" then return end
    if ground.subzone == nil then ground.subzone = sub return end     -- the first look tells nothing
    if sub == ground.subzone then ground.nextSub = nil return end
    local t = clock()
    if not ground.nextSub or ground.nextSub.name ~= sub then
        ground.nextSub = { name = sub, t = t }
        return
    end
    if t - ground.nextSub.t < ground.HOLD then return end
    local before = ground.subzone
    ground.subzone, ground.nextSub = sub, nil
    if not db.settings.locationEnabled then return end
    terrainNote("subzone", { from = before ~= "" and before or nil, to = sub ~= "" and sub or nil })
end

-- What the last test could not tell: whether the game answers the questions asked of it. Kept in
-- db.debug.ground: what kind of answer each gave (number, true/false, secret, nothing), the
-- longest stand-still while moving, whether a roof was ever seen, and the last error.
function ground.seen(name, v)
    local d = db.debug and db.debug.ground
    if type(d) ~= "table" then return end
    local k = v == nil and "nil" or isSecret(v) and "secret" or type(v)
    d[name] = d[name] or {}
    d[name][k] = (d[name][k] or 0) + 1
end

function ground.moving()
    -- moving is asked two ways: the speed (secret when the game restricts unit stats) and
    -- IsPlayerMoving (which stays true while running into a wall)
    local rawSpeed = safe(GetUnitSpeed, "player")
    local rawMoving = safe(IsPlayerMoving)
    ground.seen("speed", rawSpeed)
    ground.seen("moving", rawMoving)
    local speed, moving = plain(rawSpeed), plain(rawMoving)
    if moving == true then return true end
    if type(speed) == "number" then return speed > 0 end
    return false
end

local function groundTick()
    if not db or not charId or not db.settings.locationEnabled then return end
    checkSubzone()
    local mapID, x, y = getPosition()
    if not mapID or not x or plain(safe(UnitOnTaxi, "player")) or plain(safe(IsFlying))
        or plain(safe(UnitIsDeadOrGhost, "player")) then
        ground.falling, ground.still = nil, nil
        return
    end
    local t = clock()
    -- falls
    -- in water the game may say falling while sinking or bobbing (11 s, "585 yards", off a shore):
    -- a fall ends where the water begins, and none starts in it
    local swimming = plain(safe(IsSwimming)) and true or false
    local falling = plain(safe(IsFalling)) and not swimming and true or false
    if falling and not ground.falling then
        ground.falling = { t = t, map = mapID, x = x, y = y, hp = plain(safe(UnitHealth, "player")) }
    elseif not falling and ground.falling then
        local f = ground.falling
        ground.falling = nil
        local s = t - f.t
        if s >= FALL_SHORTEST and s <= 20 and f.map == mapID then
            local hp = plain(safe(UnitHealth, "player"))
            terrainNote("fall", { map_id = mapID, x = f.x, y = f.y, to_x = x, to_y = y, seconds = round(s, 2),
                drop_yards = round(dropYards(s)),
                hurt = type(hp) == "number" and type(f.hp) == "number" and f.hp > hp and f.hp - hp or nil,
                water = swimming or nil })
        end
    end
    -- running into something
    if ground.moving() and not falling and not plain(safe(UnitAffectingCombat, "player")) then
        local st = ground.still
        if not st or st.map ~= mapID or math.abs(x - st.x) > STILL or math.abs(y - st.y) > STILL then
            ground.still = { map = mapID, x = x, y = y, t = t }
        else
            local d = db.debug and db.debug.ground
            if type(d) == "table" and t - st.t > (d.longest_still or 0) then d.longest_still = round(t - st.t, 2) end
        end
        if st and ground.still == st and t - st.t >= BLOCKED_AFTER and not st.done then
            st.done = true
            local known = false
            for _, b in ipairs(ground.blocked) do
                if b.map == mapID and math.abs(b.x - x) < 0.5 and math.abs(b.y - y) < 0.5 and now() - b.t < 600 then
                    known = true
                end
            end
            if not known and quiet("blocked", 10) then
                local facing = plain(safe(GetPlayerFacing))
                terrainNote("blocked", { map_id = mapID, x = x, y = y,
                    facing = type(facing) == "number" and round(facing, 2) or nil })
                table.insert(ground.blocked, { map = mapID, x = x, y = y, t = now() })
                if #ground.blocked > 50 then table.remove(ground.blocked, 1) end
            end
        end
    else
        ground.still = nil
    end
    -- under a roof or not: the same answer twice running, so a doorway does not flicker
    if type(IsIndoors) == "function" then
        local raw = safe(IsIndoors)
        ground.seen("indoors", raw)
        local inside = plain(raw) and true or false
        if ground.indoors == nil then
            ground.indoors = inside
        elseif inside ~= ground.indoors then
            if ground.turning == inside then
                ground.indoors, ground.turning = inside, nil
                terrainNote(inside and "indoors" or "outdoors", { map_id = mapID, x = x, y = y })
            else
                ground.turning = inside
            end
        else
            ground.turning = nil
        end
    end
end

-- The breath and fatigue bars (the game's "mirror timers").
local function mirrorTimer(name, started)
    if not charId or not db or not db.settings.locationEnabled then return end
    name = plain(name)
    if name == "BREATH" then
        if started then
            ground.under = now()
            if quiet("breath", 30) then terrainNote("breath") end
        elseif ground.under then
            local s = now() - ground.under
            ground.under = nil
            if quiet("surfaced", 30) then terrainNote("surfaced", { seconds = s }) end
        end
    elseif name == "EXHAUSTION" then
        if started then
            ground.tired = true
            if quiet("fatigue", 30) then terrainNote("fatigue") end
        elseif ground.tired then                  -- the game also stops bars that never started
            ground.tired = nil
            if quiet("fatigue_end", 30) then terrainNote("fatigue_end") end
        end
    end
end

local function startTicker()
    if ticker or type(C_Timer) ~= "table" or type(C_Timer.NewTicker) ~= "function" then return end
    ticker = C_Timer.NewTicker(db.settings.locationInterval, function()
        samplePosition(false)
        if ns.onTick then ns.onTick() end
        if ns.auto then pcall(ns.auto.tick) end
    end)
    fastTicker = fastTicker or C_Timer.NewTicker(FAST, function()
        local okWay, errWay = pcall(ns.trail.tick)
        if not okWay and db and type(db.debug) == "table" then db.debug.trail = tostring(errWay):sub(1, 200) end
        local ok, err = pcall(groundTick)
        if not ok and db and type(db.debug) == "table" and type(db.debug.ground) == "table" then
            local d = db.debug.ground
            d.errors, d.error = (d.errors or 0) + 1, tostring(err):sub(1, 200)
        end
    end)
    checkSubzone()
end

-- ------------------------------------------------------------ events
local handlers = {}

function handlers.ADDON_LOADED(name)
    if name == ADDON_NAME then initDB() end
end

function handlers.PLAYER_LOGIN()
    if not db then initDB() end
    charId, myGuid = resolveCharacterId()
    takeSnapshot()
    if type(db.debug) ~= "table" then db.debug = {} end
    db.debug.unregistered_events = ns.unregistered or {}      -- saved for diagnosis
    db.debug.version_loaded = now()                           -- when this copy of the addon started
    db.debug.ground = { at = now() }                          -- what the ground questions were answered (see seen)
    if next(ns.blocked or {}) then                            -- calls refused before the saved table existed
        if type(db.debug.blocked) ~= "table" then db.debug.blocked = {} end
        for key, n in pairs(ns.blocked) do db.debug.blocked[key] = (db.debug.blocked[key] or 0) + n end
        ns.blocked = {}
    end
    local _, build, _, toc = safe(GetBuildInfo)
    addEvent("SESSION_START", {
        level = plain(safe(UnitLevel, "player")),
        addon_version = VERSION,
        build = plain(build),
        interface = plain(toc),
    })
    -- Right at login the client still reports the continent map; wait for the zone.
    if type(C_Timer) == "table" and type(C_Timer.After) == "function" then
        -- Not forced: skipped when the zone-change handler already stored this position.
        C_Timer.After(3, function()
            samplePosition(false)
            ns.initCounters()
            ns.syncGroup()          -- still grouped after a reload, or left while offline
            if db.settings.requestPlayed then safe(RequestTimePlayed) end
            checkCombatLog()
            pcall(ns.bindAIShot)
            pcall(ns.checkWeather)
        end)
    else
        samplePosition(true)
        checkCombatLog()
        pcall(ns.checkWeather)
    end
    startTicker()
    pcall(ns.createButton) -- UI problems must never stop data collection
    if ns.initThreatPanel then pcall(ns.initThreatPanel) end
end

function handlers.ZONE_CHANGED_NEW_AREA()
    if not charId then return end
    local mapID, x, y = getPosition()
    addEvent("ZONE_CHANGED", { map_id = mapID, x = x, y = y, zone_name = zoneName() })
    if ns.checkInstance then ns.checkInstance() end
    takeSnapshot()
    samplePosition(true)
    checkSubzone()
    if ns.checkWeather then ns.checkWeather() end
end

-- Within a zone: into or out of a named place (ZONE_CHANGED), or a part of one under a roof.
function handlers.ZONE_CHANGED() checkSubzone() end
function handlers.ZONE_CHANGED_INDOORS() checkSubzone() end
function handlers.MIRROR_TIMER_START(name) mirrorTimer(name, true) end
function handlers.MIRROR_TIMER_STOP(name) mirrorTimer(name, false) end

function handlers.PLAYER_LEVEL_UP(level)
    if not charId then return end
    level = plain(level)
    addEvent("LEVEL_UP", { level = level })
    dirty.stats = true
    takeSnapshot(type(level) == "number" and level or nil)
end

-- No snapshot at PLAYER_LOGOUT: verified in game that position (and likely other
-- values) are already unavailable then and would overwrite good data.

-- Position fields shared by gameplay events.
local function here(payload)
    local mapID, x, y = getPosition()
    payload.map_id, payload.x, payload.y, payload.zone_name = mapID, x, y, zoneName()
    payload.game_time = gameTime()
    return payload
end

-- Weather: an event when it turns (clear to rain, rain to snow...), or when its strength moves
-- by a quarter and a minute has passed since the last one (rain fades in and out slowly and the
-- game may say so many times). The snapshot always carries the weather of the moment.
local lastWeather = { name = nil, strength = nil, t = 0 }
local function checkWeather()
    if not charId then return end
    local name, kind, strength = currentWeather()
    if not name then return end
    local t = now()
    local turned = name ~= lastWeather.name
    local moved = strength and lastWeather.strength and math.abs(strength - lastWeather.strength) >= 0.25
        and t - lastWeather.t >= 60
    if not turned and not moved then return end
    -- Right at login the game tells the weather before it knows the zone (continent map, no
    -- zone name, seen in game): try again a little later so the entry says where it was.
    local zone = zoneName()
    if (zone == nil or zone == "") and type(C_Timer) == "table" and type(C_Timer.After) == "function" then
        if not lastWeather.waiting then
            lastWeather.waiting = true
            C_Timer.After(3, function() lastWeather.waiting = nil checkWeather() end)
        end
        return
    end
    -- At login the weather is "found", not "changed": stored the same, so the day starts known.
    if addEvent("WEATHER_CHANGED", here({ weather = name, weather_type = kind, intensity = strength,
            previous = lastWeather.name })) then
        lastWeather.name, lastWeather.strength, lastWeather.t = name, strength, t
    end
end
ns.checkWeather = checkWeather
function handlers.WEATHER_CHANGED()
    checkWeather()
    local c = db and charId and db.characters[charId]
    if c and type(c.data) == "table" then
        local name, _, strength = currentWeather()
        c.data.weather, c.data.weather_intensity = name, strength
    end
end

-- The client loads item data lazily; rescan once it arrives so prices and stats fill in.
function handlers.GET_ITEM_INFO_RECEIVED() dirty.equipment, dirty.bags = true, true end
-- Gear changed, or a set of the equipment manager saved, put on or deleted: the snapshot taken again a moment
-- after (once, however many of these come together), not left to the next position sample. Standing still, that
-- came only once a minute, so a set saved and then /reload or logout within the minute was saved as it was before.
-- Taken only where the position can be read (as samplePosition does), never with it missing.
function ns.snapshotSoon()
    if ns.snapshotDue or type(C_Timer) ~= "table" or type(C_Timer.After) ~= "function" then return end
    ns.snapshotDue = true
    C_Timer.After(1, function()
        ns.snapshotDue = nil
        local mapID, x = getPosition()
        if mapID and x then takeSnapshot() end
    end)
end
function handlers.PLAYER_EQUIPMENT_CHANGED()
    dirty.equipment, dirty.stats, dirty.equipment_sets = true, true, true
    ns.snapshotSoon()
end
function handlers.EQUIPMENT_SETS_CHANGED()
    dirty.equipment_sets = true
    ns.snapshotSoon()
end

-- A set of the equipment manager put on: noted with its name, and the sets read again (which is worn).
function handlers.EQUIPMENT_SWAP_FINISHED(result, setID)
    dirty.equipment_sets = true
    ns.snapshotSoon()
    setID = plain(setID)
    if not charId or not plain(result) or type(setID) ~= "number" then return end
    local name = type(C_EquipmentSet) == "table" and plain((safe(C_EquipmentSet.GetEquipmentSetInfo, setID))) or nil
    addEvent("EQUIPMENT_SET_SWAPPED", here({ set_id = setID, name = name }))
end
function handlers.SKILL_LINES_CHANGED() dirty.professions = true end
function handlers.SPELLS_CHANGED() dirty.spells = true end

-- A spell learned (from a trainer, a book, a quest, a level): noted with its name and rank, and
-- the spell book read again.
function handlers.LEARNED_SPELL_IN_SKILL_LINE(spellID)
    dirty.spells = true
    spellID = plain(spellID)
    if not charId or type(spellID) ~= "number" then return end
    local S = type(C_Spell) == "table" and C_Spell or {}
    local name = plain(safe(S.GetSpellName, spellID)) or plain((safe(GetSpellInfo, spellID)))
    local rank = plain(safe(S.GetSpellSubtext, spellID))
    addEvent("SPELL_LEARNED", here({ spell_id = spellID, name = name,
        rank = type(rank) == "string" and rank ~= "" and rank or nil }))
end

local function questTitle(id)
    local title = type(C_QuestLog) == "table" and plain(safe(C_QuestLog.GetTitleForQuestID, id)) or nil
    if type(title) == "string" and title ~= "" then questTitles[id] = title end
    return questTitles[id]
end

-- What a quest asks and why, as the quest log tells it. The log shows the selected quest, so
-- this one is selected for the moment and the player's own choice put back.
local function questText(id)
    if type(C_QuestLog) ~= "table" then return nil end
    local index = plain(safe(C_QuestLog.GetLogIndexForQuestID, id))
    if type(index) ~= "number" then return nil end
    local before = plain(safe(C_QuestLog.GetSelectedQuest))
    safe(C_QuestLog.SetSelectedQuest, id)
    local description, objectives = safe(GetQuestLogQuestText, index)
    if before then safe(C_QuestLog.SetSelectedQuest, before) end
    return plain(description), plain(objectives)
end

local function questGoals(id)
    local out = {}
    local list = type(C_QuestLog) == "table" and safe(C_QuestLog.GetQuestObjectives, id)
    if type(list) ~= "table" then return out end
    for _, o in ipairs(list) do
        if type(o) == "table" and plain(o.text) then
            out[#out + 1] = { text = plain(o.text), have = plain(o.numFulfilled), need = plain(o.numRequired),
                              done = plain(o.finished) and true or false }
        end
    end
    return out
end

function handlers.QUEST_ACCEPTED(questID)
    questID = plain(questID)
    if not charId or type(questID) ~= "number" then return end
    local description, objectives = questText(questID)
    addEvent("QUEST_ACCEPTED", here({ quest_id = questID, quest_name = questTitle(questID),
                                     description = description, objectives_text = objectives,
                                     objectives = questGoals(questID) }))
    dirty.quests = true
end

-- A quest's goals moving on (wolves 3/10 -> 4/10). The first look at a quest only remembers
-- where it stood, so a login or a /reload writes nothing.
local goalsSeen = {}
local function checkGoals()
    if not charId or type(C_QuestLog) ~= "table" then return end
    local n = plain(safe(C_QuestLog.GetNumQuestLogEntries))
    if type(n) ~= "number" then return end
    for i = 1, n do
        local info = safe(C_QuestLog.GetInfo, i)
        local id = type(info) == "table" and not info.isHeader and not info.isHidden and plain(info.questID)
        if type(id) == "number" then
            local was = goalsSeen[id]
            local goals = questGoals(id)
            local now_ = {}
            for k, o in ipairs(goals) do
                now_[k] = o.have or (o.done and 1 or 0)
                if was and type(o.have) == "number" and o.have > (was[k] or 0) then
                    addEvent("QUEST_PROGRESS", here({ quest_id = id, quest_name = questTitle(id), objective = o.text,
                                                     have = o.have, need = o.need, done = o.done or nil }))
                end
            end
            goalsSeen[id] = now_
        end
    end
end
local goalsWaiting
function handlers.QUEST_LOG_UPDATE()
    dirty.quests = true
    if goalsWaiting then return end
    if type(C_Timer) == "table" and type(C_Timer.After) == "function" then
        goalsWaiting = true                          -- the log says it changed many times in a row
        C_Timer.After(0.5, function() goalsWaiting = nil pcall(checkGoals) end)
    else
        pcall(checkGoals)
    end
end

local turnedIn = {}

function handlers.QUEST_TURNED_IN(questID, xpReward, moneyReward)
    questID = plain(questID)
    if not charId or type(questID) ~= "number" then return end
    turnedIn[questID] = true
    if ns.questMoney then ns.questMoney() end
    addEvent("QUEST_COMPLETED", here({
        quest_id = questID, quest_name = questTitle(questID),
        xp_reward = plain(xpReward), money_reward = plain(moneyReward),
    }))
    dirty.quests, dirty.quests_done = true, true
end

-- QUEST_REMOVED fires for turn-ins as well as abandons. Only a removal with no
-- matching turn-in is stored, and it is not labelled "abandoned": the client
-- does not say whether the quest was abandoned or failed.
function handlers.QUEST_REMOVED(questID)
    questID = plain(questID)
    if not charId or type(questID) ~= "number" then return end
    local function finish()
        if turnedIn[questID] then
            turnedIn[questID] = nil
            return
        end
        addEvent("QUEST_REMOVED", here({ quest_id = questID, quest_name = questTitles[questID] }))
        dirty.quests = true
    end
    if type(C_Timer) == "table" and type(C_Timer.After) == "function" then
        C_Timer.After(1, finish) -- the turn-in event may arrive just after this one
    else
        finish()
    end
end

-- After a death: the spirit let go (a ghost at the graveyard), and alive again. PLAYER_ALIVE comes when
-- the spirit is released and when someone raises the body before that (and at login, which is neither);
-- PLAYER_UNGHOST when a ghost lives again, at the body or at the spirit healer.
local fallen
function handlers.PLAYER_DEAD()
    if not charId then return end
    fallen = "dead"
    addEvent("PLAYER_DIED", here({ level = plain(safe(UnitLevel, "player")) }))
end
function handlers.PLAYER_ALIVE()
    if not charId or not fallen then return end
    if plain(safe(UnitIsGhost, "player")) then
        if fallen == "dead" then
            fallen = "ghost"
            addEvent("SPIRIT_RELEASED", here({}))
        end
    else
        addEvent("PLAYER_REVIVED", here({ ghost = fallen == "ghost" }))
        fallen = nil
    end
end
function handlers.PLAYER_UNGHOST()
    if not charId then return end
    fallen = nil
    addEvent("PLAYER_REVIVED", here({ ghost = true }))
end

-- The loot channel also announces things that were not picked up: crafted items, and items
-- handed over by a vendor or a quest. The client's own message formats tell them apart, in
-- whatever language it runs: the longest fixed piece of each format is looked for in the text.
local LOOT_FORMATS = {
    created = { "LOOT_ITEM_CREATED_SELF", "LOOT_ITEM_CREATED_SELF_MULTIPLE", "TRADESKILL_LOG_FIRSTPERSON",
                "TRADESKILL_LOG_THIRDPERSON" },
    received = { "LOOT_ITEM_PUSHED_SELF", "LOOT_ITEM_PUSHED_SELF_MULTIPLE", "LOOT_ITEM_PUSHED",
                 "LOOT_ITEM_PUSHED_MULTIPLE" },
}
local lootMarks
local function lootKind(text)
    if not lootMarks then
        lootMarks = {}
        for kind, names in pairs(LOOT_FORMATS) do
            for _, name in ipairs(names) do
                local fmt = _G[name]
                if type(fmt) == "string" then
                    local best = ""
                    for piece in fmt:gsub("%%%d*%$?[sd]", "\0"):gmatch("[^%z]+") do
                        if #piece > #best then best = piece end
                    end
                    if #best >= 4 then lootMarks[#lootMarks + 1] = { kind, best } end
                end
            end
        end
    end
    for _, mark in ipairs(lootMarks) do
        if text:find(mark[2], 1, true) then return mark[1] end
    end
    return nil                                     -- an ordinary pick-up
end

-- Loot lines are localised text; only the item link inside is parsed.
function handlers.CHAT_MSG_LOOT(text, ...)
    text = plain(text)
    if not charId or type(text) ~= "string" then return end
    -- Group loot rolls ("[Loot]: X selected Greed for [item]", "... won [item]") start with a
    -- link to the roll window. They announce choices, not pick-ups: the pick-up has its own line.
    local firstLink = text:match("|H(%a+):")
    if firstLink and firstLink ~= "item" then return end
    local guid = plain((select(11, ...)))
    local id = tonumber(text:match("|Hitem:(%d+)"))
    local name = text:match("|Hitem:[^|]*|h%[(.-)%]|h") or text:match("%[(.-)%]")
    if type(guid) == "string" and guid ~= "" and guid ~= myGuid then
        -- Someone else's loot: kept only for members of the current group, under their name.
        local mate = groupGuids[guid]
        if mate and id then
            addEvent("PARTY_LOOT", {
                looter = mate, item_id = id, item_name = name,
                count = tonumber(text:match("|h|rx(%d+)")) or 1, sell_price = sellPrice(id),
                how = lootKind(text),
            })
        end
        return
    end
    if not id then return end
    addEvent("ITEM_LOOTED", here({
        item_id = id,
        item_name = name,
        count = tonumber(text:match("|h|rx(%d+)")) or 1,
        sell_price = sellPrice(id),
        how = lootKind(text),                      -- "created" / "received"; nil when picked up
    }))
end

-- Names of recently targeted units, so a kill can be given a name.
local seenNames, seenOrder = {}, {}

function handlers.PLAYER_TARGET_CHANGED()
    local guid, name = plain(safe(UnitGUID, "target")), plain(safe(UnitName, "target"))
    if type(guid) ~= "string" or type(name) ~= "string" then return end
    if not seenNames[guid] then
        seenOrder[#seenOrder + 1] = guid
        if #seenOrder > 100 then seenNames[table.remove(seenOrder, 1)] = nil end
    end
    seenNames[guid] = name
    ns.pvp.look("target")
end

-- Players of the other faction, seen as the target or under the mouse: who they are (race, class,
-- level, faction), written as ENEMY_PLAYER_SEEN once per player in half an hour (or when the level
-- moved), so a fight in the combat log can later say whom it was against. A killing blow on a player
-- by the character or a group member is ENEMY_PLAYER_KILLED, with what was seen of them.
ns.pvp = { seen = {}, info = {} }
-- ns.pvp.read(unit, any): who a player unit is, or nil with why not; `any` (for /adventure pvptest)
-- lets one's own faction through, so the reading can be tried without meeting the other faction.
function ns.pvp.read(unit, any)
    if plain(safe(UnitIsPlayer, unit)) ~= true then return nil, "不是玩家" end
    local guid = plain(safe(UnitGUID, unit))
    if type(guid) ~= "string" or guid == myGuid or not guid:match("^Player%-") then return nil, "是自己或讀不到 GUID" end
    local faction, factionName = safe(UnitFactionGroup, unit)
    faction = plain(faction)
    if faction ~= "Alliance" and faction ~= "Horde" then return nil, "讀不到陣營" end
    if faction == plain(safe(UnitFactionGroup, "player")) and not any then return nil, "同陣營" end
    local name, realm = safe(UnitName, unit)
    name, realm = plain(name), plain(realm)
    if type(name) ~= "string" or name == "" then return nil, "讀不到名字" end
    local race, raceFile = safe(UnitRace, unit)
    local class, classFile = safe(UnitClass, unit)
    local level = plain(safe(UnitLevel, unit))
    local info = {
        guid = guid, name = name, realm = (type(realm) == "string" and realm ~= "") and realm or nil,
        faction = faction, faction_name = plain(factionName), race = plain(race), race_file = plain(raceFile),
        class = plain(class), class_file = plain(classFile), sex = SEX[plain(safe(UnitSex, unit))],
        level = (type(level) == "number" and level > 0) and level or nil,   -- -1 is "??": too far above
    }
    return info
end
function ns.pvp.look(unit)
    if not charId then return end
    local info = ns.pvp.read(unit)
    if not info then return end
    local guid = info.guid
    ns.pvp.info[guid] = info
    local t, last = now(), ns.pvp.seen[guid]
    if last and t - last.t < 1800 and last.level == info.level then return end
    ns.pvp.seen[guid] = { t = t, level = info.level }
    local p = here({})
    for k, v in pairs(info) do p[k] = v end
    p.hostile = plain(safe(UnitIsEnemy, "player", unit)) == true or nil
    addEvent("ENEMY_PLAYER_SEEN", p)
end
function ns.pvp.killed(guid, mate)
    local who = ns.pvp.info[guid] or {}
    addEvent("ENEMY_PLAYER_KILLED", here({
        victim_guid = guid, victim_name = who.name or seenNames[guid], realm = who.realm, faction = who.faction,
        race = who.race, race_file = who.race_file, class = who.class, class_file = who.class_file, level = who.level,
        player_level = plain(safe(UnitLevel, "player")), killed_by = mate,
    }))
end
function handlers.UPDATE_MOUSEOVER_UNIT() ns.pvp.look("mouseover") end

-- ------------------------------------------------------------ groups
-- A group session runs from joining a party or raid until leaving it. Its id and roster are
-- kept in the saved table so a /reload or a disconnect in the middle does not split it.

local function savedGroup()
    if type(db.groups) ~= "table" then db.groups = {} end
    return db.groups[charId]
end

-- Group loot rolls, once each roll is over: who chose need or greed and what each rolled, and who
-- won. The game keeps these in its loot history; the history is asked again after a /reload, so
-- the rolls already written are remembered in the saved file for two days.
local ROLL_CHOICE = { [0] = "need", [1] = "need_offspec", [2] = "transmog", [3] = "greed", [4] = "none", [5] = "pass" }
function handlers.LOOT_HISTORY_UPDATE_DROP(encounterID, listKey)
    if not charId or not db or type(C_LootHistory) ~= "table" then return end
    encounterID, listKey = plain(encounterID), plain(listKey)
    local drop = safe(C_LootHistory.GetSortedInfoForDrop, encounterID, listKey)
    if type(drop) ~= "table" then return end
    local winner = type(drop.winner) == "table" and drop.winner or nil
    local passed = plain(drop.allPassed) and true or nil
    if not winner and not passed then return end     -- still being rolled for
    local link = plain(drop.itemHyperlink)
    local key = table.concat({ tostring(encounterID), tostring(listKey), tostring(plain(drop.startTime)), tostring(link) }, ":")
    if type(db.rollsSeen) ~= "table" then db.rollsSeen = {} end
    if db.rollsSeen[key] then return end
    local t = now()
    for k, at in pairs(db.rollsSeen) do
        if t - at > 2 * 86400 then db.rollsSeen[k] = nil end
    end
    db.rollsSeen[key] = t
    local rolls = {}
    for _, r in ipairs(type(drop.rollInfos) == "table" and drop.rollInfos or {}) do
        if type(r) == "table" and plain(r.playerName) then
            rolls[#rolls + 1] = { name = plain(r.playerName), class = plain(r.playerClass),
                                  choice = ROLL_CHOICE[plain(r.state)], roll = plain(r.roll),
                                  won = plain(r.isWinner) and true or nil, me = plain(r.isSelf) and true or nil }
        end
    end
    addEvent("LOOT_ROLL", here({
        item_id = link and tonumber(link:match("item:(%d+)")), item_name = link and link:match("%[(.-)%]"),
        winner = winner and plain(winner.playerName), winner_roll = winner and plain(winner.roll),
        all_passed = passed, rolls = rolls, encounter_id = encounterID, group_id = (savedGroup() or {}).id,
    }))
end

-- Current members other than the player, and whether every name is known yet.
local function roster()
    if not plain(safe(IsInGroup)) then return nil end
    local raid = plain(safe(IsInRaid)) and true or false
    local n = plain(safe(GetNumGroupMembers))
    n = type(n) == "number" and n or 0
    local out, me = {}, plain(safe(UnitName, "player"))
    groupGuids, groupUnits, petOwners = {}, {}, {}
    local myPet = plain(safe(UnitGUID, "pet"))
    if type(myPet) == "string" then petOwners[myPet] = "" end
    for i = 1, raid and n or 4 do
        local unit = (raid and "raid" or "party") .. i
        local name = plain(safe(UnitName, unit))
        if type(name) == "string" and name ~= "" and name ~= me and name ~= UNKNOWNOBJECT then
            local _, class = safe(UnitClass, unit)
            local guid = plain(safe(UnitGUID, unit))
            local race, sex = looks(unit)
            out[#out + 1] = { name = name, class = plain(class), level = plain(safe(UnitLevel, unit)),
                              race = race, sex = sex, pet = petOf((raid and "raidpet" or "partypet") .. i) }
            if type(guid) == "string" then groupGuids[guid] = name end
            groupUnits[name] = unit
            local pet = plain(safe(UnitGUID, (raid and "raidpet" or "partypet") .. i))
            if type(pet) == "string" then petOwners[pet] = name end
        end
    end
    return out, raid, #out >= n - 1
end

local function syncGroup()
    if not charId or not db then return end
    local members, raid, complete = roster()
    local g = savedGroup()
    if members and not g then
        g = { id = db.installationId .. ":g" .. now(), started = now(), members = {} }
        for _, m in ipairs(members) do g.members[m.name] = (tonumber(m.level) or 0) > 0 and m.level or true end
        db.groups[charId] = g
        addEvent("GROUP_JOINED", here({
            group_id = g.id, members = members, size = #members + 1, raid = raid,
            leader = plain(safe(UnitIsGroupLeader, "player")) and true or false,
        }))
    elseif members and g then
        if type(g.members) ~= "table" then g.members = {} end
        local present = {}
        for _, m in ipairs(members) do
            present[m.name] = true
            local known = (tonumber(m.level) or 0) > 0
            if not g.members[m.name] then
                g.members[m.name] = known and m.level or true
                addEvent("GROUP_MEMBER_JOINED", { group_id = g.id, name = m.name, class = m.class, level = m.level,
                                                  race = m.race, sex = m.sex })
            elseif g.members[m.name] == true and known then
                -- A member too far away reports level 0; fill it in once they come into range.
                g.members[m.name] = m.level
                addEvent("GROUP_MEMBER_JOINED", { group_id = g.id, name = m.name, class = m.class, level = m.level,
                                                  race = m.race, sex = m.sex, update = true })
            elseif type(g.members[m.name]) == "number" and known and m.level > g.members[m.name] then
                g.members[m.name] = m.level
                addEvent("GROUP_MEMBER_LEVEL_UP", { group_id = g.id, name = m.name, level = m.level })
            end
        end
        if complete then    -- names still loading must not look like people leaving
            for name in pairs(g.members) do
                if not present[name] then
                    g.members[name] = nil
                    addEvent("GROUP_MEMBER_LEFT", { group_id = g.id, name = name })
                end
            end
        end
    elseif not members and g then
        db.groups[charId] = nil
        groupGuids, groupUnits, petOwners = {}, {}, {}
        addEvent("GROUP_LEFT", here({ group_id = g.id, duration = now() - (tonumber(g.started) or now()) }))
    end
end
ns.syncGroup = syncGroup

function handlers.GROUP_ROSTER_UPDATE() syncGroup() end

local function isGroupUnit(unit)
    unit = plain(unit)
    return type(unit) == "string" and (unit:find("^party%d") or unit:find("^raid%d")) and true or false
end

function handlers.UNIT_LEVEL(unit) if isGroupUnit(unit) then syncGroup() end end

-- Pets, one's own and the members': written when one is called (or comes back under another
-- name or kind), so a replay can draw a wolf as a wolf and a story can call it by its name.
local lastPets = {}
local function checkPets()
    if not charId or not db then return end
    local me = plain(safe(UnitName, "player"))
    local function look(owner, unit)
        local pet = petOf(unit)
        local key = pet and (pet.name .. "|" .. tostring(pet.family)) or nil
        if key == lastPets[owner] then return end
        lastPets[owner] = key
        if pet then
            addEvent("PET_SUMMONED", here({ owner = owner, pet_name = pet.name, family = pet.family,
                                           mine = owner == me or nil, group_id = (savedGroup() or {}).id }))
        end
    end
    if type(me) == "string" then look(me, "pet") end
    for name, unit in pairs(groupUnits) do
        local i = unit:match("(%d+)$")
        if i then look(name, (unit:find("^raid") and "raidpet" or "partypet") .. i) end
    end
end
ns.checkPets = checkPets

function handlers.UNIT_PET()                           -- a pet was called or dismissed
    syncGroup()
    checkPets()
end

-- A member dying: seen as their unit turning dead, since the combat log may be restricted.
-- Likewise their spirit let go, and their living again. The place written with these is the
-- recorder's own, as with the death.
local deadMates = {}
local function checkDeaths()
    if not charId or not next(groupUnits) then return end
    for name, unit in pairs(groupUnits) do
        local dead = plain(safe(UnitIsDeadOrGhost, unit)) and true or false
        local ghost = dead and plain(safe(UnitIsGhost, unit)) and true or false
        local was = deadMates[name]
        if dead and not was then
            addEvent("PARTY_MEMBER_DIED", here({ group_id = (savedGroup() or {}).id, name = name }))
        end
        if ghost and was ~= "ghost" then
            addEvent("PARTY_MEMBER_RELEASED", here({ group_id = (savedGroup() or {}).id, name = name }))
        elseif was and not dead then
            addEvent("PARTY_MEMBER_REVIVED", here({ group_id = (savedGroup() or {}).id, name = name, ghost = was == "ghost" }))
        end
        deadMates[name] = dead and (ghost and "ghost" or "dead") or nil
    end
end
function handlers.UNIT_HEALTH(unit) if isGroupUnit(unit) then checkDeaths() end end

-- Where the other members are, for those on the player's own map (the client gives no
-- position for anyone elsewhere or inside an instance). Only members who moved are stored.
local lastMate = {}
local function sampleGroup()
    if not charId or not db or not db.settings.locationEnabled or not next(groupUnits) then return end
    if db.settings.matePositions == false then return end
    local g = savedGroup()
    local mapID = getPosition()
    if not g or not mapID then return end
    local moved, any = {}, false
    for name, unit in pairs(groupUnits) do
        local pos = safe(C_Map.GetPlayerMapPosition, mapID, unit)
        if pos ~= nil and not isSecret(pos) and type(pos) == "table" and pos.GetXY then
            local x, y = safe(pos.GetXY, pos)
            x, y = plain(x), plain(y)
            if type(x) == "number" and type(y) == "number" and (x ~= 0 or y ~= 0) then
                x, y = math.floor(x * 10000 + 0.5) / 100, math.floor(y * 10000 + 0.5) / 100
                local l = lastMate[name]
                if not l or l.map ~= mapID or math.abs(x - l.x) >= db.settings.minMove
                    or math.abs(y - l.y) >= db.settings.minMove then
                    lastMate[name] = { map = mapID, x = x, y = y }
                    moved[name] = { x = x, y = y }
                    any = true
                end
            end
        end
    end
    if any then addEvent("PARTY_POSITIONS", { group_id = g.id, map_id = mapID, members = moved }) end
end

-- No damage or healing meter: this client does not let addons read the combat log, and
-- even registering for it brings up the game's "addon blocked" warning.
function ns.groupTick()
    sampleGroup()
    checkDeaths()
end
function handlers.GROUP_JOINED() syncGroup() end
function handlers.GROUP_LEFT() syncGroup() end

function handlers.PARTY_KILL(attackerGUID, targetGUID)
    attackerGUID, targetGUID = plain(attackerGUID), plain(targetGUID)
    if not charId or type(targetGUID) ~= "string" then return end
    local mate = nil
    if attackerGUID ~= myGuid then                 -- a member, or a pet (credited to its owner)
        mate = groupGuids[attackerGUID] or petOwners[attackerGUID]
        if not mate then return end
        if mate == "" then mate = nil end          -- the player's own pet
    end
    if targetGUID:match("^Player%-") then
        if targetGUID ~= myGuid then ns.pvp.killed(targetGUID, mate) end
        return
    end
    local kind, npcId = targetGUID:match("^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-%x+$")
    if kind ~= "Creature" and kind ~= "Vehicle" then return end
    addEvent("MOB_KILLED", here({
        monster_id = tonumber(npcId), monster_name = seenNames[targetGUID],
        monster_guid = targetGUID, player_level = plain(safe(UnitLevel, "player")),
        killed_by = mate,                          -- a group member's kill; nil for the player's own
    }))
end

-- ------------------------------------------------------------ more data
-- Values learned from events (played time, flight points) live in the saved
-- table so they survive a reload and stay in every snapshot.
local function extra()
    if type(db.extra) ~= "table" then db.extra = {} end
    if type(db.extra[charId]) ~= "table" then db.extra[charId] = {} end
    return db.extra[charId]
end

-- ------------------------------------------------------------ bank
-- The game only says what is in the bank while its window is open. So it is read then, on
-- every change while it stays open, and kept in the saved table with the time it was seen:
-- every snapshot carries the bank as it was the last time the player stood at a banker.
local bankOpen, bankSaid

-- The bank itself and the bags bought for it. Their numbers differ between clients, so they
-- are taken by name where the client names them; a number that is no container has no slots.
local function bankContainers()
    local list, seen = {}, {}
    local function add(bag)
        if type(bag) == "number" and (bag < 0 or bag > 4) and not seen[bag] then seen[bag] = true list[#list + 1] = bag end
    end
    local index = type(Enum) == "table" and Enum.BagIndex
    if type(index) == "table" then
        add(index.Bank)
        for i = 1, 8 do add(index["BankBag_" .. i]) add(index["CharacterBankTab_" .. i]) end
    end
    if #list == 0 then
        add(-1)
        for bag = 5, 11 do add(bag) end
    end
    return list
end

local function scanBank()
    if not bankOpen or not db or not charId then return end
    local list = bankContainers()
    local bank = safe(scanContainers, 1, #list, list)
    -- Nothing readable (the window closed meanwhile, or this client keeps the bank elsewhere):
    -- keep what was seen before instead of recording an empty bank.
    if type(bank) ~= "table" or bank.slots == 0 then
        if type(db.debug) == "table" then db.debug.bank = "no slots in: " .. table.concat(list, ",") end
        return
    end
    bank.seen_at = now()
    extra().bank = bank
    if not bankSaid then
        bankSaid = true
        say("已記錄銀行：" .. #bank.items .. " 種物品，空位 " .. bank.free .. "/" .. bank.slots .. "。按「存檔」後會上傳。")
    end
end

function handlers.BANKFRAME_CLOSED() bankOpen = nil end
function handlers.PLAYERBANKSLOTS_CHANGED() scanBank() end
function handlers.PLAYERBANKBAGSLOTS_CHANGED() scanBank() end
function handlers.BAG_UPDATE_DELAYED() dirty.bags = true scanBank() end
-- Item names and prices arrive late: read the open bank again when they do.
local itemInfoArrived = handlers.GET_ITEM_INFO_RECEIVED
function handlers.GET_ITEM_INFO_RECEIVED() itemInfoArrived() scanBank() end

function handlers.UPDATE_FACTION() dirty.reputations = true end

function handlers.UNIT_STATS(unit)
    if plain(unit) == "player" then dirty.stats = true end
end

function handlers.TIME_PLAYED_MSG(total, thisLevel)
    if not charId then return end
    local e = extra()
    e.played_total, e.played_level, e.played_at = plain(total), plain(thisLevel), now()
end

-- Money and experience are tracked as differences from the last known value.
local lastMoney, lastXP

function ns.initCounters()
    lastMoney = plain(safe(GetMoney))
    lastXP = plain(safe(UnitXP, "player"))
end

-- Why the money changed, told by the window open at the time (or closed a moment ago: the
-- game may close the window before it says the money changed): a merchant (buy, sell, repair),
-- the mailbox, the auction house, a trainer, a flight master, the bank, a trade, a corpse's loot,
-- a quest's reward. nil when nothing says.
local WINDOWS = {
    MERCHANT_SHOW = "merchant", MERCHANT_CLOSED = false, MAIL_SHOW = "mail", MAIL_CLOSED = false,
    AUCTION_HOUSE_SHOW = "auction", AUCTION_HOUSE_CLOSED = false, TRAINER_SHOW = "trainer", TRAINER_CLOSED = false,
    TAXIMAP_OPENED = "flight", TAXIMAP_CLOSED = false, BANKFRAME_OPENED = "bank", BANKFRAME_CLOSED = false,
    TRADE_SHOW = "trade", TRADE_CLOSED = false, LOOT_OPENED = "loot", LOOT_CLOSED = false,
    QUEST_COMPLETE = "quest", QUEST_FINISHED = false,
}
ns.WINDOWS = WINDOWS
local window, lastWindow, closedAt, repairCost = nil, nil, -100, 0
local function clockNow() return plain(safe(GetTime)) or now() end
function ns.noteWindow(event)
    local kind = WINDOWS[event]
    if kind then
        window = kind
        if kind == "merchant" then repairCost = plain(safe(GetRepairAllCost)) or 0 end
    elseif window then
        lastWindow, closedAt, window = window, clockNow(), nil
    end
end
local lootMoneyAt, questMoneyAt = -100, -100
function ns.questMoney() questMoneyAt = clockNow() end
function handlers.CHAT_MSG_MONEY() lootMoneyAt = clockNow() end   -- "you loot 3 silver" (or a share of it)

local function moneyReason(delta)
    local t = clockNow()
    local open = window or (t - closedAt <= 2 and lastWindow) or nil
    if t - questMoneyAt <= 2 and delta > 0 then return "quest" end
    if open == "merchant" then
        local cost = plain(safe(GetRepairAllCost)) or 0
        if delta < 0 and repairCost > 0 and cost < repairCost then
            repairCost = cost
            return "repair"
        end
        return delta < 0 and "buy" or "sell"
    end
    if open then return open end
    if t - lootMoneyAt <= 2 and delta > 0 then return "loot" end
    return nil
end

function handlers.PLAYER_MONEY()
    local money = plain(safe(GetMoney))
    if not charId or type(money) ~= "number" then return end
    if type(lastMoney) == "number" and money ~= lastMoney then
        local delta = money - lastMoney
        addEvent("MONEY_CHANGED", here({ delta = delta, total = money, reason = moneyReason(delta) }))
    end
    lastMoney = money
end

function handlers.PLAYER_XP_UPDATE()
    local xp = plain(safe(UnitXP, "player"))
    if not charId or type(xp) ~= "number" then return end
    -- After a level-up the counter restarts lower; the gain cannot be derived then.
    if type(lastXP) == "number" and xp > lastXP then
        addEvent("XP_GAINED", here({ amount = xp - lastXP, xp = xp, xp_max = plain(safe(UnitXPMax, "player")) }))
    end
    lastXP = xp
end

function handlers.CHAT_MSG_SKILL(text)
    text = plain(text)
    if not charId or type(text) ~= "string" then return end
    addEvent("SKILL_UP", { text = text, value = tonumber(text:match("(%d+)%D*$")) })
    dirty.professions = true
end

-- ------------------------------------------------------------ threat
-- The game's own threat figures (UnitDetailedThreatSituation), never a formula of ours: while
-- in combat, each time the threat list of the current target changes, the player's, the
-- pet's and every group member's standing on that target is read. At the end of the fight one
-- THREAT event per enemy holds the readings, for the server to work out threat per second,
-- the ranking and who held the enemy when.
-- Limits of the client, taken as they are: only the current target can be read (not the
-- target's target), only in combat, and anything the client hands back as a secret value is
-- left out. db.debug.threat counts what came back, to see in the saved file what this client
-- allows.
-- A reading is one row "t,u,threat,pct,raw,status": seconds since the fight began, the unit's
-- place in `units`, raw threat, percent of what pulls aggro, raw percent of the tank's threat,
-- and the game's status (0 low, 1 above the tank, 2 tanking but not securely, 3 tanking).
local THREAT_STEP = 0.5        -- seconds: a unit is read at most this often, unless its status changes
local THREAT_ROWS = 600        -- per enemy and fight; a longer fight keeps its first rows and says so
local threatFight, threatSerial = nil, 0
local threatSeen = { reads = 0, values = 0, secret = 0, none = 0, secret_mob = 0, fights = 0 }

local function clock()
    local t = plain(safe(GetTime))
    return type(t) == "number" and t or now()
end

local function threatUnits()
    local list = { "player", "pet" }
    if plain(safe(IsInRaid)) then
        local n = plain(safe(GetNumGroupMembers))
        for i = 1, type(n) == "number" and n or 0 do
            list[#list + 1] = "raid" .. i
            list[#list + 1] = "raidpet" .. i
        end
    elseif plain(safe(IsInGroup)) then
        for i = 1, 4 do
            list[#list + 1] = "party" .. i
            list[#list + 1] = "partypet" .. i
        end
    end
    return list
end

local function threatRow(mob, idx, t, figures, status)
    local prev = mob.last[idx]
    local row = t .. "," .. idx .. "," .. figures
    if prev and prev.figures == figures then
        mob.pending[idx] = nil                   -- nothing new since the last row written
        return
    end
    if prev and mob.t - prev.t < THREAT_STEP and prev.status == status then
        mob.pending[idx] = row                   -- too soon: kept, written if nothing newer comes
        return
    end
    mob.pending[idx] = nil
    mob.last[idx] = { t = mob.t, figures = figures, status = status }
    if #mob.rows < THREAT_ROWS then mob.rows[#mob.rows + 1] = row else mob.cut = true end
end

local function sampleThreat()
    if not threatFight or type(UnitDetailedThreatSituation) ~= "function" then return end
    if not plain(safe(UnitExists, "target")) then return end
    local guid = safe(UnitGUID, "target")
    local key
    if isSecret(guid) then
        threatSeen.secret_mob = threatSeen.secret_mob + 1
        key, guid = "secret-" .. threatSerial, nil
    elseif type(guid) == "string" then
        key = guid
    else
        return
    end
    local mob = threatFight.mobs[key]
    if not mob then
        local name = plain(safe(UnitName, "target"))
        mob = { guid = guid, name = type(name) == "string" and name or (guid and seenNames[guid]), units = {},
                index = {}, rows = {}, last = {}, pending = {} }
        threatFight.mobs[key] = mob
        threatFight.order[#threatFight.order + 1] = key
    end
    mob.t = clock() - threatFight.start
    local t = string.format("%.1f", mob.t)
    local me = plain(safe(UnitName, "player"))
    for _, unit in ipairs(threatUnits()) do
        if plain(safe(UnitExists, unit)) then
            threatSeen.reads = threatSeen.reads + 1
            local tanking, status, pct, raw, value = safe(UnitDetailedThreatSituation, unit, "target")
            if isSecret(tanking) or isSecret(status) or isSecret(pct) or isSecret(raw) or isSecret(value) then
                threatSeen.secret = threatSeen.secret + 1
            elseif type(value) ~= "number" then
                threatSeen.none = threatSeen.none + 1          -- not on this enemy's threat list
            else
                threatSeen.values = threatSeen.values + 1
                local who = plain(safe(UnitGUID, unit)) or unit
                local idx = mob.index[who]
                if not idx then
                    local name = plain(safe(UnitName, unit))
                    local pet = unit:find("pet") and true or nil
                    -- the player is "", as in the meter rows; others by name
                    if unit == "player" or (not pet and name == me) then name = "" end
                    mob.units[#mob.units + 1] = { guid = plain(safe(UnitGUID, unit)), name = name, pet = pet }
                    idx = #mob.units
                    mob.index[who] = idx
                end
                status = type(status) == "number" and status or 0
                -- seen in this game: whoever holds the enemy reads a raw percent of 255 (it is
                -- measured against the tank, that is against itself); the holder is 100 of both
                -- and at the start of a fight units with no threat yet can read "tanking" (3) and
                -- odd percents (232): with no threat nobody holds the enemy
                if value <= 0 then pct, raw, status = 0, 0, 0
                elseif tanking == true or status >= 2 then pct, raw = 100, 100 end
                threatRow(mob, idx, t, string.format("%d,%d,%d,%d", math.floor(value + 0.5),
                    math.floor((type(pct) == "number" and pct or 0) + 0.5),
                    math.floor((type(raw) == "number" and raw or 0) + 0.5), status), status)
            end
        end
    end
end

local function startThreat()
    threatFight = { start = clock(), at = now(), mobs = {}, order = {} }
    sampleThreat()
end

local function finishThreat()
    local fight = threatFight
    threatFight = nil
    if not fight or not charId then return end
    for _, key in ipairs(fight.order) do
        local mob = fight.mobs[key]
        for idx = 1, #mob.units do      -- the last reading of each unit, if it came too soon to be written
            if mob.pending[idx] and #mob.rows < THREAT_ROWS then mob.rows[#mob.rows + 1] = mob.pending[idx] end
        end
        if #mob.rows > 0 then
            addEvent("THREAT", { mob_guid = mob.guid, mob_name = mob.name, started = fight.at,
                duration = now() - fight.at, units = mob.units, samples = table.concat(mob.rows, ";"),
                cut = mob.cut })
        end
    end
    threatSeen.fights = threatSeen.fights + 1
    if db then
        if type(db.debug) ~= "table" then db.debug = {} end
        local d = {}
        for k, v in pairs(threatSeen) do d[k] = v end
        d.api = type(UnitDetailedThreatSituation) == "function"
        d.at = now()
        db.debug.threat = d
    end
end

function handlers.UNIT_THREAT_LIST_UPDATE(unit)
    if unit == "target" then sampleThreat() end
end

function handlers.UNIT_THREAT_SITUATION_UPDATE() sampleThreat() end

-- A new target is a new threat list. Its GUID may come back secret, so each target gets its
-- own number to keep enemies whose GUID was hidden apart.
local seenTarget = handlers.PLAYER_TARGET_CHANGED
function handlers.PLAYER_TARGET_CHANGED()
    seenTarget()
    threatSerial = threatSerial + 1
    sampleThreat()
end

-- What the client answers about the current target right now, for /adventure threat.
local function threatStatus()
    if type(UnitDetailedThreatSituation) ~= "function" then
        say("這個遊戲版本沒有仇恨 API (UnitDetailedThreatSituation)")
        return
    end
    say(string.format("仇恨讀取：讀 %d 次，有數值 %d，不在仇恨表 %d，被遊戲隱藏 %d（目標被隱藏 %d），已記錄 %d 場戰鬥",
        threatSeen.reads, threatSeen.values, threatSeen.none, threatSeen.secret, threatSeen.secret_mob, threatSeen.fights))
    if not plain(safe(UnitExists, "target")) then
        say("選一個在打的怪再輸入一次，可以看到現在讀到的仇恨")
        return
    end
    local tanking, status, pct, raw, value = safe(UnitDetailedThreatSituation, "player", "target")
    if isSecret(value) or isSecret(pct) then
        say("目前目標：遊戲把仇恨數值設為隱藏，插件讀不到")
    elseif type(value) ~= "number" then
        say("目前目標：你不在它的仇恨表上（要在戰鬥中才讀得到）")
    else
        say(string.format("目前目標：仇恨 %d，%d%%（原始 %d%%），狀態 %s%s", value, pct or 0, raw or 0,
            tostring(plain(status)), tanking and "，正在坦" or ""))
    end
end

local combatStart

function handlers.PLAYER_REGEN_DISABLED()
    if ns.cleanCombat then ns.cleanCombat() end
    combatStart = now()
    startThreat()
end

function handlers.PLAYER_REGEN_ENABLED()
    if ns.cleanAfterCombat then ns.cleanAfterCombat() end
    finishThreat()
    if not charId or not combatStart then return end
    addEvent("COMBAT", here({ duration = now() - combatStart }))
    combatStart = nil
end

local currentInstance, currentInstanceName

local function checkInstance()
    if not charId then return end
    local id, name, kind, difficulty
    if plain(safe(IsInInstance)) then
        local n, t, _, diffName, _, _, _, instanceID = safe(GetInstanceInfo)
        name, kind, difficulty = plain(n), plain(t), plain(diffName)
        id = plain(instanceID) or name
    end
    if id == currentInstance then return end
    if currentInstance then
        addEvent("INSTANCE_LEFT", { instance_id = currentInstance, name = currentInstanceName })
    end
    if id then
        addEvent("INSTANCE_ENTERED", { instance_id = id, name = name, instance_type = kind, difficulty = difficulty })
    end
    currentInstance, currentInstanceName = id, name
end
ns.checkInstance = checkInstance

function handlers.PLAYER_ENTERING_WORLD(_, reloading)
    if reloading == true then reloaded = true end
    checkInstance()
end

function handlers.ENCOUNTER_END(encounterID, name, _, groupSize, success)
    if not charId then return end
    addEvent("ENCOUNTER_END", {
        encounter_id = plain(encounterID), name = plain(name), group_size = plain(groupSize),
        success = plain(success) == 1,
    })
end

function handlers.ACHIEVEMENT_EARNED(achievementID)
    achievementID = plain(achievementID)
    if not charId or type(achievementID) ~= "number" then return end
    local _, name = safe(GetAchievementInfo, achievementID)
    addEvent("ACHIEVEMENT_EARNED", { achievement_id = achievementID, name = plain(name) })
end

-- Opening a merchant, trainer, mailbox... is stored once per NPC per minute.
local lastInteraction = {}

local function interaction(kind)
    if not charId then return end
    local guid, name = plain(safe(UnitGUID, "npc")), plain(safe(UnitName, "npc"))
    local key, t = kind .. tostring(guid), now()
    if lastInteraction[key] and t - lastInteraction[key] < 60 then return end
    lastInteraction[key] = t
    local npcId = type(guid) == "string" and tonumber(guid:match("^%a+%-%d+%-%d+%-%d+%-%d+%-(%d+)%-%x+$"))
    addEvent("NPC_INTERACTION", here({ kind = kind, npc_name = name, npc_id = npcId or nil,
                                      sub_name = npcId and ns.gameText and safe(ns.gameText.title, "npc") or nil,
                                      subzone = plain(safe(GetSubZoneText)) ~= "" and plain(safe(GetSubZoneText)) or nil }))
end

function handlers.MERCHANT_SHOW() interaction("merchant") end
function handlers.TRAINER_SHOW() interaction("trainer") end
function handlers.MAIL_SHOW() interaction("mailbox") end
function handlers.BANKFRAME_OPENED()
    interaction("bank")
    bankOpen, bankSaid = true, nil
    scanBank()
end
function handlers.AUCTION_HOUSE_SHOW() interaction("auction") end

function handlers.TAXIMAP_OPENED()
    interaction("flightmaster")
    if not charId or type(C_TaxiMap) ~= "table" then return end
    local mapID = getPosition()
    local nodes = mapID and safe(C_TaxiMap.GetAllTaxiNodes, mapID)
    if type(nodes) ~= "table" then return end
    local unreachable = type(Enum) == "table" and type(Enum.FlightPathState) == "table"
        and Enum.FlightPathState.Unreachable or 2
    local e = extra()
    if type(e.flight_points) ~= "table" then e.flight_points = {} end
    for _, node in ipairs(nodes) do
        local name, state = plain(node.name), plain(node.state)
        if type(name) == "string" and state ~= nil then e.flight_points[name] = state ~= unreachable end
    end
end

local onTaxi

function ns.onTick()
    if ns.groupTick then ns.groupTick() end
    if ns.checkPets then ns.checkPets() end
    local flying = plain(safe(UnitOnTaxi, "player")) and true or false
    if onTaxi ~= nil and flying ~= onTaxi and charId then
        addEvent(flying and "FLIGHT_STARTED" or "FLIGHT_ENDED", here({}))
    end
    onTaxi = flying
end

-- Chat is off for every channel until switched on with /adventure chat.
local CHAT_KEYS = { "say", "yell", "party", "raid", "guild", "whisper", "general", "trade", "other_channels" }
local CHAT_EVENTS = {
    CHAT_MSG_SAY = "say", CHAT_MSG_YELL = "yell", CHAT_MSG_PARTY = "party", CHAT_MSG_PARTY_LEADER = "party",
    CHAT_MSG_RAID = "raid", CHAT_MSG_RAID_LEADER = "raid", CHAT_MSG_GUILD = "guild",
    CHAT_MSG_WHISPER = "whisper", CHAT_MSG_WHISPER_INFORM = "whisper", CHAT_MSG_CHANNEL = "channel",
}

-- Counters saved with the data, to diagnose why chat lines were or were not stored.
local function chatCount(field)
    if type(db.debug) ~= "table" then db.debug = {} end
    if type(db.debug.chat) ~= "table" then db.debug.chat = {} end
    db.debug.chat[field] = (db.debug.chat[field] or 0) + 1
end

for event, kind in pairs(CHAT_EVENTS) do
    handlers[event] = function(text, sender, _, _, _, _, zoneChannelID, _, channelBaseName)
        if not charId or not db then return end
        chatCount("received")
        local key = kind
        if kind == "channel" then
            local zone = plain(zoneChannelID)
            key = (zone == 1 and "general") or (zone == 2 and "trade") or "other_channels"
        end
        if not db.settings.chat[key] then
            chatCount("channel_off")
            return
        end
        if isSecret(text) then chatCount("secret_text") end
        text = plain(text)
        if type(text) ~= "string" then
            chatCount("unreadable")
            return
        end
        chatCount("stored")
        addEvent("CHAT_MESSAGE", {
            channel_type = key, channel_name = plain(channelBaseName), sender = plain(sender),
            message = text, outgoing = event == "CHAT_MSG_WHISPER_INFORM" or nil,
            map_id = (getPosition()),
        })
    end
end

-- What bosses and other NPCs say, yell and do (台詞), with who said it: inside an instance or
-- while in a group, where the story is. Not players' chat, so it is on unless switched off
-- (/adventure npc off). A line the game sends twice in a row is written once.
local SPEECH = {
    CHAT_MSG_MONSTER_YELL = "yell", CHAT_MSG_MONSTER_SAY = "say", CHAT_MSG_MONSTER_EMOTE = "emote",
    CHAT_MSG_MONSTER_WHISPER = "whisper", CHAT_MSG_MONSTER_PARTY = "party",
    RAID_BOSS_EMOTE = "boss_emote", RAID_BOSS_WHISPER = "boss_whisper",
}
local lastSpeech = {}
local function cleanText(text)
    return (text:gsub("|T.-|t", ""):gsub("|A.-|a", ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")
        :gsub("|H.-|h(.-)|h", "%1"):gsub("^%s+", ""):gsub("%s+$", ""))
end
for event, kind in pairs(SPEECH) do
    handlers[event] = function(text, speaker, _, _, target, ...)
        if not charId or not db or db.settings.npcSpeech == false then return end
        local story = plain(safe(IsInInstance)) or plain(safe(IsInGroup))
        text, speaker, target = plain(text), plain(speaker), plain(target)
        if type(text) ~= "string" then return end
        if type(speaker) == "string" then
            text = text:gsub("%%s", function() return speaker end)   -- emotes are written "%s roars"
        end
        text = cleanText(text)
        if text == "" then return end
        local guid = plain((select(7, ...)))
        local npcId = type(guid) == "string" and tonumber(guid:match("^%a+%-%d+%-%d+%-%d+%-%d+%-(%d+)%-%x+$"))
        if not story then                    -- out in the world, alone: kept as 遊戲內文字, once a session
            ns.gameText.add(kind, text, { npc_id = npcId or nil, npc_name = speaker })
            return
        end
        local key, t = tostring(speaker) .. "|" .. text, now()
        if lastSpeech[key] and t - lastSpeech[key] < 10 then return end
        lastSpeech[key] = t
        addEvent("NPC_SPEECH", here({ kind = kind, speaker = speaker, npc_id = npcId or nil, text = text,
                                     target = target ~= "" and target or nil, group_id = (savedGroup() or {}).id }))
    end
end

-- 遊戲內文字: what the game's people say and write besides their lines in a fight: what an NPC's window
-- says (對話), a quest's text when it is offered, asked about and handed in, the greeting before a list
-- of quests, a book's or a plaque's pages, and the title under an NPC's name (＜旅店老闆＞), with the
-- part of the zone it was in. Each text once a session (the server keeps each once for good); the same
-- switch as the NPC lines (/adventure npc off).
ns.gameText = { seen = {} }
function ns.gameText.npc(unit)
    local guid = plain(safe(UnitGUID, unit))
    local id = type(guid) == "string" and tonumber(guid:match("^%a+%-%d+%-%d+%-%d+%-%d+%-(%d+)%-%x+$")) or nil
    return id, plain(safe(UnitName, unit))
end
-- The line under an NPC's name in its tooltip, when it is a title and not its level (等級 30 人型生物).
function ns.gameText.title(unit)
    local id = ns.gameText.npc(unit)
    if not id then return nil end
    local T, text = C_TooltipInfo, nil
    if type(T) == "table" and type(T.GetUnit) == "function" then
        local data = safe(T.GetUnit, unit)
        local line = type(data) == "table" and not isSecret(data) and type(data.lines) == "table" and data.lines[2]
        text = type(line) == "table" and plain(line.leftText) or nil
    else
        local lines = safe(ns.enchant.lines, function(tip) tip:SetUnit(unit) end)
        text = type(lines) == "table" and type(lines[2]) == "table" and lines[2].text or nil
    end
    if type(text) ~= "string" or text == "" or text:find("%d") then return nil end
    text = text:gsub("^%s*[<＜]%s*", ""):gsub("%s*[>＞]%s*$", "")
    return text ~= "" and text or nil
end
function ns.gameText.add(kind, text, info)
    if not charId or not db or db.settings.npcSpeech == false then return end
    text = plain(text)
    if type(text) ~= "string" then return end
    text = cleanText(text)
    if text == "" then return end
    info = info or {}
    local key = kind .. "|" .. tostring(info.npc_id or info.npc_name or "") .. "|" .. tostring(info.quest_id or info.item or "")
        .. "|" .. tostring(info.page or "") .. "|" .. text
    if ns.gameText.seen[key] then return end
    ns.gameText.seen[key] = true
    local p = here({ kind = kind, text = text, subzone = plain(safe(GetSubZoneText)) })
    if p.subzone == "" then p.subzone = nil end
    for k, v in pairs(info) do p[k] = v end
    addEvent("GAME_TEXT", p)
end
-- what the NPC the window belongs to is: its game ID, name and title
function ns.gameText.from()
    local id, name = ns.gameText.npc("npc")
    return { npc_id = id, npc_name = name, sub_name = id and safe(ns.gameText.title, "npc") or nil }
end
function ns.gameText.quest(kind, text)
    local info = ns.gameText.from()
    local id = plain(safe(GetQuestID))
    info.quest_id = type(id) == "number" and id > 0 and id or nil
    info.quest_name = plain(safe(GetTitleText))
    ns.gameText.add(kind, text, info)
end
function handlers.GOSSIP_SHOW()
    local text = type(C_GossipInfo) == "table" and safe(C_GossipInfo.GetText) or safe(GetGossipText)
    ns.gameText.add("gossip", text, ns.gameText.from())
end
function handlers.QUEST_GREETING() ns.gameText.add("greeting", safe(GetGreetingText), ns.gameText.from()) end
function handlers.QUEST_DETAIL()
    local body, goal = plain(safe(GetQuestText)), plain(safe(GetObjectiveText))
    local text = table.concat({ type(body) == "string" and body or "", type(goal) == "string" and goal or "" }, "\n\n")
    ns.gameText.quest("quest_detail", text)
end
function handlers.QUEST_PROGRESS() ns.gameText.quest("quest_progress", safe(GetProgressText)) end
function handlers.QUEST_COMPLETE() ns.gameText.quest("quest_reward", safe(GetRewardText)) end
function handlers.ITEM_TEXT_READY()
    local page = plain(safe(ItemTextGetPage))
    ns.gameText.add("book", safe(ItemTextGetText), { item = plain(safe(ItemTextGetItem)),
                                                    page = type(page) == "number" and page or nil })
end

function ns.chatCommand(msg)
    if not db then return end
    local key, switch = msg:match("^chat%s+(%S+)%s+(%S+)")
    local value = switch == "on"
    if key and (switch == "on" or switch == "off") then
        for _, k in ipairs(CHAT_KEYS) do
            if key == "all" or key == k then db.settings.chat[k] = value end
        end
    end
    local on = {}
    for _, k in ipairs(CHAT_KEYS) do
        if db.settings.chat[k] then on[#on + 1] = k end
    end
    say("聊天紀錄：" .. (#on > 0 and table.concat(on, ", ") or "全部關閉"))
    local c = type(db.debug) == "table" and type(db.debug.chat) == "table" and db.debug.chat or {}
    say("收到 " .. (c.received or 0) .. " 則，已記錄 " .. (c.stored or 0) .. "，頻道關閉 " .. (c.channel_off or 0)
        .. "，遊戲隱藏 " .. (c.unreadable or 0))
    local refused = {}
    for _, e in ipairs(ns.unregistered or {}) do
        if e:find("^CHAT_MSG_") and e ~= "CHAT_MSG_LOOT" then refused[#refused + 1] = e end
    end
    if #refused > 0 then say("這個遊戲版本不提供這些聊天事件：" .. table.concat(refused, ", ")) end
    say("用法：/adventure chat <頻道|all> on|off　頻道：" .. table.concat(CHAT_KEYS, " "))
end

-- ------------------------------------------------------------ save now
-- The game only writes SavedVariables on logout or UI reload, so "save" = reload.
local function saveNow()
    if type(InCombatLockdown) == "function" and InCombatLockdown() then
        say("戰鬥中無法存檔，請脫離戰鬥後再試")
        return false
    end
    local reload = (type(C_UI) == "table" and C_UI.Reload) or ReloadUI
    if type(reload) ~= "function" then
        say("此客戶端無法由插件重載介面，請手動輸入 /reload")
        return false
    end
    say("存檔中（重新載入介面）… 若畫面沒有重載，請手動輸入 /reload")
    reload()
    return true
end

function ns.createButton()
    if saveButton or not db or type(CreateFrame) ~= "function" or not UIParent then return end
    local b = CreateFrame("Button", "AdventureCollectorSaveButton", UIParent, "UIPanelButtonTemplate")
    b:SetSize(96, 24)
    b:ClearAllPoints()
    local pos = db.settings.buttonPos
    if type(pos) == "table" and type(pos.point) == "string" then
        b:SetPoint(pos.point, UIParent, pos.point, pos.x or 0, pos.y or 0)
    else
        b:SetPoint("TOP", UIParent, "TOP", 0, -40)
    end
    b:SetMovable(true)
    b:SetClampedToScreen(true)
    b:RegisterForDrag("LeftButton")
    b:SetScript("OnDragStart", function(self) self:StartMoving() end)
    b:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, _, x, y = self:GetPoint()
        if type(point) == "string" then db.settings.buttonPos = { point = point, x = x, y = y } end
    end)
    b:SetScript("OnClick", saveNow)
    saveButton = b
    updateButton()
    pcall(ns.createGear, b)
    if not db.settings.showButton then b:Hide() end
    pcall(ns.createCleanButton)
end

-- A 乾淨截圖 button of its own, dragged anywhere and kept there; shown or hidden from the gear menu
-- (or /adventure cleanbutton), apart from the save button. It is on the interface, so hidden in the picture.
function ns.createCleanButton()
    if ns.cleanButton or not db or type(CreateFrame) ~= "function" or not UIParent then return end
    local b = CreateFrame("Button", "AdventureCollectorCleanShotButton", UIParent)
    local K = 24 / 46                                         -- the badge drawn at 46, shown as high as 存檔
    b:SetSize(72, 24)
    b:ClearAllPoints()
    local pos = db.settings.cleanButtonPos
    if type(pos) == "table" and type(pos.point) == "string" then
        b:SetPoint(pos.point, UIParent, pos.point, pos.x or 0, pos.y or 0)
    else
        b:SetPoint("TOP", UIParent, "TOP", 0, -70)           -- under the save button at first
    end
    -- A round badge with a little camera on it, drawn from the game's own white disc (tinted) and
    -- plain colour: no picture file of its own, as the addon is made of text files only.
    local DISC = "Interface\\CharacterFrame\\TempPortraitAlphaMask"
    local function disc(layer, sub, size, x, y, r, g, bl, a)
        local t = b:CreateTexture(nil, layer, nil, sub)
        t:SetTexture(DISC)
        t:SetVertexColor(r, g, bl, a or 1)
        t:SetSize(size * K, size * K)
        t:SetPoint("CENTER", b, "LEFT", 12 + x * K, y * K)
        return t
    end
    local function rect(layer, sub, w, h, x, y, r, g, bl, a)
        local t = b:CreateTexture(nil, layer, nil, sub)
        t:SetColorTexture(r, g, bl, a or 1)
        t:SetSize(math.max(1, w * K), math.max(1, h * K))
        t:SetPoint("CENTER", b, "LEFT", 12 + x * K, y * K)
        return t
    end
    local glow = disc("BACKGROUND", -8, 58, 0, 0, 0.35, 0.9, 1, 0)          -- lit when the pointer is over it
    disc("BACKGROUND", -7, 48, 1, -2, 0, 0, 0, 0.5)                         -- its shadow
    local ring = disc("BACKGROUND", -6, 46, 0, 0, 0.22, 0.72, 0.8)          -- the teal of the menu's screenshot card
    disc("BACKGROUND", -5, 41, 0, 0, 0.08, 0.1, 0.13)                       -- the dark face
    disc("BACKGROUND", -4, 30, -4, 7, 1, 1, 1, 0.07)                        -- a sheen across its top
    local CREAM = { 0.95, 0.92, 0.85 }
    -- the camera: a body with rounded corners, the viewfinder and the shutter on top
    rect("ARTWORK", 0, 26, 10, 0, -2, CREAM[1], CREAM[2], CREAM[3])
    rect("ARTWORK", 0, 20, 16, 0, -2, CREAM[1], CREAM[2], CREAM[3])
    for _, c in ipairs({ { -10, 3 }, { 10, 3 }, { -10, -7 }, { 10, -7 } }) do
        disc("ARTWORK", 0, 6, c[1], c[2], CREAM[1], CREAM[2], CREAM[3])
    end
    rect("ARTWORK", 0, 10, 4, -3, 8, CREAM[1], CREAM[2], CREAM[3])
    rect("ARTWORK", 1, 4, 2, 8, 7, 0.92, 0.33, 0.26)
    rect("ARTWORK", 1, 26, 1, 0, -10, 0, 0, 0, 0.18)                       -- its underside, for depth
    disc("ARTWORK", 1, 3, -9, 3, 1, 0.9, 0.45)                              -- the flash
    -- the lens: a dark rim, teal glass, the dark iris and a glint
    disc("ARTWORK", 2, 15, 1, -3, 0.12, 0.13, 0.16)
    disc("ARTWORK", 3, 11, 1, -3, 0.25, 0.78, 0.86)
    disc("ARTWORK", 4, 6, 1, -3, 0.04, 0.06, 0.09)
    disc("ARTWORK", 5, 3, -1, -1, 1, 1, 1, 0.9)
    -- a red light at the edge, breathing slowly, as on a camera that is ready
    local rec = disc("OVERLAY", 1, 7, 14, 14, 0.95, 0.18, 0.16)
    disc("OVERLAY", 2, 3, 13, 15, 1, 0.7, 0.65, 0.8)
    -- the shutter's flash over the badge, after the picture is taken (the interface is back then)
    local flash = disc("OVERLAY", 3, 46, 0, 0, 1, 1, 1, 0)
    if type(b.CreateAnimationGroup) == "function" then
        pcall(function()
            local breathe = rec:CreateAnimationGroup()
            breathe:SetLooping("BOUNCE")
            local fade = breathe:CreateAnimation("Alpha")
            fade:SetFromAlpha(1)
            fade:SetToAlpha(0.35)
            fade:SetDuration(1.2)
            fade:SetSmoothing("IN_OUT")
            breathe:Play()
            local shutter = flash:CreateAnimationGroup()
            local pop = shutter:CreateAnimation("Alpha")
            pop:SetFromAlpha(0.95)
            pop:SetToAlpha(0)
            pop:SetDuration(0.45)
            pop:SetSmoothing("OUT")
            shutter:SetScript("OnFinished", function() flash:SetAlpha(0) end)
            b.flash = function() flash:SetAlpha(0.95) shutter:Stop() shutter:Play() end
        end)
    end
    -- 照相 after it, in the font of the 存檔 button, on a soft dark strip that ends round
    local label = b:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    label:SetPoint("LEFT", b, "LEFT", 27, 0)
    label:SetText("照相")
    local w = tonumber(label:GetStringWidth()) or 30
    b:SetWidth(27 + w + 10)
    local strip = b:CreateTexture(nil, "BACKGROUND", nil, -7)
    strip:SetColorTexture(0.08, 0.1, 0.13, 0.9)
    strip:SetPoint("TOPLEFT", b, "TOPLEFT", 12, -2)
    strip:SetPoint("BOTTOMRIGHT", b, "BOTTOMRIGHT", -10, 2)      -- the round end goes on from here
    local cap = b:CreateTexture(nil, "BACKGROUND", nil, -7)
    cap:SetTexture(DISC)
    cap:SetVertexColor(0.08, 0.1, 0.13, 0.9)
    cap:SetSize(10, 20)
    cap:SetTexCoord(0.5, 1, 0, 1)                                 -- the right half of the disc only
    cap:SetPoint("LEFT", b, "RIGHT", -10, 0)
    b.hover = function(on)
        glow:SetVertexColor(0.35, 0.9, 1, on and 0.35 or 0)
        ring:SetVertexColor(on and 0.4 or 0.22, on and 0.9 or 0.72, on and 0.98 or 0.8)
        label:SetTextColor(1, on and 1 or 0.82, on and 1 or 0)      -- gold, white under the pointer
    end
    b:SetMovable(true)
    b:SetClampedToScreen(true)
    b:RegisterForDrag("LeftButton")
    b:SetScript("OnDragStart", function(self) self:StartMoving() end)
    b:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, _, x, y = self:GetPoint()
        if type(point) == "string" then db.settings.cleanButtonPos = { point = point, x = x, y = y } end
    end)
    b:SetScript("OnClick", function()
        if type(GameTooltip) == "table" then GameTooltip:Hide() end
        if ns.clean then ns.clean.shot() end
    end)
    b:SetScript("OnEnter", function(self)
        self.hover(true)
        if type(GameTooltip) ~= "table" then return end
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetText("乾淨截圖")
        GameTooltip:AddLine("點一下：隱藏介面拍照", 1, 1, 1)
        GameTooltip:AddLine("拖曳：移動按鈕", 0.7, 0.7, 0.7)
        GameTooltip:AddLine("在存檔按鈕旁的齒輪選單可以隱藏", 0.7, 0.7, 0.7)
        GameTooltip:Show()
    end)
    b:SetScript("OnLeave", function(self)
        self.hover(false)
        if type(GameTooltip) == "table" then GameTooltip:Hide() end
    end)
    ns.cleanButton = b
    if not db.settings.showCleanButton then b:Hide() end
end

-- Shows (true), hides (false) or switches (nil) the 乾淨截圖 button; says which, and keeps it.
function ns.cleanButtonShow(on)
    if not db then return end
    if on == nil then on = not db.settings.showCleanButton end
    db.settings.showCleanButton = on and true or false
    if not ns.cleanButton then pcall(ns.createCleanButton) end
    if ns.cleanButton then
        if on then ns.cleanButton:Show() else ns.cleanButton:Hide() end
    end
    if ns.gearMenu and ns.gearMenu.paintClean then ns.gearMenu.paintClean() end
    say(on and "乾淨截圖按鈕已顯示，可以拖曳到想放的地方" or "乾淨截圖按鈕已隱藏")
end

-- A small gear right of the save button: a menu for the live threat panel (off, in combat
-- only, always) and its position. Moves and hides with the save button.
function ns.createGear(b)
    local g = CreateFrame("Button", "AdventureCollectorGearButton", b)
    g:SetSize(22, 22)
    g:SetPoint("LEFT", b, "RIGHT", 2, 0)
    g:SetNormalTexture("Interface\\Buttons\\UI-OptionsButton")
    g:SetHighlightTexture("Interface\\Buttons\\ButtonHilight-Square", "ADD")
    -- Two cards, each with a coloured stripe on the left: the screenshot (teal) and the live
    -- threat panel (gold). OK and Cancel, at the foot, are about the threat panel only; the
    -- screenshot's choices act at once. Gold is kept for OK alone, the one main action.
    -- Laid out top to bottom with a cursor (y), each piece taking the room its words need, so
    -- longer words (this client's font is wide) push what follows down instead of under it.
    local W, PAD, IN, GAP = 300, 10, 12, 6             -- menu width, outer margin, card inner margin, gap between rows
    local CW = W - PAD * 2 - IN * 2                     -- width of what sits in a card
    local menu = CreateFrame("Frame", "AdventureCollectorGearMenu", UIParent)
    menu:SetFrameStrata("DIALOG")
    menu:EnableMouse(true)
    -- Esc closes it like any game window (as Cancel would)
    if type(UISpecialFrames) == "table" then table.insert(UISpecialFrames, "AdventureCollectorGearMenu") end
    local bg = menu:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(menu)
    bg:SetColorTexture(0.05, 0.05, 0.06, 0.96)
    local edge = menu:CreateTexture(nil, "BORDER")
    edge:SetPoint("TOPLEFT", menu, "TOPLEFT", 0, 0)
    edge:SetPoint("TOPRIGHT", menu, "TOPRIGHT", 0, 0)
    edge:SetHeight(2)
    edge:SetColorTexture(1, 0.82, 0, 0.9)
    local y = 0
    -- a card from y down, its height set once what is in it is laid out
    local function card(r, gg, bb)
        local top = y
        local c = menu:CreateTexture(nil, "BORDER")
        c:SetPoint("TOPLEFT", menu, "TOPLEFT", PAD, top)
        c:SetWidth(W - PAD * 2)
        c:SetColorTexture(0.11, 0.11, 0.13, 1)
        local stripe = menu:CreateTexture(nil, "ARTWORK")
        stripe:SetPoint("TOPLEFT", menu, "TOPLEFT", PAD, top)
        stripe:SetWidth(3)
        stripe:SetColorTexture(r, gg, bb, 1)
        y = y - 10
        return function()                               -- closes the card where the cursor is
            y = y - 4
            c:SetHeight(top - y)
            stripe:SetHeight(top - y)
        end
    end
    -- kind: "title" (the card's name, in its colour), "sub" (a light grey heading), "cap" (a small
    -- dim heading over a row of choices), "hint" (small dim words, wrapped; lines = room kept for them)
    local function label(text, kind, r, gg, bb, lines)
        local font = kind == "title" and "GameFontNormal" or kind == "sub" and "GameFontHighlight" or "GameFontHighlightSmall"
        local f = menu:CreateFontString(nil, "OVERLAY", font)
        f:SetPoint("TOPLEFT", menu, "TOPLEFT", PAD + IN, y)
        f:SetWidth(CW)
        f:SetJustifyH("LEFT")
        f:SetText(text)
        if kind == "title" then f:SetTextColor(r, gg, bb)
        elseif kind == "sub" then f:SetTextColor(0.85, 0.85, 0.87)
        elseif kind == "cap" then f:SetTextColor(0.62, 0.62, 0.66)
        else f:SetTextColor(0.55, 0.55, 0.58) end
        local h = plain(safe(f.GetStringHeight, f))
        if type(h) ~= "number" or h <= 0 then h = kind == "title" and 14 or 12 end
        if lines then h = math.max(h, lines * 13) end
        y = y - h - (kind == "title" and 8 or kind == "hint" and 8 or 5)
        return f
    end
    -- Flat buttons in plain colours: the chosen one bright, the rest dim, so the choice is
    -- seen at a glance (the game's red buttons all look alike).
    local function flat(w, h, text, small)
        local f = CreateFrame("Button", nil, menu)
        f:SetSize(w, h)
        f.bg = f:CreateTexture(nil, "BACKGROUND")
        f.bg:SetAllPoints(f)
        local hl = f:CreateTexture(nil, "HIGHLIGHT")
        hl:SetAllPoints(f)
        hl:SetColorTexture(1, 1, 1, 0.12)
        f.text = f:CreateFontString(nil, "OVERLAY", small and "GameFontHighlightSmall" or "GameFontHighlight")
        f.text:SetPoint("CENTER", f, "CENTER", 0, 0)
        f.text:SetText(text)
        function f:Paint(r, gg, bb, tr, tg, tb)
            self.bg:SetColorTexture(r, gg, bb, 1)
            self.text:SetTextColor(tr, tg, tb)
        end
        return f
    end
    local function at(f, x) f:SetPoint("TOPLEFT", menu, "TOPLEFT", PAD + IN + (x or 0), y) return f end
    -- a row of choices side by side, the cursor moved past it
    local function row(texts, h, small)
        local n, out = #texts, {}
        local w = (CW - (n - 1) * 4) / n
        for i, t in ipairs(texts) do out[i] = at(flat(w, h, t, small), (i - 1) * (w + 4)) end
        y = y - h - GAP
        return out
    end
    -- the look of a choice: chosen (lit in its colour, or quieter while what it belongs to is off) or not
    local function pick(b_, chosen, on, r, gg, bb)
        if chosen and on then b_:Paint(r, gg, bb, 1, 1, 1)
        elseif chosen then b_:Paint(0.3, 0.32, 0.35, 0.92, 0.92, 0.92)
        else b_:Paint(0.17, 0.17, 0.19, 0.6, 0.6, 0.62) end
    end
    local function divider()
        y = y - 4
        local d = menu:CreateTexture(nil, "ARTWORK")
        d:SetPoint("TOPLEFT", menu, "TOPLEFT", PAD + IN, y)
        d:SetSize(CW, 1)
        d:SetColorTexture(1, 1, 1, 0.08)
        y = y - 10
    end

    -- card 1: the screenshot (teal): the picture now, the on-screen button, and 自動截圖
    y = -10
    local closeShot = card(0.2, 0.75, 0.82)
    label("截圖", "title", 0.45, 0.88, 0.95)
    local shot = at(flat(CW, 30, "乾淨截圖"))
    shot:Paint(0.1, 0.42, 0.5, 1, 1, 1)
    y = y - 30 - 12
    label("畫面上的快捷按鈕", "sub")
    local pair = row({ "顯示", "隱藏" }, 24)
    local cleanOn, cleanOff = pair[1], pair[2]
    local function paintClean()
        local on = db.settings.showCleanButton
        pick(cleanOn, on, true, 0.1, 0.5, 0.58)
        pick(cleanOff, not on, true, 0.32, 0.32, 0.35)
    end
    paintClean()
    cleanOn:SetScript("OnClick", function() if not db.settings.showCleanButton then ns.cleanButtonShow(true) end end)
    cleanOff:SetScript("OnClick", function() if db.settings.showCleanButton then ns.cleanButtonShow(false) end end)
    label("顯示後可以拖曳到想放的位置", "hint")
    divider()
    -- 自動截圖 (BETA): 開啟 | 關閉, how many, and the interface on it; each acts at once, like the button's switch
    label("自動截圖  |cffff9f1aBETA|r", "sub")
    local onOff = row({ "開啟", "關閉" }, 24)
    local autoOn, autoOff = onOff[1], onOff[2]
    label("頻率", "cap")
    local autoLevels = row({ ns.auto.LEVELS.big.name, ns.auto.LEVELS.some.name, ns.auto.LEVELS.often.name }, 22, true)
    for i, key in ipairs({ "big", "some", "often" }) do
        autoLevels[i].key = key
        autoLevels[i]:SetScript("OnClick", function() ns.auto.set(nil, key) end)
    end
    label("截圖時的介面", "cap")
    local autoCleans = row({ ns.auto.CLEAN.auto, ns.auto.CLEAN.ui, ns.auto.CLEAN.clean }, 22, true)
    for i, key in ipairs({ "auto", "ui", "clean" }) do
        autoCleans[i].key = key
        autoCleans[i]:SetScript("OnClick", function() ns.auto.set(nil, nil, key) end)
    end
    local autoHint = label("", "hint", nil, nil, nil, 2)
    local function paintAuto()
        local on, level = db.settings.autoShot, db.settings.autoShotLevel
        pick(autoOn, on, true, 0.1, 0.5, 0.58)
        pick(autoOff, not on, true, 0.32, 0.32, 0.35)
        for _, b_ in ipairs(autoLevels) do pick(b_, b_.key == level, on, 0.1, 0.5, 0.58) end
        for _, b_ in ipairs(autoCleans) do pick(b_, b_.key == db.settings.autoShotClean, on, 0.16, 0.36, 0.52) end
        local L = ns.auto.LEVELS[level] or ns.auto.LEVELS.some
        autoHint:SetText(on and L.hint or ("關閉中。開啟後" .. L.hint))
    end
    paintAuto()
    autoOn:SetScript("OnClick", function() if not db.settings.autoShot then ns.auto.set(true) end end)
    autoOff:SetScript("OnClick", function() if db.settings.autoShot then ns.auto.set(false) end end)
    closeShot()

    -- card 2: the live threat panel (gold)
    y = y - 10
    local closeThreat = card(1, 0.82, 0)
    label("即時仇恨面板", "title", 1, 0.82, 0)
    label("顯示方式", "sub")
    local choices = { { "off", "關閉" }, { "auto", "戰鬥中" }, { "show", "一直顯示" } }
    local rows = row({ choices[1][2], choices[2][2], choices[3][2] }, 24)
    local lock
    local function fill()
        if not ns.threatPanelMode then return end
        local mode, locked = ns.threatPanelMode()
        for _, r in ipairs(rows) do pick(r, r.mode == mode, true, 0.13, 0.55, 0.22) end    -- chosen: green
        if lock then
            lock.text:SetText(locked and "已鎖定（點此解除）" or "可拖曳（點此鎖定）")
            -- the position buttons are blue, apart from the grey and green display choices
            if locked then lock:Paint(0.45, 0.32, 0.08, 1, 0.9, 0.6) else lock:Paint(0.11, 0.2, 0.33, 0.7, 0.85, 1) end
        end
    end
    for i, c in ipairs(choices) do
        local r = rows[i]
        r.mode, r.label = c[1], c[2]
        r:SetScript("OnClick", function() if ns.threatPanelSet then ns.threatPanelSet(c[1]) end fill() end)
    end
    y = y - 4
    label("面板位置", "sub")
    lock = at(flat(CW, 24, ""))
    y = y - 24 - GAP
    lock:SetScript("OnClick", function()
        local _, locked = ns.threatPanelMode()
        ns.threatPanelSet(locked and "unlock" or "lock")
        fill()
    end)
    local place2 = row({ "重設位置", "大小透明" }, 24)
    local reset, appearance = place2[1], place2[2]
    reset:Paint(0.11, 0.2, 0.33, 0.7, 0.85, 1)
    reset:SetScript("OnClick", function() ns.threatPanelSet("position") end)
    appearance:Paint(0.11, 0.2, 0.33, 0.7, 0.85, 1)
    appearance:SetScript("OnClick", function() ns.threatPanelSet("config") end)
    closeThreat()
    menu:SetSize(W, -y + 12 + 28 + PAD)

    -- foot: OK keeps what was chosen; Cancel (and Esc) puts back what it was when the menu opened.
    local before
    local foot = (W - PAD * 2 - 6) / 2
    local ok = flat(foot, 26, "確定")
    ok:SetPoint("BOTTOMLEFT", menu, "BOTTOMLEFT", PAD, PAD)
    ok:Paint(0.85, 0.65, 0.05, 0.1, 0.07, 0)                  -- gold, dark text: the main action
    ok:SetScript("OnClick", function() before = nil menu:Hide() end)
    local cancel = flat(foot, 26, "取消")
    cancel:SetPoint("LEFT", ok, "RIGHT", 6, 0)
    cancel:Paint(0.25, 0.25, 0.27, 0.92, 0.92, 0.92)
    cancel:SetScript("OnClick", function() menu:Hide() end)
    -- the screenshot: the menu closed first as with OK (what was chosen in it stays), then the picture
    shot:SetScript("OnClick", function()
        before = nil
        menu:Hide()
        if ns.clean then ns.clean.shot() end
    end)
    menu.shot, menu.cleanOn, menu.cleanOff, menu.paintClean = shot, cleanOn, cleanOff, paintClean
    menu.paintAuto = paintAuto
    menu:SetScript("OnHide", function()
        if before then
            ns.threatPanelSet(before.mode)
            ns.threatPanelSet(before.locked and "lock" or "unlock")
            before = nil
        end
    end)
    menu:Hide()
    -- Opens above the save button when it sits in the lower half of the screen, else below it,
    -- so it never covers the button and the gear.
    local function place()
        menu:ClearAllPoints()
        local _, y = b:GetCenter()
        local h = UIParent:GetHeight()
        if type(y) == "number" and type(h) == "number" and y < h / 2 then
            menu:SetPoint("BOTTOM", b, "TOP", 12, 6)
        else
            menu:SetPoint("TOP", b, "BOTTOM", 12, -6)
        end
        menu:SetClampedToScreen(true)
    end
    g:SetScript("OnClick", function()
        if not ns.threatPanelMode or not ns.threatPanelMode() then say("仇恨面板還沒準備好") return end
        if menu:IsShown() then menu:Hide() return end
        local mode, locked = ns.threatPanelMode()
        before = { mode = mode, locked = locked }
        place()
        fill()
        menu:Show()
    end)
    g:SetScript("OnEnter", function(self)
        if type(GameTooltip) ~= "table" then return end
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetText("AdventureCollector 設定")
        GameTooltip:AddLine("截圖、自動截圖（BETA）、即時仇恨面板", 1, 1, 1)
        GameTooltip:Show()
    end)
    g:SetScript("OnLeave", function() if type(GameTooltip) == "table" then GameTooltip:Hide() end end)
    ns.gear, ns.gearMenu = g, menu
end

-- ------------------------------------------------------------ AI screenshot
-- One key (F12 unless the player already uses it; changeable under Key Bindings > AddOns)
-- shows a panel with what the addon can read right now, takes an ordinary game screenshot
-- with the panel on it, and hides the panel again once the game says the picture is taken.
-- The sync program uploads screenshots within seconds, so an assistant reading the newest
-- one sees the live position, target, mouse-over and quest progress, with no /reload.
-- Values the client does not give are written "unavailable", never guessed.
local AI = { busy = nil, serial = 0, messages = {} }
local NA = "unavailable"
local LABEL = "|cff8fd3ff%s|r  "

local function fmt(v) if v == nil then return NA end return tostring(v) end

-- Position to three decimals (getPosition keeps two for the stored samples).
local function precisePosition()
    if type(C_Map) ~= "table" then return nil end
    local mapID = plain(safe(C_Map.GetBestMapForUnit, "player"))
    if type(mapID) ~= "number" then return nil end
    local pos = safe(C_Map.GetPlayerMapPosition, mapID, "player")
    local x, y
    if pos ~= nil and not isSecret(pos) and type(pos) == "table" and pos.GetXY then x, y = safe(pos.GetXY, pos) end
    x, y = plain(x), plain(y)
    if type(x) ~= "number" or type(y) ~= "number" then return mapID end
    return mapID, math.floor(x * 100000 + 0.5) / 1000, math.floor(y * 100000 + 0.5) / 1000
end

-- The game's facing is radians counter-clockwise from north; shown as a compass bearing.
local COMPASS = { "北", "東北", "東", "東南", "南", "西南", "西", "西北" }
local function facing()
    local r = plain(safe(GetPlayerFacing))
    if type(r) ~= "number" then return nil end
    local bearing = (360 - math.deg(r)) % 360
    return math.floor(bearing + 0.5) % 360, COMPASS[math.floor((bearing + 22.5) / 45) % 8 + 1]
end

local function spellName(id)
    if type(id) ~= "number" then return nil end
    if type(C_Spell) == "table" and type(C_Spell.GetSpellInfo) == "function" then
        local info = safe(C_Spell.GetSpellInfo, id)
        if type(info) == "table" and plain(info.name) then return plain(info.name) end
    end
    return plain((safe(GetSpellInfo, id)))
end
ns.spellName = spellName                         -- for what is above it in the file

local function formName()
    local i = plain(safe(GetShapeshiftForm))
    if type(i) ~= "number" then return nil end
    if i == 0 then return "一般" end
    local _, second, _, fourth = safe(GetShapeshiftFormInfo, i)
    local spell = plain(fourth)
    local name = type(second) == "string" and plain(second) or spellName(spell)
    return (name or ("形態 " .. i)) .. (type(spell) == "number" and (" (spell " .. spell .. ")") or "")
end

local function bar(cur, max)
    if isSecret(cur) then return "遊戲隱藏" end
    cur, max = plain(cur), plain(max)
    if type(cur) ~= "number" then return NA end
    if type(max) == "number" and max > 0 then
        return string.format("%d/%d (%d%%)", cur, max, math.floor(cur * 100 / max + 0.5))
    end
    return tostring(cur)
end

local function guidInfo(guid)
    guid = plain(guid)
    if type(guid) ~= "string" then return nil end
    local kind, id = guid:match("^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-%x+$")
    if kind then return kind, tonumber(id) end
    return guid:match("^(%a+)%-"), nil
end

local CLASSIFY = { elite = "精英", rareelite = "稀有精英", rare = "稀有", worldboss = "首領", normal = "普通",
                   trivial = "低等", minus = "雜兵" }

-- One line about a unit (target or mouse-over) and its NPC id.
local function unitLine(unit)
    if not plain(safe(UnitExists, unit)) then return nil end
    local kind, id = guidInfo(safe(UnitGUID, unit))
    local level = plain(safe(UnitLevel, unit))
    if level == -1 then level = "??" end
    local out = { plain(safe(UnitName, unit)) or NA }
    if kind == "Player" then out[#out + 1] = "玩家"
    else out[#out + 1] = "NPC ID " .. fmt(id) end
    out[#out + 1] = "等級 " .. fmt(level)
    local class = CLASSIFY[plain(safe(UnitClassification, unit)) or ""]
    if class then out[#out + 1] = class end
    local creature = plain(safe(UnitCreatureType, unit))
    if creature then out[#out + 1] = creature end
    local reaction = plain(safe(UnitReaction, unit, "player"))
    out[#out + 1] = type(reaction) ~= "number" and "關係 " .. NA
        or reaction <= 3 and "敵對" or reaction == 4 and "中立" or "友善"
    out[#out + 1] = "生命 " .. bar(safe(UnitHealth, unit), (safe(UnitHealthMax, unit)))
    if plain(safe(UnitIsDeadOrGhost, unit)) then out[#out + 1] = "已死亡" end
    return table.concat(out, " · "), kind ~= "Player" and id or nil, out[1]
end

-- What the mouse points at, read from the game tooltip before the panel appears.
local function tooltipInfo()
    local tip = GameTooltip
    if type(tip) ~= "table" or not plain(safe(tip.IsShown, tip)) then return nil end
    local out = { lines = {} }
    local _, link = safe(tip.GetItem, tip)
    link = plain(link)
    if type(link) == "string" then
        out.item, out.item_name = tonumber(link:match("item:(%d+)")), link:match("%[(.-)%]")
    end
    local spell = { safe(tip.GetSpell, tip) }
    for i = table.maxn(spell), 1, -1 do
        local v = plain(spell[i])
        if type(v) == "number" then out.spell, out.spell_name = v, plain(spell[1]) break end
    end
    local n = plain(safe(tip.NumLines, tip))
    for i = 1, math.min(type(n) == "number" and n or 0, 10) do
        local left, right = _G["GameTooltipTextLeft" .. i], _G["GameTooltipTextRight" .. i]
        local l = type(left) == "table" and plain(safe(left.GetText, left)) or nil
        local r = type(right) == "table" and plain(safe(right.GetText, right)) or nil
        if l or r then out.lines[#out.lines + 1] = (l or "") .. (r and ("    " .. r) or "") end
    end
    return out
end

local function ago(ts, t)
    local s = math.max(0, t - (tonumber(ts) or t))
    return s < 60 and (s .. " 秒前") or (math.floor(s / 60) .. " 分前")
end

local function remember(text)
    text = plain(text)
    if type(text) ~= "string" or text == "" then return end
    AI.messages[#AI.messages + 1] = { ts = now(), text = text }
    if #AI.messages > 2 then table.remove(AI.messages, 1) end
end
function handlers.UI_INFO_MESSAGE(a, b) remember(type(b) == "string" and b or a) end
function handlers.UI_ERROR_MESSAGE(a, b) remember(type(b) == "string" and b or a) end

-- Health and power. Seen in this game: the current values come back as secret values, which an
-- addon may not read or count with but may write on screen. So the panel shows them (the game
-- formats them into the text, see aiLayout) while the saved record leaves them out. What each
-- way of asking gave is kept in db.debug.resources.
local function probe(fn, ...)
    if type(fn) ~= "function" then return nil, "missing" end
    local ok, v = pcall(fn, ...)
    if not ok then return nil, "error" end
    if isSecret(v) then return nil, "secret", v end
    if type(v) ~= "number" then return nil, type(v) end
    return v, "number"
end

local function escape(text) return (text:gsub("%%", "%%%%")) end

-- text (what can be read, for the record and as a fallback), the numbers, and how to show it:
-- a format and its arguments, secret ones among them
local function resource(label, cur, max, pct, seen)
    local c, cs, hidden = probe(unpack(cur))
    local m, ms, hiddenMax = probe(unpack(max))
    seen[label], seen[label .. "_max"] = cs, ms
    if c then
        local text = (m and m > 0) and string.format("%s %d/%d (%d%%)", label, c, m, math.floor(c * 100 / m + 0.5))
            or (label .. " " .. c)
        return text, c, m, nil, escape(text), {}
    end
    local p, ps, hiddenPct = probe(unpack(pct))
    seen[label .. "_pct"] = ps
    if p then
        if p <= 1 then p = p * 100 end
        local text = string.format("%s %d%%", label, math.floor(p + 0.5))
        return text, nil, m, p, escape(text), {}
    end
    local text = label .. " " .. (cs == "secret" and "遊戲隱藏" or NA)
    if hidden ~= nil then
        local top = m or hiddenMax
        if top ~= nil then return text, nil, m, nil, escape(label) .. " %d/%d", { hidden, top } end
        return text, nil, m, nil, escape(label) .. " %d", { hidden }
    end
    if hiddenPct ~= nil then return text, nil, m, nil, escape(label) .. " %d%%", { hiddenPct } end
    return text, nil, m, nil, escape(text), {}
end

local POWER = { [0] = "法力", [1] = "怒氣", [2] = "集中值", [3] = "能量" }

local function resourceLine(data)
    local seen, out, show, args = {}, {}, {}, {}
    local function add(text, f, a)
        out[#out + 1], show[#show + 1] = text, f
        for _, v in ipairs(a) do args[#args + 1] = v end
    end
    local text, cur, max, pct, f, a = resource("生命", { UnitHealth, "player" }, { UnitHealthMax, "player" },
        { UnitHealthPercent, "player" }, seen)
    add(text, f, a)
    data.health, data.health_max, data.health_pct = cur, max, pct
    -- a druid's power follows the form: energy as a cat, rage as a bear, mana otherwise; mana
    -- is shown as well while in a form, since it is what casting needs again
    local kind = plain(safe(UnitPowerType, "player"))
    kind = type(kind) == "number" and kind or 0
    local label = POWER[kind] or "能量"
    text, cur, max, pct, f, a = resource(label, { UnitPower, "player", kind }, { UnitPowerMax, "player", kind },
        { UnitPowerPercent, "player", kind }, seen)
    add(text, f, a)
    data.power_type, data.power, data.power_max, data.power_pct = kind, cur, max, pct
    if kind ~= 0 and select(2, safe(UnitClass, "player")) == "DRUID" then
        local mtext, mcur, mmax, _, mf, ma = resource("法力", { UnitPower, "player", 0 }, { UnitPowerMax, "player", 0 },
            { UnitPowerPercent, "player", 0 }, seen)
        add(mtext, mf, ma)
        data.mana, data.mana_max = mcur, mmax
    end
    if db then
        if type(db.debug) ~= "table" then db.debug = {} end
        seen.at = now()
        db.debug.resources = seen
    end
    return table.concat(out, " · "), table.concat(show, " · "), args
end

-- The minimap: zoom, rotation and how far it reaches, so a route can be drawn on it. How many
-- yards it spans is the game's fixed table per zoom step (indoors smaller), not read from it.
local MINIMAP_OUT = { 466.67, 400, 333.33, 266.67, 200, 133.33 }
local MINIMAP_IN = { 300, 240, 180, 120, 80, 50 }

local function minimapLine(mapID, data)
    local m = Minimap
    if type(m) ~= "table" then return nil end
    local zoom, levels = plain(safe(m.GetZoom, m)), plain(safe(m.GetZoomLevels, m))
    local cvar = type(C_CVar) == "table" and C_CVar.GetCVar or GetCVar
    local rotate = plain(safe(cvar, "rotateMinimap"))
    local indoors = plain(safe(IsIndoors)) and true or false
    local span = type(zoom) == "number" and (indoors and MINIMAP_IN or MINIMAP_OUT)[zoom + 1] or nil
    local parts = { "縮放 " .. (type(zoom) == "number" and (zoom .. "/" .. fmt(type(levels) == "number" and levels - 1 or nil)) or NA) }
    parts[#parts + 1] = rotate == nil and ("旋轉 " .. NA) or (rotate == "1" and "會旋轉（上方=面向）" or "不旋轉（上方=北）")
    parts[#parts + 1] = indoors and "室內" or "戶外"
    local pct
    if span then
        local w = type(C_Map) == "table" and type(mapID) == "number" and plain((safe(C_Map.GetMapWorldSize, mapID))) or nil
        pct = type(w) == "number" and w > 0 and math.floor(span * 1000 / w + 0.5) / 10 or nil
        parts[#parts + 1] = string.format("寬約 %d 碼", math.floor(span + 0.5)) .. (pct and ("（地圖寬 " .. pct .. "%）") or "")
    end
    data.minimap = { zoom = zoom, zoom_levels = levels, rotate = rotate == nil and nil or rotate == "1",
                     indoors = indoors, yards = span and math.floor(span + 0.5) or nil, map_percent = pct }
    return table.concat(parts, " · ")
end

-- The panel's text, and the same facts as data for the AI_SCREENSHOT event. Kept short: it
-- sits in the bottom-left corner so the middle of the screen, the road ahead and the people
-- and buildings on it stay in view. Quests and history are left to the server (MCP).
local function aiText(mouse, mouseUnit, mouseId, mouseName, mapID, x, y, deg, dir)
    local lines, data = {}, { local_ts = time() }
    local t = now()
    local name, level = plain(safe(UnitName, "player")), plain(safe(UnitLevel, "player"))
    lines[1] = "|cffffd100AI 截圖|r v" .. VERSION .. "  " .. date("%H:%M:%S", time()) .. "（" .. date("!%H:%M:%S", t) .. " UTC）"
    lines[#lines + 1] = LABEL:format("角色") .. fmt(name) .. " " .. fmt(level) .. "級 · " .. fmt(formName())
        .. " · " .. ((function()
            local combat = plain(safe(UnitAffectingCombat, "player"))
            data.in_combat = combat
            return combat == nil and "戰鬥 " .. NA or combat and "|cffff5555戰鬥中|r" or "非戰鬥"
        end)())
    local info = type(mapID) == "number" and safe(C_Map.GetMapInfo, mapID) or nil
    local sub = plain(safe(GetSubZoneText))
    lines[#lines + 1] = LABEL:format("地圖") .. fmt(type(info) == "table" and plain(info.name) or zoneName())
        .. (type(sub) == "string" and sub ~= "" and (" / " .. sub) or "") .. " · UiMapID " .. fmt(mapID)
    lines[#lines + 1] = LABEL:format("座標") .. (x and string.format("%.3f, %.3f", x, y) or NA) .. " · "
        .. LABEL:format("面向") .. (deg and (deg .. "° " .. dir) or NA)
    lines[#lines + 1] = "|cff8a8a8a(座標=地圖百分比，左上 0,0；面向 北 0° 順時針)|r"
    local weather, _, strength = currentWeather()
    if weather then
        data.weather, data.weather_intensity = weather, strength
        lines[#lines + 1] = LABEL:format("天氣") .. (WEATHER_TEXT[weather] or weather)
            .. (strength and weather ~= "clear" and string.format("（強度 %.2f）", strength) or "")
    end
    local res, show, args = resourceLine(data)
    lines[#lines + 1] = LABEL:format("資源") .. res
    AI.res = { index = #lines, fmt = LABEL:format("資源") .. show, args = args, n = #args }
    local mini = minimapLine(mapID, data)
    if mini then lines[#lines + 1] = LABEL:format("小地圖") .. mini end
    local target, targetId, targetName = unitLine("target")
    lines[#lines + 1] = LABEL:format("目標") .. (target or "無")
    if target then
        local combo = plain(safe(GetComboPoints, "player", "target"))
        if type(combo) == "number" and combo > 0 then lines[#lines + 1] = "    連擊點數 " .. combo end
    end
    if mouseUnit then
        lines[#lines + 1] = LABEL:format("滑鼠") .. mouseUnit
    elseif mouse and (mouse.item or mouse.spell) then
        lines[#lines + 1] = LABEL:format("滑鼠") .. (mouse.item and ("物品 " .. fmt(mouse.item_name) .. " (item " .. mouse.item .. ")")
            or ("技能 " .. fmt(mouse.spell_name) .. " (spell " .. mouse.spell .. ")"))
    elseif mouse and #mouse.lines > 0 then
        lines[#lines + 1] = LABEL:format("滑鼠") .. "提示框："
    end
    if mouse and not mouseUnit then
        for i, l in ipairs(mouse.lines) do
            if i > 4 then break end
            lines[#lines + 1] = "    |cffbbbbbb" .. l .. "|r"
        end
    end
    for i = #AI.messages, 1, -1 do
        lines[#lines + 1] = LABEL:format("提示") .. AI.messages[i].text .. "（" .. ago(AI.messages[i].ts, t) .. "）"
    end
    data.map_id, data.x, data.y, data.facing = mapID, x, y, deg
    data.target_id, data.target_name = targetId, targetName
    data.mouse_npc_id, data.mouse_name = mouseId, mouseName
    data.mouse_item_id, data.mouse_spell_id = mouse and mouse.item, mouse and mouse.spell
    AI.lines = lines
    return table.concat(lines, "\n"), data
end

-- ------------------------------------------------------------ AI screenshot: position code
-- The position also goes into the picture as a row of black and white squares along the
-- bottom-left edge, so the sync program can read it from the screenshot itself and send it
-- along: the place shown with a picture is then the one of that very moment, not the last
-- one saved (the addon's own records only reach the server after saving).
-- 72 squares of CODE_CELL unscaled UI units (the screen is 768 of them high), left to right,
-- white = 1: 8 bits 10110010, UiMapID 16, x 17 and y 17 (thousandths of a percent; all ones =
-- not known), facing 9 (degrees; 511 = not known), check 5 (the sum of the four numbers mod 32).
local CODE_CELL = 5
local CODE_SYNC = { 1, 0, 1, 1, 0, 0, 1, 0 }

local function shotCode(mapID, x, y, deg)
    local bits = {}
    local function put(v, n)
        for i = n - 1, 0, -1 do bits[#bits + 1] = math.floor(v / 2 ^ i) % 2 end
    end
    for _, b in ipairs(CODE_SYNC) do bits[#bits + 1] = b end
    local m = type(mapID) == "number" and mapID >= 0 and mapID < 65536 and mapID or 0
    local cx = type(x) == "number" and math.floor(x * 1000 + 0.5) or 131071
    local cy = type(y) == "number" and math.floor(y * 1000 + 0.5) or 131071
    if cx < 0 or cx > 100000 or cy < 0 or cy > 100000 then cx, cy = 131071, 131071 end
    local f = type(deg) == "number" and deg % 360 or 511
    put(m, 16) put(cx, 17) put(cy, 17) put(f, 9) put((m + cx + cy + f) % 32, 5)
    return bits
end

local function aiCode(bits)
    if type(CreateFrame) ~= "function" or not UIParent then return nil end
    local f = AI.code
    if not f then
        f = CreateFrame("Frame", "AdventureCollectorAICode", UIParent)
        safe(f.SetIgnoreParentScale, f, true)
        f:SetFrameStrata("FULLSCREEN_DIALOG")
        f:SetPoint("BOTTOMLEFT", UIParent, "BOTTOMLEFT", 0, 0)
        f:SetSize(CODE_CELL * #bits, CODE_CELL)
        f.cells = {}
        for i = 1, #bits do
            local c = f:CreateTexture(nil, "OVERLAY")
            c:SetSize(CODE_CELL, CODE_CELL)
            c:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", (i - 1) * CODE_CELL, 0)
            f.cells[i] = c
        end
        AI.code = f
    end
    for i, b in ipairs(bits) do f.cells[i]:SetColorTexture(b, b, b, 1) end
    f:Show()
    return f
end

-- At most 30% of the screen wide and half of it high, in the bottom-left corner above the code.
local function aiPanel()
    if AI.frame then return AI.frame end
    if type(CreateFrame) ~= "function" or not UIParent then return nil end
    local f = CreateFrame("Frame", "AdventureCollectorAIPanel", UIParent)
    safe(f.SetIgnoreParentScale, f, true)       -- the same size in the picture whatever the UI scale
    f:SetFrameStrata("DIALOG")
    f:SetClampedToScreen(true)
    local bg = f:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(f)
    bg:SetColorTexture(0.02, 0.03, 0.06, 0.92)
    -- three blocks: before the resources, the resources (their own line, so values the game
    -- hides can be written there by the game), and after
    local function block()
        local t = f:CreateFontString(nil, "OVERLAY")
        t:SetJustifyH("LEFT")
        t:SetJustifyV("TOP")
        safe(t.SetSpacing, t, 1)
        return t
    end
    f.text, f.res, f.text2 = block(), block(), block()
    f.text:SetPoint("TOPLEFT", f, "TOPLEFT", 8, -6)
    f.res:SetPoint("TOPLEFT", f.text, "BOTTOMLEFT", 0, -1)
    f.text2:SetPoint("TOPLEFT", f.res, "BOTTOMLEFT", 0, -1)
    f:SetMovable(true)
    f:RegisterForDrag("LeftButton")
    f:SetScript("OnDragStart", function(self) self:StartMoving() end)
    f:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, _, px, py = self:GetPoint()
        if type(point) == "string" then db.settings.aiPanelAt = { point = point, x = px, y = py } end
    end)
    f:Hide()
    AI.frame = f
    return f
end

-- Unscaled UI units: the screen is 768 high and as wide as its shape makes it.
local function screenWidth()
    local w, h = plain(safe(GetScreenWidth)), plain(safe(GetScreenHeight))
    if type(w) == "number" and type(h) == "number" and h > 0 then return 768 * w / h end
    return 1365
end

local function aiLayout(f, lines, res)
    local width = math.floor(math.min(420, screenWidth() * 0.3))
    local tallest = 768 * 0.5 - CODE_CELL - 6
    f:SetWidth(width)
    local at = res and res.index or #lines + 1
    local parts = { { f.text, table.concat(lines, "\n", 1, at - 1) }, { f.res, lines[at] or "" },
                    { f.text2, table.concat(lines, "\n", at + 1) } }
    local size = db.settings.aiFontSize
    local h
    repeat                                       -- smaller type until it fits in half the screen
        h = 0
        for _, p in ipairs(parts) do
            p[1]:SetWidth(width - 16)
            p[1]:SetFont(STANDARD_TEXT_FONT or "Fonts\\FRIZQT__.TTF", size, "")
            p[1]:SetText(p[2])
            local ph = plain(safe(p[1].GetStringHeight, p[1]))
            h = h + (type(ph) == "number" and ph or (p[2] == "" and 0 or size + 2)) + 1
        end
        size = size - 1
    until h + 12 <= tallest or size < 9
    f:SetHeight(math.min(tallest, h + 12))
    -- the values the game hides: it formats them into the text itself (measured above with the
    -- readable text, which is as long); if it refuses, the readable text stays
    if res and res.n > 0 then pcall(f.res.SetFormattedText, f.res, res.fmt, unpack(res.args, 1, res.n)) end
end

local function aiPlace(f)
    f:ClearAllPoints()
    local pos = db.settings.aiPanelAt
    if type(pos) == "table" and type(pos.point) == "string" then
        f:SetPoint(pos.point, UIParent, pos.point, pos.x or 0, pos.y or 0)
    else
        f:SetPoint("BOTTOMLEFT", UIParent, "BOTTOMLEFT", 0, CODE_CELL + 4)
    end
end

local function aiHide()
    AI.busy = nil
    if AI.frame then AI.frame:EnableMouse(false) AI.frame:Hide() end
    if AI.code then AI.code:Hide() end
end

-- test: shown for a while without a screenshot, and draggable to where it should sit
local function aiShot(test)
    if not db or AI.busy then return end
    if not test and type(Screenshot) ~= "function" then say("此客戶端無法截圖") return end
    local mouse = tooltipInfo()                     -- before anything on screen changes
    local mouseUnit, mouseId, mouseName = unitLine("mouseover")
    -- one reading of where the character is, for the panel, the code in the picture and the event
    local mapID, x, y = precisePosition()
    local deg, dir = facing()
    local text, data = aiText(mouse, mouseUnit, mouseId, mouseName, mapID, x, y, deg, dir)
    AI.lastText = text
    AI.lastCode = shotCode(mapID, x, y, deg)
    AI.serial = AI.serial + 1
    local serial = AI.serial
    local f = aiPanel()
    if f then
        aiPlace(f)
        aiLayout(f, AI.lines or { text }, AI.res)
        f:Show()
    end
    aiCode(AI.lastCode)
    local after = type(C_Timer) == "table" and C_Timer.After or nil
    if test then
        AI.busy = "test"
        if f then f:EnableMouse(true) end
        say("AI 截圖面板測試：顯示 10 秒，不會截圖，可以用滑鼠拖曳調整位置（/adventure aishot reset 回到預設）")
        if after then after(10, function() if AI.serial == serial then aiHide() end end) else aiHide() end
        return
    end
    AI.busy = "shot"
    addEvent("AI_SCREENSHOT", data)
    if not after then Screenshot() return end
    -- give the panel a frame or two to be drawn before the picture is taken
    after(db.settings.aiShotDelay, function() if AI.serial == serial and AI.busy == "shot" then Screenshot() end end)
    after(db.settings.aiShotDelay + 4, function()
        if AI.serial == serial and AI.busy == "shot" then
            aiHide()
            say("截圖沒有回應，面板已隱藏")
        end
    end)
end

function AdventureCollector_AIShot() pcall(aiShot, false) end
BINDING_HEADER_ADVENTURECOLLECTOR = "AdventureCollector"
BINDING_NAME_ADVENTURECOLLECTOR_AISHOT = "AI 增強截圖"

-- F12 once, at the first login with this version, if neither the key nor the action is taken.
-- Asked only once, so a player who later unbinds it is never overruled.
function ns.bindAIShot()
    if not db or db.settings.aiKeyOffered or type(SetBinding) ~= "function" or type(GetBindingKey) ~= "function" then return end
    if plain(safe(InCombatLockdown)) then return end
    db.settings.aiKeyOffered = true
    if plain(safe(GetBindingKey, "ADVENTURECOLLECTOR_AISHOT")) then return end
    local taken = plain(safe(GetBindingAction, "F12"))
    if type(taken) == "string" and taken ~= "" then
        say("AI 增強截圖：F12 已經用於「" .. taken .. "」，請到 選單 > 按鍵設定 > 插件 自訂按鍵，或輸入 /adventure aishot")
        return
    end
    if safe(SetBinding, "F12", "ADVENTURECOLLECTOR_AISHOT") then
        safe(SaveBindings, plain(safe(GetCurrentBindingSet)) or 1)
        say("按 F12 拍 AI 增強截圖（可在 選單 > 按鍵設定 > 插件 更改）")
    end
end

ns.aiShot = aiShot
ns.aiState = AI
ns.shotCode = shotCode

-- ------------------------------------------------------------ trades
-- A trade with another player, once it went through: who with, and what each side put in
-- (items and money). The trade window is empty by the time the game says the trade is done,
-- so what is in it is copied each time it changes, and kept as it was when someone pressed
-- Trade (nothing can change after that without undoing the press). Only the game's own "trade
-- complete" counts: seen in the game, both pressing Trade is not enough (both offering money
-- makes the trade fail after both pressed). Cancelled and failed trades are not recorded. The last slot on each side is the one that is "not traded" (an item given to be
-- enchanted): it is kept apart, with the enchantment named.
local trade                    -- the open trade window: { with = ..., last = copy, frozen = copy }
local tradeSeen = { opened = 0, done = 0, cancelled = 0, failed = 0 }

local function tradeSide(info, link, money)
    local slots = plain(MAX_TRADE_ITEMS) or 7
    local side = { money = plain(safe(money)) or 0, items = {} }
    for i = 1, slots do
        local name, _, count, quality, a5, a6 = safe(info, i)
        name = plain(name)
        if type(name) == "string" and name ~= "" then
            local l = plain(safe(link, i))
            local e = { item_id = type(l) == "string" and tonumber(l:match("item:(%d+)")) or nil, name = name,
                        count = plain(count) or 1, quality = plain(quality) }
            if i == slots then
                -- the player's own call answers enchantment fifth, the other side's sixth
                local enchant = plain(info == GetTradePlayerItemInfo and a5 or a6)
                e.enchantment = type(enchant) == "string" and enchant ~= "" and enchant or nil
                side.not_traded = e
            else
                side.items[#side.items + 1] = e
            end
        end
    end
    return side
end

local function tradeCopy()
    if not trade then return end
    trade.last = { gave = tradeSide(GetTradePlayerItemInfo, GetTradePlayerItemLink, GetPlayerTradeMoney),
                   got = tradeSide(GetTradeTargetItemInfo, GetTradeTargetItemLink, GetTargetTradeMoney) }
end

local function tradeNote()
    if not db then return end
    if type(db.debug) ~= "table" then db.debug = {} end
    local d = {}
    for k, v in pairs(tradeSeen) do d[k] = v end
    d.at = now()
    db.debug.trade = d
end

local function tradeDone()
    local t = trade
    trade = nil
    if not t or not charId then return end
    local seen = t.frozen or t.last
    if not seen then return end
    tradeSeen.done = tradeSeen.done + 1
    addEvent("TRADE_COMPLETED", here({ with = t.with, with_guid = t.guid, with_class = t.class, with_level = t.level,
        gave = seen.gave, got = seen.got }))
    dirty.bags = true
    tradeNote()
    say(string.format("已記錄和 %s 的交易：給出 %d 樣%s，收到 %d 樣%s", t.with or "對方", #seen.gave.items,
        seen.gave.money > 0 and ("＋" .. seen.gave.money .. " 銅") or "", #seen.got.items,
        seen.got.money > 0 and ("＋" .. seen.got.money .. " 銅") or ""))
end

function handlers.TRADE_SHOW()
    local name = plain(safe(UnitName, "NPC"))
    if type(name) ~= "string" and type(TradeFrameRecipientNameText) == "table" then
        name = plain(safe(TradeFrameRecipientNameText.GetText, TradeFrameRecipientNameText))
    end
    local _, class = safe(UnitClass, "NPC")
    trade = { with = name, guid = plain(safe(UnitGUID, "NPC")), class = plain(class), level = plain(safe(UnitLevel, "NPC")) }
    tradeSeen.opened = tradeSeen.opened + 1
    tradeCopy()
end

function handlers.TRADE_PLAYER_ITEM_CHANGED() tradeCopy() end
function handlers.TRADE_TARGET_ITEM_CHANGED() tradeCopy() end
function handlers.TRADE_MONEY_CHANGED() tradeCopy() end
function handlers.TRADE_UPDATE() tradeCopy() end

function handlers.TRADE_ACCEPT_UPDATE(player, target)
    if not trade then return end
    tradeCopy()
    if player == 1 or target == 1 or player == true or target == true then
        trade.frozen = trade.last                -- what was on the table when Trade was pressed
    else
        trade.frozen = nil                        -- something changed: the press was undone
    end
end

-- The game says it in the middle of the screen: "交易完成" / "交易取消".
local function tradeMessage(text)
    if not trade or type(text) ~= "string" then return end
    if trade.closed and now() - trade.closed > 3 then trade = nil return end   -- long shut: not about it
    if (ERR_TRADE_COMPLETE and text == ERR_TRADE_COMPLETE) or text:find("交易完成") then
        tradeDone()
    elseif (ERR_TRADE_CANCELLED and text == ERR_TRADE_CANCELLED) or text:find("交易取消") then
        trade = nil
        tradeSeen.cancelled = tradeSeen.cancelled + 1
        tradeNote()
    end
end

local seenInfo, seenError = handlers.UI_INFO_MESSAGE, handlers.UI_ERROR_MESSAGE
function handlers.UI_INFO_MESSAGE(a, b)
    seenInfo(a, b)
    tradeMessage(plain(type(b) == "string" and b or a))
end

-- A red error while trading (e.g. only one side may offer money) means it did not go through.
function handlers.UI_ERROR_MESSAGE(a, b)
    seenError(a, b)
    local text = plain(type(b) == "string" and b or a)
    if trade and type(text) == "string" and text:find("交易") then
        trade.failed = text
        tradeSeen.failed = tradeSeen.failed + 1
        tradeNote()
    end
end

function handlers.TRADE_CLOSED()
    if trade then trade.closed = now() end        -- "trade complete" may still come, a moment later
end

ns.tradeState = function() return trade end

-- ------------------------------------------------------------ map screenshot
-- Takes a screenshot with the world map open and records where the map sits on
-- screen (as fractions), so the agent can crop it into a dashboard background.
local pendingShot

-- Returns the map canvas edges and the screen width, all in root UI units
-- (origin at the bottom-left of the screen). The agent converts them to pixels
-- using the screenshot's real size: UIParent can be shorter than the screen
-- (e.g. below a MacBook notch), so screen fractions cannot be computed here.
local function mapRect()
    local container = WorldMapFrame.ScrollContainer
    local canvas = type(container) == "table" and (container.Child or container) or WorldMapFrame
    local scale = canvas:GetEffectiveScale()
    local screenW = UIParent:GetWidth() * UIParent:GetEffectiveScale()
    if type(WorldFrame) == "table" then
        local ok, w = pcall(function() return WorldFrame:GetWidth() * WorldFrame:GetEffectiveScale() end)
        if ok and type(w) == "number" and w > screenW then screenW = w end
    end
    local left, right = canvas:GetLeft() * scale, canvas:GetRight() * scale
    local top, bottom = canvas:GetTop() * scale, canvas:GetBottom() * scale
    -- A zoomed-in map extends past the screen edges.
    if left < -2 or right > screenW + 2 or bottom < -2 or right - left < screenW * 0.1 then return nil end
    return left, top, right, bottom, screenW
end

local function mapShot()
    if not charId or type(Screenshot) ~= "function" or type(WorldMapFrame) ~= "table"
        or type(C_Timer) ~= "table" then
        say("此客戶端無法使用地圖截圖")
        return
    end
    if not WorldMapFrame:IsShown() then
        if type(ToggleWorldMap) == "function" then ToggleWorldMap() else WorldMapFrame:Show() end
    end
    say("1 秒後截圖：請把地圖縮到最小（看得到整張），並把滑鼠移出地圖")
    C_Timer.After(1, function()
        local ok, left, top, right, bottom, screenW = pcall(mapRect)
        if not ok or not left then
            say("無法取得地圖範圍：請確認世界地圖已開啟且沒有放大")
            return
        end
        local mapID = plain(safe(WorldMapFrame.GetMapID, WorldMapFrame))
        if type(mapID) ~= "number" then mapID = getPosition() end
        if type(mapID) ~= "number" then
            say("無法判斷目前顯示的是哪張地圖")
            return
        end
        local info = safe(C_Map.GetMapInfo, mapID)
        pendingShot = {
            map_id = mapID, map_name = type(info) == "table" and plain(info.name) or nil,
            left_u = left, top_u = top, right_u = right, bottom_u = bottom, screen_w_u = screenW,
            local_ts = time(), -- the PC clock, to match the screenshot file's timestamp
        }
        Screenshot()
    end)
end

-- ------------------------------------------------------------ clean screenshot
-- A picture of the world alone: the interface hidden as with Alt+Z, the screenshot taken a
-- frame or two later, the interface back as soon as the game says the picture was taken or
-- not (and after a few seconds whatever happens). Nothing is drawn on it: the graphics
-- settings it was taken with go in a CLEAN_SCREENSHOT event, for the album on the website.
-- Hiding the interface is not allowed in combat, so it is refused there and called off if a
-- fight starts while the interface is hidden (the game says so just before it locks).
ns.clean = { busy = false, serial = 0 }   -- in ns: the main chunk is at Lua 5.1's 200 locals
ns.clean.CVARS = {
    "graphicsQuality", "graphicsShadowQuality", "graphicsLiquidDetail", "graphicsParticleDensity",
    "graphicsSSAO", "graphicsDepthEffects", "graphicsComputeEffects", "graphicsOutlineMode",
    "graphicsTextureResolution", "graphicsSpellDensity", "graphicsProjectedTextures",
    "graphicsViewDistance", "graphicsEnvironmentDetail", "graphicsGroundClutter",
    "renderScale", "gxWindow", "gxMaximize", "gxFullscreenResolution", "gxWindowedResolution",
    "uiScale", "useUiScale", "screenshotFormat", "screenshotQuality",
}

-- The settings as the game holds them (strings), only those this client answers.
function ns.clean.graphics()
    local cvar = type(C_CVar) == "table" and type(C_CVar.GetCVar) == "function" and C_CVar.GetCVar or GetCVar
    local g = {}
    for _, name in ipairs(ns.clean.CVARS) do
        local v = plain(safe(cvar, name))
        if v ~= nil and v ~= "" then g[name] = v end
    end
    local w, h = safe(GetPhysicalScreenSize)
    w, h = plain(w), plain(h)
    if type(w) == "number" and type(h) == "number" then g.screen_w, g.screen_h = w, h end
    return g
end

function ns.clean.restore()
    if not ns.clean.busy then return end
    ns.clean.busy = false
    ns.clean.data = nil
    if not ns.clean.hid then return end
    ns.clean.hid = nil
    if plain(safe(InCombatLockdown)) then
        ns.clean.showLater = true            -- shown again at PLAYER_REGEN_ENABLED
        say("戰鬥中無法還原介面，脫戰後會自動還原（或按 Alt+Z）")
        return
    end
    if ns.clean.how == "visibility" then safe(SetUIVisibility, true) end
    if not UIParent:IsShown() then safe(UIParent.Show, UIParent) end
end

-- The character and the moment around the picture, for whoever edits it later: who, how they
-- look and get about, the target, the group, the time of day and the weather. Read before the
-- interface is hidden; whatever this client does not answer is left out.
function ns.clean.context(data)
    local c = {}
    c.name, c.level = plain(safe(UnitName, "player")), plain(safe(UnitLevel, "player"))
    local className, classFile = safe(UnitClass, "player")
    c.class, c.class_file = plain(className), plain(classFile)
    c.race = plain((safe(UnitRace, "player")))
    local _, sex = looks("player")
    c.sex = sex
    c.guild = plain((safe(GetGuildInfo, "player")))
    c.form = formName()
    for k, v in pairs((getAbout())) do c[k] = v end
    c.on_taxi = plain(safe(UnitOnTaxi, "player")) or nil
    c.stealthed = plain(safe(IsStealthed)) or nil
    c.dead = plain(safe(UnitIsDeadOrGhost, "player")) or nil
    c.in_combat = plain(safe(UnitAffectingCombat, "player"))
    safe(resourceLine, c)                          -- health and power, as the AI panel shows them
    c.pet = petOf("pet")
    data.character = c
    local desc, targetId, targetName = unitLine("target")
    if desc then data.target = { name = targetName, npc_id = targetId, text = desc } end
    if plain(safe(IsInGroup)) then
        local raid = plain(safe(IsInRaid)) and true or false
        local n = plain(safe(GetNumGroupMembers))
        local members = {}
        for i = 1, raid and (type(n) == "number" and n or 0) or 4 do
            local unit = (raid and "raid" or "party") .. i
            local name = plain(safe(UnitName, unit))
            if type(name) == "string" and name ~= "" and name ~= c.name and name ~= UNKNOWNOBJECT then
                local cls = plain((safe(UnitClass, unit)))
                members[#members + 1] = { name = name, level = plain(safe(UnitLevel, unit)), class = cls }
            end
        end
        data.group = { raid = raid, size = n, members = members }
    end
    local sub = plain(safe(GetSubZoneText))
    if type(sub) == "string" and sub ~= "" then data.subzone = sub end
    data.indoors = plain(safe(IsIndoors)) and true or false
    if plain(safe(IsInInstance)) then data.instance_name = plain((safe(GetInstanceInfo))) end
    data.game_time = gameTime()
    local weather, _, strength = currentWeather()
    data.weather, data.weather_intensity = weather, strength
    data.camera_zoom = plain(safe(GetCameraZoom))
    return data
end

function ns.clean.shot()
    if not db then return end
    if ns.clean.busy or AI.busy == "shot" or pendingShot then say("上一張截圖還沒完成") return end
    if type(Screenshot) ~= "function" or type(UIParent) ~= "table" then say("此客戶端無法截圖") return end
    if plain(safe(InCombatLockdown)) then say("戰鬥中無法隱藏介面，脫戰後再截") return end
    -- everything is read before the screen changes
    local data = { local_ts = time(), graphics = ns.clean.graphics() }
    data.graphics.ui_scale_effective = plain(safe(UIParent.GetEffectiveScale, UIParent))
    local mapID, x, y = precisePosition()
    data.map_id, data.x, data.y, data.facing = mapID, x, y, (facing())
    data.zone_name = zoneName()
    safe(ns.clean.context, data)
    ns.clean.serial = ns.clean.serial + 1
    local serial = ns.clean.serial
    ns.clean.busy, ns.clean.data, ns.clean.showLater = true, data, nil
    -- an interface the player already hid stays hidden afterwards
    ns.clean.hid, ns.clean.how = nil, nil
    if UIParent:IsShown() then
        -- the game's own Alt+Z also hides the names above heads; plain Hide where it is missing
        if type(SetUIVisibility) == "function" and pcall(SetUIVisibility, false) and not UIParent:IsShown() then
            ns.clean.how = "visibility"
        else
            safe(UIParent.Hide, UIParent)
        end
        ns.clean.hid = not UIParent:IsShown()
    end
    local after = type(C_Timer) == "table" and C_Timer.After or nil
    if not after then Screenshot() return end
    -- two frames drawn without the interface, then the picture
    after(0, function() after(0, function()
        if ns.clean.serial == serial and ns.clean.busy then Screenshot() end
    end) end)
    after(4, function()
        if ns.clean.serial == serial and ns.clean.busy then
            ns.clean.restore()
            say("截圖沒有回應，介面已還原")
        end
    end)
end

-- Called off when a fight starts: PLAYER_REGEN_DISABLED comes just before the lock.
function ns.cleanCombat()
    if ns.clean.busy then
        ns.clean.restore()
        say("進入戰鬥，乾淨截圖已取消")
    end
end

function ns.cleanAfterCombat()
    if not ns.clean.showLater then return end
    ns.clean.showLater = nil
    if ns.clean.how == "visibility" then safe(SetUIVisibility, true) end
    if not UIParent:IsShown() then safe(UIParent.Show, UIParent) end
end

function ns.clean.info()
    local g = ns.clean.graphics()
    g.ui_scale_effective = type(UIParent) == "table" and plain(safe(UIParent.GetEffectiveScale, UIParent)) or nil
    if db then
        if type(db.debug) ~= "table" then db.debug = {} end
        g.at = now()
        db.debug.graphics = g
    end
    local names = {}
    for _, name in ipairs(ns.clean.CVARS) do names[#names + 1] = name end
    names[#names + 1] = "screen_w"
    names[#names + 1] = "screen_h"
    names[#names + 1] = "ui_scale_effective"
    say("畫質設定（也存進存檔 debug.graphics）：")
    local missing = {}
    for _, name in ipairs(names) do
        if g[name] == nil then missing[#missing + 1] = name else say("  " .. name .. " = " .. tostring(g[name])) end
    end
    if #missing > 0 then say("  讀不到：" .. table.concat(missing, ", ")) end
end

function AdventureCollector_CleanShot() pcall(ns.clean.shot) end
BINDING_NAME_ADVENTURECOLLECTOR_CLEANSHOT = "乾淨截圖（隱藏介面）"

ns.cleanShot = ns.clean.shot
ns.graphicsInfo = ns.clean.graphics

function handlers.SCREENSHOT_SUCCEEDED()
    if ns.clean.busy then
        local data = ns.clean.data
        ns.clean.restore()
        if ns.cleanButton and ns.cleanButton.flash then pcall(ns.cleanButton.flash) end
        local quiet = ns.clean.quiet
        ns.clean.quiet = nil
        if addEvent("CLEAN_SCREENSHOT", data) and not quiet then say("乾淨截圖完成，按「存檔」後會上傳") end
        return
    end
    if AI.busy == "shot" then aiHide() end
    if not pendingShot then return end
    local shot = pendingShot
    pendingShot = nil
    if addEvent("MAP_SCREENSHOT", shot) then
        if type(db.mapShots) ~= "table" then db.mapShots = {} end
        db.mapShots[shot.map_id] = true
        say("地圖截圖完成（" .. tostring(shot.map_name or shot.map_id) .. "），按「存檔」後會上傳")
    end
end

function handlers.SCREENSHOT_FAILED()
    if ns.clean.busy then
        ns.clean.restore()
        ns.clean.quiet = nil
        say("乾淨截圖失敗，介面已還原")
        return
    end
    if AI.busy == "shot" then
        aiHide()
        say("AI 截圖失敗")
    end
    if pendingShot then
        pendingShot = nil
        say("截圖失敗")
    end
end

-- ------------------------------------------------------------ 自動截圖 (BETA)
-- A picture taken by itself when something worth keeping happens, so it is there even when the
-- player forgot. Three levels, each a set of moments and how often at most:
--   大事件 big:   level up, a boss killed, an instance entered for the first time, an epic or better, an achievement
--   偶爾 some:    and a zone seen for the first time, a rare (or an elite out in the world), a blue item; 5 minutes apart
--   經常 often:   and every quest done, a death, a spell learned, a dungeon left with the group, and a view now and
--                 then (15 minutes without a picture, somewhere else); 1 minute apart
-- The big moments are never held back by the gap or the day's cap (30 偶爾, 100 經常). Moments that come
-- together make one picture with all their reasons. In a fight it waits for the fight to end (a minute at
-- most), except a boss, taken as it falls. The interface is hidden (as 乾淨截圖) for moments about the
-- place and the character (a level, an achievement, a first instance or zone, a view) and kept for those
-- about what happened (a boss, loot, a kill, a quest, a death), kept too in a fight, where it cannot be
-- hidden; one picture for several moments keeps it if any of them wants it. Off by default; the record
-- (AUTO_SCREENSHOT) carries the reasons, for the album. Zones and instances are noted as seen even while
-- it is off, so turning it on does not count old places as new.
ns.auto = { pending = nil, last = 0, serial = 0, SCENERY = 900 }
ns.auto.LEVELS = {
    big = { rank = 3, gap = 0, name = "大事件", hint = "只截升級、首領、第一次進副本、紫裝以上" },
    some = { rank = 2, gap = 300, cap = 30, name = "偶爾", hint = "再加新地區、稀有怪、藍裝；5 分鐘最多一張" },
    often = { rank = 1, gap = 60, cap = 100, name = "經常", hint = "再加任務、死亡、新技能、風景；1 分鐘一張" },
}
-- the moments whose picture is better without the interface (when it is "auto")
ns.auto.SCENIC = { LEVEL_UP = true, ACHIEVEMENT_EARNED = true, INSTANCE_ENTERED = true, ZONE_CHANGED = true, SCENERY = true }
ns.auto.CLEAN = { auto = "自動判斷", ui = "保留介面", clean = "乾淨截圖" }

function ns.auto.seen()
    local e = extra()
    if type(e.autoSeen) ~= "table" then e.autoSeen = {} end
    for _, k in ipairs({ "zones", "instances" }) do
        if type(e.autoSeen[k]) ~= "table" then e.autoSeen[k] = {} end
    end
    return e.autoSeen
end

-- Today's count of pictures taken by itself (big ones counted too).
function ns.auto.today(add)
    local e, day = extra(), date("%Y-%m-%d")
    if type(e.autoShots) ~= "table" or e.autoShots.day ~= day then e.autoShots = { day = day, n = 0 } end
    if add then e.autoShots.n = e.autoShots.n + 1 end
    return e.autoShots.n
end

function ns.auto.firstTime(kind, key)
    if key == nil then return false end
    local s = ns.auto.seen()[kind]
    key = tostring(key)
    if s[key] then return false end
    s[key] = true
    return true
end

-- How much a recorded event matters (3 big, 2 some, 1 often, nil not at all), why, and whether it is
-- taken at once (a boss as it falls).
function ns.auto.why(t, p)
    if t == "LEVEL_UP" then return 3, "升到 " .. tostring(p.level) .. " 級" end
    if t == "ENCOUNTER_END" then
        if p.success then return 3, "擊敗首領 " .. (p.name or ""), true end
        return nil
    end
    if t == "ACHIEVEMENT_EARNED" then return 3, "成就 " .. (p.name or "") end
    if t == "INSTANCE_ENTERED" then
        if ns.auto.firstTime("instances", p.instance_id) then return 3, "第一次進入 " .. (p.name or "副本") end
        return nil
    end
    if t == "ZONE_CHANGED" then
        if ns.auto.firstTime("zones", p.zone_name or p.map_id) then return 2, "第一次來到 " .. (p.zone_name or "新地區") end
        return nil
    end
    if t == "ITEM_LOOTED" and type(p.item_id) == "number" then
        local fn = type(C_Item) == "table" and C_Item.GetItemInfo or GetItemInfo
        local q = plain((select(3, safe(fn, p.item_id))))
        if type(q) ~= "number" then return nil end
        if q >= 4 then return 3, "拿到 " .. (p.item_name or "紫色物品") end
        if q == 3 then return 2, "拿到 " .. (p.item_name or "藍色物品") end
        return nil
    end
    if t == "MOB_KILLED" and type(p.monster_guid) == "string" then
        if plain(safe(UnitGUID, "target")) ~= p.monster_guid then return nil end
        local c = plain(safe(UnitClassification, "target"))
        if c == "worldboss" then return 3, "擊殺 " .. (p.monster_name or "世界首領") end
        if c == "rare" or c == "rareelite" then return 2, "擊殺稀有怪 " .. (p.monster_name or "") end
        if c == "elite" and not plain(safe(IsInInstance)) then return 2, "擊殺精英 " .. (p.monster_name or "") end
        return nil
    end
    if t == "QUEST_COMPLETED" then return 1, "完成任務 " .. (p.quest_name or "") end
    if t == "PLAYER_DIED" then return 1, "死亡" end
    if t == "SPELL_LEARNED" then return 1, "學會 " .. (p.name or "新技能") end
    if t == "INSTANCE_LEFT" and plain(safe(IsInGroup)) then return 1, "和隊友打完 " .. (p.name or "副本") end
    if t == "SCENERY" then return 1, "沿途風景" end
    return nil
end

function ns.auto.consider(t, p)
    if not db then return end
    local rank, why, quick = ns.auto.why(t, p or {})
    local s = db.settings
    if not rank or not s.autoShot then return end
    local L = ns.auto.LEVELS[s.autoShotLevel] or ns.auto.LEVELS.some
    if rank < L.rank then return end
    if rank < 3 and not ns.auto.pending then        -- a reason joining a picture already coming is never held back
        if time() - ns.auto.last < L.gap then return end
        if L.cap and ns.auto.today() >= L.cap then return end
    end
    ns.auto.queue(rank, why, quick, ns.auto.SCENIC[t] or false)
end

function ns.auto.queue(rank, why, quick, scenic)
    local a = ns.auto
    if a.pending then
        local r = a.pending.reasons
        if #r < 5 then r[#r + 1] = why end
        a.pending.rank = math.max(a.pending.rank, rank)
        a.pending.quick = a.pending.quick or quick
        a.pending.scenic = a.pending.scenic and scenic
        return
    end
    a.pending = { reasons = { why }, rank = rank, quick = quick, scenic = scenic, since = time() }
    a.serial = a.serial + 1
    local serial = a.serial
    local after = type(C_Timer) == "table" and C_Timer.After or nil
    if not after then a.fire() return end
    local function try()
        if a.serial ~= serial or not a.pending then return end
        if not a.pending.quick and plain(safe(UnitAffectingCombat, "player")) and time() - a.pending.since < 60 then
            after(1, try)
            return
        end
        a.fire()
    end
    after(quick and 0.5 or 1, try)
end

function ns.auto.fire()
    local a = ns.auto
    local p = a.pending
    a.pending = nil
    if not p or not db or type(Screenshot) ~= "function" then return end
    if ns.clean.busy or AI.busy == "shot" or pendingShot then return end      -- one of the player's own is under way
    local data = { reasons = p.reasons, rank = p.rank, level = db.settings.autoShotLevel, local_ts = time() }
    local mapID, x, y = precisePosition()
    data.map_id, data.x, data.y, data.facing, data.zone_name = mapID, x, y, (facing()), zoneName()
    local sub = plain(safe(GetSubZoneText))
    if type(sub) == "string" and sub ~= "" then data.subzone = sub end
    a.last, a.lastMap, a.lastX, a.lastY = time(), mapID, x, y
    a.today(true)
    local mode = db.settings.autoShotClean
    local clean = (mode == "clean" or (mode ~= "ui" and p.scenic)) and not plain(safe(InCombatLockdown))
        and type(UIParent) == "table" and UIParent:IsShown()
    data.clean = clean or nil
    addEvent("AUTO_SCREENSHOT", data)
    if clean then
        ns.clean.quiet = true                      -- its own line below, not 乾淨截圖完成
        local before = ns.clean.serial
        ns.clean.shot()
        if ns.clean.serial == before then ns.clean.quiet = nil Screenshot() end   -- refused: with the interface then
    else
        Screenshot()
    end
    -- said a moment later: a line said now would be in the picture (taken as this frame ends)
    local line = "|cff8fd3e0自動截圖|r：" .. table.concat(p.reasons, "、")
    if type(C_Timer) == "table" and type(C_Timer.After) == "function" then C_Timer.After(1, function() say(line) end) else say(line) end
end

-- 經常 only: a view now and then, when nothing else was taken for a while and the player is somewhere else.
function ns.auto.tick()
    local a = ns.auto
    if not db or not db.settings.autoShot or db.settings.autoShotLevel ~= "often" or a.pending then return end
    if time() - a.last < a.SCENERY then return end
    if plain(safe(UnitAffectingCombat, "player")) or plain(safe(UnitIsDeadOrGhost, "player")) or plain(safe(UnitIsAFK, "player")) then return end
    local mapID, x, y = getPosition()
    if a.lastMap and mapID == a.lastMap and type(x) == "number" and type(a.lastX) == "number"
        and math.abs(x - a.lastX) + math.abs(y - (a.lastY or y)) < 3 then return end
    ns.auto.consider("SCENERY", {})
end

-- On or off (nil leaves it), and the level (nil leaves it); the gear menu repainted.
-- Choices the sync program wrote into Settings.lua (made there or on another computer), taken where they
-- were made later than the ones held here.
function ns.auto.fromRemote()
    local r = type(AdventureCollectorRemote) == "table" and AdventureCollectorRemote.autoShot
    if type(r) ~= "table" or type(r.at) ~= "number" or r.at <= (db.settings.autoShotAt or 0) then return end
    db.settings.autoShot = r.on and true or false
    if ns.auto.LEVELS[r.level] then db.settings.autoShotLevel = r.level end
    if ns.auto.CLEAN[r.clean] then db.settings.autoShotClean = r.clean end
    db.settings.autoShotAt = r.at
end

function ns.auto.set(on, level, clean)
    if not db then return end
    db.settings.autoShotAt = time()                -- chosen here now: newer than any other computer's
    if level and ns.auto.LEVELS[level] then db.settings.autoShotLevel = level end
    if clean and ns.auto.CLEAN[clean] then
        db.settings.autoShotClean = clean
        if ns.gearMenu and ns.gearMenu.paintAuto then ns.gearMenu.paintAuto() end
        say("自動截圖的介面：" .. ns.auto.CLEAN[clean] .. (clean == "auto" and "（風景、升級藏介面；戰鬥、拾取留介面）" or ""))
        return
    end
    if on ~= nil then db.settings.autoShot = on and true or false end
    if db.settings.autoShot then
        local zone = zoneName()
        if zone then ns.auto.firstTime("zones", zone) end   -- where the player stands now is not new
        if ns.auto.last == 0 then ns.auto.last = time() end   -- no view straight away
    end
    if ns.gearMenu and ns.gearMenu.paintAuto then ns.gearMenu.paintAuto() end
    local L = ns.auto.LEVELS[db.settings.autoShotLevel]
    say(db.settings.autoShot and ("自動截圖（BETA）已開啟：" .. L.name .. "，" .. L.hint) or "自動截圖已關閉")
end

-- /adventure autoshot test: one picture taken by itself 3 seconds on, with no key pressed, to see
-- that this client lets the addon do it (it is refused with a warning if not, and then switched off).
function ns.auto.test()
    if type(C_Timer) ~= "table" or type(C_Timer.After) ~= "function" or type(Screenshot) ~= "function" then
        say("此客戶端無法自動截圖") return
    end
    say("3 秒後會自己截一張（不用按鍵），看看遊戲允不允許……")
    C_Timer.After(3, function()
        ns.auto.pending = { reasons = { "測試" }, rank = 0, since = time() }
        ns.auto.fire()
    end)
end

-- ------------------------------------------------------------ event wiring
ns.unregistered = {}
local frame = type(CreateFrame) == "function" and CreateFrame("Frame") or nil

-- The game reports when it stops an addon from calling something it protects. Remember
-- which call it was (also when it happens while the file is still loading, before the
-- saved table exists), and switch off the optional feature that made it.
ns.blocked = {}
local function onBlocked(kind, addon, func)
    addon, func = plain(addon), plain(func)
    if addon ~= ADDON_NAME then return end
    local key = kind .. ":" .. tostring(func)
    if not db then                                 -- still loading: kept here, written out at login
        ns.blocked[key] = (ns.blocked[key] or 0) + 1
        return
    end
    if type(db.debug) ~= "table" then db.debug = {} end
    if type(db.debug.blocked) ~= "table" then db.debug.blocked = {} end
    db.debug.blocked[key] = (db.debug.blocked[key] or 0) + 1
    if type(func) ~= "string" or func:find("MapPosition") then
        if db.settings.matePositions ~= false then
            say("遊戲不允許插件讀取隊友位置，已自動停用這項功能。其他紀錄不受影響。")
        end
        db.settings.matePositions = false
    end
    if type(func) == "string" and func:find("Screenshot") and db.settings.autoShot then
        db.settings.autoShot = false               -- this client will not let it take one by itself
        say("遊戲不允許插件自己截圖，自動截圖已關閉。")
    end
    if type(func) == "string" and func:find("LoggingCombat") then
        db.settings.combatLogCheck = false         -- this client refuses the question: never ask again
    end
end
function handlers.ADDON_ACTION_BLOCKED(addon, func) onBlocked("blocked", addon, func) end
function handlers.ADDON_ACTION_FORBIDDEN(addon, func) onBlocked("forbidden", addon, func) end
if frame then
    -- These two first, so a refusal while registering the rest is still seen.
    pcall(frame.RegisterEvent, frame, "ADDON_ACTION_FORBIDDEN")
    pcall(frame.RegisterEvent, frame, "ADDON_ACTION_BLOCKED")
    for event in pairs(WINDOWS) do
        if not handlers[event] then handlers[event] = function() end end
    end
    for event in pairs(handlers) do
        -- Registering an unknown event throws; never let that abort the file. Remember which
        -- ones the client refused, so missing data can be told apart from "nothing happened".
        if not pcall(frame.RegisterEvent, frame, event) then
            ns.unregistered[#ns.unregistered + 1] = event
        end
    end
    table.sort(ns.unregistered)
    frame:SetScript("OnEvent", function(_, event, ...)
        if WINDOWS[event] ~= nil then pcall(ns.noteWindow, event) end
        local h = handlers[event]
        if h then
            local ok, err = pcall(h, ...)
            if not ok then say("error in " .. event .. ": " .. tostring(err)) end
        end
    end)
end

-- ------------------------------------------------------------ name probe
-- What this client's name calls really answer, every value as it comes back (type and text):
-- the full name (main and second name) is to be taken from what is seen here, not assumed.
-- Printed, and kept in the saved file (debug.names) to be read back.
local function shown(v)
    if isSecret(v) then return "<secret>" end
    if type(v) == "string" then return '"' .. v .. '"' end
    return type(v) .. ":" .. tostring(v)
end

local function counted(...) return select("#", ...), { ... } end

local function every(f, ...)
    if type(f) ~= "function" then return "（沒有這個函式）" end
    local n, packed = counted(pcall(f, ...))
    if not packed[1] then return "（錯誤：" .. tostring(packed[2]) .. "）" end
    local out = {}
    for i = 2, n do out[#out + 1] = shown(packed[i]) end
    return #out > 0 and table.concat(out, ", ") or "（沒有回傳值）"
end

local function nameProbe()
    local lines = {
        "GetRealmName() = " .. every(GetRealmName),
        "GetNormalizedRealmName() = " .. every(GetNormalizedRealmName),
    }
    for _, unit in ipairs({ "player", "target", "party1", "party2", "party3", "party4" }) do
        local ok, exists = pcall(UnitExists, unit)
        if unit == "player" or (ok and exists and not isSecret(exists)) then
            local guid = plain(safe(UnitGUID, unit))
            lines[#lines + 1] = "[" .. unit .. "] UnitGUID = " .. shown(guid)
            lines[#lines + 1] = "  UnitName = " .. every(UnitName, unit)
            lines[#lines + 1] = "  UnitFullName = " .. every(UnitFullName, unit)
            lines[#lines + 1] = "  GetUnitName(true) = " .. every(GetUnitName, unit, true)
            lines[#lines + 1] = "  GetUnitName(false) = " .. every(GetUnitName, unit, false)
            if type(guid) == "string" then
                lines[#lines + 1] = "  GetPlayerInfoByGUID = " .. every(GetPlayerInfoByGUID, guid)
            end
        end
    end
    if db then
        if type(db.debug) ~= "table" then db.debug = {} end
        db.debug.names = { at = now(), version = VERSION, lines = lines }
    end
    say("名稱測試（也存進存檔 debug.names；選一個目標、組隊時再跑一次會更完整）：")
    for _, line in ipairs(lines) do say(line) end
end
ns.nameProbe = nameProbe

-- ------------------------------------------------------------ slash
local function status()
    if not db then say("not initialised yet") return end
    local mapID, x, y = getPosition()
    say("v" .. VERSION .. (db.settings.enabled and " (collecting)" or " (PAUSED)"))
    say("character: " .. tostring(plain(safe(UnitName, "player")))
        .. "  level " .. tostring(plain(safe(UnitLevel, "player"))))
    say("zone: " .. tostring(zoneName()) .. "  map " .. tostring(mapID)
        .. "  pos " .. tostring(x) .. ", " .. tostring(y))
    local weather, kind, strength = currentWeather()
    say("天氣: " .. (weather and ((WEATHER_TEXT[weather] or weather) .. "  type " .. tostring(kind)
        .. "  強度 " .. tostring(strength)) or "這個版本讀不到"))
    say("NPC 台詞: " .. (db.settings.npcSpeech == false and "關閉" or "開啟") .. "  遊戲時間: " .. tostring(gameTime()))
    say("events this session: " .. sessionEvents .. "  stored: " .. #db.events
        .. "  next seq: " .. db.nextSequence)
    say("character id: " .. tostring(charId))
    local logging = combatLogOn()
    if logging ~= nil then say("戰鬥紀錄 (/combatlog): " .. (logging and "已開啟" or "可能沒有開（遊戲的回報不一定準）")) end
end

SLASH_ADVENTURECOLLECTOR1 = "/adventure"
SLASH_ADVENTURECOLLECTOR2 = "/advc"
SlashCmdList = SlashCmdList or {}
SlashCmdList.ADVENTURECOLLECTOR = function(msg)
    msg = string.lower(tostring(msg or "")):match("^%s*(.-)%s*$")
    if msg:match("^chat") then
        ns.chatCommand(msg)
    elseif msg == "npc on" or msg == "npc off" or msg == "npc" then
        if db then
            if msg ~= "npc" then db.settings.npcSpeech = msg == "npc on" end
            say("NPC 與首領台詞紀錄：" .. (db.settings.npcSpeech == false and "關閉" or
                "開啟（副本裡或組隊時記成台詞；其他時候和對話、任務文字、書本、NPC 頭銜一起記成遊戲內文字）"))
        end
    elseif msg == "pvptest" then
        -- The other faction's reading tried on the target, any faction; printed only, nothing written.
        local info, why = ns.pvp.read("target", true)
        if not info then
            say("pvptest：目標" .. (why or "讀不到") .. "（先選一個其他玩家當目標）")
        else
            local mine = info.faction == plain(safe(UnitFactionGroup, "player"))
            local shape = "pvptest：%s%s｜%s｜%s %s｜等級 %s｜%s｜%s — %s"
            say(shape:format(info.name, info.realm and ("-" .. info.realm) or "",
                tostring(info.faction_name or info.faction), tostring(info.race), tostring(info.class), tostring(info.level or "??"),
                tostring(info.sex or "?"), plain(safe(UnitIsEnemy, "player", "target")) == true and "敵對" or "不敵對",
                mine and "同陣營：實際不會記（只測讀取）" or "敵對陣營：遇到時會記成 ENEMY_PLAYER_SEEN"))
        end
        local n = 0
        for _ in pairs(ns.pvp.seen) do n = n + 1 end
        say("pvptest：這次登入已記下 " .. n .. " 個敵對陣營玩家")
    elseif msg == "names" then
        nameProbe()
    elseif msg == "threat" then
        threatStatus()
    elseif msg == "on" or msg == "off" then
        if db then
            db.settings.enabled = (msg == "on")
            say(db.settings.enabled and "collecting enabled" or "collecting paused")
        end
    elseif msg == "save" then
        saveNow()
    elseif msg == "mapshot" then
        mapShot()
    elseif msg:match("^aishot") then
        local what = msg:match("^aishot%s+(%S+)")
        if what == "reset" then
            if db then db.settings.aiPanelAt = nil end
            say("AI 截圖面板回到預設位置")
        else
            aiShot(what == "test")
        end
    elseif msg:match("^cleanshot") then
        if msg:match("^cleanshot%s+info") then ns.clean.info() else ns.clean.shot() end
    elseif msg:match("^combatlog") then
        if not db then return end
        local what = msg:match("^combatlog%s+(%S+)")
        if what == "on" then          -- only ever on, now and at every login: safe to type whatever the state
            db.settings.combatLogAuto, db.settings.combatLogAutoChosen = true, true
            checkCombatLog(true)
        elseif what == "auto" then
            db.settings.combatLogAuto = not db.settings.combatLogAuto
            db.settings.combatLogAutoChosen = true
            say(db.settings.combatLogAuto and "之後每次登入會自動開啟戰鬥紀錄" or "不再自動開啟戰鬥紀錄（要恢復：/adventure combatlog on）")
            if db.settings.combatLogAuto then checkCombatLog() end
        elseif what == "quiet" then
            db.settings.combatLogRemind = not db.settings.combatLogRemind
            say(db.settings.combatLogRemind and "進遊戲時會提醒確認戰鬥紀錄" or "進遊戲時不再提醒確認戰鬥紀錄")
        else
            local on = combatLogOn()
            if on == nil then say("這個遊戲版本不讓插件知道戰鬥紀錄有沒有開，請自己輸入 /combatlog 確認")
            elseif on then say("戰鬥紀錄已開啟")
            else checkCombatLog(true) end
        end
    elseif msg == "cleanbutton" then
        ns.cleanButtonShow()
    elseif msg == "autoshot" or msg:match("^autoshot ") then
        local arg = msg:match("^autoshot%s+(%S+)")
        local levels = { big = "big", some = "some", often = "often", ["大事件"] = "big", ["偶爾"] = "some", ["經常"] = "often" }
        local cleanArg = msg:match("^autoshot%s+clean%s+(%S+)")
        if arg == "clean" and ns.auto.CLEAN[cleanArg or ""] then ns.auto.set(nil, nil, cleanArg)
        elseif arg == "test" then ns.auto.test()
        elseif arg == "on" then ns.auto.set(true)
        elseif arg == "off" then ns.auto.set(false)
        elseif levels[arg or ""] then ns.auto.set(true, levels[arg])
        else
            local L = ns.auto.LEVELS[db.settings.autoShotLevel]
            say("自動截圖（BETA）：" .. (db.settings.autoShot and "開啟" or "關閉") .. "，" .. L.name .. "，今天已截 " .. ns.auto.today() .. " 張。"
                .. "，介面：" .. ns.auto.CLEAN[db.settings.autoShotClean] .. "  /adventure autoshot on|off|big|some|often|test，clean auto|ui|clean")
        end
    elseif msg == "button" then
        if db then
            db.settings.showButton = not db.settings.showButton
            if saveButton then
                if db.settings.showButton then saveButton:Show() else saveButton:Hide() end
            end
            say(db.settings.showButton and "存檔按鈕已顯示" or "存檔按鈕已隱藏")
        end
    elseif msg == "help" then
        say("/adventure [status] - 狀態;  /adventure save - 立即存檔;  /adventure mapshot - 截目前地圖當底圖;  /adventure aishot [test|reset] - AI 增強截圖 (預設 F12);  /adventure cleanshot [info] - 隱藏介面的乾淨截圖，畫質記成資料 (info: 列出讀到的畫質設定);  /adventure chat - 聊天紀錄設定;  "
            .. "/adventure combatlog - 確認戰鬥紀錄 (on: 開啟並每次登入自動開, auto: 切換自動開 (預設開), quiet: 不提醒);  "
            .. "/adventure threat - 仇恨讀取狀態;  "
            .. "/adventure pvptest - 用目前目標測試敵對陣營玩家的讀取 (只顯示、不記);  /athreat - 即時仇恨面板設定;  /adventure button - 顯示/隱藏存檔按鈕;  /adventure cleanbutton - 顯示/隱藏乾淨截圖按鈕;  "
            .. "/adventure on|off - 啟用/暫停")
    else
        status()
    end
end

-- Exposed for automated tests (not used in game).
ns.handlers = handlers
ns.samplePosition = samplePosition
ns.addEvent = addEvent
ns.getPosition = getPosition
ns.saveNow = saveNow
