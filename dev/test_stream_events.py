"""Events: what happened in game (here the first one, a zone change), recorded once and never replaced. They ride
along with the batches the addon writes anyway, at the latest 5 minutes after they happened, and with everything
else at logout and /reload. The helper journals them without changing what the board shows, and serves them to the
agent: GET /events (filtered) and GET /now (where a character is, its gold and level, its last events).

    /usr/bin/python3 dev/test_stream_events.py      (or -m unittest discover dev)

The tests look only at what the helper serves, at what it writes into its data folder, and at the log the mocked
addon writes (the line between addon and helper).
"""
import time
import unittest
import urllib.error

from rig import RigTest
from test_stream_units import KEY, loot, record_line, records

NO_PRICES = "BagBoardNotes.priceIDs = {}"      # no price records: they would make batches of their own
OTHER = "Mortelle - Heathbloke"
ORGRIMMAR = dict(zone="Orgrimmar", subzone="Tal der Stärke", map=1454, x=0.4812, y=0.7256)


def batches(lines):
    """The batches in the log, in order: each a list of records (as records() gives them) closed by a padding."""
    found, current, padding = [], [], False
    for line in lines:
        if "[Lua] BBPAD" in line:
            if not padding:
                found.append(current)
                current = []
            padding = True
        else:
            got = records([line])
            if got:
                current.append(got[0])
                padding = False
    return found


class EventTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def batches(self):
        return batches(self.scratch.log_lines())

    def written(self, kind):
        return [r for batch in self.batches() for r in batch if r[2] == kind]

    def events(self, helper, query=""):
        return helper.get("/events" + query)["events"]

    def journal(self):
        return self.scratch.read_data("bagboard-journal-%s.jsonl" % time.strftime("%Y-%m")) or []


