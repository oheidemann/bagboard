"""The character unit goes live: bags, gold, level, quests, skills and talents reach the board through the stream
(General.log) within about 30 seconds of a change, and the snapshot and the stream are merged unit by unit, the
newest observation winning.

    /usr/bin/python3 dev/test_stream_units.py

The tests look only at what the helper serves (GET /data, /notes), at what it writes into its data folder, and at
the log the mocked addon writes (the line between addon and helper).
"""
import json
import os
import re
import time
import unittest

from rig import RigTest, log_line, old_addon

KEY = "Olpheer - Heathbloke"
# Wollstoff: not in the mocked bags; Erste Hilfe (Olpheer 139) still gets green skill-ups from it.
WOLLSTOFF = 'ITEMS[2592] = {"Wollstoff", 1, 15, 0, "Handwerkswaren", "Stoff", 20, "", 33, 7, 5, 0, true}'
RECORD = re.compile(r"\[Lua\] BagBoard/1 (\S+) (\d+) ([a-z0-9_]+) (\d+)/(\d+) (.*)$")


def loot(game, item, count, bag=0, slot=5):
    game.run(WOLLSTOFF)
    game.run("BAGS[%d][%d] = {%d, %d}" % (bag, slot, item, count))
    game.fire("BAG_UPDATE_DELAYED")


def unloot(game, bag=0, slot=5):
    game.run("BAGS[%d][%d] = false" % (bag, slot))
    game.fire("BAG_UPDATE_DELAYED")


def records(lines, kind=None):
    """The addon's records in log lines: [(session, seq, type, part, total, payload text, line)]."""
    found = []
    for line in lines:
        m = RECORD.search(line)
        if m and (kind is None or m.group(3) == kind):
            found.append((m.group(1), int(m.group(2)), m.group(3), int(m.group(4)), int(m.group(5)), m.group(6), line))
    return found


def record_line(session, seq, kind, payload, when=None):
    """A whole record as one log line, made by hand."""
    text = "BagBoard/1 %s %d %s 1/1 %s" % (session, seq, kind, json.dumps(payload, ensure_ascii=False))
    return log_line(text, time.time() if when is None else when)


class UnitTest(RigTest):
    def setUp(self):
        super().setUp()
        self.game = self.new_game()

    def char(self, helper, key=KEY):
        return ((helper.get("/data").get("db") or {}).get("chars") or {}).get(key) or {}

    def bags(self, helper, key=KEY):
        return self.char(helper, key).get("bags") or {}

    def served(self, helper, item, count, key=KEY):
        """Waits until the served bags hold count of the item (None: none at all)."""
        return helper.wait_for(lambda: self.bags(helper, key).get(str(item)) == count or None)

    def settles(self, helper):
        """Gives the helper time to read the log and look at the saved file (it looks every half and every two
        seconds), and to have the page's poll."""
        time.sleep(2.5)
        helper.get("/mtime")

    def char_records(self):
        """The character unit's records in the log: {seq: payload}."""
        sent = {}
        for _, seq, _, part, total, text, _ in records(self.scratch.log_lines(), "char"):
            sent.setdefault(seq, {})[part] = text
        return {seq: json.loads("".join(parts[i] for i in sorted(parts))) for seq, parts in sent.items()}

    def journal(self):
        return self.scratch.read_data("bagboard-journal-%s.jsonl" % time.strftime("%Y-%m")) or []


