# The stream: records from the game through `General.log`

While the game runs, the addon writes records into the client's own log, `<game>/Logs/General.log`, with
`C_Log.LogMessage`. The helper follows the file and takes them over within seconds. The snapshot (the saved file) still comes at
`/reload`, logout and quitting, as before. The design is in `.scratch/stream-sync/spec.md`. This page is the reference
for the format.

## A line

```
12/21 14:18:13.674  [N][Lua] BagBoard/1 1797859092-c567 2 edit 1/1 {"at":1797859092,"c":"Olpheer - Heathbloke","d":"keep","id":4865}
└──── the client's prefix ─┘ └─ protocol └ session      │ │    │   └ JSON payload
                                                        │ │    └ part/total
                                                        │ └ record type
                                                        └ seq
```

- **Protocol** `BagBoard/1`. The helper skips lines of any other version.
- **Session**: `<start time>-<4 hex digits>`, a new one at every login and `/reload`. The addon keeps it in
  `BagBoardDB.session`, so the snapshot names the session it ends.
- **seq**: counts every reading and every event of the session, streamed or not, from 1. The addon keeps the latest in `BagBoardDB.seq`.
  A record is known by session and seq. Parts of one record share its seq.
- **Type**: lower case letters, digits and `_`.
- **part/total**: a payload above 1,600 bytes is cut into parts, each a line of its own with the same session, seq and
  type, `1/3`, `2/3`, `3/3`, written one after another. A cut never falls inside a UTF-8 character or next to a space
  (in case the client trims its lines). The helper joins the payload texts in the order of the parts; a record is
  taken only when every part is there. Parts of a record that stays incomplete are dropped when the session's `end`
  record comes or the file starts over.
