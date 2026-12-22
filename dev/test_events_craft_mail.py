"""Events of crafting and of mail between the player's own characters: craft (recipe, product, count), mailsent
(items, money, the receiver when it is one of the player's own characters) and mailtaken (items, money, the
sender: an own character or "other"). No other player's name goes into any of them.

    /usr/bin/python3 dev/test_events_craft_mail.py      (or -m unittest discover dev)

The tests drive the mocked game the way the player would (the profession window's Create button, the mailbox) and
look only at what the helper serves (/events) and writes into its data folder (the journal).
"""
import unittest

from test_stream_events import NO_PRICES, OTHER, EventTest
from test_stream_units import KEY

HEILTRANK, WILDDORNROSE, BLEIPHIOLE = 929, 2453, 3372      # recipe 3447 makes a Heiltrank of one of each
LEINENSTOFF, SEIDENSTOFF = 2589, 4306


class Crafting(EventTest):
    def play(self, *setup):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        for code in setup:
            self.game.run(code)
        self.game.advance(40)
        return helper

    def crafts(self, helper, n):
        found = helper.wait_for(lambda: len(self.events(helper, "?type=craft")) >= n
                                and self.events(helper, "?type=craft"))
        self.assertEqual(len(found), n, found)
        return found

    def test_crafting_three_of_a_recipe_gives_three_crafts_with_their_product_and_place(self):
        helper = self.play()
        self.game.craft(3447, 3)
        self.game.advance(45)                       # three casts of three seconds, then the bags' reading
        crafts = self.crafts(helper, 3)
        self.assertEqual([(e["char"], e["data"]) for e in crafts], [(KEY, {
            "recipe": 3447, "item": HEILTRANK, "count": 1, "map": 1411, "x": 43.6, "y": 68.7})] * 3)
        self.assertEqual(len({e["at"] for e in crafts}), 3)       # each when it was made

    def test_a_craft_is_the_same_whether_the_result_comes_before_or_after_the_cast_or_not_at_all(self):
        helper = self.play()
        for order in ("result first", "no result", "cast first"):
            self.game.run('CRAFTING.order = "%s"' % order)
            self.game.craft(3447, 1)
            self.game.advance(45)
        crafts = self.crafts(helper, 3)
        self.assertEqual([(e["data"]["recipe"], e["data"]["item"], e["data"]["count"]) for e in crafts],
                         [(3447, HEILTRANK, 1)] * 3)

    def test_the_count_is_what_the_client_says_was_made(self):
        helper = self.play("CRAFTING.made = 3")     # a bonus: three from one go
        self.game.craft(3447, 1)
        self.game.advance(45)
        self.assertEqual(self.crafts(helper, 1)[0]["data"]["count"], 3)

    def test_other_casts_are_no_crafts(self):
        helper = self.play()
        self.game.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-3-1-1-1-2366-1", 2366)     # herb gathering
        self.game.fire("UNIT_SPELLCAST_SUCCEEDED", "party1", "Cast-3-1-1-1-3447-2", 3447)     # someone else's craft
        self.game.craft(3447, 1)
        self.game.advance(45)
        self.assertEqual([e["data"]["recipe"] for e in self.crafts(helper, 1)], [3447])


