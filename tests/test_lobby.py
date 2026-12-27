import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from lobby import server as lobby_server
from lobby.server import (AHEAD, CHANGE_DELAY, MAX_CREATED, MAX_LOBBIES, START_DELAY, ApiError,
                          Lobbies, serve)
from sensrand.client import (Client, Membership, SiteClock, SiteError, next_after, post, read_plan,
                              value_at)
from sensrand.core import Config, RandomizerError, Runner

from .helpers import Case, wait_for


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class LobbyTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        # Seeded: a repeated random value would throw off the count of changes.
        self.site = Lobbies(clock=self.clock, rng=random.Random(1))
        made = self.site.create()
        self.code, self.key = made["code"], made["key"]

    def check(self, token, state="normal", applied=1.0):
        return self.site.checkin({"token": token, "state": state, "applied": applied})["target"]

    def player(self, i=0):
        return self.site.view(self.key)["players"][i]

    def said(self):
        return [e["what"] for e in self.site.view(self.key)["events"]]

    def test_players_start_off_and_get_values_in_their_own_range(self):
        a = self.site.join(self.code.lower(), "Ann")["token"]
        b = self.site.join(self.code, "Bo")["token"]
        self.assertIsNone(self.check(a))
        self.site.change(self.key, {"action": "set", "id": self.player()["id"], "min": 2,
                                    "max": 3, "enabled": True})
        self.site.change(self.key, {"action": "interval", "interval": 5})
        self.assertIsNone(self.check(a))  # the first speed is still a few seconds off
        self.clock.now += START_DELAY
        seen = set()
        for _ in range(60):
            seen.add(self.check(a))
            self.assertIsNone(self.check(b))
            self.clock.now += 1
        self.assertEqual(len(seen), 12)  # 60 s at one change every 5 s
        self.assertTrue(all(2 <= v <= 3 for v in seen))
        self.site.change(self.key, {"action": "all", "enabled": False})
        self.assertIsNone(self.check(a))

    def test_reports_who_stopped_and_how(self):
        a = self.site.join(self.code, "Ann")["token"]
        for state in ("running", "paused", "running"):
            self.check(a, state)
        self.site.stopped(a, "killed")
        self.clock.now += 60
        self.assertEqual(self.player()["state"], "stopped")  # not "lost" as well
        self.check(a)
        self.clock.now += 11
        self.assertEqual(self.player()["state"], "lost")
        self.assertEqual(self.said()[::-1], [
            "joined", "paused with the hotkey or menu", "resumed",
            "force-closed the app (or it crashed)", "reconnected", "lost contact"])

    def test_refuses(self):
        a = self.site.join(self.code, "Ann")["token"]
        pid = self.player()["id"]
        bad = [lambda: self.site.join("NOPE", "x"), lambda: self.site.join(self.code, " \n"),
               lambda: self.site.view("wrong"), lambda: self.site.view(None),
               lambda: self.site.change(a, {"action": "all", "enabled": True}),
               lambda: self.site.checkin({"token": "x", "state": "normal", "applied": 1}),
               lambda: self.site.checkin({"token": a, "state": "lost", "applied": 1}),
               lambda: self.site.change(self.key, {"action": "set", "id": pid, "min": 3, "max": 2}),
               lambda: self.site.change(self.key, {"action": "set", "id": pid, "max": 99}),
               lambda: self.site.change(self.key, {"action": "set", "id": pid, "min": float("nan")}),
               lambda: self.site.change(self.key, {"action": "interval", "interval": 1}),
               lambda: self.site.change(self.key, {"action": "interval"})]
        for i, call in enumerate(bad):
            with self.subTest(i), self.assertRaises(ApiError):
                call()

    def test_players_see_the_lobby_but_no_secrets(self):
        a = self.site.join(self.code, "Ann", None, self.key)["token"]
        b = self.site.join(self.code, "Bo", None, "wrong")["token"]
        see = lambda: self.site.checkin({"token": b, "state": "running", "applied": 1.5})["lobby"]
        lobby = see()
        self.assertEqual(lobby["code"], self.code)
        self.assertEqual([(p["name"], p["host"], p["you"], p["applied"]) for p in lobby["players"]],
                         [("Ann", True, False, 1.0), ("Bo", False, True, 1.5)])
        for secret in (a, b, self.key):
            self.assertNotIn(secret, json.dumps(lobby))
        self.site.change(self.key, {"action": "hidden", "hidden": True})
        self.assertEqual([p["applied"] for p in see()["players"]], [None, None])
        self.site.change(self.key, {"action": "end"})
        with self.assertRaises(ApiError) as e:
            see()
        self.assertEqual(e.exception.status, 404)

    def plans(self, token):
        """The same player's plan as their own app, another player and the host get it."""
        reply = self.site.checkin({"token": token, "state": "running", "applied": 1})
        shared = next(p["plan"] for p in reply["lobby"]["players"] if p["you"])
        self.assertEqual(reply["plan"], shared)
        self.assertEqual(reply["plan"], self.player()["plan"])
        self.assertEqual(reply["now"], self.clock.now)
        return json.loads(json.dumps(shared))

    def test_everyone_gets_the_same_plan_and_it_does_not_change(self):
        a = self.site.join(self.code, "Ann")["token"]
        self.assertEqual(self.plans(a), [])
        self.site.change(self.key, {"action": "all", "enabled": True})
        plan = self.plans(a)
        self.assertEqual([at - self.clock.now for at, _ in plan],
                         [START_DELAY + 20 * i for i in range(AHEAD + 1)])
        self.clock.now += START_DELAY + 20 * 2.5
        later = self.plans(a)
        self.assertEqual(later[:4], plan[2:])
        self.assertEqual(len(later), AHEAD + 1)
        self.clock.now += 1000  # nobody asked; it picks up on the same beat
        plan = self.plans(a)
        self.assertEqual((plan[0][0] - later[0][0]) % 20, 0)
        self.assertTrue(plan[0][0] <= self.clock.now < plan[1][0])
        self.site.change(self.key, {"action": "hidden", "hidden": True})
        reply = self.site.checkin({"token": a, "state": "running", "applied": 1})
        self.assertTrue(reply["plan"])  # their app still needs it
        self.assertEqual(reply["lobby"]["players"][0]["plan"], [])
        self.site.change(self.key, {"action": "all", "enabled": False})
        self.assertEqual(self.player()["plan"], [])

    def test_new_settings_keep_the_current_speed_until_the_new_plan_starts(self):
        a = self.site.join(self.code, "Ann")["token"]
        self.site.change(self.key, {"action": "all", "enabled": True})
        self.site.change(self.key, {"action": "interval", "interval": 7})
        self.assertEqual([at - self.clock.now for at, _ in self.plans(a)[:2]], [4, 11])
        self.clock.now += 5
        before = self.plans(a)
        self.site.change(self.key, {"action": "set", "id": self.player()["id"], "min": 3, "max": 4})
        after = self.plans(a)
        self.assertEqual(after[0], before[0])
        self.assertEqual([at - self.clock.now for at, _ in after[1:3]], [CHANGE_DELAY, CHANGE_DELAY + 7])
        self.assertTrue(all(3 <= v <= 4 for _, v in after[1:]))
        self.assertEqual(self.site.view(self.key)["interval"], 7)

    def test_older_apps_and_saved_lobbies_still_work(self):
        a = self.site.join(self.code, "Ann")["token"]
        see = lambda: self.site.checkin({"token": a, "state": "normal", "applied": 1})["lobby"]
        self.assertEqual(see()["players"][0]["interval"], 20)
        self.site.change(self.key, {"action": "set", "id": self.player()["id"], "min": 1,
                                    "max": 2, "interval": 9})
        self.assertEqual((see()["interval"], self.player()["max"]), (9, 2))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.json"
            old = json.loads(json.dumps(self.site.lobbies))
            del old[self.code]["interval"]
            old[self.code]["players"][a]["interval"] = 45.0
            path.write_text(json.dumps(old))
            self.site = Lobbies(path, self.clock)
            self.assertEqual(see()["interval"], 20)

    def test_creating_is_limited_per_visitor(self):
        for _ in range(MAX_CREATED):
            self.site.create("a")
        with self.assertRaises(ApiError) as e:
            self.site.create("a")
        self.assertEqual(e.exception.status, 429)
        self.site.create("b")
        self.clock.now += 61
        self.site.create("a")

    def test_a_full_site_drops_the_stalest_empty_lobby(self):
        self.site.join(self.code, "Ann")  # the oldest, but in use
        stale = self.site.create("stale")
        self.clock.now += 1
        for i in range(MAX_LOBBIES - 2):
            last = self.site.create(str(i))
        self.site.create("one more")
        self.assertEqual(len(self.site.lobbies), MAX_LOBBIES)
        self.assertNotIn(stale["code"], self.site.lobbies)
        self.assertIn(self.code, self.site.lobbies)
        self.assertIn(last["code"], self.site.lobbies)

    def test_rejoining_keeps_settings_and_state_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.json"
            self.site = Lobbies(path, self.clock)
            made = self.site.create()
            self.key = made["key"]
            a = self.site.join(made["code"], "Ann")["token"]
            self.site.change(self.key, {"action": "set", "id": self.player()["id"], "max": 3})
            self.site = Lobbies(path, self.clock)
            self.assertEqual(self.site.join(made["code"], "Anna", a)["token"], a)
            self.assertEqual((self.player()["name"], self.player()["max"]), ("Anna", 3))
            self.clock.now += 25 * 3600
            with self.assertRaises(ApiError):
                self.site.view(self.key)


