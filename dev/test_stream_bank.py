"""The bank unit: what the bank holds reaches the board and the shared stock within about 30 seconds of a visit to the
bank, without /reload, and stays when later scans happen without the bank.

    /usr/bin/python3 dev/test_stream_bank.py

The tests look only at what the helper serves (GET /data) and at the files the mocked game writes.
"""
import os
import time
import unittest

from rig import RigTest

KEY = "Olpheer - Heathbloke"
WOLLSTOFF = 'ITEMS[2592] = {"Wollstoff", 1, 15, 0, "Handwerkswaren", "Stoff", 20, "", 33, 7, 5, 0, true}'
BANK_TAB = 5            # the mocked bank tab (C_Bank.FetchPurchasedBankTabIDs)


def deposit(game, item=2592, count=5, slot=6):
    """With the bank open: puts a stack into a free slot of the bank tab."""
    game.run(WOLLSTOFF)
    game.run("BAGS[%d][%d] = {%d, %d}" % (BANK_TAB, slot, item, count))
    game.fire("PLAYERBANKSLOTS_CHANGED", slot)
    game.fire("BAG_UPDATE_DELAYED")


def loot(game, item=4865, count=2, bag=0, slot=5):
    game.run("BAGS[%d][%d] = {%d, %d}" % (bag, slot, item, count))
    game.fire("BAG_UPDATE_DELAYED")


class BankTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def char(self, helper, key=KEY):
        return ((helper.get("/data").get("db") or {}).get("chars") or {}).get(key) or {}

    def banked(self, helper, item, count):
        """Waits until the served bank holds count of the item."""
        return helper.wait_for(lambda: (self.char(helper).get("bank") or {}).get(str(item)) == count or None)

    def visit_bank(self, then=None):
        """Opens the bank, does then (with the game), closes it; returns the time the bank was read last."""
        self.game.fire("BANKFRAME_OPENED")
        self.game.advance(1)
        if then:
            then(self.game)
            self.game.advance(1)
        seen = self.game.eval("BagBoardDB.chars[%r].bankUpdated" % KEY)
        self.game.fire("BANKFRAME_CLOSED")
        return seen


class TheBankIsLive(BankTest):
    def test_an_item_put_into_the_bank_is_served_before_any_saved_file_is_written(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        seen = self.visit_bank(deposit)
        self.game.advance(31)
        self.banked(helper, 2592, 5)
        self.assertFalse(os.path.exists(self.scratch.saved()))
        char = self.char(helper)
        self.assertEqual(char["bank"]["4338"], 4)
        self.assertEqual(char["bankUpdated"], seen)
        self.assertEqual(char["items"]["2592"]["name"], "Wollstoff")

    def test_later_scans_without_the_bank_keep_the_streamed_bank_also_after_a_crash(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.game.reload()                                  # a snapshot from before the visit to the bank
        self.game.advance(15)
        seen = self.visit_bank(deposit)
        self.game.advance(31)
        self.banked(helper, 2592, 5)
        loot(self.game)                                     # a scan with the bank closed
        self.game.advance(31)
        helper.wait_for(lambda: (self.char(helper).get("bags") or {}).get("4865") == 5 or None)
        self.assertEqual(self.char(helper)["bank"]["2592"], 5)
        self.game.crash()                                   # no snapshot of the visit
        self.game.start()                                   # the next session never opens the bank
        self.game.advance(15)
        loot(self.game, 2589, 1, bag=0, slot=10)
        self.game.advance(31)
        helper.wait_for(lambda: (self.char(helper).get("bags") or {}).get("2589") == 21 or None)
        char = self.char(helper)
        self.assertEqual(char["bank"]["2592"], 5)
        self.assertEqual(char["bankUpdated"], seen)
        self.assertEqual(char["items"]["2592"]["name"], "Wollstoff")    # the board shows it
        self.game.logout()                                  # that session's snapshot still has the bank from before
        helper.wait_for(lambda: helper.get("/mtime")["mtime"] or None)
        time.sleep(2.5)                                     # the helper looks at the saved file every two seconds
        self.assertEqual(self.char(helper)["bank"]["2592"], 5)
        self.assertEqual(self.char(helper)["items"]["2592"]["name"], "Wollstoff")

    def test_what_left_the_bank_before_a_crash_is_not_described_after_it(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.visit_bank()
        self.game.reload()                                  # the snapshot: Königsblut in the bank

        def withdraw(game):                                 # both stacks of Königsblut, into the bags
            game.run("BAGS[%d][1] = false; BAGS[%d][2] = false; BAGS[0][5] = {3356, 40}" % (BANK_TAB, BANK_TAB))
            game.fire("BAG_UPDATE_DELAYED")
        self.game.advance(15)
        self.visit_bank(withdraw)
        self.game.advance(31)
        helper.wait_for(lambda: "3356" not in (self.char(helper).get("bank") or {"3356": 0}) or None)
        self.game.crash()
        self.game.start()                                   # its bags come back as before; the bank stays closed
        self.game.advance(15)
        loot(self.game)
        self.game.advance(31)
        helper.wait_for(lambda: (self.char(helper).get("bags") or {}).get("4865") == 5 or None)
        char = self.char(helper)
        self.assertNotIn("3356", char["bags"])
        self.assertNotIn("3356", char["bank"])
        self.assertNotIn("3356", char["items"])             # no row of nothing on the board
        self.assertEqual(char["items"]["5140"]["name"], "Blitzstrahlpulver")


if __name__ == "__main__":
    unittest.main()
