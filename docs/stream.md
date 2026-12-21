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
- **part/total**: always `1/1` so far. The helper drops anything else until records in several parts are written
  (a payload above 1,600 bytes is to be split, with the same seq).
- **Payload**: one JSON object. Every payload has `c` (the character's key, as in `BagBoardDB.chars`) and `at`
  (`time()` when the addon read the game). Objects have sorted keys, number maps are objects, numbers are integers where
  they are whole. Quotes, backslashes and the bytes 0 to 31 are escaped. `|` and UTF-8 are not.
- Only complete lines count. A line may end in `\n` or `\r\n`; which one the real client writes is not yet checked.
  Every other line in the file is ignored: the client's own lines, other addons' lines, the padding and `/bb probe`.

## Writing (addon)

- One writer collects records and writes them in batches. Each batch is followed by one padding: 25 lines of
  4,000 characters (`BBPAD000…`), which make the client write its buffer.
- An urgent record waits up to 1 second for others to join its batch. There is at most one padding every 2 seconds, so an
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
  last read, "start", "addon", "build", "end": seq of the end record}}}`. A session nothing was read from for 90
  days is dropped. Later tickets add units and facts with their stamps beside `sessions`.
- When the notes cannot be written, nothing of that look is journaled or remembered, and the same lines are read
  again at the next look.

## Records

| Type | Payload (besides `c`, `at`) | Unit or keyed fact | Key | Urgency | Trigger | What the helper does |
|---|---|---|---|---|---|---|
| `start` | `v` addon version (`## Version`), `b` build stamp (`BagBoardBuild`) | session control | session | urgent | `PLAYER_LOGIN`, also after `/reload` | notes the session in the store |
| `end` | `sent`: records the session wrote, this one included | session control | session | at once, in the logout handler | `PLAYER_LOGOUT` (logout, `/reload`, quitting) | notes the end in the store |
| `edit` | `id` item ID, `d` decision (`keep`, `forever`, `auction`, `toss`, `twink`, `craft`) or `""` for cleared; `at` is when it was changed | keyed fact | character, item | urgent | Alt+click menu, `/bb keep\|forever\|sell\|twink\|clear`, the sell guard's "Sell and unmark" | into the notes at once, through the in-game decisions guard |

The guard for edits (`take_edits()`): per character, an edit older than the newest one taken over is dropped. From
the stream, an edit of that same second still counts, because the store already keeps each record from being applied
twice. From the snapshot, it does not. So the snapshot never re-applies an edit that the stream brought, and never
undoes a later change on the page.
