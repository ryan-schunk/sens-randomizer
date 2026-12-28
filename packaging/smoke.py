"""Opens the installed app in a lobby full of made-up players, checks that it and
its guardian talk to the site, and takes a screenshot. Then has the site offer it good,
broken and forged updates. Used by the build, on Windows.
Usage: python packaging/smoke.py <SensRand.exe> <screenshot.png> <screenshot of the mini window.png>"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).parent.parent))
import launcher
from bundle import pack
from lobby.server import Lobbies, serve

lobbies = Lobbies()
server = serve(lobbies, 0, "127.0.0.1")
offered = b""


class Site(server.RequestHandlerClass):
    """Also hands out updates, which really come from GitHub."""

    def do_GET(self):
        if self.path == "/offered":
            self.reply(200, offered, "application/octet-stream")
        else:
            super().do_GET()


server.RequestHandlerClass = Site
threading.Thread(target=server.serve_forever, daemon=True).start()
site = f"http://127.0.0.1:{server.server_address[1]}"
made = lobbies.create()
code, key = made["code"], made["key"]
token = lobbies.join(code, "Alex", None, key)["token"]
state = Path(os.environ["LOCALAPPDATA"]) / "sensitivity-randomizer"
state.mkdir(exist_ok=True)
(state / "config.json").write_text(json.dumps({"site": site, "name": "Alex", "code": code}))
(state / "lobby.json").write_text(json.dumps({"site": site, "token": token, "app": "", "key": key}))
bots = []
for name, status in (("Sam", "running"), ("Marcus", "running"), ("Jo", "paused"), ("Dee", "normal")):
    bot = lobbies.join(code, name)["token"]
    lobbies.lobbies[code]["players"][bot].update(enabled=status != "normal")
    bots.append((bot, status))


def play():
    speeds = {}
    while True:
        for bot, status in bots:
            speeds[bot] = lobbies.checkin({"token": bot, "state": status, "applied": speeds.get(bot) or 1.0
                                           if status == "running" else 1.0})["target"]
        time.sleep(1)


def me():
    return lobbies.view(key)["players"][0]


def wait(what, check):
    end = time.monotonic() + 25
    while not check():
        if time.monotonic() > end:
            log = state / "app.log"
            sys.exit(f"Never happened: {what}\n{me()}\n{log.read_text() if log.exists() else 'no log'}")
        time.sleep(0.2)


threading.Thread(target=play, daemon=True).start()
lobbies.lobbies[code]["players"][token]["state"] = "stopped"
built_in = launcher.read_about(Path("build/builtin.app").read_bytes())[0]
key_pem = os.environ["UPDATE_KEY"]


def offer(data):
    global offered
    offered = data
    version, runtime = launcher.read_about(data)
    Site.release = {"version": version, "runtime": runtime, "url": site + "/offered"}
    lobbies.newest = version


def try_app(expected, screenshot=None):
    """Opens the app, checks which version ends up running, and force-closes it."""
    player = lobbies.lobbies[code]["players"][token]
    player.update(state="stopped", version=None)
    app = subprocess.Popen([sys.argv[1]])
    wait("the app checked in", lambda: player["state"] == "normal")
    time.sleep(4)  # long enough to count as having started
    assert player["version"] == expected, f"Version {player['version']} runs, not {expected}"
    if screenshot:
        ImageGrab.grab().save(screenshot)
    # By name: after a failed update the app has started itself again.
    subprocess.run(["taskkill", "/F", "/IM", "SensRand.exe"], check=True)
    wait("the guardian reported the kill", lambda: player["state"] == "stopped")
    app.wait(10)
    print(f"ok: version {expected}", flush=True)


try:
    config = json.loads((state / "config.json").read_text())
    (state / "config.json").write_text(json.dumps({**config, "mini": True}))
    try_app(built_in, sys.argv[3])
    config = json.loads((state / "config.json").read_text())
    (state / "config.json").write_text(json.dumps({**config, "mini": False}))
    offer(pack(built_in + 1, key_pem))
    try_app(built_in + 1, sys.argv[2])
    offer(pack(built_in + 2, key_pem, replace={"sensrand/window.py": b"raise ImportError('broken on purpose')"}))
    try_app(built_in + 1)
    forged = bytearray(pack(built_in + 3, key_pem))
    forged[100] ^= 1
    offer(bytes(forged))
    try_app(built_in + 1)
    offer(pack(built_in + 4, key_pem))
    try_app(built_in + 4)
finally:
    print((state / "launcher.log").read_text())
print("The installed app and its guardian work, and so do updates.")
