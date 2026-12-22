"""A mocked WoW: Forever client that runs the BagBoard addon in Lua 5.1 (lupa), driven step by step from Python.

    game = Game(addon_dir=..., saved_path=..., log_path=...)
    game.start()                   # game start: empties the log, loads the addon and the saved file, logs in
    game.advance(15)               # the clock moves on, timers that come due run in order
    game.fire("BAG_UPDATE_DELAYED"); game.slash("keep [link]"); game.run("BAGS[0][5] = {2589, 5}")
    game.reload()                  # PLAYER_LOGOUT, the saved file is written, the UI loads again
    game.crash()                   # gone, nothing written

The clock is mocked: time(), GetTime() and the times in the log follow game.now, which only advance() and setting
game.now change. C_Log.LogMessage appends a line in the client's format to log_path at once, without the client's
buffer (the buffer's effects are produced by changing the files, see rig.py). The saved file is written only by
write_saved(), reload() and logout(), the way the client writes SavedVariables.
"""
import os
import time

from lupa import lua51

DEV = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(DEV)
ADDON_SOURCE = os.path.join(ROOT, "addon", "BagBoard")


def log_line(text, when):
    """One line of General.log as the client writes it: "12/20 12:56:11.704  [N][Lua] <text>", local time."""
    ms = int(round(when * 1000))
    return "%s.%03d  [N][Lua] %s" % (time.strftime("%m/%d %H:%M:%S", time.localtime(ms // 1000)), ms % 1000, text)


# The client itself: a clock that only moves when told, timers with due times, events, chat, the log.
CLIENT = r'''
NOW, BOOT = 0, 0
timers = {}
local function addTimer(d, fn, every, times)
  local t = { due = NOW + (d or 0), fn = fn, every = every, times = times }
  t.Cancel = function(self) self.cancelled = true end
  t.IsCancelled = function(self) return self.cancelled == true end
  timers[#timers+1] = t
  return t
end
C_Timer = {
  After = function(d, fn) addTimer(d, fn) end,
  NewTimer = function(d, fn) local t; t = addTimer(d, function() fn(t) end); return t end,
  NewTicker = function(d, fn, times) local t; t = addTimer(d, function() fn(t) end, d, times); return t end,
}
local function runOne(t)
  if t.cancelled then return end
  t.fn()
  if t.every and not t.cancelled then
    t.times = t.times and t.times - 1
    if not t.times or t.times > 0 then t.due = t.due + t.every; timers[#timers+1] = t end
  end
end
-- Every timer that comes due within the next "seconds", in order of due time, the clock set to each in turn.
function advance(seconds)
  local stop = NOW + seconds
  while true do
    local best
    for i, t in ipairs(timers) do if t.due <= stop and (not best or t.due < timers[best].due) then best = i end end
    if not best then break end
    local t = table.remove(timers, best)
    if t.due > NOW then NOW = t.due end
    runOne(t)
  end
  NOW = stop
end
-- Every timer queued so far, whatever its time, round by round; the clock stays (the old harness's way).
function runTimers(rounds) for _ = 1, rounds do local t = timers; timers = {}; for _, x in ipairs(t) do runOne(x) end end end
function time() return math.floor(NOW) end
function GetTime() return NOW - BOOT end
function GetServerTime() return math.floor(NOW) end
CHAT, ECHO = {}, false
function print(...)
  local parts = {}
  for i = 1, select("#", ...) do parts[i] = tostring((select(i, ...))) end
  local line = table.concat(parts, " ")
  CHAT[#CHAT+1] = line
  if ECHO then io.write("[chat] ", line, "\n") end
end
KNOWN_EVENTS = {}
for _, e in ipairs({ "ADDON_LOADED", "PLAYER_LOGIN", "PLAYER_ENTERING_WORLD", "PLAYER_LOGOUT",
  "BAG_UPDATE_DELAYED", "PLAYERBANKSLOTS_CHANGED", "BANK_TABS_CHANGED", "BANKFRAME_OPENED", "BANKFRAME_CLOSED",
  "MERCHANT_SHOW", "MERCHANT_UPDATE", "MERCHANT_CLOSED", "AUCTION_HOUSE_CLOSED", "QUEST_PROGRESS", "QUEST_COMPLETE",
  "QUEST_LOG_UPDATE", "SKILL_LINES_CHANGED", "TRADE_SKILL_SHOW", "TRADE_SKILL_LIST_UPDATE", "NEW_RECIPE_LEARNED",
  "GET_ITEM_INFO_RECEIVED", "PLAYER_MONEY", "PLAYER_LEVEL_UP", "PLAYER_EQUIPMENT_CHANGED", "PLAYER_TALENT_UPDATE",
  "CHARACTER_POINTS_CHANGED", "TRAIT_CONFIG_UPDATED", "ACTIVE_TALENT_GROUP_CHANGED",
  "ZONE_CHANGED", "ZONE_CHANGED_INDOORS", "ZONE_CHANGED_NEW_AREA" }) do KNOWN_EVENTS[e] = 1 end
-- Loot windows, casts and kills (Game.loot_window(), cast(), kill()), and the chat lines of others' loot.
for _, e in ipairs({ "LOOT_READY", "LOOT_OPENED", "LOOT_SLOT_CLEARED", "LOOT_CLOSED", "UNIT_SPELLCAST_SENT",
  "PARTY_KILL", "UNIT_DIED", "CHAT_MSG_LOOT", "CHAT_MSG_MONEY", "CHAT_MSG_CURRENCY" }) do KNOWN_EVENTS[e] = 1 end
CHAR = { name = "Olpheer", realm = "Heathbloke" }
META = {}
C_AddOns = { GetAddOnMetadata = function(addon, field) if addon == "BagBoard" then return META[field] end end }
-- C_Log, only when the Python side names a log file: each line is appended at once (LOGPREFIX formats the time).
function useLog(path, prefix)
  C_Log = { LogMessage = function(text)
    local f = assert(io.open(path, "ab"))
    f:write(prefix(NOW), tostring(text), "\n")
    f:close()
  end }
end
function writeSaved(path)
  local f = assert(io.open(path, "wb"))
  f:write(dump("BagBoardDB"))
  f:close()
end
'''

# The world the character lives in: items, bags, bank, quests, skills, recipes, merchants, Questie; dump().
WORLD = r'''
HOOKS = {}
TooltipDataProcessor = { AddTooltipPostCall = function(t, fn) HOOKS[#HOOKS+1] = fn end }
ItemRefTooltip = {}
bit = { band = function(a, b) local r, p = 0, 1 while a > 0 and b > 0 do if a % 2 == 1 and b % 2 == 1 then r = r + p end a = math.floor(a/2); b = math.floor(b/2); p = p * 2 end return r end }
local frames = {}
UIParent = {}
GameTooltip = setmetatable({}, { __index = function() return function() end end })
function CreateFrame(kind, name)
  local f = { events = {}, scripts = {} }
  local known = KNOWN_EVENTS
  function f:RegisterEvent(e) if not known[e] then error("Attempt to register unknown event " .. e) end self.events[e] = true end
  function f:SetScript(n, fn) self.scripts[n] = fn end
  setmetatable(f, { __index = function() return function() end end })
  frames[#frames+1] = f
  return f
end
function fire(event, ...) for _, f in ipairs(frames) do if f.events[event] and f.scripts.OnEvent then f.scripts.OnEvent(f, event, ...) end end end
SlashCmdList = {}
MODHOOKS = {}
function HandleModifiedItemClick(link) end
function hooksecurefunc(name, fn, post)
  if type(name) == "table" then        -- hooksecurefunc(table, "method", fn)
    local t, m, orig = name, fn, name[fn]
    t[m] = function(...) local r = { orig(...) }; post(...); return unpack(r) end
  elseif name == "HandleModifiedItemClick" then MODHOOKS[#MODHOOKS+1] = fn end
end
function MODCLICK(link) MODHOOKS[#MODHOOKS](link) end
-- Merchant: a buyback list that holds at most 12 sold items, and the confirm dialog.
BUYBACK, POPUPS, StaticPopupDialogs = {}, {}, {}
function sell(id, count) BUYBACK[#BUYBACK+1] = { id = id, count = count or 1 }; if #BUYBACK > 12 then table.remove(BUYBACK, 1) end; fire("MERCHANT_UPDATE") end
function GetNumBuybackItems() return #BUYBACK end
function GetBuybackItemLink(i) return BUYBACK[i] and ("|cffffffff|Hitem:" .. BUYBACK[i].id .. "::::|h[Item " .. BUYBACK[i].id .. "]|h|r") end
function GetBuybackItemInfo(i) local b = BUYBACK[i]; if b then return "Item " .. b.id, 0, 10, b.count end end
function BuybackItem(i) print("(mock) bought back item " .. BUYBACK[i].id); table.remove(BUYBACK, i); fire("MERCHANT_UPDATE") end
function StaticPopup_Show(which, a, b, data) local p = { which = which, data = data }; POPUPS[#POPUPS+1] = p; print("(mock) dialog: " .. StaticPopupDialogs[which].text:format(a, b):gsub("\n", " ")); return p end
function answer(accept) local p = table.remove(POPUPS); local d = StaticPopupDialogs[p.which]; if accept == "alt" then d.OnAlt(p, p.data) elseif accept then d.OnAccept(p, p.data) end end
function UnitName() return CHAR.name end
function GetRealmName() return CHAR.realm end
function UnitClass() return "Schamane", "SHAMAN", 7 end
function UnitRace() return "Tauren", "Tauren", 6 end
function UnitFactionGroup() return "Horde" end
function UnitLevel() return 26 end
function GetLocale() return "deDE" end
function GetMoney() return 184523 end
function InCombatLockdown() return false end
-- Secret values (Midnight-style): SECRET stands for one; issecretvalue() tells it, as the client's does.
SECRET = newproxy()
function issecretvalue(v) return v == SECRET end

-- Where the character is: PLACE (Game.go() changes it). x and y as the client gives them, 0 to 1; instance: the
-- instance type ("party", "raid", ...) or false; taxi: on a flight; secret: map and position are secret values.
PLACE = { map = 1411, zone = "Durotar", subzone = "Tal der Prüfungen", x = 0.4361, y = 0.6872, instance = false,
          taxi = false, secret = false }
C_Map = {
  GetBestMapForUnit = function(unit) if unit == "player" then return PLACE.secret and SECRET or PLACE.map end end,
  GetPlayerMapPosition = function(map, unit)
    if unit ~= "player" or PLACE.instance or map ~= (PLACE.secret and SECRET or PLACE.map) then return nil end
    return { GetXY = function() if PLACE.secret then return SECRET, SECRET end return PLACE.x, PLACE.y end }
  end,
}
function GetZoneText() return PLACE.zone end
function GetRealZoneText() return PLACE.zone end
function GetSubZoneText() return PLACE.subzone end
function GetMinimapZoneText() return PLACE.subzone ~= "" and PLACE.subzone or PLACE.zone end
function IsInInstance() if PLACE.instance then return true, PLACE.instance end return false, "none" end
function UnitOnTaxi(unit) return unit == "player" and PLACE.taxi or false end

-- GUIDs: the player's (UNIT_GUIDS.player), the names the client gives for GUIDs (GUID_NAMES; a value may be SECRET),
-- and the item IDs of container items (ITEM_GUIDS).
UNIT_GUIDS = { player = "Player-5208-0A1B2C3D" }
GUID_NAMES, ITEM_GUIDS = {}, {}
function UnitGUID(unit) return UNIT_GUIDS[unit] end
function UnitNameFromGUID(guid) return GUID_NAMES[guid] end
-- The group: the names of the other players in it (GROUP[name] = true); the client takes their names as units.
GROUP = {}
function UnitIsPlayer(unit) return unit == "player" or GROUP[unit] == true end
function UnitInParty(unit) return unit == "player" or GROUP[unit] == true end
function UnitInRaid(unit) return nil end
function IsInGroup() return next(GROUP) ~= nil end
GOLD_AMOUNT, SILVER_AMOUNT, COPPER_AMOUNT = "%d Gold", "%d Silber", "%d Kupfer"
-- The loot window (Game.loot_window()): LOOT = {fishing, slots = {{kind (1 item, 2 money, 3 currency), id, n, text
-- (the coin text of a money slot), sources = {guid, count, ...}, taken}}}; a slot taken is empty, as the client's.
LOOT = nil
local function lootSlot(i) local s = LOOT and LOOT.slots[i]; if s and not s.taken then return s end end
function GetNumLootItems() return LOOT and #LOOT.slots or 0 end
function GetLootSlotType(i) local s = lootSlot(i); return s and s.kind or 0 end
function GetLootSlotInfo(i)
  local s = lootSlot(i); if not s then return nil end
  if s.kind == 1 then return 134000, ITEMS[s.id] and ITEMS[s.id][1] or ("Item " .. s.id), s.n, nil, 1, false, false, nil, false end
  if s.kind == 2 then return 133784, s.text, 0, nil, 0, false, false, nil, false end
  return 1, "Währung " .. s.id, s.n, s.id, 1, false, false, nil, false
end
function GetLootSlotLink(i)
  local s = lootSlot(i)
  if s and s.kind == 1 then return "|cffffffff|Hitem:" .. s.id .. "::::|h[" .. (ITEMS[s.id] and ITEMS[s.id][1] or s.id) .. "]|h|r" end
end
function GetLootSourceInfo(i) local s = lootSlot(i); if s then return unpack(s.sources) end end
function LootSlotHasItem(i) local s = lootSlot(i); return s ~= nil and s.kind == 1 end
function IsFishingLoot() return LOOT and LOOT.fishing or false end
function openLoot(window, autoloot, fromItem)
  LOOT = window
  local function takeAll() for i, s in ipairs(LOOT.slots) do if not s.taken then s.taken = true; fire("LOOT_SLOT_CLEARED", i) end end end
  fire("LOOT_READY", autoloot)
  if autoloot then takeAll() end         -- fast autoloot: the window is empty before LOOT_OPENED
  fire("LOOT_OPENED", autoloot, fromItem)
  takeAll()
  fire("LOOT_CLOSED")
  LOOT = nil
end
function ReloadUI() print("RELOAD") end
NUM_BAG_SLOTS = 4

-- id = {name, quality, ilvl, minLevel, type, subType, stack, equipLoc, sell, classID, subclassID, bind, reagent}
ITEMS = {
  [2449] = {"Erdwurzel", 1, 10, 0, "Handwerkswaren", "Kraut", 20, "", 20, 7, 9, 0, true},
  [2453] = {"Wilddornrose", 1, 20, 0, "Handwerkswaren", "Kraut", 20, "", 25, 7, 9, 0, true},
  [3820] = {"Würgetang", 1, 20, 0, "Handwerkswaren", "Kraut", 20, "", 100, 7, 9, 0, true},
  [3356] = {"Königsblut", 1, 24, 0, "Handwerkswaren", "Kraut", 20, "", 30, 7, 9, 0, true},
  [3372] = {"Bleiphiole", 1, 15, 0, "Handwerkswaren", "Sonstiges", 20, "", 10, 7, 11, 0, true},
  [4306] = {"Seidenstoff", 1, 30, 0, "Handwerkswaren", "Stoff", 20, "", 150, 7, 5, 0, true},
  [2589] = {"Leinenstoff", 1, 5, 0, "Handwerkswaren", "Stoff", 20, "", 13, 7, 5, 0, true},
  [5469] = {"Straußenfleisch", 1, 12, 0, "Handwerkswaren", "Fleisch", 10, "", 9, 7, 8, 0, true},
  [6358] = {"Öliger Schwarzmaulfisch", 1, 15, 0, "Handwerkswaren", "Fleisch", 20, "", 4, 7, 8, 0, true},
  [5075] = {"Blutsplitter", 1, 1, 0, "Quest", "Quest", 20, "", 0, 12, 0, 4, false},
  [4865] = {"Ruinierter Balg", 0, 1, 0, "Verschiedenes", "Plunder", 5, "", 5, 15, 0, 0, false},
  [6659] = {"Krummsäbel des Affen", 2, 23, 18, "Waffe", "Einhandschwerter", 1, "INVTYPE_WEAPON", 2311, 2, 7, 2, false},
  [929]  = {"Heiltrank", 1, 22, 12, "Verbrauchbar", "Trank", 5, "", 75, 0, 1, 0, false},
  [5140] = {"Blitzstrahlpulver", 1, 20, 0, "Handwerkswaren", "Sonstiges", 20, "", 6, 7, 11, 0, true},
  [4338] = {"Magiestoff", 1, 40, 0, "Handwerkswaren", "Stoff", 20, "", 250, 7, 5, 0, true},
}
PENDING = { [3820] = 1 }   -- first lookup of this id returns nothing, like an uncached item
C_Item = {
  GetItemInfo = function(id)
    if PENDING[id] then PENDING[id] = nil; return nil end
    local i = ITEMS[id]; if not i then return nil end
    return i[1], "|cffffffff|Hitem:" .. id .. "|h[" .. i[1] .. "]|h|r", i[2], i[3], i[4], i[5], i[6], i[7], i[8], 134000, i[9], i[10], i[11], i[12], 0, nil, i[13]
  end,
  RequestLoadItemDataByID = function() end,
  GetItemIDByGUID = function(guid) return ITEM_GUIDS[guid] end,
}
BAGS = {
  [0] = { {2449, 14}, {2453, 20}, {2453, 6}, {3820, 9}, false, {5075, 7}, {4865, 3}, {6659, 1}, {929, 4}, false, false, false, false, false, false, false },
  [1] = { {3372, 12}, {4306, 20}, {4306, 3}, {5469, 8}, {6358, 17}, {2589, 20}, false, false, false, false },
  [5] = { {3356, 20}, {3356, 20}, {5140, 11}, {4338, 4}, {2589, 20}, false, false, false },
}
C_Container = {
  GetContainerNumSlots = function(bag) return BAGS[bag] and #BAGS[bag] or 0 end,
  GetContainerItemInfo = function(bag, slot)
    local s = BAGS[bag] and BAGS[bag][slot]; if not s then return nil end
    return { itemID = s[1], stackCount = s[2], isBound = (s[1] == 5075), hyperlink = "|cffffffff|Hitem:" .. s[1] .. "|h[" .. ITEMS[s[1]][1] .. "]|h|r" }
  end,
  GetContainerItemQuestInfo = function(bag, slot)
    local s = BAGS[bag] and BAGS[bag][slot]
    return { isQuestItem = s and s[1] == 5075 or false }
  end,
}
C_Bank = { FetchPurchasedBankTabIDs = function() return { 5 } end }
Enum = { TooltipDataType = { Item = 0 }, BankType = { Character = 0, Account = 2 }, GameRule = { PvPRuleset = 1, RPRuleset = 2, HardcoreRuleset = 3 } }
C_GameRules = { IsGameRuleActive = function(rule) return rule == 1 end }      -- a PvP realm
function GetCurrentRegionName() return "EU" end

LOG = { [888] = true, [1489] = true }
DONE = { [870] = true }
C_QuestLog = {
  IsQuestFlaggedCompleted = function(id) return DONE[id] or false end,
  GetLogIndexForQuestID = function(id) return LOG[id] and 3 or nil end,
  GetNumQuestLogEntries = function() return 3 end,
  GetInfo = function(i)
    if i == 1 then return { isHeader = true, title = "Brachland" } end
    if i == 2 then return { questID = 888, title = "Gestohlene Beute", level = 16 } end
    if i == 3 then return { questID = 1489, title = "Hamuul Runentotem", level = 22 } end
  end,
  IsComplete = function(id) return false end,
  GetQuestObjectives = function(id)
    if id == 888 then return { { text = "Blutsplitter: 7/10", type = "item", numFulfilled = 7, numRequired = 10, finished = false } } end
    return {}
  end,
}
function GetNumSkillLines() return 7 end
function GetSkillLineInfo(i)
  local t = { {"Berufe", true}, {"Alchemie", false, 166, 225}, {"Kräuterkunde", false, 142, 150}, {"Sekundäre Fertigkeiten", true},
    {"Kochkunst", false, 170, 225}, {"Angeln", false, 214, 225}, {"Erste Hilfe", false, 139, 150} }
  local s = t[i]; return s[1], s[2], nil, s[3], 0, 0, s[4]
end

QUESTS = {
  [888]  = { name = "Gestohlene Beute", lvl = 16, min = 11, obj = { nil, nil, { {5075, nil, 10} } } },
  [870]  = { name = "Die vergessenen Teiche", lvl = 13, min = 10, obj = { nil, nil, { {2449, nil, 5} } } },
  [2202] = { name = "Uldaman-Reagenzien", lvl = 42, min = 36, obj = { nil, nil, { {3820, nil, 8}, {3356, nil, 12} } } },
  [4449] = { name = "Nur für Allianz", lvl = 30, min = 25, races = 77, obj = { nil, nil, { {4306, nil, 10} } } },
  [7652] = { name = "Spende: Seidenstoff", lvl = 60, min = 26, obj = { nil, nil, { {4306, nil, 60} } }, src = { 2589 } },
}
local qids = {}
for id in pairs(QUESTS) do qids[#qids+1] = id end
table.sort(qids)
LibQuestieDB = {
  Quest = {
    GetAllIds = function() return qids end,
    objectives = function(id) return QUESTS[id] and QUESTS[id].obj end,
    requiredSourceItems = function(id) return QUESTS[id] and QUESTS[id].src end,
    name = function(id) return QUESTS[id] and QUESTS[id].name end,
    questLevel = function(id) return QUESTS[id] and QUESTS[id].lvl end,
    requiredLevel = function(id) return QUESTS[id] and QUESTS[id].min end,
    requiredRaces = function(id) return QUESTS[id] and QUESTS[id].races end,
    requiredClasses = function(id) error("simulated failure inside QuestieDB") end,
  },
  Item = { startQuest = function() return nil end, relatedQuests = function(id) if id == 2449 then return { 870 } end end,
    -- recipe items: 13947 sold by two NPCs, 13948 dropped by many and a quest reward, 13949 nowhere
    vendors = function(id) if id == 13947 then return { 248201, 0 } end end,
    npcDrops = function(id) if id == 13948 then return { 1, 2, 3, 4 } end end,
    objectDrops = function(id) return nil end,
    questRewards = function(id) if id == 13948 then return { 7652 } end end },
  Npc = {
    name = function(id) return ({ [248201] = "Pawani" })[id] end,
    subName = function(id) return ({ [248201] = "Lederverarbeitungsbedarf" })[id] end,
    zoneID = function(id) return ({ [248201] = 14 })[id] end,
    friendlyToFaction = function(id) return "H" end,
  },
  Enum = { raceMaskById = { [6] = 32 }, classKeys = { SHAMAN = 64 } },
}

RECIPES = {
  [3447] = { name = "Heiltrank", learned = true, diff = 3, out = 929, r = { {2453, 1}, {3372, 1} } },
  [3448] = { name = "Geringer Unsichtbarkeitstrank", learned = true, diff = 2, out = 3823, r = { {3356, 1}, {3372, 1} } },
  [7837] = { name = "Feueröl", learned = true, diff = 1, out = 6371, r = { {6358, 2}, {3372, 1} } },
  [3450] = { name = "Elixier der Seelenstärke", learned = false, diff = 0, out = 3825, r = { {3820, 1}, {3356, 1}, {3372, 1} } },
}
local rids = {}
for id in pairs(RECIPES) do rids[#rids+1] = id end
table.sort(rids)
C_TradeSkillUI = {
  IsTradeSkillLinked = function() return false end,
  GetBaseProfessionInfo = function() return { professionName = "Alchemie", skillLevel = 166, maxSkillLevel = 225 } end,
  GetAllRecipeIDs = function() return rids end,
  GetRecipeInfo = function(id) local r = RECIPES[id]; return { name = r.name, learned = r.learned, relativeDifficulty = r.diff, maxTrivialLevel = ({[3447]=110,[3448]=185,[7837]=205,[3450]=230})[id], icon = 1, sub = {} } end,
  GetRecipeSchematic = function(id)
    local r = RECIPES[id]; local slots = {}
    for _, x in ipairs(r.r) do slots[#slots+1] = { quantityRequired = x[2], reagents = { { itemID = x[1] } } } end
    return { name = r.name, outputItemID = r.out, reagentSlotSchematics = slots }
  end,
}

-- Writes a table the way the WoW client writes SavedVariables.
local function ser(v, ind, buf)
  local t = type(v)
  if t == "table" then
    buf[#buf+1] = "{\n"
    local n = #v
    for i = 1, n do
      buf[#buf+1] = ind; ser(v[i], ind, buf); buf[#buf+1] = ", -- [" .. i .. "]\n"
    end
    local keys = {}
    for k in pairs(v) do if not (type(k) == "number" and k >= 1 and k <= n and k % 1 == 0) then keys[#keys+1] = k end end
    table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
    for _, k in ipairs(keys) do
      buf[#buf+1] = ind .. (type(k) == "number" and ("[" .. k .. "]") or string.format("[%q]", k)) .. " = "
      ser(v[k], ind, buf); buf[#buf+1] = ",\n"
    end
    buf[#buf+1] = ind .. "}"
  elseif t == "string" then buf[#buf+1] = string.format("%q", v):gsub("\\\n", "\\n")
  else buf[#buf+1] = tostring(v) end
end
function dump(name) local buf = { "\n" .. name .. " = " }; ser(_G[name], "", buf); buf[#buf+1] = "\n"; return table.concat(buf) end
'''

# Crafting and mail, run after WORLD: the profession window's Create button (casts that use up the materials and put
# the product into the bags), the mailbox's inbox (INBOX, newest first, for any mail: from a character, an NPC or the
# auction house with its invoice) and sending mail. Taking from the inbox and sending are answered by the "server" a
# moment later (MAIL_DELAY), as in the client: right after the call the mail still holds what was taken.
MAIL_AND_CRAFT = r'''
for _, e in ipairs({ "UNIT_SPELLCAST_SUCCEEDED", "TRADE_SKILL_ITEM_CRAFTED_RESULT", "MAIL_SHOW", "MAIL_CLOSED",
  "MAIL_INBOX_UPDATE", "MAIL_SUCCESS", "MAIL_FAILED", "MAIL_SEND_SUCCESS", "CLOSE_INBOX_ITEM",
  "PLAYER_INTERACTION_MANAGER_FRAME_SHOW", "PLAYER_INTERACTION_MANAGER_FRAME_HIDE" }) do KNOWN_EVENTS[e] = 1 end
MONEY = MONEY or GetMoney()
function GetMoney() return MONEY end
local function changeMoney(delta) if delta ~= 0 then MONEY = MONEY + delta; fire("PLAYER_MONEY") end end

-- hooksecurefunc on a global function too (SendMail, TakeInboxItem, ...): a post-hook, as the client's.
local baseHook = hooksecurefunc
function hooksecurefunc(name, fn, post)
  if type(name) == "string" and name ~= "HandleModifiedItemClick" and type(_G[name]) == "function" then
    local orig = _G[name]
    _G[name] = function(...) local r = { orig(...) }; fn(...); return unpack(r) end
  else
    return baseHook(name, fn, post)
  end
end

local function link(id) local i = ITEMS[id]; return "|cffffffff|Hitem:" .. id .. "::::|h[" .. (i and i[1] or ("Item " .. id)) .. "]|h|r" end
local function intoBags(id, count)
  local limit = ITEMS[id] and ITEMS[id][7] or 20
  for bag = 0, NUM_BAG_SLOTS do
    for _, s in ipairs(BAGS[bag] or {}) do
      if s and s[1] == id and s[2] < limit then
        local n = math.min(count, limit - s[2]); s[2] = s[2] + n; count = count - n
        if count == 0 then return end
      end
    end
  end
  for bag = 0, NUM_BAG_SLOTS do
    local slots = BAGS[bag] or {}
    for i = 1, #slots do
      if not slots[i] then slots[i] = { id, math.min(count, limit) }; count = count - slots[i][2] end
      if count <= 0 then return end
    end
  end
end
local function fromBags(id, count)
  for bag = 0, NUM_BAG_SLOTS do
    local slots = BAGS[bag] or {}
    for i = 1, #slots do
      local s = slots[i]
      if s and s[1] == id and count > 0 then
        local n = math.min(count, s[2]); s[2] = s[2] - n; count = count - n
        if s[2] == 0 then slots[i] = false end
      end
    end
  end
end

-- Crafting. CRAFTING.order: "cast first" (UNIT_SPELLCAST_SUCCEEDED, then TRADE_SKILL_ITEM_CRAFTED_RESULT), "result
-- first", or "no result" (a client without the result event); made: how many one go makes (default 1).
CRAFTING = { order = "cast first", castTime = 3, made = nil, casts = 0 }
C_TradeSkillUI.CraftRecipe = function(id, count)
  local r = RECIPES[id]
  if not r then return end
  for n = 1, count or 1 do
    C_Timer.After(n * CRAFTING.castTime, function()
      for _, x in ipairs(r.r) do fromBags(x[1], x[2]) end
      local made = CRAFTING.made or 1
      if not ITEMS[r.out] then ITEMS[r.out] = { r.name, 1, 20, 0, "Verbrauchbar", "Trank", 20, "", 10, 0, 1, 0, false } end
      intoBags(r.out, made)
      CRAFTING.casts = CRAFTING.casts + 1
      local guid = "Cast-3-1-1-1-" .. id .. "-" .. CRAFTING.casts
      local result = { itemID = r.out, quantity = made, hyperlink = link(r.out), itemGUID = "Item-1-0-" .. CRAFTING.casts,
        craftingQuality = 0, isCrit = false, multicraft = 0, isEnchant = false }
      if CRAFTING.order == "result first" then fire("TRADE_SKILL_ITEM_CRAFTED_RESULT", result) end
      fire("UNIT_SPELLCAST_SUCCEEDED", "player", guid, id)
      if CRAFTING.order == "cast first" then fire("TRADE_SKILL_ITEM_CRAFTED_RESULT", result) end
      fire("BAG_UPDATE_DELAYED")
    end)
  end
end

-- The inbox: INBOX[i] = { sender, subject, money, cod, items = { {itemID, count} or false, ... } (attachment slots),
-- invoice = { invoiceType, itemName, playerName, bid, buyout, deposit, consignment, count } or nil, read }.
-- MAIL_INSTANT: the client has emptied the slot before a hook on the take function runs (unchecked which is true).
INBOX, MAIL_DELAY, MAIL_INSTANT, MAILBOX_OPEN = {}, 0.3, false, false
ATTACHMENTS_MAX_RECEIVE, ATTACHMENTS_MAX_SEND = 16, 12
-- The client's subjects of auction house mail (German client; a mail of the auction house without an invoice has one).
AUCTION_SOLD_MAIL_SUBJECT = AUCTION_SOLD_MAIL_SUBJECT or "Auktion erfolgreich: %s"
AUCTION_EXPIRED_MAIL_SUBJECT = AUCTION_EXPIRED_MAIL_SUBJECT or "Auktion abgelaufen: %s"
AUCTION_REMOVED_MAIL_SUBJECT = AUCTION_REMOVED_MAIL_SUBJECT or "Auktion abgebrochen: %s"
AUCTION_WON_MAIL_SUBJECT = AUCTION_WON_MAIL_SUBJECT or "Auktion gewonnen: %s"
AUCTION_OUTBID_MAIL_SUBJECT = AUCTION_OUTBID_MAIL_SUBJECT or "Überboten: %s"
function GetInboxNumItems() return #INBOX, #INBOX end
function GetInboxHeaderInfo(i)
  local m = INBOX[i]; if not m then return nil end
  local count, first = 0, nil
  for a = 1, ATTACHMENTS_MAX_RECEIVE do local x = m.items and m.items[a]; if x then count = count + 1; first = first or x end end
  return 133458, nil, m.sender, m.subject, m.money or 0, m.cod or 0, 30, count > 0 and count or nil, m.read or false,
    false, false, true, false, first and first[2] or nil, first and link(first[1]) or nil
end
function GetInboxItem(i, a)
  local x = INBOX[i] and INBOX[i].items and INBOX[i].items[a]
  if x then return ITEMS[x[1]] and ITEMS[x[1]][1] or ("Item " .. x[1]), x[1], 134000, x[2], 1, true, false end
end
function GetInboxItemLink(i, a) local x = INBOX[i] and INBOX[i].items and INBOX[i].items[a]; return x and link(x[1]) end
function GetInboxInvoiceInfo(i)
  local v = INBOX[i] and INBOX[i].invoice
  if v then return v.invoiceType, v.itemName, v.playerName, v.bid, v.buyout, v.deposit, v.consignment, 0, 0, 0, v.count end
end
-- A mail left without money and items goes, as the client deletes it (so later mails move up). The events of a
-- take are fired when the server answers; with MAIL_INSTANT the mail is emptied at once, the events still come a
-- moment later (the client fires events between frames, not inside the call).
local function emptied(m)
  local left = (m.money or 0) > 0
  for a = 1, ATTACHMENTS_MAX_RECEIVE do if m.items and m.items[a] then left = true end end
  if not left then for j, x in ipairs(INBOX) do if x == m then table.remove(INBOX, j) end end end
end
local function take(m, attachments, withMoney)
  local events = {}
  if withMoney and (m.money or 0) > 0 then
    local n = m.money; m.money = 0
    events[#events + 1] = function() changeMoney(n); fire("MAIL_SUCCESS") end
  end
  for _, a in ipairs(attachments) do
    local x = m.items[a]
    if x then
      m.items[a] = false
      events[#events + 1] = function() intoBags(x[1], x[2]); fire("MAIL_SUCCESS", x[1]); fire("BAG_UPDATE_DELAYED") end
    end
  end
  emptied(m)
  return function() for _, e in ipairs(events) do e() end; fire("MAIL_INBOX_UPDATE") end
end
local function serverAnswer(m, attachments, withMoney)
  if MAIL_INSTANT then C_Timer.After(0, take(m, attachments, withMoney))
  else C_Timer.After(MAIL_DELAY, function() take(m, attachments, withMoney)() end) end
end
function TakeInboxItem(i, a)
  local m = INBOX[i]; if not (m and m.items and m.items[a]) then return end
  if (m.cod or 0) > 0 then changeMoney(-m.cod); m.cod = 0 end
  serverAnswer(m, { a }, false)
end
function TakeInboxMoney(i)
  local m = INBOX[i]; if not (m and (m.money or 0) > 0) then return end
  serverAnswer(m, {}, true)
end
function AutoLootMailItem(i)
  local m = INBOX[i]; if not m then return end
  local all = {}
  for a = 1, ATTACHMENTS_MAX_RECEIVE do all[a] = a end
  serverAnswer(m, all, true)
end
-- Forever's mail frame is opened through the interaction manager (MailInfo, 17); MAIL_CLOSED never fires there.
function openMailbox()
  MAILBOX_OPEN = true
  fire("PLAYER_INTERACTION_MANAGER_FRAME_SHOW", 17); fire("MAIL_SHOW"); fire("MAIL_INBOX_UPDATE")
end
function closeMailbox()
  MAILBOX_OPEN = false
  fire("PLAYER_INTERACTION_MANAGER_FRAME_HIDE", 17)
end

-- Sending: SENDMAIL.items (attachment slots, { itemID, count }), money, cod. attachMail(bag, slot) puts a bag's
-- stack into the next slot. SendMail answers MAIL_SEND_SUCCESS a moment later, or MAIL_FAILED for a receiver the
-- server does not know (MAIL_NOBODY); postage 30c per attachment, at least 30c.
SENDMAIL, MAIL_NOBODY, SENT = { items = {}, money = 0, cod = 0 }, { Niemand = true }, {}
function attachMail(bag, slot)
  local s = BAGS[bag][slot]
  for a = 1, ATTACHMENTS_MAX_SEND do
    if not SENDMAIL.items[a] then SENDMAIL.items[a] = { s[1], s[2] }; BAGS[bag][slot] = false; fire("BAG_UPDATE_DELAYED"); return end
  end
end
function GetSendMailItem(a)
  local x = SENDMAIL.items[a]
  if x then return ITEMS[x[1]] and ITEMS[x[1]][1] or ("Item " .. x[1]), x[1], 134000, x[2], 1 end
end
function GetSendMailItemLink(a) local x = SENDMAIL.items[a]; return x and link(x[1]) end
function SetSendMailMoney(n) SENDMAIL.money = n; return true end
function SetSendMailCOD(n) SENDMAIL.cod = n end
function GetSendMailMoney() return SENDMAIL.money end
function GetSendMailCOD() return SENDMAIL.cod end
function GetSendMailPrice()
  local n = 0
  for a = 1, ATTACHMENTS_MAX_SEND do if SENDMAIL.items[a] then n = n + 1 end end
  return 30 * math.max(1, n)
end
function SendMail(to, subject, body)
  local cost = GetSendMailPrice() + SENDMAIL.money
  C_Timer.After(MAIL_DELAY, function()
    if MAIL_NOBODY[to] then fire("MAIL_FAILED"); return end
    SENT[#SENT + 1] = { to = to, subject = subject, items = SENDMAIL.items, money = SENDMAIL.money, cod = SENDMAIL.cod }
    SENDMAIL = { items = {}, money = 0, cod = 0 }
    changeMoney(-cost)
    fire("MAIL_SEND_SUCCESS")
  end)
end
'''

# Other addons the player has, run after Notes.lua and before BagBoard: Auctionator's public functions (a price for
# even item IDs, none for odd ones) and its selling tab (not public); a price list when Notes.lua has none.
OTHER_ADDONS = r'''
Auctionator = { API = { v1 = {
  GetAuctionPriceByItemID = function(caller, id) if id % 2 == 0 then return id * 10 end end,
  GetAuctionAgeByItemID = function(caller, id) if id % 2 == 0 then return 3 end end,
  GetAuctionPriceByItemLink = function(caller, link) return nil end,
  GetAuctionAgeByItemLink = function(caller, link) return nil end,
  GetVendorPriceByItemID = function(caller, id) if id == 2592 then return 0.8 end end,
} } }
AuctionatorSaleItemMixin = { SetQuantity = function(self) self.Quantity:SetNumber(self:GetPostLimit()) end,
  GetPostLimit = function(self) return self.itemInfo.count end }
AuctionatorGroupsViewItemMixin = { SetItemInfo = function(self, info) self.itemInfo = info end }
BagBoardNotes = type(BagBoardNotes) == "table" and BagBoardNotes or {}
BagBoardNotes.priceIDs = BagBoardNotes.priceIDs or { 2589, 2592, 4306, 2996 }
BagBoardNotes.recipeItems = BagBoardNotes.recipeItems or { 13947, 13948, 13949 }
C_Map = C_Map or {}
C_Map.GetAreaInfo = function(id) return ({ [14] = "Durotar" })[id] end
'''

_seeds = [0]


def toc(addon_dir):
    """The manifest: (its fields, the files it loads in order)."""
    fields, files = {}, []
    with open(os.path.join(addon_dir, "BagBoard.toc"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("## ") and ":" in line:
                key, _, value = line[3:].partition(":")
                fields[key.strip()] = value.strip()
            elif line and not line.startswith("#"):
                files.append(line)
    return fields, files


class Game:
    """One game client with one character. addon_dir: where the client loads the addon from (the toc's files that
    exist; Notes.lua and Build.lua are written there by the helper's install). saved_path: the account's
    SavedVariables/BagBoard.lua, read at login and written at reload and logout (None: neither). log_path:
    Logs/General.log (None: the client has no C_Log). notes: Lua run instead of a missing Notes.lua.
    echo: print the chat to stdout. now: the clock's start, the computer's time by default."""

    def __init__(self, addon_dir=ADDON_SOURCE, saved_path=None, log_path=None, name="Olpheer", realm="Heathbloke",
                 notes=None, echo=False, now=None):
        self.addon_dir, self.saved_path, self.log_path = addon_dir, saved_path, log_path
        self.name, self.realm, self.notes, self.echo = name, realm, notes, echo
        self._now = time.time() if now is None else now
        self._boot = self._now - 1000
        _seeds[0] += 1
        self._seed = _seeds[0]
        self.lua = None
        self.chat = []          # every chat line of every session of this client

    # --- the clock ---
    @property
    def now(self):
        return self.lua.globals().NOW if self.lua else self._now

    @now.setter
    def now(self, value):
        self._now = value
        if self.lua:
            self.lua.globals().NOW = value

    # --- sessions ---
    def start(self):
        """The game starts: the client empties General.log, then logs the character in."""
        if self.log_path:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            open(self.log_path, "wb").close()
        self.login()

    def login(self):
        """Loads the addon and the saved file into a new UI and logs in (ADDON_LOADED, PLAYER_LOGIN)."""
        if self.lua:
            self._end()
        lua = lua51.LuaRuntime(unpack_returned_tuples=True)
        lua.execute(CLIENT)
        lua.execute(WORLD)
        lua.execute(MAIL_AND_CRAFT)
        g = lua.globals()
        g.NOW, g.BOOT, g.ECHO = self._now, self._boot, self.echo
        g.CHAR.name, g.CHAR.realm = self.name, self.realm
        lua.execute("math.randomseed(%d)" % (self._seed * 7919 + int(self._now)))
        fields, files = toc(self.addon_dir)
        for key, value in fields.items():
            g.META[key] = value
        if self.log_path:
            g.useLog(self.log_path, lambda when: log_line("", when))
        namespace = lua.table()
        if "Notes.lua" in files:
            files.remove("Notes.lua")
            path = os.path.join(self.addon_dir, "Notes.lua")
            if os.path.exists(path):
                self._load(lua, path, namespace)
            elif self.notes:
                lua.execute(self.notes)
        lua.execute(OTHER_ADDONS)
        for name in files:
            path = os.path.join(self.addon_dir, name)
            if os.path.exists(path):
                self._load(lua, path, namespace)
        if self.saved_path and os.path.exists(self.saved_path):
            with open(self.saved_path, "rb") as f:
                lua.execute(f.read())
        self.lua = lua
        self.fire("ADDON_LOADED", "BagBoard")
        self.fire("PLAYER_LOGIN")
        self.fire("PLAYER_ENTERING_WORLD", True, False)

    @staticmethod
    def _load(lua, path, namespace):
        with open(path, "rb") as f:
            source = f.read()
        load = lua.eval("function(src, name, ns) return assert(loadstring(src, name))('BagBoard', ns) end")
        load(source, os.path.basename(path), namespace)

    def reload(self):
        """/reload: PLAYER_LOGOUT, the client writes the saved file, the UI loads again."""
        self.logout()
        self.login()

    def logout(self):
        """Logout or quitting: PLAYER_LOGOUT, then the client writes the saved file. Pending timers never run."""
        self.fire("PLAYER_LOGOUT")
        self.write_saved()
        self._end()

    def crash(self):
        """A force-quit: nothing more is written."""
        self._end()

    def _end(self):
        self._now = self.lua.globals().NOW
        self.chat.extend(self.chat_lines())
        self.lua = None

    def write_saved(self):
        """The client writes SavedVariables/BagBoard.lua (as at /reload and logout); the file's time always moves on."""
        if not self.saved_path or self.eval("BagBoardDB") is None:
            return
        os.makedirs(os.path.dirname(self.saved_path), exist_ok=True)
        before = os.path.getmtime(self.saved_path) if os.path.exists(self.saved_path) else 0
        self.lua.globals().writeSaved(self.saved_path)
        after = os.path.getmtime(self.saved_path)
        if after <= before:
            os.utime(self.saved_path, (before + 0.01, before + 0.01))

    # --- playing ---
    def _live(self):
        if not self.lua:
            raise RuntimeError("the game is not running: start() or login() first")
        return self.lua

    def fire(self, event, *args):
        self._live().globals().fire(event, *args)

    def slash(self, text):
        """/bb <text>"""
        self._live().globals().SlashCmdList["BAGBOARD"](text)

    def go(self, event="ZONE_CHANGED_NEW_AREA", **place):
        """The character moves: sets fields of PLACE (zone, subzone, map, x, y from 0 to 1, instance (its type or
        False), taxi, secret), then fires event (None: no event)."""
        world = self._live().globals().PLACE
        for key, value in place.items():
            world[key] = value
        if event:
            self.fire(event)

    # --- crafting and mail (MAIL_AND_CRAFT) ---
    def craft(self, recipe, count=1):
        """The profession window's Create button: count casts of recipe (RECIPES), one every CRAFTING.castTime
        seconds of advance(); CRAFTING.order and .made say how the client reports each."""
        self._live().globals().C_TradeSkillUI.CraftRecipe(recipe, count)

    def mail_arrives(self, sender, subject="", money=0, items=(), cod=0, invoice=None):
        """A mail lands on top of the inbox: items a list of (itemID, count) in attachment slots 1, 2, ...;
        invoice a dict as GetInboxInvoiceInfo gives it (invoiceType, itemName, playerName, bid, buyout, deposit,
        consignment, count), for auction house mail."""
        lua = self._live()
        mail = lua.table(sender=sender, subject=subject, money=money, cod=cod,
                         items=lua.table(*[lua.table(i, n) for i, n in items]))
        if invoice:
            mail.invoice = lua.table(**invoice)
        lua.globals().table.insert(lua.globals().INBOX, 1, mail)
        if lua.globals().MAILBOX_OPEN:
            self.fire("MAIL_INBOX_UPDATE")

    def open_mailbox(self):
        self._live().globals().openMailbox()

    def close_mailbox(self):
        """Walking away from the mailbox: on Forever only the interaction frame's hide event, no MAIL_CLOSED."""
        self._live().globals().closeMailbox()

    def send_mail(self, to, slots=(), money=0, cod=0, subject=""):
        """Writes a mail with the stacks of the given (bag, slot)s attached and sends it (the Send button)."""
        g = self._live().globals()
        for bag, slot in slots:
            g.attachMail(bag, slot)
        g.SetSendMailMoney(money)
        g.SetSendMailCOD(cod)
        g.SendMail(to, subject, "")

    def loot_window(self, slots, fishing=False, from_item=False, autoloot=True):
        """The player's own loot window opens, is looted and closes (LOOT_READY, with autoloot every slot taken at
        once, LOOT_OPENED, LOOT_SLOT_CLEARED, LOOT_CLOSED). slots: {"item": id, "n": count} or {"money": copper}
        or {"currency": id, "n": count}, each with "from": the source GUIDs (the count each gave is n; "secret" for a
        secret one)."""
        def lua_string(text):
            return '"%s"' % str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        rows = []
        for slot in slots:
            sources = ", ".join("%s, %d" % ("SECRET" if g == "secret" else lua_string(g), slot.get("n", 1))
                                for g in slot.get("from", []))
            if "money" in slot:
                copper = slot["money"]
                coins = [(copper // 10000, "Gold"), (copper // 100 % 100, "Silber"), (copper % 100, "Kupfer")]
                text = "\n".join("%d %s" % (n, unit) for n, unit in coins if n)
                rows.append("{ kind = 2, text = %s, sources = { %s } }" % (lua_string(text), sources))
            elif "currency" in slot:
                rows.append("{ kind = 3, id = %d, n = %d, sources = { %s } }" % (slot["currency"], slot["n"], sources))
            else:
                rows.append("{ kind = 1, id = %d, n = %d, sources = { %s } }" % (slot["item"], slot["n"], sources))
        self.run("openLoot({ fishing = %s, slots = { %s } }, %s, %s)" % (
            "true" if fishing else "false", ", ".join(rows), "true" if autoloot else "false",
            "true" if from_item else "false"))

    def cast(self, target, spell):
        """The player starts casting spell at target (a name; UNIT_SPELLCAST_SENT), as when gathering or opening."""
        self.fire("UNIT_SPELLCAST_SENT", "player", target, "Cast-3-5208-1-1-%d-0000C1D2E3" % spell, spell)

    def kill(self, target, by=None):
        """A unit dies to a party member (PARTY_KILL attacker, target), by default to the player. target and by:
        GUIDs, or the string "secret" for a secret value."""
        g = self._live().globals()
        value = lambda v: g.SECRET if v == "secret" else v
        self.fire("PARTY_KILL", value(by or g.UNIT_GUIDS.player), value(target))
        self.fire("UNIT_DIED", value(target))

    def chat_message(self, event, *args):
        """A chat message (CHAT_MSG_LOOT and the like, with the text, the player's name, ..., the GUID)."""
        self.fire(event, *args)

    def advance(self, seconds):
        """The clock moves on by seconds; every timer that comes due meanwhile runs, in order."""
        self._live().globals().advance(seconds)

    def run_timers(self, rounds=1):
        self._live().globals().runTimers(rounds)

    def run(self, code, *args):
        """Runs Lua in the UI, for changing the mocked world (BAGS, ITEMS, ...) or the addon's globals."""
        return self._live().execute(code, *args)

    def eval(self, expression):
        return self._live().eval(expression)

    def dump(self):
        """BagBoardDB as the client would write it."""
        return self.eval('dump("BagBoardDB")')

    def chat_lines(self):
        """The chat of the running session."""
        return list(self.lua.globals().CHAT.values()) if self.lua else []
