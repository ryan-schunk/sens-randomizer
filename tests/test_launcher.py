import http.client
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import launcher
from lobby import server as lobby_server
from lobby.server import Lobbies, read_release, serve

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "packaging"))
from bundle import pack, sign

GOOD = """
def main(info):
    info.running()
    return VERSION
"""


def setUpModule():
    global KEY, OTHER_KEY
    logging.getLogger("launcher").setLevel(logging.CRITICAL)
    KEY, OTHER_KEY = (subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
        capture_output=True, text=True, check=True).stdout for _ in "ab")
    modulus = subprocess.run(["openssl", "rsa", "-noout", "-modulus"], input=KEY,
                             capture_output=True, text=True, check=True).stdout
    patch = mock.patch.object(launcher, "PUBLIC_KEY", int(modulus.split("=")[1], 16))
    patch.start()
    unittest.addModuleCleanup(patch.stop)


def app(version, tray=GOOD, key=None, runtime=1, **files):
    code = {f"sensrand/{k}.py": v.encode() for k, v in files.items()}
    return pack(version, key or KEY, runtime, {
        "sensrand/tray.py": tray.replace("VERSION", str(version)).encode(), **code})


class LauncherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.builtin = self.dir / "builtin.app"
        self.builtin.write_bytes(app(5))
        self.restarts = 0
        self.elsewhere = None
        # Loading a version replaces the sensrand modules other tests use.
        saved = {k: v for k, v in sys.modules.items() if k.split(".")[0] == "sensrand"}
        path = list(sys.path)

        def put_back():
            self.forget()
            sys.modules.update(saved)
            sys.path[:] = path
        self.addCleanup(put_back)
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def forget(self):
        for name in [m for m in sys.modules if m.split(".")[0] == "sensrand"]:
            del sys.modules[name]

    def versions(self):
        return launcher.Versions(self.dir / "versions", self.builtin)

    def site(self, data):
        server = serve(Lobbies(), 0, "127.0.0.1")
        url = f"http://127.0.0.1:{server.server_address[1]}"
        version, runtime = launcher.read_about(data)

        class Site(server.RequestHandlerClass):
            release = {"version": version, "runtime": runtime, "url": self.elsewhere or url + "/offered"}

            def do_GET(self):
                if self.path == "/offered":
                    self.reply(200, data)
                else:
                    super().do_GET()
        server.RequestHandlerClass = Site
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return url

    def open(self, data=None):
        """Opens the app as if from the Start menu; returns the version that ran."""
        self.forget()
        address = self.site(data) if data else "http://127.0.0.1:9"

        def again():
            self.restarts += 1
            return self.open(data)
        with mock.patch.object(launcher, "site_address", lambda: address):
            return launcher.run_app(self.versions(), again)

    def test_updates_once_and_keeps_working_without_the_site(self):
        self.assertEqual(self.open(), 5)
        self.assertEqual(self.open(app(6)), 6)
        with mock.patch.object(launcher.Versions, "add", side_effect=AssertionError("fetched again")):
            self.assertEqual(self.open(app(6)), 6)
        self.assertEqual(self.open(), 6)
        self.assertEqual(self.open(app(4)), 6)  # never backwards

    def test_goes_back_when_an_update_does_not_start(self):
        self.open(app(6))
        for version, broken in ((7, "syntax error"), (8, "def main(info):\n raise ValueError"),
                                (9, "import no_such_library")):
            self.assertEqual(self.open(app(version, broken)), 6)
        self.assertEqual(self.restarts, 3)
        self.assertEqual(self.open(app(9, "import no_such_library")), 6)
        self.assertEqual(self.restarts, 3)  # not tried again
        self.assertEqual(self.open(app(10)), 10)

    def test_gives_up_on_an_update_that_dies_without_a_word(self):
        class Died(BaseException):
            pass
        dies = "from tests.test_launcher import died\ndef main(info): died()"
        with mock.patch(f"{__name__}.died", side_effect=Died):
            for _ in range(launcher.TRIES):
                with self.assertRaises(Died):
                    self.open(app(6, dies))
        self.assertEqual(self.open(app(6, dies)), 5)

    def test_closing_early_is_not_a_failure(self):
        for _ in range(launcher.TRIES + 2):
            self.assertEqual(self.open(app(6, "def main(info): return VERSION")), 6)

    def test_a_crash_later_on_does_not_go_back(self):
        crashes = "def main(info):\n info.running()\n raise ValueError"
        self.assertEqual(self.open(app(6, crashes)), 1)
        self.assertEqual((self.restarts, self.versions().usable()), (0, [6, 5]))

    def test_refuses_what_we_did_not_sign(self):
        good = app(6)
        size = len(sign(b"", KEY))
        flipped = bytearray(good)
        flipped[-30] ^= 1
        for bad in (app(6, key=OTHER_KEY), bytes(flipped), good[size:], bytes(size) + good[size:],
                    good + b"x", b"", b"junk" * 200):
            with self.assertRaises(launcher.Refused):
                self.versions().add(bad)
        self.assertEqual(self.open(app(6, key=OTHER_KEY)), 5)
        # Nor if it is put straight into the folder, or a real one is renamed.
        (self.dir / "versions" / "9.app").write_bytes(app(9, key=OTHER_KEY))
        (self.dir / "versions" / "8.app").write_bytes(good)
        self.assertEqual(self.open(), 5)

    def test_downloads_only_from_our_releases(self):
        for self.elsewhere in ("http://192.168.0.1/reboot", "file:///etc/passwd",
                               "https://github.com/someone/else/releases/x"):
            with self.assertLogs("launcher", "WARNING") as logs:
                self.assertEqual(self.open(app(6)), 5)
            self.assertIn("won't download", logs.output[0])

    def test_says_when_a_new_installer_is_needed(self):
        tells = "def main(info): return info.needs_installer, info.gave_up"
        self.builtin.write_bytes(app(5, tells))
        self.assertEqual(self.open(app(6, runtime=launcher.RUNTIME + 1)), (True, False))
        self.assertEqual(self.open(app(6, "oops oops")), (False, True))
        self.assertEqual(self.open(), (False, False))

    def test_a_newer_installer_replaces_older_updates(self):
        self.open(app(6))
        self.builtin.write_bytes(app(7))
        self.assertEqual(self.open(), 7)
        self.assertEqual(list((self.dir / "versions").glob("*.app")), [])

    def test_keeps_only_a_few_old_versions(self):
        for version in range(6, 12):
            self.assertEqual(self.open(app(version)), version)
        self.assertEqual(self.versions().usable(), [11, 10, 9, 5])

    def test_helpers_use_the_same_version_or_the_installers_own(self):
        self.builtin.write_bytes(app(5, guardian="word = 5"))
        self.versions().add(app(6, guardian="word = 6"))
        load = lambda: (self.forget(), launcher.run_helper("sensrand.guardian", self.versions()).word)[1]
        with mock.patch.dict(os.environ, {"SENSRAND_VERSION": "6"}):
            self.assertEqual(load(), 6)
        self.assertEqual(load(), 5)  # from the Start menu: 6 hasn't been seen to work
        self.versions().works(6)
        self.assertEqual(load(), 6)
        self.versions().add(app(7, guardian="nonsense nonsense"))
        with mock.patch.dict(os.environ, {"SENSRAND_VERSION": "7"}):
            self.assertEqual(load(), 5)

    def test_a_silent_site_does_not_keep_the_app_shut(self):
        update = threading.Thread(target=threading.Event().wait, daemon=True)
        update.fetching = False
        update.start()
        with mock.patch.dict(sys.modules, {"tkinter": None}):
            launcher.wait_for(update, 1)
        self.assertTrue(update.is_alive())

    def test_the_site_address_comes_from_the_apps_settings(self):
        self.assertEqual(launcher.site_address(), launcher.SITE)
        launcher.state_dir().mkdir()
        (launcher.state_dir() / "config.json").write_text(json.dumps({"site": "http://10.0.0.2:80/"}))
        self.assertEqual(launcher.site_address(), "http://10.0.0.2:80")

    def test_the_launcher_and_app_agree_on_places(self):
        from sensrand import core
        self.assertEqual(core.default_state_dir(), launcher.state_dir())
        self.assertEqual(core.Config().site, launcher.SITE)


