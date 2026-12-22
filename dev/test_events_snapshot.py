"""Events also come through the snapshot: the addon keeps its last 2,000 events in the saved data, each with its
session and seq, and the helper journals every one it has not journaled yet, marked as coming from the snapshot.
A session played while the helper was not running reaches the journal at the next look at the saved file; a helper
started in the middle of a session gets what is in the log from there and the rest from the snapshot; none twice.

    /usr/bin/python3 dev/test_events_snapshot.py      (or -m unittest discover dev)

The tests look only at what the helper serves and at what it writes into its data folder.
"""
import os
import unittest

from test_stream_events import NO_PRICES, ORGRIMMAR, EventTest

KEPT = 2000         # the events the saved data keeps


class FromTheSnapshot(EventTest):
    def walk(self, game, subzones):
        """The character walks through subzones of Orgrimmar, one zone event each."""
        for name in subzones:
            game.go(**dict(ORGRIMMAR, subzone=name))
            game.advance(5)

    def zone_lines(self):
        """The journal's zone events: (session, seq, subzone, from)."""
        return [(r["session"], r["seq"], r["data"]["subzone"], r.get("from")) for r in self.journal()
                if r["type"] == "zone"]

    def test_a_session_played_with_the_helper_stopped_reaches_the_journal_from_the_snapshot_once(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.walk(self.game, ["Tal der Stärke", "Tal der Weisheit"])
        session = self.written("start")[-1][0]
        self.game.logout()
        self.game.start()                           # a game start empties the log: the session is only in the snapshot
        self.game.run(NO_PRICES)
        self.game.advance(40)
        helper = self.start_helper()
        played = lambda: [z for z in self.zone_lines() if z[0] == session]
        helper.wait_for(lambda: len(played()) == 3)
        self.assertEqual([(z[2], z[3]) for z in played()], [("Tal der Prüfungen", "snapshot"),
                                                            ("Tal der Stärke", "snapshot"),
                                                            ("Tal der Weisheit", "snapshot")])
        self.game.reload()                          # the snapshot again, the same events in it
        self.game.run(NO_PRICES)
        self.game.advance(40)
        helper.restart()
        helper.wait_for(lambda: len({z[0] for z in self.zone_lines()}) == 3)
        self.assertEqual(len(played()), 3)
        lines = [(z[0], z[1]) for z in self.zone_lines()]
        self.assertEqual(len(lines), len(set(lines)), lines)

    def test_a_helper_started_mid_session_reads_the_log_and_gets_the_rest_from_the_snapshot_none_twice(self):
        self.game.start()                           # an earlier game: its session is only in the saved file
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.walk(self.game, ["Gasse 1"])
        earlier = self.written("start")[-1][0]
        self.game.logout()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.walk(self.game, ["Tal der Stärke", "Tal der Weisheit", "Tal der Geister"])
        self.game.advance(301)                      # written into the log
        session = self.written("start")[-1][0]
        # one of them never reached the file the helper reads (as lines the client did not write out)
        self.scratch.drop_log_lines(lambda line: " zone " in line and "Tal der Weisheit" in line)
        helper = self.start_helper()
        of = lambda name: [(z[2], z[3]) for z in self.zone_lines() if z[0] == name]
        helper.wait_for(lambda: len(of(session)) == 3 and len(of(earlier)) == 2)
        self.assertEqual(of(earlier), [("Tal der Prüfungen", "snapshot"), ("Gasse 1", "snapshot")])
        self.assertEqual(of(session), [("Tal der Prüfungen", None), ("Tal der Stärke", None),
                                       ("Tal der Geister", None)])
        self.walk(self.game, ["Tal der Ehre"])
        self.game.reload()                          # the rest: the one missed, from the snapshot; the last one
        helper.wait_for(lambda: len(of(session)) == 5)  # in the log and the snapshot: whichever the helper read first
        self.assertEqual([z for z in of(session) if z[0] != "Tal der Ehre"],
                         [("Tal der Prüfungen", None), ("Tal der Stärke", None), ("Tal der Geister", None),
                          ("Tal der Weisheit", "snapshot")])
        self.game.run(NO_PRICES)
        self.game.advance(40)
        helper.restart()
        self.game.reload()
        self.game.advance(5)
        helper.wait_for(lambda: len({z[0] for z in self.zone_lines()}) == 4)
        self.assertEqual((len(of(earlier)), len(of(session))), (2, 5))
        lines = [(z[0], z[1]) for z in self.zone_lines()]
        self.assertEqual(len(lines), len(set(lines)), lines)

    def test_the_saved_data_keeps_the_newest_two_thousand_events(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        for n in range(1, KEPT + 51):               # with the login's zone event, 51 more than are kept
            self.game.go(**dict(ORGRIMMAR, subzone="Gasse %d" % n))
        session = self.written("start")[-1][0]
        self.game.logout()
        self.game.start()                           # the log is gone: what reaches the journal is what was kept
        self.game.run(NO_PRICES)
        helper = self.start_helper()
        played = lambda: [z for z in self.zone_lines() if z[0] == session]
        helper.wait_for(lambda: played(), timeout=30)
        self.assertEqual([z[2] for z in played()], ["Gasse %d" % n for n in range(51, KEPT + 51)])
        self.assertEqual({z[3] for z in played()}, {"snapshot"})

    def test_events_from_the_snapshot_are_served_like_the_same_events_from_the_log(self):
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.walk(self.game, ["Tal der Stärke"])
        self.game.go(zone="Der Flammenschlund", subzone="", instance="party")      # an event without a place
        self.game.advance(5)
        session = self.written("start")[-1][0]
        self.game.logout()
        log = self.scratch.log_lines()              # the session as the log has it
        self.game.start()
        self.game.run(NO_PRICES)
        helper = self.start_helper()
        of_session = lambda: self.events(helper, "?session=" + session)
        from_snapshot = helper.wait_for(lambda: len(of_session()) == 3 and of_session())
        helper.stop()
        for name in os.listdir(self.scratch.data):  # another helper that never saw the snapshot, only the log
            if name.startswith(("bagboard-journal-", "bagboard-stream")):
                os.remove(self.scratch.data_path(name))
        self.scratch.remove_saved()
        self.scratch.write_log(log)
        helper = self.start_helper()
        from_log = helper.wait_for(lambda: len(of_session()) == 3 and of_session())
        self.assertEqual({r.get("from") for r in self.journal() if r["session"] == session and r["type"] == "zone"},
                         {None})
        self.assertEqual(from_snapshot, from_log)
        self.assertEqual(from_log[2]["data"], {"zone": "Der Flammenschlund", "subzone": "", "instance": True})

    def test_the_board_data_leaves_the_kept_events_out(self):
        helper = self.start_helper()
        self.game.start()
        self.game.run(NO_PRICES)
        self.game.advance(40)
        self.walk(self.game, ["Tal der Stärke"])
        self.game.logout()
        helper.wait_for(lambda: len(self.zone_lines()) == 2)
        db = helper.wait_for(lambda: helper.get("/data")["db"])
        self.assertIn("Olpheer - Heathbloke", db["chars"])
        self.assertNotIn("events", db)


if __name__ == "__main__":
    unittest.main()
