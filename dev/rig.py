"""The end-to-end test rig: a scratch game folder and data folder, the mocked game (mockgame.py) on them, a helper
on them with its own port, and ways to change the files between steps the way the client's log buffer, a crash or
a second client would.

    class MyTest(RigTest):
        def test_something(self):
            game = self.new_game()              # loads the addon the helper installed into the scratch game folder
            helper = self.start_helper()        # stopped again after the test, also when it fails
            game.start(); game.advance(15); game.reload()
            self.assertEqual(helper.get("/data")["db"]["chars"]["Olpheer - Heathbloke"]["level"], 26)

Never the real game folder or the real data/: everything lives in a temporary folder that is removed afterwards.
Run with /usr/bin/python3 (3.9, with lupa), see CLAUDE.md "Working on it".
"""
import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from mockgame import ROOT, Game, log_line

SERVER = os.path.join(ROOT, "server", "bagboard_server.py")
RUNNING = set()         # helpers started and not stopped yet; stopped at exit whatever happens

__all__ = ["Scratch", "Helper", "RigTest", "Game", "log_line", "old_addon"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_recipes = []


def recipe_cache_sources():
    """Where a recipe list may be, read only: BAGBOARD_TEST_RECIPES, this copy's data/, the main checkout's data/
    (for a git worktree, whose data/ is empty)."""
    paths = [os.environ.get("BAGBOARD_TEST_RECIPES"), os.path.join(ROOT, "data", "recipe-cache.json")]
    try:
        common = subprocess.run(["git", "-C", ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                check=True, capture_output=True).stdout.decode().strip()
        paths.append(os.path.join(os.path.dirname(common), "data", "recipe-cache.json"))
    except (OSError, subprocess.CalledProcessError):
        pass
    return [p for p in paths if p]


def recipe_cache():
    """The recipe list for a test helper, so that it downloads nothing: a copy of the project's own when it is there
    and has the helper's format (marked as just checked), otherwise an empty one."""
    if not _recipes:
        with open(SERVER, encoding="utf-8") as f:
            wanted = int(re.search(r"^RECIPE_FORMAT = (\d+)", f.read(), re.M).group(1))
        cache = None
        for path in recipe_cache_sources():
            try:
                with open(path, encoding="utf-8") as f:
                    cache = json.load(f)
                break
            except (OSError, ValueError):
                pass
        if not isinstance(cache, dict) or cache.get("format") != wanted or not isinstance(cache.get("items"), dict):
            cache = {"format": wanted, "version": "test", "items": {}}
        cache["checked"] = time.time() + 10 ** 8
        _recipes.append(json.dumps(cache, ensure_ascii=False))
    return _recipes[0]


class Scratch:
    """A temporary game folder (game/) and data folder (data/) with a recipe list in it."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="bagboard-test-")
        self.game = os.path.join(self.dir, "game")
        self.data = os.path.join(self.dir, "data")
        self.addon_dir = os.path.join(self.game, "Interface", "AddOns", "BagBoard")
        self.log = os.path.join(self.game, "Logs", "General.log")
        os.makedirs(os.path.join(self.game, "Interface", "AddOns"))
        os.makedirs(os.path.dirname(self.log))
        os.makedirs(self.data)
        with open(os.path.join(self.data, "recipe-cache.json"), "w", encoding="utf-8") as f:
            f.write(recipe_cache())

    def env(self, port=None):
        env = dict(os.environ, BAGBOARD_WOW_DIR=self.game, BAGBOARD_DATA=self.data, BAGBOARD_NO_UPDATE="1",
                   BAGBOARD_UPDATE_EVERY="99999999", BAGBOARD_UPDATE_URL="file:///nonexistent/",
                   PYTHONUNBUFFERED="1")
        env["BAGBOARD_PORT"] = str(port or free_port())
        return env

    def install(self):
        """The helper's --install: the addon of this project into the scratch game folder, with Notes.lua."""
        subprocess.run([sys.executable, SERVER, "--install"], env=self.env(), check=True, capture_output=True)

    def saved(self, account="TEST"):
        return os.path.join(self.game, "WTF", "Account", account, "SavedVariables", "BagBoard.lua")

    def remove(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    # --- the saved file, changed by hand ---
    def saved_text(self, account="TEST"):
        with open(self.saved(account), encoding="utf-8") as f:
            return f.read()

    def write_saved_text(self, text, account="TEST"):
        """Writes the saved file as the client would; its time always moves on, so the helper sees the change."""
        path = self.saved(account)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        before = os.path.getmtime(path) if os.path.exists(path) else 0
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        if os.path.getmtime(path) <= before:
            os.utime(path, (before + 0.01, before + 0.01))

    def remove_saved(self, account="TEST"):
        os.remove(self.saved(account))

    # --- General.log, changed by hand: what the client's buffer, a crash or a game start do ---
    def log_lines(self):
        """The log's complete lines, without their line ends ([] without a log)."""
        try:
            with open(self.log, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return []
        return [line.decode("utf-8", "replace") for line in raw.split(b"\n")[:-1]]

    def write_log(self, lines, tail=""):
        """Replaces the log with these lines; tail is an unfinished last line (a write in progress)."""
        with open(self.log, "wb") as f:
            f.write("".join(line + "\n" for line in lines).encode("utf-8") + tail.encode("utf-8"))

    def append_log(self, lines, when=None):
        """Appends lines. With when (epoch seconds), each text gets the client's prefix with that time."""
        if when is not None:
            lines = [log_line(text, when) for text in lines]
        with open(self.log, "ab") as f:
            f.write("".join(line + "\n" for line in lines).encode("utf-8"))

    def cut_log(self, keep):
        """Keeps the first keep lines (a negative keep drops that many from the end), as a crash leaves the file."""
        self.write_log(self.log_lines()[:keep])

    def drop_log_lines(self, drop):
        """Removes the lines for which drop(line) is true, as a line lost in between."""
        self.write_log([line for line in self.log_lines() if not drop(line)])

    def empty_log(self):
        """The client empties the log at every game start."""
        open(self.log, "wb").close()

    # --- what a helper wrote into the data folder ---
    def data_path(self, name):
        return os.path.join(self.data, name)

    def write_data(self, name, text):
        """Writes a file of the data folder by hand (a damaged or an earlier copy)."""
        with open(self.data_path(name), "w", encoding="utf-8") as f:
            f.write(text)

    def read_data(self, name):
        """A file of the data folder: JSON parsed, JSON lines as a list, anything else as text; None when missing."""
        try:
            with open(self.data_path(name), encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            return None
        if name.endswith(".jsonl"):
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        return json.loads(text) if name.endswith(".json") else text


class Helper:
    """bagboard_server.py on a scratch folder, on a free port, without browser, updates or downloads."""

    def __init__(self, scratch, port=None):
        self.scratch, self.port = scratch, port or free_port()
        self.process = None
        self.output = os.path.join(scratch.dir, "helper-%d.log" % self.port)

    def start(self):
        if self.process and self.process.poll() is None:
            return self
        out = open(self.output, "a")
        self.process = subprocess.Popen([sys.executable, SERVER, "--no-browser"], env=self.scratch.env(self.port),
                                        stdout=out, stderr=subprocess.STDOUT)
        out.close()
        RUNNING.add(self)
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.process.poll() is not None:
                break
            try:
                self.get("/mtime")
                return self
            except OSError:
                time.sleep(0.05)
        self.stop()
        raise RuntimeError("the helper did not start:\n" + self.log_text())

    def stop(self):
        """Stops the helper (as a computer shuts down a process: SIGTERM). Safe to call twice."""
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(10)
        RUNNING.discard(self)

    def restart(self):
        """Stops and starts the helper on the same folders and port."""
        self.stop()
        return self.start()

    @property
    def running(self):
        return bool(self.process) and self.process.poll() is None

    def log_text(self):
        try:
            with open(self.output, encoding="utf-8", errors="replace") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def request(self, method, path, body=None, origin=False):
        """Sends a request; returns the parsed JSON answer, or for an error status raises urllib's HTTPError."""
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if origin:
            req.add_header("Origin", "http://127.0.0.1:%d" % self.port)
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8")
        return json.loads(raw) if raw else None

    def get(self, path):
        return self.request("GET", path)

    def patch(self, path, body):
        return self.request("PATCH", path, body)

    def put(self, path, body):
        return self.request("PUT", path, body, origin=True)

    def wait_for(self, check, timeout=10, interval=0.1):
        """Asks check() until it gives something true and returns that; fails after timeout seconds. For what the
        helper does by itself (its watcher looks every two seconds)."""
        deadline = time.time() + timeout
        while True:
            value = check()
            if value:
                return value
            if time.time() > deadline:
                raise AssertionError("not within %s seconds (last: %r)" % (timeout, value))
            time.sleep(interval)


@atexit.register
def _stop_all():
    for helper in list(RUNNING):
        helper.stop()


def old_addon(scratch, rev):
    """The addon as it was at a git revision (a tag), unpacked into the scratch folder; None without git or that
    revision. For an old client that has not loaded the current addon yet."""
    target = os.path.join(scratch.dir, "addon-" + rev.replace("/", "_"))
    try:
        files = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", rev, "addon/BagBoard/"], check=True,
                               capture_output=True).stdout.decode().split()
        os.makedirs(target, exist_ok=True)
        for name in files:
            content = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (rev, name)], check=True,
                                     capture_output=True).stdout
            with open(os.path.join(target, os.path.basename(name)), "wb") as f:
                f.write(content)
    except (OSError, subprocess.CalledProcessError):
        return None
    return target if files else None


class RigTest(unittest.TestCase):
    """A scratch folder with the addon installed for every test, removed afterwards with every helper started."""

    def setUp(self):
        self.scratch = Scratch()
        self.addCleanup(self.scratch.remove)
        self.scratch.install()

    def new_game(self, account="TEST", **options):
        """A client on the scratch game folder; by default it loads the installed addon (with the helper's
        Notes.lua and Build.lua). Options as for Game (addon_dir, name, realm, now, echo, log_path None for a client
        without C_Log...)."""
        options.setdefault("addon_dir", self.scratch.addon_dir)
        options.setdefault("log_path", self.scratch.log)
        return Game(saved_path=self.scratch.saved(account), **options)

    def start_helper(self, port=None):
        helper = Helper(self.scratch, port)
        self.addCleanup(helper.stop)
        return helper.start()
