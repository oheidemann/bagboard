"""Thinning the journal: once a month is over, the helper rewrites that month's journal file keeping every event,
edit, session start and end and price record, and of the readings (the character and bank units) the last of each
unit in every 10 minutes of a session (slots of 600 seconds of epoch time, by the reading's at), so also the last of
the session. The current month is never thinned. The rewrite is atomic, a failed one leaves the old file, and a
thinned month is not changed again. /events answers the same before and after.

    /usr/bin/python3 dev/test_events_thinning.py      (or -m unittest discover dev)

The game is not driven: each test writes a journal into the scratch data folder, starts a helper on it and looks at
the file afterwards and at what /events serves.
"""
import json
import os
import shutil
import stat
import time
import unittest

from rig import RigTest

OLPHEER = "Olpheer - Heathbloke"
MOERTEL = "Mörtelle \"die Erste\" - Heathbloke"     # quotes and an umlaut in the line's header


def month_name(months_ago):
    """The journal file of the month that many months before the current one (local time, as the helper names it)."""
    year, month = time.localtime()[:2]
    month -= months_ago
    while month < 1:
        month, year = month + 12, year - 1
    return "bagboard-journal-%04d-%02d.jsonl" % (year, month)


def month_start(months_ago):
    """An epoch time on a 10-minute boundary on the tenth of that month, 20:00 local time."""
    name = month_name(months_ago)
    year, month = int(name[17:21]), int(name[22:24])
    return int(time.mktime((year, month, 10, 20, 0, 0, 0, 0, -1))) // 600 * 600


def line(t0, session, seq, kind, char, offset, data, **extra):
    """A journal line as the helper writes it (ensure_ascii off), read a second after the record's at."""
    at = t0 + offset
    entry = {"read": at + 1.25, "session": session, "seq": seq, "type": kind, "char": char, "at": at, "data": data}
    entry.update(extra)
    return json.dumps(entry, ensure_ascii=False)


def sample_journal(t0):
    """Two sessions of a month: Olpheer's, ended, with a reading of the char unit every minute for 45 minutes and
    three of the bank, and Mörtelle's, crashed (no end), with a char reading every 30 seconds for 25 minutes; among
    them events (one with a field of its own, as one taken from the snapshot), an edit and prices.
    Returns (lines, the lines thinning keeps)."""
    a, b = "%d-1a2b" % t0, "%d-3c4d" % (t0 + 2990)
    lines, kept = [], []
    seq = [0]

    def add(session, kind, char, offset, data, keep, **extra):
        seq[0] += 1
        text = line(t0, session, seq[0], kind, char, offset, dict(data, c=char, at=t0 + offset, prev=seq[0] - 1),
                    **extra)
        lines.append(text)
        if keep:
            kept.append(text)

    add(a, "start", OLPHEER, 0, {"v": "0.14.0"}, True)
    add(a, "zone", OLPHEER, 1, {"zone": "Orgrimmar", "subzone": "Tal der Stärke", "map": 1454, "x": 48.1, "y": 72.6},
        True)
    for minute in range(45):
        # kept: the last of each 10 minutes (minute 9, 19, 29, 39) and the session's last (minute 44)
        add(a, "char", OLPHEER, 60 * minute + 5, {"level": 26, "money": 1000 + minute, "bags": {"2589": 5 + minute}},
            minute in (9, 19, 29, 39, 44))
        if minute == 4:
            add(a, "bank", OLPHEER, 300, {"bank": {"2592": 3}, "bankUpdated": t0 + 300}, False)
            add(a, "bank", OLPHEER, 320, {"bank": {"2592": 4}, "bankUpdated": t0 + 320}, True)
            add(a, "price", OLPHEER, 321, {"h": "Horde", "p": {"2589": 25}, "v": {"2589": 13}}, True)
        if minute == 12:
            add(a, "loot", OLPHEER, 725, {"source": {"npc": 3100, "name": "Eber"}, "slots": [[769, 2]]}, True)
            add(a, "edit", OLPHEER, 726, {"id": 769, "d": "toss"}, True)
        if minute == 33:
            add(a, "bank", OLPHEER, 2000, {"bank": {"2592": 9}, "bankUpdated": t0 + 2000}, True)
            add(a, "zone", OLPHEER, 2001, {"zone": "Durotar", "subzone": "", "map": 1411, "x": 52.0, "y": 41.3}, True)
    add(a, "end", OLPHEER, 2705, {"sent": seq[0], "last": seq[0]}, True)
    seq[0] = 0
    add(b, "start", MOERTEL, 2990, {"v": "0.14.0"}, True)
    for half in range(50):
        # 3000 + 30 * half: kept 3570, 4170 (the last of their 10 minutes) and 4470 (the session's last)
        add(b, "char", MOERTEL, 3000 + 30 * half, {"level": 12, "money": half}, half in (19, 39, 49))
        if half == 20:
            add(b, "zone", MOERTEL, 3601, {"zone": "Brachland", "subzone": "Crossroads"}, True, origin="snapshot")
            add(b, "price", MOERTEL, 3602, {"h": "Horde", "p": {"769": 4}}, True)
    return lines, kept


