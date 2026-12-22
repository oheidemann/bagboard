#!/usr/bin/env python3
"""BagBoard helper: serves the BagBoard page and the addon's saved file on this computer only.

Start it with "Start BagBoard.command" (double-click), which runs starter.py: that updates an installed copy
to the newest release and then runs this file. In a development copy:  python3 server/bagboard_server.py
Then open http://localhost:8787
Your decisions and remarks are stored in data/bagboard-notes.json in the project folder.

The helper also installs the addon: from the page, or with --install. --uninstall removes it again
(add --purge to remove the game's saved scan data too).

The game folder is /Applications/World of Warcraft/_forever_ unless the page's Settings (stored in
data/bagboard-config.json) or BAGBOARD_WOW_DIR say otherwise. BAGBOARD_WOW_DIR wins.
"""
import csv
import glob
import hashlib
import io
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("BAGBOARD_PORT") or 8787)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))                 # the project folder
STARTER = os.path.join(ROOT, "starter.py")
UPDATE_EVERY = int(os.environ.get("BAGBOARD_UPDATE_EVERY") or 6 * 3600)            # seconds between looks for a newer release
UPDATED_FROM = os.environ.get("BAGBOARD_UPDATED_FROM") or ""                       # set by the starter after an update
STARTED = int(time.time())
GAME_DEFAULT = "/Applications/World of Warcraft/_forever_"
SOURCE = os.path.join(ROOT, "addon", "BagBoard")                                   # the addon's files in this project
PAGE = os.path.join(ROOT, "web", "board.html")
DATA = os.environ.get("BAGBOARD_DATA") or os.path.join(ROOT, "data")     # another folder for tests, so that they never touch the notes
NOTES = os.path.join(DATA, "bagboard-notes.json")
CONFIG = os.path.join(DATA, "bagboard-config.json")    # locations and priorities chosen on the page
# Set by apply_config():
GAME = ""           # the game folder
ADDON_DIR = ""      # the installed addon
NOTES_LUA = ""      # read by the addon at login and /reload
SAVED_FILE = ""     # the addon's data file if one was chosen, otherwise it is looked up in the game folder
TSM_HOUSE = ""      # the TradeSkillMaster auction house whose prices are fetched, "" for none
TWINKS = {}         # per profession (skill line ID) the characters its materials go to, first one first
PROF_ORDER = []     # professions (skill line IDs), the one that wins an item first
MAX_NOTES_BYTES = 2_000_000
NOTES_LOCK = threading.Lock()       # one notes change at a time
AMOUNT_DECISIONS = ("keep", "twink", "craft")    # the decisions that can have an amount ("k") and a rest ("s")
NOTE_FIELDS = ("d", "r", "t", "a", "n", "k", "s", "c", "f")  # decision, the player's remark, twink to send to, automatic, the rules' note,
# how many to keep or send (empty: all), what to do with the rest ("auction" or "toss"), for "craft" the recipe
# (spell ID) it is made into, and the food plan for the in-game tooltip (food_lines(), JSON text)
# "a" is "auto" on a decision the page set by its rules (it may replace or remove that one again) and "off" on an
# item whose recommendation the player cleared (no rule sets one again). Anything else was decided by the player.
DECISIONS = ("keep", "forever", "auction", "toss", "twink", "craft")
# Per character, the time of the newest in-game decision taken over; under "stream", per session, the seq of the newest
# edit record taken over (ingame_state()).
INGAME = os.path.join(DATA, "bagboard-ingame.json")
INGAME_LOCK = threading.Lock()
INGAME_SEEN = None                  # the version of the game data that was last looked through

# Recipe list: every profession recipe of the game, with its materials and skill numbers. It comes from the
# game client's own tables, which wago.tools offers to tools as CSV downloads (see https://wago.tools/llms.txt).
WAGO = "https://wago.tools"
WAGO_PRODUCT = "wowf"               # WoW: Forever
RECIPE_LOCALE = "deDE"              # language of the recipe and profession names, same as the game client here
RECIPE_ENGLISH = "enUS"             # the English names are kept as well ("en", "skillsEn")
RECIPE_CACHE = os.path.join(DATA, "recipe-cache.json")
RECIPE_CHECK = 7 * 86400            # ask once a week whether there is a newer game build
RECIPE_FORMAT = 10                  # raise this when the cache file's layout changes, to build it again
RECIPE_RETRY = 3600                 # after a failed download
USER_AGENT = "BagBoard-helper"
# Abgefangene Kisten (waylaid crates): the tier is only in the name; the payout per tier is on the page.
CRATE_TIERS = (("lehrling", 1), ("gesell", 2), ("experte", 3), ("fachmann", 4),
               ("apprentice", 1), ("journeyman", 2), ("expert", 3), ("artisan", 4))
# Packages whose name in the crate's text differs from the item's name (build 1.60.1.71139).
CRATE_ALIASES = {"bergsilbersalbei": 13465, "handvoll kupferbolzen": 4359}
PACKAGE_LINE = re.compile(r"- \$M(\d+) ([^\n|]+)")
# Handwerksverfügungen (craftsman's writs): an item that starts a quest asking for the crafted item in its name, paid in
# reputation with the same faction as the crates. The amount asked for is only in the quest text (on the game's servers):
# 1 except where listed here, as read in game. Writs whose item has another name in the tables (build 1.60.1.71309):
WRIT_PREFIXES = ("Handwerksverfügung: ", "Craftsman's Writ: ")
WRIT_COUNTS = {264037: 200}                 # Gefertigtes robustes Geschoss
WRIT_ALIASES = {264071: 7928, 264084: 10501, 264086: 4852, 264096: 8210, 264137: 18645}
# Market prices from TradeSkillMaster's public data (https://tradeskillmaster.com/public-data): one CSV per auction
# house, free for tools like this with the credit "Pricing data from TradeSkillMaster" wherever the prices are shown,
# at most one download per update of the file (every few hours). Off until a house is chosen in Settings.
TSM_BASE = "https://public-data.tradeskillmaster.com/forever/"
TSM_HOUSES = ("eu/normal-horde", "eu/normal-alliance", "eu/pvp-horde", "eu/pvp-alliance",
              "us/normal-horde", "us/normal-alliance", "us/pvp-horde", "us/pvp-alliance")   # the files there, Dec 2026
TSM_FILE = os.path.join(DATA, "tsm-prices.json")
TSM_CHECK = 3600                    # ask every hour whether the file changed (a conditional request, no download)
ALLOWED_HOSTS = {"localhost:%d" % PORT, "127.0.0.1:%d" % PORT}


def app_version():
    try:
        with open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def watch_for_updates():
    """While BagBoard keeps running: looks for a newer release now and then and, if there is one, starts over
    through the starter, which installs it. The page reloads itself when it sees the new version."""
    sys.path.insert(0, ROOT)
    try:
        import starter
    except ImportError:
        return
    if starter.is_dev():
        return
    while True:
        time.sleep(UPDATE_EVERY)
        try:
            if not starter.is_newer(starter.newest()["version"], app_version()):
                continue
        except Exception:       # no connection: look again later
            continue
        print("A newer BagBoard is available. Starting over to install it.")
        args = [a for a in sys.argv[1:] if a != "--no-browser"] + ["--no-browser"]      # the page is open already
        os.execv(sys.executable, [sys.executable, STARTER] + args)


def load_config():
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            config = json.load(f)
        return config if isinstance(config, dict) else {}
    except (OSError, ValueError):
        return {}


def apply_config():
    global GAME, ADDON_DIR, NOTES_LUA, SAVED_FILE, TWINKS, PROF_ORDER, TSM_HOUSE
    config = load_config()
    GAME = os.environ.get("BAGBOARD_WOW_DIR") or str(config.get("gameDir") or "") or GAME_DEFAULT
    ADDON_DIR = os.path.join(GAME, "Interface", "AddOns", "BagBoard")
    NOTES_LUA = os.path.join(ADDON_DIR, "Notes.lua")
    SAVED_FILE = str(config.get("savedFile") or "")
    try:
        TWINKS = clean_twinks(config.get("twinks") or {})
    except ValueError:
        TWINKS = {}
    try:
        PROF_ORDER = clean_prof_order(config.get("profOrder") or [])
    except ValueError:
        PROF_ORDER = []
    TSM_HOUSE = config.get("tsmHouse") if config.get("tsmHouse") in TSM_HOUSES else ""


NUMBER_KEY = re.compile(r"-?\d+")


def number_key(key):
    """A table key as parse_saved() gives it: text of digits (JSON's keys) as an int, any other key as it is."""
    return int(key) if isinstance(key, str) and NUMBER_KEY.fullmatch(key) else key


def is_number(value):
    """A number, not a bool (which Python counts as an int)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def finite_number(value):
    """The value if it is a finite number (not a bool, not inf or nan), else None."""
    return value if is_number(value) and math.isfinite(value) else None


def write_json(path, data, **options):
    """Writes JSON next to path first and then puts it in place, so that a reader never sees half a file."""
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **options)
    os.replace(temp, path)


def settings_state():
    return {"gameDir": GAME, "gameDirFromEnv": bool(os.environ.get("BAGBOARD_WOW_DIR")), "savedFile": SAVED_FILE,
            "reading": saved_file() or "", "addonDir": ADDON_DIR, "addon": addon_state(), "twinks": TWINKS,
            "profOrder": PROF_ORDER, "tsmHouse": TSM_HOUSE, "tsmHouses": TSM_HOUSES}


def clean_prof_order(value):
    """The professions in the order of their priority: [skill line ID, ...]. Raises ValueError otherwise."""
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("The profession order must be a list.")
    order = []
    for skill in value:
        if not (isinstance(skill, str) and skill.isdigit() and len(skill) <= 6):
            raise ValueError("The profession order must hold skill line IDs.")
        if skill not in order:
            order.append(skill)
    return order


def clean_twinks(value):
    """The twinks per profession: {skill line ID: [character, ...]}, first one first. Raises ValueError otherwise."""
    if not isinstance(value, dict) or len(value) > 200:
        raise ValueError("Twinks must be an object.")
    out = {}
    for skill, chars in value.items():
        if not (skill.isdigit() and len(skill) <= 6 and isinstance(chars, list) and len(chars) <= 100):
            raise ValueError("Twinks must be lists of characters per profession.")
        order = []
        for char in chars:
            if not isinstance(char, str) or not char or len(char) > 100:
                raise ValueError("A twink must be a character's name.")
            if char not in order:
                order.append(char)
        if order:
            out[skill] = order
    return out


def clean_path(value):
    """A full path without a trailing slash, or "" for "not set". Raises ValueError otherwise."""
    if not isinstance(value, str):
        raise ValueError("A location must be text.")
    value = os.path.expanduser(value.strip())
    if value and not os.path.isabs(value):
        raise ValueError("Give the full path, starting with / or ~.")
    return os.path.normpath(value) if value else ""


def save_settings(new):
    """Stores what was chosen on the page (locations, twinks) and switches to it. Only the settings that are
    named change. Raises ValueError on bad input."""
    if not isinstance(new, dict):
        raise ValueError("Settings must be an object.")
    config = load_config()
    if "savedFile" in new:
        saved = clean_path(new["savedFile"])
        if saved and os.path.basename(saved) != "BagBoard.lua":
            raise ValueError("The data file must be named BagBoard.lua.")    # the helper hands this file to the page
        config["savedFile"] = saved
    if "gameDir" in new and not os.environ.get("BAGBOARD_WOW_DIR"):
        game = clean_path(new["gameDir"])
        config["gameDir"] = "" if game == GAME_DEFAULT else game
    if "twinks" in new:
        config["twinks"] = clean_twinks(new["twinks"])
    if "profOrder" in new:
        config["profOrder"] = clean_prof_order(new["profOrder"])
    if "tsmHouse" in new:
        if new["tsmHouse"] not in TSM_HOUSES + ("",):
            raise ValueError("Unknown auction house.")
        config["tsmHouse"] = new["tsmHouse"]
    os.makedirs(DATA, exist_ok=True)
    write_json(CONFIG, config, indent=1)
    apply_config()
    if "tsmHouse" in new and MARKET:
        MARKET.wake.set()           # fetch the chosen house now
    if "savedFile" in new or "gameDir" in new:
        with NOTES_LOCK:
            write_lua(load_notes())     # the addon in the chosen game folder, if it is installed there


def saved_file():
    """The chosen data file, or the newest BagBoard.lua of any account. None when there is none."""
    if SAVED_FILE:
        return SAVED_FILE if os.path.isfile(SAVED_FILE) else None
    found = glob.glob(os.path.join(GAME, "WTF", "Account", "*", "SavedVariables", "BagBoard.lua"))
    return max(found, key=os.path.getmtime) if found else None


GENERATED = ("Notes.lua", "Build.lua")


def addon_build(files=None):
    """A short fingerprint of this project's addon files. It is written into Build.lua at install time, the
    addon stores it with every scan, and the page compares the two."""
    files = addon_files(SOURCE) if files is None else files
    digest = hashlib.sha1()
    for name in sorted(files):
        digest.update(name.encode("utf-8") + b"\0" + files[name] + b"\0")
    return digest.hexdigest()[:10] if files else ""


def addon_version():
    """The readable version from the addon's manifest."""
    for line in addon_files(SOURCE).get("BagBoard.toc", b"").decode("utf-8", "replace").splitlines():
        if line.lower().startswith("## version:"):
            return line.split(":", 1)[1].strip()
    return ""


def addon_files(folder):
    """Name -> content of the addon's own files in a folder. Notes.lua and Build.lua are generated at
    install time, so they do not count."""
    files = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return files
    for name in names:
        path = os.path.join(folder, name)
        if name.startswith(".") or name in GENERATED or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                files[name] = f.read()
        except OSError:
            pass
    return files


def addon_state():
    """"installed", "outdated" (the game's copy differs from this project's addon), "missing",
    or "nogame" when the game's AddOns folder is not there."""
    if os.path.isfile(os.path.join(ADDON_DIR, "BagBoard.toc")):
        ours = addon_files(SOURCE)
        # Without our own manifest there is nothing sound to compare with, and nothing to install.
        if "BagBoard.toc" not in ours:
            return "installed"
        stamp = os.path.join(ADDON_DIR, "Build.lua")        # listed in the manifest, so it must be there
        return "installed" if ours == addon_files(ADDON_DIR) and os.path.isfile(stamp) else "outdated"
    return "missing" if os.path.isdir(os.path.dirname(ADDON_DIR)) else "nogame"


ADDON_LOCK = threading.Lock()
ADDON_UPDATED = None        # the last automatic update: {"at", "ok", "restart", "error"}
ADDON_RETRY = 60            # seconds before a failed update is tried again


def update_addon():
    """Brings an installed addon up to date with this project. A first install is never done here: the page
    asks for that. Returns the record of the last update, or None."""
    global ADDON_UPDATED
    with ADDON_LOCK:
        last = ADDON_UPDATED
        if last and not last["ok"] and time.time() - last["at"] < ADDON_RETRY:
            return last
        if addon_state() != "outdated":
            return last
        ours, theirs = addon_files(SOURCE), addon_files(ADDON_DIR)
        # The game reads the manifest and the list of files only when it starts.
        restart = (ours.get("BagBoard.toc") != theirs.get("BagBoard.toc") or set(ours) != set(theirs)
                   or not os.path.isfile(os.path.join(ADDON_DIR, "Build.lua")))
        ok, message = install_addon()
        ADDON_UPDATED = {"at": int(time.time()), "ok": ok, "restart": restart, "error": "" if ok else message}
        return ADDON_UPDATED


def install_addon():
    """Clean install: the addon folder only ever holds what comes from this project, plus Notes.lua.

    Returns (ok, message)."""
    addons = os.path.dirname(ADDON_DIR)
    if not os.path.isdir(addons):
        return False, "No AddOns folder at: " + addons
    try:
        # Rescue notes from an old install that kept them inside the addon folder.
        old_notes = os.path.join(ADDON_DIR, "bagboard-notes.json")
        if os.path.isfile(old_notes) and not os.path.exists(NOTES):
            os.makedirs(DATA, exist_ok=True)
            shutil.copy2(old_notes, NOTES)
        # Build the new folder beside the old one and swap, so that a failed copy leaves the old install.
        fresh = ADDON_DIR + ".new"
        shutil.rmtree(fresh, ignore_errors=True)
        os.makedirs(fresh)
        for name in sorted(os.listdir(SOURCE)):
            if not name.startswith(".") and os.path.isfile(os.path.join(SOURCE, name)):
                shutil.copy2(os.path.join(SOURCE, name), os.path.join(fresh, name))
        with open(os.path.join(fresh, "Build.lua"), "w", encoding="utf-8") as f:
            f.write("-- Written by the BagBoard helper at install time. Do not edit.\n"
                    "BagBoardBuild = %s\n" % lua_string(addon_build(addon_files(fresh))))
        if os.path.isdir(ADDON_DIR):
            shutil.rmtree(ADDON_DIR)
        os.rename(fresh, ADDON_DIR)
        with NOTES_LOCK:
            write_lua(load_notes())
    except OSError as e:
        return False, "Install failed: %s" % e
    return True, "BagBoard installed in: " + ADDON_DIR


def uninstall_addon(purge):
    """Removes the installed addon, and with purge the game's saved scan data. The notes in data/ stay."""
    if os.path.isdir(ADDON_DIR):
        shutil.rmtree(ADDON_DIR)
        print("Removed: " + ADDON_DIR)
    else:
        print("BagBoard is not installed in: " + GAME)
    if not purge:
        print("Saved scan data was kept. Use --uninstall --purge to remove it too.")
        return
    pattern = os.path.join(GAME, "WTF", "Account", "*", "SavedVariables", "BagBoard.lua")
    found = glob.glob(pattern) + glob.glob(pattern + ".bak")
    for name in found:
        os.remove(name)
        print("Removed: " + name)
    if not found:
        print("No saved scan data found.")


