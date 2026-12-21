"""Runs BagBoard.lua in Lua 5.1 against a mocked WoW API and writes a SavedVariables-style file."""
import sys
from lupa import lua51

addon_path, out_path = sys.argv[1], sys.argv[2]
lua = lua51.LuaRuntime(unpack_returned_tuples=True)

MOCK = r'''
timers = {}
HOOKS = {}
TooltipDataProcessor = { AddTooltipPostCall = function(t, fn) HOOKS[#HOOKS+1] = fn end }
ItemRefTooltip = {}
C_Timer = { After = function(d, fn) timers[#timers+1] = fn end }
function runTimers(rounds) for _ = 1, rounds do local t = timers; timers = {}; for _, fn in ipairs(t) do fn() end end end
bit = { band = function(a, b) local r, p = 0, 1 while a > 0 and b > 0 do if a % 2 == 1 and b % 2 == 1 then r = r + p end a = math.floor(a/2); b = math.floor(b/2); p = p * 2 end return r end }
time = os.time
local frames = {}
UIParent = {}
GameTooltip = setmetatable({}, { __index = function() return function() end end })
function CreateFrame(kind, name)
  local f = { events = {}, scripts = {} }
  local known = { TRAIT_CONFIG_UPDATED=1, PLAYER_TALENT_UPDATE=1, ACTIVE_TALENT_GROUP_CHANGED=1, ADDON_LOADED=1, PLAYER_LOGIN=1, PLAYER_LOGOUT=1, BAG_UPDATE_DELAYED=1, BANKFRAME_OPENED=1, BANKFRAME_CLOSED=1,
    MERCHANT_SHOW=1, MERCHANT_UPDATE=1, MERCHANT_CLOSED=1, QUEST_PROGRESS=1, QUEST_COMPLETE=1,
    QUEST_LOG_UPDATE=1, TRADE_SKILL_SHOW=1, TRADE_SKILL_LIST_UPDATE=1, GET_ITEM_INFO_RECEIVED=1, PLAYER_MONEY=1, PLAYER_LEVEL_UP=1 }
  function f:RegisterEvent(e) if not known[e] then error("Attempt to register unknown event " .. e) end self.events[e] = true end
  function f:SetScript(n, fn) self.scripts[n] = fn end
  setmetatable(f, { __index = function() return function() end end })
  frames[#frames+1] = f
  return f
end
function fire(event, ...) for _, f in ipairs(frames) do if f.events[event] and f.scripts.OnEvent then f.scripts.OnEvent(f, event, ...) end end end
function print(...) io.write("[chat] ", table.concat({...}, " "), "\n") end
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
function UnitName() return "Olpheer" end
function GetRealmName() return "Heathbloke" end
function UnitClass() return "Schamane", "SHAMAN", 7 end
function UnitRace() return "Tauren", "Tauren", 6 end
function UnitFactionGroup() return "Horde" end
function UnitLevel() return 26 end
function GetLocale() return "deDE" end
function GetMoney() return 184523 end
function InCombatLockdown() return false end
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
lua.execute(MOCK)
import os
notes_path = os.path.join(os.path.dirname(os.path.abspath(addon_path)), "Notes.lua")
if os.path.exists(notes_path):
    lua.execute(open(notes_path, encoding="utf-8").read())
else:
    lua.execute('BagBoardNotes = { [4306] = { d = "keep", r = "example remark" }, [4865] = { d = "vendor" }, [929] = { r = "remark only" } }')
# Auctionator's public functions: a price for even item IDs, none for odd ones. The price list comes from Notes.lua.
lua.execute('''
Auctionator = { API = { v1 = {
  GetAuctionPriceByItemID = function(caller, id) if id % 2 == 0 then return id * 10 end end,
  GetAuctionAgeByItemID = function(caller, id) if id % 2 == 0 then return 3 end end,
  GetAuctionPriceByItemLink = function(caller, link) return nil end,
  GetAuctionAgeByItemLink = function(caller, link) return nil end,
  GetVendorPriceByItemID = function(caller, id) if id == 2592 then return 0.8 end end,
} } }
-- Auctionator's selling tab (not public): the sale form sets a quantity, the bag list shows items.
AuctionatorSaleItemMixin = { SetQuantity = function(self) self.Quantity:SetNumber(self:GetPostLimit()) end,
  GetPostLimit = function(self) return self.itemInfo.count end }
