-- BagBoard: collects what you carry and what it is used for, for the BagBoard page.
-- An addon cannot send data out of the game. Everything here lands in
-- WTF/Account/<ACCOUNT>/SavedVariables/BagBoard.lua when you /reload or log out.

local ADDON = ...

local MAX_QUESTS_PER_ITEM = 15
local INDEX_BATCH = 120          -- quests read per frame while the quest index builds

local frame = CreateFrame("Frame")
local DB, C                      -- saved table, this character's table
local charKey                    -- this character's key in DB.chars and in BagBoardNotes.chars

-- BagBoardNotes comes from Notes.lua: { chars = { [character] = { [itemID] = { d = decision, r = remark } } } }.
-- Decisions and remarks are per character. Returns this character's notes, or nil.
local function myNotes()
  local all = _G.BagBoardNotes
  local chars = type(all) == "table" and all.chars
  local mine = type(chars) == "table" and charKey and chars[charKey]
  return type(mine) == "table" and mine or nil
end
-- Decisions changed in game: BagBoardDB.edits[character][itemID] = { d = decision or "", at = time }. They count
-- at once in game. Each also goes out as an edit record of the stream (below), which the helper reads within
-- seconds; the saved file brings them as well at the next /reload or logout. The helper puts them into the notes
-- and names the newest one it took over in Notes.lua (applied); those are dropped at the next login.
local function myEdits(create)
  if not (DB and charKey) then return nil end
  if type(DB.edits) ~= "table" then
    if not create then return nil end
    DB.edits = {}
  end
  if type(DB.edits[charKey]) ~= "table" then
    if not create then return nil end
    DB.edits[charKey] = {}
  end
  return DB.edits[charKey]
end
-- The note of an item as it counts now: the one from the page, with a decision changed in game on top.
local function noteFor(itemID)
  local notes = myNotes()
  local note = notes and notes[itemID]
  if type(note) ~= "table" then note = nil end
  local edits = myEdits()
  local edit = edits and edits[itemID]
  if type(edit) ~= "table" then return note end
  local d = edit.d ~= "" and edit.d or nil
  local same = note and note.d == d      -- an amount belongs to the decision it came with
  return { d = d, r = note and note.r, n = note and note.n, t = d == "twink" and same and note.t or nil,
    k = same and note.k or nil, s = same and note.s or nil }
end
local bankOpen = false
local scanQueued = false
local questIndex = {}            -- itemID -> { {q = questID, need = n, role = "objective"|"source"}, ... }
local indexState = "none"        -- none | building | ready | missing
local playerRaceMask, playerClassMask

local function out(msg)
  print("|cff66ccffBagBoard|r: " .. tostring(msg))
end

-- Call a game function that may be missing or may fail on this client.
local function try(fn, ...)
  if type(fn) ~= "function" then return nil end
  local ok, a, b, c, d, e, f2, g, h, i, j, k, l, m, n, o, p, q = pcall(fn, ...)
  if ok then return a, b, c, d, e, f2, g, h, i, j, k, l, m, n, o, p, q end
  return nil
end

local function plain(v)
  -- Midnight-style "secret" values must not be stored or compared.
  if issecretvalue and issecretvalue(v) then return nil end
  return v
end

-- The client's clock (GetTime(): seconds, with fractions), 0 where it does not answer.
local function gameTime() return tonumber(plain(try(GetTime))) or 0 end

-- Runs fn after that many seconds, protected (an error goes to BagBoardDB.lastError, for /bb). False where the
-- client has no timer.
local function later(seconds, fn)
  if not (type(C_Timer) == "table" and type(C_Timer.After) == "function") then return false end
  return (pcall(C_Timer.After, seconds, function()
    local ok, err = pcall(fn)
    if not ok and DB then DB.lastError = tostring(err) end
  end))
end

-- A number above 0 (copper, a count, an ID), else nil.
local function positive(v) v = plain(v); return type(v) == "number" and v > 0 and v or nil end

-- The item ID of an item link (or of any text holding one), else nil.
local function linkID(link)
  link = plain(link)
  return type(link) == "string" and tonumber(link:match("item:(%d+)")) or nil
end

-- The game events the addon listens to. handlers[event] is the addon's own handler of an event (one each);
-- alsoOn(event, fn) adds a further one that runs after it, protected, in the order added. A part of the addon in a
-- function of its own (see "Modules" below) listens only through alsoOn, so that no part replaces another's handler,
-- whatever the order of the file. The frame registers every event of both at the end of the file.
local handlers, listeners = {}, {}
local function alsoOn(event, fn)
  listeners[event] = listeners[event] or {}
  table.insert(listeners[event], fn)
end

---------------------------------------------------------------------------
-- The stream: records written into the client's own log, <game>/Logs/General.log, through C_Log.LogMessage while
-- the game runs. The helper reads the file as it grows, so a change reaches it within seconds instead of at the
-- next /reload. The client writes its log only once about 100 KiB have piled up (measured Dec 2026), so every
-- batch of records is followed by padding that pushes it out. That trick comes from Witchcraft's LogCarrier
-- (github.com/Geraldlol/witchcraft, MIT), which ForeverLink uses as well (github.com/hubeiqiao/foreverlink, MIT).
--
-- A line:  BagBoard/<protocol> <session> <seq> <type> <part>/<total> <JSON payload>     (docs/stream.md)
-- session: a new one at every login and /reload, "<start time>-<random hex>". seq: counts every reading of the
-- session, streamed or not. Both are kept in BagBoardDB.session and BagBoardDB.seq, so that the snapshot names the
-- reading it ends with. Every payload has c (the character) and at (when the game was read).
-- Only the player's own characters' data goes into the stream: no chat, no other players' names.
---------------------------------------------------------------------------

local STREAM_PROTOCOL = 1
local PAD_LINE = "BBPAD" .. string.rep("0", 3995)      -- 25 of these (100 KB) make the client write its log
local PAD_LINES = 25
local URGENT_WAIT = 1            -- an urgent record waits this long for others to join its batch
local UNIT_WAIT = 30             -- a unit goes out within this many seconds of its reading
local PAD_GAP = 2                -- seconds between two paddings at least
local EVENT_WAIT = 300           -- an event that nothing else carries goes out this many seconds after it happened
local EVENTS_KEPT = 2000         -- the newest events kept in the saved data (BagBoardDB.events), for the snapshot
local PART_BYTES = 1600          -- payload bytes per line at most (lines of 2,000 bytes arrived whole, Dec 2026)
-- pending: records not written yet ({kind, session, seq, payload}); units: the pending record of each unit kind, which
-- a later reading of that unit replaces; sent: records written; lastSeq: the seq of the last record written (each
-- record names it as prev, so that the helper can tell a lost line from a seq that was never written); written: per
-- unit kind, the content of the last one written in this session (unitContent()); lastPad, flushAt (GetTime),
-- lastWrite (time()); events, eventsSent: the events this session recorded and wrote.
local stream = { pending = {}, units = {}, written = {}, sent = 0, events = 0, eventsSent = 0 }

-- The units: the fields of this character's table (BagBoardDB.chars[character]) that one reading sets, sent and
-- merged whole (docs/stream.md). A reading stamps the unit with {at, session, seq}, kept in C.stamps[kind] for the
-- snapshot; stampUnit() below. Adding a unit: an entry here and a stampUnit() call where it is read, plus a
-- UnitKind in the helper's KINDS.
local UNITS = {
  char = { "name", "realm", "class", "classFile", "race", "faction", "locale", "ruleset", "region", "bags", "slots",
           "free", "equipped", "items", "questLog", "skills", "talents", "level", "money", "questie", "auctionator",
           "addonVersion", "addonBuild", "updated" },
  -- Read only while the bank is open: its contents, slots, when it was read, and what its items are (bankItems,
  -- as items describes them then), so that the helper can describe them when a newer char unit does not.
  bank = { "bank", "bankSlots", "bankFree", "bankUpdated", "bankItems" },
}

local JSON_ESCAPES = { ['"'] = '\\"', ["\\"] = "\\\\", ["\n"] = "\\n", ["\r"] = "\\r", ["\t"] = "\\t" }
local function jsonString(s)
  -- Quotes, backslashes and control characters (bytes 0 to 31; not %c, which can take bytes of UTF-8 characters
  -- such as the 0x9F of "ß" for control characters) escaped; "|" and UTF-8 arrive unchanged (measured Dec 2026).
  return '"' .. (s:gsub('[%z\1-\31"\\]', function(c) return JSON_ESCAPES[c] or string.format("\\u%04x", c:byte()) end)) .. '"'
end