class RidingAlong(EventTest):
    def test_a_zone_change_while_a_reading_is_pending_goes_out_in_that_readings_batch_without_padding_of_its_own(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        before = len(self.batches())
        loot(self.game, 2592, 5)                    # a character reading, written within 30 seconds
        self.game.advance(3)
        self.game.go(**ORGRIMMAR)
        self.game.advance(40)
        new = self.batches()[before:]
        self.assertEqual(len(new), 1, new)
        self.assertEqual(sorted(r[2] for r in new[0] if r[3] == 1), ["char", "zone"])

    def test_a_zone_change_alone_goes_out_after_five_minutes_and_not_before(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        before = len(self.batches())
        self.game.go(**ORGRIMMAR)                   # changes no unit
        self.game.advance(295)
        self.assertEqual(self.batches()[before:], [])
        self.game.advance(10)
        new = self.batches()[before:]
        self.assertEqual([[r[2] for r in batch] for batch in new], [["zone"]])

    def test_a_pending_event_is_written_at_reload_and_at_logout_with_the_end_record(self):
        helper = self.start_helper()
        self.game.start()
        for leave in (self.game.reload, self.game.logout):     # a new UI after the reload: back in Durotar
            self.game.run(NO_PRICES)
            self.game.advance(40)
            before = len(self.batches())
            self.game.go(**ORGRIMMAR)
            self.game.advance(60)
            leave()
            new = self.batches()[before:]
            self.assertEqual([[r[2] for r in batch] for batch in new], [["zone", "end"]])
            session = new[0][0][0]
            journaled = helper.wait_for(lambda: [r for r in self.journal()
                                                 if r["session"] == session and r["type"] == "zone"])
            self.assertEqual([r["data"]["zone"] for r in journaled], ["Durotar", "Orgrimmar"])



class ZoneEvents(EventTest):
    def test_a_zone_change_is_served_with_zone_subzone_map_and_position_in_percent(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.game.go(**ORGRIMMAR)
        self.game.go(subzone="Tal der Weisheit", event="ZONE_CHANGED")
        self.game.go(event="ZONE_CHANGED_INDOORS")              # nothing changed: nothing recorded
        self.game.advance(301)
        events = helper.wait_for(lambda: len(self.events(helper)) == 3 and self.events(helper))
        session = self.written("start")[-1][0]
        self.assertEqual([(e["type"], e["char"], e["session"]) for e in events], [("zone", KEY, session)] * 3)
        self.assertEqual([e["data"] for e in events], [
            {"zone": "Durotar", "subzone": "Tal der Prüfungen", "instance": False, "map": 1411, "x": 43.6, "y": 68.7},
            {"zone": "Orgrimmar", "subzone": "Tal der Stärke", "instance": False, "map": 1454, "x": 48.1, "y": 72.6},
            {"zone": "Orgrimmar", "subzone": "Tal der Weisheit", "instance": False, "map": 1454, "x": 48.1, "y": 72.6},
        ])
        self.assertEqual([e["at"] for e in events], sorted(e["at"] for e in events))

    def test_in_an_instance_or_with_a_secret_position_the_event_has_no_place_and_on_a_flight_there_is_none(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")
        self.game.go(zone="Orgrimmar", subzone="Tal der Ehre", instance=False, secret=True)
        self.game.go(zone="Brachland", subzone="Crossroads", secret=False, taxi=True)
        self.game.go(zone="Durotar", subzone="Klingenhügel", event="ZONE_CHANGED")
        self.game.advance(301)
        events = helper.wait_for(lambda: len(self.events(helper)) == 3 and self.events(helper))
        self.assertEqual([e["data"] for e in events[1:]], [
            {"zone": "Der Flammenschlund", "subzone": "", "instance": True},
            {"zone": "Orgrimmar", "subzone": "Tal der Ehre", "instance": False},
        ])

    def test_the_board_data_does_not_change_with_events(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        served = helper.wait_for(lambda: helper.get("/data").get("db") and helper.get("/data"))
        mtime = helper.get("/mtime")["version"]
        self.game.go(**ORGRIMMAR)
        self.game.go(subzone="Tal der Weisheit", event="ZONE_CHANGED")
        self.game.advance(301)
        helper.wait_for(lambda: len(self.events(helper)) == 3)
        time.sleep(2.5)                             # the helper's watcher looks every two seconds
        self.assertEqual(helper.get("/data"), served)
        self.assertEqual(helper.get("/mtime")["version"], mtime)
        self.game.logout()
        helper.wait_for(lambda: helper.get("/mtime")["version"] != mtime)
        self.assertEqual(helper.get("/data")["db"]["chars"][KEY], served["db"]["chars"][KEY])



class Endpoints(EventTest):
    def play_two_characters(self):
        """Olpheer: two sessions (Durotar, Orgrimmar; after a /reload Durotar, Brachland), Mortelle one (Durotar),
        and a sale of another type in a session of its own, made by hand. Returns the events as /events serves them,
        once all of them are there."""
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.game.go(**ORGRIMMAR)
        self.game.advance(60)
        self.game.reload()
        self.game.run(NO_PRICES)
        self.game.advance(100)
        self.game.go(zone="Brachland", subzone="Crossroads", map=1413, x=0.52, y=0.3)
        self.game.advance(60)
        self.game.logout()
        other = self.new_game(account="TWO", name="Mortelle", now=self.game.now + 50)
        other.login()
        other.run(NO_PRICES)
        other.advance(40)
        other.logout()
        sale = {"c": KEY, "at": int(other.now) + 10, "prev": 0, "item": 4865, "count": 3, "money": 15}
        self.scratch.append_log([record_line("%d-beef" % (other.now + 10), 1, "sell", sale)])
        return helper, helper.wait_for(lambda: len(self.events(helper)) == 6 and self.events(helper))

    def test_events_leave_the_readings_out_and_filter_by_character_session_types_time_and_number(self):
        helper, events = self.play_two_characters()
        where = lambda found: [(e["char"], e["type"], e["data"].get("zone")) for e in found]
        self.assertEqual(where(events), [(KEY, "zone", "Durotar"), (KEY, "zone", "Orgrimmar"),
                                         (KEY, "zone", "Durotar"), (KEY, "zone", "Brachland"),
                                         (OTHER, "zone", "Durotar"), (KEY, "sell", None)])
        journaled = {r["type"] for r in self.journal()}
        self.assertTrue({"start", "char", "end"} <= journaled, journaled)
        first, second = events[0]["session"], events[2]["session"]
        self.assertNotEqual(first, second)

        self.assertEqual(where(self.events(helper, "?char=" + OTHER.replace(" ", "%20"))), [(OTHER, "zone", "Durotar")])
        self.assertEqual(where(self.events(helper, "?session=" + second)),
                         [(KEY, "zone", "Durotar"), (KEY, "zone", "Brachland")])
        self.assertEqual(where(self.events(helper, "?type=sell,flight")), [(KEY, "sell", None)])
        self.assertEqual(len(self.events(helper, "?type=zone,sell")), 6)
        self.assertEqual(where(self.events(helper, "?since=%d&until=%d" % (events[1]["at"], events[3]["at"]))),
                         [(KEY, "zone", "Orgrimmar"), (KEY, "zone", "Durotar"), (KEY, "zone", "Brachland")])
        self.assertEqual(where(self.events(helper, "?limit=2")), [(OTHER, "zone", "Durotar"), (KEY, "sell", None)])
        self.assertEqual(where(self.events(helper, "?char=%s&limit=1" % KEY.replace(" ", "%20"))),
                         [(KEY, "sell", None)])
        self.assertEqual(self.events(helper, "?type=char,bank,start,end,price,edit"), [])

    def test_events_refuse_a_filter_they_cannot_read(self):
        helper = self.start_helper()
        for query in ("?since=yesterday", "?limit=-1", "?type=Zone!", "?until=1e999"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                helper.get("/events" + query)
            self.assertEqual(caught.exception.code, 400, query)



class Now(EventTest):
    def test_now_gives_where_the_character_is_its_gold_level_that_it_is_live_and_its_last_twenty_events(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        for n in range(1, 23):                      # 22 subzones of Orgrimmar, then the last one again
            self.game.go(**dict(ORGRIMMAR, subzone="Gasse %d" % n, x=0.40 + n / 100.0))
            self.game.advance(5)
        self.game.advance(301)
        helper.wait_for(lambda: len(self.events(helper)) == 23)
        moved = self.game.now
        now = helper.get("/now")                    # the character of the last record
        self.assertEqual((now["char"], now["live"]), (KEY, True))
        self.assertEqual({k: now["place"][k] for k in ("zone", "subzone", "instance", "map", "x", "y")},
                         {"zone": "Orgrimmar", "subzone": "Gasse 22", "instance": False, "map": 1454, "x": 62.0,
                          "y": 72.6})
        self.assertEqual(now["place"]["at"], int(moved) - 306)
        self.assertEqual(now["flight"], None)
        self.assertEqual(now["gold"]["copper"], 184523)
        self.assertEqual(now["level"]["value"], 26)
        self.assertEqual(now["gold"]["at"], now["level"]["at"])
        self.assertLess(now["gold"]["at"], now["place"]["at"])
        self.assertEqual([e["data"]["subzone"] for e in now["events"]], ["Gasse %d" % n for n in range(3, 23)])
        self.assertEqual(helper.get("/now?char=" + KEY.replace(" ", "%20")), now)

    def test_now_gives_a_character_not_logged_in_its_last_known_values_with_their_times(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.game.go(**ORGRIMMAR)
        self.game.advance(20)
        left = int(self.game.now)
        self.game.logout()
        other = self.new_game(account="TWO", name="Mortelle", now=self.game.now + 600)
        other.login()
        other.run(NO_PRICES)
        other.advance(40)
        helper.wait_for(lambda: helper.get("/now")["char"] == OTHER)
        now = helper.get("/now?char=" + KEY.replace(" ", "%20"))
        self.assertEqual((now["char"], now["live"]), (KEY, False))
        self.assertEqual((now["place"]["subzone"], now["place"]["at"]), ("Tal der Stärke", left - 20))
        self.assertEqual(now["gold"]["copper"], 184523)
        self.assertLess(now["gold"]["at"], left)
        self.assertEqual([e["data"]["zone"] for e in now["events"]], ["Durotar", "Orgrimmar"])
        self.assertTrue(helper.get("/now")["live"])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            helper.get("/now?char=Nobody")
        self.assertEqual(caught.exception.code, 404)

    def test_a_character_whose_game_crashed_is_live_no_longer_once_the_game_starts_again(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.game.go(**ORGRIMMAR)
        self.game.advance(301)
        helper.wait_for(lambda: len(self.events(helper)) == 2)
        mine = "/now?char=" + KEY.replace(" ", "%20")
        self.assertTrue(helper.get(mine)["live"])
        self.game.crash()                           # no end record: as far as the log says, still playing
        self.assertTrue(helper.get(mine)["live"])
        other = self.new_game(account="TWO", name="Mortelle", now=self.game.now + 120)
        other.start()                               # the game starts again (the log starts over), with another character
        other.run(NO_PRICES)
        other.advance(40)
        helper.wait_for(lambda: helper.get("/now")["char"] == OTHER)
        now = helper.get(mine)
        self.assertEqual((now["live"], now["place"]["subzone"]), (False, "Tal der Stärke"))
        self.assertTrue(helper.get("/now")["live"])



class InGame(EventTest):
    def test_bb_says_how_many_events_the_session_recorded_and_wrote(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)                       # the login's zone event went out with the start record
        self.game.go(**ORGRIMMAR)                   # waits
        self.game.slash("")
        line = [l for l in self.game.chat_lines() if "events" in l.lower()]
        self.assertEqual(len(line), 1, self.game.chat_lines())
        self.assertIn("2 recorded, 1 written", line[0])


if __name__ == "__main__":
    unittest.main()