def lua_string(text):
    text = "".join(ch if ch >= " " else " " for ch in str(text))[:300]
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_lua(notes):
    """Writes the notes into the installed addon so the game can show them in item tooltips.

    Returns False when the addon is not installed."""
    if not os.path.isdir(ADDON_DIR):
        return False
    lines = ["-- Written by the BagBoard helper. Edit your notes on the BagBoard page, not here.",
             "BagBoardNotes = {", "  chars = {"]
    for char, bucket in sorted(notes.get("chars", {}).items()):
        if not isinstance(bucket, dict):
            continue
        lines.append("    [%s] = {" % lua_string(char))
        for key, note in sorted(bucket.items()):
            if not (key.isascii() and key.isdigit() and isinstance(note, dict)):
                continue
            fields = []
            if note.get("d"):
                fields.append("d = " + lua_string(note["d"]))
            if note.get("r"):
                fields.append("r = " + lua_string(note["r"]))
            food = None
            try:
                food = json.loads(note["f"]) if note.get("f") else None
            except ValueError:
                pass
            food = food if isinstance(food, dict) else None
            n = note.get("n") or ""
            if food and food.get("x"):      # the tooltip shows the food plan as lines of its own
                n = "; ".join(part for part in n.replace(food["x"], "").split("; ") if part.strip())
            if n:
                fields.append("n = " + lua_string(n))
            if food:
                eat = ", ".join("{ %s, %d, %s }" % (lua_string(str(e[0])), int(e[1]), "true" if e[2] else "false")
                                for e in food.get("eat") or [] if isinstance(e, list) and len(e) == 3)
                parts = ["eat = { %s }" % eat]
                if food.get("craft"):
                    parts.append("craft = " + lua_string(str(food["craft"])))
                    parts.append("learned = " + ("true" if food.get("learned") else "false"))
                    if isinstance(food.get("dish"), int):
                        parts.append("dish = %d" % food["dish"])
                fields.append("f = { %s }" % ", ".join(parts))
            if note.get("k", "").isdigit() and note.get("d") in AMOUNT_DECISIONS:
                fields.append("k = %d" % int(note["k"]))
                if note.get("s") in ("auction", "toss"):
                    fields.append("s = " + lua_string(note["s"]))
            if note.get("t") and note.get("d") == "twink":
                fields.append("t = " + lua_string(note["t"]))
            if note.get("d") == "craft" and note.get("c"):
                made = craft_product_name(note["c"])
                if made:
                    fields.append("c = " + lua_string(made))
            if fields:
                lines.append("      [%d] = { %s }," % (int(key), ", ".join(fields)))
        lines.append("    },")
    lines += ["  },", "  applied = {     -- decisions changed in game up to this time are in the notes above"]
    for char, at in sorted(ingame_applied().items()):
        lines.append("    [%s] = %d," % (lua_string(char), at))
    lines.append("  },")
    ids = price_ids()
    if ids:
        lines.append("  priceIDs = {     -- what recipes make or use: the addon asks Auctionator for their prices")
        for i in range(0, len(ids), 20):
            lines.append("    " + ", ".join(str(x) for x in ids[i:i + 20]) + ",")
        lines.append("  },")
    ids = recipe_item_ids()
    if ids:
        lines.append("  recipeItems = {     -- items that teach a recipe: the addon asks Questie where they come from")
        for i in range(0, len(ids), 20):
            lines.append("    " + ", ".join(str(x) for x in ids[i:i + 20]) + ",")
        lines.append("  },")
    lines.append("}")
    temp = NOTES_LUA + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(temp, NOTES_LUA)
    return True


def price_ids():
    """Every item a recipe uses or makes, every crate and what fills it, every writ and what it asks for, that can be traded, from the recipe list;
    empty without it."""
    cache = RECIPES.cache if RECIPES else {}
    info = cache.get("info") or {}
    ids = {int(i) for i in (cache.get("items") or {})}
    ids |= {r["makes"] for recipes in (cache.get("items") or {}).values() for r in recipes if r.get("makes")}
    ids |= {r["teach"] for recipes in (cache.get("items") or {}).values() for r in recipes if r.get("teach")}
    crates = cache.get("crates") or {}
    ids |= {int(c) for c in crates} | {o[0] for c in crates.values() for o in c.get("options", []) if o[0]}
    writs = cache.get("writs") or {}
    ids |= {int(w) for w in writs} | {w["item"] for w in writs.values() if w.get("item")} | {int(i) for i in (cache.get("sealed") or {}).values()}
    return sorted(i for i in ids if not (info.get(str(i)) or [0, 0, 0])[2])


def recipe_item_ids():
    """Every item that teaches a recipe (teach in the recipe list), tradeable or not; empty without the list."""
    cache = RECIPES.cache if RECIPES else {}
    return sorted({r["teach"] for recipes in (cache.get("items") or {}).values() for r in recipes if r.get("teach")})


LUA_TOKEN = re.compile(r'''\s+|--[^\n]*|"((?:[^"\\]|\\.)*)"|(-?(?:0x[0-9a-fA-F]+|\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+))|([A-Za-z_]\w*)|([{}\[\]=,;])''', re.S)
LUA_ESCAPE = re.compile(r"\\(\d{1,3}|.)", re.S)


def lua_text(raw):
    """The text of a Lua string literal. The game writes UTF-8; a numeric escape is one byte of it."""
    out, pos = bytearray(), 0
    for escape in LUA_ESCAPE.finditer(raw):
        out += raw[pos:escape.start()].encode("utf-8")
        code = escape.group(1)
        out += bytes([int(code) & 255]) if code.isdigit() else {"n": "\n", "r": "\r", "t": "\t"}.get(code, code).encode("utf-8")
        pos = escape.end()
    return (out + raw[pos:].encode("utf-8")).decode("utf-8", "replace")


class ListTable(dict):
    """A Lua table written with list entries only ({a, b}, also {}). It is a dict with the keys 1, 2, ... like every
    table here; page_shape() makes it a list, as the page's own parser does."""


def parse_saved(text):
    """Reads a SavedVariables file: {variable: value}. Lua tables become dicts, list entries get the keys 1, 2, ...;
    a table of list entries only is a ListTable. Raises ValueError on anything it does not understand."""
    tokens, pos = [], 0
    while pos < len(text):
        m = LUA_TOKEN.match(text, pos)
        if not m:
            raise ValueError("unexpected text at %d" % pos)
        pos = m.end()
        if m.group(1) is not None:
            tokens.append(("s", lua_text(m.group(1))))
        elif m.group(2) is not None:
            number = m.group(2)
            tokens.append(("n", int(number, 0) if re.fullmatch(r"-?(0x[0-9a-fA-F]+|\d+)", number) else float(number)))
        elif m.group(3) is not None:
            tokens.append(("w", m.group(3)))
        elif m.group(4) is not None:
            tokens.append(("p", m.group(4)))
    at = 0

    def take(kind=None, value=None):
        nonlocal at
        if at >= len(tokens) or (kind and tokens[at][0] != kind) or (value is not None and tokens[at][1] != value):
            raise ValueError("unexpected token %d" % at)
        at += 1
        return tokens[at - 1][1]

    def value():
        nonlocal at
        kind, tok = tokens[at] if at < len(tokens) else (None, None)
        if kind in ("s", "n"):
            return take()
        if kind == "w" and tok in ("true", "false", "nil"):
            take()
            return {"true": True, "false": False, "nil": None}[tok]
        take("p", "{")
        table, index, keyed = {}, 1, False
        while tokens[at] != ("p", "}"):
            if tokens[at] == ("p", "["):
                take()
                key = value()
                take("p", "]")
                take("p", "=")
                table[key] = value()
                keyed = True
            elif tokens[at][0] == "w" and tokens[at + 1] == ("p", "="):
                key = take()
                take()
                table[key] = value()
                keyed = True
            else:
                table[index] = value()
                index += 1
            if tokens[at][0] == "p" and tokens[at][1] in ",;":
                take()
        take("p", "}")
        return table if keyed else ListTable(table)

    found = {}
    try:
        while at < len(tokens):
            name = take("w")
            take("p", "=")
            found[name] = value()
    except IndexError:
        raise ValueError("the file ends early")
    return found


def ingame_state():
    """(per character the time of the newest decision changed in game taken over, per session of the stream the seq
    of the newest edit record taken over), from bagboard-ingame.json: {character: time, "stream": {session: seq}}."""
    try:
        with open(INGAME, "r", encoding="utf-8") as f:
            data = json.load(f)
        stream = data.get("stream") if isinstance(data.get("stream"), dict) else {}
        return ({k: int(v) for k, v in data.items() if isinstance(k, str) and is_number(v)},
                {k: v for k, v in stream.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)})
    except (OSError, ValueError, AttributeError):
        return {}, {}


def ingame_applied():
    return ingame_state()[0]


def take_ingame_edits(force=False):
    """Decisions changed in game arrive in the addon's saved file (BagBoardDB.edits[character][item id] =
    {d, at}). This puts the ones not seen before into the notes, once per change of the game data, and remembers
    per character the newest one, which Notes.lua passes on so that the addon can drop them. When the notes cannot
    be written, the same game data is looked through again at the next call.
    Returns the number of decisions taken over."""
    global INGAME_SEEN
    with INGAME_LOCK:
        game = game_state()
        if not game.db or (game.version == INGAME_SEEN and not force):
            return 0
        edits = game.db.get("edits")
        found = []
        for char, bucket in (edits.items() if isinstance(edits, dict) else []):
            for item, edit in (bucket.items() if isinstance(bucket, dict) else []):
                if isinstance(edit, dict):
                    found.append((edit.get("at"), char, item, edit.get("d")))
        taken = take_edits(found)
        if taken is None:
            return 0
        INGAME_SEEN = game.version
        return taken


def take_edits(edits, same_second=False):
    """Puts decisions changed in game into the notes: edits is a list of (at, character, item id, decision or ""),
    from the stream (at, character, item id, decision, session, seq).
    The guard: per character only those newer than the newest one taken over before, so that none is applied twice
    and an older one never undoes a later change on the page. same_second (the stream, whose records are each read
    once): also those of the newest one's second. An edit record of the stream is taken once: per session the seq of
    the newest one taken over is kept with the times, so that a helper stopped before its stream store was saved does
    not apply it again. Remembers per character the newest, for Notes.lua. Call it holding INGAME_LOCK. Returns the
    number taken over, None when the notes could not be written (to try again later)."""
    applied, streamed = ingame_state()
    newest, records, changes = dict(applied), dict(streamed), []
    for edit in edits:
        at, char, item, d = edit[:4]
        session, seq = edit[4:6] if len(edit) >= 6 else (None, None)
        if not (isinstance(char, str) and 0 < len(char) <= 100 and isinstance(item, int) and item > 0
                and is_number(at) and (d == "" or d in DECISIONS)):
            continue
        if session is not None:
            if seq <= streamed.get(session, 0):
                continue                    # taken over before
            records[session] = max(records.get(session, 0), seq)
        if at < applied.get(char, 0) or (at == applied.get(char, 0) and not same_second):
            continue
        change = {"char": char, "id": str(item), "d": d}
        change["a"] = "" if d else "off"    # the player decided; cleared in game means no recommendation either
        if d != "twink":
            change["t"] = ""        # the character to send it to belongs to "twink" only
        changes.append((at, change))
        newest[char] = max(newest.get(char, 0), int(at))
    if not changes:
        return 0
    changes.sort(key=lambda pair: pair[0])
    now = time.time()
    records = {k: v for k, v in records.items()
               if not (SESSION_START.match(k) and now - int(SESSION_START.match(k).group(1)) > STREAM_KEEP)}
    # The time goes to disk first: write_lua() inside merge_notes() reads it for Notes.lua.
    os.makedirs(DATA, exist_ok=True)
    write_json(INGAME, dict(newest, stream=records), indent=1)
    try:
        merge_notes([change for _, change in changes])
    except (OSError, ValueError) as error:
        write_json(INGAME, dict(applied, stream=streamed), indent=1)   # not taken over after all: try again later
        print("Could not put in-game decisions into the notes: %s" % error)
        return None
    return len(changes)


def empty_notes():
    return {"version": 2, "chars": {}, "legacy": {}}


def read_notes():
    """The notes as {"version": 2, "chars": {character: {item id: note}}, "legacy": {item id: note}}.

    A note is {"d": decision, "r": remark, "t": character to send it to, for the decision "twink"}. "legacy" holds notes from before they were per character;
    the page hands them to the characters that carry the item. A missing file is empty, a damaged one
    raises ValueError."""
    try:
        with open(NOTES, "r", encoding="utf-8") as f:
            notes = json.load(f)
    except FileNotFoundError:
        return empty_notes()
    if not isinstance(notes, dict):
        raise ValueError("the notes file does not hold an object")
    if notes.get("version") != 2:
        return {"version": 2, "chars": {}, "legacy": notes}     # the old format: {item id: note}
    for part in ("chars", "legacy"):
        if not isinstance(notes.setdefault(part, {}), dict):
            raise ValueError("the notes file is damaged")
    if any(not isinstance(bucket, dict) for bucket in notes["chars"].values()):
        raise ValueError("the notes file is damaged")
    return notes


def load_notes():
    try:
        return read_notes()
    except (OSError, ValueError):
        return empty_notes()


def check_changes(changes):
    """Raises ValueError unless this is a list of changes to single notes.

    A change is {"char": character or None for a legacy note, "id": item id, and "d", "r", "t", "a" or "remove"}."""
    if not isinstance(changes, list):
        raise ValueError("changes must be a list")
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("a change must be an object")
        item, char = change.get("id"), change.get("char")
        if not (isinstance(item, str) and item.isascii() and item.isdigit()):
            raise ValueError("item ids must be numbers")
        if char is not None and not (isinstance(char, str) and 0 < len(char) <= 100):
            raise ValueError("bad character name")
        if any(not isinstance(change.get(f, ""), str) for f in NOTE_FIELDS):
            raise ValueError("d, r, t and a must be text")
        if change.get("a", "") not in ("", "auto", "off"):
            raise ValueError("a must be auto or off")


def merge_notes(changes):
    """Applies changes to the notes file and the addon, in order. All other notes stay as they are.

    A change sets the fields it names; an empty text removes the field, "remove" removes the note.
    "changes" may be a function that gets the notes and returns the changes; with none, nothing is written.
    Returns the notes after the change and the file's modification time."""
    with NOTES_LOCK:
        notes = read_notes()        # raises on a damaged file, so that it is never written over
        if callable(changes):       # worked out from the notes as they are now, with nothing able to slip in between
            changes = changes(notes)
            if not changes:
                return notes, notes_mtime()
        backup = os.path.splitext(NOTES)[0] + ".v1.json"
        if notes["legacy"] and not notes["chars"] and os.path.exists(NOTES) and not os.path.exists(backup):
            shutil.copy2(NOTES, backup)         # keep the notes as they were before they became per character
        for change in changes:
            char, item = change.get("char"), change["id"]
            bucket = notes["legacy"] if char is None else notes["chars"].setdefault(char, {})
            old = bucket.get(item)
            note = dict(old) if isinstance(old, dict) and not change.get("remove") else {}
            for field in NOTE_FIELDS:
                if field in change and not change.get("remove"):
                    note[field] = change[field]
                if not note.get(field):
                    note.pop(field, None)
            if note.get("a") == "auto" and not note.get("d"):
                note.pop("a")
            if note.get("d") not in AMOUNT_DECISIONS:
                note.pop("k", None)     # an amount belongs to keeping, sending and crafting only
                note.pop("s", None)
            if note.get("d") != "craft":
                note.pop("c", None)     # a recipe belongs to crafting only
            note.pop("ra", None)    # the automatic remark of version 1.6 and before, now "n"
            if note.get("d") or note.get("r") or note.get("a") or note.get("n"):
                bucket[item] = note
            else:
                bucket.pop(item, None)
            if char is not None and not bucket:
                del notes["chars"][char]
        os.makedirs(DATA, exist_ok=True)
        write_json(NOTES, notes, indent=1)
        mtime = os.path.getmtime(NOTES)
        write_lua(notes)
    return notes, mtime


def notes_mtime():
    try:
        return os.path.getmtime(NOTES)
    except OSError:
        return 0


# ---------- recommendations ----------
# Decisions the helper sets by itself, for every character, on items the player has not decided. They are notes
# with a = "auto". Rules, first match:
#   1. Soulbound and quest items: none (they cannot be mailed, and the game looks after them).
#   2. A quest in the log needs the item: keep.
#   3. The item itself needs a skill that only some classes can learn (the unidentified scrolls need Verständnis,
#      a mage's skill): keep on a character of such a class, otherwise twink to one. Consumables included.
#   4. A profession's recipes use it and still give skill-ups to that profession's character: keep if that is the
#      character that carries it, otherwise twink to it. The profession's character is the first of its set ones
#      (TWINKS) who still gets skill-ups, one without the profession yet included; without set ones, the
#      character with the best skill-up colour, counting only recipes within reach of its skill (REC_REACH).
#      Not for gear, bags and consumables, which have a use of their own.
# Between professions: the one higher in the priority (prof_order()), then set characters before automatic ones,
# then the better colour, then the character that carries the item (no mail needed), then the number of recipes
# that still give skill-ups. Uses one step on do not count: whoever gets the item needs the profession of the
# step in between, and that one has a direct use.
OWN_USE_CLASSES = (0, 1, 2, 4)      # consumable, container, weapon, armour
COOKING, FISHING = 185, 356         # skill lines
# Food for the characters while they level: per spec the stats it wants, weighted (strength gives two attack power,
# agility about as much for hunters and rogues). The trees in the client's order. With no talent points read, the
# class's levelling specs stand in (DEFAULT_SPECS). A character that fishes also gets fishing food.
MELEE, AGILE, CASTER, HEALER, TANK = ({"ap": 1, "str": 2}, {"ap": 1, "agi": 2}, {"spell": 1}, {"heal": 1}, {"sta": 1})
SPEC_FOOD = {"WARRIOR": (MELEE, MELEE, TANK), "PALADIN": (HEALER, TANK, MELEE), "HUNTER": (AGILE, AGILE, AGILE),
             "ROGUE": (AGILE, AGILE, AGILE), "PRIEST": (HEALER, HEALER, CASTER), "SHAMAN": (CASTER, MELEE, HEALER),
             "MAGE": (CASTER, CASTER, CASTER), "WARLOCK": (CASTER, CASTER, CASTER),
             "DRUID": (CASTER, {"ap": 1, "agi": 2, "str": 2}, HEALER)}
DEFAULT_SPECS = {"WARRIOR": (0,), "PALADIN": (2,), "HUNTER": (0,), "ROGUE": (0,), "PRIEST": (2,), "SHAMAN": (0, 1),
                 "MAGE": (0,), "WARLOCK": (0,), "DRUID": (0, 1)}
FOOD_LEVEL_LIMIT = 55       # dishes from this level on are not planned (the player sells them)
FOOD_PER_CHAR = 20          # dishes kept per character and planned dish (15 minutes each: five hours of buff)
# The tables do not say at which skill a recipe is learned, only where it turns yellow. Recipes are learned some
# 5 to 35 points before that, so one whose yellow is more than this above a character's skill is out of reach.
REC_REACH = 50
# The game's classes by their bit in a class mask of the client tables (bit 0 is class 1), as the addon's classFile.
CLASS_FILES = ("WARRIOR", "PALADIN", "HUNTER", "ROGUE", "PRIEST", "DEATHKNIGHT", "SHAMAN", "MAGE", "WARLOCK", "MONK",
               "DRUID", "DEMONHUNTER", "EVOKER")