-- JSON of plain data: a table with the keys 1..n is a list, any other an object (number keys become text, sorted).
local function toJSON(v)
  local kind = type(v)
  if kind == "string" then return jsonString(v) end
  if kind == "boolean" then return tostring(v) end
  if kind == "number" then
    if v ~= v or v == math.huge or v == -math.huge then return "null" end
    if v == math.floor(v) and math.abs(v) < 2 ^ 53 then return string.format("%.0f", v) end
    return string.format("%.14g", v)
  end
  if kind ~= "table" then return "null" end
  local keys, count = {}, 0
  for k in pairs(v) do
    count = count + 1
    if type(k) == "string" or type(k) == "number" then keys[#keys + 1] = k end
  end
  local parts = {}
  if count > 0 and count == #v then
    for i = 1, #v do parts[i] = toJSON(v[i]) end
    return "[" .. table.concat(parts, ",") .. "]"
  end
  table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
  for i, k in ipairs(keys) do parts[i] = jsonString(tostring(k)) .. ":" .. toJSON(v[k]) end
  return "{" .. table.concat(parts, ",") .. "}"
end

local function canLog() return type(C_Log) == "table" and type(C_Log.LogMessage) == "function" end

-- The next reading's number in this session.
local function nextSeq()
  if not DB then return nil end
  DB.seq = (tonumber(DB.seq) or 0) + 1
  return DB.seq
end

-- A record's lines: the payload cut into parts of at most PART_BYTES, never inside a UTF-8 character and never
-- next to a space (should the client trim its lines), all with the record's seq.
local function recordLines(r)
  local json, pieces, i = toJSON(r.payload), {}, 1
  while i <= #json do
    local j = math.min(i + PART_BYTES - 1, #json)
    while j > i + PART_BYTES / 2 and j < #json do
      local after = json:byte(j + 1)
      if json:byte(j) ~= 32 and after ~= 32 and (after < 128 or after >= 192) then break end
      j = j - 1
    end
    pieces[#pieces + 1] = json:sub(i, j)
    i = j + 1
  end
  local lines = {}
  for k, piece in ipairs(pieces) do
    lines[k] = string.format("BagBoard/%d %s %d %s %d/%d %s", STREAM_PROTOCOL, r.session, r.seq, r.kind, k, #pieces, piece)
  end
  return lines
end

-- Fields that only say when a unit was read: left out when telling whether its content changed (unitContent()).
local READ_TIMES = { at = true, prev = true, updated = true, bankUpdated = true }

-- What a unit's payload holds, as text, without the times of its reading (talents carry one of their own).
local function unitContent(payload)
  local copy = {}
  for k, v in pairs(payload) do
    if not READ_TIMES[k] then
      if k == "talents" and type(v) == "table" then
        local t = {}
        for a, b in pairs(v) do if a ~= "at" then t[a] = b end end
        v = t
      end
      copy[k] = v
    end
  end
  return toJSON(copy)
end

-- Takes the pending records, in the order of seq, without the units whose content equals the last one of their kind
-- written in this session: a reading that changed nothing costs no write and no padding. Its stamp still moves on in
-- the snapshot (C.stamps), and the helper's copy, the one written before, holds the same content.
local function takePending()
  local records, out = stream.pending, {}
  stream.pending, stream.units = {}, {}
  table.sort(records, function(a, b) return a.seq < b.seq end)
  for _, r in ipairs(records) do
    if r.unit then
      local content = unitContent(r.payload)
      if content ~= stream.written[r.kind] then
        stream.written[r.kind] = content
        out[#out + 1] = r
      end
    else
      out[#out + 1] = r
    end
  end
  return out
end

-- Writes records (in the order of seq), then the padding.
local function writeRecords(records, now)
  if not canLog() then return end
  for _, r in ipairs(records) do
    r.payload.prev = stream.lastSeq or 0
    stream.lastSeq = r.seq
    if r.event then stream.eventsSent = stream.eventsSent + 1 end
    for _, line in ipairs(recordLines(r)) do pcall(C_Log.LogMessage, line) end
  end
  for _ = 1, PAD_LINES do pcall(C_Log.LogMessage, PAD_LINE) end
  stream.sent = stream.sent + #records
  stream.lastPad, stream.lastWrite = now, time()
end

local schedule
-- Writes what is pending, in the order of seq (the helper takes a seq not above the highest it has seen of the
-- session for one it knows), then the padding. Without force at most one padding every PAD_GAP seconds, and none
-- when nothing is left to write; force (at logout) writes at once, also with nothing pending: a timer would no
-- longer run.
local function flush(force)
  stream.flushAt = nil
  if #stream.pending == 0 and not force then return end
  local now = gameTime()
  if not force and stream.lastPad and now - stream.lastPad < PAD_GAP then
    schedule(stream.lastPad + PAD_GAP - now)
    return
  end
  local records = takePending()
  if not force then
    -- Events ride along: alone, they wait until the first of them is due (EVENT_WAIT), with no padding of their own.
    local carrier, due = false, nil
    for _, r in ipairs(records) do
      if not r.due or r.due <= now then carrier = true; break end
      due = math.min(due or r.due, r.due)
    end
    if not carrier then
      for _, r in ipairs(records) do stream.pending[#stream.pending + 1] = r end
      if due then schedule(due - now) end
      return
    end
  end
  writeRecords(records, now)
end

-- A flush in delay seconds, unless one comes sooner anyway.
schedule = function(delay)
  local due = gameTime() + delay
  if stream.flushAt and stream.flushAt <= due then return end
  stream.flushAt = due
  if not later(delay, function() if stream.flushAt == due then flush() end end) then stream.flushAt = nil end
end

-- Queues one record. payload: a table of plain data; c (this character) and at (now) are added unless set.
-- Urgent: written within about two seconds. Returns its seq.
local function emit(kind, payload, seq)
  if not (DB and DB.session) then return nil end
  seq = seq or nextSeq()
  payload.c = payload.c or charKey
  payload.at = payload.at or time()
  stream.pending[#stream.pending + 1] = { kind = kind, session = DB.session, seq = seq, payload = payload }
  schedule(URGENT_WAIT)
  return seq
end

-- Queues keyed facts of one reading, many keys to a record: base is what every record carries (c and at are
-- added), rows a list of { key, { field = value } }. A record's payload has base and, per field, a map of key to
-- value, the shape of the table the facts go into. The rows are split so that every record stays one line
-- (PART_BYTES), each record with its own seq. Returns a list of { seq, keys } for the stamps (seq also without a
-- session, as the units' stamps).
local function emitFacts(kind, base, rows)
  local sent, payload, keys, size = {}, nil, nil, 0
  base.c, base.at = base.c or charKey, base.at or time()
  local empty = #toJSON(base) + 24                -- and room for what flush() adds to every payload (,"prev":<seq>)
  local function close()
    if not payload then return end
    local seq = nextSeq()
    emit(kind, payload, seq)
    sent[#sent + 1] = { seq = seq, keys = keys }
    payload = nil
  end
  for _, row in ipairs(rows) do
    local key, values = row[1], row[2]
    local name, cost, new = jsonString(tostring(key)), 0, 0
    for field, value in pairs(values) do
      cost = cost + #name + 1 + #toJSON(value) + 1
      if not (payload and payload[field]) then new = new + #jsonString(field) + 4 end    -- ,"field":{}
    end
    if payload and size + cost + new > PART_BYTES then close() end
    if not payload then
      payload, keys, size = {}, {}, empty
      for k, v in pairs(base) do payload[k] = v end
    end
    for field, value in pairs(values) do
      if not payload[field] then
        payload[field] = {}
        size = size + #jsonString(field) + 4
      end
      payload[field][tostring(key)] = value        -- text keys: a map, never a list
    end
    size = size + cost
    keys[#keys + 1] = key
  end
  close()
  return sent
end

-- Where the player is: the map ID and x, y in percent (one decimal); nil inside an instance, or where the game
-- gives no position or a secret one.
local function round1(v) return math.floor(v * 1000 + 0.5) / 10 end
local function playerPlace()
  if try(IsInInstance) then return nil end
  local map = plain(C_Map and try(C_Map.GetBestMapForUnit, "player"))
  if type(map) ~= "number" then return nil end
  local pos = try(C_Map.GetPlayerMapPosition, map, "player")
  if type(pos) ~= "table" then return nil end
  local x, y = try(pos.GetXY, pos)
  x, y = plain(x), plain(y)
  if type(x) ~= "number" or type(y) ~= "number" then return nil end
  return map, round1(x), round1(y)
end
-- The same for an event recorded later than it happened (recordEvent()'s fields): map false where there is no place,
-- so that the place of the moment it is recorded is not put in instead.
local function placeNow()
  local map, x, y = playerPlace()
  return map or false, x, y
end

-- The saved data keeps the newest EVENTS_KEPT events, oldest first, each with its session and seq
-- (BagBoardDB.events = { { session, seq, type, data = the payload without prev } }), so that a session played while
-- the helper was not running, or lines the helper never read, still reach the journal through the snapshot.
local function keepEvent(kind, seq, payload)
  DB.events = type(DB.events) == "table" and DB.events or {}
  local data = {}
  for k, v in pairs(payload) do data[k] = v end
  local list = DB.events
  list[#list + 1] = { session = DB.session, seq = seq, type = kind, data = data }
  while #list > EVENTS_KEPT do table.remove(list, 1) end
end

-- Records an event: something that happened, written once and never replaced (docs/stream.md, "Events"). kind is
-- its record type, fields its own data (plain values; IDs for items, quests, recipes, currencies; names for NPCs,
-- objects, zones; never another player's name). Adds the character (c), the time (at) and, where the game gives one,
-- the place (map, x, y), unless fields set them (map false: no place, placeNow()). It takes a seq like a reading and rides along with the next batch
-- written anyway; alone, it goes out EVENT_WAIT seconds later, and at logout with everything else. Returns its seq.
local function recordEvent(kind, fields)
  if not (DB and DB.session and charKey) then return nil end
  local payload = {}
  for k, v in pairs(fields or {}) do payload[k] = v end
  payload.c, payload.at = payload.c or charKey, payload.at or time()
  if payload.map == nil then
    payload.map, payload.x, payload.y = playerPlace()
  elseif payload.map == false then
    payload.map, payload.x, payload.y = nil, nil, nil
  end
  local seq = nextSeq()
  stream.pending[#stream.pending + 1] = { kind = kind, session = DB.session, seq = seq, payload = payload,
    event = true, due = gameTime() + EVENT_WAIT }
  keepEvent(kind, seq, payload)
  stream.events = stream.events + 1
  if stream.onEvent then pcall(stream.onEvent, kind, payload) end      -- the money an event accounts for
  schedule(EVENT_WAIT)
  return seq
end

-- A zone or subzone change (also at every login and loading screen, where the session's first one says where it
-- starts): a zone event with zone, subzone, instance and the place. None on a flight, none when nothing changed.
local lastZone
-- Where the player is by name: { zone, subzone ("" for none), instance } and a key that tells two apart; nil
-- without a zone name.
local function zoneFields()
  local zone = plain(try(GetRealZoneText)) or plain(try(GetZoneText))
  local subzone = plain(try(GetSubZoneText))
  if type(zone) ~= "string" or zone == "" then return nil end
  subzone = type(subzone) == "string" and subzone or ""
  local inInstance = try(IsInInstance) and true or false
  return { zone = zone, subzone = subzone, instance = inInstance }, zone .. "\0" .. subzone .. (inInstance and "\0i" or "")
end
local function noteZone()
  if try(UnitOnTaxi, "player") then return end
  local fields, key = zoneFields()
  if not fields or key == lastZone then return end
  lastZone = key
  recordEvent("zone", fields)
end

-- Flights (docs/stream.md, "Events"): flight at take-off, land at the landing. Taking a taxi node (a hook on
-- TakeTaxiNode, while the taxi map still answers) notes where from, where to and the cost; the flight is recorded
-- once UnitOnTaxi says the character is in the air (within FLIGHT_START seconds, else it never took off). While a
-- flight is on, the addon asks once a second whether the character is still on a taxi; the landing is when it is
-- not, wherever that is. PLAYER_CONTROL_GAINED is registered too, and land names which signal noticed it first
-- (signal: "taxi", "control"), to learn whether this client has it. The flight is kept in DB.flights[character]
-- until it lands, so that a new session (/reload in the air) keeps watching; one that finds it landed at login
-- (logged out in the air, a crash) records the landing there (signal "login", no duration).
--
-- Modules. Lua 5.1 allows a function at most 200 local variables, and the main chunk is near that limit. So each
-- part of the event code is a module, always written the same way:
--     local name = (function()
--     ... its own locals and functions; its game events through alsoOn() ...
--       return { the functions the rest of the file calls (none: {}) }
--     end)()
-- One local in the main chunk per module; its state stays inside. travel: flights, binding, death.
local travel = (function()
local FLIGHT_START = 10          -- seconds after taking a taxi node within which the taxi must be on
local CONTROL_SLACK = 2          -- a control event this many seconds before the taxi check saw the landing counts
local flight                     -- the flight being watched: { from, to, cost, at, map, x, y, recorded, session, ticker, ... }

local function savedFlights()
  DB.flights = type(DB.flights) == "table" and DB.flights or {}
  return DB.flights
end

-- The taxi map's slot whose node is the one the character stands at.
local function currentTaxiNode()
  for i = 1, tonumber(plain(try(NumTaxiNodes))) or 0 do
    if plain(try(TaxiNodeGetType, i)) == "CURRENT" then return plain(try(TaxiNodeName, i)) end
  end
end

-- Whether the character came down at the destination: the node's name ("Camp Mojache, Feralas") starts with the
-- subzone or the zone it is in now, and no early landing was asked for.
local function atDestination(to)
  if type(to) ~= "string" or flight.early then return false end
  local place = to:match("^([^,]+)") or to
  local fields = zoneFields()
  return fields ~= nil and (place == fields.subzone or place == fields.zone)
end

local function stopWatching()
  if flight and flight.ticker then pcall(flight.ticker.Cancel, flight.ticker) end
  flight = nil
  if DB and charKey then savedFlights()[charKey] = nil end
end

local function landed(signal)
  local f = flight
  local fields, key = zoneFields()
  fields = fields or {}
  if key then lastZone = key end           -- the landing says where the character is; no zone event for it again
  fields.to = f.to
  if f.to then fields.arrived = atDestination(f.to) end
  if signal == "taxi" and f.controlAt and (gameTime() - f.controlAt) <= CONTROL_SLACK then signal = "control" end
  if signal ~= "login" and type(f.at) == "number" then fields.took = time() - f.at end
  fields.signal = signal
  if f.session and f.session ~= DB.session then fields.resumed = true end
  stopWatching()
  recordEvent("land", fields)
end

local function recordFlight()
  local f = flight
  f.recorded, f.session = true, DB.session
  recordEvent("flight", { from = f.from, to = f.to, cost = f.cost, at = f.at, map = f.map, x = f.x, y = f.y })
  savedFlights()[charKey] = { from = f.from, to = f.to, cost = f.cost, at = f.at, session = f.session }
end

-- Once a second while a flight is on (and right after taking the node).
local function watchFlight()
  local f = flight
  if not f then return end
  if try(UnitOnTaxi, "player") then
    if not f.recorded then recordFlight() end
  elseif f.recorded then
    landed("taxi")
  elseif gameTime() - f.started >= FLIGHT_START then
    stopWatching()                           -- never took off
  end
end

local function startWatching()
  if flight.ticker or not (C_Timer and C_Timer.NewTicker) then return end
  flight.ticker = C_Timer.NewTicker(1, function() pcall(watchFlight) end)
end

local function onTakeTaxiNode(slot)
  if not (DB and DB.session and charKey) or (flight and flight.recorded) then return end
  stopWatching()
  local to = plain(try(TaxiNodeName, slot))
  local map, x, y = placeNow()
  flight = { from = currentTaxiNode(), to = type(to) == "string" and to ~= "INVALID" and to or nil,
             cost = tonumber(plain(try(TaxiNodeCost, slot))), at = time(), started = gameTime(), map = map, x = x, y = y }
  startWatching()
  watchFlight()
end
if hooksecurefunc and TakeTaxiNode then
  pcall(hooksecurefunc, "TakeTaxiNode", function(slot) pcall(onTakeTaxiNode, slot) end)
end
if hooksecurefunc and TaxiRequestEarlyLanding then
  pcall(hooksecurefunc, "TaxiRequestEarlyLanding", function() if flight then flight.early = true end end)
end

-- At every login and loading screen: a flight of an earlier session (a /reload in the air) is watched on; one that
-- has landed meanwhile is recorded as landed here.
local function resumeFlight()
  if flight or not (DB and charKey) then return end
  local saved = savedFlights()[charKey]
  if try(UnitOnTaxi, "player") then
    saved = type(saved) == "table" and saved or {}
    flight = { from = saved.from, to = saved.to, cost = saved.cost, at = saved.at, session = saved.session or "",
               recorded = true, started = gameTime() }
    startWatching()
  elseif type(saved) == "table" then
    flight = { to = saved.to, at = saved.at, session = saved.session, recorded = true }
    landed("login")
  end
end

local function onControlGained()
  if not (flight and flight.recorded) then return end
  if try(UnitOnTaxi, "player") then flight.controlAt = gameTime() else landed("control") end
end

-- The hearthstone bound to an inn: bind with the inn's name (GetBindLocation, a moment later, once it has changed).
local function noteBind()
  local inn = plain(try(GetBindLocation))
  if type(inn) == "string" and inn ~= "" then recordEvent("bind", { inn = inn }) end
end

-- Death: death where it happened (zone, subzone, instance, the place) with the corpse ({map, x, y}, from
-- C_DeathInfo.GetCorpseMapPosition on the player's map or the maps above it; none in an instance). alive once the
-- character lives again, where: released (back in the body after a release, PLAYER_UNGHOST) or not (resurrected
-- where it died, PLAYER_ALIVE while not a ghost; PLAYER_ALIVE also comes at the release, as a ghost). A character
-- that logs in dead or a ghost records no death, only its alive later.
local deadState                  -- nil: alive; "dead": a body on the ground; "ghost": released
local function corpsePlace()
  if try(IsInInstance) or not (C_DeathInfo and C_Map) then return nil end
  local map = plain(try(C_Map.GetBestMapForUnit, "player"))
  for _ = 1, 5 do
    if type(map) ~= "number" then return nil end
    local pos = try(C_DeathInfo.GetCorpseMapPosition, map)
    if type(pos) == "table" then
      local x, y = try(pos.GetXY, pos)
      x, y = plain(x), plain(y)
      if type(x) == "number" and type(y) == "number" and (x > 0 or y > 0) then
        return { map = map, x = round1(x), y = round1(y) }
      end
    end
    local info = try(C_Map.GetMapInfo, map)
    map = type(info) == "table" and plain(info.parentMapID) or nil
  end
end

local function noteDeath()
  if deadState then return end
  deadState = "dead"
  local fields = zoneFields() or {}
  fields.corpse = corpsePlace()
  recordEvent("death", fields)
end

local function noteAlive(unghost)
  if not unghost and try(UnitIsGhost, "player") then
    if deadState then deadState = "ghost" end
    return
  end
  if not deadState then return end
  local fields = zoneFields() or {}
  fields.released = deadState == "ghost"
  deadState = nil
  recordEvent("alive", fields)
end

local function deadAtLogin()
  if deadState then return end
  if try(UnitIsGhost, "player") then deadState = "ghost" elseif try(UnitIsDead, "player") then deadState = "dead" end
end
  -- A node taken whose flight is not recorded yet: its cost is paid, the flight event comes within FLIGHT_START.
  local function pending() return flight ~= nil and not flight.recorded end
  return { pending = pending, resumeFlight = resumeFlight, deadAtLogin = deadAtLogin, onControlGained = onControlGained,
           noteBind = noteBind, noteDeath = noteDeath, noteAlive = noteAlive }
end)()

-- Loot and kills (events loot and kill, docs/stream.md). Only the player's own loot window fires the loot events,
-- and only kills with the player as the attacker count; the chat lines of others' loot are never read.
-- A GUID's kind and its ID field: Creature-0-server-instance-zone-npcID-spawn, GameObject-... the same with the
-- object's entry. Player and pet GUIDs, and kinds not known, give nothing.
local function guidKind(guid)
  guid = plain(guid)
  if type(guid) ~= "string" then return nil end
  local kind = guid:match("^(%a+)%-")
  if kind == "Creature" or kind == "Vehicle" or kind == "GameObject" then
    return kind, tonumber(guid:match("^%a+%-[^-]*%-[^-]*%-[^-]*%-[^-]*%-(%d+)"))
  end
  if kind == "Item" then return kind end
  return nil
end

local function guidName(guid)
  local name = plain(try(UnitNameFromGUID, guid))
  if type(name) == "string" and name ~= "" then return name end
  return nil
end

-- The last spell the player aimed at something by name (UNIT_SPELLCAST_SENT): gathering and opening spells name the
-- node or chest, which is the object's name where the client does not give it for the GUID. Never a player.
local castTarget
local CAST_KEEP = 10            -- seconds a cast target counts for the next loot window

local function isPlayerName(name)
  if name == plain(try(UnitName, "player")) or plain(try(UnitIsPlayer, name)) or plain(try(UnitInParty, name))
     or plain(try(UnitInRaid, name)) then
    return true
  end
  for _, unit in ipairs({ "target", "focus", "mouseover", "targettarget" }) do
    if plain(try(UnitIsPlayer, unit)) and plain(try(UnitName, unit)) == name then return true end
  end
  return false
end

local function noteCast(unit, target)
  if unit ~= "player" then return end
  target = plain(target)
  if type(target) ~= "string" or target == "" or isPlayerName(target) then
    castTarget = nil
    return
  end
  castTarget = { name = target, t = gameTime() }
end

-- One source of a loot window, from a GUID: {kind = "creature", npc, name}, {kind = "object", id, name},
-- {kind = "item", item}; nil for a secret GUID, a player's or a pet's.
local function lootSource(guid)
  local kind, id = guidKind(guid)
  if kind == "Creature" or kind == "Vehicle" then
    return { kind = "creature", npc = id, name = guidName(guid) }
  elseif kind == "GameObject" then
    local name = guidName(guid)
    if not name and castTarget and gameTime() - castTarget.t <= CAST_KEEP then name = castTarget.name end
    return { kind = "object", id = id, name = name }
  elseif kind == "Item" then
    return { kind = "item", item = plain(C_Item and try(C_Item.GetItemIDByGUID, guid)) }
  end
  return nil
end

-- The copper of a money slot, from its coin text ("1 Gold\n5 Silber", the client's GOLD_AMOUNT and the like).
local function coinText(text)
  if type(text) ~= "string" then return nil end
  local copper, found = 0, false
  for _, unit in ipairs({ { GOLD_AMOUNT, "Gold", 10000 }, { SILVER_AMOUNT, "Silber", 100 }, { COPPER_AMOUNT, "Kupfer", 1 } }) do
    local fmt = type(unit[1]) == "string" and unit[1] or ("%d " .. unit[2])
    local n = text:match((fmt:gsub("%%d", "(%%d+)")))
    if n then copper, found = copper + tonumber(n) * unit[3], true end
  end
  return found and copper or nil
end

-- The loot window open now: read at LOOT_READY and again at LOOT_OPENED (fast autoloot empties it in between, so the
-- fuller reading stays), recorded once at LOOT_CLOSED. window = {at, map, x, y, slots, sources, fromItem, fishing}.
local lootOpen
local function readLoot(fromItem)
  local n = plain(try(GetNumLootItems)) or 0
  if not lootOpen then
    local map, x, y = placeNow()
    lootOpen = { at = time(), map = map, x = x, y = y, slots = {}, sources = {} }
  end
  if fromItem then lootOpen.fromItem = true end
  if try(IsFishingLoot) then lootOpen.fishing = true end
  local slots, sources, seen = {}, {}, {}
  for i = 1, n do
    local kind = plain(try(GetLootSlotType, i))
    local _, name, count, currencyID = try(GetLootSlotInfo, i)
    count, currencyID = plain(count), plain(currencyID)
    local slot
    if kind == 1 then
      local id = linkID(try(GetLootSlotLink, i))
      if id then slot = { item = id, n = type(count) == "number" and count or 1 } end
    elseif kind == 2 then
      local copper = coinText(plain(name))
      if copper then slot = { money = copper } end
    elseif kind == 3 and type(currencyID) == "number" then
      slot = { currency = currencyID, n = type(count) == "number" and count or 1 }
    end
    if slot then
      slots[#slots + 1] = slot
      local from = { try(GetLootSourceInfo, i) }
      for k = 1, #from, 2 do
        local guid = plain(from[k])
        if type(guid) == "string" and not seen[guid] then
          seen[guid] = true
          local source = lootSource(guid)
          if source then sources[#sources + 1] = source end
        end
      end
    end
  end
  if #slots > #lootOpen.slots then lootOpen.slots, lootOpen.sources = slots, sources end
end

local function closeLoot()
  local w = lootOpen
  lootOpen, castTarget = nil, nil
  if not w or #w.slots == 0 then return end
  local source = w.sources[1]
  if w.fishing then source = { kind = "fishing" }
  elseif not source and w.fromItem then source = { kind = "item" } end
  local fields = { at = w.at, map = w.map, x = w.x, y = w.y, slots = w.slots, source = source }
  if not w.fishing and #w.sources > 1 then fields.sources = w.sources end
  recordEvent("loot", fields)
end

-- A kill (PARTY_KILL) by the player: the creature's NPC ID and name, and where; a secret target as hidden.
local function noteKill(attacker, target)
  attacker = plain(attacker)
  local me = plain(try(UnitGUID, "player"))
  if type(attacker) ~= "string" or attacker ~= me then return end
  if plain(target) == nil then
    recordEvent("kill", { hidden = true })
    return
  end
  local kind, id = guidKind(target)
  if kind ~= "Creature" and kind ~= "Vehicle" then return end
  recordEvent("kill", { npc = id, name = guidName(target) })
end

-- A reading of a unit (UNITS) of this character, at the end of reading it: stamps it in C.stamps[kind] and queues
-- it, to be written within UNIT_WAIT seconds; a later reading replaces the one still waiting. The payload holds
-- the fields as they are now and is turned into JSON only when written.
local function stampUnit(kind)
  local fields = UNITS[kind]
  if not (C and DB and fields) then return end
  local stamp = { at = time(), session = DB.session, seq = nextSeq() }
  C.stamps = type(C.stamps) == "table" and C.stamps or {}
  C.stamps[kind] = stamp
  if not DB.session then return end
  local payload = { c = charKey, at = stamp.at }
  for _, field in ipairs(fields) do payload[field] = C[field] end
  local r = stream.units[kind]
  if r then
    r.seq, r.payload = stamp.seq, payload
  else
    r = { kind = kind, session = DB.session, seq = stamp.seq, payload = payload, unit = true }
    stream.units[kind] = r
    stream.pending[#stream.pending + 1] = r
  end
  schedule(UNIT_WAIT)
end

-- A new session at every login and /reload; its start record names the addon.
local function startSession(version, build)
  DB.session = string.format("%d-%04x", time(), math.random(0, 65535))
  DB.seq = 0
  stream.pending, stream.units, stream.written, stream.sent, stream.lastSeq, stream.lastWrite = {}, {}, {}, 0, nil, nil
  stream.events, stream.eventsSent, lastZone = 0, 0, nil
  emit("start", { v = version, b = build })
end

-- One line for /bb: the session, the records written and when the last batch was.
local function streamStatus()
  if not canLog() then return "stream off: this game has no C_Log, the page gets the data at the next /reload or logout." end
  if not (DB and DB.session) then return "stream: no session yet." end
  local line = "stream: session " .. DB.session .. ", " .. stream.sent .. (stream.sent == 1 and " record" or " records") .. " sent"
  local events = "; events: " .. stream.events .. " recorded, " .. stream.eventsSent .. " written."
  if not stream.lastWrite then return line .. ", nothing written yet" .. events end
  local age = math.max(0, time() - stream.lastWrite)
  return line .. ", last write " .. (age < 120 and (age .. " s") or age < 7200 and (math.floor(age / 60) .. " min")
    or (math.floor(age / 3600) .. " h")) .. " ago" .. events
end

-- At PLAYER_LOGOUT, in the handler itself: everything pending, the end record and the padding. The end record's
-- sent: how many records the session wrote, this one included; last: the session's last seq (its own: it is the
-- last reading, and the snapshot written now ends with it, BagBoardDB.seq).
local function endSession()
  if stream.beforeEnd then pcall(stream.beforeEnd) end                -- a change of gold not yet explained
  stream.flushAt = nil
  local records = takePending()
  if DB and DB.session then
    local seq = nextSeq()
    records[#records + 1] = { kind = "end", session = DB.session, seq = seq,
      payload = { c = charKey, at = time(), sent = stream.sent + #records + 1, last = seq } }
  end
  writeRecords(records, gameTime())
end

---------------------------------------------------------------------------
-- Containers
---------------------------------------------------------------------------

local function bagIDs()
  local ids = {}
  for bag = 0, (NUM_TOTAL_EQUIPPED_BAG_SLOTS or NUM_BAG_SLOTS or 4) do ids[#ids + 1] = bag end
  return ids
end

local function bankIDs()
  local ids = {}
  local bankType = Enum and Enum.BankType and Enum.BankType.Character
  if bankType ~= nil and C_Bank then
    local tabs = try(C_Bank.FetchPurchasedBankTabIDs, bankType)
    if type(tabs) == "table" then
      for _, id in ipairs(tabs) do ids[#ids + 1] = id end
    end
  end
  if #ids == 0 then
    -- Classic-style bank: main container plus bank bags.
    ids[1] = BANK_CONTAINER or -1
    local first = (NUM_TOTAL_EQUIPPED_BAG_SLOTS or NUM_BAG_SLOTS or 4) + 1
    for bag = first, first + (NUM_BANKBAGSLOTS or 7) - 1 do ids[#ids + 1] = bag end
  end
  return ids
end

-- Returns counts per itemID, plus slot totals, and remembers per-slot facts in `seen`.
local function countContainers(ids, seen)
  local counts, total, free = {}, 0, 0
  if not C_Container then return counts, total, free end
  for _, bag in ipairs(ids) do
    local slots = try(C_Container.GetContainerNumSlots, bag) or 0
    total = total + slots
    for slot = 1, slots do
      local info = try(C_Container.GetContainerItemInfo, bag, slot)
      local id = info and plain(info.itemID)
      if id then
        counts[id] = (counts[id] or 0) + (plain(info.stackCount) or 1)
        local s = seen[id]
        if not s then s = {}; seen[id] = s end
        if plain(info.isBound) then s.bound = true end
        if not s.link then s.link = plain(info.hyperlink) end
        local q = try(C_Container.GetContainerItemQuestInfo, bag, slot)
        if type(q) == "table" then
          if plain(q.isQuestItem) then s.questItem = true end
          local startID = plain(q.questID)
          if type(startID) == "number" and startID > 0 then s.startsQuest = startID end
        end
      else
        free = free + 1
      end
    end
  end
  return counts, total, free
end

-- What the character wears: equipment slots 1 to 19, plus 0 for ammunition where the client has it.
-- The bags themselves (slots 20 and up) are not counted.
local function scanEquipped(seen)
  local counts = {}
  if not GetInventoryItemID then return counts end
  for slot = 0, 19 do
    local id = plain(try(GetInventoryItemID, "player", slot))
    if type(id) == "number" and id > 0 then
      local n = GetInventoryItemCount and plain(try(GetInventoryItemCount, "player", slot))
      counts[id] = (counts[id] or 0) + ((type(n) == "number" and n > 0) and n or 1)
      local s = seen[id]
      if not s then s = {}; seen[id] = s end
      if not s.link and GetInventoryItemLink then s.link = plain(try(GetInventoryItemLink, "player", slot)) end
    end
  end
  return counts
end

---------------------------------------------------------------------------
-- Questie database (optional)
---------------------------------------------------------------------------

local function questieDB()
  local lib = _G.LibQuestieDB
  if type(lib) == "table" and type(lib.Quest) == "table" and type(lib.Item) == "table" then return lib end
end

local function addIndex(itemID, questID, need, role)
  if type(itemID) ~= "number" then return end
  local list = questIndex[itemID]
  if not list then list = {}; questIndex[itemID] = list end
  for _, e in ipairs(list) do
    if e.q == questID then return end
  end
  list[#list + 1] = { q = questID, need = need, role = role }
end

local requestScan -- forward declaration

local function buildQuestIndex()
  local lib = questieDB()
  if not lib then indexState = "missing"; return end
  if indexState ~= "none" then return end
  local ids = try(lib.Quest.GetAllIds)
  if type(ids) ~= "table" then indexState = "missing"; return end
  indexState = "building"
  local pos, count = 1, #ids
  local function step()
    local stop = math.min(pos + INDEX_BATCH - 1, count)
    for i = pos, stop do
      local questID = ids[i]
      local obj = try(lib.Quest.objectives, questID)
      local items = type(obj) == "table" and obj[3]
      if type(items) == "table" then
        for _, it in ipairs(items) do
          if type(it) == "table" then
            addIndex(it[1], questID, (type(it[3]) == "number" and it[3] > 0) and it[3] or nil, "objective")
          end
        end
      end
      local src = try(lib.Quest.requiredSourceItems, questID)
      if type(src) == "table" then
        for _, itemID in ipairs(src) do addIndex(itemID, questID, nil, "source") end
      end
      -- The item a quest hands you when you accept it (a report to deliver, a banner to plant).
      local given = try(lib.Quest.sourceItemId, questID)
      if type(given) == "number" and given > 0 then addIndex(given, questID, nil, "given") end
    end
    pos = stop + 1
    if pos <= count then
      C_Timer.After(0, step)
    else
      indexState = "ready"
      requestScan()
    end
  end
  step()
end

local function playerMasks()
  if playerRaceMask ~= nil then return end
  playerRaceMask, playerClassMask = false, false
  local lib = questieDB()
  if not (lib and type(lib.Enum) == "table") then return end
  local _, _, raceID = UnitRace("player")
  if type(lib.Enum.raceMaskById) == "table" and raceID then
    playerRaceMask = lib.Enum.raceMaskById[raceID] or false
  end
  local _, classFile = UnitClass("player")
  if type(lib.Enum.classKeys) == "table" and classFile then
    local v = lib.Enum.classKeys[classFile]
    if type(v) == "number" then playerClassMask = v end
  end
end

local function questState(lib, questID)
  if C_QuestLog then
    if try(C_QuestLog.IsQuestFlaggedCompleted, questID) then return "done" end
    if try(C_QuestLog.GetLogIndexForQuestID, questID) then return "log" end
  end
  playerMasks()
  local band = bit and bit.band
  if band then
    local races = try(lib.Quest.requiredRaces, questID)
    if playerRaceMask and type(races) == "number" and races ~= 0 and band(races, playerRaceMask) == 0 then
      return "other"            -- other faction or race
    end
    local classes = try(lib.Quest.requiredClasses, questID)
    if playerClassMask and type(classes) == "number" and classes ~= 0 and band(classes, playerClassMask) == 0 then
      return "other"
    end
  end
  return "open"
end

-- Questie marks quests that can be handed in again and again (special flag 1) and files reputation
-- hand-ins under their own category (sort key -367). The page can hide both kinds.
local REPUTATION_SORT = -367

local function questKind(lib, questID)
  local repeatable, reputation
  local flags = try(lib.Quest.specialFlags, questID)
  local band = bit and bit.band
  if type(flags) == "number" and band and band(flags, 1) ~= 0 then repeatable = true end
  if try(lib.Quest.zoneOrSort, questID) == REPUTATION_SORT then reputation = true end
  return repeatable, reputation
end

local function questsForItem(itemID, startsQuest)
  local lib = questieDB()
  if not lib then return nil end
  local found, order = {}, {}
  local function add(questID, need, role)
    if type(questID) ~= "number" or questID <= 0 or found[questID] then return end
    found[questID] = { need = need, role = role }
    order[#order + 1] = questID
  end
  add(startsQuest, nil, "starts")
  add(try(lib.Item.startQuest, itemID), nil, "starts")
  for _, e in ipairs(questIndex[itemID] or {}) do add(e.q, e.need, e.role) end
  local related = try(lib.Item.relatedQuests, itemID)
  if type(related) == "table" then
    for _, questID in ipairs(related) do add(questID, nil, "related") end
  end
  if #order == 0 then return nil end
  local list = {}
  for _, questID in ipairs(order) do
    if #list >= MAX_QUESTS_PER_ITEM then break end
    local e = found[questID]
    local repeatable, reputation = questKind(lib, questID)
    list[#list + 1] = {
      repeatable = repeatable,
      reputation = reputation,
      id = questID,
      name = try(lib.Quest.name, questID) or ("Quest " .. questID),
      level = try(lib.Quest.questLevel, questID),
      min = try(lib.Quest.requiredLevel, questID),
      need = e.need,
      role = e.role,
      state = questState(lib, questID),
    }
  end
  return list
end

---------------------------------------------------------------------------
-- Items
---------------------------------------------------------------------------

local pendingItems = false

-- Auction prices come from Auctionator, if it is installed, through the functions it offers to other
-- addons (Auctionator.API.v1). Returns the price of one item in copper and the days since it was
-- last seen at the auction house; nil where Auctionator has nothing.
local function auctionatorAPI()
  local a = _G.Auctionator
  local api = type(a) == "table" and type(a.API) == "table" and a.API.v1
  return type(api) == "table" and api or nil
end

local function auctionPrice(itemID, link)
  local api = auctionatorAPI()
  if not api then return nil end
  local price, age
  if type(link) == "string" then      -- the link tells apart versions of the same gear ("of the Monkey")
    price = plain(try(api.GetAuctionPriceByItemLink, ADDON, link))
    age = plain(try(api.GetAuctionAgeByItemLink, ADDON, link))
  end
  if type(price) ~= "number" then
    price = plain(try(api.GetAuctionPriceByItemID, ADDON, itemID))
    age = plain(try(api.GetAuctionAgeByItemID, ADDON, itemID))
  end
  if type(price) ~= "number" or price <= 0 then return nil end
  return price, type(age) == "number" and age or nil
end

-- Prices of everything recipes make or use, for the page's Craft view. The helper lists those items in Notes.lua
-- (BagBoardNotes.priceIDs, from its recipe list); each is one lookup in Auctionator's own table. Auctionator keeps
-- one price list per ruleset and faction (one auction house), so they are stored once for all characters of a
-- faction: DB.prices[priceKey()] = { at = time of the last scan, n = count, p = { [itemID] = copper },
-- age = { [itemID] = days since Auctionator saw it }, v = { [itemID] = copper at a merchant },
-- stamps = { [itemID] = { at, session, seq } } }. Auctionator learns the merchant prices when a merchant window is
-- open (items in unlimited supply only, per piece, can be a fraction).
-- Each price is a keyed fact (docs/stream.md): an item read now (an auction or a merchant price) whose values differ
-- from the table's gets them and a stamp of its own and goes into the stream as a price record, many items to a
-- record; an item read with the same values, or with nothing read, keeps what it had, stamp included, so that a
-- login sends nothing until Auctionator learns something new (at the auction house, or a day later the ages).
-- A table without stamps (written by an older addon) keeps its prices, stamped with its scan time.
local function priceKey()
  local realm = (C and C.realm) or ""
  return (realm ~= "" and (realm .. " ") or "") .. ((C and C.faction) or "")
end
local function scanPrices()
  if not C then return end
  local all = _G.BagBoardNotes
  local ids = type(all) == "table" and type(all.priceIDs) == "table" and all.priceIDs
  if not (ids and auctionatorAPI()) then return end
  local api = auctionatorAPI()
  local key, at = priceKey(), time()
  DB.prices = type(DB.prices) == "table" and DB.prices or {}
  local house = DB.prices[key]
  if type(house) ~= "table" then house = {} end
  for _, field in ipairs({ "p", "age", "v" }) do
    if type(house[field]) ~= "table" then house[field] = {} end
  end
  if type(house.stamps) ~= "table" then
    house.stamps = {}
    local was = tonumber(house.at)
    if was then
      for _, field in ipairs({ "p", "v" }) do
        for itemID in pairs(house[field]) do house.stamps[itemID] = { at = was, session = "", seq = 0 } end
      end
    end
  end
  local rows = {}
  for _, itemID in ipairs(ids) do
    if type(itemID) == "number" then
      local price, days = auctionPrice(itemID)
      local vendor = plain(try(api.GetVendorPriceByItemID, ADDON, itemID))
      vendor = type(vendor) == "number" and vendor > 0 and math.floor(vendor * 100 + 0.5) / 100 or nil
      days = price and days or nil
      if (price or vendor)
          and (house.p[itemID] ~= price or house.age[itemID] ~= days or house.v[itemID] ~= vendor) then
        house.p[itemID], house.age[itemID], house.v[itemID] = price, days, vendor
        rows[#rows + 1] = { itemID, { p = price, age = days, v = vendor } }
      end
    end
  end
  for _, record in ipairs(emitFacts("price", { h = key, at = at }, rows)) do
    local stamp = { at = at, session = DB.session, seq = record.seq }
    for _, itemID in ipairs(record.keys) do house.stamps[itemID] = stamp end
  end
  local n = 0
  for _ in pairs(house.p) do n = n + 1 end
  house.at, house.n = at, n
  DB.prices[key] = house
  C.prices = nil      -- where version 0.9.0 kept them, per character
end

---------------------------------------------------------------------------
-- Where recipe items come from (QuestieDB) and what merchants sell (merchant window)
---------------------------------------------------------------------------

-- From Questie's database, for each item that teaches a recipe (BagBoardNotes.recipeItems, from the helper's recipe
-- list): the NPCs that sell it, the NPCs and objects that drop it, the quests that reward it. Account-wide, rebuilt
-- at every login in small batches: DB.recipeSources = { at, n, items = { [itemID] = { v = {npcID, ...},
-- d = number of NPCs that drop it, dn = {npcID, ...} (only when three or fewer), o = number of objects, q = {questID, ...} } },
-- npcs = { [npcID] = { name, sub, zone, side } }, quests = { [questID] = name } }. No prices: Questie has none.
local SOURCE_BATCH = 100
local function idList(v)
  if type(v) ~= "table" then return nil end
  local out = {}
  for _, x in ipairs(v) do
    if type(x) == "number" and x > 0 then out[#out + 1] = x end
  end
  return #out > 0 and out or nil
end
local function areaName(id)
  if type(id) ~= "number" or id <= 0 or not C_Map then return nil end
  local name = plain(try(C_Map.GetAreaInfo, id))
  return type(name) == "string" and name ~= "" and name or nil
end
local function scanRecipeSources()
  local lib, all = questieDB(), _G.BagBoardNotes
  local ids = type(all) == "table" and type(all.recipeItems) == "table" and all.recipeItems
  if not (lib and ids and type(lib.Npc) == "table") then return end
  local items, npcs, quests, n, pos = {}, {}, {}, 0, 1
  local function noteNpc(id)
    if npcs[id] then return end
    local side = plain(try(lib.Npc.friendlyToFaction, id))
    npcs[id] = { name = plain(try(lib.Npc.name, id)), sub = plain(try(lib.Npc.subName, id)),
                 zone = areaName(plain(try(lib.Npc.zoneID, id))), side = type(side) == "string" and side or nil }
  end
  local function step()
    local stop = math.min(pos + SOURCE_BATCH - 1, #ids)
    for i = pos, stop do
      local id = ids[i]
      if type(id) == "number" then
        local v, d = idList(try(lib.Item.vendors, id)), idList(try(lib.Item.npcDrops, id))
        local o, q = idList(try(lib.Item.objectDrops, id)), idList(try(lib.Item.questRewards, id))
        if v or d or o or q then
          local dn = d and #d <= 3 and d or nil
          items[id], n = { v = v, d = d and #d or nil, dn = dn, o = o and #o or nil, q = q }, n + 1
          for _, npc in ipairs(v or {}) do noteNpc(npc) end
          for _, npc in ipairs(dn or {}) do noteNpc(npc) end
          for _, quest in ipairs(q or {}) do
            if not quests[quest] then
              local name = plain(try(lib.Quest.name, quest))
              quests[quest] = type(name) == "string" and name or ""
            end
          end
        end
      end
    end
    pos = stop + 1
    if pos <= #ids then
      C_Timer.After(0, function() pcall(step) end)
    else
      DB.recipeSources = { at = time(), n = n, items = items, npcs = npcs, quests = quests }
    end
  end
  step()
end

-- What the merchant in front of the player sells, with everything it costs besides gold (Merchant's Favor and other
-- currencies, or items) and, for recipes, the reputation the tooltip asks for: DB.merchants[npcID] = { name, zone,
-- subzone, faction (the player's), at, items = { [itemID] = { p = copper, n = stack size, c = { {currencyID or 0,
-- itemID or 0, count}, ... }, rep = { faction, standing }, at } } }; DB.currencies[currencyID] = name. Items not in the
-- list this time (sold out) stay. Read a moment after the window opens and again when it changes.
local REP_PATTERN
local function formatPattern(fmt)
  if type(fmt) ~= "string" then return nil end
  local p = fmt:gsub("%%%d%$", "%%"):gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1"):gsub("%%s", "(.+)"):gsub("%%d", "(%%d+)")
  return "^" .. p .. "$"
end
local function merchantNpc()
  local guid = plain(try(UnitGUID, "npc"))
  if type(guid) ~= "string" then return nil end
  local kind, id = guid:match("^(%a+)%-[^-]*%-[^-]*%-[^-]*%-[^-]*%-(%d+)")      -- Creature-0-server-instance-zone-npcID-spawn
  if kind ~= "Creature" and kind ~= "Vehicle" then return nil end
  return tonumber(id)
end
local function merchantRep(index)
  if not (C_TooltipInfo and C_TooltipInfo.GetMerchantItem) then return nil end
  REP_PATTERN = REP_PATTERN or formatPattern(rawget(_G, "ITEM_REQ_REPUTATION")) or false
  if not REP_PATTERN then return nil end
  local data = try(C_TooltipInfo.GetMerchantItem, index)
  for _, line in ipairs(type(data) == "table" and type(data.lines) == "table" and data.lines or {}) do
    local text = type(line) == "table" and plain(line.leftText)
    if type(text) == "string" then
      local faction, standing = text:match(REP_PATTERN)
      if faction then return { faction, standing } end
    end
  end
end
local function scanMerchant()
  if not (GetMerchantNumItems and GetMerchantItemID) then return end      -- 0 items once the window is closed
  local npc = merchantNpc()
  if not npc then return end
  DB.merchants = type(DB.merchants) == "table" and DB.merchants or {}
  DB.currencies = type(DB.currencies) == "table" and DB.currencies or {}
  local m = type(DB.merchants[npc]) == "table" and DB.merchants[npc] or {}
  m.items = type(m.items) == "table" and m.items or {}
  m.name, m.faction, m.at = plain(try(UnitName, "npc")), C and C.faction, time()
  m.zone, m.subzone = plain(try(GetRealZoneText)), plain(try(GetSubZoneText))
  local now = time()
  for i = 1, math.min(plain(try(GetMerchantNumItems)) or 0, 300) do
    local id = plain(try(GetMerchantItemID, i))
    if type(id) == "number" and id > 0 then
      local price, stack
      local info = C_MerchantFrame and try(C_MerchantFrame.GetItemInfo, i)
      if type(info) == "table" then
        price, stack = plain(info.price), plain(info.stackCount)
      else
        local _, _, p, q = try(GetMerchantItemInfo, i)
        price, stack = plain(p), plain(q)
      end
      local entry = { p = type(price) == "number" and price or nil, n = type(stack) == "number" and stack > 1 and stack or nil, at = now }
      local count = plain(try(GetMerchantItemCostInfo, i))
      for k = 1, math.min(type(count) == "number" and count or 0, 3) do
        local _, value, link, name = try(GetMerchantItemCostItem, i, k)
        value, link = plain(value), plain(link)
        if type(value) == "number" and type(link) == "string" then
          local currency, item = tonumber(link:match("currency:(%d+)")), linkID(link)
          if currency or item then
            entry.c = entry.c or {}
            entry.c[#entry.c + 1] = { currency or 0, item or 0, value }
            name = plain(name)
            if currency and type(name) == "string" and name ~= "" then DB.currencies[currency] = name end
          end
        end
      end
      local _, _, _, _, _, classID = try(C_Item and C_Item.GetItemInfoInstant or GetItemInfoInstant, id)
      if plain(classID) == 9 then entry.rep = merchantRep(i) end      -- 9: recipes
      m.items[id] = entry
    end
  end
  DB.merchants[npc] = m
end
local merchantPending = false
local function requestMerchantScan(delay)
  if merchantPending then return end
  merchantPending = true
  C_Timer.After(delay or 0.5, function()
    merchantPending = false
    pcall(scanMerchant)
  end)
end

-- The realm's rule set, as Auctionator tells its auction houses apart: "normal" (PvE), "pvp", "rp", "rppvp" or
-- "hardcore"; nil where the client has no game rules.
local function ruleset()
  local rules, enum = _G.C_GameRules, Enum and Enum.GameRule
  if not (rules and type(rules.IsGameRuleActive) == "function" and enum) then return nil end
  local on = function(rule) return rule ~= nil and plain(try(rules.IsGameRuleActive, rule)) == true end
  local pvp, rp = on(enum.PvPRuleset), on(enum.RPRuleset)
  if pvp and rp then return "rppvp" elseif pvp then return "pvp" elseif rp then return "rp" end
  if on(enum.HardcoreRuleset) then return "hardcore" end
  return "normal"
end

local function describeItem(itemID, seen)
  local getInfo = C_Item and C_Item.GetItemInfo
  local name, _, quality, itemLevel, minLevel, itemType, subType, stack, equipLoc, _, sellPrice,
        classID, subclassID, bindType, _, _, isReagent = try(getInfo, itemID)
  local s = seen or {}
  local item = {
    id = itemID,
    link = s.link,
    bound = s.bound or nil,
    questItem = s.questItem or nil,
  }
  if name then
    item.name = name
    item.quality = quality
    item.ilvl = itemLevel
    item.minLevel = minLevel
    item.type = itemType
    item.subType = subType
    item.stack = stack
    item.equipLoc = (equipLoc and equipLoc ~= "" and not equipLoc:find("NON_EQUIP")) and equipLoc or nil
    item.sell = sellPrice
    item.classID = classID
    item.subclassID = subclassID
    item.bind = bindType
    item.reagent = isReagent or nil
  else
    pendingItems = true
    if C_Item and C_Item.RequestLoadItemDataByID then try(C_Item.RequestLoadItemDataByID, itemID) end
    local linkName = s.link and s.link:match("%[(.-)%]")
    item.name = linkName or ("Item " .. itemID)
    item.pending = true
  end
  item.quests = questsForItem(itemID, s.startsQuest)
  item.auction, item.auctionAge = auctionPrice(itemID, s.link)
  return item
end

---------------------------------------------------------------------------
-- Quest log and skills
---------------------------------------------------------------------------

local function scanQuestLog()
  local log = {}
  if not (C_QuestLog and C_QuestLog.GetNumQuestLogEntries) then return log end
  local entries = try(C_QuestLog.GetNumQuestLogEntries) or 0
  for i = 1, entries do
    local info = try(C_QuestLog.GetInfo, i)
    if type(info) == "table" and not info.isHeader and info.questID then
      local q = { id = info.questID, title = plain(info.title), level = plain(info.level), obj = {} }
      q.complete = try(C_QuestLog.IsComplete, info.questID) and true or nil
      local objectives = try(C_QuestLog.GetQuestObjectives, info.questID)
      if type(objectives) == "table" then
        for _, o in ipairs(objectives) do
          if type(o) == "table" then
            q.obj[#q.obj + 1] = {
              text = plain(o.text), type = plain(o.type),
              have = plain(o.numFulfilled), need = plain(o.numRequired),
              done = plain(o.finished) and true or nil,
            }
          end
        end
      end
      log[#log + 1] = q
    end
  end
  return log
end

local function scanSkills()
  local skills = {}
  if GetNumSkillLines and GetSkillLineInfo then
    local header
    for i = 1, (try(GetNumSkillLines) or 0) do
      local name, isHeader, _, rank, _, _, maxRank = try(GetSkillLineInfo, i)
      if name then
        if isHeader then
          header = name
        else
          skills[#skills + 1] = { name = name, rank = rank, max = maxRank, group = header }
        end
      end
    end
  end
  if #skills == 0 and GetProfessions and GetProfessionInfo then
    local list = { try(GetProfessions) }
    for i = 1, 6 do
      local index = list[i]
      if index then
        local name, _, rank, maxRank = try(GetProfessionInfo, index)
        if name then skills[#skills + 1] = { name = name, rank = rank, max = maxRank } end
      end
    end
  end
  return skills
end

---------------------------------------------------------------------------
-- Talents: points spent per tree, for the page's choice of food
---------------------------------------------------------------------------

-- Forever 1.60 keeps the talents as nodes of one trait tree per spec group (dual spec: groups 1 and 2), the three
-- classic trees side by side. The tree names its parts (GetGroupDisplayInfoByTreeID, node.groupIDs); without those
-- a part is a band of node columns (posX), a gap well above the usual step starting the next band. The classic tab
-- functions answer there with one tab and no points (reported by other addons); they are the fallback for a client
-- that has no trait tree. Stores {active = group, specs = {[group] = {points = {a, b, c}, names = {...}}},
-- points and names of the active spec, from = "traits" or "tabs", at}.
local function talentsFromTabs()
  local count = plain(try(GetNumTalentTabs))
  if type(count) ~= "number" or count < 2 then return nil end
  local points, names, total = {}, {}, 0
  for tab = 1, count do
    local a, b, c, d, e = try(GetTalentTabInfo, tab)
    local spent, name
    if type(plain(a)) == "string" then name, spent = plain(a), plain(c) else name, spent = plain(b), plain(e) end
    if type(spent) ~= "number" then return nil end
    points[tab], names[tab], total = spent, name, total + spent
  end
  if total == 0 then return nil end
  return { points = points, names = names }
end

local function readTraitConfig(configID)
  local config = try(C_Traits.GetConfigInfo, configID)
  local treeID = type(config) == "table" and type(config.treeIDs) == "table" and plain(config.treeIDs[1])
  if type(treeID) ~= "number" then return nil end
  local nodeIDs = try(C_Traits.GetTreeNodes, treeID)
  if type(nodeIDs) ~= "table" then return nil end
  -- The tree's named parts, in their display order.
  local parts, partOf = {}, {}
  local displays = try(C_Traits.GetGroupDisplayInfoByTreeID, treeID)
  for _, d in ipairs(type(displays) == "table" and displays or {}) do
    local id = type(d) == "table" and plain(d.groupID)
    if type(id) == "number" then
      local name = plain(d.displayName)
      parts[#parts + 1] = { id = id, order = tonumber(plain(d.orderIndex)) or #parts, name = type(name) == "string" and name or nil }
    end
  end
  table.sort(parts, function(x, y) return x.order < y.order end)
  for i, part in ipairs(parts) do partOf[part.id] = i end
  local byPart, columns, xs = {}, {}, {}
  for i = 1, #parts do byPart[i] = 0 end
  for _, nodeID in ipairs(nodeIDs) do
    local node = try(C_Traits.GetNodeInfo, configID, nodeID)
    if type(node) == "table" then
      local ranks = tonumber(plain(node.ranksPurchased)) or 0
      local part
      for _, g in ipairs(type(node.groupIDs) == "table" and node.groupIDs or {}) do
        part = part or partOf[plain(g)]
      end
      if part then byPart[part] = byPart[part] + ranks end
      local x = plain(node.posX)
      if type(x) == "number" then
        if not columns[x] then columns[x] = 0; xs[#xs + 1] = x end
        columns[x] = columns[x] + ranks
      end
    end
  end
  if #parts >= 2 then
    local names = {}
    for i, part in ipairs(parts) do names[i] = part.name or "" end
    return { points = byPart, names = names }
  end
  if #xs < 3 then return nil end
  table.sort(xs)
  local step
  for i = 2, #xs do
    local gap = xs[i] - xs[i - 1]
    if gap > 0 and (not step or gap < step) then step = gap end
  end
  local points = { columns[xs[1]] }
  for i = 2, #xs do
    if xs[i] - xs[i - 1] > step * 2 then points[#points + 1] = 0 end
    points[#points] = points[#points] + columns[xs[i]]
  end
  return { points = points }
end

local function talentsFromTraits()
  if not C_Traits then return nil end
  local S = C_SpecializationInfo
  local specs, active = {}, nil
  if S and S.GetCombatConfigIDForSpecGroup then
    active = plain(try(S.GetActiveSpecGroup)) or plain(try(GetActiveTalentGroup))
    for group = 1, 2 do
      local configID = plain(try(S.GetCombatConfigIDForSpecGroup, group))
      if type(configID) == "number" then specs[group] = readTraitConfig(configID) end
    end
  end
  if not next(specs) and C_ClassTalents then
    local configID = plain(try(C_ClassTalents.GetActiveConfigID))
    if type(configID) == "number" then specs[1] = readTraitConfig(configID); active = 1 end
  end
  if not next(specs) then return nil end
  if type(active) ~= "number" or not specs[active] then active = next(specs) end
  return { specs = specs, active = active, from = "traits" }
end

local function scanTalents()
  local t = talentsFromTraits()
  if not t then
    local tabs = talentsFromTabs()
    if tabs then t = { specs = { tabs }, active = 1, from = "tabs" } end
  end
  if not t then return nil end
  t.points, t.names = t.specs[t.active].points, t.specs[t.active].names
  t.at = time()
  return t
end

---------------------------------------------------------------------------
-- Recipes (read while a profession window is open)
---------------------------------------------------------------------------

local recipeQueued = false

-- Stores "Optimal", "Medium", "Easy" or "Trivial" so the page does not depend on enum numbers.
local function difficultyName(value)
  local enum = Enum and Enum.TradeskillRelativeDifficulty
  if value ~= nil and type(enum) == "table" then
    for name, v in pairs(enum) do
      if v == value then return name end
    end
  end
  return value
end

local function scanRecipes()
  recipeQueued = false
  if not (C and C_TradeSkillUI and C_TradeSkillUI.GetAllRecipeIDs) then return end
  if try(C_TradeSkillUI.IsTradeSkillLinked) or try(C_TradeSkillUI.IsTradeSkillGuild) then return end
  local base = try(C_TradeSkillUI.GetBaseProfessionInfo)
  local profName = type(base) == "table" and plain(base.professionName)
  if not profName or profName == "" then return end
  local ids = try(C_TradeSkillUI.GetAllRecipeIDs)
  if type(ids) ~= "table" or #ids == 0 then return end
  local list = {}
  local sample
  for _, recipeID in ipairs(ids) do
    local info = try(C_TradeSkillUI.GetRecipeInfo, recipeID)
    local schematic = try(C_TradeSkillUI.GetRecipeSchematic, recipeID, false)
    if type(schematic) == "table" and type(schematic.reagentSlotSchematics) == "table" then
      local reagents, any = {}, false
      for _, slot in ipairs(schematic.reagentSlotSchematics) do
        local first = type(slot) == "table" and type(slot.reagents) == "table" and slot.reagents[1]
        if type(first) == "table" and first.itemID then
          reagents[first.itemID] = (reagents[first.itemID] or 0) + (slot.quantityRequired or 1)
          any = true
        end
      end
      if any then
        local r = {
          id = recipeID,
          name = (type(info) == "table" and plain(info.name)) or plain(schematic.name),
          makes = plain(schematic.outputItemID),
          r = reagents,
        }
        if type(info) == "table" then
          r.learned = info.learned and true or false
          r.diff = difficultyName(plain(info.relativeDifficulty))
          -- Skill at which the recipe turns grey, when this client provides it.
          local trivial = plain(info.maxTrivialLevel)
          if type(trivial) == "number" and trivial > 0 then r.trivial = trivial end
          if not sample and info.learned then
            -- One recipe's plain fields, kept so the page can show what this client offers.
            sample = {}
            for k, v in pairs(info) do
              local kind = type(v)
              if type(k) == "string" and (kind == "number" or kind == "string" or kind == "boolean") and plain(v) ~= nil then
                sample[k] = v
              end
            end
          end
        end
        list[#list + 1] = r
      end
    end
  end
  if #list == 0 then return end
  C.recipes = C.recipes or {}
  C.recipes[profName] = {
    updated = time(),
    rank = type(base) == "table" and plain(base.skillLevel) or nil,
    max = type(base) == "table" and plain(base.maxSkillLevel) or nil,
    list = list,
    sample = sample,
  }
end

local function requestRecipeScan()
  if recipeQueued then return end
  recipeQueued = true
  C_Timer.After(1, scanRecipes)
end

---------------------------------------------------------------------------
-- Full scan
---------------------------------------------------------------------------

-- Which addon wrote the data: the version from the manifest, and the build stamp from Build.lua, which the
-- BagBoard helper writes when it installs the addon. The page compares the stamp with the installed addon to
-- tell whether a character's data is from an older addon.
local function addonVersion()
  local get = (C_AddOns and C_AddOns.GetAddOnMetadata) or GetAddOnMetadata
  local version = get and plain(try(get, ADDON, "Version")) or nil
  local build = rawget(_G, "BagBoardBuild")
  return type(version) == "string" and version or nil, type(build) == "string" and build or nil
end

local function scan()
  scanQueued = false
  if not C then return end
  pendingItems = false
  local seen = {}

  local bags, total, free = countContainers(bagIDs(), seen)
  -- The backpack always has slots. None reported means the client has no character data right now:
  -- seen at logout, where bags, money, skills and quest progress all came back empty. Keep the last scan.
  if total == 0 then return end
  C.bags, C.slots, C.free = bags, total, free

  if bankOpen then
    local bank, bankTotal, bankFree = countContainers(bankIDs(), seen)
    C.bank, C.bankSlots, C.bankFree, C.bankUpdated = bank, bankTotal, bankFree, time()
  end

  C.equipped = scanEquipped(seen)

  local old = C.items or {}
  local items = {}
  local function add(counts)
    for itemID in pairs(counts or {}) do
      if not items[itemID] then
        local s = seen[itemID]
        local was = old[itemID] or (type(C.bankItems) == "table" and C.bankItems[itemID])
        if not s and type(was) == "table" then
          -- Bank item while the bank is closed: keep what was seen at the bank.
          s = { link = was.link, bound = was.bound, questItem = was.questItem }
        end
        items[itemID] = describeItem(itemID, s)
      end
    end
  end
  add(C.bags)
  add(C.bank)
  add(C.equipped)
  -- Worn gear that binds when picked up or equipped is bound by now.
  for itemID in pairs(C.equipped) do
    local item = items[itemID]
    if item and (item.bind == 1 or item.bind == 2) then item.bound = true end
  end
  C.items = items
  if bankOpen then
    local bankItems = {}
    for itemID in pairs(C.bank or {}) do bankItems[itemID] = items[itemID] end
    C.bankItems = bankItems
    stampUnit("bank")
  end

  C.questLog = scanQuestLog()
  C.skills = scanSkills()
  local ok, talents = pcall(scanTalents)
  if ok and talents then C.talents = talents end      -- otherwise keep the last good one
  C.level = UnitLevel("player")
  C.money = plain(GetMoney and GetMoney())
  C.questie = indexState
  C.auctionator = auctionatorAPI() and true or false
  C.addonVersion, C.addonBuild = addonVersion()
  C.updated = time()
  stampUnit("char")

  if pendingItems then requestScan(2) end
end

function requestScan(delay)
  if scanQueued then return end
  scanQueued = true
  C_Timer.After(delay or 0.5, function()
    local ok, err = pcall(scan)
    if not ok then
      scanQueued = false
      if DB then DB.lastError = tostring(err) end
    end
  end)
end

---------------------------------------------------------------------------
-- Sync button and slash command
---------------------------------------------------------------------------

local button

local function sync()
  if InCombatLockdown and InCombatLockdown() then
    out("not in combat. Sync again after the fight.")
    return
  end
  pcall(scan)
  pcall(scanPrices)
  -- An open profession window is read a second after it opens; reading it here too keeps a quick sync from missing it.
  pcall(scanRecipes)
  ReloadUI()
end

local function makeButton()
  if button then return button end
  button = CreateFrame("Button", "BagBoardSyncButton", UIParent, "UIPanelButtonTemplate")
  button:SetSize(86, 22)
  button:SetText("BagBoard")
  button:SetMovable(true)
  button:SetClampedToScreen(true)
  button:RegisterForDrag("LeftButton")
  button:RegisterForClicks("LeftButtonUp")
  button:SetScript("OnDragStart", function(self)
    if IsShiftKeyDown() then self:StartMoving() end
  end)
  button:SetScript("OnDragStop", function(self)
    self:StopMovingOrSizing()
    local point, _, relPoint, x, y = self:GetPoint(1)
    DB.button = { point = point, relPoint = relPoint, x = x, y = y }
  end)
  button:SetScript("OnClick", sync)
  button:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_TOP")
    GameTooltip:AddLine("BagBoard")
    GameTooltip:AddLine("Click: save and reload, the page updates.", 1, 1, 1)
    GameTooltip:AddLine("Shift-drag: move this button.", 1, 1, 1)
    GameTooltip:AddLine("/bb hide: hide this button.", 1, 1, 1)
    GameTooltip:Show()
  end)
  button:SetScript("OnLeave", function() GameTooltip:Hide() end)
  local p = DB.button
  if type(p) == "table" and p.point then
    button:SetPoint(p.point, UIParent, p.relPoint or p.point, p.x or 0, p.y or 0)
  else
    button:SetPoint("BOTTOMRIGHT", UIParent, "BOTTOMRIGHT", -260, 6)
  end
  return button
end

---------------------------------------------------------------------------
-- Tooltip: your decision and remark from the BagBoard page
---------------------------------------------------------------------------

-- BagBoardNotes comes from Notes.lua, which the BagBoard helper rewrites whenever you
-- change a note on the page. The game reads it at login and on /reload.
local DECISION = {
  keep = { "Keep", 0.49, 0.81, 0.42 },
  forever = { "Keep forever", 0.60, 0.60, 0.60 },
  auction = { "Auction", 0.94, 0.75, 0.35 },
  toss = { "Merchant", 0.91, 0.86, 0.35 },       -- stored as "toss"; "Destroy" where no merchant buys it (noValue())
  twink = { "Twink", 0.44, 0.70, 0.88 },
  craft = { "Craft", 0.73, 0.58, 0.91 },        -- with "c", the name of what it is made into
}

-- How many of an item the character has, bags and bank.
local function haveCount(itemID, bagsOnly)
  local get = (C_Item and C_Item.GetItemCount) or GetItemCount
  local n = plain(try(get, itemID, not bagsOnly))
  return type(n) == "number" and n or nil
end

-- What to do with what is beyond the amount: the line under the decision, in the rest's colour.
local SELL = { auction = { "Sell %d as Auction", 0.94, 0.75, 0.35 }, toss = { "Sell %d at Merchant", 0.91, 0.86, 0.35 } }
local SELL_UNKNOWN = { "Sell %d, unknown price", 0.85, 0.85, 0.85 }     -- the helper knows no price for the rest
local DESTROY = { "Destroy", 0.88, 0.41, 0.35 }

-- Items no merchant buys: "toss" on them means destroying them by hand.
local function noValue(itemID)
  local price = select(11, try(C_Item and C_Item.GetItemInfo or GetItemInfo, itemID))
  return type(plain(price)) == "number" and price == 0
end

-- A dish without a note of its own (cooked since the last /reload): who eats it, from the note of a material
-- that is cooked into it (f.dish), so that it shows at once.
local function cookedNote(itemID)
  local notes = myNotes()
  for _, other in pairs(type(notes) == "table" and notes or {}) do
    local f = type(other) == "table" and other.f
    if type(f) == "table" and f.dish == itemID and type(f.eat) == "table" then
      return { f = { eat = f.eat } }
    end
  end
  return nil
end

local function addNoteLines(tooltip, itemID)
  if type(itemID) ~= "number" then return end
  local note = noteFor(itemID) or cookedNote(itemID)
  if type(note) ~= "table" then return end
  local d = DECISION[note.d]
  if note.d == "toss" and noValue(itemID) then d = DESTROY end
  local r = type(note.r) == "string" and note.r ~= "" and note.r or nil
  local n = type(note.n) == "string" and note.n ~= "" and note.n or nil
  -- The food plan (from the helper, f = { craft = dish, learned, eat = { { name, levels to go, is it me } } }) takes
  -- the place of a Keep, Send or Craft line: what to cook, then who eats it.
  local food = type(note.f) == "table" and (not note.d or note.d == "keep" or note.d == "twink" or note.d == "craft") and note.f or nil
  if not (d or r or n or food) then return end
  tooltip:AddLine("BagBoard", 0.4, 0.8, 1)      -- a heading of its own, in the colour of the addon's chat messages
  if d then
    -- The amount goes into the line only where it is less than what bags and bank hold.
    local have = haveCount(itemID)
    local k = type(note.k) == "number" and have and note.k < have and note.k or nil
    local num = k and (" " .. k) or ""
    local label = d[1] .. num
    if note.d == "forever" then label = "Keep" .. num .. " forever" end
    if note.d == "twink" and type(note.t) == "string" and note.t ~= "" then label = "Send" .. num .. " to " .. note.t end
    if note.d == "craft" and type(note.c) == "string" and note.c ~= "" then label = "Craft" .. num .. " " .. note.c end
    -- In the order of acting: first what becomes of the rest beyond that amount (sold or destroyed now), then the
    -- decision for what stays.
    local rest = k and have - k or 0
    local sell = rest > 0 and (SELL[note.s] or SELL_UNKNOWN)
    if sell and note.s == "toss" and noValue(itemID) then sell = { "Destroy %d", DESTROY[2], DESTROY[3], DESTROY[4] } end
    if sell then tooltip:AddLine(sell[1]:format(rest), sell[2], sell[3], sell[4]) end
    if not food then tooltip:AddLine(label, d[2], d[3], d[4]) end
  end
  if food then
    if type(food.craft) == "string" then
      local c = DECISION.craft
      tooltip:AddLine("Craft " .. food.craft .. (food.learned and "" or " (recipe not learned)"), c[2], c[3], c[4])
    end
    for _, e in ipairs(type(food.eat) == "table" and food.eat or {}) do
      if type(e) == "table" and type(e[1]) == "string" then
        local later = type(e[2]) == "number" and e[2] > 0 and (" (in " .. e[2] .. " lvl)") or ""
        local c = e[3] and DECISION.keep or DECISION.twink
        tooltip:AddLine((e[3] and "Keep to Consume" or ("Send to " .. e[1])) .. later, c[2], c[3], c[4])
      end
    end
  end
  if r then tooltip:AddLine(r, 0.91, 0.88, 0.83, true) end
  if n then tooltip:AddLine(n, 0.6, 0.6, 0.6, true) end       -- the helper's rules: skill-ups and food, in grey
  tooltip:Show()
end

local function onTooltipItem(tooltip, data)
  if tooltip ~= GameTooltip and tooltip ~= ItemRefTooltip then return end
  local itemID = type(data) == "table" and plain(data.id) or nil
  if not itemID and tooltip.GetItem then
    local _, link = try(tooltip.GetItem, tooltip)
    link = plain(link)
    itemID = linkID(link)
  end
  if itemID then addNoteLines(tooltip, itemID) end
end

local function hookTooltips()
  local guarded = function(tooltip, data) pcall(onTooltipItem, tooltip, data) end
  if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType
     and Enum.TooltipDataType.Item then
    TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, guarded)
  else
    for _, tooltip in ipairs({ GameTooltip, ItemRefTooltip }) do
      if tooltip and tooltip.HookScript then pcall(tooltip.HookScript, tooltip, "OnTooltipSetItem", guarded) end
    end
  end
end

---------------------------------------------------------------------------
-- Auctionator's selling tab: a badge on each item, and the amount to post
---------------------------------------------------------------------------

-- How many of an item go to the auction house now, from its note: everything for Auction; for Keep, Twink and Craft with
-- an amount what is carried beyond it (bags and bank) where that rest goes to auction or has no known price;
-- 0 for everything else that has a decision (kept, sent, crafted, or sold to a merchant). nil: no decision.
-- "all" stands for everything in the bags.
local function auctionAmount(itemID)
  local note = noteFor(itemID)
  if type(note) ~= "table" or not DECISION[note.d] then return nil end
  if note.d == "auction" then return "all" end
  if (note.d == "keep" or note.d == "twink" or note.d == "craft") and type(note.k) == "number" and note.s ~= "toss" then
    local have = haveCount(itemID)
    return have and math.max(0, have - note.k) or 0
  end
  return 0
end

local function itemIDOf(info)
  if type(info) ~= "table" then return nil end
  local key = type(info.itemKey) == "table" and plain(info.itemKey.itemID)
  if type(key) == "number" then return key end
  local id = plain(info.itemID)
  if type(id) == "number" then return id end
  local link = plain(info.itemLink)
  return linkID(link)
end

-- The badge: a gold coin where the item goes to auction (with the number where it is only part of what is
-- carried), a red cross where it does not; nothing for items without a decision.
local function setBadge(button, info)
  local amount = info and auctionAmount(itemIDOf(info))
  if not button.bagboardBadge then
    if amount == nil then return end
    local icon = button:CreateTexture(nil, "OVERLAY", nil, 7)
    icon:SetSize(14, 14)
    icon:SetPoint("TOPLEFT", button, "TOPLEFT", 1, -1)
    local text = button:CreateFontString(nil, "OVERLAY", "NumberFontNormalSmall")
    text:SetPoint("LEFT", icon, "RIGHT", 1, 0)
    text:SetTextColor(0.94, 0.75, 0.35)
    button.bagboardBadge, button.bagboardCount = icon, text
  end
  local icon, text = button.bagboardBadge, button.bagboardCount
  if amount == nil then
    icon:Hide(); text:Hide()
    return
  end
  icon:SetTexture(amount == 0 and "Interface\\Buttons\\UI-GroupLoot-Pass-Up" or "Interface\\MoneyFrame\\UI-GoldIcon")
  icon:Show()
  local count = plain(info.itemCount)
  text:SetText(type(amount) == "number" and amount > 0 and type(count) == "number" and amount < count and tostring(amount) or "")
  text:Show()
end

-- After Auctionator has filled in the quantity for the item picked: the amount from the note, at most what can be
-- posted (Auctionator's limit: the bags, not the bank).
local function setQuantity(sale)
  local field = sale.Quantity
  local amount = auctionAmount(itemIDOf(sale.itemInfo))
  -- Nothing to auction (kept, sent, crafted...): Auctionator's own quantity stays; the badge's cross is the warning,
  -- posting is never hindered.
  if amount == nil or amount == 0 or type(field) ~= "table" or type(field.SetNumber) ~= "function" then return end
  local limit = type(sale.GetPostLimit) == "function" and plain(sale:GetPostLimit()) or nil
  if amount == "all" then
    if limit then field:SetNumber(limit) end
  else
    field:SetNumber(limit and math.min(amount, limit) or amount)
  end
end

-- Auctionator's frames copy these functions when the auction house opens, so they are hooked at login. Neither is
-- one of Auctionator's public functions: an update may rename them, and then nothing happens here.
local function hookAuctionator()
  local sale, item = _G.AuctionatorSaleItemMixin, _G.AuctionatorGroupsViewItemMixin
  if type(sale) == "table" and type(sale.SetQuantity) == "function" then
    hooksecurefunc(sale, "SetQuantity", function(self) pcall(setQuantity, self) end)
  end
  if type(item) == "table" and type(item.SetItemInfo) == "function" then
    hooksecurefunc(item, "SetItemInfo", function(self, info) pcall(setBadge, self, info) end)
  end
end

---------------------------------------------------------------------------
-- Auction house events (docs/stream.md, "Records"): post, cancel and ahbuy (its mail, ahsold, ahexpired and ahwon,
-- is the mail module's). Gold in copper. Never another player's name: the owned auctions' and the listings' bidder
-- are never read into anything kept.
---------------------------------------------------------------------------

-- A module (see "Modules" above travel); auctionHouse.hook runs at PLAYER_LOGIN. The auction house's mail is the
-- mail module's (below).
local auctionHouse = (function()
local DURATION_HOURS = { 12, 24, 48 }            -- the post functions' duration index

local function maxStack(itemID)
  return select(8, try(C_Item and C_Item.GetItemInfo or GetItemInfo, itemID))
end

-- Posting. A hook on each post function notes the post (item and deposit read while the location still holds the
-- item); it is recorded when the auction house says it created the auction (AUCTION_HOUSE_AUCTION_CREATED), when
-- Auctionator's "auction created" message comes (right after its own call of a post function), or else POST_WAIT
-- seconds later. A confirmation (ConfirmPostItem / ConfirmPostCommodity) of the same post is the same post.
local POST_WAIT, POST_SAME = 5, 60
local posts = {}                 -- noted posts, oldest first: { fields, sig, recorded, t }
local function recordPost(p)
  if p.recorded then return end
  p.recorded, p.t = true, gameTime()
  recordEvent("post", p.fields)
end
local function notePost(confirm, loc, duration, quantity, bid, buyout, commodity)
  local item = plain(try(C_Item.GetItemID, loc)) or linkID(try(C_Item.GetItemLink, loc))
  duration, quantity = plain(duration), plain(quantity)
  if type(item) ~= "number" or type(quantity) ~= "number" then return end
  local deposit = commodity and try(C_AuctionHouse.CalculateCommodityDeposit, item, duration, quantity)
    or not commodity and try(C_AuctionHouse.CalculateItemDeposit, loc, duration, quantity)
  local fields = { item = item, count = quantity, bid = positive(bid), buyout = positive(buyout),
    duration = DURATION_HOURS[duration], deposit = plain(deposit) }
  local sig = table.concat({ item, quantity, tostring(fields.bid), tostring(fields.buyout), tostring(duration) }, ":")
  local now = gameTime()
  for i = #posts, 1, -1 do
    if now - posts[i].t > POST_SAME then table.remove(posts, i) end
  end
  if confirm then
    for _, p in ipairs(posts) do
      if p.sig == sig then p.t = now; return end
    end
  end
  local p = { fields = fields, sig = sig, t = now }
  posts[#posts + 1] = p
  later(POST_WAIT, function() recordPost(p) end)
end
alsoOn("AUCTION_HOUSE_AUCTION_CREATED", function()
  for _, p in ipairs(posts) do
    if not p.recorded then recordPost(p); return end
  end
end)
-- Auctionator's message: { itemLink, quantity, buyoutAmount (per piece for a commodity), bidAmount }.
local function auctionatorPosted(data)
  if type(data) ~= "table" then return end
  local item, quantity = linkID(data.itemLink), plain(data.quantity)
  if type(item) ~= "number" or type(quantity) ~= "number" then return end
  for _, p in ipairs(posts) do
    if not p.recorded and p.fields.item == item and p.fields.count == quantity then recordPost(p); return end
  end
  local buyout, bid = positive(data.buyoutAmount), positive(data.bidAmount)
  if buyout and not bid and (maxStack(item) or 1) > 1 then buyout = buyout * quantity end
  recordEvent("post", { item = item, count = quantity, bid = bid, buyout = buyout })
end
local auctionatorListening = false
local function listenToAuctionator()
  local a = _G.Auctionator
  local bus = type(a) == "table" and a.EventBus
  local created = type(a) == "table" and type(a.Selling) == "table" and type(a.Selling.Events) == "table"
    and a.Selling.Events.AuctionCreated
  if auctionatorListening or type(bus) ~= "table" or type(bus.Register) ~= "function" or type(created) ~= "string" then
    return
  end
  local listener = { ReceiveEvent = function(_, event, data)
    if event == created then pcall(auctionatorPosted, data) end
  end }
  bus:Register(listener, { created })
  auctionatorListening = true
end

-- Cancelling. The hook on CancelAuction notes what the auction was (from the owned auctions, while they still list
-- it) and the fee; AUCTION_CANCELED records it, once per auction.
local cancels = {}               -- auctionID -> fields
local function noteCancel(auctionID)
  auctionID = plain(auctionID)
  if type(auctionID) ~= "number" then return end
  local fields = { auction = auctionID, cost = positive(try(C_AuctionHouse.GetCancelCost, auctionID)) }
  for i = 1, plain(try(C_AuctionHouse.GetNumOwnedAuctions)) or 0 do
    local a = try(C_AuctionHouse.GetOwnedAuctionInfo, i)
    if type(a) == "table" and plain(a.auctionID) == auctionID then
      fields.item = itemIDOf(a)
      fields.count = plain(a.quantity)
      fields.bid, fields.buyout = positive(a.bidAmount), positive(a.buyoutAmount)
      break
    end
  end
  cancels[auctionID] = fields
end
alsoOn("AUCTION_CANCELED", function(auctionID)
  auctionID = plain(auctionID)
  local fields = cancels[auctionID]
  if not fields then return end
  cancels[auctionID] = nil
  recordEvent("cancel", fields)
end)

-- Buying. An item auction is bought out with PlaceBid (a bid at least the buyout), a commodity with
-- StartCommoditiesPurchase, its price quote (COMMODITY_PRICE_UPDATED) and ConfirmCommoditiesPurchase. Clients differ
-- in which purchase messages they send: AUCTION_HOUSE_PURCHASE_COMPLETED (auction) or ITEM_PURCHASED (item) for an
-- item, COMMODITY_PURCHASE_SUCCEEDED or COMMODITY_PURCHASED (item, count) for a commodity. The first one that comes
-- records the purchase; the other one of the pair, if it comes, then finds it counted (twins).
local buys = {}                  -- waiting item purchases, oldest first: { fields }
local quote, commodity           -- the commodity purchase being priced, and the one confirmed
local twins = {}                 -- message name -> key -> how many twin messages are still to come
local function expectTwin(message, key)
  twins[message] = twins[message] or {}
  twins[message][key] = (twins[message][key] or 0) + 1
end
local function isTwin(message, key)
  local n = twins[message] and twins[message][key]
  if not n or n <= 0 then return false end
  twins[message][key] = n - 1
  return true
end
local function noteBid(auctionID, amount)
  auctionID, amount = plain(auctionID), plain(amount)
  local a = try(C_AuctionHouse.GetAuctionInfoByID, auctionID)
  if type(a) ~= "table" or type(amount) ~= "number" then return end
  local buyout = positive(a.buyoutAmount)
  if not buyout or amount < buyout then return end       -- a bid, not a purchase
  local count = plain(a.quantity)
  buys[#buys + 1] = { auction = auctionID, item = itemIDOf(a), count = type(count) == "number" and count or 1,
    price = amount }
end
local function bought(i)
  local fields = table.remove(buys, i)
  recordEvent("ahbuy", fields)
  return fields
end
alsoOn("AUCTION_HOUSE_PURCHASE_COMPLETED", function(auctionID)
  auctionID = plain(auctionID)
  if isTwin("AUCTION_HOUSE_PURCHASE_COMPLETED", auctionID) then return end
  for i, b in ipairs(buys) do
    if b.auction == auctionID then
      local fields = bought(i)
      if fields.item then expectTwin("ITEM_PURCHASED", fields.item) end
      return
    end
  end
end)
alsoOn("ITEM_PURCHASED", function(itemID)
  itemID = plain(itemID)
  if isTwin("ITEM_PURCHASED", itemID) then return end
  for i, b in ipairs(buys) do
    if b.item == itemID then
      expectTwin("AUCTION_HOUSE_PURCHASE_COMPLETED", bought(i).auction)
      return
    end
  end
end)
local function noteCommodity(itemID, quantity)
  itemID, quantity = plain(itemID), plain(quantity)
  if type(itemID) ~= "number" or type(quantity) ~= "number" then return end
  quote = { item = itemID, count = quantity }
end
alsoOn("COMMODITY_PRICE_UPDATED", function(unitPrice, totalPrice)
  if quote then quote.price = positive(totalPrice) end
end)
local function confirmCommodity(itemID, quantity)
  itemID, quantity = plain(itemID), plain(quantity)
  if not (quote and quote.item == itemID) then quote = { item = itemID } end
  quote.count = type(quantity) == "number" and quantity or quote.count
  commodity, quote = quote, nil
end
local function commodityBought(count)
  local fields = commodity
  commodity = nil
  if type(count) == "number" and count > 0 and count ~= fields.count then
    if fields.price and fields.count and fields.count > 0 then fields.price = math.floor(fields.price * count / fields.count + 0.5) end
    fields.count = count
  end
  recordEvent("ahbuy", fields)
  return fields
end
alsoOn("COMMODITY_PURCHASE_SUCCEEDED", function()
  if isTwin("COMMODITY_PURCHASE_SUCCEEDED", 0) or not commodity then return end
  expectTwin("COMMODITY_PURCHASED", commodityBought().item)
end)
alsoOn("COMMODITY_PURCHASED", function(itemID, quantity)
  itemID = plain(itemID)
  if isTwin("COMMODITY_PURCHASED", itemID) or not (commodity and commodity.item == itemID) then return end
  commodityBought(plain(quantity))
  expectTwin("COMMODITY_PURCHASE_SUCCEEDED", 0)
end)
alsoOn("COMMODITY_PURCHASE_FAILED", function() commodity = nil end)

local function hookAuctionHouse()
  local ah = _G.C_AuctionHouse
  if type(ah) ~= "table" then return end
  local function hook(name, fn)
    if type(ah[name]) == "function" then hooksecurefunc(ah, name, function(...) pcall(fn, ...) end) end
  end
  hook("PostItem", function(loc, d, q, bid, buyout) notePost(false, loc, d, q, bid, buyout, false) end)
  hook("ConfirmPostItem", function(loc, d, q, bid, buyout) notePost(true, loc, d, q, bid, buyout, false) end)
  hook("PostCommodity", function(loc, d, q, unit) notePost(false, loc, d, q, nil, (plain(unit) or 0) * (plain(q) or 0), true) end)
  hook("ConfirmPostCommodity", function(loc, d, q, unit) notePost(true, loc, d, q, nil, (plain(unit) or 0) * (plain(q) or 0), true) end)
  hook("CancelAuction", noteCancel)
  hook("PlaceBid", noteBid)
  hook("StartCommoditiesPurchase", noteCommodity)
  hook("ConfirmCommoditiesPurchase", confirmCommodity)
  pcall(listenToAuctionator)
end
alsoOn("AUCTION_HOUSE_SHOW", function()
  pcall(listenToAuctionator)
  buys, quote, commodity, twins = {}, nil, nil, {}
end)

  return { hook = hookAuctionHouse }
end)()

---------------------------------------------------------------------------
-- Changing a decision in game: Alt+click on an item, or /bb keep and so on
---------------------------------------------------------------------------

-- The player only decides to get rid of an item ("Sell"); where it goes is worked out from the prices, as the
-- helper does: the auction house when it brings clearly more after its 5% cut (10c and 20% more), otherwise a
-- merchant. The helper looks again with the market prices too after the next /reload.
local DECISION_ORDER = { "keep", "forever", "sell", "twink" }

local function sellRoute(itemID, link)
  local merchant = select(11, try(C_Item and C_Item.GetItemInfo or GetItemInfo, itemID))
  merchant = type(plain(merchant)) == "number" and merchant or 0
  local auction = auctionPrice(itemID, link)
  if auction and auction * 0.95 >= merchant + math.max(10, merchant * 0.2) then return "auction" end
  return merchant > 0 and "toss" or "auction"
end

local function setDecision(itemID, link, decision)
  local edits = myEdits(true)
  if not edits or type(itemID) ~= "number" then return end
  local now = noteFor(itemID)
  if (now and now.d or "") == decision then return end
  local at = time()
  edits[itemID] = { d = decision, at = at }
  emit("edit", { id = itemID, d = decision, at = at })
  local streamed = canLog()
  out((link or ("item " .. itemID)) .. ": " .. (decision == "" and "no decision" or DECISION[decision][1])
    .. (streamed and ". The page gets it in a few seconds." or ". The page gets it at the next /reload or logout."))
end

local function decisionMenu(itemID, link)
  if not (MenuUtil and MenuUtil.CreateContextMenu) then return false end
  return pcall(MenuUtil.CreateContextMenu, UIParent, function(_, root)
    root:CreateTitle("BagBoard: " .. (link or ("item " .. itemID)))
    local chosen = function(d)
      local now = noteFor(itemID)
      now = now and now.d or ""
      return now == d or (d == "sell" and (now == "auction" or now == "toss"))
    end
    local choose = function(d) setDecision(itemID, link, d == "sell" and sellRoute(itemID, link) or d) end
    for _, d in ipairs(DECISION_ORDER) do
      root:CreateRadio(d == "sell" and "Sell (auction house or merchant)" or DECISION[d][1], chosen, choose, d)
    end
    root:CreateRadio("No decision", chosen, choose, "")
  end)
end

-- The game calls this for every click on an item with a modifier key held. Alt alone is not used by the game.
local function onModifiedItemClick(link)
  if not (IsAltKeyDown and IsAltKeyDown()) or (IsShiftKeyDown and IsShiftKeyDown()) or (IsControlKeyDown and IsControlKeyDown()) then return end
  link = plain(link)
  local itemID = linkID(link)
  if itemID and not decisionMenu(itemID, link) then
    out("no menu on this client. Point at the item and type /bb keep, forever, sell, twink or clear.")
  end
end

-- For /bb keep and the like: the item linked behind the command, otherwise the one under the mouse.
local function commandItem(rest)
  local id = linkID(rest)
  if id then return id, rest:match("(|c.-|h|r)") end
  local link
  if TooltipUtil and TooltipUtil.GetDisplayedItem then _, link = try(TooltipUtil.GetDisplayedItem, GameTooltip) end
  if not link and GameTooltip and GameTooltip.GetItem then _, link = try(GameTooltip.GetItem, GameTooltip) end
  link = plain(link)
  id = linkID(link)
  return id, link
end

---------------------------------------------------------------------------
-- Sell guard: selling something marked Keep is undone, then a dialog asks
---------------------------------------------------------------------------

-- An addon cannot stop a sale before it happens without breaking item clicks. So this watches the merchant's
-- buyback list: when an item marked Keep, Keep forever, Twink or Auction turns up there, it is bought back at once and a
-- dialog asks: "Sell it" sells it again and lets that item be sold until the merchant window closes, "Sell and
-- unmark" also removes the decision for good, "Keep it" leaves it in the bags. /bb guard switches it off.
local GUARDED = { keep = true, forever = true, twink = true, auction = true, craft = true }
local merchantOpen = false
local buyback = nil              -- the buyback list as last seen: { "itemID:count", ... }; nil before the first look
local sellAllowed = {}           -- itemID -> true, until the merchant window closes

-- What the autosell and the guard counted, for finding out why a sale of the rest beyond a Keep amount was
-- undone (Dec 2026): the last 60 entries in BagBoardDB.sellLog, read after a /reload.
local function logSale(entry)
  if not DB then return end
  if type(DB.sellLog) ~= "table" then DB.sellLog = {} end
  entry.at = time()
  entry.gt = math.floor(gameTime() * 1000)
  table.insert(DB.sellLog, entry)
  while #DB.sellLog > 60 do table.remove(DB.sellLog, 1) end
end

local function buybackList()
  local n = plain(try(GetNumBuybackItems))
  if type(n) ~= "number" then return nil end
  local sigs, ids, links, counts, prices = {}, {}, {}, {}, {}
  for i = 1, n do
    local link = plain(try(GetBuybackItemLink, i))
    local id = linkID(link)
    if not id and C_MerchantFrame then id = plain(try(C_MerchantFrame.GetBuybackItemID, i)) end
    local _, _, price, count = try(GetBuybackItemInfo, i)
    ids[i] = type(id) == "number" and id or 0
    links[i] = type(link) == "string" and link or false
    counts[i] = type(plain(count)) == "number" and count or false
    prices[i] = type(plain(price)) == "number" and price or false
    sigs[i] = ids[i] .. ":" .. tostring(plain(count))
  end
  return sigs, ids, links, counts, prices
end

-- Merchant events (docs/stream.md, "Records"): buy, sell, buyback and repair, each with the merchant's NPC ID and
-- name (npc, name). Sales and buybacks are seen in the buyback list, as the sell guard watches it: an entry new
-- at its end is a sale (one per stack, money: what the merchant paid), an entry gone from it was bought back. What
-- the addon sells or buys back itself says why: "toss" (the automatic selling of Toss items), "guard" (the sell
-- guard's buyback and its resale after "Sell it"). Purchases and repairs come from hooks on BuyMerchantItem and
-- RepairAllItems.
local merchantWho = nil          -- { npc, name } of the merchant whose window is open
local buybackSeen = nil          -- the buyback list as last seen: { ids, counts, prices }, for what was bought back
local selling = { toss = {}, guard = {} }    -- why -> itemID -> stacks the addon is selling just now
local guardTaking = {}           -- itemID -> stacks the sell guard is buying back just now

local function noteMerchant()
  local npc = merchantNpc()
  local name = npc and plain(try(UnitName, "npc"))
  merchantWho = npc and { npc = npc, name = type(name) == "string" and name or nil } or nil
end
local function merchantFields(fields)
  if merchantWho then fields.npc, fields.name = merchantWho.npc, merchantWho.name end
  return fields
end
local function mark(marks, id, by)
  marks[id] = (marks[id] or 0) + by
  if marks[id] <= 0 then marks[id] = nil end
end
local function takeMark(marks, id)
  if not marks[id] then return false end
  mark(marks, id, -1)
  return true
end
local function entryFields(id, count, money, moneyField, marks, why)
  local fields = { item = id ~= 0 and id or nil, count = count or nil, why = marks and takeMark(marks, id) and why or nil }
  fields[moneyField] = money or nil
  return merchantFields(fields)
end
local function recordSale(id, count, money)
  local why = (takeMark(selling.toss, id) and "toss") or (takeMark(selling.guard, id) and "guard") or nil
  local fields = entryFields(id, count, money, "money")
  fields.why = why
  recordEvent("sell", fields)
end
-- The list is shorter than before: what is missing was bought back. Nothing is recorded when the rest of the list
-- does not match the old one in order (something else changed as well).
local function recordBuybacks(old, was, sigs)
  if not was then return end
  local j, gone = 1, {}
  for i = 1, #old do
    if sigs[j] == old[i] then j = j + 1 else gone[#gone + 1] = i end
  end
  if j ~= #sigs + 1 then return end
  for _, i in ipairs(gone) do
    recordEvent("buyback", entryFields(was.ids[i], was.counts[i], was.prices[i], "price", guardTaking, "guard"))
  end
end
local function noteBuy(index, quantity)
  if not merchantOpen then return end
  index, quantity = plain(index), plain(quantity)
  local id = plain(try(GetMerchantItemID, index))
  if type(id) ~= "number" then return end
  local price, stack, extended
  local info = C_MerchantFrame and try(C_MerchantFrame.GetItemInfo, index)
  if type(info) == "table" then
    price, stack, extended = plain(info.price), plain(info.stackCount), plain(info.hasExtendedCost)
  else
    local _, _, p, q, _, _, _, e = try(GetMerchantItemInfo, index)
    price, stack, extended = plain(p), plain(q), plain(e)
  end
  stack = type(stack) == "number" and stack > 0 and stack or 1
  local count = type(quantity) == "number" and quantity > 0 and quantity or stack
  local cost = type(price) == "number" and math.floor(price * count / stack + 0.5) or nil
  local money = plain(try(GetMoney))
  if cost and type(money) == "number" and cost > money then return end       -- the client refuses it
  local costs
  if extended then
    for k = 1, plain(try(GetMerchantItemCostInfo, index)) or 0 do
      local _, value, link = try(GetMerchantItemCostItem, index, k)
      value, link = plain(value), plain(link)
      if type(value) == "number" and type(link) == "string" then
        local currency, item = tonumber(link:match("currency:(%d+)")), linkID(link)
        costs = costs or {}
        costs[#costs + 1] = { currency = currency, item = item, count = math.floor(value * count / stack + 0.5) }
      end
    end
  end
  recordEvent("buy", merchantFields({ item = id, count = count, price = cost, costs = costs }))
end
local function noteRepair(guild)
  if not merchantOpen then return end
  local cost, can = try(GetRepairAllCost)
  cost, guild = plain(cost), plain(guild) and true or nil
  if type(cost) ~= "number" or cost <= 0 or plain(can) == false then return end
  local money = plain(try(GetMoney))
  if not guild and type(money) == "number" and cost > money then return end
  recordEvent("repair", merchantFields({ cost = cost, guild = guild }))
end
local function hookMerchant()
  if type(BuyMerchantItem) == "function" then
    hooksecurefunc("BuyMerchantItem", function(index, quantity) pcall(noteBuy, index, quantity) end)
  end
  if type(RepairAllItems) == "function" then
    hooksecurefunc("RepairAllItems", function(guild) pcall(noteRepair, guild) end)
  end
end

-- Sells the stack that was just bought back: the one of that size, or the item's only stack. When it cannot be
-- told apart or the client does not let an addon do it, the player sells it by hand; that is allowed now.
local function sellAgain(data)
  sellAllowed[data.id] = true
  local use = C_Container and C_Container.UseContainerItem
  local stacks, exact = {}, nil
  if merchantOpen and type(use) == "function" then
    for _, bag in ipairs(bagIDs()) do
      for slot = 1, try(C_Container.GetContainerNumSlots, bag) or 0 do
        local info = try(C_Container.GetContainerItemInfo, bag, slot)
        if type(info) == "table" and plain(info.itemID) == data.id and not plain(info.isLocked) then
          local stack = { bag, slot }
          stacks[#stacks + 1] = stack
          if not exact and data.count and plain(info.stackCount) == data.count then exact = stack end
        end
      end
    end
  end
  local stack = exact or (#stacks == 1 and stacks[1]) or nil
  if stack then mark(selling.guard, data.id, 1) end
  local sold = stack and pcall(use, stack[1], stack[2])
  if stack and not sold then mark(selling.guard, data.id, -1) end
  if not sold then
    out("sell " .. data.name .. " again yourself. It is allowed until you close the merchant window.")
  end
end

local function askSell(id, link, decision, undone, count, have, keep)
  local label = DECISION[decision][1]
  if keep then label = label .. " " .. keep end          -- "Keep 227"
  local name = link or ("item " .. id)
  local left = have and (" (" .. have .. " left)") or ""
  if not undone then
    out(name .. " is marked \"" .. label .. "\" but was sold. This client offers no way to buy it back from an addon; use the merchant's buyback tab.")
    return
  end
  out(name .. " is marked \"" .. label .. "\"" .. left .. ", so the sale was undone.")
  if type(StaticPopupDialogs) ~= "table" or type(StaticPopup_Show) ~= "function" then
    out("/bb guard switches this off if you do want to sell it.")
    return
  end
  -- The game puts the third button between the other two: Sell it, Sell and unmark, Keep it. Escape keeps.
  StaticPopupDialogs["BAGBOARD_SELL_KEPT"] = StaticPopupDialogs["BAGBOARD_SELL_KEPT"] or {
    text = "BagBoard: %s is marked \"%s\", so the sale was undone.\n\nSell it after all?",
    button1 = "Sell it", button2 = "Keep it", button3 = "Sell and unmark",
    OnAccept = function(_, data)
      if type(data) == "table" then sellAgain(data) end
    end,
    OnAlt = function(_, data)
      if type(data) == "table" then
        setDecision(data.id, data.link, "")
        sellAgain(data)
      end
    end,
    timeout = 0, whileDead = true, hideOnEscape = true, multiple = true, preferredIndex = 3,
  }
  local data = { id = id, link = link, name = name, count = count or nil }
  local popup = try(StaticPopup_Show, "BAGBOARD_SELL_KEPT", name, label, data)
  if type(popup) == "table" then popup.data = data end
end

local function checkSales()
  if not merchantOpen then return end
  local sigs, ids, links, counts, prices = buybackList()
  if not sigs then return end
  local old, was = buyback, buybackSeen
  buyback, buybackSeen = sigs, { ids = ids, counts = counts, prices = prices }
  if not old then return end                      -- first look
  if #sigs < #old then                            -- something was bought back
    recordBuybacks(old, was, sigs)
    return
  end
  -- Sold items are added at the end; once the list is full the oldest drop off the front. Find how far the
  -- old list moved up: what lies behind it is newly sold.
  local shift = 0
  while shift < #old do
    local same = true
    for i = shift + 1, #old do
      if old[i] ~= sigs[i - shift] then same = false; break end
    end
    if same then break end
    shift = shift + 1
  end
  for i = #old - shift + 1, #sigs do recordSale(ids[i], counts[i], prices[i]) end
  if DB and DB.noSellGuard then return end
  for i = #sigs, #old - shift + 1, -1 do          -- last one first, so that the numbers below stay valid
    local id = ids[i]
    local note = noteFor(id)
    local have = type(note) == "table" and type(note.k) == "number" and haveCount(id)
    local undo = type(note) == "table" and GUARDED[note.d] and not sellAllowed[id] and not (have and have >= note.k)
    if type(note) == "table" and type(note.k) == "number" then
      logSale({ e = "guard", id = id, sold = counts[i] or nil, have = have or nil, bags = haveCount(id, true),
        k = note.k, undo = undo and true or false, entry = i, list = #sigs, before = #old, shift = shift })
    end
    if undo then
      local can = type(BuybackItem) == "function"
      if can then
        mark(guardTaking, id, 1)
        if not pcall(BuybackItem, i) then mark(guardTaking, id, -1) end
      end
      askSell(id, links[i], note.d, can, counts[i], have or nil, note.k)
    end
  end
end

local function guardSales()
  local ok, err = pcall(checkSales)
  if not ok and DB then DB.lastError = "sell guard: " .. tostring(err) end
end

---------------------------------------------------------------------------
-- Selling what is marked Toss when a merchant window opens
---------------------------------------------------------------------------

-- Every stack in the bags whose item is marked Toss is sold, a few per step so that the game keeps up. Items
-- without a sell price stay and are named, to be destroyed by hand. /bb autosell switches it off. The buyback
-- list holds the last twelve sold stacks only.
local SELL_BATCH = 6             -- stacks sold per step
local SELL_PAUSE = 0.3           -- seconds between steps

local function coins(copper)
  local g, s, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
  local parts = {}
  if g > 0 then parts[#parts + 1] = g .. "g" end
  if s > 0 then parts[#parts + 1] = s .. "s" end
  if c > 0 or #parts == 0 then parts[#parts + 1] = c .. "c" end
  return table.concat(parts, " ")
end

-- Sells n pieces of a bigger stack: splits them off onto the cursor and sells what the cursor holds. Returns how
-- many were sold, 0 when the game did not allow it (the pieces go back to their stack).
local function sellPart(bag, slot, n)
  local split, sellCursor = C_Container and C_Container.SplitContainerItem, _G.SellCursorItem
  if type(split) ~= "function" or type(sellCursor) ~= "function" or (CursorHasItem and CursorHasItem()) then return 0 end
  if not pcall(split, bag, slot, n) or not (CursorHasItem and CursorHasItem()) then return 0 end
  local ok = pcall(sellCursor)
  if CursorHasItem and CursorHasItem() then
    if ClearCursor then pcall(ClearCursor) end
    return 0
  end
  return ok and n or 0
end

local sellToss
sellToss = function(run)
  if not merchantOpen or (DB and DB.noAutoSell) then return end
  local use = C_Container and C_Container.UseContainerItem
  if type(use) ~= "function" then return end
  run = run or { stacks = 0, copper = 0, priced = true, tried = {}, worthless = {}, names = {}, sold = {}, left = {} }
  local step, more = 0, false
  for _, bag in ipairs(bagIDs()) do
    for slot = 1, try(C_Container.GetContainerNumSlots, bag) or 0 do
      local info = try(C_Container.GetContainerItemInfo, bag, slot)
      local id = type(info) == "table" and plain(info.itemID) or nil
      local note = id and noteFor(id)
      local where = bag .. ":" .. slot
      -- Toss, and what is beyond the amount to keep of an item whose rest is Toss: exactly that many (bags and
      -- bank less the amount, counted once at the start of the visit), whole stacks first, then part of one.
      local surplus, part = false, nil
      local stack = type(info) == "table" and plain(info.stackCount) or 1
      if type(note) == "table" and note.d ~= "toss" and note.s == "toss" and type(note.k) == "number" then
        if run.left[id] == nil then
          local have = haveCount(id)
          run.left[id] = have and math.max(0, have - note.k) or 0
          logSale({ e = "plan", id = id, have = have, bags = haveCount(id, true), k = note.k, left = run.left[id] })
        end
        local left = run.left[id]
        surplus = left >= stack
        if not surplus and left > 0 then part = left end
      end
      if part and plain(info.hasNoValue) then part = nil end     -- named below with the others nobody buys
      if part and not run.tried[where] and not plain(info.isLocked) and step < SELL_BATCH then
        run.tried[where] = true
        step = step + 1
        mark(selling.toss, id, 1)
        local n = sellPart(bag, slot, part)
        if n == 0 then mark(selling.toss, id, -1) end
        logSale({ e = "part", id = id, want = part, n = n, stack = stack })
        if n > 0 then
          run.stacks = run.stacks + 1
          run.left[id] = run.left[id] - n
          local price = plain((select(11, try(C_Item and C_Item.GetItemInfo, id))))
          if type(price) == "number" then run.copper = run.copper + price * n else run.priced = false end
        end
      elseif part and not run.tried[where] then
        more = true
      end
      if type(note) == "table" and (note.d == "toss" or surplus) and not run.tried[where] and not plain(info.isLocked) then
        local price = plain((select(11, try(C_Item and C_Item.GetItemInfo, id))))
        local link = plain(info.hyperlink) or ("item " .. id)
        if plain(info.hasNoValue) or price == 0 then
          if not run.worthless[id] then
            run.worthless[id] = true
            run.names[#run.names + 1] = link
          end
        elseif step >= SELL_BATCH then
          more = true
        else
          run.tried[where] = true          -- once per merchant visit, also when the sale did not work
          step = step + 1
          mark(selling.toss, id, 1)
          local used = pcall(use, bag, slot)
          if not used then mark(selling.toss, id, -1) end
          if surplus then logSale({ e = "stack", id = id, n = plain(info.stackCount) or 1, ok = used }) end
          if used then
            run.stacks = run.stacks + 1
            run.sold[id] = (run.sold[id] or 0) + (plain(info.stackCount) or 1)
            if run.left[id] then run.left[id] = run.left[id] - (plain(info.stackCount) or 1) end
            if type(price) == "number" then
              run.copper = run.copper + price * (plain(info.stackCount) or 1)
            else
              run.priced = false
            end
          end
        end
      end
    end
  end
  if more then
    C_Timer.After(SELL_PAUSE, function() pcall(sellToss, run) end)
    return
  end
  if run.stacks > 0 then
    out("sold " .. run.stacks .. (run.stacks == 1 and " stack" or " stacks") .. " marked \"Merchant\" or beyond the amount to keep"
      .. (run.priced and (" for " .. coins(run.copper)) or "") .. ". /bb autosell switches this off.")
  end
  if #run.names > 0 then
    out("nobody buys these, destroy by hand: " .. table.concat(run.names, ", "))
  end
end

local function sellTossed()
  local ok, err = pcall(sellToss)
  if not ok and DB then DB.lastError = "selling Toss: " .. tostring(err) end
end

---------------------------------------------------------------------------
-- /bb probe: does C_Log.LogMessage reach <game>/Logs/General.log, and how fast? A test for a channel from the
-- game to the helper between two /reloads. Lines read "BagBoard PROBE <token> <kind> t=<epoch>[ <body>]":
--   nopad    at once, no padding
--   long800, long2000   at once: a body of exactly that many bytes, with JSON quotes, backslashes, a pipe and
--            umlauts, ending in "#END", to see whether long lines and such characters arrive whole
--   padded   10 seconds later, followed by padding: the client buffers about 96 KiB before writing (measured
--            20 Dec 2026: nothing came out without it), so the padding pushes everything out
--   (/bb probe nopad stops after these, without padding, to test what a crash loses)
--   logout   at the next /reload or logout (PLAYER_LOGOUT), followed by padding in the same handler: does the
--            client still write its buffer then? (Without padding it did not, measured 21 Dec 2026.)
---------------------------------------------------------------------------

local probeToken = nil           -- set by /bb probe, for the marker at the next /reload or logout

local function probeBody(size)
  local head = '{"d":"keep","r":"Gr\195\182\195\159e \\ |cff00ff00 \"\195\164\195\182\195\188\""}'
  local tail = "#END"
  local fill = size - #head - #tail
  local digits = string.rep("0123456789", math.floor(fill / 10) + 1):sub(1, fill)
  return head .. digits .. tail
end

local function probeLine(token, kind, body)
  return string.format("BagBoard PROBE %s %s t=%d", token, kind, time()) .. (body and (" " .. body) or "")
end

local function probe(noPad)
  if type(C_Log) ~= "table" or type(C_Log.LogMessage) ~= "function" then
    out("probe: this client has no C_Log.LogMessage.")
    return
  end
  local token = string.format("%d-%d", time(), math.random(1000, 9999))
  local ok, err = pcall(C_Log.LogMessage, probeLine(token, "nopad"))
  if not ok then
    out("probe: C_Log.LogMessage failed: " .. tostring(err))
    return
  end
  pcall(C_Log.LogMessage, probeLine(token, "long800", probeBody(800)))
  pcall(C_Log.LogMessage, probeLine(token, "long2000", probeBody(2000)))
  probeToken = token
  if noPad then          -- /bb probe nopad: nothing pushes these lines out, for testing what a crash loses
    out("probe " .. token .. ": lines written, no padding follows. Force-quit the game now to see whether they are lost.")
    return
  end
  out("probe " .. token .. ": first lines written, the padded one follows in 10 seconds.")
  later(10, function()
    pcall(C_Log.LogMessage, probeLine(token, "padded"))
    for _ = 1, PAD_LINES do pcall(C_Log.LogMessage, PAD_LINE) end
    out("probe " .. token .. ": padded line written, with " .. PAD_LINES .. " lines of padding. "
      .. "Now /reload or log out: one more line, with padding, tells whether the game still writes its log then.")
  end)
end

-- The marker is followed by the stream's padding in the same handler (endSession(); a timer would no longer run):
-- does the client still write its buffer while the interface shuts down? Without padding (0.10.8) it did not,
-- until the next login or quitting the game; with it (0.10.9) it did, at once.
local function probeAtLogout()
  if probeToken and canLog() then pcall(C_Log.LogMessage, probeLine(probeToken, "logout")) end
end

---------------------------------------------------------------------------
-- /bb
---------------------------------------------------------------------------

SLASH_BAGBOARD1 = "/bagboard"
SLASH_BAGBOARD2 = "/bb"
SlashCmdList["BAGBOARD"] = function(msg)
  local raw = (msg or ""):match("^%s*(.-)%s*$")
  msg = raw:lower()
  local word = msg:match("^(%a+)") or ""
  if DECISION[word] or word == "clear" or word == "sell" then
    local itemID, link = commandItem(raw)
    if itemID then
      setDecision(itemID, link, word == "clear" and "" or word == "sell" and sellRoute(itemID, link) or word)
    else
      out("point at an item, or add its link: /bb " .. word .. " [item]")
    end
  elseif msg == "sync" or msg == "reload" then
    sync()
  elseif msg == "hide" then
    DB.hideButton = true
    if button then button:Hide() end
    out("button hidden. /bb show brings it back.")
  elseif msg == "guard" then
    DB.noSellGuard = not DB.noSellGuard or nil
    out(DB.noSellGuard and "sell guard off: every item can be sold." or "sell guard on: selling an item marked Keep, Twink or Auction is undone and asked about.")
  elseif msg == "autosell" then
    DB.noAutoSell = not DB.noAutoSell or nil
    out(DB.noAutoSell and "items marked Merchant are no longer sold by themselves." or "items marked Merchant are sold when you open a merchant.")
  elseif msg == "show" then
    DB.hideButton = nil
    makeButton():Show()
  elseif msg == "probe" or msg == "probe nopad" then
    probe(msg == "probe nopad")
  else
    local n = 0
    for _ in pairs((C and C.items) or {}) do n = n + 1 end
    out(n .. " different items scanned. Quest data: " .. indexState .. ".")
    local notes = 0
    for _ in pairs(myNotes() or {}) do notes = notes + 1 end
    out(notes .. " notes for this character loaded from the page.")
    if C and not C.bankUpdated then out("open your bank once so the page can show it.") end
    local prices = DB and type(DB.prices) == "table" and DB.prices[priceKey()]
    if type(prices) == "table" then
      out((prices.n or 0) .. " auction prices of recipe materials and products, for the page's Craft view.")
    end
    local sources = DB and type(DB.recipeSources) == "table" and DB.recipeSources
    if sources then out((sources.n or 0) .. " recipe items with a source from Questie.") end
    local merchants = 0
    for _ in pairs(DB and type(DB.merchants) == "table" and DB.merchants or {}) do merchants = merchants + 1 end
    if merchants > 0 then out(merchants .. " merchants' stock recorded.") end
    if DB and DB.lastError then out("last error: " .. DB.lastError) end
    local version, build = addonVersion()
    out("version " .. (version or "?") .. (build and (", build " .. build) or ", no build stamp"))
    out(streamStatus())
    local changed = 0
    for _ in pairs(myEdits() or {}) do changed = changed + 1 end
    if changed > 0 then
      out(changed .. " decisions changed in game, " .. (canLog() and "sent to the page through the game's log."
        or "the page gets them at the next /reload or logout."))
    end
    out("Alt+click an item to change its decision, or point at it and type /bb keep, forever, sell, twink or clear.")
    out("sell guard for items marked Keep, Twink or Auction: " .. (DB and DB.noSellGuard and "off" or "on") .. ". /bb guard switches it.")
    out("items marked Merchant are sold when you open a merchant: " .. (DB and DB.noAutoSell and "off" or "on") .. ". /bb autosell switches it.")
    out("/bb sync saves and reloads. /bb hide or /bb show for the button.")
  end
end

---------------------------------------------------------------------------
-- Events
---------------------------------------------------------------------------

-- Craftsman's writs (Handwerksverfügungen): who takes them and where. The client tables do not say, so the
-- addon notes it while the customer shows the quest (progress or reward panel), for the whole account:
-- DB.writCustomers[questID] = { npc, zone, subzone, map, x, y, at } (x and y in percent of the map).
local WRIT_TITLES = { "^Handwerksverfügung: ", "^Craftsman's Writ: " }
local function noteWritCustomer()
  local questID = plain(GetQuestID and GetQuestID())
  local title = plain(GetTitleText and GetTitleText())
  if type(questID) ~= "number" or questID == 0 or type(title) ~= "string" then return end
  local isWrit = false
  for _, pattern in ipairs(WRIT_TITLES) do if title:find(pattern) then isWrit = true end end
  if not isWrit then return end
  local npc = plain(UnitName("npc"))
  if type(npc) ~= "string" or npc == "" then return end
  local entry = { npc = npc, zone = plain(GetZoneText and GetZoneText()), subzone = plain(GetSubZoneText and GetSubZoneText()), at = time() }
  local map = C_Map and C_Map.GetBestMapForUnit and plain(C_Map.GetBestMapForUnit("player"))
  if type(map) == "number" then
    entry.map = map
    local pos = C_Map.GetPlayerMapPosition and C_Map.GetPlayerMapPosition(map, "player")
    local x, y
    if pos and pos.GetXY then x, y = pos:GetXY() end
    x, y = plain(x), plain(y)
    if type(x) == "number" and type(y) == "number" then
      entry.x, entry.y = math.floor(x * 1000 + 0.5) / 10, math.floor(y * 1000 + 0.5) / 10
    end
  end
  DB.writCustomers = type(DB.writCustomers) == "table" and DB.writCustomers or {}
  DB.writCustomers[questID] = entry
end

function handlers.ADDON_LOADED(name)
  if name ~= ADDON then return end
  if type(BagBoardDB) ~= "table" then BagBoardDB = {} end
  DB = BagBoardDB
  DB.version = 1
  DB.chars = type(DB.chars) == "table" and DB.chars or {}
  DB.lastError = nil
end

function handlers.PLAYER_LOGIN()
  if not DB then handlers.ADDON_LOADED(ADDON) end
  local name = UnitName("player")
  local realm = plain(GetRealmName and GetRealmName()) or ""
  if realm == "" then realm = plain(GetNormalizedRealmName and GetNormalizedRealmName()) or "" end
  local key = realm ~= "" and (name .. " - " .. realm) or name
  -- Earlier versions stored the character under "Name - " when the realm name was empty.
  for _, oldKey in ipairs({ name .. " - ", name }) do
    if oldKey ~= key and type(DB.chars[oldKey]) == "table" then
      if type(DB.chars[key]) ~= "table" then DB.chars[key] = DB.chars[oldKey] end
      DB.chars[oldKey] = nil
    end
  end
  C = type(DB.chars[key]) == "table" and DB.chars[key] or {}
  DB.chars[key] = C
  DB.lastChar = key
  charKey = key
  C.name, C.realm = name, realm
  local className, classFile = UnitClass("player")
  C.class, C.classFile = className, classFile
  C.race = UnitRace("player")
  C.faction = UnitFactionGroup and UnitFactionGroup("player") or nil
  C.locale = GetLocale and GetLocale() or nil
  C.ruleset = plain(ruleset())
  local region = plain(try(GetCurrentRegionName))
  C.region = type(region) == "string" and region ~= "" and region:lower() or nil
  -- Decisions changed in game that the helper has put into the notes are done with.
  local all = _G.BagBoardNotes
  local applied = type(all) == "table" and type(all.applied) == "table" and all.applied[key]
  local edits = myEdits()
  if edits then
    for itemID, edit in pairs(edits) do
      if type(edit) ~= "table" or type(edit.d) ~= "string" or type(edit.at) ~= "number"
         or (type(applied) == "number" and edit.at <= applied) then
        edits[itemID] = nil
      end
    end
  end
  startSession(addonVersion())
  if not DB.hideButton then makeButton():Show() end
  pcall(hookTooltips)
  if hooksecurefunc then pcall(hookAuctionator) end
  if hooksecurefunc then pcall(hookMerchant) end
  if hooksecurefunc then pcall(auctionHouse.hook) end
  if hooksecurefunc and HandleModifiedItemClick then
    pcall(hooksecurefunc, "HandleModifiedItemClick", function(link) pcall(onModifiedItemClick, link) end)
  end
  requestScan(2)
  C_Timer.After(5, function() pcall(buildQuestIndex) end)
  C_Timer.After(8, function() pcall(scanPrices) end)
  C_Timer.After(12, function() pcall(scanRecipeSources) end)
end

-- No scan at PLAYER_LOGOUT: the client has already dropped the character's data by then, and the scan
-- replaced a good one with empty bags. The scans after each change keep the saved data current.
-- The stream's last batch, its end record and the padding are written here, in the handler: a timer would not run.
function handlers.PLAYER_LOGOUT()
  probeAtLogout()
  endSession()
end

function handlers.PLAYER_ENTERING_WORLD() pcall(noteZone); pcall(travel.resumeFlight); pcall(travel.deadAtLogin) end
function handlers.PLAYER_CONTROL_GAINED() pcall(travel.onControlGained) end
function handlers.HEARTHSTONE_BOUND() later(0.5, travel.noteBind) end
function handlers.PLAYER_DEAD() pcall(travel.noteDeath) end
function handlers.PLAYER_ALIVE() pcall(travel.noteAlive, false) end
function handlers.PLAYER_UNGHOST() pcall(travel.noteAlive, true) end
function handlers.ZONE_CHANGED() pcall(noteZone) end
function handlers.ZONE_CHANGED_INDOORS() pcall(noteZone) end
function handlers.ZONE_CHANGED_NEW_AREA() pcall(noteZone) end
function handlers.LOOT_READY() pcall(readLoot) end
function handlers.LOOT_OPENED(_, fromItem) pcall(readLoot, fromItem) end
function handlers.LOOT_CLOSED() pcall(closeLoot) end
function handlers.UNIT_SPELLCAST_SENT(unit, target) pcall(noteCast, unit, target) end
function handlers.PARTY_KILL(attacker, target) pcall(noteKill, attacker, target) end
function handlers.BANKFRAME_OPENED() bankOpen = true; requestScan() end
function handlers.BANKFRAME_CLOSED() bankOpen = false end
function handlers.MERCHANT_SHOW()
  merchantOpen = true
  buyback, buybackSeen = nil, nil
  pcall(noteMerchant)
  guardSales()                   -- remembers what is in the buyback list already
  sellTossed()
  requestMerchantScan(0.5)
end
function handlers.MERCHANT_UPDATE()
  guardSales()
  requestMerchantScan(1)
end
function handlers.MERCHANT_CLOSED()
  merchantOpen = false
  buyback, buybackSeen = nil, nil
  sellAllowed = {}
  merchantWho, selling, guardTaking = nil, { toss = {}, guard = {} }, {}
end
-- Auctionator has just scanned, or at least looked at, the auction house.
function handlers.AUCTION_HOUSE_CLOSED() C_Timer.After(1, function() pcall(scanPrices) end) end
function handlers.TRADE_SKILL_SHOW() requestRecipeScan() end
function handlers.TRADE_SKILL_LIST_UPDATE() requestRecipeScan() end
function handlers.NEW_RECIPE_LEARNED() requestRecipeScan() end
function handlers.QUEST_PROGRESS() pcall(noteWritCustomer) end
function handlers.QUEST_COMPLETE() pcall(noteWritCustomer) end

for _, event in ipairs({
  "BAG_UPDATE_DELAYED", "PLAYERBANKSLOTS_CHANGED", "BANK_TABS_CHANGED", "QUEST_LOG_UPDATE",
  "SKILL_LINES_CHANGED", "PLAYER_LEVEL_UP", "GET_ITEM_INFO_RECEIVED", "PLAYER_MONEY", "PLAYER_EQUIPMENT_CHANGED",
  "PLAYER_TALENT_UPDATE", "CHARACTER_POINTS_CHANGED", "TRAIT_CONFIG_UPDATED", "ACTIVE_TALENT_GROUP_CHANGED",
}) do
  handlers[event] = function() requestScan() end
end
function handlers.BAG_UPDATE_DELAYED()
  requestScan()
  if merchantOpen then
    guardSales()
    C_Timer.After(0.5, guardSales)       -- in case the buyback list follows the bags a moment later
  end
end

---------------------------------------------------------------------------
-- Events: quests and progress (docs/stream.md, "Records"): quest accepted, quest handed in with what it paid,
-- level, reputation, skill and currency, each with the value after. Each kind keeps what it saw last in this
-- session, so an update from the game that changes nothing records nothing; the first reading of a session
-- (at login, or the first that gives anything) is only the baseline.
---------------------------------------------------------------------------

-- A module (see "Modules" above travel).
local progress = (function()
local function itemCounts(kind, count)
  local list = {}
  for i = 1, (plain(try(count)) or 0) do
    local _, _, n, _, _, id = try(GetQuestItemInfo, kind, i)
    id, n = plain(id), plain(n)
    if type(id) ~= "number" or id == 0 then
      local link = plain(try(GetQuestItemLink, kind, i))
      id = linkID(link)
    end
    if type(id) == "number" and id > 0 then list[i] = { id = id, n = type(n) == "number" and n or 1 } end
  end
  return list
end

-- The reward panel (QUEST_COMPLETE): what the quest pays, kept until it is handed in.
local offer
local function readOffer()
  local questID = plain(try(GetQuestID))
  if type(questID) ~= "number" or questID == 0 then offer = nil; return end
  offer = { quest = questID, xp = plain(try(GetRewardXP)), money = plain(try(GetRewardMoney)),
    choices = itemCounts("choice", GetNumQuestChoices), items = {}, currencies = {} }
  local rewards = itemCounts("reward", GetNumQuestRewards)
  for i = 1, (plain(try(GetNumQuestRewards)) or 0) do
    if rewards[i] then offer.items[#offer.items + 1] = rewards[i] end
  end
  local count = plain(try(GetNumRewardCurrencies)) or 0
  for i = 1, (type(count) == "number" and count or 0) do
    local info = C_QuestOffer and try(C_QuestOffer.GetQuestRewardCurrencyInfo, "reward", i)
    local id, n
    if type(info) == "table" then
      id, n = plain(info.currencyID), plain(info.totalRewardAmount) or plain(info.baseRewardAmount)
    else
      id = plain(try(GetQuestCurrencyID, "reward", i))
      n = select(3, try(GetQuestCurrencyInfo, "reward", i))
      n = plain(n)
    end
    if type(id) == "number" and type(n) == "number" then offer.currencies[#offer.currencies + 1] = { id = id, n = n } end
  end
end

-- The player takes the reward (choice: the index of the chosen item, 0 for none); the quest is handed in next.
local function takeReward(choice)
  if not offer then pcall(readOffer) end
  if offer then offer.choice = type(choice) == "number" and offer.choices[choice] or nil end
end

-- QUEST_TURNED_IN(questID, xp, money): one turnin with what the panel offered, the chosen item among the items.
local function noteTurnIn(questID, xp, money)
  questID = plain(questID)
  if type(questID) ~= "number" then return end
  local fields = { quest = questID, xp = plain(xp), money = plain(money) }
  local o = offer and offer.quest == questID and offer or nil
  if o then
    fields.xp = type(fields.xp) == "number" and fields.xp or o.xp
    fields.money = type(fields.money) == "number" and fields.money or o.money
    local items = {}
    for _, x in ipairs(o.items) do items[#items + 1] = x end
    if o.choice then items[#items + 1] = o.choice end
    fields.items = #items > 0 and items or nil
    fields.choice = o.choice
    fields.currencies = #o.currencies > 0 and o.currencies or nil
    offer = nil
  end
  recordEvent("turnin", fields)
end

local function noteAccepted(a, b)
  -- Forever gives the quest ID alone; older clients (questLogIndex, questID).
  local questID = plain(type(plain(b)) == "number" and b or a)
  if type(questID) == "number" and questID > 0 then recordEvent("quest", { quest = questID }) end
end

-- Level: once per level, whichever of PLAYER_LEVEL_UP (new level) and PLAYER_LEVEL_CHANGED (old, new) comes.
local lastLevel
local function noteLevel(level)
  level = plain(level)
  if type(level) ~= "number" then level = plain(try(UnitLevel, "player")) end
  if type(level) ~= "number" or (lastLevel and level <= lastLevel) then return end
  local first = lastLevel == nil
  lastLevel = level
  if not first then recordEvent("level", { level = level }) end
end

-- Reputation: the standing of every faction read and compared with the last one seen (not the chat text). By index
-- for the list, by ID for factions seen before (a collapsed header hides them from the list).
local repSeen
local function factionFields(data)
  if type(data) ~= "table" or plain(data.isHeader) and not plain(data.isHeaderWithRep) then return nil end
  local id, value = plain(data.factionID), plain(data.currentStanding)
  if type(id) ~= "number" or id == 0 or type(value) ~= "number" then return nil end
  local reaction, low, high = plain(data.reaction), plain(data.currentReactionThreshold), plain(data.nextReactionThreshold)
  local f = { faction = id, name = plain(data.name), value = value, standing = reaction }
  if type(reaction) == "number" then f.label = plain(_G["FACTION_STANDING_LABEL" .. reaction]) end
  if type(low) == "number" then f.progress = value - low end
  if type(low) == "number" and type(high) == "number" then f.of = high - low end
  return f
end
local function noteReputation(onlyID)
  if not C_Reputation then return end
  local now, baseline = {}, repSeen == nil
  if not baseline and type(plain(onlyID)) == "number" then
    now[onlyID] = factionFields(try(C_Reputation.GetFactionDataByID, onlyID))
  else
    for i = 1, (plain(try(C_Reputation.GetNumFactions)) or 0) do
      local f = factionFields(try(C_Reputation.GetFactionDataByIndex, i))
      if f then now[f.faction] = f end
    end
    for id in pairs(repSeen or {}) do
      if not now[id] then now[id] = factionFields(try(C_Reputation.GetFactionDataByID, id)) end
    end
  end
  if baseline then
    if next(now) == nil then return end      -- nothing read yet: the next reading is the baseline
    repSeen = {}
  end
  for id, f in pairs(now) do
    local before = repSeen[id]
    if not baseline and before ~= f.value then
      if before then f.amount = f.value - before else f.new = true end
      recordEvent("rep", f)
    end
    repSeen[id] = f.value
  end
end

-- Skills: rank and maximum of every skill line, compared with the last ones seen. C_SkillInfo gives the skill line
-- ID; the older functions only the name.
local skillSeen
local function readSkills()
  local list = {}
  if C_SkillInfo and C_SkillInfo.GetSkillLineInfo then
    for i = 1, (plain(try(C_SkillInfo.GetNumSkillLines)) or 0) do
      local s = try(C_SkillInfo.GetSkillLineInfo, i)
      if type(s) == "table" and not plain(s.isHeader) and type(plain(s.name)) == "string" then
        local id = plain(s.skillID)
        list[#list + 1] = { skill = type(id) == "number" and id > 0 and id or nil, name = plain(s.name),
          rank = plain(s.rank), max = plain(s.maxRank) }
      end
    end
  end
  if #list == 0 and GetSkillLineInfo then
    for i = 1, (plain(try(GetNumSkillLines)) or 0) do
      local name, isHeader, _, rank, _, _, maxRank = try(GetSkillLineInfo, i)
      if type(plain(name)) == "string" and not plain(isHeader) then
        list[#list + 1] = { name = plain(name), rank = plain(rank), max = plain(maxRank) }
      end
    end
  end
  return list
end
local function noteSkills()
  local list = readSkills()
  if #list == 0 then return end
  local baseline = skillSeen == nil
  skillSeen = skillSeen or {}
  for _, s in ipairs(list) do
    local key = s.skill or s.name
    local before = skillSeen[key]
    if not baseline and (not before or before.rank ~= s.rank or before.max ~= s.max) then
      local fields = { skill = s.skill, name = s.name, rank = s.rank, max = s.max }
      if before and type(s.rank) == "number" and type(before.rank) == "number" then fields.amount = s.rank - before.rank end
      if not before then fields.new = true end
      recordEvent("skill", fields)
    end
    skillSeen[key] = { rank = s.rank, max = s.max }
  end
end

-- Currencies (Merchant's Favor is 3402): the amount of each, compared with the last one seen. The update names the
-- currency and its change, or nothing (then every currency is read again).
local currencySeen = {}
local function currencyAmount(id)
  local info = C_CurrencyInfo and try(C_CurrencyInfo.GetCurrencyInfo, id)
  return type(info) == "table" and plain(info.quantity) or nil, type(info) == "table" and plain(info.name) or nil
end
local function currencyList()
  local ids = { [3402] = true }
  if not C_CurrencyInfo then return ids end
  for i = 1, (plain(try(C_CurrencyInfo.GetCurrencyListSize)) or 0) do
    local info = try(C_CurrencyInfo.GetCurrencyListInfo, i)
    if type(info) == "table" and not plain(info.isHeader) then
      local id = plain(info.currencyID)
      if type(id) ~= "number" then
        local link = plain(try(C_CurrencyInfo.GetCurrencyListLink, i))
        id = type(link) == "string" and plain(try(C_CurrencyInfo.GetCurrencyIDFromLink, link)) or nil
      end
      if type(id) == "number" then ids[id] = true end
    end
  end
  return ids
end
local function noteCurrency(id, amount, change, baseline)
  local name
  if type(amount) ~= "number" then amount, name = currencyAmount(id) else _, name = currencyAmount(id) end
  if type(amount) ~= "number" then return end
  local before = currencySeen[id]
  if before == nil and not baseline and type(change) == "number" and change ~= 0 then before = amount - change end
  currencySeen[id] = amount
  if baseline or before == nil or before == amount then return end
  recordEvent("currency", { currency = id, name = name, change = amount - before, amount = amount })
end
local function noteCurrencies(id, amount, change)
  id, amount, change = plain(id), plain(amount), plain(change)
  if type(id) == "number" then return noteCurrency(id, amount, change) end
  for each in pairs(currencyList()) do noteCurrency(each, nil, nil, currencySeen[each] == nil) end
  for each in pairs(currencySeen) do noteCurrency(each) end
end

-- The baselines of the session: what is there at login is no event.
local function progressBaseline()
  lastLevel, repSeen, skillSeen, currencySeen, offer = nil, nil, nil, {}, nil
  noteLevel()
  pcall(noteReputation)
  pcall(noteSkills)
  for id in pairs(currencyList()) do noteCurrency(id, nil, nil, true) end
end

alsoOn("PLAYER_LOGIN", progressBaseline)
alsoOn("QUEST_ACCEPTED", noteAccepted)
alsoOn("QUEST_COMPLETE", readOffer)
alsoOn("QUEST_TURNED_IN", noteTurnIn)
alsoOn("PLAYER_LEVEL_UP", noteLevel)
alsoOn("PLAYER_LEVEL_CHANGED", function(_, new) noteLevel(new) end)
alsoOn("UPDATE_FACTION", noteReputation)
alsoOn("FACTION_STANDING_CHANGED", function(id) noteReputation(id) end)
alsoOn("SKILL_LINES_CHANGED", noteSkills)
alsoOn("CURRENCY_DISPLAY_UPDATE", noteCurrencies)
if hooksecurefunc and GetQuestReward then
  pcall(hooksecurefunc, "GetQuestReward", function(choice) pcall(takeReward, choice) end)
end
  return {}
end)()

---------------------------------------------------------------------------
-- Crafting: the event craft (docs/stream.md, "Records")
---------------------------------------------------------------------------

-- A module (see "Modules" above travel). A craft is a player's cast of a recipe spell (UNIT_SPELLCAST_SUCCEEDED) with what the client says it made
-- (TRADE_SKILL_ITEM_CRAFTED_RESULT, which can come before or after the cast, or not at all). The two wait
-- CRAFT_PAIR seconds for each other; a cast without a result counts the recipe's own product, a result without a
-- cast is a craft of an unknown recipe.
local crafting = (function()
local CRAFT_PAIR = 2
local craftCasts, craftResults = {}, {}       -- casts waiting for their result, results waiting for their cast

local function isRecipe(spellID)
  local info = try(C_TradeSkillUI and C_TradeSkillUI.GetRecipeInfo, spellID)
  if type(info) == "table" then return true end
  for _, prof in pairs(C and type(C.recipes) == "table" and C.recipes or {}) do
    for _, r in ipairs(type(prof) == "table" and type(prof.list) == "table" and prof.list or {}) do
      if type(r) == "table" and r.id == spellID then return true end
    end
  end
  return false
end

-- The recipe's product and, where one go always makes the same number, that number.
local function recipeOutput(spellID)
  local s = try(C_TradeSkillUI and C_TradeSkillUI.GetRecipeSchematic, spellID, false)
  if type(s) ~= "table" then return nil end
  local item, low, high = plain(s.outputItemID), plain(s.quantityMin), plain(s.quantityMax)
  if type(item) ~= "number" or item <= 0 then return nil end
  return item, type(low) == "number" and low == high and low > 0 and low or 1
end

local function recordCraft(c)
  local fields = { recipe = c.recipe, at = c.at }
  if c.result then
    fields.item, fields.count, fields.enchant = c.result.item, c.result.count, c.result.enchant
  end
  if c.recipe and not fields.item and not fields.enchant then fields.item, fields.count = recipeOutput(c.recipe) end
  if fields.item and not fields.count then fields.count = 1 end
  recordEvent("craft", fields)
end

local function dropWaiting(list, entry)
  for i, x in ipairs(list) do if x == entry then table.remove(list, i); return true end end
  return false
end

local function onCastSucceeded(unit, _, spellID)
  if unit ~= "player" then return end
  spellID = plain(spellID)
  if type(spellID) ~= "number" or not isRecipe(spellID) then return end
  local c = { recipe = spellID, at = time(), result = table.remove(craftResults, 1) }
  if c.result then recordCraft(c); return end
  craftCasts[#craftCasts + 1] = c
  later(CRAFT_PAIR, function() if dropWaiting(craftCasts, c) then recordCraft(c) end end)
end

local function onCraftResult(data)
  if type(data) ~= "table" then return end
  local item, count = plain(data.itemID), plain(data.quantity)
  local r = { item = type(item) == "number" and item > 0 and item or nil,
              count = type(count) == "number" and count > 0 and count or nil,
              enchant = plain(data.isEnchant) == true or nil }
  local c = table.remove(craftCasts, 1)
  if c then c.result = r; recordCraft(c); return end
  craftResults[#craftResults + 1] = r
  local at = time()
  later(CRAFT_PAIR, function()
    if dropWaiting(craftResults, r) then recordCraft({ at = at, result = r }) end
  end)
end

alsoOn("UNIT_SPELLCAST_SUCCEEDED", onCastSucceeded)
alsoOn("TRADE_SKILL_ITEM_CRAFTED_RESULT", onCraftResult)
  return {}
end)()


---------------------------------------------------------------------------
-- Mail: the events mailsent and mailtaken, and the auction house's mail as it is taken (ahsold, ahexpired, ahwon)
-- (docs/stream.md, "Records")
---------------------------------------------------------------------------

-- A module (see "Modules" above travel). A receiver or sender is named only when it is one of the player's own
-- characters (one this account's BagBoardDB.chars knows, on this realm unless the name says another): its character
-- key. Anyone else is left out (mailsent) or "other" (mailtaken); their names are never stored, nor the auction
-- house invoices' other player.
local mail = (function()
local function realmWord(s) return (tostring(s or ""):gsub("[%s%-']", ""):lower()) end
local function ownCharacter(name)
  name = plain(name)
  if type(name) ~= "string" or name == "" then return nil end
  local who, realm = name:match("^([^%-]+)%-(.+)$")
  who, realm = (who or name):lower(), realmWord(realm or (C and C.realm))
  for key, ch in pairs(DB and type(DB.chars) == "table" and DB.chars or {}) do
    if type(ch) == "table" and type(ch.name) == "string" and ch.name:lower() == who and realmWord(ch.realm) == realm then
      return key
    end
  end
  return nil
end

-- How many attachment slots a mail has: the client's ATTACHMENTS_MAX_SEND or ATTACHMENTS_MAX_RECEIVE, read when used.
local function maxAttachments(name, default) return tonumber(rawget(_G, name)) or default end

-- Sending: SendMail's post-hook reads what the mail carries (still in the send slots then); MAIL_SEND_SUCCESS
-- records it, MAIL_FAILED drops it. postage is what the client charges for sending (GetSendMailPrice).
local sending
local function onSendMail(recipient)
  local items = {}
  for a = 1, maxAttachments("ATTACHMENTS_MAX_SEND", 12) do
    local _, itemID, _, count = try(GetSendMailItem, a)
    itemID = positive(itemID)
    if itemID then items[#items + 1] = { item = itemID, count = positive(count) or 1 } end
  end
  sending = { to = ownCharacter(recipient), items = #items > 0 and items or nil, money = positive(try(GetSendMailMoney)),
    cod = positive(try(GetSendMailCOD)), postage = positive(try(GetSendMailPrice)), at = time() }
end
local function onMailSent()
  local sent = sending
  sending = nil
  if sent then recordEvent("mailsent", sent) end
end

-- One mail of the inbox as the client has it now, or nil: sender, subject, money, cod, days (left), count (the
-- attachments, as the header gives it), items (by attachment slot: { item, count }), invoice (GetInboxInvoiceInfo:
-- its type, item name, bid, deposit, cut and count; never its third value, the other player's name), auction (the
-- auction house's mail: an invoice, or one of the client's auction subjects), result (the event it gives when taken:
-- ahsold, ahexpired, ahwon; the invoice decides, else the subject) and named (the item's name in the subject).
-- The client's subjects of the auction house's mail, with the event each gives (false: none, outbid or cancelled).
local AUCTION_SUBJECTS = { AUCTION_SOLD_MAIL_SUBJECT = "ahsold", AUCTION_EXPIRED_MAIL_SUBJECT = "ahexpired",
  AUCTION_WON_MAIL_SUBJECT = "ahwon", AUCTION_REMOVED_MAIL_SUBJECT = false, AUCTION_OUTBID_MAIL_SUBJECT = false }
local INVOICE_RESULTS = { seller = "ahsold", buyer = "ahwon" }
local function readMail(i)
  local _, _, sender, subject, money, cod, days, count = try(GetInboxHeaderInfo, i)
  sender, subject = plain(sender), plain(subject)
  if sender == nil and subject == nil then return nil end
  local found = { sender = sender, subject = subject, money = positive(money), cod = positive(cod), days = plain(days),
    count = plain(count), items = {} }
  for a = 1, maxAttachments("ATTACHMENTS_MAX_RECEIVE", 16) do
    local _, itemID, _, n = try(GetInboxItem, i, a)
    itemID = positive(itemID)
    if itemID then found.items[a] = { item = itemID, count = positive(n) or 1 } end
  end
  local invoiceType, itemName, _, bid, _, deposit, cut, _, _, _, sold = try(GetInboxInvoiceInfo, i)
  invoiceType = plain(invoiceType)
  if invoiceType ~= nil then
    found.auction, found.result = true, INVOICE_RESULTS[invoiceType]
    found.invoice = { type = invoiceType, name = plain(itemName), bid = positive(bid), deposit = positive(deposit),
      cut = positive(cut), count = plain(sold) }
  end
  for global, kind in pairs(type(subject) == "string" and AUCTION_SUBJECTS or {}) do
    local pattern = formatPattern(rawget(_G, global))
    local name = pattern and subject:match(pattern)
    if name then
      found.auction = true
      if kind and (not found.result or found.result == kind) then found.result, found.named = kind, name end
    end
  end
  return found
end

-- The auction house's mail taken (what: "money" for TakeInboxMoney, "item" for TakeInboxItem, "all" for
-- AutoLootMailItem), read while the mail still holds what was taken: a sale (ahsold: the money received, and from
-- the invoice the price, deposit and cut) by its money, an expired auction (ahexpired: the items back) or a won one
-- (ahwon: the items, the price) by its items. A sale whose money is still pending (seller_temp_invoice) is recorded
-- when its money comes. The same mail taken again within MAIL_SAME seconds (clicked twice before the server
-- answered) is not recorded again.
local MAIL_SAME = 10
local mailsTaken = {}            -- { sig, days, t }
local function itemByName(name)
  if type(name) ~= "string" or name == "" then return nil end
  return linkID(select(2, try(C_Item and C_Item.GetItemInfo or GetItemInfo, name)))
end
local function auctionResult(taken, what)
  local kind, invoice = taken.result, taken.invoice or {}
  if not kind or type(taken.subject) ~= "string" or invoice.type == "seller_temp_invoice" then return end
  if (kind == "ahsold") ~= (what ~= "item") and what ~= "all" then return end
  if kind == "ahsold" and not taken.money then return end
  local now = gameTime()
  local sig = table.concat({ taken.subject, tostring(taken.money), tostring(taken.count) }, "|")
  for i = #mailsTaken, 1, -1 do
    local before = mailsTaken[i]
    if now - before.t > MAIL_SAME then
      table.remove(mailsTaken, i)
    elseif before.sig == sig and (type(taken.days) ~= "number" or type(before.days) ~= "number"
                                  or math.abs(before.days - taken.days) < 0.001) then
      return
    end
  end
  mailsTaken[#mailsTaken + 1] = { sig = sig, days = taken.days, t = now }
  local fields = {}
  if kind == "ahsold" then
    fields.item = itemByName(invoice.name) or itemByName(taken.named)
    fields.name = not fields.item and (invoice.name or taken.named) or nil
    fields.count = type(invoice.count) == "number" and invoice.count or nil
    fields.money, fields.price, fields.deposit, fields.cut = taken.money, invoice.bid, invoice.deposit, invoice.cut
  else
    local n = 0
    for a = 1, maxAttachments("ATTACHMENTS_MAX_RECEIVE", 16) do
      local x = taken.items[a]
      if x then
        fields.item = fields.item or x.item
        if x.item == fields.item then n = n + x.count end
      end
    end
    fields.count = n > 0 and n or nil
    if not fields.item then
      fields.item = itemByName(taken.named)
      fields.name = not fields.item and taken.named or nil
    end
    fields.money = taken.money
    if kind == "ahwon" then fields.price = invoice.bid end
  end
  recordEvent(kind, fields)
end

-- Any other mail taken: mailtaken. Right after the call the mail should still hold what was taken until the server
-- answers (unchecked in the real client), so the live mail is read; where the client has emptied it already, the
-- inbox as last seen (MAIL_SHOW, MAIL_INBOX_UPDATE), whose pieces are marked taken so that none is counted twice.
-- attachment: the slot taken, nil for all of them, false for none; withMoney: the money too.
local inboxSeen = {}
local function readInbox()
  inboxSeen = {}
  for i = 1, tonumber(plain(try(GetInboxNumItems))) or 0 do inboxSeen[i] = readMail(i) end
end
local function mailTaken(live, seen, attachment, withMoney)
  if live and seen and (live.sender ~= seen.sender or live.subject ~= seen.subject) then live = nil end
  local taken = seen or live
  if not taken or taken.auction then return end
  local items, money, cod = {}, nil, nil
  local first, last = attachment or 1, attachment or maxAttachments("ATTACHMENTS_MAX_RECEIVE", 16)
  if attachment ~= false then
    for a = first, last do
      local x = (live and live.items[a]) or (seen and seen.items[a])
      if x then items[#items + 1] = { item = x.item, count = x.count } end
      if seen then seen.items[a] = nil end
    end
  end
  if withMoney then
    money = (live and live.money) or (seen and seen.money)
    if seen then seen.money = nil end
  end
  if #items > 0 then
    cod = (live and live.cod) or (seen and seen.cod)
    if seen then seen.cod = nil end
  end
  if #items == 0 and not money then return end
  recordEvent("mailtaken", { from = ownCharacter(taken.sender) or "other", items = #items > 0 and items or nil,
    money = money, cod = cod })
end

-- The one post-hook of each take function: the mail as it is in the hook, the auction house's giving its result,
-- any other mailtaken (an auction house mail gives no mailtaken).
local function onTake(i, attachment, withMoney, what)
  i = plain(i)
  if type(i) ~= "number" then return end
  local live = readMail(i)
  if live and live.auction then auctionResult(live, what) end
  mailTaken(live, inboxSeen[i], attachment, withMoney)
end

if hooksecurefunc then
  local hooks = {
    SendMail = function(recipient) onSendMail(recipient) end,
    TakeInboxItem = function(i, a) onTake(i, plain(a) or 1, false, "item") end,
    TakeInboxMoney = function(i) onTake(i, false, true, "money") end,
    AutoLootMailItem = function(i) onTake(i, nil, true, "all") end,
  }
  for name, fn in pairs(hooks) do
    if type(rawget(_G, name)) == "function" then pcall(hooksecurefunc, name, function(...) pcall(fn, ...) end) end
  end
end
alsoOn("MAIL_SEND_SUCCESS", onMailSent)
alsoOn("MAIL_FAILED", function() sending = nil end)
alsoOn("MAIL_SHOW", readInbox)
alsoOn("MAIL_INBOX_UPDATE", readInbox)
-- The mailbox closed: MAIL_CLOSED does not fire on Forever, the interaction frame's hide (MailInfo, 17) does.
local function closed() inboxSeen = {} end
alsoOn("MAIL_CLOSED", closed)
alsoOn("PLAYER_INTERACTION_MANAGER_FRAME_HIDE", function(kind) if plain(kind) == 17 then closed() end end)
  return {}
end)()

---------------------------------------------------------------------------
-- Money with a cause: the event money (docs/stream.md, "Gold"). Every change of the gold that no other event
-- accounts for is a money event with the change, the gold after and the window that was open, so that the events
-- of a session add up exactly to its change in gold.
---------------------------------------------------------------------------

-- A module (see "Modules" above travel).
local money = (function()
-- The changes of gold (PLAYER_MONEY) and the money the events say moved are added up against each other, per window
-- they happened in; once neither has changed for MONEY_WAIT seconds (and no loot window or flight that will record
-- its money is still open), what is left over in a window is a money event. The events and the change of gold come
-- in either order and some seconds apart (a loot is recorded when its window closes, a flight once the taxi is on),
-- hence the wait. A change in one window and an event of the same money in another (the flight recorded after the
-- taxi map closed) cancel out; whatever is left, the money events make the session add up.
local MONEY_WAIT = 10
local WINDOW_GRACE = 2           -- a window still counts this long after it closed (a trade's money comes after)

-- The gold an event moved, in copper (+ received, - paid), from its own fields (docs/stream.md, "Gold"); the
-- types not listed move none.
local function copper(v) v = plain(v); return type(v) == "number" and v or 0 end
local GOLD = {
  sell = function(f) return copper(f.money) end,
  buy = function(f) return -copper(f.price) end,
  buyback = function(f) return -copper(f.price) end,
  repair = function(f) return f.guild and 0 or -copper(f.cost) end,
  flight = function(f) return -copper(f.cost) end,
  post = function(f) return -copper(f.deposit) end,
  cancel = function(f) return -copper(f.cost) end,
  ahbuy = function(f) return -copper(f.price) end,
  ahsold = function(f) return copper(f.money) end,
  ahwon = function(f) return copper(f.money) end,
  turnin = function(f) return copper(f.money) end,
  mailsent = function(f) return -copper(f.money) - copper(f.postage) end,
  mailtaken = function(f) return copper(f.money) - copper(f.cod) end,
  loot = function(f)
    local sum = 0
    for _, s in ipairs(type(f.slots) == "table" and f.slots or {}) do
      if type(s) == "table" then sum = sum + copper(s.money) end
    end
    return sum
  end,
}

-- The windows: opened and closed by their own events and by the interaction frame's (its types: 1 TradePartner,
-- 5 Merchant, 6 TaxiNode, 7 Trainer, 8 Banker, 10 GuildBanker, 12 Vendor, 17 MailInfo, 21 Auctioneer, 67 and 68
-- the character's and the account's bank). The window of a change is the one opened last that is still open, else
-- the one closed last within WINDOW_GRACE seconds.
local INTERACTION = { [1] = "trade", [5] = "merchant", [6] = "flightmaster", [7] = "trainer", [8] = "bank",
  [10] = "bank", [12] = "merchant", [17] = "mailbox", [21] = "auctionhouse", [67] = "bank", [68] = "bank" }
local OPENS = { TRADE_SHOW = "trade", MERCHANT_SHOW = "merchant", TAXIMAP_OPENED = "flightmaster",
  TRAINER_SHOW = "trainer", BANKFRAME_OPENED = "bank", GUILDBANKFRAME_OPENED = "bank", MAIL_SHOW = "mailbox",
  AUCTION_HOUSE_SHOW = "auctionhouse" }
local CLOSES = { TRADE_CLOSED = "trade", MERCHANT_CLOSED = "merchant", TAXIMAP_CLOSED = "flightmaster",
  TRAINER_CLOSED = "trainer", BANKFRAME_CLOSED = "bank", GUILDBANKFRAME_CLOSED = "bank", MAIL_CLOSED = "mailbox",
  AUCTION_HOUSE_CLOSED = "auctionhouse" }
local windows = {}               -- name -> { open, t (gameTime() of opening or closing) }
local function opened(name) if name then windows[name] = { open = true, t = gameTime() } end end
local function closed(name) if name and windows[name] then windows[name] = { open = false, t = gameTime() } end end
local function windowNow()
  local open, recent
  local now = gameTime()
  for name, w in pairs(windows) do
    if w.open and (not open or w.t > windows[open].t) then open = name end
    if not w.open and now - w.t <= WINDOW_GRACE and (not recent or w.t > windows[recent].t) then recent = name end
  end
  return open or recent
end

-- last: the gold last seen; windows' sums: per window, the changes of gold less the events' money since the last
-- look ({ diff, at, gold and place: the time, the gold after and where the character was at its last change }); due:
-- when to look; waiting: a look is scheduled.
local tally = { sums = {} }
local function sumFor(window)
  window = window or "unknown"
  tally.sums[window] = tally.sums[window] or { diff = 0 }
  return tally.sums[window]
end
local look
local function lookIn(seconds)
  if tally.waiting then return end
  tally.waiting = true
  if not later(seconds, function() tally.waiting = false; look() end) then tally.waiting = false end
end
local function arm()
  tally.due = gameTime() + MONEY_WAIT
  lookIn(MONEY_WAIT)
end
-- Records what is left in each window, once nothing has changed for MONEY_WAIT seconds; with force at once.
look = function(force)
  local left = {}
  for window, sum in pairs(tally.sums) do
    if sum.diff ~= 0 then left[#left + 1] = { window = window, sum = sum } end
  end
  if #left == 0 then tally.sums = {}; return end
  if not force then
    local wait = (tally.due or 0) - gameTime()
    if lootOpen or travel.pending() then wait = math.max(wait, 1) end
    if wait > 0 then lookIn(wait); return end
  end
  tally.sums = {}
  for i = 1, #left do
    for j = i + 1, #left do
      if not left[i].gone and not left[j].gone and left[i].sum.diff + left[j].sum.diff == 0 then
        left[i].gone, left[j].gone = true, true
      end
    end
  end
  table.sort(left, function(a, b) return (a.sum.at or math.huge) < (b.sum.at or math.huge) end)
  for _, x in ipairs(left) do
    -- The gold after is the one seen after that change: at logout the client may already answer 0.
    if not x.gone then
      local p = x.sum.place or {}
      recordEvent("money", { change = x.sum.diff, gold = x.sum.gold or tally.last, window = x.window, at = x.sum.at,
        map = p[1], x = p[2], y = p[3] })
    end
  end
end

local function onMoney()
  local gold = plain(try(GetMoney))
  if type(gold) ~= "number" then return end
  if tally.last == nil then tally.last = gold; return end
  local change = gold - tally.last
  tally.last = gold
  if change == 0 then return end
  local sum = sumFor(windowNow())
  sum.diff, sum.at, sum.gold = sum.diff + change, time(), gold
  sum.place = { placeNow() }
  arm()
end
stream.onEvent = function(kind, payload)
  local gold = GOLD[kind] and GOLD[kind](payload) or 0
  if gold == 0 then return end
  local sum = sumFor(windowNow())
  sum.diff = sum.diff - gold
  arm()
end
stream.beforeEnd = function() look(true) end     -- logout and /reload: what is left goes out with the rest

alsoOn("PLAYER_LOGIN", function()
  local gold = plain(try(GetMoney))
  tally.last, tally.sums = type(gold) == "number" and gold or nil, {}
end)
alsoOn("PLAYER_MONEY", onMoney)
for event, name in pairs(OPENS) do alsoOn(event, function() opened(name) end) end
for event, name in pairs(CLOSES) do alsoOn(event, function() closed(name) end) end
alsoOn("PLAYER_INTERACTION_MANAGER_FRAME_SHOW", function(kind) opened(INTERACTION[plain(kind)]) end)
alsoOn("PLAYER_INTERACTION_MANAGER_FRAME_HIDE", function(kind) closed(INTERACTION[plain(kind)]) end)
  return {}
end)()

frame:SetScript("OnEvent", function(_, event, ...)
  local h = handlers[event]
  if h then h(...) end
  for _, fn in ipairs(listeners[event] or {}) do pcall(fn, ...) end
end)

-- Registering an event this client does not know raises an error, so guard each one.
for _, events in ipairs({ handlers, listeners }) do
  for event in pairs(events) do pcall(frame.RegisterEvent, frame, event) end
end
