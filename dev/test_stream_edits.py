"""Decisions changed in game reach the notes through the stream (General.log) within seconds, without /reload.

    /usr/bin/python3 dev/test_stream_edits.py

The mocked game writes its log lines at once (the client's buffer is left out; the padding is what makes the real
client write). The tests look only at what the helper serves and what it writes into its data folder.
"""
import json
import os
import time
import unittest

from rig import Game, RigTest

KEY = "Olpheer - Heathbloke"
BALG = "|cffffffff|Hitem:4865::::|h[Ruinierter Balg]|h|r"           # in the mocked bags, no decision
LEINEN = "|cffffffff|Hitem:2589::::|h[Leinenstoff]|h|r"


def journal_month(when):
    return "bagboard-journal-%s.jsonl" % time.strftime("%Y-%m", time.localtime(when))


class StreamTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def note(self, helper, item):
        return helper.get("/notes")["chars"].get(KEY, {}).get(item)

    def decision(self, helper, item):
        note = self.note(helper, item) or {}
        return note.get("d") if not note.get("a") else None

    def arrives(self, helper, item, decision):
        """Waits until the player's decision for the item is in the served notes."""
        return helper.wait_for(lambda: self.decision(helper, item) == decision)

    def journal(self):
        return self.scratch.read_data(journal_month(time.time())) or []

    def edits_journaled(self):
        return [r for r in self.journal() if r["type"] == "edit"]


