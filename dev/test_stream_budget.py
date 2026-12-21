"""How much the stream makes General.log grow in an evening of play: every forced write costs about 100 KB of
padding, so the log grows by the number of batches the addon writes. A reading that changed nothing (the game fires
bag, quest and item events all the time) is not written at all.

    /usr/bin/python3 dev/test_stream_budget.py

Measured with the mocked game (its character carries about 15 kinds of items; a real one with a hundred writes a
char unit of perhaps 30 KB instead of 5 KB, which adds little against the padding). The helper reads the whole
evening's log at the end and serves what the last readings held.
"""
import json
import os
import time
import unittest

from rig import RigTest
from test_stream_bank import BANK_TAB, WOLLSTOFF
from test_stream_edits import BALG, LEINEN

KEY = "Olpheer - Heathbloke"
# Bytes of log in the evening below. Measured 21 Dec 2026: 184 batches, 19.7 MB (before units that changed nothing
# were left out: 363 batches, 38.9 MB). Every real change to the bags is a batch within 30 seconds (docs/stream.md),
# so a loot a minute costs about 6 MB an hour; fewer megabytes would need units to wait longer.
BUDGET = 22 * 10 ** 6


class AnEvening(RigTest):
    def test_three_hours_with_a_loot_a_minute_a_bank_visit_an_auction_scan_and_edits_stay_within_the_budget(self):
        game = self.new_game()
        game.start()
        game.run("BagBoardNotes.priceIDs = {}")         # the auction scan comes below, once
        game.run(WOLLSTOFF)
        game.advance(15)
        edits = {20: "keep " + BALG, 70: "toss " + LEINEN, 130: "forever " + BALG}
        for minute in range(180):
            # a loot: one stack changes (bags and gold change together: one scan)
            game.run("BAGS[0][5] = {2592, %d}" % (minute % 20 + 1))
            game.fire("BAG_UPDATE_DELAYED")
            game.fire("PLAYER_MONEY")
            if minute in edits:
                game.slash(edits[minute])
            if minute == 45:                            # the bank, a stack put in
                game.fire("BANKFRAME_OPENED")
                game.advance(1)
                game.run("BAGS[%d][6] = {2592, 7}" % BANK_TAB)
                game.fire("PLAYERBANKSLOTS_CHANGED", 6)
                game.fire("BAG_UPDATE_DELAYED")
                game.advance(1)
                game.fire("BANKFRAME_CLOSED")
            if minute == 100:                           # a full auction scan of about 2,300 items
                game.run("BagBoardNotes.priceIDs = {%s}" % ",".join(map(str, range(2000, 4300))))
                game.run("""
                  Auctionator.API.v1.GetAuctionPriceByItemID = function(caller, id) return id * 137 end
                  Auctionator.API.v1.GetAuctionAgeByItemID = function(caller, id) return 1 end
                """)
                game.fire("AUCTION_HOUSE_CLOSED")
            if minute == 90:
                game.reload()                           # the mocked world starts over with the new UI
                game.run("BagBoardNotes.priceIDs = {}")
                game.run(WOLLSTOFF)
                game.run("BAGS[%d][6] = {2592, 7}" % BANK_TAB)
            for _ in range(6):                          # events that change nothing, every 10 seconds
                game.fire("QUEST_LOG_UPDATE")
                game.fire("GET_ITEM_INFO_RECEIVED")
                game.advance(10)
        game.logout()
        size = os.path.getsize(self.scratch.log)
        batches = sum(1 for line in self.scratch.log_lines() if line.endswith("BBPAD" + "0" * 3995)) // 25
        print("\n  an evening of 3 h (a loot a minute, bank, auction scan, 3 edits, a /reload): "
              "%d batches, log %.1f MB (%.1f MB an hour)" % (batches, size / 1e6, size / 3e6))
        self.assertLess(size, BUDGET)

        helper = self.start_helper()                    # reads the whole evening at its start
        char = ((helper.get("/data").get("db") or {}).get("chars") or {}).get(KEY) or {}
        self.assertEqual((char["bags"]["2592"], char["bank"]["2592"]), (20, 7))
        notes = helper.get("/notes")["chars"][KEY]
        self.assertEqual((notes["4865"]["d"], notes["2589"]["d"]), ("forever", "toss"))
        self.assertEqual(helper.get("/mtime")["stream"]["gaps"], [])


if __name__ == "__main__":
    unittest.main()
