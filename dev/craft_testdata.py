"""Made-up game data for the Craft view: a chain of recipes across three characters.

    python3 dev/craft_testdata.py /tmp/bb-craft

writes a scratch game folder and data folder under the given folder, installs the addon there and prints the command
that runs a helper on them (port 8798). The project's own data/ is never written: the helper is started with
BAGBOARD_DATA pointing at the scratch data folder. The recipe list is copied from data/recipe-cache.json if it is
there, otherwise the helper downloads it.

The chain, one go of Bronzene Schultern mit Versilberung (Schmiedekunst):
  Erzhilde   has no professions, holds copper, tin and silver ore (some of it in the bank) and mails it on.
  Schmelzer  Bergbau 150: smelts copper and tin into bars, those into Bronzebarren, and silver ore into Silberbarren;
             holds the Grober Stein; mails the bars and the stone on.
  Hammerfaust Schmiedekunst 140: makes Grober Schleifstein from the stone, then the shoulders, and sells them.
Copper ore is one short, so one piece is bought. Prices are made up so that making beats buying at every step.
"""
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8798

NAMES = {2770: "Kupfererz", 2771: "Zinnerz", 2775: "Silbererz", 2836: "Grober Stein", 2840: "Kupferbarren",
         3576: "Zinnbarren", 2841: "Bronzebarren", 2842: "Silberbarren", 3478: "Grober Schleifstein",
         3481: "Bronzene Schultern mit Versilberung", 2589: "Leinenstoff", 2318: "Leichtes Leder"}
# Auction prices in copper; making is cheaper than buying at every step.
AUCTION = {2770: 1000, 2771: 1200, 2775: 5000, 2836: 1500, 2840: 3000, 3576: 4000, 2841: 10000, 2842: 12000,
           3478: 6000, 3481: 250000, 2589: 300, 2318: 400}
VENDOR = {}


def item(item_id, sell=10):
    return {"id": item_id, "name": NAMES[item_id], "quality": 1, "classID": 7, "type": "Handwerkswaren",
            "subType": "Metall & Stein", "stack": 20, "sell": sell, "bind": 0, "reagent": True, "auction": AUCTION.get(item_id), "auctionAge": 0}


def addon_stamp():
    """The build stamp and version of this project's addon, so that the page does not call the data old."""
    sys.path.insert(0, os.path.join(ROOT, "server"))
    import bagboard_server
    return bagboard_server.addon_build(), bagboard_server.addon_version()


def char(name, level, cls, cls_file, skills, bags, bank, recipes=None):
    now = int(time.time())
    build, version = addon_stamp()
    return {"name": name, "realm": "", "faction": "Horde", "race": "Orc", "class": cls, "classFile": cls_file,
            "level": level, "skills": [{"name": n, "rank": r, "max": 225} for n, r in skills], "bags": bags, "bank": bank,
            "bankUpdated": now - 3600, "items": {i: item(i) for i in {**bags, **bank}}, "equipped": {}, "updated": now,
            "money": 123456, "slots": 80, "free": 40, "auctionator": True, "recipes": recipes or {},
            "addonBuild": build, "addonVersion": version}


def lua(value, indent=""):
    if isinstance(value, dict):
        inner = indent + "\t"
        parts = []
        for k, v in value.items():
            key = "[%d]" % k if isinstance(k, int) else '["%s"]' % k
            parts.append("%s%s = %s,\n" % (inner, key, lua(v, inner)))
        return "{\n" + "".join(parts) + indent + "}"
    if isinstance(value, list):
        return lua({i + 1: v for i, v in enumerate(value)}, indent)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return repr(value)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = os.path.abspath(sys.argv[1])
    game, data = os.path.join(out, "game"), os.path.join(out, "data")
    saved = os.path.join(game, "WTF", "Account", "TEST", "SavedVariables")
    os.makedirs(saved, exist_ok=True)
    os.makedirs(os.path.join(game, "Interface", "AddOns"), exist_ok=True)
    os.makedirs(data, exist_ok=True)
    cache = os.path.join(ROOT, "data", "recipe-cache.json")
    if os.path.exists(cache):
        shutil.copy2(cache, os.path.join(data, "recipe-cache.json"))
    chars = {
        "Erzhilde": char("Erzhilde", 30, "Krieger", "WARRIOR", [], {2770: 3, 2771: 2, 2589: 12}, {2771: 2, 2775: 2}),
        "Schmelzer": char("Schmelzer", 28, "Schamane", "SHAMAN", [("Bergbau", 150)], {2836: 4, 2318: 5}, {},
                          {"Bergbau": {"rank": 150, "max": 225, "updated": int(time.time()),
                                       "list": [{"id": s, "learned": True} for s in (2657, 3304, 2659, 2658)]}}),
        "Hammerfaust": char("Hammerfaust", 32, "Paladin", "PALADIN", [("Schmiedekunst", 140)], {2589: 4}, {},
                            {"Schmiedekunst": {"rank": 140, "max": 225, "updated": int(time.time()),
                                               "list": [{"id": s, "learned": True} for s in (3326, 3330)]}}),
    }
    db = {"version": 1, "lastChar": "Hammerfaust", "chars": chars,
          "prices": {"Horde": {"at": int(time.time()) - 600, "n": len(AUCTION), "p": AUCTION,
                               "age": {i: 0 for i in AUCTION}, "v": VENDOR}}}
    with open(os.path.join(saved, "BagBoard.lua"), "w", encoding="utf-8") as f:
        f.write("\nBagBoardDB = " + lua(db) + "\n")
    env = dict(os.environ, BAGBOARD_WOW_DIR=game, BAGBOARD_DATA=data, BAGBOARD_PORT=str(PORT), BAGBOARD_UPDATE_EVERY="999999")
    subprocess.run([sys.executable, os.path.join(ROOT, "server", "bagboard_server.py"), "--install"], env=env, check=True,
                   stdout=subprocess.DEVNULL)
    print("Test data in " + out)
    print("Run the helper on it:")
    print("  BAGBOARD_WOW_DIR=%s BAGBOARD_DATA=%s BAGBOARD_PORT=%d BAGBOARD_UPDATE_EVERY=999999 python3 %s --no-browser"
          % (game, data, PORT, os.path.join(ROOT, "server", "bagboard_server.py")))
    print("then open http://localhost:%d/?char=Hammerfaust and click Craft." % PORT)


if __name__ == "__main__":
    main()
