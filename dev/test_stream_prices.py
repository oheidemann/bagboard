"""Price facts: auction prices, their age and merchant prices read from Auctionator reach the helper through the
stream (General.log) within seconds of closing the auction house or /bb sync, one keyed fact per auction house and
item, the newest stamp winning item by item.

    /usr/bin/python3 dev/test_stream_prices.py

The tests look only at what the helper serves (GET /data), at the saved file and at the log the mocked addon writes.
"""
import json
import os
import time
import unittest

from rig import RigTest, log_line, old_addon

KEY = "Olpheer - Heathbloke"
HOUSE = "Heathbloke Horde"          # the mocked characters' auction house: realm and faction (priceKey())
IDS = "BagBoardNotes.priceIDs = { 2589, 2592, 4306, 2996 }"


def auctionator(prices, vendor=None, age=3):
    """Lua that makes the mocked Auctionator answer with these prices ({item: copper}); others have none."""
    entries = ", ".join("[%d] = %d" % (k, v) for k, v in prices.items())
    vendors = ", ".join("[%d] = %s" % (k, v) for k, v in (vendor or {}).items())
    return """
      local P, V = { %s }, { %s }
      Auctionator.API.v1.GetAuctionPriceByItemID = function(caller, id) return P[id] end
      Auctionator.API.v1.GetAuctionAgeByItemID = function(caller, id) if P[id] then return %d end end
      Auctionator.API.v1.GetVendorPriceByItemID = function(caller, id) return V[id] end
    """ % (entries, vendors, age)


class PriceTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def house(self, helper, house=HOUSE):
        return ((helper.get("/data").get("db") or {}).get("prices") or {}).get(house) or {}

    def price(self, helper, item, house=HOUSE):
        return (self.house(helper, house).get("p") or {}).get(str(item))

    def wait_price(self, helper, item, copper, house=HOUSE):
        return self.wait_for_value(helper, lambda: self.price(helper, item, house), copper)

    def wait_for_value(self, helper, get, want):
        return helper.wait_for(lambda: get() == want or None)

    def sync_prices(self, game, prices, vendor=None, age=3):
        """The auction house closes with Auctionator knowing these prices."""
        game.run(IDS)
        game.run(auctionator(prices, vendor, age))
        game.fire("AUCTION_HOUSE_CLOSED")
        game.advance(3)                     # the scan a second after closing, then the urgent batch


