"""End to end: the mocked game writes the saved file, a helper on the same scratch folders serves it.

    /usr/bin/python3 -m unittest discover dev        (all tests)
    /usr/bin/python3 dev/test_snapshot.py             (only these)

What the board gets from the snapshot alone, as before the stream: with the addon of release 1.7.0, which writes
nothing into the log, and with the addon as it is now.
"""
import time
import unittest

from rig import RigTest, old_addon

KEY = "Olpheer - Heathbloke"
# The mocked character's bags (dev/mockgame.py, BAGS 0 to 4; bag 5 is the bank tab).
BAGS = {"2449": 14, "2453": 26, "3820": 9, "5075": 7, "4865": 3, "6659": 1, "929": 4,
        "3372": 12, "4306": 23, "5469": 8, "6358": 17, "2589": 20}


class OldAddonWithoutStream(RigTest):
    """An addon that writes no stream: the board has what the last /reload wrote, nothing newer."""

    def setUp(self):
        super().setUp()
        source = old_addon(self.scratch, "v1.7.0")
        if not source:
            self.skipTest("needs git and the tag v1.7.0")
        self.game = self.new_game(addon_dir=source)

    def test_the_board_shows_what_the_reload_wrote(self):
        self.game.start()
        self.game.advance(15)
        self.game.reload()
        helper = self.start_helper()
        char = helper.get("/data")["db"]["chars"][KEY]
        self.assertEqual(char["bags"], BAGS)
        self.assertEqual((char["money"], char["level"]), (184523, 26))
        self.assertEqual(self.scratch.log_lines(), [])

    def test_changes_reach_the_board_only_at_the_next_reload(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.game.reload()
        self.game.advance(15)
        self.game.run("BAGS[0][5] = {2589, 5}")          # loot five Leinenstoff into an empty slot
        self.game.fire("BAG_UPDATE_DELAYED")
        self.game.advance(15)
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY]["bags"]["2589"], 20)
        self.game.reload()
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY]["bags"]["2589"], 25)

    def test_a_crash_loses_everything_since_the_last_reload(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.game.reload()
        self.game.run("BAGS[0][5] = {2589, 5}")
        self.game.fire("BAG_UPDATE_DELAYED")
        self.game.advance(15)
        self.game.crash()
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY]["bags"]["2589"], 20)


class Snapshot(RigTest):
    """The addon as it is now: whatever it streams, a /reload always brings the snapshot."""

    def test_reload_brings_bags_and_a_decision_changed_in_game(self):
        game = self.new_game()
        helper = self.start_helper()
        game.start()
        game.advance(15)
        game.slash("keep |cffffffff|Hitem:4865::::|h[Ruinierter Balg]|h|r")
        game.reload()
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY]["bags"], BAGS)
        helper.get("/mtime")                               # the page's poll takes decisions changed in game over
        note = helper.get("/notes")["chars"][KEY]["4865"]
        self.assertEqual((note["d"], note.get("a")), ("keep", None))

    def test_the_game_reads_the_decision_back_from_the_notes_at_the_next_login(self):
        game = self.new_game()
        helper = self.start_helper()
        game.start()
        game.advance(15)
        helper.patch("/notes", [{"char": KEY, "id": "4306", "d": "forever"}])
        game.reload()
        self.assertEqual(game.eval("BagBoardNotes.chars[%r][4306].d" % KEY), "forever")

    def test_a_decision_from_the_snapshot_is_taken_over_once_the_notes_can_be_written_again(self):
        game = self.new_game(log_path=None)                 # no stream: only the snapshot brings the decision
        helper = self.start_helper()
        game.start()
        game.advance(15)
        self.scratch.write_data("bagboard-notes.json", "{ damaged")
        game.slash("keep |cffffffff|Hitem:4865::::|h[Ruinierter Balg]|h|r")
        game.reload()
        helper.wait_for(lambda: helper.get("/data").get("db"))
        time.sleep(2.5)                                     # the watcher looked and could not write the notes
        self.scratch.write_data("bagboard-notes.json", '{"version": 2, "chars": {}, "legacy": {}}')
        note = helper.wait_for(lambda: helper.get("/notes")["chars"].get(KEY, {}).get("4865"))
        self.assertEqual(note["d"], "keep")


if __name__ == "__main__":
    unittest.main()
