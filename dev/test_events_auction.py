"""Auction house events: posting (post), cancelling (cancel), buying (ahbuy), and the auction house's mail when it is
taken from the mailbox (ahsold, ahexpired, ahwon). Each is recorded once, whichever way the client reports it, and
never with another player's name.

    /usr/bin/python3 dev/test_events_auction.py      (or -m unittest discover dev)

The tests drive the mocked game as the player would and look only at what the helper serves (/events) and writes
(the journal).
"""
import json
import unittest

from test_stream_events import NO_PRICES, EventTest

ORGRIMMAR_AH = dict(zone="Orgrimmar", subzone="Das Tal der Stärke", map=1454, x=0.538, y=0.651)
PLACE = {"map": 1454, "x": 53.8, "y": 65.1}
BUYER, SELLER = "Grimbart", "Zackzack"           # other players, named only in the mocked mail


class AuctionTest(EventTest):
    def play(self, game=None):
        game = game or self.game
        helper = self.start_helper()
        game.start()
        game.run(NO_PRICES)
        game.advance(40)
        game.go(**ORGRIMMAR_AH)
        game.fire("AUCTION_HOUSE_SHOW")
        return helper

    def served(self, helper, types, n, game=None):
        """The events of those types once n are there, after the 5 minutes an event may wait."""
        (game or self.game).advance(301)
        query = "?type=" + types
        events = helper.wait_for(lambda: len(self.events(helper, query)) >= n and self.events(helper, query))
        return [(e["type"], {k: v for k, v in e["data"].items() if k not in PLACE}) for e in events], events


class Posting(AuctionTest):
    LINEN = {"item": 2589, "count": 20, "bid": None, "buyout": 600, "duration": 24, "deposit": 78}
    SWORD = {"item": 6659, "count": 1, "bid": 9000, "buyout": 12000, "duration": 48, "deposit": 1039}

    def expect(self, got):
        self.assertEqual(got, [("post", {k: v for k, v in self.LINEN.items() if v is not None}),
                               ("post", self.SWORD)])

    def test_posting_through_auctionator_gives_post_with_its_prices_duration_and_deposit(self):
        helper = self.play()
        self.game.run("AUCTIONATOR_POST(1, 6, 20, 30, nil, 24)")       # 20 Leinenstoff at 30c each, a commodity
        self.game.advance(2)
        self.game.run("AUCTIONATOR_POST(0, 8, 1, 12000, 9000, 48)")    # the sword, with a starting bid
        got, events = self.served(helper, "post", 2)
        self.expect(got)
        self.assertEqual({k: events[0]["data"][k] for k in PLACE}, PLACE)

    def test_without_auctionator_the_same_post_comes_from_the_auction_houses_post_functions(self):
        self.game = self.new_game(auctionator=False)
        helper = self.play()
        self.game.run("C_AuctionHouse.PostCommodity(ItemLocation:CreateFromBagAndSlot(1, 6), 2, 20, 30)")
        self.game.advance(2)
        self.game.run("AH.confirm = true")      # the sword's post asks for a confirmation first
        self.game.run("C_AuctionHouse.PostItem(ItemLocation:CreateFromBagAndSlot(0, 8), 3, 1, 9000, 12000)")
        self.game.run("C_AuctionHouse.ConfirmPostItem(ItemLocation:CreateFromBagAndSlot(0, 8), 3, 1, 9000, 12000)")
        got, _ = self.served(helper, "post", 2)
        self.expect(got)