class PricesAreLive(PriceTest):
    def test_a_price_read_in_game_is_served_before_any_saved_file(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.sync_prices(self.game, {4306: 1234, 2996: 50}, vendor={2592: 0.8})
        self.wait_price(helper, 4306, 1234)
        self.assertFalse(os.path.exists(self.scratch.saved()))
        house = self.house(helper)
        self.assertEqual((house["p"]["2996"], house["age"]["4306"], house["v"]["2592"]), (50, 3, 0.8))

    def test_a_full_scan_goes_out_in_records_of_one_line_each_and_the_log_grows_by_a_few_hundred_kb(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        ids = list(range(2000, 4300))                       # as many items as the real list (about 2,300)
        self.game.run("BagBoardNotes.priceIDs = {%s}" % ",".join(map(str, ids)))
        self.game.run("""
          Auctionator.API.v1.GetAuctionPriceByItemID = function(caller, id) return id * 137 end
          Auctionator.API.v1.GetAuctionAgeByItemID = function(caller, id) return id % 30 end
          Auctionator.API.v1.GetVendorPriceByItemID = function(caller, id) if id % 3 == 0 then return id / 7 end end
        """)
        before = os.path.getsize(self.scratch.log)
        self.game.fire("AUCTION_HOUSE_CLOSED")
        self.game.advance(3)
        grown = os.path.getsize(self.scratch.log) - before
        lines = [line for line in self.scratch.log_lines() if " price " in line and "BagBoard/1 " in line]
        payloads = [line.split(" 1/1 ", 1) for line in lines]
        self.assertTrue(lines and all(len(p) == 2 for p in payloads))         # every record one line
        self.assertTrue(all(len(p[1].encode("utf-8")) <= 1600 for p in payloads))
        print("\n  full price scan of %d items: %d records, log grew by %d bytes" % (len(ids), len(lines), grown))
        self.assertLess(grown, 300000)
        helper.wait_for(lambda: all(self.house(helper).get("p", {}).get(str(i)) == i * 137 for i in ids), timeout=15)
        house = self.house(helper)
        self.assertEqual((house["p"]["4299"], house["age"]["4299"], house["v"]["4299"]), (4299 * 137, 9, 614.14))
        self.assertNotIn("2000", house["v"])

    def price_records(self):
        return [line for line in self.scratch.log_lines() if " price " in line and "BagBoard/1 " in line]

    def test_only_prices_that_changed_are_sent(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(IDS)
        self.game.run(auctionator({4306: 1234, 2996: 50}, vendor={2592: 0.8}))
        self.game.advance(15)                               # the lookup eight seconds after login
        self.wait_price(helper, 4306, 1234)
        self.assertEqual(len(self.price_records()), 1)
        self.game.reload()                                  # Auctionator knows the same: nothing to send
        self.game.run(IDS)
        self.game.run(auctionator({4306: 1234, 2996: 50}, vendor={2592: 0.8}))
        self.game.advance(15)
        self.assertEqual(len(self.price_records()), 1)
        self.sync_prices(self.game, {4306: 1300, 2996: 50}, vendor={2592: 0.8})   # one price changed
        self.wait_price(helper, 4306, 1300)
        records = self.price_records()
        self.assertEqual(len(records), 2)
        self.assertIn('"4306"', records[-1])
        self.assertNotIn('"2996"', records[-1])
        self.assertNotIn('"2592"', records[-1])
        self.sync_prices(self.game, {4306: 1300, 2996: 50}, vendor={2592: 0.8}, age=4)   # a day later: ages moved
        helper.wait_for(lambda: (self.house(helper).get("age") or {}).get("2996") == 4 or None)
        self.assertEqual(len(self.price_records()), 3)
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996)), (1300, 50))

    def test_a_price_nobody_reads_again_stays(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        self.sync_prices(self.game, {4306: 1234, 2996: 50})
        self.wait_price(helper, 4306, 1234)
        self.game.advance(10)
        self.sync_prices(self.game, {4306: 999})
        self.wait_price(helper, 4306, 999)
        self.assertEqual(self.price(helper, 2996), 50)
        house = self.house(helper)                          # "as of": the newest price's time
        self.assertGreater(house["at"], house["stamps"]["2996"]["at"])
        self.assertEqual(house["at"], house["stamps"]["4306"]["at"])
        self.game.reload()
        time.sleep(2.5)
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996)), (999, 50))


class TwoClients(PriceTest):
    def test_two_clients_of_the_same_faction_write_prices_and_per_item_the_newest_stamp_wins(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(IDS)
        self.game.run(auctionator({4306: 100, 2996: 200}))
        behind = self.new_game(account="SECOND", name="Mortelle", now=self.game.now - 100)   # its clock is behind
        behind.login()
        behind.run(IDS)
        behind.run(auctionator({4306: 300, 2589: 77}))
        self.game.advance(15)                               # the login scans, eight seconds after login
        self.wait_price(helper, 4306, 100)
        behind.advance(15)                                  # written later, read earlier
        self.wait_price(helper, 2589, 77)
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996)), (100, 200))
        behind.advance(200)
        self.sync_prices(behind, {4306: 310, 2589: 77})     # now changed, after the first client's reading
        self.wait_price(helper, 4306, 310)
        self.game.logout()                                  # its snapshot has its own, older price of 4306
        helper.wait_for(lambda: os.path.exists(self.scratch.saved()))
        time.sleep(2.5)
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996), self.price(helper, 2589)),
                         (310, 200, 77))


class OlderAddon(PriceTest):
    def test_a_saved_file_in_the_old_price_layout_still_works(self):
        source = old_addon(self.scratch, "v1.7.0")
        if not source:
            self.skipTest("needs git and the tag v1.7.0")
        old = self.new_game(addon_dir=source)
        old.start()
        old.run(IDS)
        old.run(auctionator({4306: 100, 2996: 200}))
        old.advance(15)
        old.logout()
        self.assertNotIn("stamps", self.scratch.saved_text())
        helper = self.start_helper()
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996)), (100, 200))
        # The current addon on the same saved file: a newer price comes through the stream, the others stay.
        self.game.now = old.now + 60
        self.game.login()
        self.game.run(IDS)
        self.game.run(auctionator({4306: 150}))
        self.game.advance(15)
        self.wait_price(helper, 4306, 150)
        self.assertEqual(self.price(helper, 2996), 200)
        self.game.logout()                                  # its snapshot keeps the price it did not read again
        helper.wait_for(lambda: (self.house(helper).get("stamps") or {}).get("4306"))
        self.assertEqual((self.price(helper, 4306), self.price(helper, 2996)), (150, 200))


if __name__ == "__main__":
    unittest.main()
