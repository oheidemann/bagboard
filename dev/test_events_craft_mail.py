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


if __name__ == "__main__":
    unittest.main()