class CancellingAndBuying(AuctionTest):
    def test_cancelling_an_auction_gives_cancel_with_what_it_was_and_the_fee(self):
        helper = self.play()
        self.game.run("AUCTIONATOR_POST(0, 8, 1, 12000, 9000, 48)")
        self.game.advance(2)
        self.game.run("C_AuctionHouse.CancelAuction(C_AuctionHouse.GetOwnedAuctionInfo(1).auctionID)")
        got, _ = self.served(helper, "post,cancel", 2)
        self.assertEqual(got[1], ("cancel", {"auction": 7001, "item": 6659, "count": 1, "bid": 9000, "buyout": 12000,
                                             "cost": 600}))

    def buy(self, helper, messages):
        """Buys a sword out (an item auction) and 15 Seidenstoff (a commodity), the client sending those purchase
        messages; returns the ahbuy events as served."""
        self.game.run("AH.messages = {%s}" % ", ".join("%s = true" % m for m in messages))
        self.game.run("AH_LIST(900, 6659, 15000); AH.commodity[4306] = 120")
        self.game.run("C_AuctionHouse.PlaceBid(900, 15000)")
        self.game.advance(2)
        self.game.run("C_AuctionHouse.StartCommoditiesPurchase(4306, 15)")
        self.game.advance(1)
        self.game.run("C_AuctionHouse.ConfirmCommoditiesPurchase(4306, 15)")
        self.game.advance(2)
        got, _ = self.served(helper, "ahbuy", 2)
        return got

    def test_buying_gives_one_ahbuy_each_also_when_the_client_sends_both_purchase_messages(self):
        helper = self.play()
        self.assertEqual(self.buy(helper, ["item", "itemid", "commodity", "commodityid"]), [
            ("ahbuy", {"auction": 900, "item": 6659, "count": 1, "price": 15000}),
            ("ahbuy", {"item": 4306, "count": 15, "price": 1800}),
        ])
        self.game.advance(301)
        self.assertEqual(len(self.events(helper, "?type=ahbuy")), 2)

    def test_buying_gives_ahbuy_whichever_single_purchase_message_the_client_sends(self):
        helper = self.play()
        self.assertEqual([e for _, e in self.buy(helper, ["itemid", "commodityid"])], [
            {"auction": 900, "item": 6659, "count": 1, "price": 15000},
            {"item": 4306, "count": 15, "price": 1800},
        ])

    def test_a_bid_below_the_buyout_buys_nothing(self):
        helper = self.play()
        self.game.run("AH_LIST(901, 6659, 15000); C_AuctionHouse.PlaceBid(901, 9000)")
        self.game.go(subzone="Gasse")               # an event to wait for
        self.served(helper, "zone", 3)
        self.assertEqual(self.events(helper, "?type=ahbuy"), [])


class AuctionMail(AuctionTest):
    def test_sold_expired_and_won_auction_mail_taken_from_the_mailbox_gives_ahsold_ahexpired_and_ahwon(self):
        helper = self.play()
        self.game.fire("AUCTION_HOUSE_CLOSED")
        self.game.go(subzone="Briefkasten")
        self.game.run('AH_MAIL("sold", 4306, 20, 5000, "%s")' % BUYER)
        self.game.run('AH_MAIL("expired", 6659, 1)')
        self.game.run('AH_MAIL("won", 929, 4, 1500, "%s")' % SELLER)
        self.game.fire("MAIL_SHOW")
        self.game.run("TakeInboxMoney(3)")          # the oldest first: the sale's money
        self.game.run("TakeInboxMoney(3)")          # clicked again before the server answered
        self.game.advance(1)
        self.game.run("TakeInboxItem(2, 1)")        # the sword back
        self.game.advance(1)
        self.game.run("AutoLootMailItem(1)")        # the potions won
        self.game.advance(1)
        got, events = self.served(helper, "ahsold,ahexpired,ahwon", 3)
        self.assertEqual(got, [
            ("ahsold", {"item": 4306, "count": 20, "money": 5650, "price": 5000, "deposit": 900, "cut": 250}),
            ("ahexpired", {"item": 6659, "count": 1}),
            ("ahwon", {"item": 929, "count": 4, "price": 1500}),
        ])
        self.assertEqual({k: events[0]["data"][k] for k in PLACE}, PLACE)
        self.assertEqual(self.events(helper, "?type=mailtaken"), [])     # left to the auction events (ticket 07)
        self.game.logout()                          # the saved file too: the board's data and the kept events
        helper.wait_for(lambda: any(r["type"] == "end" for r in self.journal()))
        served = json.dumps([helper.get("/data"), self.events(helper), self.journal()], ensure_ascii=False)
        self.assertIn('"ahsold"', served)
        for name in (BUYER, SELLER):
            self.assertNotIn(name, served)

    def test_mail_that_is_not_the_auction_houses_or_a_sale_still_pending_gives_nothing(self):
        helper = self.play()
        self.game.run('AH_MAIL("sold", 4306, 20, 5000, "%s")' % BUYER)
        self.game.run('INBOX[1].invoice.invoiceType = "seller_temp_invoice"; INBOX[1].money = 0')
        self.game.run('AH_MAIL("sold", 4306, 5, 900, "%s")' % BUYER)
        self.game.run('INBOX[1].subject = "Grüße von %s"; INBOX[1].invoice = nil; INBOX[1].ah = false' % SELLER)
        self.game.fire("MAIL_SHOW")
        self.game.run("TakeInboxMoney(1); AutoLootMailItem(2)")
        self.game.go(subzone="Gasse")
        self.served(helper, "zone", 3)
        self.assertEqual(self.events(helper, "?type=ahsold,ahexpired,ahwon"), [])


if __name__ == "__main__":
    unittest.main()
