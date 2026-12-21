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
- **seq**: counts every reading of the session, streamed or not, from 1. The addon keeps the latest in `BagBoardDB.seq`.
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
- Only complete lines count. A line may end in `\n` or `\r\n`; which one the real client writes is not yet checked.
  Every other line in the file is ignored: the client's own lines, other addons' lines, the padding and `/bb probe`.

## Writing (addon)

- One writer collects records and writes them in batches. Each batch is followed by one padding: 25 lines of
  4,000 characters (`BBPAD000…`), which make the client write its buffer.
- An urgent record waits up to 1 second for others to join its batch. A unit waits up to 30 seconds from its reading; a
  later reading of the same unit replaces the one waiting (its seq and payload; the earlier deadline stays). A batch is
  written in the order of seq. There is at most one padding every 2 seconds, so an
  urgent record is in the file within about 2 seconds (plus the client's half second).
- At `PLAYER_LOGOUT` (also at `/reload`) the handler itself writes everything pending, the end record and the
  padding. A timer would no longer run.
- Without `C_Log` the records are dropped. The seq still counts.
- Credit: the padding trick comes from Witchcraft's LogCarrier (github.com/Geraldlol/witchcraft, MIT). ForeverLink
  uses it too (github.com/hubeiqiao/foreverlink, MIT).

## Reading (helper)

- Every half second the helper reads the complete lines added since its last look (`Stream.poll()` in
  `server/bagboard_server.py`). When the file is shorter than the place read up to, or its first line changed, the game
  has started again, and the helper reads the file from the beginning. At its own start, before it answers requests,
  it reads the whole file.
- A record whose seq is not above the highest seq seen for its session is already known. It is neither journaled nor
  applied again, also after a restart of the helper.
- **Journal**: `data/bagboard-journal-YYYY-MM.jsonl` (the month it was read). Each new record is one JSON line:
  `{"read": epoch seconds, "session", "seq", "type", "char", "at", "data": the payload}`. Records of unknown types are
  journaled too. It stays in the personal data folder: never published, never sent anywhere.
- **Store**: `data/bagboard-stream.json`: `{"version": 1, "sessions": {session: {"char", "seq": highest seen, "read":
  last read, "start", "addon", "build", "end": seq of the end record}}, "latest": {key: {"type", "addr", "at",
  "session", "seq", "value"}}}`. A session nothing was read from for 90 days is dropped. `latest` holds, per unit or
  keyed fact, the newest observation the stream brought (key: the JSON of `[type] + addr`, for example
  `["char", "Olpheer - Heathbloke"]`; `value`: the observed fields), until the snapshot has one at least as new.
- When the notes cannot be written, nothing of that look is journaled or remembered, and the same lines are read
  again at the next look.

## Gaps and the stream state

- **Gaps**: seq counts every reading, also one never written (a unit replaced while it waited), so a missing seq
  is no sign of a lost line. `prev` is: when a record's `prev` is above the highest seq read of its session, the
  lines of the records after that one up to `prev` were written but never read (`Stream.check_gap()`). The helper
  prints it and keeps it in the store, `sessions[session].gaps = [{"after": highest seq read before, "before": seq
  of the record that showed it, "at", "read"}]` (20 per session at most; `sessions[session].at` is the `at` of
  the last record read). A unit lost that way is right again with
  its next whole reading; a gap counts as healed once the snapshot ends with a reading at or after it
  (`BagBoardDB.session` and `seq`), because the snapshot holds everything as of then. Lines lost at the very end of
  a session (a crash) show no gap: no later record names them. Lines without `prev` are not checked.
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

## Records

| Type | Payload (besides `c`, `at`) | Unit or keyed fact | Key | Urgency | Trigger | What the helper does |
|---|---|---|---|---|---|---|
| `start` | `v` addon version (`## Version`), `b` build stamp (`BagBoardBuild`) | session control | session | urgent | `PLAYER_LOGIN`, also after `/reload` | notes the session in the store |
| `end` | `sent`: records the session wrote, this one included | session control | session | at once, in the logout handler | `PLAYER_LOGOUT` (logout, `/reload`, quitting) | notes the end in the store |
| `char` | the character unit's fields (the addon's `UNITS.char`): `name`, `realm`, `class`, `classFile`, `race`, `faction`, `locale`, `ruleset`, `region`, `bags`, `slots`, `free`, `equipped`, `items`, `questLog`, `skills`, `talents`, `level`, `money`, `questie`, `auctionator`, `addonVersion`, `addonBuild`, `updated`, as in `BagBoardDB.chars[c]`; `at` is the end of the scan | unit | character | within 30 s, a later scan replacing a waiting one; usually in several parts | every scan (`scan()`: login, bags, money, level, quests, skills, talents, equipment) | newest wins against the snapshot's `stamps.char`, then served and used by the recommendations |
| `bank` | the bank unit's fields (`UNITS.bank`): `bank`, `bankSlots`, `bankFree`, `bankUpdated`, `bankItems` (the bank's items as `items` describes them); `at` is the end of the scan | unit | character | within 30 s, like `char` | a scan while the bank is open (`BANKFRAME_OPENED`, bag and bank slot changes); a scan with the bank closed sends none | newest wins against the snapshot's `stamps.bank` (fallback `bankUpdated`); then the character's `items` describe exactly what `bags`, `bank` and `equipped` hold, missing ones from `bankItems` |
| `price` | `h` the auction house (`priceKey()`: realm and faction), `p` item to auction price in copper, `age` item to days since Auctionator saw it, `v` item to merchant price in copper (may be a fraction); only items with an auction or a merchant price; `at` is the scan | keyed fact, many keys to a record | auction house, item | urgent; a full scan is about 75 records of one line (2,300 items: 172 KB of log with the padding, measured in the mock) | `scanPrices()`: 8 s after login, a second after `AUCTION_HOUSE_CLOSED`, `/bb sync` | per item into `prices[h].p`, `.age`, `.v` (a key the record lacks goes from that map), newest stamp against the snapshot's `prices[h].stamps[item]`, fallback `prices[h].at` for a table without stamps; the merged table's `at` is the newest price's |
| `edit` | `id` item ID, `d` decision (`keep`, `forever`, `auction`, `toss`, `twink`, `craft`) or `""` for cleared; `at` is when it was changed | keyed fact | character, item | urgent | Alt+click menu, `/bb keep\|forever\|sell\|twink\|clear`, the sell guard's "Sell and unmark" | into the notes at once, through the in-game decisions guard |

The guard for edits (`take_edits()`): per character, an edit older than the newest one taken over is dropped. From
the stream, an edit of that same second still counts, because the store already keeps each record from being applied
twice. From the snapshot, it does not. So the snapshot never re-applies an edit that the stream brought, and never
undoes a later change on the page.
