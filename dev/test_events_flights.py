"""Flights, the hearthstone's binding and death as events: a flight at take-off (where from, where to, the cost) and
its landing (where the character really is, whether that was the destination, how long it took, which signal
noticed it), followed through a /reload in the air; /now says the character is on a flight until it lands. Also
binding the hearthstone (the inn), dying (where, and the corpse) and being alive again (where).

    /usr/bin/python3 dev/test_events_flights.py      (or -m unittest discover dev)

The tests drive the mocked game the way the player plays and look only at what the helper serves (/events, /now)
and at what it journals.
"""
import re
import time
import unittest

from test_stream_events import NO_PRICES, EventTest
from test_stream_units import KEY

ORGRIMMAR = dict(zone="Orgrimmar", subzone="Tal der Stärke", map=1454, x=0.4511, y=0.6393)
BRACHLAND = dict(zone="Brachland", subzone="", map=1413, x=0.5031, y=0.2214)
CAMP_MOJACHE = dict(zone="Feralas", subzone="Camp Mojache", map=1444, x=0.7545, y=0.4433)
RATSCHET = dict(zone="Brachland", subzone="Ratschet", map=1413, x=0.6311, y=0.3708)
MOJACHE, WEGEKREUZ = 3, 2                       # slots on Orgrimmar's taxi map (mockgame.TAXI)


class FlightTest(EventTest):
    def setUp(self):
        super().setUp()
        self.helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.go(**ORGRIMMAR)
        self.game.advance(40)

    def take_off(self, slot=MOJACHE):
        self.game.open_taxi()
        self.game.take_taxi(slot)
        self.took_off = int(self.game.now)

    def served(self, count, query=""):
        """The events once there are count of them (after the login's zone events: Durotar, Orgrimmar)."""
        return self.helper.wait_for(lambda: len(self.events(self.helper, query)) == count
                                    and self.events(self.helper, query))