class EditsArriveWithinSeconds(StreamTest):
    def test_an_edit_reaches_the_notes_without_a_reload_exactly_once(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.game.slash("keep " + BALG)
        self.game.advance(2)
        self.arrives(helper, "4865", "keep")
        self.assertFalse(os.path.exists(self.scratch.saved()))
        records = self.edits_journaled()
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual((record["char"], record["data"]["id"], record["data"]["d"]), (KEY, 4865, "keep"))
        self.assertIsInstance(record["session"], str)
        self.assertIsInstance(record["seq"], int)
        self.assertLessEqual(abs(record["read"] - time.time()), 30)
        # The page changes it after that; the snapshot of the next /reload holds the same edit and must not undo it.
        helper.patch("/notes", [{"char": KEY, "id": "4865", "d": "forever"}])
        self.game.reload()
        helper.get("/mtime")
        time.sleep(1.5)
        self.assertEqual(self.decision(helper, "4865"), "forever")
        self.assertEqual(len(self.edits_journaled()), 1)

    def test_a_restarted_helper_neither_applies_nor_journals_an_edit_again(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.game.slash("keep " + BALG)
        self.game.advance(2)
        self.arrives(helper, "4865", "keep")
        helper.patch("/notes", [{"char": KEY, "id": "4865", "d": "forever"}])
        journal = self.journal()
        helper.restart()                                    # reads the whole log again
        time.sleep(1)
        self.assertEqual(self.decision(helper, "4865"), "forever")
        self.assertEqual(self.journal(), journal)
        # The session goes on: the next edit is new and arrives.
        self.game.slash("toss " + LEINEN)
        self.game.advance(2)
        self.arrives(helper, "2589", "toss")
        self.assertEqual(len(self.edits_journaled()), 2)

    def test_a_helper_stopped_before_it_saved_its_store_neither_applies_nor_journals_again(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        helper.wait_for(lambda: self.journal())
        time.sleep(1)
        store = self.scratch.read_data("bagboard-stream.json")      # as it was before the edit was read
        self.game.slash("keep " + BALG)
        self.game.advance(2)
        self.arrives(helper, "4865", "keep")
        helper.patch("/notes", [{"char": KEY, "id": "4865", "d": "forever"}])
        # The helper writes the notes before the journal.
        journal = helper.wait_for(lambda: self.edits_journaled() and self.journal())
        helper.stop()
        # The stop came after the notes and the journal were written, before the store was: its old copy is left.
        self.scratch.write_data("bagboard-stream.json", json.dumps(store))
        helper.start()
        time.sleep(1.5)
        self.assertEqual(self.decision(helper, "4865"), "forever")
        self.assertEqual(self.journal(), journal)
        self.game.slash("toss " + LEINEN)                  # and the session goes on
        self.game.advance(2)
        self.arrives(helper, "2589", "toss")
        self.assertEqual(len(self.edits_journaled()), 2)

    def test_records_the_journal_could_not_take_are_read_again(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        helper.wait_for(lambda: self.journal())
        path = self.scratch.data_path(journal_month(time.time()))
        os.chmod(path, 0o444)                               # the journal cannot be written for a moment
        try:
            self.game.slash("keep " + BALG)
            self.game.advance(2)
            time.sleep(1.5)
        finally:
            os.chmod(path, 0o644)
        self.arrives(helper, "4865", "keep")
        helper.wait_for(lambda: self.edits_journaled())
        self.assertEqual(len(self.edits_journaled()), 1)
        self.assertIn("Could not write the journal", helper.log_text())


class TheLogStartsOver(StreamTest):
    def test_after_a_game_start_the_new_log_is_read_from_its_beginning(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        for word in ("keep", "toss", "forever"):           # three batches: a long first log
            self.game.slash(word + " " + BALG)
            self.game.advance(3)
        self.arrives(helper, "4865", "forever")
        self.game.reload()
        self.game.advance(15)
        self.game.crash()
        self.game.start()                                   # empties the log
        self.game.slash("keep " + LEINEN)
        self.game.advance(2)
        self.arrives(helper, "2589", "keep")

    def test_a_new_log_longer_than_the_old_one_is_read_from_its_beginning_too(self):
        helper = self.start_helper()
        self.game.start()
        self.game.slash("keep " + BALG)
        self.game.advance(2)
        self.arrives(helper, "4865", "keep")
        self.game.crash()
        # The game starts again, and its new log has grown past the place read up to before the helper looks.
        other = os.path.join(self.scratch.dir, "next-General.log")
        game = Game(addon_dir=self.scratch.addon_dir, saved_path=self.scratch.saved(), log_path=other)
        game.start()
        for word, link in (("keep", LEINEN), ("toss", BALG)):
            game.slash(word + " " + link)
            game.advance(3)
        with open(other, "rb") as f:
            new_log = f.read()
        with open(self.scratch.log, "wb") as f:
            f.write(new_log)
        self.arrives(helper, "2589", "keep")
        self.arrives(helper, "4865", "toss")



class OnlyItsOwnLines(StreamTest):
    def setUp(self):
        super().setUp()
        self.helper = self.start_helper()
        self.game.start()
        self.game.slash("keep " + BALG)
        self.game.advance(2)
        self.arrives(self.helper, "4865", "keep")
        self.session = self.journal()[0]["session"]

    def record(self, seq, kind, payload, version=1):
        return "BagBoard/%d %s %d %s 1/1 %s" % (version, self.session, seq, kind, payload)

    def test_other_lines_padding_and_unknown_records_are_passed_over(self):
        now = time.time()
        self.scratch.append_log([
            "12/20 12:56:11.704  [N][Lua] SomeAddon loaded",
            "12/20 12:56:11.705  [W] Client: something the client says",
            "12/20 12:56:11.706  [N][Lua] BagBoard PROBE 1797000000-1234 nopad t=1797000000",
            "12/20 12:56:11.707  [N][Lua] " + "BBPAD" + "0" * 3995,
            "12/20 12:56:11.708  [N][Lua] " + self.record(90, "edit", '{"c":"%s","id":2589,"d":"keep","at":%d}' % (KEY, now), version=9),
            "12/20 12:56:11.709  [N][Lua] " + self.record(91, "weather", '{"c":"%s","at":%d,"rain":true}' % (KEY, now)),
            "12/20 12:56:11.710  [N][Lua] " + self.record(92, "edit", "{not json"),
            "12/20 12:56:11.711  [N][Lua] BagBoard/1 garbage",
        ])
        with open(self.scratch.log, "ab") as f:          # the client may end its lines with \r\n
            f.write(("12/20 12:56:11.712  [N][Lua] " + self.record(
                93, "edit", '{"c":"%s","id":2589,"d":"toss","at":%d}' % (KEY, now)) + "\r\n").encode("utf-8"))
        self.arrives(self.helper, "2589", "toss")
        # The helper writes the notes before the journal.
        types = self.helper.wait_for(lambda: [(r["seq"], r["type"]) for r in self.journal()
                                              if r["seq"] == 93] and [(r["seq"], r["type"]) for r in self.journal()])
        self.assertIn((91, "weather"), types)
        self.assertIn((93, "edit"), types)
        self.assertNotIn(90, [seq for seq, _ in types])
        self.assertTrue(self.helper.running)

    def test_an_unfinished_line_waits_for_its_end(self):
        line = "12/20 12:56:11.712  [N][Lua] " + self.record(
            50, "edit", '{"c":"%s","id":2589,"d":"toss","at":%d}' % (KEY, time.time()))
        with open(self.scratch.log, "ab") as f:
            f.write(line[:-10].encode("utf-8"))
        time.sleep(1.5)
        self.assertIsNone(self.decision(self.helper, "2589"))
        with open(self.scratch.log, "ab") as f:
            f.write((line[-10:] + "\n").encode("utf-8"))
        self.arrives(self.helper, "2589", "toss")



class Crash(StreamTest):
    def test_an_edit_survives_a_crash_and_the_older_snapshot_does_not_undo_it(self):
        self.game.start()
        self.game.advance(15)
        self.game.slash("toss " + BALG)
        self.game.reload()                                  # the snapshot: Toss, at the time of that edit
        self.game.advance(15)
        self.game.slash("keep " + BALG)
        self.game.advance(2)                                # written and padded
        self.game.slash("forever " + LEINEN)                # still in the batch when the game is force-quit
        self.game.advance(0.5)
        self.game.crash()
        self.assertIn('"toss"', self.scratch.saved_text())
        helper = self.start_helper()                        # the helper was not running: it reads the whole log
        self.assertEqual(self.decision(helper, "4865"), "keep")
        self.assertIsNone(self.decision(helper, "2589"))
        time.sleep(2.5)                                     # the watcher has looked at the snapshot meanwhile
        helper.get("/mtime")
        self.assertEqual(self.decision(helper, "4865"), "keep")
        # The next game start: the addon loads the old snapshot and the notes, which now say Keep.
        self.game.start()
        self.game.advance(15)
        self.game.reload()
        helper.get("/mtime")
        time.sleep(2.5)
        self.assertEqual(self.decision(helper, "4865"), "keep")
        self.assertEqual(self.game.eval("BagBoardNotes.chars[%r][4865].d" % KEY), "keep")



class Payload(StreamTest):
    def test_text_arrives_unchanged_quotes_backslashes_pipes_and_control_characters_too(self):
        name = 'Gr\u00f6\u00dfe "Ol|cff\\pheer"\t\x01'
        key = name + " - Heathbloke"
        game = self.new_game(name=name)
        helper = self.start_helper()
        game.start()
        game.slash("keep " + BALG)
        game.advance(2)
        helper.wait_for(lambda: helper.get("/notes")["chars"].get(key, {}).get("4865"))
        self.assertEqual([r["char"] for r in self.journal()], [key, key, key])     # start, the login's zone, edit


if __name__ == "__main__":
    unittest.main()
