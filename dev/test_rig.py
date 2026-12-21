"""The rig's mocked client: its clock, its timers and its log are what the stream tests build on.

    /usr/bin/python3 dev/test_rig.py
"""
import re
import time
import unittest

from rig import RigTest

LINE = re.compile(r"^(\d\d/\d\d \d\d:\d\d:\d\d\.\d{3})  \[N\]\[Lua\] (.*)$")


def stamp(when):
    return time.strftime("%m/%d %H:%M:%S", time.localtime(when)) + ".%03d" % round(when % 1 * 1000)


class MockedClient(RigTest):
    def setUp(self):
        super().setUp()
        self.start = 1797000000.25
        self.game = self.new_game(now=self.start)

    def texts(self):
        return [LINE.match(line).group(2) for line in self.scratch.log_lines()]

    def probe_texts(self):
        """The probe's lines, without the stream's records and padding."""
        return [text for text in self.texts() if text.startswith("BagBoard PROBE ")]

    def padded_after(self, pattern):
        """Whether the line matching pattern is followed by 25 lines of padding (the stream's records may come between)."""
        texts = self.texts()
        at = next(i for i, text in enumerate(texts) if re.search(pattern, text))
        rest = [text for text in texts[at + 1:] if not text.startswith("BagBoard/")]
        return rest[:25] == ["BBPAD" + "0" * 3995] * 25

    def test_log_lines_carry_the_game_clock_in_the_clients_format(self):
        self.game.start()
        self.game.advance(3.5)
        self.game.slash("probe nopad")
        lines = [line for line in self.scratch.log_lines() if "BagBoard PROBE" in line]
        self.assertEqual(len(lines), 3)
        self.assertEqual(LINE.match(lines[0]).group(1), stamp(self.start + 3.5))
        self.assertRegex(LINE.match(lines[0]).group(2), r"^BagBoard PROBE \d+-\d+ nopad t=1797000003$")
        self.assertIn("Größe", LINE.match(lines[1]).group(2))

    def test_a_timer_runs_when_the_clock_reaches_it(self):
        self.game.start()
        self.game.slash("probe")                          # the padded line follows after 10 seconds
        self.game.advance(9.9)
        self.assertEqual(len(self.probe_texts()), 3)
        self.game.advance(0.1)
        self.assertEqual(len(self.probe_texts()), 4)
        self.assertRegex(self.probe_texts()[3], r" padded t=1797000010$")
        self.assertTrue(self.padded_after(" padded t="))

    def test_logout_writes_in_its_handler_and_pending_timers_never_run(self):
        self.game.start()
        self.game.slash("probe")
        self.game.logout()
        texts = self.probe_texts()
        self.assertEqual(len(texts), 3 + 1)
        self.assertRegex(texts[3], r" logout t=")
        self.assertTrue(self.padded_after(" logout t="))
        self.game.login()
        self.game.advance(60)
        self.assertEqual(self.probe_texts(), texts)        # the padded line's timer never ran

    def test_a_game_start_empties_the_log_a_reload_does_not(self):
        self.game.start()
        self.game.slash("probe nopad")
        self.game.reload()                                # the probe's logout line comes on top
        self.assertEqual(len(self.probe_texts()), 3 + 1)
        self.game.crash()
        self.game.start()
        self.assertEqual(self.texts(), [])

    def test_a_crash_writes_no_saved_file(self):
        self.game.start()
        self.game.advance(15)
        self.game.crash()
        with self.assertRaises(FileNotFoundError):
            self.scratch.saved_text()
        self.game.login()
        self.game.advance(15)
        self.game.reload()
        self.assertIn('["Olpheer - Heathbloke"]', self.scratch.saved_text())

    def test_the_log_can_be_changed_between_steps(self):
        self.game.start()
        self.game.slash("probe nopad")
        self.scratch.append_log(["other addon"], when=self.start)
        self.scratch.append_log(["12/20 12:56:11.704  client line without Lua"])
        self.scratch.drop_log_lines(lambda line: "long800" in line)
        lines = self.scratch.log_lines()
        self.assertEqual([("nopad" in lines[0]), ("long2000" in lines[1])], [True, True])
        self.assertEqual(lines[2:], [stamp(self.start) + "  [N][Lua] other addon",
                                     "12/20 12:56:11.704  client line without Lua"])
        self.scratch.cut_log(-1)
        self.assertEqual(self.scratch.log_lines(), lines[:3])
        self.scratch.empty_log()
        self.assertEqual(self.scratch.log_lines(), [])

    def test_two_clients_write_into_one_log(self):
        other = self.new_game(account="SECOND", name="Mortelle", now=self.start)
        self.game.start()
        other.login()
        other.slash("probe nopad")
        self.game.slash("probe nopad")
        tokens = {re.search(r"PROBE (\S+)", text).group(1) for text in self.texts()}
        self.assertEqual(len(tokens), 2)
        other.reload()
        self.assertIn('["Mortelle - Heathbloke"]', self.scratch.saved_text("SECOND"))


if __name__ == "__main__":
    unittest.main()
