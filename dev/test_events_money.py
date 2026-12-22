"""Money with a cause: every change of the character's gold is explained by an event. Sales, purchases, loot,
quests, flights, auctions and mail carry their own money; a change none of them accounts for (a trainer's fee, a
trade) is a money event with the change, the gold after and the window that was open. So the events of a session add
up exactly to its change in gold, and nothing is counted twice.

    /usr/bin/python3 dev/test_events_money.py      (or -m unittest discover dev)

The tests drive the mocked game the way the player would and look only at what the helper serves (/events) and
writes into its data folder (the journal).
"""
import glob
import os
import unittest

from test_stream_events import NO_PRICES, EventTest
from test_stream_units import KEY

START = 184523                  # the mock's gold at login
ORGRIMMAR_AH = dict(zone="Orgrimmar", subzone="Das Tal der Stärke", map=1454, x=0.538, y=0.651)
CREATURE = "Creature-0-5250-1-17-3110-00004A1B2E"
OFFER = """offerReward({ id = 7001, title = "Ärger in Klingenhügel", xp = 1450, money = 2500,
  rewards = { {4306, 3} } })"""


# The gold each event type moved, as docs/stream.md ("Gold") gives it: + received, - paid.
def gold(event):
    d, kind = event["data"], event["type"]
    get = lambda field: d.get(field) or 0
    return {
        "sell": get("money"), "buy": -get("price"), "buyback": -get("price"),
        "repair": 0 if d.get("guild") else -get("cost"), "flight": -get("cost"), "post": -get("deposit"),
        "cancel": -get("cost"), "ahbuy": -get("price"), "ahsold": get("money"), "ahwon": get("money"),
        "turnin": get("money"), "mailsent": -get("money") - get("postage"), "mailtaken": get("money") - get("cod"),
        "loot": sum(slot.get("money", 0) for slot in d.get("slots", [])), "money": get("change"),
    }.get(kind, 0)


class MoneyTest(EventTest):
    def setUp(self):
        super().setUp()
        self.helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)

    def money_events(self):
        """The money events, once the session has ended and the helper has journaled its end."""
        self.game.logout()
        self.helper.wait_for(lambda: [r for r in self.journal() if r["type"] == "end"])
        return [e["data"] for e in self.events(self.helper, "?type=money")]

    def journal_text(self):
        text = ""
        for path in glob.glob(os.path.join(self.scratch.data, "bagboard-journal-*.jsonl")):
            with open(path, encoding="utf-8") as f:
                text += f.read()
        return text

    def evening(self, trainer=False, trade=False):
        """A session's worth of money: a merchant (buy, sell, buy back, repair), loot, a quest, a flight, the
        auction house (post, cancel, buy an item and a commodity, a sale's and a win's mail), mail to and from an
        own character (money, postage, cash on delivery); with trainer a trainer's fee, with trade a trade."""
        game = self.game
        game.run("openMerchant()")
        game.run("BuyMerchantItem(1)")                          # 5 Quellwasser, 25c
        game.run("C_Container.UseContainerItem(0, 7)")          # 3 Ruinierter Balg, 15c
        game.advance(1)
        game.run("BuybackItem(GetNumBuybackItems())")           # bought back by hand
        game.run("RepairAllItems()")                            # 12s 34c
        game.advance(2)
        game.run("closeMerchant()")
        game.advance(5)
        game.loot_window([{"money": 1234, "from": [CREATURE]}, {"item": 2589, "n": 2, "from": [CREATURE]}])
        game.advance(5)
        game.run(OFFER)
        game.run("GetQuestReward(0)")                           # 25s
        game.advance(5)
        if trainer:
            game.run("openTrainer()")
            game.run("BuyTrainerService(2)")                    # 2s 50c
            game.advance(1)
            game.run("closeTrainer()")
            game.advance(5)
        game.go(**ORGRIMMAR_AH)
        game.fire("AUCTION_HOUSE_SHOW")
        game.run("AUCTIONATOR_POST(1, 6, 20, 30, nil, 24)")     # 20 Leinenstoff, deposit 78c
        game.advance(2)
        game.run("C_AuctionHouse.CancelAuction(7001)")          # the fee: 5% of 6s
        game.advance(2)
        game.run("AH_LIST(900, 6659, 15000); AH.commodity[4306] = 120")
        game.run("C_AuctionHouse.PlaceBid(900, 15000)")         # the sword bought out, 1g 50s
        game.advance(2)
        game.run("C_AuctionHouse.StartCommoditiesPurchase(4306, 15)")
        game.advance(1)
        game.run("C_AuctionHouse.ConfirmCommoditiesPurchase(4306, 15)")     # 15 Seidenstoff, 18s
        game.advance(2)
        game.fire("AUCTION_HOUSE_CLOSED")
        game.advance(5)
        game.run('AH_MAIL("sold", 4306, 20, 5000, "Grimbart")')
        game.run('AH_MAIL("won", 929, 4, 1500, "Zackzack")')
        game.mail_arrives("Mortelle", "Gold", money=1500)
        game.mail_arrives("Mortelle", "Nachnahme", items=[(2589, 5)], cod=200)
        game.open_mailbox()
        game.run("TakeInboxItem(1, 1)")                         # the cash on delivery: 2s paid
        game.advance(1)
        game.run("TakeInboxMoney(1)")                           # Mortelle's 15s
        game.advance(1)
        game.run("TakeInboxMoney(2)")                           # the sale: 56s 50c
        game.advance(1)
        game.run("AutoLootMailItem(1)")                         # the potions won
        game.advance(1)
        game.send_mail("Mortelle", money=1000)                  # 10s and 30c postage
        game.advance(2)
        game.close_mailbox()
        game.advance(5)
        game.open_taxi()
        game.take_taxi(2)                                       # Das Wegekreuz, 50c
        game.advance(60)
        game.land(zone="Brachland", subzone="Das Wegekreuz", map=1413, x=0.517, y=0.303)
        game.advance(5)
        if trade:
            game.run('openTrade("Gromrak")')
            game.advance(2)
            game.run("trade(-10000)")                           # 1g given
            game.advance(5)
        game.advance(60)                                        # the last reading of the gold