class ClockTest(unittest.TestCase):
    def test_uses_the_fastest_reply_and_notices_a_changed_clock(self):
        mine = Clock()
        site = SiteClock(mine)
        site.heard(1000, 1002, 6000.2)  # slow and lopsided: 0.8 s off
        site.heard(1002, 1002.1, 6002.05)
        site.heard(1003, 1004, 6003.1)
        mine.now = 1010
        self.assertAlmostEqual(site.now(), 6010)
        site.heard(1010, 1010.1, 9000.05)
        self.assertAlmostEqual(site.now(), 9000)

    def test_reading_a_plan(self):
        plan = read_plan([[20, 3], [10, 2]])
        self.assertEqual([value_at(plan, t) for t in (9, 10, 19.9, 20, 99)], [None, 2, 2, 3, 3])
        self.assertEqual([next_after(plan, t) for t in (9, 10, 20)], [10, 20, float("inf")])


class SyncTest(Case):
    def test_changes_land_on_their_planned_moment(self):
        """With the driver's one-second wait and a site clock far from this PC's."""
        skew = 5000
        lobbies = Lobbies(clock=lambda: time.time() + skew)
        server = serve(lobbies, 0, "127.0.0.1")
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        made = lobbies.create()
        self.mode("wait")
        self.config.site = f"http://127.0.0.1:{server.server_address[1]}"
        runner = Runner(self.store, self.writer)
        client = Client(self.store, runner, self.config)
        runner.launch()
        client.launch()
        self.addCleanup(runner.join, 5)
        self.addCleanup(client.quit)
        client.join("Ann", made["code"])
        lobbies.change(made["key"], {"action": "interval", "interval": 3})
        lobbies.change(made["key"], {"action": "all", "enabled": True})
        plan = lobbies.view(made["key"])["players"][0]["plan"]
        wait_for(lambda: len(self.writes()) >= 5, 20)  # the original, then four speeds
        times = [float(t) + skew for t in (self.ra / "times.log").read_text().split()]
        for (at, value), wrote, when in zip(plan, self.writes()[1:], times[1:]):
            self.assertAlmostEqual(wrote, value * 1000, places=3)
            # The first is timed from a guess at how long writing takes, the rest from measuring.
            self.assertLess(abs(when - at), 0.7 if at == plan[0][0] else 0.35, f"{value} landed {when - at:+.2f} s off")
        print("\nlanded (s):", [round(w - p[0], 2) for p, w in zip(plan, times[1:])])
        me = client.lobby["players"][0]
        self.assertEqual(client.speed_of(me), value_at(me["plan"], client.site_clock.now()))