class ThinningTest(RigTest):
    def write_journal(self, name, lines):
        path = self.scratch.data_path(name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(text + "\n" for text in lines))
        return path

    def journal_text(self, name):
        with open(self.scratch.data_path(name), encoding="utf-8") as f:
            return f.read()

    def served(self, helper):
        """What /events gives, unfiltered and with each filter."""
        return {query: helper.get("/events" + query)["events"]
                for query in ("", "?type=zone,loot", "?char=" + OLPHEER.replace(" ", "%20"), "?limit=2")}


class Thinning(ThinningTest):
    def test_a_past_month_keeps_every_event_edit_start_end_and_price_and_of_the_readings_the_last_per_ten_minutes(self):
        lines, kept = sample_journal(month_start(1))
        current, past = month_name(0), month_name(1)
        self.write_journal(current, lines)          # the current month: served, not thinned
        helper = self.start_helper()
        before = self.served(helper)
        self.assertEqual(len(before[""]), 4)
        helper.stop()
        os.rename(self.scratch.data_path(current), self.scratch.data_path(past))     # the month is over
        helper.start()
        self.assertEqual(self.journal_text(past), "".join(text + "\n" for text in kept))
        self.assertEqual(self.served(helper), before)

    def test_the_current_months_journal_is_untouched_while_a_past_month_is_thinned(self):
        lines, kept = sample_journal(month_start(0))
        current = self.write_journal(month_name(0), lines)
        os.utime(current, (time.time() - 50, time.time() - 50))
        was = os.stat(current)
        past_lines, past_kept = sample_journal(month_start(2))
        self.write_journal(month_name(2), past_lines)
        self.start_helper()
        self.assertEqual(self.journal_text(month_name(2)), "".join(text + "\n" for text in past_kept))
        self.assertEqual(self.journal_text(month_name(0)), "".join(text + "\n" for text in lines))
        now = os.stat(current)
        self.assertEqual((now.st_ino, now.st_mtime_ns), (was.st_ino, was.st_mtime_ns))


class Again(ThinningTest):
    def test_a_second_run_changes_nothing_and_a_thinned_file_thinned_again_stays_as_it_is(self):
        lines, kept = sample_journal(month_start(1))
        path = self.write_journal(month_name(1), lines)
        helper = self.start_helper()
        thinned, served = self.journal_text(month_name(1)), self.served(helper)
        was = os.stat(path)
        helper.restart()
        now = os.stat(path)
        self.assertEqual((now.st_ino, now.st_mtime_ns), (was.st_ino, was.st_mtime_ns))
        self.assertEqual(self.journal_text(month_name(1)), thinned)
        # the same thinned lines as another month's file, new to the helper: nothing more goes
        other = self.write_journal(month_name(3), thinned.splitlines())
        os.utime(other, (time.time() - 50, time.time() - 50))
        was = os.stat(other)
        helper.restart()
        now = os.stat(other)
        self.assertEqual((now.st_ino, now.st_mtime_ns), (was.st_ino, was.st_mtime_ns))
        self.assertEqual(self.journal_text(month_name(3)), thinned)
        twice = sorted(json.dumps(e, sort_keys=True) for e in served[""] * 2)
        self.assertEqual(sorted(json.dumps(e, sort_keys=True) for e in self.served(helper)[""]), twice)

    def test_a_failed_rewrite_leaves_the_old_file_and_is_tried_again_at_the_next_start(self):
        lines, kept = sample_journal(month_start(1))
        path = self.write_journal(month_name(1), lines)
        os.chmod(self.scratch.data, stat.S_IRUSR | stat.S_IXUSR)       # nothing can be written next to it
        self.addCleanup(os.chmod, self.scratch.data, stat.S_IRWXU)
        helper = self.start_helper()
        self.assertEqual(self.journal_text(month_name(1)), "".join(text + "\n" for text in lines))
        self.assertIn("Could not thin the journal " + month_name(1), helper.log_text())
        self.assertEqual(len(self.served(helper)[""]), 4)
        self.assertEqual(sorted(os.listdir(self.scratch.data)), sorted(["recipe-cache.json", month_name(1)]))
        os.chmod(self.scratch.data, stat.S_IRWXU)
        helper.restart()
        self.assertEqual(self.journal_text(month_name(1)), "".join(text + "\n" for text in kept))


if __name__ == "__main__":
    unittest.main()
