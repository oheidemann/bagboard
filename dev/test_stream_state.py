"""Whether the stream is working: the helper notices lost lines, and tells the page (GET /mtime, "stream") whether
the data it serves is live from the stream or only from the snapshot, and when the last record came. In game, /bb
says the same from the addon's side.

    /usr/bin/python3 -m unittest dev.test_stream_state      (or discover dev)

The tests look only at what the helper serves, at the log the mocked addon writes and at the game's chat.
"""
import json
import time
import unittest

from rig import RigTest
from test_stream_units import KEY, loot, records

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
        self.game.advance(40)                       # the start record and the login scan are out
        session = self.written("start")[-1][0]
        self.game.slash("")
        line = [l for l in self.game.chat_lines() if "stream" in l.lower()]
        self.assertEqual(len(line), 1, self.game.chat_lines())
        self.assertIn(session, line[0])
        self.assertIn("2 records sent", line[0])
        self.assertIn("last write 8 s ago", line[0])

    def test_bb_says_when_the_game_has_no_log(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.run("C_Log = nil")
        self.game.slash("")
        self.assertTrue(any("stream off" in l.lower() for l in self.game.chat_lines()), self.game.chat_lines())


if __name__ == "__main__":
    unittest.main()
