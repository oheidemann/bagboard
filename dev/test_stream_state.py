"""Whether the stream is working: the helper notices lost lines, and tells the page (GET /mtime, "stream") whether
the data it serves is live from the stream or only from the snapshot, and when the last record came. In game, /bb
says the same from the addon's side.

    /usr/bin/python3 -m unittest dev.test_stream_state      (or discover dev)

The tests look only at what the helper serves, at the log the mocked addon writes and at the game's chat.
"""
import json
import os
import time
import unittest

from rig import RigTest
from test_stream_units import KEY, loot, records, unloot

NO_PRICES = "BagBoardNotes.priceIDs = {}"      # no price records: these tests count the start and char records


class StreamStateTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def stream(self, helper):
        return helper.get("/mtime").get("stream") or {}

    def bags(self, helper):
        chars = (helper.get("/data").get("db") or {}).get("chars") or {}
        return (chars.get(KEY) or {}).get("bags") or {}

    def written(self, kind=None):
        """The records in the log: [(session, seq, type, part, total, payload text, line)]."""
        return records(self.scratch.log_lines(), kind)


class LostLines(StreamStateTest):
    def test_a_dropped_line_is_served_as_a_gap_and_the_next_whole_reading_puts_the_data_right(self):
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)
        self.game.advance(40)
        lost = self.written("char")[-1]
        self.scratch.drop_log_lines(lambda line: line == lost[6])
        loot(self.game, 4338, 3, bag=1, slot=7)
        self.game.advance(31)
        after = self.written("char")[-1]
        helper = self.start_helper()
        state = helper.wait_for(lambda: self.stream(helper).get("gaps"))
        self.assertEqual(len(state), 1)
        gap = state[0]
        self.assertEqual((gap["session"], gap["before"]), (after[0], after[1]))
        self.assertLess(gap["after"], lost[1])
        self.assertFalse(gap["healed"])
        self.assertIn("lost", helper.log_text())
        # The reading after the lost one is whole: the bags are right.
        bags = helper.wait_for(lambda: self.bags(helper).get("4338") and self.bags(helper))
        self.assertEqual((bags["2592"], bags["4338"]), (5, 3))
        # The session's snapshot covers whatever the lost line held.
        self.game.reload()
        helper.wait_for(lambda: all(g["healed"] for g in self.stream(helper)["gaps"]))

    def test_a_gap_is_healed_by_the_next_whole_reading_of_the_character_without_a_snapshot(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        loot(self.game, 2592, 5)
        self.game.advance(31)
        lost = self.written("char")[-1]
        self.scratch.drop_log_lines(lambda line: line.split("[Lua] ")[-1].startswith(
            "BagBoard/1 %s %d " % (lost[0], lost[1])))
        loot(self.game, 4338, 3, bag=1, slot=7)             # its record shows the gap
        self.game.advance(31)
        helper = self.start_helper()
        gaps = helper.wait_for(lambda: self.stream(helper).get("gaps"))
        self.assertEqual([g["healed"] for g in gaps], [False])
        unloot(self.game, bag=1, slot=7)                    # a later whole reading of the character
        self.game.advance(31)
        helper.wait_for(lambda: "4338" not in self.bags(helper))
        self.assertEqual([g["healed"] for g in self.stream(helper)["gaps"]], [True])
        self.assertFalse(os.path.exists(self.scratch.saved()))
        self.assertEqual(self.bags(helper).get("2592"), 5)

    def test_a_reading_replaced_before_it_was_written_is_no_gap(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)                    # replaces the login scan still waiting: its seq is never written
        self.game.advance(40)
        loot(self.game, 4338, 3, bag=1, slot=7)
        self.game.advance(31)
        helper.wait_for(lambda: self.bags(helper).get("4338"))
        self.game.logout()
        helper.wait_for(lambda: self.stream(helper).get("read") and self.written("end"))
        time.sleep(1)
        self.assertEqual(self.stream(helper).get("gaps"), [])


class SessionEnds(StreamStateTest):
    def journal(self):
        return self.scratch.read_data("bagboard-journal-%s.jsonl" % time.strftime("%Y-%m")) or []

    def test_the_end_record_names_the_sessions_last_seq_which_the_snapshot_ends_with(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)
        self.game.advance(40)
        self.game.logout()
        end = self.written("end")[-1]
        payload = json.loads(end[5])
        self.assertEqual(payload["last"], end[1])
        self.assertEqual(payload["sent"], len({r[1] for r in self.written() if r[0] == end[0]}))
        db = helper.wait_for(lambda: helper.get("/data").get("db"))
        self.assertEqual((db["session"], db["seq"]), (end[0], end[1]))
        ends = helper.wait_for(lambda: [r["data"] for r in self.journal() if r["type"] == "end"])
        self.assertEqual([e["last"] for e in ends], [end[1]])

    def test_reload_writes_a_snapshot_with_the_streams_stamps_and_nothing_served_changes(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)
        self.game.advance(40)
        helper.wait_for(lambda: self.bags(helper).get("2592"))
        before = helper.get("/data")["db"]["chars"][KEY]
        notes = helper.get("/notes")
        journaled = len(self.journal())
        self.assertTrue(self.stream(helper)["live"])
        self.game.reload()                          # end record, padding and snapshot at the same moment
        helper.wait_for(lambda: not self.stream(helper)["live"])
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY], before)
        self.assertEqual(helper.get("/notes"), notes)
        helper.wait_for(lambda: len(self.journal()) > journaled)
        time.sleep(1)
        self.assertEqual([r["type"] for r in self.journal()[journaled:]], ["end"])
        self.assertEqual(self.scratch.read_data("bagboard-stream.json")["latest"], {})

    def test_a_record_left_incomplete_is_dropped_when_its_session_ends_also_if_its_part_comes_late(self):
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)                    # replaces the login scan: the only char record
        self.game.advance(40)
        parts = self.written("char")
        self.assertEqual(len({p[1] for p in parts}), 1)
        self.assertGreater(parts[-1][4], 2)
        lost = [p for p in parts if p[3] == 2][-1][6]
        self.scratch.drop_log_lines(lambda line: line == lost)
        self.game.logout()
        self.scratch.remove_saved()                 # only the log tells
        self.scratch.append_log([lost])             # the missing part, after the session's end
        helper = self.start_helper()
        time.sleep(1)
        self.assertEqual(self.bags(helper), {})
        self.assertEqual([r["type"] for r in self.journal()], ["start", "zone", "end"])   # with the login's zone event