class EndToEnd(Case):
    """Real HTTP and real Runners; only the driver is fake."""

    def setUp(self):
        super().setUp()
        for name in ("START_DELAY", "CHANGE_DELAY"):  # the timing has its own test
            patch = mock.patch.object(lobby_server, name, 0.3)
            patch.start()
            self.addCleanup(patch.stop)
        self.lobbies = Lobbies()
        made = self.lobbies.create()
        self.code, self.key = made["code"], made["key"]
        self.server = self.open(0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def open(self, port):
        server = serve(self.lobbies, port, "127.0.0.1")
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def client(self, name="Ann"):
        self.config.site = self.url
        runner = Runner(self.store, self.writer)
        client = Client(self.store, runner, self.config)
        runner.launch()
        client.launch()
        self.addCleanup(runner.join, 5)
        self.addCleanup(client.quit)
        if name:
            client.join(name, self.code)
        return client

    def player(self):
        return self.lobbies.view(self.key)["players"][0]

    def enable(self, on=True, value=2.0):
        self.lobbies.change(self.key, {"action": "set", "id": self.player()["id"], "min": value,
                                       "max": value, "enabled": on})

    def test_follows_the_site(self):
        client = self.client()
        self.enable()
        wait_for(lambda: self.player()["applied"] == 2)
        self.assertEqual(self.writes()[-1], 2000)
        self.enable(value=0.5)
        wait_for(lambda: self.player()["applied"] == 0.5)
        client.toggle()
        wait_for(lambda: self.player()["state"] == "paused" and self.player()["applied"] == 1)
        self.assertRestored()
        client.toggle()
        wait_for(lambda: self.player()["applied"] == 0.5)
        self.enable(False)
        wait_for(lambda: self.player()["applied"] == 1)
        self.assertRestored()

    def test_quit_restores_and_reports(self):
        client = self.client()
        self.enable()
        wait_for(lambda: self.player()["applied"] == 2)
        client.quit()
        self.assertTrue(client.runner.join(5))
        self.assertRestored()
        self.assertEqual(self.player()["state"], "stopped")
        self.client(name=None)  # reopening goes back into the same lobby
        wait_for(lambda: self.player()["applied"] == 2)

    def test_losing_the_site_restores_then_reconnects(self):
        client = self.client()
        self.enable()
        wait_for(lambda: self.player()["applied"] == 2)
        port = self.server.server_address[1]
        self.server.shutdown()
        self.server.server_close()
        wait_for(lambda: not client.connected)
        self.assertEqual(client.runner.status.state, "running")  # a blip changes nothing
        wait_for(lambda: client.runner.status.state == "paused", 20)
        self.assertRestored()
        self.open(port)
        wait_for(lambda: client.runner.status.multiplier == 2)

    def test_removed_player_goes_back_to_normal(self):
        client = self.client()
        self.enable()
        wait_for(lambda: self.player()["applied"] == 2)
        self.lobbies.change(self.key, {"action": "remove", "id": self.player()["id"]})
        wait_for(lambda: client.token is None and client.runner.status.state == "paused")
        self.assertRestored()

    def test_ignores_an_unsafe_value(self):
        client = self.client()
        self.enable()
        wait_for(lambda: client.runner.status.multiplier == 2)
        for bad in ({"target": 5000}, {"plan": [[0, 1], [1, 5000]]}, {"plan": [[0, float("nan")]]}):
            self.lobbies.checkin = lambda body: bad
            client.message = ""
            wait_for(lambda: "outside" in client.message)
            self.assertEqual(client.runner.status.multiplier, 2)

    def test_the_app_can_host(self):
        client = self.client(name=None)
        client.create("Ann")
        wait_for(lambda: client.lobby)
        me = client.lobby["players"][0]
        self.assertTrue(me["you"] and me["host"])
        client.change(action="set", id=me["id"], min=2, max=2, enabled=True)
        wait_for(lambda: client.lobby["players"][0]["applied"] == 2)
        client.quit()
        self.assertTrue(client.runner.join(5))
        again = self.client(name=None)  # still the host after reopening
        wait_for(lambda: again.lobby and again.lobby["players"][0]["applied"] == 2)
        again.change(action="all", enabled=False)
        code = again.lobby["code"]
        again.leave()
        self.assertNotIn(code, self.lobbies.lobbies)
        self.assertIsNone(Membership(self.store).read())
        wait_for(lambda: again.runner.status.state == "paused")
        self.assertRestored()

    def test_changing_the_server_address(self):
        client = self.client(name=None)
        for typed, saved in (("192.168.1.5:8080", "http://192.168.1.5:8080"),
                             (" sens.example.com/ ", "https://sens.example.com")):
            client.set_site(typed)
            self.assertEqual(Config.load(self.store.config).site, saved)
        for bad in ("", "ftp://x", "a b", "http://", "x:notaport"):
            with self.subTest(bad), self.assertRaises(RandomizerError):
                client.set_site(bad)
        client.set_site(self.url)
        client.join("Ann", self.code)
        with self.assertRaises(RandomizerError):
            client.set_site("sens.example.com")

    def test_writer_failure_reaches_the_host(self):
        self.mode("fail")
        self.client()
        self.enable()
        wait_for(lambda: self.player()["state"] == "error")
        self.assertIn("writer.exe failed", self.player()["error"])

    def test_page_and_bad_requests(self):
        import urllib.request
        with urllib.request.urlopen(self.url) as r:
            self.assertIn(b"Sensitivity Lobby", r.read())
        with urllib.request.urlopen(self.url + "/icon.svg") as r:
            self.assertEqual(r.headers["Content-Type"], "image/svg+xml")
        with self.assertRaises(SiteError):
            post(self.url, "/api/create", {"padding": "x" * 5000})
        with self.assertRaises(SiteError):
            post(self.url, "/api/nothing", {})
        self.assertIn(post(self.url, "/api/create", {})["code"], self.lobbies.lobbies)

    @unittest.skipIf(os.name == "nt", "uses SIGKILL")
    def test_a_killed_app_is_restored_and_reported(self):
        app = subprocess.Popen(
            [sys.executable, "-c", APP, str(self.store.dir), str(self.ra), self.url, self.code],
            cwd=Path(__file__).parent.parent)
        wait_for(lambda: self.lobbies.view(self.key)["players"])
        self.enable()
        wait_for(lambda: self.player()["applied"] == 2)
        app.send_signal(signal.SIGKILL)
        app.wait()
        wait_for(lambda: self.player()["state"] == "stopped")
        self.assertRestored()
        self.assertIn("force-closed", self.lobbies.view(self.key)["events"][0]["what"])
        wait_for(lambda: Membership(self.store).read()["app"] == "")


APP = """
import sys, time
from sensrand import guardian
from sensrand.client import Client
from sensrand.core import Config, Runner, Store, Writer
state, ra, url, code = sys.argv[1:]
store = Store(state)
runner = Runner(store, lambda d: Writer([sys.executable, ra + "/fake_writer.py"]))
g = guardian.spawn(store, runner.session)
client = Client(store, runner, Config(ra, site=url))
runner.launch(); client.launch(); client.join("Ann", code)
time.sleep(60)
"""
