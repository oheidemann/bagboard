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


class Playing(EventTest):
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


class QuestEvents(Playing):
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


class ProgressEvents(Playing):
    def test_a_level_up_a_reputation_gain_a_skill_up_and_a_favor_gain_give_one_event_each_with_the_value_after(self):
        helper = self.play()
        self.game.run("levelUp()")                  # PLAYER_LEVEL_UP and PLAYER_LEVEL_CHANGED both come
        self.game.run("gainRep(2587, 4000, true)")  # UPDATE_FACTION and FACTION_STANDING_CHANGED both come
        self.game.run('skillUp("Kochkunst", 171)')
        self.game.run("gainCurrency(3402, 40)")
        self.game.advance(301)
        level, rep, skill, currency = self.progress(helper, "level,rep,skill,currency", 4)
        self.assertEqual((level["type"], level["data"]["level"]), ("level", 27))
        self.assertEqual(level["data"]["map"], 1411)
        # Friendly 5,275 of 6,000, then 4,000 more: Honored 3,275 of 12,000 (as measured in game on 11 Dec 2026)
        self.assertEqual({k: rep["data"].get(k) for k in ("faction", "name", "amount", "standing", "label", "progress", "of")},
                         {"faction": 2587, "name": "Versorgung und Logistik Durotar", "amount": 4000, "standing": 6,
                          "label": "Wohlwollend", "progress": 3275, "of": 12000})
        self.assertEqual({k: skill["data"].get(k) for k in ("skill", "name", "rank", "max", "amount")},
                         {"skill": 185, "name": "Kochkunst", "rank": 171, "max": 225, "amount": 1})
        self.assertEqual({k: currency["data"].get(k) for k in ("currency", "name", "change", "amount")},
                         {"currency": 3402, "name": "Händlergunst", "change": 40, "amount": 160})
        self.assertEqual({e["char"] for e in (level, rep, skill, currency)}, {KEY})

    def test_a_faction_or_skill_seen_for_the_first_time_is_marked_new(self):
        helper = self.play()
        self.game.run('FACTIONS[#FACTIONS + 1] = { factionID = 81, name = "Donnerfels", standing = 0 }')
        self.game.run("gainRep(81, 250)")
        self.game.run('skillUp("Schneiderei", 1, 75)')
        self.game.advance(301)
        rep, skill = self.progress(helper, "rep,skill", 2)
        self.assertEqual({k: rep["data"].get(k) for k in ("faction", "new", "amount", "progress")},
                         {"faction": 81, "new": True, "amount": None, "progress": 250})
        self.assertEqual({k: skill["data"].get(k) for k in ("skill", "name", "new", "rank", "max")},
                         {"skill": 197, "name": "Schneiderei", "new": True, "rank": 1, "max": 75})

    def test_updates_that_change_nothing_give_no_event(self):
        helper = self.play()
        for _ in range(3):
            self.game.fire("UPDATE_FACTION")
            self.game.fire("SKILL_LINES_CHANGED")
            self.game.fire("CURRENCY_DISPLAY_UPDATE")
            self.game.fire("CURRENCY_DISPLAY_UPDATE", 3402, 120, 0, 0)
            self.game.fire("PLAYER_LEVEL_UP", 26)
            self.game.fire("QUEST_LOG_UPDATE")
            self.game.advance(20)
        self.game.run("gainCurrency(3402, -30)")    # then one real change, spent at a quartermaster
        self.game.fire("CURRENCY_DISPLAY_UPDATE")
        self.game.advance(301)
        events = self.progress(helper, "level,rep,skill,currency,quest,turnin", 1)
        self.assertEqual([(e["type"], e["data"]["change"], e["data"]["amount"]) for e in events],
                         [("currency", -30, 90)])
        self.game.reload()                          # a new session: what is there is no event
        self.game.run(NO_PRICES)
        self.game.advance(301)
        helper.wait_for(lambda: len(self.events(helper, "?type=zone")) == 2)
        self.assertEqual(len(self.events(helper, "?type=level,rep,skill,currency")), 1)


if __name__ == "__main__":
    unittest.main()