def died():
    pass


class SiteTest(unittest.TestCase):
    def test_everyone_sees_who_is_behind(self):
        site = Lobbies()
        site.newest = 7
        made = site.create()
        old, new, ancient = (site.join(made["code"], n)["token"] for n in ("Old", "New", "Ancient"))
        for token, body in ((old, {"version": 6}), (new, {"version": 7}), (ancient, {}),
                            (ancient, {"version": "9"}), (ancient, {"version": True})):
            answer = site.checkin({"token": token, "state": "normal", "applied": 1, **body})
        self.assertEqual(answer["newest"], 7)
        for players in (answer["lobby"]["players"], site.view(made["key"])["players"]):
            self.assertEqual([p["outdated"] for p in players], [True, False, True])
        site.newest = 0
        self.assertFalse(any(p["outdated"] for p in site.view(made["key"])["players"]))

    def test_points_to_github_for_downloads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "release.json"
            self.assertIsNone(read_release(path))
            path.write_text("junk")
            with self.assertLogs("lobby"):
                self.assertIsNone(read_release(path))
            path.write_text('{"version": 7, "runtime": 1}')
            lobbies = Lobbies()
            server = serve(lobbies, 0, "127.0.0.1", release=read_release(path))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        link = http.client.HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(link.close)
        link.request("GET", "/update")
        about = json.loads(link.getresponse().read())
        self.assertEqual((about["version"], about["runtime"], lobbies.newest), (7, 1, 7))
        self.assertEqual(about["url"], launcher.RELEASES + "download/v7/SensRandUpdate.bin")
        link.request("GET", "/download")
        answer = link.getresponse()
        self.assertEqual((answer.status, answer.read()), (302, b""))
        self.assertEqual(answer.headers["Location"], lobby_server.DOWNLOAD_PAGE)
        home, host = lobby_server.PAGE.read_text(encoding="utf-8").split('<section id="host"')
        for part in home, host:  # only one of them is ever on screen
            self.assertIn(f'href="{lobby_server.DOWNLOAD_PAGE}"', part)