class TheCharacterUnitIsLive(UnitTest):
    def test_a_looted_item_is_served_before_any_saved_file_is_written(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(15)
        loot(self.game, 2592, 5)
        self.game.advance(31)
        self.served(helper, 2592, 5)
        self.assertFalse(os.path.exists(self.scratch.saved()))
        char = self.char(helper)
        self.assertEqual((char["level"], char["money"], char["name"]), (26, 184523, "Olpheer"))
        self.assertIn("2592", char["items"])

    def test_a_later_scan_replaces_the_one_waiting_and_goes_out_within_30_seconds_of_the_first(self):
        self.game.start()
        self.game.advance(45)                               # the login scan is out
        before = len(self.char_records())
        loot(self.game, 2592, 5)
        self.game.advance(10)
        loot(self.game, 2592, 7)
        self.game.advance(10)
        self.assertEqual(len(self.char_records()), before)  # still waiting
        self.game.advance(11)                               # 30.5 seconds after the first of the two scans
        sent = self.char_records()
        self.assertEqual(len(sent), before + 1)
        self.assertEqual(sent[max(sent)]["bags"]["2592"], 7)

    def test_a_scan_that_changes_nothing_writes_nothing_and_the_next_change_is_served(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(45)                               # the login scan is out
        loot(self.game, 2592, 5)
        self.game.advance(31)
        self.served(helper, 2592, 5)
        sent, size = len(self.char_records()), os.path.getsize(self.scratch.log)
        for _ in range(5):                                  # the same bags, gold and talents, read again later
            self.game.fire("BAG_UPDATE_DELAYED")
            self.game.fire("QUEST_LOG_UPDATE")
            self.game.advance(40)
        self.assertEqual(len(self.char_records()), sent)
        self.assertEqual(os.path.getsize(self.scratch.log), size)  # no padding either
        unloot(self.game)
        self.game.advance(31)
        self.assertEqual(len(self.char_records()), sent + 1)
        self.served(helper, 2592, None)

    def test_a_unit_in_several_parts_arrives_whole(self):
        helper = self.start_helper()
        self.game.start()
        loot(self.game, 2592, 5)
        self.game.advance(40)
        parts = records(self.scratch.log_lines(), "char")
        self.assertGreater(parts[-1][4], 1)
        self.assertTrue(all(len(p[5].encode("utf-8")) <= 1600 for p in parts))
        self.served(helper, 2592, 5)
        items = self.char(helper)["items"]
        self.assertEqual((items["2592"]["name"], items["5469"]["name"]), ("Wollstoff", "Straußenfleisch"))

    def test_a_unit_with_a_missing_part_is_not_applied(self):
        self.game.start()
        loot(self.game, 2592, 5)
        self.game.advance(40)
        parts = records(self.scratch.log_lines(), "char")
        self.assertGreater(parts[-1][4], 2)
        lost = [p for p in parts if p[3] == 2][-1][6]     # the second part of the last record
        self.scratch.drop_log_lines(lambda line: line == lost)
        helper = self.start_helper()
        self.settles(helper)
        self.assertEqual(self.char(helper), {})
        self.assertEqual([r["type"] for r in self.journal() if r["type"] != "price"],
                         ["start", "zone"])         # with the login's prices and zone event
        # The next whole reading brings everything.
        loot(self.game, 4338, 3, bag=1, slot=7)
        self.game.advance(31)
        self.served(helper, 4338, 3)
        self.assertEqual(self.bags(helper)["2592"], 5)


class NothingGoesBackwards(UnitTest):
    def test_late_lines_older_than_the_snapshot_change_nothing(self):
        self.game.start()
        loot(self.game, 2592, 5)
        self.game.advance(40)                               # streamed: Wollstoff in the bags
        unloot(self.game)
        self.game.advance(1)
        self.game.reload()                                  # the snapshot: no Wollstoff
        lines = self.scratch.log_lines()
        late = records(lines, "char")
        first_seq = late[0][1]
        late = [r[6] for r in late if r[1] == first_seq]
        cut = lines.index(late[0])
        self.scratch.write_log(lines[:cut])                 # those lines are still in the client's buffer
        helper = self.start_helper()
        self.assertNotIn("2592", self.bags(helper))
        self.scratch.append_log(late)                       # and arrive after the snapshot
        self.settles(helper)
        self.assertNotIn("2592", self.bags(helper))
        journaled = [r for r in self.journal() if r["type"] == "char"]
        self.assertEqual([r["seq"] for r in journaled], [first_seq])

    def test_the_same_second_goes_by_session_and_seq_and_the_same_stamp_is_the_same_reading(self):
        self.game.start()
        self.game.advance(40)
        self.game.reload()
        self.scratch.empty_log()                            # the helper never saw this session's lines
        helper = self.start_helper()
        stamp = self.char(helper)["stamps"]["char"]
        at, session, seq = stamp["at"], stamp["session"], stamp["seq"]
        self.assertTrue(at and session and seq)

        def reading(session, seq, count):
            return record_line(session, seq, "char", {"c": KEY, "at": at, "bags": {"2592": count}, "level": 27})

        earlier_session = "%d-0001" % (int(session.split("-")[0]) - 60)
        self.scratch.append_log([reading(earlier_session, 999, 1),     # an earlier session, the same second
                                 reading(session, seq - 1, 2),          # the same session, before the snapshot
                                 reading(session, seq, 3)])             # the snapshot's own reading
        self.settles(helper)
        self.assertNotIn("2592", self.bags(helper))
        self.assertEqual(self.char(helper)["level"], 26)
        self.scratch.append_log([reading(session, seq + 1, 4)])       # after the snapshot, the same second
        self.served(helper, 2592, 4)
        self.assertEqual(self.char(helper)["level"], 27)


class CrashesAndClients(UnitTest):
    def test_after_a_crash_and_a_session_on_another_character_the_crashed_sessions_unit_stays(self):
        helper = self.start_helper()
        self.game.start()
        self.game.advance(40)
        self.game.reload()
        loot(self.game, 2592, 5)
        self.game.advance(40)
        self.served(helper, 2592, 5)
        self.game.crash()                                   # no snapshot
        other = self.new_game(name="Mortelle")              # the same account, another character
        other.start()                                       # a new game start empties the log
        other.advance(40)
        other.logout()                                      # its snapshot still has Olpheer from before the crash
        helper.wait_for(lambda: self.char(helper, "Mortelle - Heathbloke").get("level") == 26)
        self.settles(helper)
        self.assertEqual(self.bags(helper).get("2592"), 5)
        helper.restart()
        self.assertEqual(self.bags(helper).get("2592"), 5)
        # The next session of that character brings a newer snapshot, and the store has nothing newer.
        self.game.start()
        self.game.advance(3)                                # its scan, two seconds after login
        self.game.logout()
        helper.wait_for(lambda: "2592" not in self.bags(helper))
        latest = self.scratch.read_data("bagboard-stream.json")["latest"]
        self.assertEqual([k for k in latest if json.loads(k)[0] == "char"], [])   # its prices may stay newer

    def test_two_characters_on_two_clients_writing_at_once_stay_apart(self):
        helper = self.start_helper()
        second = self.new_game(account="SECOND", name="Mortelle")
        self.game.start()
        second.login()                                      # the second client does not empty the log
        loot(self.game, 2592, 5)
        loot(second, 4338, 3, bag=1, slot=7)
        for _ in range(8):                                  # both write, turn about
            self.game.advance(5)
            second.advance(5)
        self.served(helper, 2592, 5)
        self.served(helper, 4338, 3, key="Mortelle - Heathbloke")
        self.assertNotIn("4338", self.bags(helper))
        self.assertNotIn("2592", self.bags(helper, "Mortelle - Heathbloke"))
        sessions = {r[0] for r in records(self.scratch.log_lines(), "char")}
        self.assertEqual(len(sessions), 2)


class OlderAddon(UnitTest):
    def test_a_snapshot_without_stamps_counts_as_read_when_its_scan_was(self):
        source = old_addon(self.scratch, "v1.7.0")
        if not source:
            self.skipTest("needs git and the tag v1.7.0")
        helper = self.start_helper()
        self.game.start()
        self.game.advance(40)
        self.game.reload()
        self.game.advance(40)
        loot(self.game, 2592, 5)
        self.game.advance(31)
        self.served(helper, 2592, 5)
        self.game.crash()
        # The same character on an addon from before the stream: its saved file still has the stamps the newer
        # addon wrote, but its scan is newer than the stream's reading.
        old = self.new_game(addon_dir=source, now=self.game.now + 60)
        old.start()
        old.advance(15)
        old.reload()
        helper.wait_for(lambda: "2592" not in self.bags(helper))
        self.assertEqual(self.char(helper)["level"], 26)


class Recommendations(UnitTest):
    def test_a_recommendation_follows_a_change_that_came_only_through_the_stream(self):
        cache = self.scratch.read_data("recipe-cache.json")
        if not (cache.get("items") or {}).get("2592"):
            self.skipTest("needs the project's recipe list (data/recipe-cache.json)")
        helper = self.start_helper()
        self.game.start()
        self.game.advance(40)
        self.game.reload()
        self.settles(helper)
        self.assertNotIn("2592", helper.get("/notes")["chars"].get(KEY, {}))
        self.game.advance(40)
        loot(self.game, 2592, 5)
        self.game.advance(31)
        note = helper.wait_for(lambda: helper.get("/notes")["chars"].get(KEY, {}).get("2592"))
        self.assertEqual((note.get("d"), note.get("a")), ("keep", "auto"))
        self.assertIn("Erste Hilfe", helper.get("/reasons")[KEY]["2592"])
        self.assertNotIn("[2592] = 5,", self.scratch.saved_text())  # not in the snapshot


if __name__ == "__main__":
    unittest.main()