class Flights(FlightTest):
    def test_a_flight_gives_flight_at_take_off_and_land_at_the_destination_with_no_zone_events_in_between(self):
        self.take_off()
        self.game.advance(60)
        self.game.go(**BRACHLAND)                   # flying over: no zone events
        self.game.advance(60)
        self.game.go(zone="Tausend Nadeln", subzone="", map=1441, event="ZONE_CHANGED_NEW_AREA")
        self.game.advance(80)
        self.game.land(control=False, **CAMP_MOJACHE)
        self.game.advance(2)
        landed = int(self.game.now)
        self.game.go(event="ZONE_CHANGED")          # the client tells once more where it is: nothing new
        self.game.advance(301)
        events = self.served(4)
        self.assertEqual([e["type"] for e in events], ["zone", "zone", "flight", "land"])
        flight, land = events[2], events[3]
        self.assertEqual(flight["data"], {"from": "Orgrimmar, Durotar", "to": "Camp Mojache, Feralas", "cost": 1820,
                                          "map": 1454, "x": 45.1, "y": 63.9})
        self.assertEqual(flight["at"], self.took_off)
        self.assertEqual(land["data"], {"zone": "Feralas", "subzone": "Camp Mojache", "instance": False,
                                        "map": 1444, "x": 75.5, "y": 44.3, "to": "Camp Mojache, Feralas",
                                        "arrived": True, "took": 201, "signal": "taxi"})
        self.assertEqual(land["at"], landed - 1)    # the next look, a second after landing
        self.assertEqual(land["session"], flight["session"])

    def test_a_flight_broken_off_lands_where_it_stops_marked_as_not_the_destination(self):
        self.take_off()
        self.game.advance(90)
        self.game.go(**RATSCHET)
        self.game.run("TaxiRequestEarlyLanding()")  # the player asks to get off
        self.game.advance(10)
        self.game.land(control=True)                # the client says it gave control back
        self.game.advance(301)
        land = self.served(4)[3]
        self.assertEqual(land["type"], "land")
        self.assertEqual(land["data"], {"zone": "Brachland", "subzone": "Ratschet", "instance": False, "map": 1413,
                                        "x": 63.1, "y": 37.1, "to": "Camp Mojache, Feralas", "arrived": False,
                                        "took": 100, "signal": "control"})

    def test_landing_somewhere_else_without_asking_is_not_the_destination_either(self):
        self.take_off(WEGEKREUZ)
        self.game.advance(30)
        self.game.land(control=False, **RATSCHET)   # not the Crossroads
        self.game.advance(301)
        land = self.served(4)[3]
        self.assertEqual((land["data"]["to"], land["data"]["arrived"], land["data"]["subzone"]),
                         ("Das Wegekreuz, Brachland", False, "Ratschet"))

    def test_after_a_reload_in_flight_the_new_sessions_land_arrives_without_its_own_flight(self):
        self.take_off()
        self.game.advance(60)
        self.game.go(**BRACHLAND)
        self.game.advance(20)
        self.game.reload(place=dict(BRACHLAND, taxi=True))     # the new UI finds the character in the air
        self.game.run(NO_PRICES)
        self.game.advance(100)
        self.game.go(zone="Tausend Nadeln", subzone="", map=1441)
        self.game.advance(100)
        self.game.land(control=False, **CAMP_MOJACHE)
        self.game.advance(301)
        events = self.served(4)
        self.assertEqual([e["type"] for e in events], ["zone", "zone", "flight", "land"])
        flight, land = events[2], events[3]
        self.assertNotEqual(land["session"], flight["session"])
        self.assertEqual(self.events(self.helper, "?session=" + land["session"]), [land])
        self.assertEqual({k: land["data"][k] for k in ("subzone", "to", "arrived", "took", "signal", "resumed")},
                         {"subzone": "Camp Mojache", "to": "Camp Mojache, Feralas", "arrived": True, "took": 281,
                          "signal": "taxi", "resumed": True})

    def test_a_character_that_logged_out_in_the_air_and_comes_back_on_the_ground_has_landed_at_login(self):
        self.take_off()
        self.game.advance(60)
        self.game.logout()
        self.game.now += 3600
        self.game.login(place=CAMP_MOJACHE)
        self.game.run(NO_PRICES)
        self.game.advance(301)
        events = self.served(5)                 # every session starts with a zone event, this one too
        self.assertEqual([e["type"] for e in events], ["zone", "zone", "flight", "zone", "land"])
        self.assertEqual(events[4]["data"], {"zone": "Feralas", "subzone": "Camp Mojache", "instance": False,
                                             "map": 1444, "x": 75.5, "y": 44.3, "to": "Camp Mojache, Feralas",
                                             "arrived": True, "signal": "login", "resumed": True})
        self.game.advance(10)
        self.game.reload(place=CAMP_MOJACHE)                   # nothing to land any more
        self.game.run(NO_PRICES)
        self.game.advance(301)
        self.assertEqual(len(self.events(self.helper, "?type=land")), 1)


class BoardData(FlightTest):
    def test_a_flight_kept_for_after_a_reload_changes_neither_the_board_data_nor_its_version(self):
        self.take_off()
        self.game.advance(60)
        self.game.logout()                      # in the air: the saved file keeps the flight for the next session
        text = self.scratch.saved_text()
        self.assertIn('["flights"]', text)
        served = self.helper.wait_for(lambda: self.helper.get("/data")["db"] and self.helper.get("/data"))
        self.assertNotIn("flights", served["db"])
        without = re.sub(r'\["flights"\] = \{\n(?:[^\n]*\n)*?\},\n\},\n', "", text, count=1)
        self.assertNotIn('["flights"]', without)
        self.scratch.write_saved_text(without)  # the same saved file without the flight
        self.helper.wait_for(lambda: self.helper.get("/mtime")["mtime"] != 0)
        time.sleep(2.5)                         # the helper's watcher looks every two seconds
        self.assertEqual(self.helper.get("/data"), served)


