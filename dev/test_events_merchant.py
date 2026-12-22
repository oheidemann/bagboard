"""Merchant events: what the character bought and sold at a merchant, what it bought back and what repairing cost,
each with the merchant's NPC ID and name. The automatic selling of Toss items and the sell guard's buyback and resale
are recorded as what they are (`why`).

    /usr/bin/python3 dev/test_events_merchant.py      (or -m unittest discover dev)

The tests drive the mocked merchant (openMerchant(), BuyMerchantItem, selling a bag stack, RepairAllItems) and look
only at what the helper serves (/events).
"""
import unittest

from test_stream_events import NO_PRICES, EventTest
from test_stream_units import KEY

MERCHANT = {"npc": 3164, "npcName": "Jark"}
HERE = {"map": 1411, "x": 43.6, "y": 68.7}          # the mock's place: Durotar, Tal der Prüfungen
TYPES = "?type=buy,sell,buyback,repair"


def notes(game, decisions):
    """Decisions as Notes.lua would bring them: {itemID: decision}."""
    rows = ", ".join("[%d] = { d = %r }" % (item, d) for item, d in decisions.items())
    game.run('BagBoardNotes.chars = { [%r] = { %s } }' % (KEY, rows))


class MerchantTest(EventTest):
    def setUp(self):
        super().setUp()
        self.helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)

    def merchant_events(self, n):
        """The merchant events once n of them are served, the place left in."""
        events = self.helper.wait_for(lambda: len(self.events(self.helper, TYPES)) >= n
                                      and self.events(self.helper, TYPES))
        self.assertEqual(len(events), n, events)
        for e in events:
            self.assertEqual(e["char"], KEY)
        return [(e["type"], e["data"]) for e in events]


class BuyingAndSelling(MerchantTest):
    def test_buying_two_items_and_selling_three_stacks_gives_two_buys_and_three_sells_with_prices_and_the_merchant(self):
        self.game.run("openMerchant()")
        self.game.run("BuyMerchantItem(1)")                     # one stack: 5 Quellwasser for 25c
        self.game.run("BuyMerchantItem(2, 3)")                  # 3 Bleiphiolen at 40c
        self.game.advance(1)                                    # the server answers
        self.game.run("C_Container.UseContainerItem(0, 7)")     # 3 Ruinierter Balg, 5c each
        self.game.run("C_Container.UseContainerItem(0, 1)")     # 14 Erdwurzel, 20c each
        self.game.run("C_Container.UseContainerItem(1, 4)")     # 8 Straußenfleisch, 9c each
        self.game.run("closeMerchant()")
        self.game.advance(40)
        self.assertEqual(self.merchant_events(5), [
            ("buy", dict(item=159, count=5, price=25, **MERCHANT, **HERE)),
            ("buy", dict(item=3372, count=3, price=120, **MERCHANT, **HERE)),
            ("sell", dict(item=4865, count=3, money=15, **MERCHANT, **HERE)),
            ("sell", dict(item=2449, count=14, money=280, **MERCHANT, **HERE)),
            ("sell", dict(item=5469, count=8, money=72, **MERCHANT, **HERE)),
        ])

    def test_a_purchase_the_character_cannot_afford_is_not_recorded(self):
        self.game.run("MONEY = 100")
        self.game.run("openMerchant()")
        self.game.run("BuyMerchantItem(2, 3)")                  # 120c: the client refuses
        self.game.run("BuyMerchantItem(1)")                     # 25c
        self.game.advance(40)
        self.assertEqual(self.merchant_events(1), [("buy", dict(item=159, count=5, price=25, **MERCHANT, **HERE))])

    def test_the_automatic_selling_of_toss_items_gives_one_sell_per_stack(self):
        notes(self.game, {2453: "toss", 4865: "toss"})          # Wilddornrose in two stacks (20 and 6)
        self.game.run("openMerchant()")
        self.game.advance(40)
        self.assertEqual(self.merchant_events(3), [
            ("sell", dict(item=2453, count=20, money=500, why="toss", **MERCHANT, **HERE)),
            ("sell", dict(item=2453, count=6, money=150, why="toss", **MERCHANT, **HERE)),
            ("sell", dict(item=4865, count=3, money=15, why="toss", **MERCHANT, **HERE)),
        ])

    def test_a_sale_the_sell_guard_undoes_gives_sell_then_buyback_and_selling_it_after_all_a_sell_again(self):
        notes(self.game, {4306: "keep"})
        self.game.run("openMerchant()")
        self.game.run("C_Container.UseContainerItem(1, 3)")     # 3 Seidenstoff, 150c each: bought back at once
        self.game.run("answer(true)")                           # "Sell it"
        self.game.run("closeMerchant()")
        self.game.advance(40)
        self.assertEqual(self.merchant_events(3), [
            ("sell", dict(item=4306, count=3, money=450, **MERCHANT, **HERE)),
            ("buyback", dict(item=4306, count=3, price=450, why="guard", **MERCHANT, **HERE)),
            ("sell", dict(item=4306, count=3, money=450, why="guard", **MERCHANT, **HERE)),
        ])

    def test_buying_back_by_hand_gives_a_buyback_also_with_the_sell_guard_off(self):
        self.game.slash("guard")
        self.game.run("openMerchant()")
        self.game.run("C_Container.UseContainerItem(0, 7)")     # 3 Ruinierter Balg
        self.game.run("BuybackItem(1)")                         # back in its slot: the bags read as before
        self.game.advance(301)
        self.assertEqual(self.merchant_events(2), [
            ("sell", dict(item=4865, count=3, money=15, **MERCHANT, **HERE)),
            ("buyback", dict(item=4865, count=3, price=15, **MERCHANT, **HERE)),
        ])


class Repairing(MerchantTest):
    def test_repairing_gives_repair_with_its_cost(self):
        self.game.run("openMerchant()")
        self.game.run("RepairAllItems()")                       # 12s 34c
        self.game.advance(1)
        self.game.run("RepairAllItems()")                       # nothing left to repair: nothing recorded
        self.game.advance(40)
        self.assertEqual(self.merchant_events(1), [("repair", dict(cost=1234, **MERCHANT, **HERE))])

    def test_repairing_from_the_guild_bank_says_so(self):
        self.game.run("openMerchant()")
        self.game.run("RepairAllItems(true)")
        self.game.advance(301)
        self.assertEqual(self.merchant_events(1), [("repair", dict(cost=1234, guild=True, **MERCHANT, **HERE))])


if __name__ == "__main__":
    unittest.main()