class LiveOrSnapshot(StreamStateTest):
    def test_with_only_a_snapshot_the_state_says_so_and_after_a_record_it_is_live_with_the_records_time(self):
        self.game.start()
        self.game.run(NO_PRICES)
        loot(self.game, 2592, 5)
        self.game.advance(3)                        # scanned, not streamed yet
        self.game.logout()
        self.scratch.empty_log()                    # the game started again since: only the snapshot is left
        helper = self.start_helper()
        helper.wait_for(lambda: self.bags(helper).get("2592"))
        state = self.stream(helper)
        self.assertEqual((state["live"], state["read"], state["gaps"]), (False, None, []))

        self.game.login()
        self.game.run(NO_PRICES)
        loot(self.game, 4338, 3, bag=1, slot=7)
        self.game.advance(35)
        sent = self.written("char")[-1]
        helper.wait_for(lambda: self.bags(helper).get("4338"))
        state = self.stream(helper)
        self.assertTrue(state["live"])
        self.assertEqual((state["session"], state["char"]), (sent[0], KEY))
        payload = json.loads("".join(r[5] for r in self.written("char") if r[:2] == sent[:2]))
        self.assertEqual(state["at"], payload["at"])
        self.assertLess(abs(state["read"] - time.time()), 10)

        # The session's snapshot catches up with the stream: from the snapshot again, the last record still known.
        self.game.logout()
        state = helper.wait_for(lambda: not self.stream(helper)["live"] and self.stream(helper))
        self.assertEqual(state["session"], sent[0])


class InGame(StreamStateTest):
    def test_bb_reports_the_session_the_records_sent_and_the_last_write(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)                       # the start record, the login's zone event and scan are out
        session = self.written("start")[-1][0]
        self.game.slash("")
        line = [l for l in self.game.chat_lines() if "stream" in l.lower()]
        self.assertEqual(len(line), 1, self.game.chat_lines())
        self.assertIn(session, line[0])
        self.assertIn("3 records sent", line[0])
        self.assertIn("last write 8 s ago", line[0])

    def test_bb_says_when_the_game_has_no_log(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.run("C_Log = nil")
        self.game.slash("")
        self.assertTrue(any("stream off" in l.lower() for l in self.game.chat_lines()), self.game.chat_lines())


if __name__ == "__main__":
    unittest.main()