class NowOnAFlight(FlightTest):
    def test_now_says_the_character_is_on_a_flight_and_to_where_until_it_lands(self):
        self.served(2)
        self.assertIsNone(self.helper.get("/now")["flight"])
        self.take_off()
        self.game.advance(301)
        self.served(3)
        now = self.helper.get("/now")
        self.assertEqual(now["flight"], {"from": "Orgrimmar, Durotar", "to": "Camp Mojache, Feralas", "cost": 1820,
                                         "at": self.took_off, "session": self.events(self.helper)[2]["session"]})
        self.game.reload(place=dict(BRACHLAND, taxi=True))     # still in the air in the new session
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.helper.wait_for(lambda: self.helper.get("/now")["session"] != now["session"])
        self.assertEqual(self.helper.get("/now")["flight"], now["flight"])
        self.game.land(control=False, **CAMP_MOJACHE)
        self.game.advance(301)
        self.served(4)
        landed = self.helper.get("/now")
        self.assertIsNone(landed["flight"])
        self.assertEqual((landed["place"]["subzone"], landed["place"]["event"]), ("Camp Mojache", "land"))


GRAVEYARD = dict(zone="Durotar", subzone="Friedhof von Razor Hill", map=1411, x=0.5402, y=0.4011)
KLINGENHUEGEL = dict(zone="Durotar", subzone="Klingenhügel", map=1411, x=0.5711, y=0.5523)


class BindingAndDeath(FlightTest):
    def test_binding_the_hearthstone_gives_bind_with_the_inns_name(self):
        self.game.bind("Tal der Stärke")
        self.game.advance(301)
        bind = self.served(3)[2]
        self.assertEqual((bind["type"], bind["char"]), ("bind", KEY))
        self.assertEqual(bind["data"], {"inn": "Tal der Stärke", "map": 1454, "x": 45.1, "y": 63.9})

    def test_dying_releasing_and_running_back_give_death_with_the_corpse_and_alive_where_the_body_is(self):
        self.game.go(**KLINGENHUEGEL)
        self.game.advance(10)
        self.game.die()
        self.game.advance(5)
        self.game.release(**GRAVEYARD)              # a ghost at the graveyard: nothing yet
        self.game.advance(60)
        self.game.go(subzone="Klingenhügel", x=0.5698, y=0.5531, event="ZONE_CHANGED")
        self.game.revive(x=0.5702, y=0.5520)
        self.game.advance(301)
        events = self.served(7)
        self.assertEqual([(e["type"], e["data"].get("subzone")) for e in events][2:],
                         [("zone", "Klingenhügel"), ("death", "Klingenhügel"), ("zone", "Friedhof von Razor Hill"),
                          ("zone", "Klingenhügel"), ("alive", "Klingenhügel")])
        self.assertEqual(events[3]["data"], {"zone": "Durotar", "subzone": "Klingenhügel", "instance": False,
                                             "map": 1411, "x": 57.1, "y": 55.2,
                                             "corpse": {"map": 1411, "x": 57.1, "y": 55.2}})
        self.assertEqual(events[6]["data"], {"zone": "Durotar", "subzone": "Klingenhügel", "instance": False,
                                             "map": 1411, "x": 57.0, "y": 55.2, "released": True})

    def test_resurrected_where_it_died_gives_one_alive_without_a_release(self):
        self.game.die()
        self.game.advance(20)
        self.game.revive()                          # a healer's resurrection: PLAYER_ALIVE, never a ghost
        self.game.fire("PLAYER_ALIVE")              # the client may say it twice
        self.game.advance(301)
        events = self.served(4)
        self.assertEqual([e["type"] for e in events], ["zone", "zone", "death", "alive"])
        self.assertEqual(events[3]["data"]["released"], False)

    def test_dying_in_an_instance_records_the_death_without_a_place(self):
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")
        self.game.die()
        self.game.advance(301)
        death = self.served(4)[3]
        self.assertEqual(death["data"], {"zone": "Der Flammenschlund", "subzone": "", "instance": True})


if __name__ == "__main__":
    unittest.main()