AuctionatorGroupsViewItemMixin = { SetItemInfo = function(self, info) self.itemInfo = info end }
BagBoardNotes = type(BagBoardNotes) == "table" and BagBoardNotes or {}
BagBoardNotes.priceIDs = BagBoardNotes.priceIDs or { 2589, 2592, 4306, 2996 }
BagBoardNotes.recipeItems = BagBoardNotes.recipeItems or { 13947, 13948, 13949 }
C_Map = C_Map or {}
C_Map.GetAreaInfo = function(id) return ({ [14] = "Durotar" })[id] end
''')
src = open(addon_path, encoding="utf-8").read()
lua.execute("local chunk = assert(loadstring(..., 'BagBoard.lua')); chunk('BagBoard', {})", src)
lua.execute('''
fire("ADDON_LOADED", "BagBoard")
fire("PLAYER_LOGIN")
runTimers(10)
do
  local key, P = next(BagBoardDB.prices or {})
  local ok = type(P) == "table" and next(BagBoardDB.prices, key) == nil and P.p[2592] == 25920 and P.p[4306] == 43060
    and P.p[2589] == nil and P.age[2592] == 3 and P.n == 3 and P.v[2592] == 0.8 and P.v[4306] == nil and BagBoardDB.chars[BagBoardDB.lastChar].prices == nil
  print("auction prices of the price list: " .. (ok and "ok" or "FAILED"))
  if not ok then error("auction prices") end
  local S = BagBoardDB.recipeSources
  ok = type(S) == "table" and S.n == 2 and S.items[13947].v[1] == 248201 and #S.items[13947].v == 1 and S.items[13948].d == 4
    and S.items[13948].dn == nil and S.items[13948].q[1] == 7652 and S.quests[7652] == "Spende: Seidenstoff" and S.items[13949] == nil
    and S.npcs[248201].name == "Pawani" and S.npcs[248201].zone == "Durotar" and S.npcs[248201].side == "H"
  print("recipe sources from Questie: " .. (ok and "ok" or "FAILED"))
  if not ok then error("recipe sources") end
