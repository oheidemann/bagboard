"""Quests and progress as events: a quest accepted (quest), handed in with what it paid (turnin), a level-up
(level), reputation (rep, read from the standing), a skill-up (skill) and a currency such as Merchant's Favor
(currency), each with the value after. An update from the game that changes nothing records nothing.

    /usr/bin/python3 dev/test_events_quests.py      (or -m unittest discover dev)

The tests drive the mocked game the way the player would play and look only at what the helper serves (/events)
and writes into its data folder.
"""
import unittest

from test_stream_events import NO_PRICES, EventTest
from test_stream_units import KEY

# A quest with two rewards to choose from, one fixed reward and Merchant's Favor (Heiltrank, Krummsäbel des Affen,
# Seidenstoff; 3402 is Merchant's Favor).
OFFER = """offerReward({ id = 7001, title = "Ärger in Klingenhügel", xp = 1450, money = 2500,
  choices = { {929, 5}, {6659, 1} }, rewards = { {4306, 3} }, currencies = { {3402, 25} } })"""


class QuestEvents(EventTest):
    def play(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        return helper

    def progress(self, helper, types, count):
        """The events of those types, once there are count of them."""
        query = "?type=" + types
        return helper.wait_for(lambda: len(self.events(helper, query)) == count and self.events(helper, query))

    def test_accepting_and_handing_in_a_quest_gives_quest_and_turnin_with_the_chosen_item_xp_and_money(self):
        helper = self.play()
        self.game.run("acceptQuest(7001)")
        self.game.advance(60)
        self.game.run(OFFER)                        # the reward panel opens
        self.game.run("GetQuestReward(2)")          # the player picks the sabre
        self.game.advance(301)
        quest, turnin = self.progress(helper, "quest,turnin", 2)
        self.assertEqual((quest["type"], quest["char"], quest["data"]["quest"]), ("quest", KEY, 7001))
        self.assertEqual(quest["data"]["map"], 1411)          # where it happened
        self.assertEqual(turnin["type"], "turnin")
        self.assertEqual({k: turnin["data"].get(k) for k in ("quest", "xp", "money", "choice", "items", "currencies")},
                         {"quest": 7001, "xp": 1450, "money": 2500, "choice": {"id": 6659, "n": 1},
                          "items": [{"id": 4306, "n": 3}, {"id": 6659, "n": 1}],
                          "currencies": [{"id": 3402, "n": 25}]})

    def test_a_quest_handed_in_without_a_choice_has_no_choice_and_one_handed_in_unseen_still_its_xp_and_money(self):
        helper = self.play()
        self.game.run("""offerReward({ id = 7002, title = "Post für Orgrimmar", xp = 300, money = 90,
                         rewards = { {2589, 2} } })""")
        self.game.run("GetQuestReward(0)")
        self.game.advance(5)
        self.game.fire("QUEST_TURNED_IN", 7003, 120, 0)       # no reward panel seen (handed in by another addon)
        self.game.advance(301)
        first, second = self.progress(helper, "turnin", 2)
        self.assertEqual({k: first["data"].get(k) for k in ("quest", "xp", "money", "choice", "items")},
                         {"quest": 7002, "xp": 300, "money": 90, "choice": None, "items": [{"id": 2589, "n": 2}]})
        self.assertEqual({k: second["data"].get(k) for k in ("quest", "xp", "money", "choice", "items")},
                         {"quest": 7003, "xp": 120, "money": 0, "choice": None, "items": None})


if __name__ == "__main__":
    unittest.main()
