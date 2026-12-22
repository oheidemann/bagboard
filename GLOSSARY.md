# BagBoard

What the game tells the helper about the player's own characters, and the words for its parts.

## The stream

**Stream**:
What the addon tells the helper while the game runs, as a sequence of records.
_Avoid_: feed, channel

**Record**:
One message of the stream: a reading, a fact, an event or a fault.
_Avoid_: line, message

**Session**:
One run of the addon, from a login or `/reload` to the next logout or `/reload`.

**Snapshot**:
The saved data the game writes at `/reload`, logout and quitting.
_Avoid_: saved file (when the content is meant), dump

**Journal**:
The helper's permanent list of every record it received, kept in the personal data folder and never published.
_Avoid_: history, log (the log is the game's file)

## State

**Unit**:
A part of a character's state that is always observed whole, such as its bags or its bank.

**Reading**:
One observation of a unit at one moment; a newer reading of the same unit replaces it.
_Avoid_: scan (that is the addon's act of reading), update

**Fact**:
A single keyed value observed on its own, such as one item's auction price; a newer observation of the same key replaces it.

**Observation stamp**:
When and in which session a reading or fact was observed; the newer stamp wins.

## What happened

**Event**:
Something that happened in game, recorded once and never replaced, such as a sale, a loot or entering a zone. Events explain how the state came about; they are not the state.
_Avoid_: change, delta, diff

**Agent**:
A program that answers the player's questions about what their characters are doing and did, from the journal; while playing and afterwards.
_Avoid_: bot, assistant

## BagBoard's health

**Fault**:
A failure of the addon itself: not loading at all, or one of its parts failing while the game runs. Recorded once, like an event, but it says nothing about the play, so it is never one of the events.
_Avoid_: error event, bug, crash (a crash is the game stopping)