COLOUR_WORDS = ("grey", "green", "yellow", "orange")
PROF_GROUPS = {171: 0, 164: 0, 333: 0, 202: 0, 165: 0, 197: 0,     # crafting first
               182: 1, 186: 1, 393: 1,                             # then gathering; everything else is 2
               40: 3}                                              # poisons last
RECS_LOCK = threading.Lock()
RECS_SEEN = None        # what the recommendations were last worked out from
RECS_COUNT = 0          # goes up whenever REASONS may have changed; the page asks for them again
REASONS = {}            # {character: {item id: why its decision is recommended}}, for the page's tooltips
GAME_LOCK = threading.Lock()
GAME_NOW = None         # the game data as last merged, a GameState; None before the first look
# What the addon keeps in BagBoardDB only for the events, not for the board: the events kept for the journal
# (events, take_snapshot_events()) and a flight not landed yet (flights, so that a new session finishes it). /data,
# its version and the recommendations leave them out.
NOT_BOARD = ("events", "flights")
SNAPSHOT = (None, None) # the saved file as last read: ((path, mtime), BagBoardDB)


class GameState:
    """The addon's data as the helper knows it. db: BagBoardDB as parse_saved() reads it (dicts with int keys), or
    None. body: what GET /data sends, the same data as JSON in the shape the page's own parser gives (lists where the
    file has list-only tables). version: changes whenever that data changes, "" without data. live: how many units
    and facts the stream brought newer than the snapshot. snapshot: the snapshot's BagBoardDB (before the merge)."""

    def __init__(self, stamp=None, db=None, live=0, snapshot=None):
        self.stamp, self.db, self.live, self.snapshot = stamp, db, live, snapshot
        body = json.dumps(page_shape(db), ensure_ascii=False, sort_keys=False)
        self.version = hashlib.sha1(body.encode("utf-8")).hexdigest()[:16] if db is not None else ""
        self.body = '{"version": %s, "db": %s}' % (json.dumps(self.version), body)


