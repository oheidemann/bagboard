"""The helper serves the addon's saved data as JSON (GET /data) with a state version (GET /mtime).

    /usr/bin/python3 dev/test_served_data.py
    BAGBOARD_TEST_SAVED=/path/to/a/copy/of/BagBoard.lua /usr/bin/python3 dev/test_served_data.py

Starts a helper on a scratch game folder and a scratch data folder (never the project's data/ or the real game
folder) and checks only what it serves. The served data must be what the page's own Lua parser makes of the same
file (needs node; that test is skipped without it). With BAGBOARD_TEST_SAVED the file is copied, never written.
"""
import json
import os
import shutil
import subprocess
import time
import unittest

from rig import ROOT, RigTest

PAGE = os.path.join(ROOT, "web", "board.html")

# A small saved file in the client's format, with the shapes the page has to tell apart: positional lists, empty
# tables, explicit [1] keys, mixed tables, item ID keys, escapes and umlauts.
SAMPLE = r'''
BagBoardDB = {
["chars"] = {
["Olpheer"] = {
["name"] = "Olpheer",
["realm"] = "",
["class"] = "Magier",
["classFile"] = "MAGE",
["faction"] = "Horde",
["level"] = 26,
["money"] = 123456,
["updated"] = 1797000000,
["bags"] = {
[2589] = 12,
[2592] = 3,
},
["bank"] = {
},
["equipped"] = {
},
["items"] = {
[2589] = {
["id"] = 2589,
["name"] = "Leinenstoff",
["link"] = "|cffffffff|Hitem:2589::::::::26:::::::::|h[Leinenstoff]|h|r",
["quality"] = 1,
["classID"] = 7,
["type"] = "Handwerkswaren",
["subType"] = "Stoff",
["stack"] = 20,
["sell"] = 13,
["reagent"] = true,
["bound"] = false,
["auction"] = 25.5,
},
[2592] = {
["id"] = 2592,
["name"] = "Wollstoff \"grob\" \\ mit\nZeile",
["quality"] = 1,
["sell"] = 33,
},
},
["skills"] = {
{
["name"] = "Schneiderei",
["rank"] = 75,
["max"] = 150,
}, -- [1]
{
["name"] = "Kochkunst",
["rank"] = 1,
["max"] = 75,
}, -- [2]
},
["questLog"] = {
},
["talents"] = {
["active"] = 1,
["points"] = {
0, -- [1]
11, -- [2]
3, -- [3]
},
["specs"] = {
[1] = {
["points"] = {
[1] = 0,
[2] = 11,
[3] = 3,
},
},
},
},
},
},
["prices"] = {
["Horde"] = {
["at"] = 1797000000,
["n"] = 2,
["p"] = {
[2589] = 30,
[2592] = 80,
},
["v"] = {
[2589] = 12.5,
},
},
},
["lastChar"] = "Olpheer",
["version"] = 1,
}
'''


def page_parser_result(path):
    """BagBoardDB as the page's own Lua parser (parseSavedVariables in web/board.html) reads the file."""
    with open(PAGE, encoding="utf-8") as f:
        page = f.read()
    start = page.index("function parseSavedVariables(")
    end = page.index("\nconst list = ", start)
    script = page[start:end] + """
const fs = require("fs");
process.stdout.write(JSON.stringify(parseSavedVariables(fs.readFileSync(process.argv[process.argv.length - 1], "utf8")).BagBoardDB));
"""
    out = subprocess.run(["node", "-e", script, "--", path], check=True, capture_output=True)
    return json.loads(out.stdout.decode("utf-8"))


class ServedData(RigTest):
    def setUp(self):
        super().setUp()
        source = os.environ.get("BAGBOARD_TEST_SAVED")
        if source:
            with open(source, encoding="utf-8", errors="replace") as f:
                self.text = f.read()
        else:
            self.text = SAMPLE
        self.scratch.write_saved_text(self.text)
        self.helper = self.start_helper()

    def write_saved(self, text):
        self.scratch.write_saved_text(text)

    @unittest.skipUnless(shutil.which("node"), "needs node to run the page's parser")
    def test_served_data_is_what_the_page_parser_reads(self):
        served = self.helper.get("/data")
        parsed = page_parser_result(self.scratch.saved())
        for kept in ("events", "flights"):  # what the addon keeps for the events only is not served to the board
            parsed.pop(kept, None)
        self.assertEqual(served["db"], parsed)

    def test_data_carries_the_version_the_poll_signal_names(self):
        version = self.helper.get("/mtime")["version"]
        self.assertTrue(version)
        self.assertEqual(self.helper.get("/data")["version"], version)

    def test_rewriting_the_same_data_keeps_the_version(self):
        version = self.helper.get("/mtime")["version"]
        self.write_saved(self.text)     # /reload without any change
        self.assertEqual(self.helper.get("/mtime")["version"], version)

    def test_changed_data_changes_the_version_and_is_served(self):
        version = self.helper.get("/mtime")["version"]
        end = self.text.rindex("}")
        self.write_saved(self.text[:end] + '["probe"] = "changed",\n' + self.text[end:])
        self.assertNotEqual(self.helper.get("/mtime")["version"], version)
        self.assertEqual(self.helper.get("/data")["db"]["probe"], "changed")

    def test_a_half_written_file_keeps_the_last_data(self):
        before = self.helper.get("/data")
        self.write_saved(self.text[:len(self.text) // 2])    # the game is writing it
        self.assertEqual(self.helper.get("/mtime")["version"], before["version"])
        self.assertEqual(self.helper.get("/data"), before)

    def test_without_a_saved_file_there_is_no_data(self):
        self.scratch.remove_saved()
        self.assertEqual(self.helper.get("/mtime")["version"], "")
        self.assertIsNone(self.helper.get("/data")["db"])

    def test_decision_changed_in_game_reaches_the_notes(self):
        at = int(time.time()) + 1000
        end = self.text.rindex("}")        # the end of BagBoardDB: a key there wins over one before it
        edited = self.text[:end] + ('["edits"] = {\n["Olpheer"] = {\n[2589] = {\n["d"] = "keep",\n["at"] = %d,\n},\n},\n},\n'
                                    % at) + self.text[end:]
        self.write_saved(edited)
        self.helper.get("/mtime")       # the poll takes in-game decisions over
        note = self.helper.get("/notes")["chars"].get("Olpheer", {}).get("2589", {})
        self.assertEqual(note.get("d"), "keep")
        self.assertNotEqual(note.get("a"), "auto")


if __name__ == "__main__":
    unittest.main()