end
fire("BANKFRAME_OPENED"); runTimers(3)
fire("BANKFRAME_CLOSED")
fire("TRADE_SKILL_SHOW"); runTimers(3)
fire("BAG_UPDATE_DELAYED"); runTimers(5)
SlashCmdList["BAGBOARD"]("")
do  -- /bb probe: marker lines and long lines through C_Log, then padding, then a marker at logout
  local logged = {}
  C_Log = { LogMessage = function(text) logged[#logged+1] = text end }
  SlashCmdList["BAGBOARD"]("probe")
  local first = #logged
  runTimers(1)
  fire("PLAYER_LOGOUT")
  local function body(line, kind) return line:match("^BagBoard PROBE %d+%-%d+ " .. kind .. " t=%d+ (.*)$") end
  local b800, b2000 = body(logged[2], "long800"), body(logged[3], "long2000")
  local ok = first == 3 and logged[1]:match("^BagBoard PROBE %d+%-%d+ nopad t=%d+$")
    and b800 and #b800 == 800 and b800:sub(-4) == "#END" and b800:find("Größe", 1, true) and b800:find("|cff", 1, true)
    and b2000 and #b2000 == 2000 and b2000:sub(-4) == "#END"
    and logged[4]:match("^BagBoard PROBE %d+%-%d+ padded t=%d+$") and #logged[5] == 4000 and #logged[29] == 4000
    and #logged == 55 and logged[30]:match("^BagBoard PROBE %d+%-%d+ logout t=%d+$") and #logged[55] == 4000
  print("probe through C_Log: " .. (ok and "ok" or "FAILED"))
  if not ok then for i = 1, 4 do print(i, logged[i] and logged[i]:sub(1, 160)) end; error("probe") end
  C_Log = nil
end
local lines = {}
local tip = GameTooltip
rawset(tip, "AddLine", function(self, text, r, g, b, wrap) lines[#lines+1] = text end)
for _, id in ipairs({ 4306, 4865, 929 }) do HOOKS[1](tip, { id = id }) end
HOOKS[1]({}, { id = 4306 })   -- some other tooltip: must be ignored
print("tooltip lines: " .. table.concat(lines, " || "))
-- Sell guard. Item 4306 is marked Keep for this test, 2589 is not marked.
BagBoardNotes = type(BagBoardNotes) == "table" and BagBoardNotes or {}
BagBoardNotes.chars = BagBoardNotes.chars or {}
local key = "Olpheer - Heathbloke"
BagBoardNotes.chars[key] = BagBoardNotes.chars[key] or {}
BagBoardNotes.chars[key][4306] = { d = "keep" }
BagBoardNotes.chars[key][2589] = nil
local function expect(what, ok) print("sell guard, " .. what .. ": " .. (ok and "ok" or "FAILED")); if not ok then error("sell guard: " .. what) end end
expect("rule set and region scanned", BagBoardDB.chars[key].ruleset == "pvp" and BagBoardDB.chars[key].region == "eu")
BUYBACK[1] = { id = 4306, count = 3 }       -- sold at an earlier merchant: must be left alone
fire("MERCHANT_SHOW")
expect("old buyback entry untouched", #BUYBACK == 1 and #POPUPS == 0)
sell(2589, 5)
expect("unmarked item stays sold", #BUYBACK == 2 and #POPUPS == 0)
sell(4306, 2)
expect("kept item bought back and asked", #BUYBACK == 2 and #POPUPS == 1)
answer(false)
sell(4306, 2)
expect("asked again after Keep it", #BUYBACK == 2 and #POPUPS == 1)
answer(true)
sell(4306, 2)
expect("sale goes through after Allow", #BUYBACK == 3 and #POPUPS == 0)
for i = 1, 9 do sell(2589, i) end           -- fills the list to 12
sell(2589, 9)                               -- full list: the oldest drops off
expect("full list, unmarked", #BUYBACK == 12 and #POPUPS == 0)
fire("MERCHANT_CLOSED"); fire("MERCHANT_SHOW")
sell(4306, 1)
expect("full list, kept item asked again at the next merchant", #BUYBACK == 11 and #POPUPS == 1)
answer(false)
SlashCmdList["BAGBOARD"]("guard")
sell(4306, 1)
expect("guard off: sale goes through", #BUYBACK == 12 and #POPUPS == 0)
SlashCmdList["BAGBOARD"]("guard")
fire("MERCHANT_CLOSED")
-- Selling from a bag slot, as the addon does after "Sell it". The stack leaves the bag; a buyback does not put it back in this mock.
C_Container.UseContainerItem = function(bag, slot) local s = BAGS[bag][slot]; USED = bag .. "/" .. slot; BAGS[bag][slot] = false; sell(s[1], s[2]) end
CURSOR = nil
C_Container.SplitContainerItem = function(bag, slot, n) local s = BAGS[bag][slot]; s[2] = s[2] - n; CURSOR = { s[1], n, bag, slot } end
function CursorHasItem() return CURSOR ~= nil end
function SellCursorItem() local c = CURSOR; CURSOR = nil; sell(c[1], c[2]) end
function ClearCursor() if CURSOR then local s = BAGS[CURSOR[3]][CURSOR[4]]; s[2] = s[2] + CURSOR[2]; CURSOR = nil end end
-- "Sell it" sells the bought-back stack again by itself; "Sell and unmark" also removes the decision.
fire("MERCHANT_SHOW"); local n = #BUYBACK
sell(4306, 3)
expect("stack of 3 bought back and asked", #BUYBACK == n - 1 and #POPUPS == 1)
USED = nil; answer(true)
expect("Sell it sells the stack of 3 again", USED == "1/3" and #BUYBACK == n and #POPUPS == 0)
fire("MERCHANT_CLOSED"); fire("MERCHANT_SHOW"); n = #BUYBACK
sell(4306, 20)
expect("asked again at the next merchant", #POPUPS == 1)
USED = nil; answer("alt")
expect("Sell and unmark sells and clears the decision", USED == "1/2" and #POPUPS == 0 and BagBoardDB.edits[key][4306].d == "")
fire("MERCHANT_CLOSED"); fire("MERCHANT_SHOW"); n = #BUYBACK
sell(4306, 1)
expect("unmarked item sells without a question", BUYBACK[#BUYBACK].id == 4306 and BUYBACK[#BUYBACK].count == 1 and #POPUPS == 0)
fire("MERCHANT_CLOSED")
BagBoardDB.edits[key][4306] = nil
-- Twink and Auction are guarded too.
BagBoardNotes.chars[key][2589] = { d = "auction" }
fire("MERCHANT_SHOW")
local before = #BUYBACK
sell(2589, 1)
expect("auction item bought back and asked", #BUYBACK == before - 1 and #POPUPS == 1)     -- the list was full: one dropped off, one bought back
answer(false)
fire("MERCHANT_CLOSED")
-- Decisions changed in game: by command with a link, by command for the item under the mouse, by Alt+click menu.
local link = "|cffffffff|Hitem:2589::::|h[Leinenstoff]|h|r"
SlashCmdList["BAGBOARD"]("toss " .. link)
local edits = BagBoardDB.edits[key]
expect("/bb toss [link] stored", edits[2589] and edits[2589].d == "toss" and type(edits[2589].at) == "number")
-- /bb sell picks the place: the auction house when it pays clearly more (mock: a price for even IDs), else a merchant.
SlashCmdList["BAGBOARD"]("sell |cffffffff|Hitem:4306::::|h[Seidenstoff]|h|r")
expect("/bb sell with an auction price: auction", edits[4306] and edits[4306].d == "auction")
SlashCmdList["BAGBOARD"]("sell |cffffffff|Hitem:2449::::|h[Erdwurzel]|h|r")
expect("/bb sell without an auction price: toss", edits[2449] and edits[2449].d == "toss")
edits[4306], edits[2449] = nil, nil
-- Items marked Toss are sold when a merchant opens; /bb autosell switches that off.
USED = nil; fire("MERCHANT_SHOW")
expect("item changed to Toss in game is sold when the merchant opens", USED == "1/6" and BAGS[1][6] == false and BUYBACK[#BUYBACK].id == 2589 and BUYBACK[#BUYBACK].count == 20 and #POPUPS == 0)
fire("MERCHANT_CLOSED")
BAGS[1][6] = {2589, 20}
SlashCmdList["BAGBOARD"]("autosell")
USED = nil; fire("MERCHANT_SHOW")
expect("autosell off: nothing is sold by itself", USED == nil and BAGS[1][6] ~= false)
sell(2589, 1)
expect("item marked Toss sells by hand without a question", BUYBACK[#BUYBACK].id == 2589 and BUYBACK[#BUYBACK].count == 1 and #POPUPS == 0)
fire("MERCHANT_CLOSED")
SlashCmdList["BAGBOARD"]("autosell")
-- More stacks than one step sells, and one without a sell price, which stays.
local keepBags = BAGS[0]
BAGS[0] = {}
for i = 1, 8 do BAGS[0][i] = {2589, i} end
BAGS[0][9] = {5075, 7}
BagBoardNotes.chars[key][5075] = { d = "toss" }
BAGS[1][6] = false
fire("MERCHANT_SHOW")
local left = 0
for i = 1, 8 do if BAGS[0][i] then left = left + 1 end end
expect("first step sells six stacks", left == 2)
runTimers(1)
left = 0
for i = 1, 8 do if BAGS[0][i] then left = left + 1 end end
expect("second step sells the rest, the one without a price stays", left == 0 and BAGS[0][9] ~= false)
fire("MERCHANT_CLOSED")
BagBoardNotes.chars[key][5075] = nil
BAGS[0] = keepBags; BAGS[1][6] = {2589, 20}
-- Keep 6 of 26 (stacks of 20 and 6), the rest Toss: the stack of 20 is sold, the sell guard lets it go.
function GetItemCount(id, withBank)        -- bag 5 is the bank here
  local n = 0
  for b, bag in pairs(BAGS) do
    if withBank or b ~= 5 then for _, s in ipairs(bag) do if s and s[1] == id then n = n + s[2] end end end
  end
  return n
end
BagBoardNotes.chars[key][2453] = { d = "keep", k = 6, s = "toss" }
POPUPS = {}
fire("MERCHANT_SHOW"); runTimers(2)
expect("beyond the amount to keep: one stack sold, no question", GetItemCount(2453, true) == 6 and #POPUPS == 0)
fire("MERCHANT_CLOSED")
BAGS[1][7] = {2453, 20}; BAGS[1][8] = false
BagBoardNotes.chars[key][2453] = { d = "keep", k = 5, s = "toss" }
fire("MERCHANT_SHOW"); runTimers(2)
expect("exactly the rest is sold, part of a stack too", GetItemCount(2453, true) == 5 and #POPUPS == 0 and CURSOR == nil)
for _, bag in pairs(BAGS) do for i, st in ipairs(bag) do if st and st[1] == 2453 then bag[i] = false end end end
BAGS[1][7], BAGS[1][8] = {2453, 20}, {2453, 6}
BagBoardNotes.chars[key][2453] = { d = "keep", k = 6, s = "toss" }
-- Auctionator: the badge and the quantity, for an item with 26 carried (bags) and 6 to keep, the rest to auction.
BagBoardNotes.chars[key][2453].s = "auction"
local sale = { Quantity = { SetNumber = function(self, n) self.n = n end }, itemInfo = { itemKey = { itemID = 2453 }, count = GetItemCount(2453) } }
setmetatable(sale, { __index = AuctionatorSaleItemMixin })
sale:SetQuantity()
expect("Auctionator posts what is beyond the amount", sale.Quantity.n == GetItemCount(2453, true) - 6)
BagBoardNotes.chars[key][2453].s = "toss"
sale:SetQuantity()
expect("Auctionator keeps its own quantity where nothing goes to auction", sale.Quantity.n == sale.itemInfo.count)
local function widget() return setmetatable({}, { __index = function() return function() end end }) end
local texture = nil
local button = { CreateTexture = function() texture = widget(); texture.SetTexture = function(self, t) self.t = t end; return texture end,
  CreateFontString = function() local f = widget(); f.SetText = function(self, t) self.text = t end; return f end }
setmetatable(button, { __index = AuctionatorGroupsViewItemMixin })
BagBoardNotes.chars[key][2453].s = "auction"
button:SetItemInfo({ itemKey = { itemID = 2453 }, itemCount = GetItemCount(2453) })
expect("the badge: a coin and how many", texture and texture.t:find("GoldIcon") and button.bagboardCount.text == tostring(GetItemCount(2453, true) - 6))
BagBoardNotes.chars[key][2453] = { d = "forever" }
button:SetItemInfo({ itemKey = { itemID = 2453 }, itemCount = GetItemCount(2453) })
expect("the badge: a cross for what is kept", texture.t:find("Pass"))
BagBoardNotes.chars[key][2453] = { d = "keep", k = 6, s = "toss" }
for _, bag in pairs(BAGS) do for i, st in ipairs(bag) do if st and st[1] == 2453 then bag[i] = false end end end
BAGS[1][7] = {2453, 6}         -- as the tests below expect
BagBoardNotes.chars[key][2453].k = 2
lines = {}
HOOKS[1](tip, { id = 2453 })
expect("the tooltip names the amount and what to sell", lines[1] == "BagBoard" and lines[2] == "Sell 4 at Merchant" and lines[3] == "Keep 2")
BagBoardNotes.chars[key][3356] = { d = "keep", k = 10, s = "auction" }
lines = {}
HOOKS[1](tip, { id = 3356 })
expect("the tooltip counts the bank too", lines[1] == "BagBoard" and lines[2] == "Sell 30 as Auction" and lines[3] == "Keep 10")
BagBoardNotes.chars[key][3356] = nil
fire("MERCHANT_CLOSED")
BagBoardNotes.chars[key][2453] = nil
TooltipUtil = { GetDisplayedItem = function() return "Item 4306", "|cffffffff|Hitem:4306::::|h[Item 4306]|h|r" end }
SlashCmdList["BAGBOARD"]("clear")
expect("/bb clear for the item under the mouse", edits[4306] and edits[4306].d == "")
lines = {}
HOOKS[1](tip, { id = 4306 }); HOOKS[1](tip, { id = 2589 })
print("tooltip lines after changes: " .. table.concat(lines, " || "))
expect("tooltips follow the changes", #lines == 2 and lines[1] == "BagBoard" and lines[2] == "Merchant")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "toss" }      -- no merchant buys it
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("an item nobody buys reads Destroy", lines[2] == "Destroy")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "craft", c = "Schattenöl" }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("a Craft item names its product", lines[2] == "Craft Schattenöl")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "twink", t = "Olpheer", k = 3, s = "toss" }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("a Twink names amount and receiver, the rest nobody buys reads Destroy", lines[1] == "BagBoard" and lines[2] == "Destroy 4" and lines[3] == "Send 3 to Olpheer")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "keep", k = 7, s = "toss" }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("an amount covering everything is not shown", #lines == 2 and lines[2] == "Keep")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "keep", k = 5 }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("a rest without a price says so", lines[2] == "Sell 2, unknown price" and lines[3] == "Keep 5")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "keep", n = "Skill Kochkunst", f = { craft = "Tüpfelgelbschwanz", learned = true,
  eat = { { "Olpheer", 0, true }, { "Mortelle", 10, false } } } }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("the food plan: cook, keep to consume, send", table.concat(lines, "|") ==
  "BagBoard|Craft Tüpfelgelbschwanz|Keep to Consume|Send to Mortelle (in 10 lvl)|Skill Kochkunst")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "twink", t = "Mortelle", f = { eat = { { "Mortelle", 0, false } } } }
HOOKS[1](tip, { id = 5075 })
BagBoardNotes.chars[key][5075] = nil
expect("a dish for another character", table.concat(lines, "|") == "BagBoard|Send to Mortelle")
lines = {}
BagBoardNotes.chars[key][5075] = { d = "craft", c = "Tüpfelgelbschwanz", f = { craft = "Tüpfelgelbschwanz", learned = true, dish = 4593,
  eat = { { "Mortelle", 10, false } } } }
HOOKS[1](tip, { id = 4593 })
BagBoardNotes.chars[key][5075] = nil
expect("a dish cooked since the last reload shows who eats it", table.concat(lines, "|") == "BagBoard|Send to Mortelle (in 10 lvl)")
MENU = nil
MenuUtil = { CreateContextMenu = function(owner, build)
  MENU = {}
  build(owner, { CreateTitle = function(self, text) end,
    CreateRadio = function(self, text, isSelected, setSelected, data) MENU[#MENU+1] = { text = text, on = isSelected(data), pick = function() setSelected(data) end } end })
end }
function IsAltKeyDown() return true end
MODCLICK(link)
expect("Alt+click opens the menu with Sell selected for Toss", MENU and #MENU == 5 and MENU[3].text:find("^Sell") and MENU[3].on and not MENU[1].on)
MENU[4].pick()
expect("menu sets Twink", edits[2589].d == "twink")
function IsAltKeyDown() return false end
MENU = nil; MODCLICK(link)
expect("no menu without Alt", MENU == nil)
SlashCmdList["BAGBOARD"]("")
-- The helper took them over: at the next login they are dropped.
BagBoardNotes.applied = { [key] = time() }
fire("PLAYER_LOGIN")
expect("taken-over changes dropped at login", next(BagBoardDB.edits[key]) == nil)
-- A writ's customer is noted at the hand-in, other quests are not.
local realUnitName = UnitName
function UnitName(unit) if unit == "npc" then return "Ziz Fizziks" end return realUnitName(unit) end
function GetZoneText() return "Steinkrallengebirge" end
function GetSubZoneText() return "Windschnittfelsen" end
C_Map = C_Map or {}
C_Map.GetBestMapForUnit = function() return 1442 end
C_Map.GetPlayerMapPosition = function() return { GetXY = function() return 0.5873, 0.6249 end } end
function GetQuestID() return 94209 end
function GetTitleText() return "Handwerksverfügung: Elixier der geringen Beweglichkeit" end
fire("QUEST_COMPLETE")
local wc = BagBoardDB.writCustomers and BagBoardDB.writCustomers[94209]
expect("writ customer noted", wc and wc.npc == "Ziz Fizziks" and wc.zone == "Steinkrallengebirge" and wc.x == 58.7 and wc.y == 62.5 and wc.map == 1442)
function GetQuestID() return 123 end
function GetTitleText() return "Die Tore Ahn'Qirajs" end
fire("QUEST_PROGRESS")
expect("other quests not noted", BagBoardDB.writCustomers[123] == nil)
-- A merchant's stock: a recipe for 30 Merchant's Favor with a reputation requirement, a reagent for gold.
ITEM_REQ_REPUTATION = "Benötigt %s - %s"
function UnitGUID(unit) if unit == "npc" then return "Creature-0-5250-1-17-248201-0000ABCDEF" end end
function UnitName(unit) if unit == "npc" then return "Pawani" end return realUnitName(unit) end
function GetRealZoneText() return "Durotar" end
local STOCK = { { 13947, 0, 1, { { 3402, 30, "Händlergunst" } } }, { 3371, 20, 5, nil } }
function GetMerchantNumItems() return #STOCK end
function GetMerchantItemID(i) return STOCK[i] and STOCK[i][1] end
C_MerchantFrame = { GetItemInfo = function(i) return { price = STOCK[i][2], stackCount = STOCK[i][3] } end }
function GetMerchantItemCostInfo(i) return STOCK[i][4] and #STOCK[i][4] or 0 end
function GetMerchantItemCostItem(i, k) local c = STOCK[i][4][k]; return 1, c[2], "|cffffffff|Hcurrency:" .. c[1] .. ":0|h[" .. c[3] .. "]|h|r", c[3] end
C_Item.GetItemInfoInstant = function(id) return id, "", "", "", 1, id == 13947 and 9 or 7, 0 end
C_TooltipInfo = C_TooltipInfo or {}
C_TooltipInfo.GetMerchantItem = function(i) return { lines = { { leftText = "Muster: Etwas" }, { leftText = "Benötigt Versorgung und Logistik Durotar - Wohlwollend" } } } end
fire("MERCHANT_SHOW"); runTimers(3)
local M = BagBoardDB.merchants and BagBoardDB.merchants[248201]
expect("merchant stock recorded", M and M.name == "Pawani" and M.zone == "Durotar" and M.items[13947].p == 0
  and M.items[13947].c[1][1] == 3402 and M.items[13947].c[1][3] == 30 and M.items[13947].rep[1] == "Versorgung und Logistik Durotar"
  and M.items[13947].rep[2] == "Wohlwollend" and M.items[3371].p == 20 and M.items[3371].n == 5 and M.items[3371].rep == nil
  and BagBoardDB.currencies[3402] == "Händlergunst")
fire("MERCHANT_CLOSED")
UnitName = realUnitName
-- Talents as Forever 1.60 has them: the classic functions answer with one tab and no points, the talents are
-- nodes of one trait tree per spec group, the three classic trees side by side (columns 600 apart, 1800 between
-- trees) and named as groups of the tree. Spec 1 is 0/30/5 (active), spec 2 is 20/0/0.
function GetNumTalentTabs() return 1 end
function GetTalentTabInfo(tab) return 1, "Schamane", "", 0, 0 end
local NAMES = { "Elementar", "Verstärkung", "Wiederherstellung" }
local function ranksOf(spec, tree, col, row)
  if spec == 1 then
    return (tree == 1 and row <= 5 and col <= 2) and 2 or ((tree == 2 and row == 1 and col == 0) and 5 or 0)
  end
  return (tree == 0 and row <= 5 and col <= 1) and 2 or 0
end
local NODES, nodeIDs = {}, {}
for tree = 0, 2 do
  for col = 0, 3 do
    for row = 1, 7 do
      local id = 1000 + tree * 100 + col * 10 + row
      NODES[id] = { tree = tree, col = col, row = row }
      nodeIDs[#nodeIDs + 1] = id
    end
  end
end
local WITH_GROUPS = true
local function nodeInfo(config, id)
  local n = NODES[id]
  return { posX = 1000 + n.tree * 4200 + n.col * 600, posY = n.row * 600,
    ranksPurchased = ranksOf(config == 71 and 1 or 2, n.tree, n.col, n.row),
    groupIDs = WITH_GROUPS and { 500 + n.tree } or {} }
end
C_SpecializationInfo = {
  GetActiveSpecGroup = function() return 1 end,
  GetCombatConfigIDForSpecGroup = function(group) return ({ 71, 72 })[group] end,
}
C_Traits = {
  GetConfigInfo = function(id) return { treeIDs = { 9 } } end,
  GetTreeNodes = function(id) return nodeIDs end,
  GetNodeInfo = nodeInfo,
  GetGroupDisplayInfoByTreeID = function(tree)
    if not WITH_GROUPS then return {} end
    return { { groupID = 502, orderIndex = 3, displayName = NAMES[3] }, { groupID = 500, orderIndex = 1, displayName = NAMES[1] },
      { groupID = 501, orderIndex = 2, displayName = NAMES[2] } }
  end,
}
fire("TRAIT_CONFIG_UPDATED"); runTimers(3)
local T = BagBoardDB.chars[key].talents
local s1, s2 = T and T.specs[1], T and T.specs[2]
expect("both specs read from the trait tree, named", T and T.from == "traits" and T.active == 1
  and s1.points[1] == 0 and s1.points[2] == 30 and s1.points[3] == 5 and s1.names[2] == "Verstärkung"
  and s2.points[1] == 20 and s2.points[2] == 0 and T.points == s1.points)
-- Without named parts and spec groups: the bands of columns of the active config.
WITH_GROUPS, C_SpecializationInfo = false, nil
C_ClassTalents = { GetActiveConfigID = function() return 71 end }
BagBoardDB.chars[key].talents = nil
fire("TRAIT_CONFIG_UPDATED"); runTimers(3)
T = BagBoardDB.chars[key].talents
expect("talents from the columns without named parts", T and T.active == 1 and T.specs[2] == nil and T.names == nil
  and #T.points == 3 and T.points[1] == 0 and T.points[2] == 30 and T.points[3] == 5)
BagBoardDB.edits[key][2589] = { d = "toss", at = time() + 100 }     -- for the helper test: one change left in the saved file
fire("PLAYER_LOGOUT")
''')
open(out_path, "w", encoding="utf-8").write(lua.eval('dump("BagBoardDB")'))
print("wrote", out_path)