class Mail(EventTest):
    def play(self):
        """Mortelle has played on this account before, so she is one of the player's own characters."""
        helper = self.start_helper()
        mortelle = self.new_game(name="Mortelle")
        mortelle.start()
        mortelle.advance(5)
        mortelle.logout()
        self.game.now = mortelle.now + 10
        self.game.login()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        return helper

    def mail_events(self, helper, kind, n):
        found = helper.wait_for(lambda: len(self.events(helper, "?type=" + kind)) >= n
                                and self.events(helper, "?type=" + kind))
        self.assertEqual(len(found), n, found)
        return [e["data"] for e in found]

    def assert_no_name(self, name):
        for record in self.journal():
            self.assertNotIn(name, repr(record), record)

    def test_mail_to_an_own_character_names_it_and_to_another_player_does_not(self):
        helper = self.play()
        self.game.open_mailbox()
        self.game.send_mail("Mortelle", slots=[(1, 2), (1, 6)], money=25000)       # 20 Seidenstoff, 20 Leinenstoff
        self.game.advance(2)
        self.game.send_mail("Grimbart-Heathbloke", money=500)
        self.game.advance(2)
        self.game.send_mail("Niemand", slots=[(0, 2)])          # no such character: the client refuses it
        self.game.advance(2)
        self.game.close_mailbox()
        self.game.advance(40)
        sent = self.mail_events(helper, "mailsent", 2)
        self.assertEqual([{k: v for k, v in s.items() if k not in ("map", "x", "y")} for s in sent], [
            {"to": OTHER, "items": [{"item": SEIDENSTOFF, "count": 20}, {"item": LEINENSTOFF, "count": 20}],
             "money": 25000, "postage": 60},
            {"money": 500, "postage": 30},
        ])
        self.assertEqual((sent[0]["map"], sent[0]["x"]), (1411, 43.6))
        self.assert_no_name("Grimbart")

    def test_taking_items_and_gold_names_an_own_sender_and_any_other_as_other(self):
        helper = self.play()
        self.game.mail_arrives("Mortelle", "Stoff", money=1500, items=[(SEIDENSTOFF, 20), (LEINENSTOFF, 7)])
        self.game.mail_arrives("Grimbart", "Danke", money=9000)
        self.game.mail_arrives("Thrall", "Belohnung", items=[(HEILTRANK, 2)])       # an NPC's mail
        self.game.open_mailbox()
        self.game.run("TakeInboxItem(1, 1)")         # Thrall's potions
        self.game.advance(1)
        self.game.run("TakeInboxMoney(1)")           # Grimbart's gold; his mail goes, Mortelle's moves up
        self.game.advance(1)
        self.game.run("TakeInboxItem(1, 2)")         # Mortelle's Leinenstoff
        self.game.advance(1)
        self.game.run("AutoLootMailItem(1)")         # the rest of Mortelle's mail
        self.game.advance(1)
        self.game.close_mailbox()
        self.game.advance(40)
        taken = self.mail_events(helper, "mailtaken", 4)
        self.assertEqual([{k: v for k, v in t.items() if k not in ("map", "x", "y")} for t in taken], [
            {"from": "other", "items": [{"item": HEILTRANK, "count": 2}]},
            {"from": "other", "money": 9000},
            {"from": OTHER, "items": [{"item": LEINENSTOFF, "count": 7}]},
            {"from": OTHER, "items": [{"item": SEIDENSTOFF, "count": 20}], "money": 1500},
        ])
        self.assert_no_name("Grimbart")

    def test_a_take_is_recorded_also_when_the_client_empties_the_mail_before_the_hook_sees_it(self):
        helper = self.play()
        self.game.mail_arrives("Mortelle", "Stoff", money=700, items=[(SEIDENSTOFF, 5)])
        self.game.run("MAIL_INSTANT = true")
        self.game.open_mailbox()
        self.game.run("AutoLootMailItem(1)")
        self.game.close_mailbox()
        self.game.advance(40)
        taken = self.mail_events(helper, "mailtaken", 1)
        self.assertEqual((taken[0]["from"], taken[0]["items"], taken[0]["money"]),
                         (OTHER, [{"item": SEIDENSTOFF, "count": 5}], 700))

    def test_auction_house_mail_is_no_mailtaken(self):
        helper = self.play()
        self.game.mail_arrives("Auktionshaus", "Auktion erfolgreich: Seidenstoff", money=4750,
                               invoice=dict(invoiceType="seller", itemName="Seidenstoff", playerName="Grimbart",
                                            bid=5000, buyout=5000, deposit=60, consignment=250, count=20))
        self.game.mail_arrives("Auktionshaus", "Auktion abgelaufen: Leinenstoff", items=[(LEINENSTOFF, 10)])
        self.game.mail_arrives("Mortelle", "Gold", money=100)
        self.game.open_mailbox()
        self.game.run("TakeInboxMoney(3)")           # the auction house's: sold
        self.game.advance(1)
        self.game.run("AutoLootMailItem(2)")         # expired, no invoice
        self.game.advance(1)
        self.game.run("TakeInboxMoney(1)")
        self.game.advance(1)
        self.game.close_mailbox()
        self.game.advance(40)
        self.assertEqual([(t["from"], t["money"]) for t in self.mail_events(helper, "mailtaken", 1)], [(OTHER, 100)])


if __name__ == "__main__":
    unittest.main()
