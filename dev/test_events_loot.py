"""Loot and kills: every loot window of the player's own, with its source (a creature, an object, fishing, a
container item) and all it held (items, money, currency), and every creature the player killed, with where. Nothing
of other players: not their loot, not their kills, not their names.

    /usr/bin/python3 dev/test_events_loot.py      (or -m unittest discover dev)

The tests drive the mocked game the way the player plays and look only at what the helper serves (/events) and
writes into its data folder (the journal).
"""
import json
import unittest

from test_stream_events import NO_PRICES, EventTest

BOAR = "Creature-0-5208-1-1411-3100-0000A1B2C3"          # Gezackter Eber, NPC 3100
BOAR_2 = "Creature-0-5208-1-1411-3100-0000A1B2C4"
SCORPID = "Creature-0-5208-1-1411-3127-0000A1B2D0"       # Höllenschwanzskorpid, NPC 3127
HERB = "GameObject-0-5208-1-1411-1618-0000B1C2D3"        # Erdwurzel, a herb node
CHEST = "GameObject-0-5208-1-1411-2843-0000B1C2E4"       # a chest whose name the client gives
BOBBER = "GameObject-0-5208-1-1411-35591-0000B1C2F5"     # the fishing bobber
CLAM = "Item-5208-0-4000000012345678"                    # an opened Kleine Muschel (item 5523)
GRUNZ = "Player-5208-0B1C2D3E"                           # another player in the group
GRUNZ_NAME = "Grunzbart"


class LootTest(EventTest):
    def setUp(self):
        super().setUp()
        self.helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.run("""
            GUID_NAMES[%r] = "Gezackter Eber"; GUID_NAMES[%r] = "Gezackter Eber"
            GUID_NAMES[%r] = "Höllenschwanzskorpid"; GUID_NAMES[%r] = "Kleine Truhe"
            GUID_NAMES[%r] = %r
            ITEM_GUIDS[%r] = 5523
            GROUP[%r] = true
        """ % (BOAR, BOAR_2, SCORPID, CHEST, GRUNZ, GRUNZ_NAME, CLAM, GRUNZ_NAME))
        self.game.advance(40)

    def served(self, kind, count):
        """The events of that type, once count of them are served."""
        self.game.advance(301)
        found = lambda: [e for e in self.events(self.helper, "?type=" + kind)]
        return self.helper.wait_for(lambda: len(found()) >= count and found())


class LootSources(LootTest):
    def test_a_creature_a_herb_node_a_fishing_catch_and_an_opened_container_each_give_a_loot_event_with_its_source(self):
        self.game.loot_window([{"item": 4865, "n": 2, "from": [BOAR]}, {"item": 2589, "n": 1, "from": [BOAR]}])
        self.game.cast("Erdwurzel", 2366)                       # Kräutersammeln, aimed at the node
        self.game.loot_window([{"item": 2449, "n": 3, "from": [HERB]}])
        self.game.loot_window([{"item": 6358, "n": 1, "from": [BOBBER]}], fishing=True)
        self.game.loot_window([{"item": 2589, "n": 4, "from": [CLAM]}], from_item=True)
        self.game.loot_window([{"item": 929, "n": 1, "from": [CHEST]}], autoloot=False)
        events = self.served("loot", 5)
        self.assertEqual([e["data"]["source"] for e in events], [
            {"kind": "creature", "npc": 3100, "name": "Gezackter Eber"},
            {"kind": "object", "id": 1618, "name": "Erdwurzel"},
            {"kind": "fishing"},
            {"kind": "item", "item": 5523},
            {"kind": "object", "id": 2843, "name": "Kleine Truhe"},
        ])
        self.assertEqual([e["data"]["slots"] for e in events], [
            [{"item": 4865, "n": 2}, {"item": 2589, "n": 1}],
            [{"item": 2449, "n": 3}],
            [{"item": 6358, "n": 1}],
            [{"item": 2589, "n": 4}],
            [{"item": 929, "n": 1}],
        ])
        self.assertEqual({(e["data"]["map"], e["data"]["x"], e["data"]["y"]) for e in events}, {(1411, 43.6, 68.7)})

    def test_one_loot_window_of_two_creatures_names_both_and_one_from_a_secret_source_has_none(self):
        self.game.loot_window([{"item": 4865, "n": 1, "from": [BOAR, SCORPID]}, {"item": 2589, "n": 2, "from": [BOAR_2]}])
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")
        self.game.run("GUID_NAMES[%r] = SECRET" % SCORPID)
        self.game.loot_window([{"item": 2589, "n": 1, "from": ["secret"]}, {"item": 4865, "n": 1, "from": [SCORPID]}])
        first, second = self.served("loot", 2)
        boar = {"kind": "creature", "npc": 3100, "name": "Gezackter Eber"}
        self.assertEqual(first["data"]["source"], boar)
        self.assertEqual(first["data"]["sources"], [boar, {"kind": "creature", "npc": 3127, "name": "Höllenschwanzskorpid"},
                                                    boar])
        self.assertEqual(second["data"], {"source": {"kind": "creature", "npc": 3127},
                                          "slots": [{"item": 2589, "n": 1}, {"item": 4865, "n": 1}]})