class Unexplained(MoneyTest):
    def test_a_trainers_fee_gives_money_with_the_change_the_gold_after_and_the_window_trainer(self):
        self.game.run("openTrainer()")
        self.game.run("BuyTrainerService(1)")                       # 50s
        self.game.advance(1)
        self.game.run("closeTrainer()")
        self.game.advance(30)
        self.assertEqual(self.money_events(), [dict(change=-5000, gold=START - 5000, window="trainer",
                                                    map=1411, x=43.6, y=68.7)])

    def test_a_money_event_carries_the_place_where_the_gold_changed_not_where_it_was_recorded(self):
        self.game.run("openTrainer()")
        self.game.run("BuyTrainerService(1)")                       # 50s, here in the Valley of Trials
        self.game.advance(1)
        self.game.run("closeTrainer()")
        self.game.go(**ORGRIMMAR_AH)                                # gone before the change is looked at
        self.game.advance(30)
        self.game.run("openTrainer()")
        self.game.run("BuyTrainerService(2)")                       # 2s 50c, in Orgrimmar
        self.game.advance(1)
        self.game.run("closeTrainer()")
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")
        self.game.advance(30)
        self.assertEqual(self.money_events(), [
            dict(change=-5000, gold=START - 5000, window="trainer", map=1411, x=43.6, y=68.7),
            dict(change=-250, gold=START - 5250, window="trainer", map=1454, x=53.8, y=65.1)])

    def test_a_trade_with_another_player_gives_money_with_the_window_trade_and_no_name(self):
        self.game.run('openTrade("Gromrak")')
        self.game.chat_message("CHAT_MSG_WHISPER", "Danke, Gromrak!", "Gromrak-Heathbloke")
        self.game.advance(2)
        self.game.run("trade(25000)")                               # 2g 50s received; the gold comes a moment later
        self.game.advance(30)
        self.assertEqual(self.money_events(), [dict(change=25000, gold=START + 25000, window="trade",
                                                    map=1411, x=43.6, y=68.7)])
        journal = self.journal_text()
        self.assertIn('"money"', journal)
        self.assertNotIn("Gromrak", journal)
        self.assertNotIn("Player-5208-0F00BA44", journal)               # the partner's GUID



class AddingUp(MoneyTest):
    def test_a_session_with_merchant_auction_loot_quest_flight_mail_trainer_and_trade_adds_up_to_its_change_in_gold(self):
        self.evening(trainer=True, trade=True)
        self.game.logout()
        self.helper.wait_for(lambda: [r for r in self.journal() if r["type"] == "end"])
        readings = [r["data"]["money"] for r in self.journal() if r["type"] == "char"]
        events = self.events(self.helper)
        self.assertEqual(sum(gold(e) for e in events), readings[-1] - readings[0])
        self.assertEqual(readings[0], START)
        self.assertEqual([(e["data"]["change"], e["data"]["window"]) for e in events if e["type"] == "money"],
                         [(-250, "trainer"), (-10000, "trade")])

    def test_changes_the_other_events_account_for_give_no_money_event(self):
        self.evening()
        self.assertEqual(self.money_events(), [])

    def test_a_change_of_gold_nothing_explains_goes_out_at_reload_if_the_session_ends_first(self):
        self.game.run("openTrainer()")
        self.game.run("BuyTrainerService(1)")
        self.game.advance(1)
        self.assertEqual(self.money_events(), [dict(change=-5000, gold=START - 5000, window="trainer",
                                                    map=1411, x=43.6, y=68.7)])


if __name__ == "__main__":
    unittest.main()