- **Payload**: one JSON object. Every payload has `c` (the character's key, as in `BagBoardDB.chars`), `at`
  (`time()` when the addon read the game) and `prev` (the seq of the record written before it in the session, 0 for
  the first; set by the writer, `flush()`, for every type; not in lines of addon 0.12.0). Objects have sorted keys,
  number maps are objects, numbers are integers where they are whole. Quotes, backslashes and the bytes 0 to 31 are escaped. `|` and UTF-8 are not.
- **Payload size, a deviation from the spec** ("IDs only, short keys"): the `char` and `bank` units carry their
  fields under the names `BagBoardDB.chars[c]` uses, and `items` / `bankItems` with the full description of every
  item carried (name, link, type, quality, binding, prices...), as the snapshot has them. The helper cannot look
  these up itself (the recipe list knows only recipe materials and products, and nothing about soulbound or quest
  items), and the page shows them; with the same shape in stream and snapshot the merge needs no translation. The
  cost is small against the padding: the mocked character's `char` unit is 5 KB, a real one with a hundred kinds of
  items perhaps 30 KB, against 100 KB of padding per batch. Facts (`price`, `edit`) are IDs and numbers only.
- Only complete lines count. A line may end in `\n` or `\r\n`; which one the real client writes is not yet checked.
  Every other line in the file is ignored: the client's own lines, other addons' lines, the padding and `/bb probe`.

## Writing (addon)

- One writer collects records and writes them in batches. Each batch is followed by one padding: 25 lines of
  4,000 characters (`BBPAD000…`), which make the client write its buffer.
- An urgent record waits up to 1 second for others to join its batch. A unit waits up to 30 seconds from its reading; a
  later reading of the same unit replaces the one waiting (its seq and payload; the earlier deadline stays). A batch is
  written in the order of seq.
- A unit whose content equals the last one of its kind written in this session is not written (`takePending()`,
  `unitContent()`: the payload without `at`, `prev`, `updated`, `bankUpdated` and `talents.at`); a batch left with
  nothing gets no padding. The game fires bag, quest, money and item events all the time, mostly without any change;
  without this every one of them cost a batch. The snapshot still stamps the unit with the newer reading
  (`C.stamps`); the helper keeps the copy written before, which holds the same content, so the newest-observation
  rule stays right: when the snapshot comes, its newer stamp wins with the same content. Only the times differ: the
  served `updated` ("synced … ago" on the page) stays at the last reading that changed something until the snapshot. There is at most one padding every 2 seconds, so an
  urgent record is in the file within about 2 seconds (plus the client's half second).
- Events get no padding of their own: they ride along with the next batch written for any other reason, in the
  order of seq; alone, they go out 5 minutes after the first of them was recorded (see "Events").
- At `PLAYER_LOGOUT` (also at `/reload`) the handler itself writes everything pending (events too), the end record
  and the padding (`endSession()`). A timer would no longer run.
- **Log growth**: every batch costs about 100 KB of padding, and the padding cannot shrink with the records before it
  (the client writes its buffer when it crosses its limit and keeps what came after: the padding after the last record
  must fill a whole buffer by itself). So the log grows by the number of batches. Measured in the mock
  (`dev/test_stream_budget.py`, 21 Dec 2026): three hours with a loot a minute, events that change nothing every 10
  seconds, a bank visit, a full auction scan, three edits and a `/reload`: 184 batches, 19.7 MB (6.6 MB an hour;
  363 batches and 38.9 MB before unchanged units were left out). Each real change to the bags is a batch within
  30 seconds; a quieter evening (a change every few minutes) stays at a few MB. Fewer megabytes for steady looting
  would need units to wait longer than 30 seconds.
- Without `C_Log` the records are dropped. The seq still counts.
- Credit: the padding trick comes from Witchcraft's LogCarrier (github.com/Geraldlol/witchcraft, MIT). ForeverLink
  uses it too (github.com/hubeiqiao/foreverlink, MIT).

## Reading (helper)

- Every half second the helper reads the complete lines added since its last look (`Stream.poll()` in
  `server/bagboard_server.py`). When the file is shorter than the place read up to, or its first line changed, the game
  has started again, and the helper reads the file from the beginning. At its own start, before it answers requests,
  it reads the whole file.
- A record whose seq is not above the highest seq seen for its session is already known. It is neither journaled nor
  applied again, also after a restart of the helper. An event is also not journaled when the journal has one of the
  same session and seq (it came from the snapshot first, see "Events from the snapshot").
- **Journal**: `data/bagboard-journal-YYYY-MM.jsonl` (the month it was read). Each new record is one JSON line:
  `{"read": epoch seconds, "session", "seq", "type", "char", "at", "data": the payload}`, and `"from": "snapshot"`
  for an event taken from the saved file. Records of unknown types are journaled too. It stays in the personal data folder: never published, never sent anywhere.
- **Thinning** (`thin_journals()`): once a month is over (local time, as the files are named), the helper rewrites
  that month's file keeping every event, edit, `start` and `end` and every fact (`price`), and of the readings (the
  units of `KINDS`, `char` and `bank`) the last of each unit per session in every 10 minutes (slots of 600 seconds
  of epoch time, by the reading's `at`), so also the session's last. Kept lines stay as they were, in their order;
  an event is kept whatever its origin (stream or snapshot), so `/events` answers the same before and after. The
  current month is never thinned. It runs at the helper's start, before requests are answered, and then every hour
  (`watch_journal()`). The new file is written next to the old one (`.thinning`) and put in its place; a failed
  rewrite leaves the old file and is tried again at the next look. A thinned month keeps one reading per unit and
  slot, so thinning it again drops nothing; `data/bagboard-journal-thinned.json` (`{"version": 1, "files": {name:
  {"size", "mtime"}}}`) names the files thinned, which are not read again unless they changed. A 330 MB month
  thins in about half a second (measured on a made-up file).
- **Store**: `data/bagboard-stream.json`: `{"version": 1, "sessions": {session: {"char", "seq": highest seen, "read":
  last read, "start", "addon", "build", "end": seq of the end record, "last": the end record's `last`, "gaps"}},
  "latest": {key: {"type", "addr", "at", "session", "seq", "value"}}, "journal": {"file", "size"}}`. A session
  nothing was read from for 90 days is dropped. `latest` holds, per unit or keyed fact, the newest observation the
  stream brought (key: the JSON of `[type] + addr`, for example `["char", "Olpheer - Heathbloke"]`; `value`: the
  observed fields), until the snapshot has one at least as new. `journal` is the journal file and its length when the
  store was saved.
- One look takes its records over in three steps: edits into the notes, then the journal, then the store. Each
  can be repeated without doubling anything, so a helper stopped between them reads the same lines again at its
  start: `latest` takes an observation by its stamp; an edit record is taken once per session and seq
  (`bagboard-ingame.json` keeps, under `"stream"`, per session the seq of the newest edit record taken over, written
  in the same step as the notes); the journal lines written after the store's `journal` length name records that
  are not journaled again (`Stream.journaled_since_save()`).
- When the notes or the journal cannot be written, nothing of that look is remembered (the journal is cut back to
  its length before), and the same lines are read again at the next look.

## Gaps and the stream state

- **Gaps**: seq counts every reading, also one never written (a unit replaced while it waited), so a missing seq
  is no sign of a lost line. `prev` is: when a record's `prev` is above the highest seq read of its session, the
  lines of the records after that one up to `prev` were written but never read (`Stream.check_gap()`). The helper
  prints it and keeps it in the store, `sessions[session].gaps = [{"after": highest seq read before, "before": seq
  of the record that showed it, "at", "read", "healed"}]` (20 per session at most; `sessions[session].at` is the
  `at` of the last record read). A unit lost that way is right again with its next whole reading. A gap counts as
  healed once a `char` record of the session's character with a seq after the record that showed the gap is read
  (`Stream.heal_gaps()`, kept as `healed` in the store), or once the snapshot ends with a reading at or after it
  (`BagBoardDB.session` and `seq`), because the snapshot holds everything as of then. A later `char` record does not
  bring back a lost `bank` unit, `price` or `edit` record: a bank unit comes back with the next bank visit or the
  snapshot, prices with the next price scan or the snapshot, an edit with the snapshot (it stays in
  `BagBoardDB.edits` until the helper took it over; after a crash it is lost). Lines lost at the very end of a
  session (a crash) show no gap: no later record names them. Lines without `prev` are not checked.
- **Stream state** (`Stream.state()`, GET `/mtime` as `stream`): `{"live": whether a unit or fact the stream brought
  is newer than the snapshot and in use, "read": when the helper read the last record (epoch seconds, null before
  any), "at": that record's at, "session", "char", "gaps": [{session, char, after, before, at, read, healed}]}`, the
  last 20 gaps of the sessions kept. The page shows "live, last record 5 s ago" or "snapshot" before its status, and
  "lines lost" while a gap is not healed.
- In game, `/bb` prints the session, the records written and how long ago the last batch was, or that the client
  has no `C_Log`.

## Stamps and the merge

Every observation has a stamp `(at, session, seq)`: `at` is `time()` when the addon read the game, `session` and
`seq` the reading's. In a record they are the payload's `at` and the line's session and seq; in the snapshot each unit
keeps its own, `BagBoardDB.chars[character].stamps[unit] = {at = …, session = "…", seq = …}`, and
`BagBoardDB.session` and `seq` name the reading the snapshot ends with.

The helper's state is the snapshot merged with the store's `latest` (`game_state()`, `merge_state()`), unit by unit
and fact by fact: the newest observation wins, by `at`, then the session by its start time (the number its ID begins
with, so a session whose start record was never read is ordered too), then seq. Equal stamps are the same reading.
It does not matter which way an observation came or which arrived last. A unit replaces the earlier one whole: a
field it lacks is gone. A fact replaces only its key. A store entry the snapshot has caught up with is dropped.

A snapshot without stamps (an addon before 0.12.0) counts as read at the unit's fallback field (`updated` for
`char`), before every session of that second; so does one whose stamp is older than that field (an older addon kept
a newer one's stamp from the saved file).

Adding a unit or a keyed fact changes neither reader nor merge:

- Addon: a unit is an entry in `UNITS` (its fields of the character's table) and a `stampUnit(kind)` call at the end
  of the reading. A fact goes out with `emit(type, payload)`, its key in the payload, and keeps a stamp per key in
  its saved table.
- Helper: an entry in `KINDS`: `UnitKind(type, fields, fallback)` (fields of `chars[c]`, stamp in
  `chars[c].stamps[type]`), or `FactKind(type, container, key, values, stamps, fallback)` (`container(payload)` the
  path to a table of `BagBoardDB`, `key(payload)` the key, `values` payload field to map of that table; stamp in
  `table[stamps][key]`, fallback `table[fallback]`). Both turn a payload into observations (`observations()`);
  types not in `KINDS` are journaled only.
- A row in the table below.

Facts of many keys: where one reading gives many keys at once (the prices), the addon's `emitFacts(type, base,
rows)` sends them many to a record, as maps of key to value in the shape of the table they go into, split so that every
record stays one line (1,600 bytes of payload), each record with its own seq; it returns the seq of each record and
its keys, for the stamps. On the helper's side such a kind is a `FactKind` with `key` `None`: a record names every key
found in any of its maps, and each key is an observation of its own, merged and stamped on its own. A key the reading
did not name stays as it was. `floor=False` lets a table keep keys with stamps older than its fallback (keys not read
again); `newest` sets a field of the merged table to the newest stamp's `at`.

## Events

An event is something that happened in game, recorded once and never replaced (a zone change, later a sale, a
loot, a landing). It is a record type of its own, one per kind of event, next to readings and facts. The board's
state comes from readings and facts alone; events are journaled for the agent and never merged
(`docs/adr/0001-events-beside-readings.md`). The design is in `.scratch/agent-events/spec.md`.

- **Addon**: `recordEvent(kind, fields)` records one. It adds `c` (the character), `at` (now) and, where the game
  gives one, the place: `map` (the UI map ID, `C_Map.GetBestMapForUnit`) and `x`, `y` in percent with one decimal
  (`C_Map.GetPlayerMapPosition`; `playerPlace()`). Inside an instance (`IsInInstance()`), or where the map or the
  position is missing or a secret value, the place is left out; fields that set `map` themselves keep theirs, and
  an event recorded later than it happened (a loot window at its close, a flight once in the air, `money`) takes the
  place of the moment it happened (`placeNow()`, `map` false for none). The
  event takes the next seq (the counter counts readings and events) and, when written, `prev` like every record.
  Fields name items, quests, recipes and currencies by ID, NPCs by ID and name, objects, zones and subzones by
  name; never another player's name or GUID.
- **Writing**: an event is queued with a deadline of 5 minutes (`EVENT_WAIT`) and no urgency. `flush()` writes the
  pending events with any other record that is due (a unit, an edit, prices, the start record); when only events are
  pending and none is due, it puts them back and waits for the first deadline: an event alone costs one padding at
  most every 5 minutes, an event next to a reading none. A unit that changed nothing does not carry them (it is
  not written). At logout and `/reload` they go out in the handler with everything else; a crash loses those not
  written yet, as it loses readings.
- **Helper**: every record type that is neither session control (`start`, `end`), an `edit`, nor one of `KINDS`
  (readings and facts) is an event (`is_event()`). It is journaled like every record; nothing else happens to it, so
  a new event type needs no change in the helper. `/data` and `/mtime`'s `version` do not change with events.
- `/bb` prints how many events the session recorded and how many it wrote, after the stream's line.

### Events from the snapshot

- **Addon**: `recordEvent()` also keeps every event in the saved data, `BagBoardDB.events = { { session, seq, type,
  data } }` (`keepEvent()`), oldest first, the newest 2,000 (`EVENTS_KEPT`; the oldest dropped first), for the whole
  account. `data` is the payload as recorded (`c`, `at`, the place and the event's fields), without `prev`. 2,000
  zone events are about 300 KB of saved file.
- **Helper**: whenever the saved file changed (`take_snapshot_events()`, from the watcher every two seconds and once
  at start after the log), every event of that list the journal does not have is journaled, with `"from":
  "snapshot"` and `read` the time the helper took it (`Stream.take_snapshot_events()`). Duplicates are recognised by
  each record's own session and seq (`Stream.event_keys()`, every event of the journal, read once and kept up to
  date), not by the session's highest seq, in both directions: the snapshot fills in exactly the events the log did
  not bring (a session played with the helper stopped and the log emptied by a game start since, lines that never
  reached the file), and the log reader does not journal again an event the snapshot brought first. The store's
  sessions (highest seq, gaps) are not changed by the snapshot's events.
- `/events` and `/now` serve them exactly like streamed ones: the line's `read` and `from` are left out.
- `/data` and its `version` leave `BagBoardDB.events` out, and `BagBoardDB.flights` (a flight not landed yet, kept
  so that a new session finishes it) as well (`NOT_BOARD`, `game_state()`); the board never needs them.

### GET /events

The journaled events of every month, oldest first (by `at`, then the session's start, then seq), as
`{"events": [{"session", "seq", "type", "char", "at", "data": the payload without c, at and prev}]}`. Readings,
facts, edits and session control records are left out. Filters, all optional, combined: `char` (the character's
key), `session`, `type` (several, comma-separated), `since` and `until` (epoch seconds, inclusive, on `at`),
`limit` (only the newest N). A filter that cannot be read gives 400. Same Host and Origin checks as every endpoint.

### GET /now

Where a character is and what it has, `?char=<key>`, by default the character of the last record the stream brought
(404 for a character the helper knows nothing of). Put together from parts (`NOW_PARTS` in the helper, each a
function of the character's events, its sessions and the merged game data giving some of the fields; a new field is
a new part):

| Field | What |
|---|---|
| `char` | the character's key |
| `live` | its newest session has not ended and still has lines in the log, which starts over at every game start (`Stream.in_log()`): after a crash it stays live until the game starts again, since nothing tells the helper earlier |
| `session`, `last` | that session; `last`: `{at, read}` of its last record |
| `place` | `{zone, subzone, instance, map, x, y, at, event}` from its newest event naming a zone (`map`, `x`, `y` null where that event had no place) |
| `position` | `{map, x, y, at, event}` from its newest event with a place |
| `flight` | `{from, to, cost, at, session}` of its newest `flight` event while no `land` came after it (a `/reload` in the air keeps it: the new session's `land` closes it), else null |
| `gold`, `level` | `{copper, at}` and `{value, at}` from its newest character reading (snapshot or stream) |
| `events` | its last 20 events, oldest first, as `/events` serves them |

For a character not logged in these are the last known values, each with its time.

### Gold

Every change of a character's gold has a cause: the events that move money carry it in their own fields, and a
change none of them accounts for is a `money` event. So the events of a session add up exactly to its change in
gold, the gold of its last reading (`char`'s `money`) less that of its first, and no change is counted twice. The
money each event moved, in copper (+ received, - paid; fields missing count 0):

| Event | Gold |
|---|---|
| `sell` | + `money` |
| `buy`, `buyback`, `ahbuy` | - `price` |
| `repair` | - `cost` (0 when `guild`) |
| `flight`, `cancel` | - `cost` |
| `post` | - `deposit` |
| `ahsold`, `ahwon` | + `money` (`ahwon`'s `price` was paid at the purchase, its `ahbuy`) |
| `turnin` | + `money` |
| `loot` | + the `money` of its slots |
| `mailsent` | - `money` - `postage` (`cod` is the receiver's to pay) |
| `mailtaken` | + `money` - `cod` |
| `money` | + `change` |

The addon adds up, per window, the changes of gold and the money of the events (the addon's `money` module); what is left in
a window when it looks is a `money` event. A change in one window and an event of the same money in another cancel
out. Whatever the events got wrong (a purchase the server refused, a price that was not what the merchant took), the
`money` event makes up the difference, so the sum holds. What has no event of its own comes as `money`: a trainer's
fee, a trade, a bid below the buyout, an outbid refund, the guild bank, a quest that costs gold. A crash loses the
changes not yet looked at, as it loses events.

### Currencies

A currency (Merchant's Favor, 3402) is counted twice on purpose: a currency looted or paid by a quest appears in
that event (a `loot` slot `{currency, n}`, `turnin`'s `currencies`), which says where it came from, **and** as a
`currency` event, which says that the amount changed; one spent at a merchant appears in `buy`'s `costs` and as a
`currency` event. To add up a currency, sum the `change` of its `currency` events only: they cover every change,
whatever caused it, and the session's `currency` events add up to the change of its amount. The loot slots,
`turnin.currencies` and `buy.costs` are never added to them; read them only to say where a gain came from or what a
purchase cost. (Gold is not like this: no event repeats another's gold, see "Gold".)

## Records

| Type | Payload (besides `c`, `at`) | Unit or keyed fact | Key | Urgency | Trigger | What the helper does |
|---|---|---|---|---|---|---|
| `start` | `v` addon version (`## Version`), `b` build stamp (`BagBoardBuild`) | session control | session | urgent | `PLAYER_LOGIN`, also after `/reload` | notes the session in the store |
| `end` | `sent`: records the session wrote, this one included; `last`: the session's last seq, which is the end record's own (the snapshot written at the same moment ends with it, `BagBoardDB.seq`; not in lines of addon 0.13.0 and before) | session control | session | at once, in the logout handler | `PLAYER_LOGOUT` (logout, `/reload`, quitting) | notes the end and `last` in the store, drops parts of records of the session still incomplete |
| `char` | the character unit's fields (the addon's `UNITS.char`): `name`, `realm`, `class`, `classFile`, `race`, `faction`, `locale`, `ruleset`, `region`, `bags`, `slots`, `free`, `equipped`, `items`, `questLog`, `skills`, `talents`, `level`, `money`, `questie`, `auctionator`, `addonVersion`, `addonBuild`, `updated`, as in `BagBoardDB.chars[c]`; `at` is the end of the scan | unit | character | within 30 s, a later scan replacing a waiting one; usually in several parts | every scan (`scan()`: login, bags, money, level, quests, skills, talents, equipment) | newest wins against the snapshot's `stamps.char`, then served and used by the recommendations |
| `bank` | the bank unit's fields (`UNITS.bank`): `bank`, `bankSlots`, `bankFree`, `bankUpdated`, `bankItems` (the bank's items as `items` describes them); `at` is the end of the scan | unit | character | within 30 s, like `char` | a scan while the bank is open (`BANKFRAME_OPENED`, bag and bank slot changes); a scan with the bank closed sends none | newest wins against the snapshot's `stamps.bank` (fallback `bankUpdated`); then the character's `items` describe exactly what `bags`, `bank` and `equipped` hold, missing ones from `bankItems` |
| `price` | `h` the auction house (`priceKey()`: realm and faction), `p` item to auction price in copper, `age` item to days since Auctionator saw it, `v` item to merchant price in copper (may be a fraction); only items with an auction or a merchant price whose values (price, age or merchant price) differ from the saved table's, so a login sends nothing until Auctionator learned something new (addon 0.13.2); `at` is the scan | keyed fact, many keys to a record | auction house, item | urgent; a full scan is about 75 records of one line (2,300 items: 173 KB of log with the padding, measured in the mock) | `scanPrices()`: 8 s after login, a second after `AUCTION_HOUSE_CLOSED`, `/bb sync` | per item into `prices[h].p`, `.age`, `.v` (a key the record lacks goes from that map), newest stamp against the snapshot's `prices[h].stamps[item]`, fallback `prices[h].at` for a table without stamps; an item the snapshot has neither a stamp nor a value for keeps the stream's copy (read only by another client); the merged table's `at` is the newest price's |
| `zone` (event) | `zone` (`GetRealZoneText()`), `subzone` (`GetSubZoneText()`, "" for none), `instance` (in an instance or not), and the place (`map`, `x`, `y`) where there is one | event | none | rides along, at most 5 min | `PLAYER_ENTERING_WORLD` (every login, `/reload` and loading screen: a session's first zone event says where it starts), `ZONE_CHANGED`, `ZONE_CHANGED_INDOORS`, `ZONE_CHANGED_NEW_AREA`, when zone, subzone or instance differ from the session's last zone event (a `land` counts as one); none while on a flight (`UnitOnTaxi`) | journaled; `/events`, `/now` |
| `flight` (event) | `from` (the taxi map's node of type `CURRENT`, `TaxiNodeName()`: "Orgrimmar, Durotar"), `to` (the node taken), `cost` (copper, `TaxiNodeCost()`), the place where it was taken; `at` is when the node was taken | event | none | rides along, at most 5 min | a hook on `TakeTaxiNode(slot)` (both taxi UIs call it) reads the taxi map; recorded once `UnitOnTaxi("player")` is true, asked once a second for up to 10 s (else it never took off) | journaled; `/events`; `/now`'s `flight` until a `land` |
| `land` (event) | `zone`, `subzone`, `instance` and the place where the character is now; `to` (the destination taken, when known); `arrived` (true when `to`'s name before the comma is the subzone or the zone, and no early landing was asked for with `TaxiRequestEarlyLanding`); `took` (seconds since the node was taken; not with `signal` "login"); `signal`: `taxi` (the look once a second found `UnitOnTaxi` false), `control` (`PLAYER_CONTROL_GAINED` with the taxi off, or up to 2 s before the look saw it), `login` (a new session found a flight of an earlier one already on the ground: logged out in the air, a crash); `resumed` (true when the flight was taken in an earlier session, as after a `/reload` in the air) | event | none | rides along, at most 5 min | the end of a flight; the flight is kept in `BagBoardDB.flights[character]` until then, so a new session watches on from `PLAYER_ENTERING_WORLD` and its `land` has no `flight` of its own. **Unchecked in the real client**: whether `UnitOnTaxi` turns false at the landing, whether `PLAYER_CONTROL_GAINED` fires then, whether the taxi map still answers in the hook, and the node names' form | journaled; `/events`; `/now`'s `place` |
| `bind` (event) | `inn` (`GetBindLocation()`, the inn's subzone name) and the place | event | none | rides along, at most 5 min | `HEARTHSTONE_BOUND`, read 0.5 s later | journaled; `/events` |
| `death` (event) | `zone`, `subzone`, `instance`, the place where it died, and `corpse` `{map, x, y}` (`C_DeathInfo.GetCorpseMapPosition` on the player's map or those above it; none in an instance or where it does not answer) | event | none | rides along, at most 5 min | `PLAYER_DEAD` (one per death; a session that starts dead records none). Unchecked in the real client: whether the corpse position answers at `PLAYER_DEAD` | journaled; `/events`; `/now`'s `place` |
| `alive` (event) | `zone`, `subzone`, `instance` and the place; `released` (true: back in the body after releasing the spirit; false: resurrected without a release) | event | none | rides along, at most 5 min | `PLAYER_UNGHOST`, or `PLAYER_ALIVE` while not a ghost (`PLAYER_ALIVE` also comes at the release, as a ghost, and records nothing) | journaled; `/events`; `/now`'s `place` |
| `buy` (event) | `item` (item ID), `count` (pieces), `price` (copper for them all: the merchant's price per stack times `count` over the stack size, rounded), `costs` (only for items that also cost currencies or items: `[{currency or item, count}]`), `npc` and `name` (the merchant's NPC ID and name), the place | event | none | rides along, at most 5 min | a hook on `BuyMerchantItem(index, quantity)` (no quantity: one stack), price from `C_MerchantFrame.GetItemInfo` (else `GetMerchantItemInfo`); none when the character cannot pay the gold. Not confirmed by the server: a purchase refused for another reason (bags full) is recorded all the same; buying by dragging (`PickupMerchantItem`) is not seen. Unchecked in the real client | journaled; `/events`, `/now` |
| `sell` (event) | `item`, `count` (the stack), `money` (copper the merchant paid, the buyback list's price), `why` (`toss`: the automatic selling of Toss items and of the rest beyond a Keep amount; `guard`: sold again after the sell guard's "Sell it"; absent: sold by hand), `npc`, `name`, the place | event | none | rides along, at most 5 min | one per new entry at the end of the merchant's buyback list (`checkSales()`, the sell guard's watch, also with the guard off), looked at on `MERCHANT_SHOW`, `MERCHANT_UPDATE` and `BAG_UPDATE_DELAYED`; a stack sold while more than twelve are sold between two looks is missed. The buyback functions are unchecked in the real client | journaled; `/events`, `/now` |
| `buyback` (event) | `item`, `count`, `price` (copper paid back), `why` (`guard`: the sell guard undid the sale; absent: bought back by hand), `npc`, `name`, the place | event | none | rides along, at most 5 min | an entry gone from the buyback list while the rest stayed in order (a buyback and a sale between the same two looks record neither buyback). Unchecked in the real client | journaled; `/events`, `/now` |
| `repair` (event) | `cost` (copper, `GetRepairAllCost()`), `guild` (true when the guild bank paid), `npc`, `name`, the place | event | none | rides along, at most 5 min | a hook on `RepairAllItems(guild)`, the cost read in the hook (assumed to be the cost before repairing, as the server has not answered yet: unchecked in the real client); none when there is nothing to repair or the character cannot pay. Repairing a single item (the repair cursor) is not recorded here | journaled; `/events`, `/now` |
| `craft` (event) | `recipe` the recipe's spell ID, `item` the product's item ID and `count` how many (what the client says was made; without that, the recipe's product and its fixed number, else 1), `enchant` true for a recipe without a product; without `recipe` for a result no recipe cast came with; the place | event | none | rides along, at most 5 min (the bags' reading after it carries it) | one per go: the player's `UNIT_SPELLCAST_SUCCEEDED` of a recipe spell (`C_TradeSkillUI.GetRecipeInfo` knows it, or the scanned recipe lists have it; gathering and other units' casts are none), paired with `TRADE_SKILL_ITEM_CRAFTED_RESULT` (`itemID`, `quantity`), which may come before or after it or not at all: the two wait 2 s (`CRAFT_PAIR`) for each other. Unchecked in the real client: the order of the two, and whether `GetRecipeInfo` answers with the profession window closed | journaled; `/events`, `/now` |
| `mailsent` (event) | `to` the receiver's character key when it is one of the player's own characters (one `BagBoardDB.chars` knows, on this realm unless the name says another), otherwise no `to` and no name; `items` a list of `{item, count}` (left out when none), `money` sent, `cod`, `postage` (copper, each left out when 0); the place | event | none | rides along, at most 5 min | a post-hook on `SendMail` reads the send slots (`GetSendMailItem`, `GetSendMailMoney`, `GetSendMailCOD`, `GetSendMailPrice`); recorded at `MAIL_SEND_SUCCESS`, dropped at `MAIL_FAILED` | journaled; `/events`, `/now` |
| `mailtaken` (event) | `from` the sender's character key when it is one of the player's own characters, otherwise `"other"` (never a name); `items` a list of `{item, count}` taken, `money` taken, `cod` paid for the items (each left out when none); the place | event | none | rides along, at most 5 min | post-hooks on `TakeInboxItem` (one item), `TakeInboxMoney` (the money), `AutoLootMailItem` (everything of one mail): the mail as it is then (`GetInboxHeaderInfo`, `GetInboxItem`), where it is already empty the inbox as last read at `MAIL_SHOW` and `MAIL_INBOX_UPDATE`, each piece counted once. Mail from the auction house (`GetInboxInvoiceInfo` gives an invoice, or the subject is one of the client's `AUCTION_*_MAIL_SUBJECT`) is none: it is the auction events'. The mailbox's close is `PLAYER_INTERACTION_MANAGER_FRAME_HIDE` with type 17 (`MAIL_CLOSED` does not fire on Forever; registered too). Unchecked in the real client: whether the mail still holds what was taken when the hook runs, and that a refused take (bags full) is not recorded | journaled; `/events`, `/now` |
| `post` (event) | `item`, `count`, `bid` (the starting bid, when one was set), `buyout` (for the whole post, also for a commodity), `duration` (hours: 12, 24, 48), `deposit`; all money in copper; the place | event | none | rides along, at most 5 min | a hook on `C_AuctionHouse.PostItem`, `PostCommodity`, `ConfirmPostItem`, `ConfirmPostCommodity` notes the post (a confirmation of the same post is the same post); recorded at `AUCTION_HOUSE_AUCTION_CREATED`, at Auctionator's `selling_auction_created` message (its event bus, internal), or 5 s after the call. Without the hook, Auctionator's message alone gives `item`, `count`, `bid`, `buyout`. Unchecked in the real client: whether the post-hook still sees the item, whether `AUCTION_HOUSE_AUCTION_CREATED` fires, and a post whose confirmation was declined still counts | journaled; `/events`, `/now` |
| `cancel` (event) | `auction` (the auction's ID), `item`, `count`, `bid`, `buyout`, `cost` (the cancel fee); the place | event | none | rides along, at most 5 min | a hook on `C_AuctionHouse.CancelAuction` reads the auction from the owned auctions (never its `bidder`) and `GetCancelCost`; recorded at `AUCTION_CANCELED` of that auction. Unchecked in the real client | journaled; `/events`, `/now` |
| `ahbuy` (event) | `item`, `count`, `price` (all of it, copper), `auction` for an item auction; the place | event | none | rides along, at most 5 min | an item auction: a hook on `C_AuctionHouse.PlaceBid` with at least the buyout (`GetAuctionInfoByID`), recorded at `AUCTION_HOUSE_PURCHASE_COMPLETED` or `ITEM_PURCHASED`; a commodity: `StartCommoditiesPurchase`, the quote of `COMMODITY_PRICE_UPDATED`, `ConfirmCommoditiesPurchase`, recorded at `COMMODITY_PURCHASE_SUCCEEDED` or `COMMODITY_PURCHASED`. The first message of a pair records it; the other one, if the client sends it too, finds it counted. Which messages Forever sends is unchecked | journaled; `/events`, `/now` |
| `ahsold` (event) | `item` (or `name` when the client cannot name its ID), `count`, `money` (received with the mail), `price` (the sale price), `deposit` (returned), `cut` (the auction house's); the place | event | none | rides along, at most 5 min | the auction house's mail as it is taken (hooks on `TakeInboxMoney`, `AutoLootMailItem`, read while the mail still holds it): the invoice (`GetInboxInvoiceInfo`, type `seller`; its player name is never kept), else the subject (`AUCTION_SOLD_MAIL_SUBJECT`). A sale still pending (`seller_temp_invoice`, no money yet) gives nothing until its money comes. The same mail taken again within 10 s (clicked before the server answered) is not recorded again. **Unchecked in the real client** | journaled; `/events`, `/now` |
| `ahexpired` (event) | `item`, `count` (the items back); the place | event | none | rides along, at most 5 min | the auction house's mail taken (`TakeInboxItem`, `AutoLootMailItem`) whose subject is `AUCTION_EXPIRED_MAIL_SUBJECT`. **Unchecked in the real client** | journaled; `/events`, `/now` |
| `ahwon` (event) | `item`, `count`, `price` (what was paid, from the invoice), `money` only if the mail held any; the place | event | none | rides along, at most 5 min | the auction house's mail taken (`TakeInboxItem`, `AutoLootMailItem`): invoice type `buyer` (its player name never kept), else `AUCTION_WON_MAIL_SUBJECT`. The price left the gold at the bid or buyout (`ahbuy`), not at taking. **Unchecked in the real client** | journaled; `/events`, `/now` |
| `loot` (event) | `slots`: every slot of the window, in order, each `{item, n}` (item ID, count), `{money}` (copper, from the coin text with the client's `GOLD_AMOUNT`, `SILVER_AMOUNT`, `COPPER_AMOUNT`) or `{currency, n}` (currency ID, count); `source`: `{kind: "creature", npc, name}`, `{kind: "object", id (the object's entry), name}` (`UnitNameFromGUID`, else the target of the player's last cast within 10 s, never a player's name), `{kind: "fishing"}` (`IsFishingLoot()`), `{kind: "item", item}` (an opened container, `C_Item.GetItemIDByGUID`; without `item` where the window only said `isFromItem`), left out where no source can be read (a secret GUID, in instances); `sources`: every source, only when there are several (area loot); a name the client keeps secret is left out; `at` and the place are those of the opening | event | none | rides along, at most 5 min | the player's own loot window: read at `LOOT_READY` and `LOOT_OPENED` (fast autoloot empties it in between; the fuller reading stays), recorded once at `LOOT_CLOSED`; `GetLootSlotType`, `GetLootSlotInfo`, `GetLootSlotLink`, `GetLootSourceInfo`. Player and pet GUIDs are dropped; the chat's loot messages (others' loot) are never read. Unchecked in the real client: the fishing source, the coin text, the object names | journaled; `/events`, `/now` (position) |
| `kill` (event) | `npc`, `name` (`UnitNameFromGUID`, left out when secret) and the place; `{hidden: true}` for a target the client keeps secret | event | none | rides along, at most 5 min | `PARTY_KILL` with the player's own GUID as the attacker (`UnitGUID("player")`); a kill by anyone else, a secret attacker, and players and pets as targets give none (the combat log is restricted on Forever and not used). **Unchecked in the real client**: the whole signal, hidden targets in particular | journaled; `/events`, `/now` (position) |
| `quest` (event) | `quest` the quest ID, and the place | event | none | rides along, at most 5 min | `QUEST_ACCEPTED` (on Forever only the quest ID; older clients' `(questLogIndex, questID)` read too) | journaled; `/events`, `/now` |
| `turnin` (event) | `quest` the quest ID, `xp`, `money` (copper; both from the event, else the reward panel), `items` every item received as `[{id, n}]` (the fixed rewards, then the chosen one), `choice` the chosen item `{id, n}` (none without a choice), `currencies` `[{id, n}]` offered on the panel (the gain itself is also a `currency` event: sum those, see "Currencies"); `items`, `choice` and `currencies` only when the reward panel was seen; and the place | event | none | rides along, at most 5 min | `QUEST_COMPLETE` reads the reward panel (`GetQuestItemInfo`, `GetRewardXP`, `GetRewardMoney`, `C_QuestOffer.GetQuestRewardCurrencyInfo`), a post-hook on `GetQuestReward(choice)` notes the choice (Questie's auto turn-in calls it too), `QUEST_TURNED_IN(questID, xp, money)` records it. Unchecked in the real client: the hook, the currency function | journaled; `/events`, `/now` |
| `level` (event) | `level` the level after, and the place | event | none | rides along, at most 5 min | `PLAYER_LEVEL_UP(level)` or `PLAYER_LEVEL_CHANGED(old, new)` (unchecked on Forever), once per level | journaled; `/events`, `/now` |
| `rep` (event) | `faction` ID, `name`, `amount` the change (none for a faction seen for the first time, which has `new`), `value` the absolute standing after, `standing` the reaction after (1 Hated to 8 Exalted), `label` its name (`FACTION_STANDING_LABEL<n>`), `progress` and `of`: the points into that reaction and the reaction's size (Honored 3,275 of 12,000); and the place | event | none | rides along, at most 5 min | `UPDATE_FACTION`: every faction's standing read (`C_Reputation.GetFactionDataByIndex`, and `GetFactionDataByID` for those seen before, which a collapsed header hides) and compared with the last one seen in the session; never the chat text. `FACTION_STANDING_CHANGED(factionID)` (documented, unchecked on Forever) reads that one faction; both together give one event. The session's first reading is the baseline | journaled; `/events`, `/now` |
| `skill` (event) | `skill` the skill line ID (only from `C_SkillInfo`), `name`, `rank` and `max` after, `amount` the rank's change (`new` for a skill line seen for the first time); and the place | event | none | rides along, at most 5 min | `SKILL_LINES_CHANGED`: every skill line (`C_SkillInfo.GetSkillLineInfo`, else the older `GetSkillLineInfo`, which has no ID) compared with the last one seen in the session; a change of rank or maximum is an event. The session's first reading is the baseline. Unchecked in the real client: `C_SkillInfo` | journaled; `/events`, `/now` |
| `currency` (event) | `currency` the currency ID (3402 Merchant's Favor), `name`, `change`, `amount` after; and the place. Also comes for a currency a `loot` or `turnin` names, or a `buy` paid with: sum these, never those ("Currencies") | event | none | rides along, at most 5 min | `CURRENCY_DISPLAY_UPDATE(currencyID, quantity, change)`, or without arguments (every currency read again: the currency list and 3402); the amount (`C_CurrencyInfo.GetCurrencyInfo`) compared with the last one seen in the session; a currency not seen before counts from its change. The login's reading is the baseline | journaled; `/events`, `/now` |
| `money` (event) | `change` (copper, + received, - paid), `gold` (the gold after that change), `window` (the window it happened in: `merchant`, `trainer`, `mailbox`, `flightmaster`, `auctionhouse`, `bank` (also the guild's), `trade`, or `unknown`), and the place; `at` and the place are those of the change (its last one, where several in one window add up), not of the moment it is recorded (10 s later, or at logout) | event | none | rides along, at most 5 min | every change of the gold (`PLAYER_MONEY`, `GetMoney()`) that no other event accounts for (see "Gold"): looked at once neither the gold nor an event's money has changed for 10 s and no loot window or flight about to be recorded is open; at logout and `/reload` at once. The window: the one opened last and still open, else the one closed last within 2 s (`*_SHOW`/`*_CLOSED`, `TAXIMAP_OPENED`/`_CLOSED`, `BANKFRAME_OPENED`/`_CLOSED`, `PLAYER_INTERACTION_MANAGER_FRAME_SHOW`/`_HIDE` with its type). A trade's partner is never named. Unchecked in the real client: the order of the money and the events, and the windows' events | journaled; `/events`, `/now` |
| `edit` | `id` item ID, `d` decision (`keep`, `forever`, `auction`, `toss`, `twink`, `craft`) or `""` for cleared; `at` is when it was changed | keyed fact | character, item | urgent | Alt+click menu, `/bb keep\|forever\|sell\|twink\|clear`, the sell guard's "Sell and unmark" | into the notes at once, through the in-game decisions guard |

The guard for edits (`take_edits()`): per character, an edit older than the newest one taken over is dropped. From
the stream, an edit of that same second still counts, because each edit record is taken once by its session and
seq. From the snapshot, it does not. So the snapshot never re-applies an edit that the stream brought, and never
undoes a later change on the page. The guard is per character, not per item (the spec keeps the guard as it was): an
older edit of another item of the same character that arrives late (a line read after a newer edit of that
character, or an edit from the snapshot older than one the stream brought) is dropped too.