def page_shape(value, stream=False):
    """A value as parse_saved() reads it, as plain JSON data: a table of list entries only (ListTable) a list, any
    other table an object; so the page's own parser gives it. With stream, in the shape the addon's toJSON() gives
    the same table in the stream (an event from the snapshot, snapshot_event()): an empty table an object, keys as
    text in sorted order."""
    if isinstance(value, ListTable) and (value or not stream):
        return [page_shape(value[i], stream) for i in range(1, len(value) + 1)]
    if isinstance(value, dict):
        if not stream:
            return {key: page_shape(v) for key, v in value.items()}
        return {str(k): page_shape(v, True) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    return value


def read_snapshot():
    """(stamp, db): BagBoardDB from the saved file (the snapshot) as parse_saved() reads it, read again only when the
    file changed; stamp is (path, mtime). While the file cannot be read (the game is writing it), the last one read
    from it stays. (None, None) without a saved file."""
    global SNAPSHOT
    name = saved_file()
    if not name:
        SNAPSHOT = (None, None)
        return SNAPSHOT
    try:
        stamp = (name, os.path.getmtime(name))
        if SNAPSHOT[0] != stamp:
            with open(name, "r", encoding="utf-8", errors="replace") as f:
                db = parse_saved(f.read()).get("BagBoardDB")
            SNAPSHOT = (stamp, db if isinstance(db, dict) else None)
    except (OSError, ValueError, AttributeError, RecursionError):
        if not SNAPSHOT[0] or SNAPSHOT[0][0] != name:
            SNAPSHOT = (None, None)
    return SNAPSHOT


def game_state():
    """The one place the game data comes from, for the page (GET /data), the recommendations and the decisions changed
    in game: the snapshot merged with what the stream brought since (merge_state()). Merged again whenever the saved
    file changed or the stream brought a newer observation; the version changes with the merged data."""
    global GAME_NOW
    with GAME_LOCK:
        stamp, db = read_snapshot()
        generation, latest = STREAM.latest() if STREAM else (0, {})
        key = (stamp, generation)
        if GAME_NOW is not None and GAME_NOW.stamp == key:
            return GAME_NOW
        merged, stale = merge_state(db, latest)
        if stale and STREAM:
            STREAM.forget(stale)
        if isinstance(merged, dict) and any(k in merged for k in NOT_BOARD):
            merged = {k: v for k, v in merged.items() if k not in NOT_BOARD}
        # Every store entry of a known kind is either in use (newer than the snapshot) or stale (merge_state()).
        live = sum(1 for entry in latest.values() if entry.get("type") in KINDS) - len(stale)
        GAME_NOW = GameState(key, merged, live=live, snapshot=db)
        return GAME_NOW


def prof_order():
    """The professions by priority: as arranged on the page, then the others (crafting, gathering, the rest)."""
    names = (RECIPES.cache.get("skills") if RECIPES else None) or {}
    rest = sorted((s for s in names if s.isdigit() and s not in PROF_ORDER),
                  key=lambda s: (PROF_GROUPS.get(int(s), 2), str(names[s]).lower()))
    return PROF_ORDER + rest


def skill_colour(recipe, rank):
    """0 grey, 1 green, 2 yellow, 3 orange: orange below yellow, green from the midpoint, grey at the end."""
    yellow, grey = recipe.get("yellow") or 0, recipe.get("grey") or 0
    if rank < yellow:
        return 3
    if rank < yellow + (grey - yellow) // 2:
        return 2
    return 1 if rank < grey else 0


def crafts_to_grey(recipe, rank, cap):
    """About how many crafts a recipe takes from the skill "rank" until it turns grey or the skill reaches its cap:
    one point per craft while orange, fewer while yellow and green (the chance of a point falls towards grey)."""
    yellow, grey = min(recipe.get("yellow") or 0, cap), min(recipe.get("grey") or 0, cap)
    middle = yellow + (grey - yellow) // 2
    crafts = max(0, yellow - rank)
    crafts += max(0, middle - max(rank, yellow)) * 1.25
    crafts += max(0, grey - max(rank, middle)) * 2.5
    return math.ceil(crafts)


def mask_classes(mask):
    """The classFile names in a class mask of the client tables."""
    return [name for bit, name in enumerate(CLASS_FILES) if mask >> bit & 1]


def class_skill_use(chars, me, item, cache):
    """Rule 3: the item needs a skill only some classes can learn. {"d", "t", "why"}, or None when the item needs
    no such skill or no character has such a class."""
    need = (cache.get("needs") or {}).get(item)
    if not isinstance(need, dict):
        return None
    classes = mask_classes(need.get("classes") or 0)
    able = [k for k in chars if chars[k].get("classFile") in classes]
    if not able:
        return None
    skill = str(need.get("skill"))
    why = "needs %s%s, a skill only %s can learn" % (
        (cache.get("skills") or {}).get(skill) or "a skill", " %d" % need["rank"] if need.get("rank") else "",
        " and ".join(c.capitalize() + "s" for c in classes))
    if me in able:
        return {"d": "keep", "t": "", "why": why}
    # the character set for that skill in the priority first, otherwise the highest one
    able.sort(key=lambda k: (k not in TWINKS.get(skill, []), -(chars[k].get("level") or 0)))
    return {"d": "twink", "t": able[0], "why": "%s: %s" % (why, chars[able[0]].get("name") or able[0])}


def recommend(chars, me, item, it, cache, order):
    """The decision for one item of the character "me": {"d", "t", "why"} or None."""
    if it.get("bound"):
        return None
    quests = it.get("quests")
    for q in (quests.values() if isinstance(quests, dict) else []):
        if isinstance(q, dict) and isinstance(q.get("id"), int) and q["id"] > 0 and q.get("state") == "log":
            return {"d": "keep", "why": "the quest %s needs it" % (q.get("name") or "in the log")}
    by_class = class_skill_use(chars, me, item, cache)
    if by_class:
        return by_class
    if it.get("classID") in OWN_USE_CLASSES:
        return None
    names, groups = cache.get("skills") or {}, {}
    # Per profession: (recipe, how many of the item one craft takes, one step on). One step on within the same
    # profession counts where no recipe that uses the item itself gives skill-ups any more: Seidenstoff makes
    # Seidenstoffballen, which is grey long before the tailoring recipes that use the bolts are.
    for r in cache["items"].get(item) or []:
        skill = str(r.get("skill"))
        groups.setdefault(skill, []).append((r, r.get("qty") or 1, False))
        made = str(r.get("makes") or "")
        for r2 in (cache["items"].get(made) or []) if made and made != item else []:
            if str(r2.get("skill")) == skill:
                groups[skill].append((r2, (r.get("qty") or 1) * (r2.get("qty") or 1) / (r.get("n") or 1), True))

    def rank_of(key, name):
        skills = chars[key].get("skills")
        for sk in (skills.values() if isinstance(skills, dict) else []):
            if isinstance(sk, dict) and sk.get("name") == name:
                return sk.get("rank") or 0
        return None

    def max_of(key, name):
        skills = chars[key].get("skills")
        for sk in (skills.values() if isinstance(skills, dict) else []):
            if isinstance(sk, dict) and sk.get("name") == name:
                return sk.get("max")
        return None

    def name_of(key):
        return chars[key].get("name") or key

    found = []
    for skill, recipes in groups.items():
        name = names.get(skill)

        def counted(rank, near=False):
            """The recipes that count at that skill: those that use the item, or those one step on when none
            of them gives skill-ups."""
            reach = [(r, q, on) for r, q, on in recipes if not near or (r.get("yellow") or 0) - REC_REACH <= rank]
            direct = [(r, q) for r, q, on in reach if not on]
            return direct if any(skill_colour(r, rank) > 0 for r, _ in direct) else [(r, q) for r, q, _ in reach]

        def at(rank, near=False):
            colours = [skill_colour(r, rank) for r, _ in counted(rank, near)]
            return max(colours + [0]), len([c for c in colours if c > 0])

        place = len(order) - order.index(skill) if skill in order else 0
        tries = []      # (character, set for the profession, colour, recipes that give skill-ups)
        chosen = [k for k in TWINKS.get(skill, []) if k in chars]
        if chosen:
            # the first one who still gets skill-ups, however far off: a set character collects for later
            for key in chosen:
                colour, useful = at(rank_of(key, name) or 0)
                if colour > 0:
                    tries.append((key, True, colour, useful))
                    break
        else:
            for key in chars:
                rank = rank_of(key, name)
                colour, useful = at(rank, True) if rank is not None else (0, 0)
                if colour > 0:
                    tries.append((key, False, colour, useful))
        for key, chose, colour, useful in tries:
            score = place * 10 ** 8 + (10 ** 7 if chose else 0) + colour * 10 ** 5 + (10 ** 4 if key == me else 0) + useful
            # How many of the item the skill-ups take: the recipe that needs fewest of it per craft (the most
            # crafts among those), until it turns grey or the skill reaches the character's current cap.
            rank, cap = rank_of(key, name) or 0, max_of(key, name) or 75
            ways = [(qty, -crafts_to_grey(r, rank, cap)) for r, qty in counted(rank) if skill_colour(r, rank) > 0]
            qty, crafts = min(ways) if ways else (0, 0)
            need = math.ceil(qty * -crafts)
            found.append({"score": score, "key": key, "skill": skill, "name": name or "a profession", "set": chose,
                          "colour": colour, "useful": useful, "rank": rank_of(key, name), "need": need})
    if not found:
        return None
    found.sort(key=lambda c: -c["score"])
    best = found[0]
    other = next((c for c in found if c["skill"] != best["skill"]), None)
    # the profession that lost the item: named so that the player can decide otherwise
    also = "" if not other else ". Also %s for %s on %s, lower in the priority" % (
        COLOUR_WORDS[other["colour"]], other["name"], name_of(other["key"]))
    gain = "%d %s of %s still %s skill-ups (best: %s%s)" % (
        best["useful"], "recipe" if best["useful"] == 1 else "recipes", best["name"],
        "gives" if best["useful"] == 1 else "give", COLOUR_WORDS[best["colour"]],
        ", profession not learned yet" if best["rank"] is None else " at skill %d" % best["rank"])
    # The amount: what the skill-ups of every profession of that character take, not only of the one that won.
    needs = {}
    for c in found:
        if c["key"] == best["key"]:
            needs[c["skill"]] = max(needs.get(c["skill"], 0), c["need"])
    need = sum(needs.values())
    if best["key"] == me:
        return {"d": "keep", "t": "", "skill": best["name"], "k": need, "why": gain + " to this character" + also}
    return {"d": "twink", "t": best["key"], "skill": best["name"], "k": need,
            "why": gain + " to " + name_of(best["key"]) + (", the character set for it" if best["set"] else "") + also}


def char_skill(c, name):
    skills = c.get("skills")
    for sk in (skills.values() if isinstance(skills, dict) else []):
        if isinstance(sk, dict) and sk.get("name") == name:
            return sk.get("rank") or 0
    return None


def food_wants(c, cache):
    """The stat weights a character's food is chosen by: one per spec (both specs count), plus fishing for a fisher."""
    specs = SPEC_FOOD.get(c.get("classFile"))
    wants, trees = [], []
    talents = c.get("talents")
    groups = talents.get("specs") if isinstance(talents, dict) else None
    for spec in (groups.values() if isinstance(groups, dict) else []):
        points = spec.get("points") if isinstance(spec, dict) else None
        points = list(points.values()) if isinstance(points, dict) else points
        if isinstance(points, list) and points and max(points) > 0:
            trees.append(points.index(max(points)))
    if specs:
        for tree in trees or DEFAULT_SPECS.get(c.get("classFile"), ()):
            if tree < len(specs) and specs[tree] not in wants:
                wants.append(specs[tree])
    if (char_skill(c, (cache.get("skills") or {}).get(str(FISHING))) or 0) > 0:
        wants.append({"fishing": 1})
    return wants


def food_plan(chars, cache, db):
    """Which food each character eats while levelling, and so which carried items are kept for it.

    Per character above level 1 (level 1 ones are banking characters) and per spec: the best dish it can eat at its
    level, the best one of those at hand while that is not, and the best dish of the next level bracket (the lowest
    level at which a better one comes). Returns
    ({(character, item id): {"remark", "dish", "now", "next", "material"}}, cook, food items): the food items are
    every dish and every material used only for cooking food, which go to Auction or Toss once nobody needs them."""
    food, items, info = cache.get("food") or {}, cache.get("items") or {}, cache.get("info") or {}
    if not food:
        return {}, None, set()
    cooks = [k for k in TWINKS.get(str(COOKING), []) if k in chars]
    cook_name = (cache.get("skills") or {}).get(str(COOKING))
    if not cooks:
        cooks = sorted((k for k in chars if char_skill(chars[k], cook_name) is not None),
                       key=lambda k: -(char_skill(chars[k], cook_name) or 0))
    cook = cooks[0] if cooks else None
    learned = set()
    if cook:
        book = (chars[cook].get("recipes") or {}).get(cook_name) or {}
        rows = book.get("list") if isinstance(book, dict) else None
        for r in (rows.values() if isinstance(rows, dict) else []):
            if isinstance(r, dict) and r.get("learned"):
                learned.add(r.get("id"))
    stock = {}
    for c in chars.values():
        for part in ("bags", "bank"):
            counts = c.get(part)
            for item, n in (counts.items() if isinstance(counts, dict) else []):
                stock[str(item)] = stock.get(str(item), 0) + (n if isinstance(n, int) else 0)
    merchant = set()        # what merchants sell (spices, milk, water): never kept
    for prices in (db.get("prices") or {}).values() if isinstance(db.get("prices"), dict) else []:
        vendor = prices.get("v") if isinstance(prices, dict) else None
        merchant |= {str(i) for i in (vendor.keys() if isinstance(vendor, dict) else [])}
    dishes = {}             # product -> its cooking recipe
    for recipes in items.values():
        for r in recipes:
            made = str(r.get("makes") or "")
            if r.get("skill") == COOKING and made in food and 0 < food[made]["lvl"] < FOOD_LEVEL_LIMIT \
                    and made not in dishes:
                dishes[made] = r
    reagents = cache.get("reagents") or {}

    def materials(dish):
        return [str(i) for i, _ in reagents.get(str(dishes[dish]["id"]), []) if str(i) not in merchant]

    def available(dish):
        mats = materials(dish)
        return bool(stock.get(dish)) or (dishes[dish]["id"] in learned and bool(mats) and all(stock.get(m) for m in mats))

    def rank(dish, want):
        score = sum(w * food[dish]["stats"].get(k, 0) for k, w in want.items())
        at_hand = all(stock.get(m) for m in materials(dish))
        return (score, at_hand, dishes[dish]["id"] in learned, -(dishes[dish].get("learn") or 0))

    planned = {}            # dish -> {"now": [character], "next": [(character, levels to go)]}
    for key, c in chars.items():
        level = c.get("level") or 0
        if level <= 1:
            continue
        for want in food_wants(c, cache):
            scored = [(rank(d, want), d) for d in dishes]
            scored = [(r, d) for r, d in scored if r[0] > 0]
            now = max(((r, d) for r, d in scored if food[d]["lvl"] <= level), default=None)
            best = now[0][0] if now else 0
            # Until the best dish is at hand, the best one that is (or that the cook can make from what is at
            # hand) stays too: food is only sold when something better is in the bags or banks.
            ready = max(((r, d) for r, d in scored if food[d]["lvl"] <= level and available(d)), default=None)
            if ready and now and ready[1] != now[1]:
                entry = planned.setdefault(ready[1], {"now": [], "next": []})
                if key not in entry["now"]:
                    entry["now"].append(key)
            later = [(r, d) for r, d in scored if food[d]["lvl"] > level and r[0] > best]
            if now:
                entry = planned.setdefault(now[1], {"now": [], "next": []})
                if key not in entry["now"]:
                    entry["now"].append(key)
            if later:
                first = min(food[d]["lvl"] for _, d in later)
                dish = max((r, d) for r, d in later if food[d]["lvl"] == first)[1]
                entry = planned.setdefault(dish, {"now": [], "next": []})
                if key not in [k for k, _ in entry["next"]]:
                    entry["next"].append((key, first - level))

    def name_of(key):
        return chars[key].get("name") or key

    wanted = {}             # item -> [(dish, is it a material)]
    for dish, entry in planned.items():
        wanted.setdefault(dish, []).append((dish, False))
        for m in materials(dish):
            wanted.setdefault(m, []).append((dish, True))
    plan = {}
    for key, c in chars.items():
        carried = set()
        for part in ("bags", "bank"):
            counts = c.get(part)
            carried |= {str(i) for i in (counts.keys() if isinstance(counts, dict) else [])}
        for item in carried & set(wanted):
            texts = []
            for dish, _ in wanted[item]:
                entry = planned[dish]
                who = [name_of(k) for k in entry["now"]] + ["%s (in %d lvl)" % (name_of(k), n) for k, n in entry["next"]]
                texts.append("%s: %s" % (", ".join(who), (info.get(dish) or [dishes[dish]["name"]])[0]))
            need = 0
            for dish, material in wanted[item]:
                eaters = len(planned[dish]["now"]) + len(planned[dish]["next"])
                per = dict((str(i), n) for i, n in reagents.get(str(dishes[dish]["id"]), [])).get(item, 1) if material else 1
                need += math.ceil(eaters * FOOD_PER_CHAR * per / (dishes[dish].get("n") or 1 if material else 1))
            dish, material = wanted[item][0]
            plan[(key, item)] = {"remark": "; ".join(texts), "dish": dish, "material": material, "need": need,
                                 "recipe": dishes[dish]["id"], "cook_knows": dishes[dish]["id"] in learned,
                                 "dish_name": (info.get(dish) or [dishes[dish]["name"]])[0], "dish_text": texts[0],
                                 "eat": [(k, 0) for k in planned[dish]["now"]] + list(planned[dish]["next"]),
                                 "now": planned[dish]["now"], "next": [k for k, _ in planned[dish]["next"]]}
    edible = set(food)
    for item, recipes in items.items():
        if item not in merchant and recipes and all(r.get("skill") == COOKING for r in recipes) \
                and any(str(r.get("makes") or "") in food for r in recipes):
            edible.add(item)
    return plan, cook, edible


# Food nobody needs any more is sold: at the auction house when it brings clearly more there than at a merchant
# (after the cut, at least this many copper and this share more), otherwise to a merchant.
SELL_MARGIN = (10, 0.2)
AUCTION_CUT = 0.05      # the auction house keeps 5% (as on the page)
MARKET_STALE = 7        # days after which an Auctionator price gives way to TradeSkillMaster's (as on the page)


def sale_decision(item, it, db):
    """Auction or Toss for an item to be sold: the auction price (Auctionator's when at most MARKET_STALE days old,
    otherwise TradeSkillMaster's market value) against what a merchant pays."""
    return sale_quote(item, it, db)[0]


def coins(copper):
    copper = int(copper)
    g, s, c = copper // 10000, copper // 100 % 100, copper % 100
    return " ".join("%d%s" % (v, u) for v, u in ((g, "g"), (s, "s"), (c, "c")) if v) or "0c"


def sale_quote(item, it, db):
    """(Auction, Toss or None, why): where an item sells best, and the prices behind it, per piece."""
    auction, age = it.get("auction"), it.get("auctionAge")
    for prices in (db.get("prices") or {}).values() if isinstance(db.get("prices"), dict) else []:
        if isinstance(prices, dict) and isinstance(prices.get("p"), dict) and prices["p"].get(int(item)):
            auction, age = prices["p"][int(item)], (prices.get("age") or {}).get(int(item))
    if not isinstance(auction, (int, float)) or (isinstance(age, (int, float)) and age > MARKET_STALE):
        market = (MARKET.prices()["items"].get(item) if MARKET else None) or []
        auction = market[0] if market and isinstance(market[0], (int, float)) and market[0] > 0 else auction
    merchant = it.get("sell") if isinstance(it.get("sell"), (int, float)) and not it.get("hasNoValue") else 0
    paid = "a merchant pays %s" % coins(merchant) if merchant > 0 else "no merchant buys it"
    if isinstance(auction, (int, float)) and auction > 0:
        net = auction * (1 - AUCTION_CUT)
        quote = "the auction house brings %s after the cut, %s" % (coins(net), paid)
        if net >= merchant + max(SELL_MARGIN[0], merchant * SELL_MARGIN[1]):
            return "auction", quote
        return ("toss", quote + " (no clear gain)") if merchant > 0 else (None, quote)
    return ("toss", "no auction price; " + paid) if merchant > 0 else (None, "no auction price, and " + paid)


def food_lines(key, entry, cook, chars):
    """The food plan of one carried item for the in-game tooltip, as JSON text ("" for none): the dish to cook where
    the item is a material and its carrier the cook ("craft", "learned": whether the cook knows the recipe), and who
    eats the dish ("eat": [[name, levels to go, 1 for the carrier itself]]). That dish's text in "n" ("x") is
    left out of the tooltip's grey note then; other dishes the material is for stay there. A material on another character gets none: it is sent
    to the cook, which the decision says."""
    if not entry or (entry["material"] and key != cook):
        return ""
    f = {"x": entry["dish_text"],
         "eat": [[chars[k].get("name") or k, lv, 1 if k == key else 0] for k, lv in entry["eat"]]}
    if entry["material"]:
        # "dish": the item it makes, so that the dish just cooked shows who eats it before it has a note of its own
        f["craft"], f["learned"], f["dish"] = entry["dish_name"], bool(entry["cook_knows"]), int(entry["dish"])
    return json.dumps(f, ensure_ascii=False, separators=(",", ":"))


def food_decision(key, item, it, plan, cook, chars, edible, db):
    """Keep or Twink for an item of the food plan: materials go to the cook, a dish to the one who eats it;
    Craft for a material the cook carries and whose dish it knows.
    Food that no character needs goes to Auction or Toss."""
    entry = plan.get((key, item))
    if not entry:
        if item not in edible:
            return None
        sale, quote = sale_quote(item, it, db)
        return {"d": sale, "t": "", "why": "food that no character needs: better food is at hand; " + quote} if sale else None
    why = "food: " + entry["remark"]
    if entry["material"]:
        if cook == key and entry["cook_knows"]:     # the cook has it and knows the dish: cook it
            return {"d": "craft", "c": str(entry["recipe"]), "why": why + "; %s knows the recipe" % (chars[key].get("name") or key)}
        if not cook or cook == key:
            return {"d": "keep", "t": "", "k": entry["need"], "why": why}
        return {"d": "twink", "t": cook, "k": entry["need"], "why": why + "; %s cooks" % (chars[cook].get("name") or cook)}
    eaters = entry["now"]       # food is sent once it can be eaten, not before
    if key in eaters or not eaters:
        return {"d": "keep", "t": "", "k": entry["need"], "why": why}
    return {"d": "twink", "t": eaters[0], "k": entry["need"], "why": why}


# Making something to sell: a recipe is worth it when its product brings, after the auction house's cut, at least
# this many copper (10s) a craft and this share more than its materials would (own ones at what selling them brings,
# missing ones at what buying them costs): the page's "Markup".
CRAFT_MARGIN = (1000, 0.25)
LEARN_SOON = 25         # a recipe nobody knows counts when a character of its profession is this close to its learn skill


BY_ID = [None, {}]     # the recipe list it was worked out for, and recipe ID -> recipe


def recipe_by_id(cache):
    """Recipe (spell) ID -> the recipe, from the recipe list; worked out once per list."""
    if BY_ID[0] is not cache.get("items"):
        found = {}
        for recipes in (cache.get("items") or {}).values():
            for r in recipes:
                found.setdefault(str(r.get("id")), r)
        BY_ID[:] = [cache.get("items"), found]
    return BY_ID[1]


def craft_product_name(recipe_id):
    cache = RECIPES.cache if RECIPES else {}
    r = recipe_by_id(cache).get(str(recipe_id)) if cache.get("items") else None
    if not r:
        return None
    return ((cache.get("info") or {}).get(str(r.get("makes"))) or [None])[0] or r.get("name")


class Pricer:
    """Per piece: what an item sells for (the auction price after the cut, or a merchant's, whichever is more) and
    what buying it costs (a merchant's price where one sells it, otherwise the auction price). Auction prices are
    Auctionator's while at most MARKET_STALE days old, otherwise TradeSkillMaster's market value."""

    def __init__(self, db, cache):
        self.info = cache.get("info") or {}
        self.auction, self.vendor = {}, {}
        market = (MARKET.prices()["items"] if MARKET else None) or {}
        for prices in (db.get("prices") or {}).values() if isinstance(db.get("prices"), dict) else []:
            if not isinstance(prices, dict):
                continue
            ages = prices.get("age") or {}
            for item, p in (prices.get("p") or {}).items():
                age = ages.get(item)
                if isinstance(p, (int, float)) and p > 0 and not (isinstance(age, (int, float)) and age > MARKET_STALE):
                    self.auction[str(item)] = p
            for item, v in (prices.get("v") or {}).items():
                if isinstance(v, (int, float)) and v > 0:
                    self.vendor[str(item)] = v
        for item, row in market.items():
            if str(item) not in self.auction and row and isinstance(row[0], (int, float)) and row[0] > 0:
                self.auction[str(item)] = row[0]

    def sells(self, item):
        merchant = (self.info.get(item) or [None, None, None, 0])[3] or 0
        auction = self.auction.get(item)
        best = max(auction * (1 - AUCTION_CUT) if auction else 0, merchant)
        return best or None

    def costs(self, item):
        return self.vendor.get(item) or self.auction.get(item)


def craft_options(item, cache, pricer, stock):
    """The recipes that use the item and make something worth more than their materials, best first:
    [(markup per craft, product value, recipe)]."""
    info, reagents, found = cache.get("info") or {}, cache.get("reagents") or {}, []
    for r in (cache.get("items") or {}).get(item) or []:
        made = str(r.get("makes") or "")
        if not made or (info.get(made) or [None, None, 1])[2]:
            continue            # makes nothing, or nothing that can be traded
        value = pricer.sells(made)
        mats = reagents.get(str(r.get("id"))) or []
        if not value or not mats:
            continue
        cost = 0
        for mat, count in mats:
            mat = str(mat)
            price = pricer.sells(mat) if stock.get(mat, 0) >= count else pricer.costs(mat)
            if not price:
                cost = None
                break
            cost += price * count
        if cost is None:
            continue
        value *= r.get("n") or 1
        markup = value - cost
        if markup >= max(CRAFT_MARGIN[0], cost * CRAFT_MARGIN[1]):
            found.append((markup, value, r))
    found.sort(key=lambda f: -f[0])
    return found


def known_recipes(chars, cache):
    """Recipe ID -> the characters whose profession window showed it as learned."""
    known = {}
    for key, c in chars.items():
        books = c.get("recipes")
        for book in (books.values() if isinstance(books, dict) else []):
            rows = book.get("list") if isinstance(book, dict) else None
            for r in (rows.values() if isinstance(rows, dict) else rows if isinstance(rows, list) else []):
                if isinstance(r, dict) and r.get("learned") and r.get("id"):
                    known.setdefault(str(r["id"]), []).append(key)
    return known


def craft_decision(chars, key, item, cache, pricer, known, stock):
    """Craft, Twink or Keep for a material that makes something worth clearly more than its materials:
    Craft where the carrying character knows the recipe, Twink to one who does, Keep (with the recipe in the note)
    where nobody knows it, a character of the profession can learn it soon, and the item that teaches it pays for
    itself within the crafts the stock of every character covers. Craft and Keep have as amount the whole crafts
    the carrier's own pieces make; the few left over are sold."""
    names = cache.get("skills") or {}
    if item in pricer.vendor:
        return None             # merchants sell more of it whenever it is needed
    carried = 0
    for part in ("bags", "bank"):
        counts = chars[key].get(part)
        for i, n in (counts.items() if isinstance(counts, dict) else []):
            carried += n if str(i) == item and isinstance(n, int) else 0
    for markup, value, r in craft_options(item, cache, pricer, stock):
        product = ((cache.get("info") or {}).get(str(r.get("makes"))) or [r.get("name")])[0]
        rid, gain = str(r.get("id")), "+" + coins(markup)
        per = sum(count for mat, count in (cache.get("reagents") or {}).get(rid) or [] if str(mat) == item) or 1
        whole = carried // per * per
        amount = {"k": whole} if 0 < whole < carried else {}
        why = ("%s brings" % product if r.get("name") == product else "%s makes %s, which brings" % (r.get("name"), product)) \
            + " %s more than its materials" % coins(markup)
        knowers = known.get(rid) or []
        if key in knowers:
            return dict(amount, d="craft", c=rid, why=why, craft="Craft: %s (%s)" % (product, gain))
        if knowers:
            order = [k for k in TWINKS.get(str(r.get("skill")), []) if k in knowers] + knowers
            who = order[0]
            return {"d": "twink", "t": who, "why": why + "; %s knows the recipe" % (chars[who].get("name") or who),
                    "craft": "Craft: %s (%s)" % (product, gain)}      # "Send to <who>" names the character already
        teach = str(r.get("teach") or "")
        price = teach and (pricer.sells(teach) if stock.get(teach) else pricer.costs(teach))
        if not price:
            continue            # learnt from a trainer, or the recipe's price is unknown: no telling whether it pays
        even = -(-int(price) // int(markup))
        if even > stock.get(item, 0) // per:
            continue            # the stock does not cover the crafts that pay for the recipe
        prof, learn = names.get(str(r.get("skill"))), r.get("learn") or 0
        learners = sorted(((char_skill(c, prof), k) for k, c in chars.items() if char_skill(c, prof) is not None
                           and learn <= char_skill(c, prof) + LEARN_SOON), reverse=True)
        if learners:
            who = learners[0][1]
            name = "" if who == key else ", " + (chars[who].get("name") or who)
            return dict(amount, d="keep", why=why + "; nobody knows the recipe yet, %s could learn it; the recipe (%s) pays for itself after %d" % (
                chars[who].get("name") or who, coins(price), even),
                craft="Craft: %s (%s)%s%s, recipe %s, even after %d" % (product, gain, ", learn at %d" % learn if learn else "",
                                                                   name, coins(price), even))
    return None


def apply_recommendations():
    """Sets, changes and removes the automatic decisions of every character, when the game data, the notes, the
    priorities or the recipe list changed. Returns True when the notes were changed."""
    global RECS_SEEN, RECS_COUNT, REASONS
    with RECS_LOCK:
        game, cache = game_state(), (RECIPES.cache if RECIPES else {})
        db = game.db
        chars = db.get("chars") if db else None
        if not isinstance(chars, dict) or not isinstance(cache.get("items"), dict):
            return False        # without the recipe list nothing is known, so nothing is taken back either
        chars = {k: c for k, c in chars.items() if isinstance(k, str) and isinstance(c, dict)}

        def seen():
            return (game.version, notes_mtime(), json.dumps([TWINKS, PROF_ORDER], sort_keys=True), cache.get("version"))

        if seen() == RECS_SEEN:
            return False
        order, reasons = prof_order(), {}
        plan, cook, edible = food_plan(chars, cache, db)
        pricer, known, stock = Pricer(db, cache), known_recipes(chars, cache), {}
        for c in chars.values():
            for part in ("bags", "bank"):
                counts = c.get(part)
                for i, n in (counts.items() if isinstance(counts, dict) else []):
                    stock[str(i)] = stock.get(str(i), 0) + (n if isinstance(n, int) else 0)

        def work(notes):
            changes = []
            for key, c in chars.items():
                items, bucket = c.get("items"), notes["chars"].get(key) or {}
                recs = {}       # what the rules say for each carried item, also where the player decided
                for item, it in (items.items() if isinstance(items, dict) else []):
                    if isinstance(item, int) and isinstance(it, dict):
                        rec = recommend(chars, key, str(item), it, cache, order)
                        if not rec and not it.get("bound"):
                            rec = food_decision(key, str(item), it, plan, cook, chars, edible, db)
                            if not rec or rec["d"] in ("auction", "toss"):     # making it into something beats selling it
                                rec = craft_decision(chars, key, str(item), cache, pricer, known, stock) or rec
                        elif rec and rec.get("k") and (key, str(item)) in plan:
                            rec["k"] += plan[(key, str(item))]["need"]      # skill-ups and food both
                        if rec and rec.get("k") and rec["d"] in AMOUNT_DECISIONS:
                            rec["s"] = sale_decision(str(item), it, db) or ""
                        recs[str(item)] = rec
                # The rules' note ("n", the player's remark "r" is never touched): "Skill <profession>" for
                # skill-ups, and the food plan.
                for item in set(recs) | set(bucket):
                    note = bucket.get(item) if isinstance(bucket.get(item), dict) else {}
                    parts = ["Skill " + recs[item]["skill"]] if (recs.get(item) or {}).get("skill") else []
                    if (key, item) in plan:
                        parts.append(plan[(key, item)]["remark"])
                    if (recs.get(item) or {}).get("craft"):
                        parts.append(recs[item]["craft"])
                    want = "; ".join(parts)
                    if (note.get("n") or "") != want:
                        changes.append({"char": key, "id": item, "n": want})
                    food = food_lines(key, plan.get((key, item)), cook, chars)
                    if (note.get("f") or "") != food:
                        changes.append({"char": key, "id": item, "f": food})
                for item, it in (items.items() if isinstance(items, dict) else []):
                    if not (isinstance(item, int) and isinstance(it, dict)):
                        continue
                    item, note = str(item), bucket.get(str(item))
                    note = note if isinstance(note, dict) else {}
                    if note.get("a") == "off":
                        continue
                    if note.get("d") and note.get("a") != "auto":
                        # The player's own decision. The player only decides to get rid of something: where it is
                        # sold (Auction or Toss, also for the rest beyond an amount to keep) is the board's.
                        route, why = sale_quote(item, it, db)
                        if note["d"] in ("auction", "toss"):
                            reasons.setdefault(key, {})[item] = why
                            if route and route != note["d"]:
                                changes.append({"char": key, "id": item, "d": route})
                        elif note["d"] in AMOUNT_DECISIONS and note.get("k") and route and route != note.get("s"):
                            changes.append({"char": key, "id": item, "s": route})
                        continue
                    rec = recs.get(item)
                    d, t = (rec["d"], rec.get("t", "")) if rec else ("", "")
                    k = str(rec["k"]) if rec and rec.get("k") else ""
                    s = rec.get("s", "") if rec else ""
                    cr = rec.get("c", "") if rec else ""
                    if rec:
                        reasons.setdefault(key, {})[item] = rec["why"]
                    if (note.get("d") or "", note.get("t") or "", note.get("k") or "", note.get("s") or "",
                            note.get("c") or "") != (d, t, k, s, cr):
                        changes.append({"char": key, "id": item, "d": d, "t": t, "k": k, "s": s, "c": cr,
                                        "a": "auto" if d else ""})
                # an automatic decision on an item the character no longer has goes; a remark on it stays
                carried = set(str(i) for i in items) if isinstance(items, dict) else set()
                for item, note in bucket.items():
                    if isinstance(note, dict) and note.get("a") == "auto" and item not in carried:
                        changes.append({"char": key, "id": item, "d": "", "t": "", "k": "", "s": "", "c": "", "a": ""})
            return changes

        before = notes_mtime()
        try:
            merge_notes(work)
        except (OSError, ValueError) as error:
            print("Recommendations not saved: %s" % error)
            return False
        REASONS = reasons
        RECS_COUNT += 1
        RECS_SEEN = seen()
        return notes_mtime() != before


def watch_game():
    """Every two seconds: decisions changed in game and the recommendations, also while no page is open."""
    while True:
        time.sleep(2)
        try:
            take_ingame_edits()
            take_snapshot_events()
            apply_recommendations()
        except Exception as error:      # the thread must survive whatever a half-written file can throw
            print("Could not follow the game data: %s" % error)


# ---------- the stream ----------
# While the game runs, the addon writes records into the client's own log, <game>/Logs/General.log (see the addon's
# writer and docs/stream.md):  <date> <time>  [N][Lua] BagBoard/<protocol> <session> <seq> <type> <part>/<total> <JSON>
# The reader follows the file, the journal keeps every record, the store remembers what was read and keeps the
# newest observation of every unit and keyed fact, which game_state() merges with the snapshot.
STREAM_PROTOCOL = 1
STREAM_LINE = re.compile(rb"\[Lua\] BagBoard/(\d+) (.*)$")
SESSION_ID = r"\d+-[0-9a-f]+"              # a session's ID: "<start time>-<random hex>"
RECORD_TYPE = r"[a-z][a-z0-9_]*"            # a record's type
STREAM_RECORD = re.compile((r"^(%s) (\d+) (%s) (\d+)/(\d+) (.*)$" % (SESSION_ID, RECORD_TYPE)).encode("ascii"))
SESSION_NAME = re.compile(r"^%s$" % SESSION_ID)
TYPE_NAME = re.compile(r"^%s$" % RECORD_TYPE)
STREAM_STORE = os.path.join(DATA, "bagboard-stream.json")
STREAM_KEEP = 90 * 86400        # a session no record came from for this long is forgotten (the log is long gone)
STREAM_EVERY = 0.5              # seconds between two looks at the log
STREAM_PARTS = 1000             # parts of one record at most (1.6 MB)
STREAM_GAPS = 20                # gaps kept per session, and served at most
SESSION_START = re.compile(r"^(\d+)-")


def stamp_order(stamp):
    """Where an observation stamp {at, session, seq} stands: newest observation wins, by at (time() when the addon
    read the game), then the session by its start time, then seq. A session's ID begins with its start time, so its
    order is known also when its start record was never read; two sessions of the same second go by their IDs.
    A stamp without a session (a snapshot of an addon without stamps) comes before every session of its second."""
    stamp = stamp if isinstance(stamp, dict) else {}
    at, session, seq = stamp.get("at"), stamp.get("session"), stamp.get("seq")
    session = session if isinstance(session, str) else ""
    start = SESSION_START.match(session)
    return (at if is_number(at) else 0, int(start.group(1)) if start else 0, session,
            seq if isinstance(seq, int) and not isinstance(seq, bool) else 0)


def stamp_or_fallback(stamp, at, floor=True):
    """The stamp of a unit or fact in the snapshot: its own stamp, or the time its table was last read (at, the
    fallback field) for one without (an addon from before the stamps), before every session of that second; with
    floor also for a stamp older than at (an older addon rewrote the values but kept the stamp it does not write).
    None without either."""
    at = at if is_number(at) else None
    if isinstance(stamp, dict) and (at is None or not floor or stamp_order(stamp)[0] >= at):
        return stamp
    return {"at": at, "session": "", "seq": 0} if at is not None else None


def from_stream(value):
    """A payload value in the shape parse_saved() gives the same data from the snapshot: number keys are ints, a list
    or an empty object (the addon's JSON of an empty table) a ListTable."""
    if isinstance(value, list):
        return ListTable((i, from_stream(v)) for i, v in enumerate(value, 1))
    if isinstance(value, dict):
        if not value:
            return ListTable()
        return {number_key(k): from_stream(v) for k, v in value.items()}
    return value


class Merged:
    """BagBoardDB being merged: the snapshot, copied only along the paths written to."""

    def __init__(self, db):
        self.root = dict(db) if isinstance(db, dict) else {}
        self.copied = {id(self.root)}
        self.touched = False

    def node(self, path):
        """The table at path (keys from BagBoardDB down), copied before it is written to; made where missing."""
        node = self.root
        for key in path:
            child = node.get(key)
            if id(child) not in self.copied:
                child = dict(child) if isinstance(child, dict) else {}      # a ListTable written into by key: a table
                node[key] = child
                self.copied.add(id(child))
            node = child
        self.touched = True
        return node


class UnitKind:
    """A unit of a character: the fields of BagBoardDB.chars[character] that one reading sets (the addon's UNITS).
    A record of the type has c (the character), at and the fields. The newest reading replaces all of its fields;
    one it lacks is gone. In the snapshot the stamp is chars[character].stamps[type]; a character without one (an
    addon from before the stamps), or with one older than its field fallback (an older addon kept it from the saved
    file), counts as read at the fallback, before every session of that second."""

    def __init__(self, kind, fields, fallback="updated"):
        self.kind, self.fields, self.fallback = kind, tuple(fields), fallback

    def observations(self, data):
        """[(address, value)] of a record's payload: what it observed, and where."""
        c = data.get("c")
        if not (isinstance(c, str) and 0 < len(c) <= 100):
            return []
        return [([c], {f: data[f] for f in self.fields if f in data})]

    def snapshot_stamp(self, db, address):
        chars = db.get("chars") if isinstance(db, dict) else None
        char = chars.get(address[0]) if isinstance(chars, dict) else None
        if not isinstance(char, dict):
            return None
        stamps = char.get("stamps")
        # The addon sets the fallback field and the stamp in the same reading. A fallback newer than the stamp was
        # set by an older addon, which kept the stamp of an earlier one from the saved file.
        return stamp_or_fallback(stamps.get(self.kind) if isinstance(stamps, dict) else None, char.get(self.fallback))

    def put(self, merged, address, value, stamp):
        char = merged.node(["chars", address[0]])
        for field in self.fields:
            if field in value:
                char[field] = from_stream(value[field])
            else:
                char.pop(field, None)
        merged.node(["chars", address[0], "stamps"])[self.kind] = dict(stamp)


class FactKind:
    """A keyed fact: one key in maps of a table of BagBoardDB, for example a price, prices[house].p[item].
    container(payload) gives the path to that table (a list of keys, None for a payload to pass over); values maps
    payload fields to the maps of the table they go into. key(payload) gives the one key a record is about, and the
    payload's fields are its values; with key None a record is about many keys, its fields are maps of key to value
    (the table's own shape), and it names every key found in any of them, one observation each. The newest reading
    replaces the key in every one of those maps (where it lacks the field, the key goes from that map); other keys
    stay. In the snapshot the stamp is table[stamps][key]; without one the fallback table[fallback] (when the whole
    table was last read), before every session of that second; a key the snapshot has neither a stamp nor a value
    for was not read there, so the stream's copy stays (a price only another client read). With floor, a stamp
    older than the fallback counts as the fallback too (an older addon that rewrites the table's values but keeps the
    stamps it does not write); without, the table keeps keys not read again with their own older stamps. With newest,
    that field of the merged table is set to the newest stamp's at merged into it (the page's "as of")."""

    def __init__(self, kind, container, key, values, stamps="stamps", fallback="at", floor=True, newest=None):
        self.kind, self.container, self.key, self.values = kind, container, key, dict(values)
        self.stamps, self.fallback, self.floor, self.newest = stamps, fallback, floor, newest

    def observations(self, data):
        path = self.container(data)
        if not path:
            return []
        if self.key is not None:
            key = self.key(data)
            if not isinstance(key, (int, str)) or isinstance(key, bool):
                return []
            return [(list(path) + [key], {f: data[f] for f in self.values if f in data})]
        maps = {f: data[f] for f in self.values if isinstance(data.get(f), dict)}
        keys = sorted({k for m in maps.values() for k in m})
        return [(list(path) + [number_key(k)], {f: m[k] for f, m in maps.items() if k in m}) for k in keys]

    def snapshot_stamp(self, db, address):
        node = db
        for part in address[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            return None
        stamps = node.get(self.stamps)
        stamp = stamps.get(address[-1]) if isinstance(stamps, dict) else None
        if stamp is None and not any(isinstance(node.get(name), dict) and address[-1] in node[name]
                                     for name in self.values.values()):
            return None     # the snapshot has nothing of this key: it did not read it (another client did)
        return stamp_or_fallback(stamp, node.get(self.fallback), self.floor)

    def put(self, merged, address, value, stamp):
        path, key = address[:-1], address[-1]
        for field, name in self.values.items():
            table = merged.node(path + [name])
            if field in value:
                table[key] = from_stream(value[field])
            else:
                table.pop(key, None)
        merged.node(path + [self.stamps])[key] = dict(stamp)
        if self.newest:
            table, at = merged.node(path), stamp.get("at")
            have = table.get(self.newest)
            if is_number(at) and not (is_number(have) and have >= at):
                table[self.newest] = at


# The record types that carry state, merged with the snapshot by game_state(): adding one is an entry here (and
# the addon's side, see docs/stream.md). Record types not listed are journaled only.
KINDS = {kind.kind: kind for kind in (
    UnitKind("char", ("name", "realm", "class", "classFile", "race", "faction", "locale", "ruleset", "region", "bags",
                      "slots", "free", "equipped", "items", "questLog", "skills", "talents", "level", "money", "questie",
                      "auctionator", "addonVersion", "addonBuild", "updated")),
    UnitKind("bank", ("bank", "bankSlots", "bankFree", "bankUpdated", "bankItems"), fallback="bankUpdated"),
    # Prices of one auction house (priceKey() in the addon): h the house, p, age and v maps of item to auction price,
    # days since Auctionator saw it and merchant price, as in BagBoardDB.prices[house]; one record names many items.
    FactKind("price", lambda d: ["prices", d["h"]] if isinstance(d.get("h"), str) and len(d["h"]) <= 100 else None,
             None, {"p": "p", "age": "age", "v": "v"}, floor=False, newest="at"),
)}


def merge_state(db, latest):
    """The current state: the snapshot db (BagBoardDB as parse_saved() reads it, or None) merged with the stream's
    newest observations (Stream.latest()), unit by unit and fact by fact, the newest observation winning. Returns
    (the merged db or None, [(store key, entry)] the snapshot has caught up with). db itself is not changed."""
    merged, stale, chars = Merged(db), [], set()
    for key, entry in sorted(latest.items()):
        kind = KINDS.get(entry.get("type"))
        if not kind:
            continue
        stamp = {"at": entry.get("at"), "session": entry.get("session"), "seq": entry.get("seq")}
        have = kind.snapshot_stamp(db, entry["addr"]) if isinstance(db, dict) else None
        if have is not None and stamp_order(have) >= stamp_order(stamp):
            stale.append((key, entry))      # equal: the same reading; older: the snapshot has a newer one
            continue
        kind.put(merged, entry["addr"], entry["value"], stamp)
        if isinstance(kind, UnitKind):
            chars.add(entry["addr"][0])
    for c in sorted(chars):
        describe_carried(merged, c)
    return (merged.root if isinstance(db, dict) or merged.touched else None), stale


def describe_carried(merged, c):
    """After the stream changed a unit of character c: its items describe exactly what bags, bank and equipped hold,
    as the addon's scan makes them. The char unit's items describe the bank as the addon last knew it; a newer bank
    unit (a visit to the bank whose snapshot was lost) brings its own descriptions (bankItems)."""
    char = merged.node(["chars", c])
    items, bank_items = char.get("items"), char.get("bankItems")
    items = items if isinstance(items, dict) else {}
    bank_items = bank_items if isinstance(bank_items, dict) else {}
    held = set()
    for field in ("bags", "bank", "equipped"):
        if isinstance(char.get(field), dict):
            held.update(char[field])
    described = {i: items[i] if i in items else bank_items[i] for i in held if i in items or i in bank_items}
    if described != items:
        char["items"] = described


def journal_file(when):
    """The journal: one JSON line per record, a file per month of reading. Never published, never sent anywhere."""
    return os.path.join(DATA, "bagboard-journal-%s.jsonl" % time.strftime("%Y-%m", time.localtime(when)))


class Stream:
    """Follows General.log and takes the addon's records over.

    Reader: only complete lines (ending in "\\n" or "\\r\\n"); every line without the addon's prefix (the client's own,
    other addons', the padding) is left alone. The file starts over at every game start: when it is shorter than
    the place read up to, or its first line changed, it is read from the beginning. At the helper's start the whole
    file is read; the store says which records are known already. A record in several parts is put together by
    session and seq; parts of one that stays incomplete are dropped when its session ends or the file starts over.
    Store (bagboard-stream.json): {"version": 1, "sessions": {session: {char, seq (highest seen), read, start,
    addon, build, end, last, gaps}}, "latest": {key: {type, addr, at, session, seq, value}}, "journal": {file,
    size}}: per unit or fact (KINDS; key is the JSON of [type] + addr) the newest observation the stream brought,
    until the snapshot has one as new (forget()); journal: how long the journal was when the store was saved. It
    survives restarts of the helper and of the game.
    Journal: every record not seen before (by session and seq), with the time it was read. Lines the journal got
    after the store was last saved (a helper stopped in between) name records that are read again from the log but
    not journaled again (self.journaled).
    Records: start and end (session control), edit (a decision changed in game, into the notes at once), the KINDS
    (into the store). Other types are journaled and otherwise left alone; other protocol versions are skipped."""

    def __init__(self):
        self.lock = threading.Lock()            # one look at the log at a time
        self.state_lock = threading.Lock()      # the store; held only briefly, never while taking another lock
        self.path, self.pos, self.head = None, 0, b""
        self.parts = {}                         # (session, seq) -> {type, total, pieces: {part: bytes}}
        self.generation = 0                     # goes up whenever latest changes
        self.store = self.load()
        self.journaled = self.journaled_since_save()    # (session, seq) in the journal but not in the store
        self.events_journaled = None            # (session, seq) of every event in the journal; read when first needed
        self.logged = set()                     # the sessions with lines in the log as it is now (since its start)

    @staticmethod
    def load():
        try:
            with open(STREAM_STORE, "r", encoding="utf-8") as f:
                store = json.load(f)
            if isinstance(store, dict) and store.get("version") == 1 and isinstance(store.get("sessions"), dict):
                if not isinstance(store.get("latest"), dict):
                    store["latest"] = {}
                return store
        except (OSError, ValueError):
            pass
        return {"version": 1, "sessions": {}, "latest": {}}

    def journaled_since_save(self):
        """The records (session, seq) of the journal lines written after the store was last saved."""
        mark = self.store.get("journal")
        found = set()
        if not (isinstance(mark, dict) and isinstance(mark.get("file"), str) and isinstance(mark.get("size"), int)):
            return found
        try:
            with open(os.path.join(DATA, os.path.basename(mark["file"])), "rb") as f:
                f.seek(mark["size"])
                tail = f.read()
        except OSError:
            return found
        for line in tail.split(b"\n"):
            try:
                record = json.loads(line.decode("utf-8"))
                found.add((record["session"], record["seq"]))
            except (ValueError, TypeError, KeyError):
                pass                # an unfinished line
        return found

    def save(self, now):
        """Writes the store; call it holding state_lock."""
        sessions = self.store["sessions"]
        for key in [k for k, v in sessions.items() if now - v.get("read", 0) > STREAM_KEEP]:
            del sessions[key]
        os.makedirs(DATA, exist_ok=True)
        write_json(STREAM_STORE, self.store, indent=1)

    def event_keys(self):
        """(session, seq) of every event in the journal, whichever way it came (log or snapshot): an event is
        journaled once by its own session and seq, not by the session's highest seq, so that the snapshot fills in
        exactly the events the log did not bring. Read from the journal once, then kept up to date by journal()."""
        if self.events_journaled is None:
            self.events_journaled = {(e["session"], e["seq"]) for e in EVENTS.all()}
        return self.events_journaled

    def journal(self, records, now):
        """Appends the records not journaled yet to the journal (an event also not when the journal has it already,
        from the snapshot or the log); returns (file name, its size after), or raises OSError with the journal as it
        was before. A record with "from" (snapshot) carries it into its line."""
        path = journal_file(now)
        os.makedirs(DATA, exist_ok=True)
        events = self.event_keys()
        added = set()
        with open(path, "a", encoding="utf-8") as f:
            start = f.tell()
            try:
                for r in records:
                    key = (r["session"], r["seq"])
                    if key in self.journaled:
                        continue
                    if is_event(r["type"]):
                        if key in events or key in added:
                            continue
                        added.add(key)
                    line = {"read": round(r["read"], 3), "session": r["session"], "seq": r["seq"],
                            "type": r["type"], "char": r["char"], "at": r["at"], "data": r["data"]}
                    if r.get("from"):
                        line["from"] = r["from"]
                    f.write(json.dumps(line, ensure_ascii=False) + "\n")
                f.flush()
                events.update(added)
                return os.path.basename(path), f.tell()
            except OSError:
                try:
                    f.truncate(start)
                except OSError:
                    pass
                raise

    def sessions(self):
        """A copy of the sessions the store keeps: {session: {char, seq, read, at, start, end, ...}}."""
        with self.state_lock:
            return json.loads(json.dumps(self.store["sessions"]))

    def in_log(self):
        """The sessions with lines in the log since its last start (a game start empties it): only those can still
        be playing. Known once the helper has read the log; a session of an earlier game start is not among them."""
        with self.state_lock:
            return set(self.logged)

    def latest(self):
        """(generation, {key: entry}): the newest observation per unit and fact; entries are never changed in place."""
        with self.state_lock:
            return self.generation, dict(self.store["latest"])

    def forget(self, entries):
        """Drops entries (from latest()) the snapshot has caught up with, unless a newer one came meanwhile."""
        with self.state_lock:
            latest, gone = self.store["latest"], 0
            for key, entry in entries:
                if latest.get(key) is entry:
                    del latest[key]
                    gone += 1
            if gone:
                self.save(time.time())

    def read_lines(self):
        """The complete lines added to the log since the last look, the place read up to before them, and whether the
        file started over."""
        path = os.path.join(GAME, "Logs", "General.log") if GAME else None
        restarted = False
        if path != self.path:
            self.path, self.pos, self.head, restarted = path, 0, b"", True
        before = self.pos
        if not path:
            return [], before, restarted
        try:
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < self.pos or (self.head and f.read(len(self.head)) != self.head):
                    self.pos, self.head, before = 0, b"", 0        # a new game start emptied the file
                    restarted = True
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return [], before, restarted
        end = data.rfind(b"\n")
        if end < 0:
            return [], before, restarted
        if not self.head and self.pos == 0:
            first = data.find(b"\n")
            self.head = data[:min(first + 1, 256)]
        self.pos += end + 1
        return data[:end + 1].split(b"\n")[:-1], before, restarted

    @staticmethod
    def parse(line):
        """A part of a record of the addon, (session, seq, type, part, total, payload bytes), or None for any other line."""
        m = STREAM_LINE.search(line.rstrip(b"\r"))
        if not m or int(m.group(1)) != STREAM_PROTOCOL:
            return None
        r = STREAM_RECORD.match(m.group(2))
        if not r:
            return None
        part, total = int(r.group(4)), int(r.group(5))
        if not 1 <= part <= total <= STREAM_PARTS:
            return None
        return r.group(1).decode("ascii"), int(r.group(2)), r.group(3).decode("ascii"), part, total, r.group(6)

    def assemble(self, piece):
        """The record a part completes: {session, seq, type, char, at, data}, or None (more parts to come, not JSON)."""
        session, seq, kind, part, total, text = piece
        if total > 1:
            held = self.parts.get((session, seq))
            if not held or (held["type"], held["total"]) != (kind, total):
                held = self.parts[(session, seq)] = {"type": kind, "total": total, "pieces": {}}
            held["pieces"][part] = text
            if len(held["pieces"]) < total:
                return None
            del self.parts[(session, seq)]
            text = b"".join(held["pieces"][i] for i in range(1, total + 1))
        try:
            data = json.loads(text.decode("utf-8"))
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        return {"session": session, "seq": seq, "type": kind, "char": data.get("c"), "at": data.get("at"), "data": data}

    @staticmethod
    def check_gap(session, record, now):
        """Notes a gap in a session: the record names the seq of the record written before it in the session
        (prev); when that is not the last one read of the session, lines were lost in between. A seq that never
        appears is no gap by itself: every reading counts, also one replaced before it was written. Records
        without prev (addon 0.12.0) are not checked."""
        prev, last = record["data"].get("prev"), session.get("seq", 0)
        if not isinstance(prev, int) or isinstance(prev, bool) or prev <= last:
            return
        gaps = session.setdefault("gaps", [])
        gaps.append({"after": last, "before": record["seq"], "at": record["at"], "read": round(now, 3)})
        del gaps[:-STREAM_GAPS]
        print("Stream: lines lost in session %s (%s): records after %d up to %d were written but not read."
              % (record["session"], record["char"], last, prev))

    def state(self, snapshot=None):
        """What the page shows about the stream (GET /mtime): the last record read (read: when the helper read
        it, at: when the addon read the game, its session and character; None before any), and the gaps of the
        sessions kept, newest last; a gap is healed once a later whole reading of the session's character came
        (healed in the store, set by poll()), or once the snapshot (BagBoardDB as read) ends with a reading at or
        after it, because the snapshot holds every unit and fact as of then."""
        with self.state_lock:
            sessions = json.loads(json.dumps(self.store["sessions"]))
        # The last record: read last, and of those read in the same look the one the addon read last.
        last = max(sessions.items(), key=lambda kv: (kv[1].get("read", 0), stamp_order(dict(kv[1], session=kv[0]))),
                   default=None)
        ends = {"session": snapshot.get("session"), "seq": snapshot.get("seq")} if isinstance(snapshot, dict) else None
        gaps = []
        for name, session in sessions.items():
            for gap in session.get("gaps") or []:
                healed = bool(gap.get("healed")) or bool(ends and ends["session"]) and \
                    stamp_order(dict(ends, at=0)) >= stamp_order({"at": 0, "session": name, "seq": gap["before"]})
                gaps.append(dict(gap, session=name, char=session.get("char"), healed=healed))
        gaps.sort(key=lambda g: g.get("read", 0))
        return {"read": last[1].get("read") if last else None, "at": last[1].get("at") if last else None,
                "session": last[0] if last else None, "char": last[1].get("char") if last else None,
                "gaps": gaps[-STREAM_GAPS:]}

    @staticmethod
    def heal_gaps(session, record):
        """A whole reading of the session's character (a char unit) after a gap puts right whatever of it the lost
        lines held. Lost bank units, prices and edits are not put right by it: those come with their next reading or
        the snapshot (BagBoardDB.edits holds the edits until the helper took them over)."""
        if record["type"] != "char" or record["char"] != session.get("char"):
            return
        for gap in session.get("gaps") or []:
            if record["seq"] > gap["before"]:
                gap["healed"] = True

    def poll(self):
        """Reads what is new in the log and takes it over. Returns the number of new records.
        Every step can be repeated: a record is applied to latest by its stamp, an edit is taken once per (session,
        seq) (take_edits()), a journal line once (self.journaled), so a helper stopped between the steps reads the
        same lines again at its start without doubling anything. When a step fails, the lines are read again at the
        next look."""
        with self.lock:
            lines, before, restarted = self.read_lines()
            if restarted:
                self.parts.clear()
            pieces = [p for p in map(self.parse, lines) if p]
            with self.state_lock:
                self.logged = (set() if restarted else self.logged) | {p[0] for p in pieces}
            now = time.time()
            with self.state_lock:
                sessions = json.loads(json.dumps(self.store["sessions"]))     # changed only once all is taken over
                latest = dict(self.store["latest"])
            fresh, newer = [], {}
            for piece in pieces:
                known = sessions.get(piece[0])
                if known and piece[1] <= known.get("seq", 0):
                    continue
                record = self.assemble(piece)
                if not record:
                    continue
                session = sessions.setdefault(record["session"], {})
                self.check_gap(session, record, now)
                session.update(seq=record["seq"], read=now, at=record["at"])
                if isinstance(record["char"], str):
                    session["char"] = record["char"]
                self.heal_gaps(session, record)
                if record["type"] == "start":
                    session.update(start=record["at"], addon=record["data"].get("v"), build=record["data"].get("b"))
                elif record["type"] == "end":
                    session.update(end=record["seq"], last=record["data"].get("last"))
                    for held in [k for k in self.parts if k[0] == record["session"]]:
                        del self.parts[held]        # parts of a record that stayed incomplete
                kind = KINDS.get(record["type"])
                if kind and is_number(record["at"]):
                    for address, value in kind.observations(record["data"]):
                        key = json.dumps([record["type"]] + address, ensure_ascii=False)
                        entry = {"type": record["type"], "addr": address, "at": record["at"],
                                 "session": record["session"], "seq": record["seq"], "value": value}
                        have = newer.get(key) or latest.get(key)
                        if not have or stamp_order(entry) > stamp_order(have):
                            newer[key] = entry
                fresh.append(dict(record, read=now))
            if not fresh:
                return 0
            edits = [(r["at"], r["char"], r["data"].get("id"), r["data"].get("d"), r["session"], r["seq"])
                     for r in fresh if r["type"] == "edit"]
            if edits:
                with INGAME_LOCK:
                    if take_edits(edits, same_second=True) is None:
                        self.pos = before       # the notes could not be written: read these lines again
                        return 0
            try:
                journal = self.journal(fresh, now)
            except OSError as error:
                print("Could not write the journal: %s" % error)
                self.pos = before               # read these lines again at the next look
                return 0
            with self.state_lock:
                self.store["sessions"] = sessions
                self.store["journal"] = {"file": journal[0], "size": journal[1]}
                current = self.store["latest"]
                for key, entry in newer.items():
                    if key not in current or stamp_order(entry) > stamp_order(current[key]):
                        current[key] = entry
                if newer:
                    self.generation += 1
                self.save(now)
                self.journaled = set()          # the store knows them all now
            return len(fresh)

    def take_snapshot_events(self, db):
        """Journals the events of the snapshot (BagBoardDB.events, the addon's newest EVENTS_KEPT, each with its
        session and seq) that the journal does not have yet, marked "from": "snapshot": a session played while the
        helper was not running arrives whole, one partly read from the log gets the rest. The sessions of the store
        are left alone (the log reader's gap check and highest seq stay its own). Returns the number journaled, or
        None when the journal could not be written (to be tried again)."""
        events = db.get("events") if isinstance(db, dict) else None
        if not isinstance(events, dict):
            return 0
        with self.lock:
            now = time.time()
            known, fresh = self.event_keys(), []
            for index in sorted(k for k in events if isinstance(k, int)):
                record = snapshot_event(events[index], now)
                if record and (record["session"], record["seq"]) not in known:
                    fresh.append(record)
            if not fresh:
                return 0
            try:
                self.journal(fresh, now)    # the store's journal mark stays: event_keys() reads the journal itself
            except OSError as error:
                print("Could not write the journal: %s" % error)
                return None
            return len(fresh)


def snapshot_event(entry, now):
    """One entry of BagBoardDB.events ({session, seq, type, data}) as a record the journal takes, as if read from
    the log, or None when it is not an event."""
    if not isinstance(entry, dict):
        return None
    session, seq, kind, data = entry.get("session"), entry.get("seq"), entry.get("type"), entry.get("data")
    if not (isinstance(session, str) and SESSION_NAME.match(session) and isinstance(seq, int)
            and not isinstance(seq, bool) and isinstance(kind, str) and TYPE_NAME.match(kind) and is_event(kind)
            and isinstance(data, dict)):
        return None
    data = page_shape(data, stream=True)
    return {"session": session, "seq": seq, "type": kind, "char": data.get("c"), "at": data.get("at"),
            "data": data, "read": now, "from": "snapshot"}


SNAPSHOT_EVENTS_SEEN = None     # the snapshot whose events were last taken over (read_snapshot()'s stamp)


def take_snapshot_events():
    """The events of the saved file into the journal, once per change of the file (Stream.take_snapshot_events())."""
    global SNAPSHOT_EVENTS_SEEN
    if not STREAM:
        return 0
    game = game_state()
    stamp = game.stamp[0] if game.stamp else None
    if stamp is None or stamp == SNAPSHOT_EVENTS_SEEN:
        return 0
    taken = STREAM.take_snapshot_events(game.snapshot)
    if taken is not None:
        SNAPSHOT_EVENTS_SEEN = stamp
    return taken or 0


def watch_stream():
    """Looks at the game's log twice a second."""
    while True:
        time.sleep(STREAM_EVERY)
        try:
            STREAM.poll()
        except Exception as error:      # the thread must survive whatever a half-written file can throw
            print("Could not follow the game's log: %s" % error)


def wago(path):
    request = urllib.request.Request(WAGO + path, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read().decode("utf-8-sig", errors="replace")


def wago_table(name, version, locale=None):
    text = wago("/db2/%s/csv?version=%s%s" % (name, version, "&locale=" + locale if locale else ""))
    return csv.DictReader(io.StringIO(text))


def build_recipes(version):
    """Downloads ten client tables once and turns them into: item id -> the recipes that use it.
    Each recipe also names the item it makes, so that the page can follow an item one step further, and the skill
    at which it can be learned where the tables say so (learn). Also: the items that need a skill only some classes
    can learn (needs), the crates that are filled for Merchant's Favor (crates) and the writs that pay reputation (writs)."""
    # Categories 11 and 9 are the professions and secondary skills; class spells with reagents are left out.
    lines = {int(r["ID"]): (r["DisplayName_lang"], int(r["ParentSkillLineID"] or 0))
             for r in wago_table("SkillLine", version, RECIPE_LOCALE)
             if r["CategoryID"] in ("9", "11") and "[DNT]" not in r["DisplayName_lang"]}
    reagents = {}
    for r in wago_table("SpellReagents", version):
        used = [(int(r["Reagent_%d" % i]), int(r["ReagentCount_%d" % i])) for i in range(8)]
        reagents[int(r["SpellID"])] = [(item, count) for item, count in used if item > 0]
    abilities = list(wago_table("SkillLineAbility", version))
    wanted = {int(r["Spell"]) for r in abilities if reagents.get(int(r["Spell"]))}
    names = {int(r["ID"]): r["Name_lang"] for r in wago_table("SpellName", version, RECIPE_LOCALE) if int(r["ID"]) in wanted}
    english = {int(r["ID"]): r["Name_lang"] for r in wago_table("SpellName", version, RECIPE_ENGLISH) if int(r["ID"]) in wanted}
    lines_en = {int(r["ID"]): r["DisplayName_lang"] for r in wago_table("SkillLine", version, RECIPE_ENGLISH)}
    makes, yields = {}, {}                  # spell -> the item it creates (spell effect 24), and how many
    spell_effects = list(wago_table("SpellEffect", version))
    for r in spell_effects:
        spell, item = int(r["SpellID"]), int(r["EffectItemType"] or 0)
        if spell in wanted and r["Effect"] == "24" and item > 0 and spell not in makes:
            makes[spell] = item
            yields[spell] = max(1, int(float(r.get("EffectBasePointsF") or 0)))      # 0 means one
    items, skills, skills_en, seen = {}, {}, {}, set()
    for r in abilities:
        spell, line = int(r["Spell"]), int(r["SkillLine"])
        if spell not in wanted or line not in lines:
            continue
        if lines[line][1] in lines:
            line = lines[line][1]           # a sub-line of a profession counts as the profession
        if (spell, line) in seen:
            continue
        seen.add((spell, line))
        skills[str(line)] = lines[line][0]
        skills_en[str(line)] = lines_en.get(line) or lines[line][0]
        recipe = {"id": spell, "name": names.get(spell) or english.get(spell) or "Spell %d" % spell,
                  "en": english.get(spell) or "", "skill": line,
                  "yellow": int(r["TrivialSkillLineRankLow"]),
                  "grey": int(r["TrivialSkillLineRankHigh"])}
        if r.get("AcquireMethod") == "1":
            recipe["learn"] = 1             # comes with the profession
        if spell in makes:
            recipe["makes"] = makes[spell]
            if yields[spell] > 1:
                recipe["n"] = yields[spell]
        for item, count in reagents[spell]:
            items.setdefault(str(item), []).append(dict(recipe, qty=count))
    if not items:
        raise ValueError("the tables contain no recipes")
    # Names of the made items that are materials themselves; only those can lead on to another recipe.
    onward = {item for item in makes.values() if str(item) in items}
    sparse = list(wago_table("ItemSparse", version, RECIPE_LOCALE))
    # The skill at which a recipe can be learned: MinSkillLineRank is 1 everywhere, but a recipe taught by an item
    # (Rezept, Muster, Pläne ...) has the item's RequiredSkillRank. Trainer recipes are on the game's servers only.
    try:
        item_effects = list(wago_table("ItemEffect", version))
        item_links = list(wago_table("ItemXItemEffect", version))
    except (OSError, ValueError) as e:
        print("No learn skills for recipes and no crates: %s" % e)
        item_effects = item_links = None
    learn, teach = recipe_learn_ranks(sparse, lines, seen, item_effects, item_links)
    for entries in items.values():
        for recipe in entries:
            if recipe["id"] in learn and "learn" not in recipe:
                recipe["learn"] = learn[recipe["id"]]
            if recipe["id"] in teach:
                recipe["teach"] = teach[recipe["id"]]       # the item that teaches it (Rezept, Muster, Pläne ...)
    made = {str(r["ID"]): r["Display_lang"] for r in sparse if int(r["ID"]) in onward and r["Display_lang"]}
    # Every recipe's materials, and for every material and product: name, quality, whether it cannot be traded
    # (binds when picked up, or a quest item) and what a merchant pays. For the prices on the page.
    used = {spell for spell, _ in seen}
    recipe_reagents = {str(spell): [[item, count] for item, count in reagents[spell]] for spell in used}
    priced = {item for spell in used for item, _ in reagents[spell]} | {makes[spell] for spell in used if spell in makes}
    priced |= {teach[spell] for spell in used if spell in teach}
    try:
        crates = build_crates(version, sparse, spell_effects, item_effects, item_links, items) if item_effects else {}
    except (OSError, ValueError, KeyError) as e:
        print("No crates: %s" % e)
        crates = {}
    priced |= {int(c) for c in crates} | {o[0] for c in crates.values() for o in c["options"] if o[0]}
    product_skill = {}
    for spell, line in sorted(seen):
        if spell in makes:
            product_skill.setdefault(makes[spell], line)
    writs, sealed = build_writs(sparse, product_skill)
    try:
        food = build_food(sparse, spell_effects, item_effects, item_links, set(makes.values())) if item_effects else {}
    except (ValueError, KeyError) as e:
        print("No food buffs: %s" % e)
        food = {}
    priced |= {int(w) for w in writs} | {w["item"] for w in writs.values() if w["item"]} | set(sealed.values())
    info = {str(r["ID"]): [r["Display_lang"], int(r.get("OverallQualityID") or 0), 1 if r.get("Bonding") in ("1", "4") else 0,
                           int(r.get("SellPrice") or 0)]
            for r in sparse if int(r["ID"]) in priced and r["Display_lang"]}
    # Skills only some classes can learn: their class mask leaves out a class that other skills have.
    masks = {}
    for r in wago_table("SkillRaceClassInfo", version):
        line, mask = int(r["SkillID"]), int(r["ClassMask"] or 0)
        if line in lines:
            masks[line] = masks.get(line, 0) | mask if mask > 0 and masks.get(line, 0) >= 0 else -1    # -1: every class
    everyone = 0
    for mask in masks.values():
        everyone |= max(mask, 0)
    needs = {}                              # item -> the class skill it needs, rank and class mask
    for r in sparse:
        line = int(r.get("RequiredSkill") or 0)
        if lines.get(line, ("", 0))[1] in lines:
            line = lines[line][1]
        mask = masks.get(line, -1)
        if 0 < mask != everyone:
            needs[str(r["ID"])] = {"skill": line, "rank": int(r.get("RequiredSkillRank") or 0), "classes": mask}
            skills.setdefault(str(line), lines[line][0])
            skills_en.setdefault(str(line), lines_en.get(line) or lines[line][0])
    now = int(time.time())
    return {"format": RECIPE_FORMAT, "made": made, "version": version, "product": WAGO_PRODUCT, "locale": RECIPE_LOCALE, "source": WAGO,
            "fetched": now, "checked": now, "recipes": len(seen), "skills": skills, "skillsEn": skills_en, "items": items,
            "needs": needs, "reagents": recipe_reagents, "info": info, "crates": crates,
            "writs": writs, "sealed": {str(t): i for t, i in sealed.items()}, "food": food}


def recipe_learn_ranks(sparse, lines, recipes, item_effects, item_links):
    """({spell: the lowest RequiredSkillRank of the items that teach it}, {spell: that item's ID}), counting only items
    that need the recipe's own profession, tradeable ones first for the item. recipes: (spell, profession) pairs.
    Both empty when the item tables are missing (None), so that the rest of the recipe list still works."""
    if item_effects is None or item_links is None:
        return {}, {}
    bound = {r["ID"] for r in sparse if r.get("Bonding") in ("1", "4")}
    fold = lambda line: lines[line][1] if lines.get(line, ("", 0))[1] in lines else line
    skill_of = {}
    for r in sparse:
        line, rank = int(r.get("RequiredSkill") or 0), int(r.get("RequiredSkillRank") or 0)
        if line and rank > 0:
            skill_of[r["ID"]] = (fold(line), rank)
    effects = {r["ID"]: int(r["SpellID"] or 0) for r in item_effects}
    taught = {}
    for r in item_links:
        spell, item = effects.get(r["ItemEffectID"]), skill_of.get(r["ItemID"])
        if item and spell:
            taught.setdefault(spell, []).append(item + (int(r["ItemID"]),))
    learn, teach = {}, {}
    for spell, skill in recipes:
        items = sorted((str(i) in bound, rank, i) for line, rank, i in taught.get(spell, []) if line == skill)
        if items:
            learn[spell] = min(rank for _, rank, _ in items)
            teach[spell] = items[0][2]
    return learn, teach


def name_words(text):
    """A name as lowercase words without accents and apostrophes, for matching German names in other forms."""
    return unicodedata.normalize("NFKD", text.lower().replace("'", "")).encode("ascii", "ignore").decode().split()


def same_word(a, b):
    """The same word in another form: "Bälge" and "Balg", "große" and "Großer", "Kupferrohre" and "Kupferrohr"."""
    n = max(3, min(len(a), len(b)) - 2)
    return a[:n] == b[:n] and abs(len(a) - len(b)) <= 2


def build_crates(version, sparse, spell_effects, item_effects, item_links, materials):
    """The Abgefangene Kisten (waylaid crates): items whose use fills them with one package of a list, for a delivery
    that pays Merchant's Favor. The list is only in the use spell's tooltip text ("- $M3 Leinenstoff", $M3 being the amount
    in the spell's third effect), so the package names are matched to items by their words (materials of recipes first).
    crate ID -> {name, tier (1 Lehrling to 4 Fachmann, 0 unknown), quality, options: [[item ID or 0, count, name]]}."""
    effects = {r["ID"]: int(r["SpellID"] or 0) for r in item_effects}
    use = {}
    for r in item_links:
        spell = effects.get(r["ItemEffectID"])
        if spell:
            use.setdefault(int(r["ItemID"]), spell)
    texts = {int(r["ID"]): r["Description_lang"] for r in wago_table("Spell", version, RECIPE_LOCALE) if "$M" in (r.get("Description_lang") or "")}
    rows = {int(r["ID"]): r for r in sparse}
    found = {}
    for item, spell in use.items():
        lines = PACKAGE_LINE.findall(texts.get(spell, ""))
        if lines and item in rows:
            found[item] = (spell, lines)
    if not found:
        return {}
    spells = {spell for spell, _ in found.values()}
    amount = {}
    for r in spell_effects:
        spell = int(r["SpellID"])
        if spell in spells:
            amount[(spell, int(r["EffectIndex"] or 0) + 1)] = int(float(r.get("EffectBasePointsF") or 0))
    by_words = {}
    for r in sparse:
        if r["Display_lang"] and r.get("Bonding") not in ("1", "4"):
            words = name_words(r["Display_lang"])
            by_words.setdefault(len(words), []).append((words, int(r["ID"])))

    def item_for(name):
        words = name_words(name)
        if " ".join(words) in CRATE_ALIASES:
            return CRATE_ALIASES[" ".join(words)]
        hits = [i for w, i in by_words.get(len(words), []) if all(same_word(a, b) for a, b in zip(words, w))]
        hits.sort(key=lambda i: (str(i) not in materials, i))
        return hits[0] if hits else 0

    crates = {}
    for item, (spell, lines) in sorted(found.items()):
        name = rows[item]["Display_lang"]
        tier = next((t for word, t in CRATE_TIERS if word in name.lower()), 0)
        options = [[item_for(text.strip()), amount.get((spell, int(n)), 0), text.strip()] for n, text in lines]
        crates[str(item)] = {"name": name, "tier": tier, "quality": int(rows[item].get("OverallQualityID") or 0), "options": options}
    return crates


def build_writs(sparse, product_skill):
    """The Handwerksverfügungen (craftsman's writs): items that start a quest and are named after the crafted item the
    customer wants. product_skill: crafted item -> its recipe's profession. Returns (writ ID -> {name, item, n, tier,
    quest}, tier -> sealed writ ID). The tier (2 Geselle, 3 Experte, 4 Fachmann) is not in the tables, but the writs
    come in three blocks of IDs, one per tier, each sorted by profession (45, 60 and 45 in build 1.60.1.71309, as the
    player guides count them): a new block starts where the first block's profession (Alchimie) comes round again. With
    another number of blocks the tier is guessed from the recipe's yellow skill instead (page)."""
    by_words, joined = {}, {}
    for r in sparse:
        if r["Display_lang"] and r.get("Bonding") not in ("1", "4"):
            words = name_words(r["Display_lang"])
            by_words.setdefault(len(words), []).append((words, int(r["ID"])))
            joined.setdefault("".join(words).replace("-", ""), []).append(int(r["ID"]))

    def item_for(name):          # crafted items first; "Gnomenuniversalfernbedienung" is "Gnomen-Universalfernbedienung"
        words = name_words(name)
        hits = joined.get("".join(words).replace("-", ""), []) + \
            [i for w, i in by_words.get(len(words), []) if all(same_word(a, b) for a, b in zip(words, w))]
        hits.sort(key=lambda i: (i not in product_skill, i))
        return hits[0] if hits else 0

    writs, sealed = {}, {}
    for r in sparse:
        name, item = r["Display_lang"] or "", int(r["ID"])
        prefix = next((p for p in WRIT_PREFIXES if name.startswith(p)), None)
        if prefix and int(r.get("StartQuestID") or 0):
            wanted = name[len(prefix):].strip()
            writs[item] = {"name": wanted, "item": WRIT_ALIASES.get(item) or item_for(wanted), "n": WRIT_COUNTS.get(item, 1),
                           "tier": 0, "quest": int(r["StartQuestID"])}
        elif name.lower().startswith("versiegelte verfügung des ") or (name.lower().startswith("sealed ") and name.lower().endswith("writ")):
            tier = next((t for word, t in CRATE_TIERS if word in name.lower()), 0)
            if tier:
                sealed[tier] = item
    blocks, first, last = 0, None, None
    for item in sorted(writs):
        skill = product_skill.get(writs[item]["item"])
        if skill is not None:
            if first is None:
                first = skill
            elif skill == first and last != first:
                blocks += 1
            last = skill
        writs[item]["block"] = blocks
    for w in writs.values():
        w["tier"] = w.pop("block") + 2 if blocks == 2 else 0
    return {str(i): w for i, w in writs.items()}, sealed


# The buff of a "Satt" (well fed) aura, by aura type of the client tables: 99 attack power (124, ranged attack power,
# comes with it and is left out), 13 spell damage (school mask 126: every magic school), 135 healing, 29 a primary
# stat (misc value 0 to 4), 30 a skill (misc value 356: fishing), 290 critical strike chance, 22 armour.
FOOD_AURAS = {"99": "ap", "135": "heal", "290": "crit"}
FOOD_STATS = ("str", "agi", "sta", "int", "spi")


def build_food(sparse, spell_effects, item_effects, item_links, products):
    """What eating a made item gives: item ID -> {"lvl": level needed, "stats": {"ap"|"spell"|"heal"|"str"|...: value}}.
    A food's use spell has a periodic trigger (aura 227) whose amount is the buff's size and whose triggered spell is
    the "Satt" aura that names the stat. Feasts (an object to sit at) have no such trigger and are left out."""
    effects = {}
    for r in spell_effects:
        effects.setdefault(r["SpellID"], []).append(r)
    spell_of = {r["ID"]: r["SpellID"] for r in item_effects}
    level = {int(r["ID"]): int(r.get("RequiredLevel") or 0) for r in sparse if int(r["ID"]) in products}
    food = {}
    for link in item_links:
        item = int(link["ItemID"] or 0)
        if item not in products:
            continue
        for e in effects.get(spell_of.get(link["ItemEffectID"]), []):
            if e["EffectAura"] != "227" or e["EffectTriggerSpell"] in ("", "0"):
                continue
            size = int(float(e["EffectBasePointsF"] or 0))
            stats = {}
            for buff in effects.get(e["EffectTriggerSpell"], []):
                aura, misc = buff["EffectAura"], int(buff["EffectMiscValue_0"] or 0)
                own = int(float(buff["EffectBasePointsF"] or 0))
                value = own if own > 1 else size
                if aura in FOOD_AURAS:
                    key = FOOD_AURAS[aura]
                elif aura == "13" and misc & 126 == 126:
                    key = "spell"
                elif aura == "29" and 0 <= misc < len(FOOD_STATS):
                    key = FOOD_STATS[misc]
                elif aura == "30" and misc == FISHING:
                    key = "fishing"
                elif aura == "22":
                    key = "armor"
                else:
                    continue
                stats[key] = max(stats.get(key, 0), value)
            if stats:
                food[str(item)] = {"lvl": level.get(item, 0), "stats": stats}
    return food


class Recipes:
    """The recipe list, kept in data/recipe-cache.json and downloaded again only for a new game build."""

    def __init__(self):
        self.lock = threading.Lock()
        self.error = None
        self.loading = False
        try:
            with open(RECIPE_CACHE, "r", encoding="utf-8") as f:
                self.cache = json.load(f)
            if not isinstance(self.cache.get("items"), dict) or self.cache.get("format") != RECIPE_FORMAT:
                self.cache = {}
        except (OSError, ValueError, AttributeError):
            self.cache = {}
        threading.Thread(target=self.work, daemon=True).start()

    def lookup(self, ids):
        with self.lock:
            cache = self.cache
            items = {str(i): {"recipes": cache["items"].get(str(i), [])} for i in ids} if cache else {}
            for i, need in (cache.get("needs") or {}).items():
                if i in items:      # the class skill the item itself needs, with the classes by name
                    items[i]["needs"] = dict(need, classes=mask_classes(need.get("classes") or 0))
            # One step further: what the recipes make, where that is a material of other recipes.
            made = {}
            for i in ids if cache else []:
                for r in items[str(i)]["recipes"]:
                    m = str(r.get("makes") or "")
                    if m and m != str(i) and m not in made and m in cache["items"]:
                        made[m] = {"name": cache.get("made", {}).get(m) or r["name"], "recipes": cache["items"][m]}
            # For prices: every listed recipe's materials, and name, quality, binding and merchant price of those
            # materials and of what the recipes make.
            reagents, info, every = {}, {}, cache.get("reagents") or {}
            for entry in list(items.values()) + list(made.values()):
                for r in entry["recipes"]:
                    spell = str(r["id"])
                    if spell in every and spell not in reagents:
                        reagents[spell] = every[spell]
            all_info = cache.get("info") or {}
            for spell, mats in reagents.items():
                for item, _ in mats:
                    if str(item) in all_info:
                        info[str(item)] = all_info[str(item)]
            for entry in list(items.values()) + list(made.values()):
                for r in entry["recipes"]:
                    m = str(r.get("makes") or "")
                    if m in all_info:
                        info[m] = all_info[m]
            bound = {}      # the skills only some classes can learn, for the Priority dialog
            for need in (cache.get("needs") or {}).values():
                bound[str(need.get("skill"))] = mask_classes(need.get("classes") or 0)
            return {"classSkills": bound, "items": items, "made": made, "reagents": reagents, "info": info, "pending": 1 if self.loading and not cache else 0, "error": self.error,
                    "skills": cache.get("skills", {}), "skillsEn": cache.get("skillsEn", {}), "version": cache.get("version"), "count": cache.get("recipes", 0)}

    def book(self):
        """Every recipe that makes an item, with all its materials, and the info of every material and product:
        the whole graph, for the page's Craft view, which follows chains of recipes as far as they go."""
        with self.lock:
            cache = self.cache
            reagents, recipes = cache.get("reagents") or {}, {}
            for entries in (cache.get("items") or {}).values():
                for r in entries:
                    spell = str(r["id"])
                    if r.get("makes") and spell not in recipes and spell in reagents:
                        recipes[spell] = {k: v for k, v in r.items() if k != "qty"}
                        recipes[spell]["reagents"] = reagents[spell]
            return {"version": cache.get("version"), "recipes": recipes, "info": cache.get("info") or {},
                    "skills": cache.get("skills", {}), "crates": cache.get("crates") or {},
                    "writs": cache.get("writs") or {}, "sealed": cache.get("sealed") or {}, "pending": 1 if self.loading and not cache else 0}

    def save(self):
        os.makedirs(DATA, exist_ok=True)
        write_json(RECIPE_CACHE, self.cache)

    def update(self):
        """One short question for the newest build; the tables are only downloaded when it is a new one."""
        version = json.loads(wago("/api/builds/%s/latest" % WAGO_PRODUCT))["version"]
        if not isinstance(version, str) or not version.replace(".", "").isdigit():
            raise ValueError("unexpected build number")
        fresh = build_recipes(version) if version != self.cache.get("version") else dict(self.cache, checked=int(time.time()))
        with self.lock:
            renewed = fresh.get("version") != self.cache.get("version") or fresh.get("format") != self.cache.get("format")
            self.cache = fresh
            self.save()
        if renewed:
            with NOTES_LOCK:
                write_lua(load_notes())     # the items to price, in Notes.lua

    def work(self):
        while True:
            wait = RECIPE_CHECK - (time.time() - self.cache.get("checked", 0))
            if wait > 0:
                time.sleep(min(wait, 3600))
                continue
            with self.lock:
                self.loading = True
            try:
                self.update()
                error = None
            except Exception as e:      # the thread must survive anything a download can throw
                error = "Recipe list not updated: %s" % e
            with self.lock:
                self.loading, self.error = False, error
            if error:
                time.sleep(RECIPE_RETRY)


class Market:
    """TradeSkillMaster's prices for the chosen auction house, kept in data/tsm-prices.json as
    {house, etag, fetched, updatedAt, items: {itemID: [marketValue, minBuyout, recent, historical]}} (copper)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.error = None
        try:
            with open(TSM_FILE, "r", encoding="utf-8") as f:
                self.data = json.load(f)
            if not isinstance(self.data.get("items"), dict):
                self.data = {}
        except (OSError, ValueError, AttributeError):
            self.data = {}
        threading.Thread(target=self.work, daemon=True).start()

    def state(self):
        """For /mtime: which house the stored prices are of and how old they are."""
        with self.lock:
            d = self.data if self.data.get("house") == TSM_HOUSE else {}
            return {"house": TSM_HOUSE, "updatedAt": d.get("updatedAt"), "fetched": d.get("fetched"),
                    "count": len(d.get("items") or {}), "error": self.error}

    def prices(self):
        with self.lock:
            d = self.data if TSM_HOUSE and self.data.get("house") == TSM_HOUSE else {}
            return {"house": TSM_HOUSE, "updatedAt": d.get("updatedAt"), "items": d.get("items") or {}}

    def update(self):
        house = TSM_HOUSE
        if not house:
            return
        region, kind = house.split("/")
        headers = {"User-Agent": USER_AGENT}
        with self.lock:
            if self.data.get("house") == house and self.data.get("etag"):
                headers["If-None-Match"] = self.data["etag"]       # "not modified" costs no download
        request = urllib.request.Request("%s%s/realm/%s/items.csv" % (TSM_BASE, region, kind), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode("utf-8-sig", errors="replace")
                etag = response.headers.get("ETag") or ""
        except urllib.error.HTTPError as e:
            if e.code == 304:
                with self.lock:
                    self.data["checked"] = int(time.time())
                return
            raise
        items, updated = {}, None
        for row in csv.DictReader(io.StringIO(text)):
            try:
                values = [int(float(row.get(k) or 0)) for k in ("marketValue", "minBuyout", "recent", "historical")]
            except ValueError:
                continue
            if (row.get("itemId") or "").isdigit() and any(values):
                items[row["itemId"]] = values
                updated = updated or row.get("updatedAt")
        if len(items) < 100:
            raise ValueError("only %d prices in the file" % len(items))
        data = {"house": house, "etag": etag, "fetched": int(time.time()), "checked": int(time.time()),
                "updatedAt": updated, "items": items}
        os.makedirs(DATA, exist_ok=True)
        write_json(TSM_FILE, data)
        with self.lock:
            self.data = data

    def work(self):
        while True:
            with self.lock:
                fresh = self.data.get("house") == TSM_HOUSE and time.time() - self.data.get("checked", 0) < TSM_CHECK
            if TSM_HOUSE and not fresh:
                try:
                    self.update()
                    error = None
                except Exception as e:      # no connection or a damaged file: keep the old copy, try again later
                    error = "Market prices not updated: %s" % e
                with self.lock:
                    self.error = error
            self.wake.wait(TSM_CHECK if TSM_HOUSE else 86400)
            self.wake.clear()


RECIPES = None
MARKET = None
# Events (docs/stream.md, "Events"): every record type that is neither session control, an edit, nor a reading or
# fact of KINDS. They are journaled like every record, never merged into the state (ADR 0001), and served to the
# agent from the journal (GET /events, /now). A new event type needs nothing here.
NOT_EVENTS = ("start", "end", "edit")
# The head of a journal line as journal() writes it: read, session, seq, type, and (where the character is text or
# null) char and at; so a line's type is known without parsing its data, which can be 70 KB.
JOURNAL_HEAD = re.compile((r'^\{"read": ([^,]*), "session": ("(?:[^"\\]|\\.)*"), "seq": \d+, "type": "(%s)"'
                           r'(?:, "char": ("(?:[^"\\]|\\.)*"|null), "at": ([^,}]*))?' % RECORD_TYPE).encode("ascii"))
JOURNAL_FILES = re.compile(r"^bagboard-journal-\d{4}-\d{2}\.jsonl$")
PAYLOAD_STAMP = ("c", "at", "prev")     # in every payload; served beside the event's data, not in it


def is_event(kind):
    return isinstance(kind, str) and kind not in NOT_EVENTS and kind not in KINDS


def served_event(entry):
    """An event as /events serves it: the journal line without the time it was read and without which way it came
    (log or snapshot), its data without what the line names already (character, time) and the writer's prev."""
    event = {k: v for k, v in entry.items() if k not in ("read", "from")}
    data = entry.get("data")
    event["data"] = {k: v for k, v in data.items() if k not in PAYLOAD_STAMP} if isinstance(data, dict) else {}
    return event


class Events:
    """The events of the journal, every month of it, oldest first (by stamp: at, session, seq). Each file is read
    once and then on from where it stopped; a file that shrank or was replaced (rewritten) is read again whole.
    Readings, facts and session control records are skipped without being parsed where the line shows its type."""

    def __init__(self):
        self.lock = threading.Lock()
        self.files = {}         # name -> {"inode", "pos": the length read up to, "events": [served event]}

    def read_file(self, name, held):
        path = os.path.join(DATA, name)
        try:
            with open(path, "rb") as f:
                info = os.fstat(f.fileno())
                if held and (held["inode"] != info.st_ino or info.st_size < held["pos"]):
                    held = None             # rewritten: from the beginning
                held = held or {"inode": info.st_ino, "pos": 0, "events": []}
                f.seek(held["pos"])
                data = f.read()
        except OSError:
            return None
        end = data.rfind(b"\n")
        if end < 0:
            return held
        for line in data[:end].split(b"\n"):
            m = JOURNAL_HEAD.match(line)
            if m and not is_event(m.group(3).decode("ascii")):
                continue
            try:
                entry = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(entry, dict) and is_event(entry.get("type")):
                held["events"].append(served_event(entry))
        held["pos"] += end + 1
        return held

    def all(self):
        """Every journaled event, oldest first."""
        with self.lock:
            try:
                names = sorted(n for n in os.listdir(DATA) if JOURNAL_FILES.match(n))
            except OSError:
                names = []
            self.files = {n: h for n in names for h in [self.read_file(n, self.files.get(n))] if h}
            found = [e for n in names if n in self.files for e in self.files[n]["events"]]
        found.sort(key=stamp_order)
        return found


EVENTS = Events()


def event_filters(query):
    """The filters of GET /events from its query: {char, session, types, since, until, limit}, each None when not
    given. Raises ValueError for a value it cannot read."""
    params = urllib.parse.parse_qs(query, keep_blank_values=True)
    one = lambda name: params[name][-1] if name in params else None
    found = {"char": one("char"), "session": one("session"), "types": None, "since": None, "until": None,
             "limit": None}
    if one("type") is not None:
        found["types"] = {t for t in one("type").split(",") if t}
        if not all(TYPE_NAME.match(t) for t in found["types"]):
            raise ValueError("type")
    for name in ("since", "until"):
        if one(name) is not None:
            found[name] = finite_number(float(one(name)))
            if found[name] is None:
                raise ValueError(name)
    if one("limit") is not None:
        found["limit"] = int(one("limit"))
        if found["limit"] < 0:
            raise ValueError("limit")
    return found


def select_events(events, char=None, session=None, types=None, since=None, until=None, limit=None):
    """The events (oldest first) of a character, a session and of the types (a set), at or after since and at or
    before until (epoch seconds, the event's at); with limit only the newest that many."""
    def keep(e):
        at = e.get("at") if is_number(e.get("at")) else 0
        return ((char is None or e.get("char") == char) and (session is None or e.get("session") == session)
                and (types is None or e.get("type") in types) and (since is None or at >= since)
                and (until is None or at <= until))
    found = [e for e in events if keep(e)]
    return found[len(found) - limit:] if limit is not None else found


def query_events(query):
    """GET /events: {"events": [...]}, oldest first, filtered by char, session, type (several, comma-separated),
    since, until (epoch seconds) and limit (the newest N). Raises ValueError for a filter it cannot read."""
    return {"events": select_events(EVENTS.all(), **event_filters(query))}


class NowContext:
    """What the parts of GET /now (NOW_PARTS) work from: char, the character's key; events, its events, oldest
    first; db, the merged game data (BagBoardDB as parse_saved() reads it, or None); sessions, the store's sessions
    of the character; in_log, the sessions with lines in the log as it is now (Stream.in_log())."""

    def __init__(self, char, events, db, sessions, in_log=frozenset()):
        self.char, self.events, self.db, self.sessions, self.in_log = char, events, db, sessions, in_log

    def newest(self, has):
        """The newest of the character's events for which has(data) is true, or None."""
        return next((e for e in reversed(self.events) if has(e["data"])), None)

    def newest_of(self, types):
        """The newest of the character's events of one of these types, or None."""
        return next((e for e in reversed(self.events) if e.get("type") in types), None)

    def char_table(self):
        chars = self.db.get("chars") if isinstance(self.db, dict) else None
        char = chars.get(self.char) if isinstance(chars, dict) else None
        return char if isinstance(char, dict) else None


def now_session(ctx):
    """live: the character's newest session has not ended and is still in the log, which starts over at every game
    start (after a crash the session stays live until then: nothing tells the helper earlier); session: that
    session; last: when its last record was read and its at."""
    if not ctx.sessions:
        return {"live": False, "session": None, "last": None}
    name, session = max(ctx.sessions.items(), key=lambda kv: stamp_order({"at": 0, "session": kv[0]}))
    return {"live": session.get("end") is None and name in ctx.in_log, "session": name,
            "last": {"at": session.get("at"), "read": session.get("read")}}


def now_place(ctx):
    """place: the newest event naming the zone (zone, subzone, instance, and its map and position if it has one);
    position: the newest event with a position (map, x, y). Each with its at and the event type it came from."""
    def take(event, fields):
        if not event:
            return None
        found = {f: event["data"].get(f) for f in fields}
        found.update(at=event.get("at"), event=event.get("type"))
        return found
    return {"place": take(ctx.newest(lambda d: "zone" in d), ("zone", "subzone", "instance", "map", "x", "y")),
            "position": take(ctx.newest(lambda d: "map" in d), ("map", "x", "y"))}


def now_flight(ctx):
    """flight: while the character is on a flight, {from, to, cost, at, session} of its take-off (the flight event),
    else None: on a flight is when its newest flight event comes after its newest land event. A /reload in the
    air keeps it on (the new session's land closes the earlier session's flight)."""
    last = ctx.newest_of(("flight", "land"))
    if not last or last.get("type") != "flight":
        return {"flight": None}
    data = last["data"]
    return {"flight": {"from": data.get("from"), "to": data.get("to"), "cost": data.get("cost"),
                       "at": last.get("at"), "session": last.get("session")}}


def now_character(ctx):
    """gold (copper) and level from the character's newest reading, with its at."""
    char = ctx.char_table()
    if not char:
        return {"gold": None, "level": None}
    stamp = KINDS["char"].snapshot_stamp(ctx.db, [ctx.char]) or {}
    at = stamp.get("at")
    value = lambda field: char.get(field) if is_number(char.get(field)) else None
    return {"gold": {"copper": value("money"), "at": at}, "level": {"value": value("level"), "at": at}}


def now_events(ctx):
    """events: the character's last NOW_EVENTS events, oldest first."""
    return {"events": ctx.events[-NOW_EVENTS:]}


# GET /now is put together from these parts, each a function of a NowContext giving some of its fields. A new
# field (a flight, the gold's causes) is a part of its own, or a change of one; the endpoint stays as it is.
NOW_PARTS = [now_session, now_place, now_flight, now_character, now_events]
NOW_EVENTS = 20


def query_now(query):
    """GET /now?char=: where a character is and what it has, live or as last known (NOW_PARTS); by default the
    character of the last record the stream brought. None for a character the helper knows nothing of."""
    char = (urllib.parse.parse_qs(query).get("char") or [None])[-1]
    db = game_state().db
    if char is None:
        char = (STREAM.state() if STREAM else {}).get("char") or (db.get("lastChar") if isinstance(db, dict) else None)
    sessions = {k: v for k, v in (STREAM.sessions() if STREAM else {}).items() if v.get("char") == char}
    ctx = NowContext(char, select_events(EVENTS.all(), char=char), db, sessions, STREAM.in_log() if STREAM else set())
    if not (ctx.events or ctx.sessions or ctx.char_table()):
        return None
    answer = {"char": char}
    for part in NOW_PARTS:
        answer.update(part(ctx))
    return answer


STREAM = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, kind="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local_only(self):
        # Refuse requests that another website could trigger in the browser.
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            self.send(403, '{"error":"forbidden"}')
            return False
        origin = self.headers.get("Origin")
        if origin and origin.replace("http://", "") not in ALLOWED_HOSTS:
            self.send(403, '{"error":"forbidden"}')
            return False
        return True

    def do_GET(self):
        if not self.local_only():
            return
        path = self.path.split("?")[0]
        if path in ("/", "/board.html"):
            with open(PAGE, "rb") as f:
                self.send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/mtime":
            name = saved_file()
            updated = update_addon()        # a newer BagBoard brings its addon along
            take_ingame_edits()             # decisions changed in game, after a /reload or logout
            game = game_state()
            stream = dict(STREAM.state(game.snapshot) if STREAM else {"read": None, "gaps": []}, live=game.live > 0)
            self.send(200, json.dumps({"mtime": os.path.getmtime(name) if name else 0, "version": game.version,
                                       "stream": stream,
                                       "notes": notes_mtime(),
                                       "addon": addon_state(), "addonDir": ADDON_DIR, "addonUpdated": updated,
                                       "addonBuild": addon_build(), "addonVersion": addon_version(), "twinks": TWINKS, "profOrder": prof_order(),
                                       "recs": RECS_COUNT, "market": MARKET.state() if MARKET else None,
                                       "app": {"version": app_version(), "updatedFrom": UPDATED_FROM, "started": STARTED}}))
        elif path == "/settings":
            self.send(200, json.dumps(settings_state()))
        elif path == "/market":
            self.send(200, json.dumps(MARKET.prices() if MARKET else {"house": "", "items": {}}))
        elif path == "/reasons":
            self.send(200, json.dumps(REASONS, ensure_ascii=False))
        elif path == "/data":
            self.send(200, game_state().body)
        elif path == "/events":
            try:
                answer = query_events(self.path.partition("?")[2])
            except ValueError as error:
                self.send(400, json.dumps({"error": "bad filter: %s" % error}))
                return
            self.send(200, json.dumps(answer, ensure_ascii=False))
        elif path == "/now":
            answer = query_now(self.path.partition("?")[2])
            if answer is None:
                self.send(404, '{"error":"no such character"}')
                return
            self.send(200, json.dumps(answer, ensure_ascii=False))
        elif path == "/uses":
            query = self.path.partition("?")[2]
            raw = next((part[4:] for part in query.split("&") if part.startswith("ids=")), "")
            ids = [int(x) for x in raw.split(",") if x.isdigit()][:2000]
            self.send(200, json.dumps(RECIPES.lookup(ids) if RECIPES else {"items": {}, "pending": 0, "error": None}))
        elif path == "/craftbook":
            self.send(200, json.dumps(RECIPES.book() if RECIPES else {"recipes": {}, "info": {}, "skills": {}}, ensure_ascii=False))
        elif path == "/notes":
            try:
                self.send(200, json.dumps(read_notes(), ensure_ascii=False))
            except (OSError, ValueError) as e:
                self.send(500, json.dumps({"error": "Notes not readable: %s" % e}))
        else:
            self.send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self.local_only():
            return
        if self.path != "/install":
            self.send(404, '{"error":"not found"}')
            return
        if not self.headers.get("Origin"):      # only the page's own button, never a plain link or form
            self.send(403, '{"error":"forbidden"}')
            return
        ok, output = install_addon()
        self.send(200 if ok else 500, json.dumps({"ok": ok, "output": output}))

    def do_PUT(self):
        if not self.local_only():
            return
        if self.path != "/settings":
            self.send(404, '{"error":"not found"}')
            return
        if not self.headers.get("Origin"):
            self.send(403, '{"error":"forbidden"}')
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 10000:
                raise ValueError("Bad size.")
            save_settings(json.loads(self.rfile.read(length).decode("utf-8")))
        except ValueError as e:
            self.send(400, json.dumps({"error": str(e)}))
            return
        except OSError as e:
            self.send(500, json.dumps({"error": "Settings not saved: %s" % e}))
            return
        try:
            apply_recommendations()         # the priorities may have changed
        except Exception as error:
            print("Recommendations not worked out: %s" % error)
        self.send(200, json.dumps(settings_state()))

    def do_PATCH(self):
        # Changes single notes of single characters. There is no request that replaces all notes: a page that was
        # opened earlier holds an older copy and would undo what was saved since.
        if not self.local_only():
            return
        if self.path != "/notes":
            self.send(404, '{"error":"not found"}')
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_NOTES_BYTES:
            self.send(400, '{"error":"bad size"}')
            return
        try:
            changes = json.loads(self.rfile.read(length).decode("utf-8"))
            check_changes(changes)
        except ValueError:
            self.send(400, '{"error":"not valid notes"}')
            return
        try:
            notes, mtime = merge_notes(changes)
            if apply_recommendations():     # an item handed back to the rules gets its recommendation at once
                notes, mtime = read_notes(), notes_mtime()
        except (OSError, ValueError) as e:
            self.send(500, json.dumps({"error": "Notes not saved: %s" % e}))
            return
        self.send(200, json.dumps({"ok": True, "notes": notes, "mtime": mtime}))


# ---------- thinning the journal ----------
# Once a month is over, its journal file keeps every event, edit, session start and end and fact (price), and of
# the readings (the units of KINDS) the last of each unit per session in every THIN_SLOT seconds of epoch time, by
# the reading's at: so one every 10 minutes and the session's last. Every answer /events gives stays the same.
THIN_SLOT = 600
THIN_EVERY = 3600               # seconds between two looks for a month that is over (the first look is at start)
THIN_STATE = os.path.join(DATA, "bagboard-journal-thinned.json")    # {"version": 1, "files": {name: {size, mtime}}}
THIN_LOCK = threading.Lock()


def reading_slot(line, units):
    """For a journal line that is a reading of one of units: ((session, type, character), its slot); None for every
    other line (events, edits, session control, facts, a line it cannot read, a reading without a time). Only the
    head of the line is read where it has the helper's layout: a reading's data can be 70 KB."""
    head = JOURNAL_HEAD.match(line)
    if head and head.group(3).decode("ascii") not in units:
        return None
    try:
        if head and head.group(4) is not None:
            unit = (json.loads(head.group(2)), head.group(3).decode("ascii"), json.loads(head.group(4)))
            at, read = json.loads(head.group(5)), json.loads(head.group(1))
        else:
            entry = json.loads(line.decode("utf-8"))
            if not isinstance(entry, dict) or entry.get("type") not in units:
                return None
            unit = (entry.get("session"), entry["type"], entry.get("char"))
            at, read = entry.get("at"), entry.get("read")
    except ValueError:
        return None
    at = finite_number(at if is_number(at) else read)
    if at is None:
        return None
    return json.dumps(unit, ensure_ascii=False), int(at // THIN_SLOT)


def thin_journal_file(path):
    """Thins one journal file: (lines before, lines after). The file is rewritten next to it and then put in its
    place, only when a line goes; a failure raises OSError and leaves the file as it was. A thinned file has one
    reading per unit and slot left, so thinning it again drops nothing."""
    units = {kind for kind, k in KINDS.items() if isinstance(k, UnitKind)}
    last, readings, total = {}, set(), 0
    with open(path, "rb") as f:
        for index, line in enumerate(f):
            total += 1
            found = reading_slot(line.rstrip(b"\r\n"), units)
            if found:
                last[found] = index
                readings.add(index)
    drop = readings - set(last.values())
    if not drop:
        return total, total
    temp = path + ".thinning"
    try:
        with open(path, "rb") as f, open(temp, "wb") as out:
            for index, line in enumerate(f):
                if index not in drop:
                    out.write(line)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise
    return total, total - len(drop)


def thin_journals(now=None):
    """Thins the journal of every month before the current one (local time, as journal_file() names them) that was
    not thinned yet or changed since. The current month is never touched. A failure is printed and tried again at
    the next look."""
    current = os.path.basename(journal_file(time.time() if now is None else now))
    with THIN_LOCK:
        try:
            with open(THIN_STATE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = None
        files = state.get("files") if isinstance(state, dict) and state.get("version") == 1 else None
        files = files if isinstance(files, dict) else {}
        try:
            names = sorted(n for n in os.listdir(DATA) if JOURNAL_FILES.match(n) and n < current)
        except OSError:
            return
        changed = False
        for name in names:
            path = os.path.join(DATA, name)
            try:
                info = os.stat(path)
                if files.get(name) == {"size": info.st_size, "mtime": info.st_mtime_ns}:
                    continue
                before, after = thin_journal_file(path)
                info = os.stat(path)
            except OSError as error:
                print("Could not thin the journal %s: %s" % (name, error))
                continue
            if after < before:
                print("Journal %s thinned: %d of %d lines kept." % (name, after, before))
            files[name] = {"size": info.st_size, "mtime": info.st_mtime_ns}
            changed = True
        if changed:
            try:
                write_json(THIN_STATE, {"version": 1, "files": files})
            except OSError as error:
                print("Could not note the thinned journal: %s" % error)


def watch_journal():
    """Thins a month's journal once the month is over (looks every hour)."""
    while True:
        time.sleep(THIN_EVERY)
        try:
            thin_journals()
        except Exception as error:      # the thread must survive whatever a damaged file can throw
            print("Could not thin the journal: %s" % error)


def main():
    apply_config()
    if "--install" in sys.argv:
        ok, message = install_addon()
        print(message)
        if ok:
            print("Restart WoW Forever if this is a new install, otherwise /reload is enough.")
        sys.exit(0 if ok else 1)
    if "--uninstall" in sys.argv:
        uninstall_addon("--purge" in sys.argv)
        return
    if "--write-notes" in sys.argv:
        print("Notes written to the addon." if write_lua(load_notes()) else "Addon is not installed, notes not written.")
        return
    url = "http://localhost:%d" % PORT
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("BagBoard is already running. Opening the page.")
        webbrowser.open(url)
        return
    global RECIPES, MARKET, STREAM
    RECIPES = Recipes()
    MARKET = Market()
    STREAM = Stream()
    updated = update_addon()
    taken = take_ingame_edits()
    try:
        STREAM.poll()               # the whole log, before the first request is answered
        take_snapshot_events()      # then the events only the saved file has
    except Exception as error:
        print("Could not read the game's log: %s" % error)
    try:
        thin_journals()             # a month that is over, before /events is answered
    except Exception as error:
        print("Could not thin the journal: %s" % error)
    threading.Thread(target=watch_for_updates, daemon=True).start()
    threading.Thread(target=watch_journal, daemon=True).start()
    threading.Thread(target=watch_game, daemon=True).start()
    threading.Thread(target=watch_stream, daemon=True).start()
    installed = write_lua(load_notes())
    print("BagBoard %s is running at %s" % (app_version(), url)
          + (" (updated from %s)" % UPDATED_FROM if UPDATED_FROM else ""))
    if updated:
        print("The addon in the game was updated. " + ("Restart WoW Forever." if updated["restart"] else "Type /reload in game.")
              if updated["ok"] else "The addon in the game could not be updated: " + updated["error"])
    if taken:
        print("%d decisions changed in game were put into the notes." % taken)
    if not installed:
        print("The addon is not installed in " + GAME + ". The page offers to install it.")
    print("Saved file: " + (saved_file() or "not written yet. In game: /bb sync"))
    print("Leave this window open. Close it to stop BagBoard.")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