class LootMoney(LootTest):
    def test_money_and_currency_in_a_loot_window_are_in_its_loot_event(self):
        self.game.loot_window([{"money": 10503, "from": [BOAR]}, {"currency": 3402, "n": 5, "from": [BOAR]},
                               {"item": 4865, "n": 1, "from": [BOAR]}])
        self.game.loot_window([{"money": 47, "from": [SCORPID]}])
        first, second = self.served("loot", 2)
        self.assertEqual(first["data"]["slots"], [{"money": 10503}, {"currency": 3402, "n": 5}, {"item": 4865, "n": 1}])
        self.assertEqual(second["data"]["slots"], [{"money": 47}])
        self.assertEqual(second["data"]["source"]["npc"], 3127)


class GroupPlay(LootTest):
    def test_in_a_group_other_players_loot_kills_and_names_reach_nothing(self):
        self.game.chat_message("CHAT_MSG_LOOT", "%s erhält Beute: [Leinenstoff]." % GRUNZ_NAME, GRUNZ_NAME, "", "", GRUNZ_NAME,
                       "", 0, 0, "", 0, 7, GRUNZ)
        self.game.chat_message("CHAT_MSG_MONEY", "Euer Anteil an der Beute: 12 Kupfer.", "", "", "", "", "", 0, 0, "", 0, 8, "")
        self.game.kill(BOAR_2, by=GRUNZ)                                    # Grunzbart's kill
        self.game.cast(GRUNZ_NAME, 774)                                     # a heal on him
        self.game.loot_window([{"item": 2589, "n": 1, "from": [BOAR_2, GRUNZ]},
                               {"item": 4865, "n": 1, "from": [HERB]}])      # his GUID among the sources
        self.game.kill(BOAR)
        self.game.loot_window([{"item": 4865, "n": 1, "from": [BOAR]}])
        events = self.served("loot", 2)
        self.assertEqual([(e["data"]["source"], e["data"].get("sources")) for e in events], [
            ({"kind": "creature", "npc": 3100, "name": "Gezackter Eber"},
             [{"kind": "creature", "npc": 3100, "name": "Gezackter Eber"}, {"kind": "object", "id": 1618}]),
            ({"kind": "creature", "npc": 3100, "name": "Gezackter Eber"}, None),
        ])
        self.assertEqual([e["data"]["npc"] for e in self.events(self.helper, "?type=kill")], [3100])
        self.game.logout()
        journal = self.helper.wait_for(lambda: any(r["type"] == "end" for r in self.journal()) and self.journal())
        text = json.dumps(journal, ensure_ascii=False)
        for other in (GRUNZ_NAME, GRUNZ, "Anteil"):
            self.assertNotIn(other, text)


class Kills(LootTest):
    def test_the_players_kill_gives_kill_with_where_one_by_someone_else_none_and_a_hidden_target_is_hidden(self):
        self.game.kill(BOAR)
        self.game.kill(SCORPID, by=GRUNZ)
        self.game.kill(GRUNZ)                                               # a player, not a creature
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")
        self.game.kill("secret")
        self.game.kill(SCORPID, by="secret")
        self.game.run("GUID_NAMES[%r] = SECRET" % SCORPID)
        self.game.kill(SCORPID)
        events = self.served("kill", 3)
        self.assertEqual([e["data"] for e in events], [
            {"npc": 3100, "name": "Gezackter Eber", "map": 1411, "x": 43.6, "y": 68.7},
            {"hidden": True},
            {"npc": 3127},
        ])


if __name__ == "__main__":
    unittest.main()
