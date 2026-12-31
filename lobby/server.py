"""The lobby site: tells each player's app what its sensitivity should be.

Standard library only. The apps check in about once a second; there is no push.
Speeds are picked ahead of time, each with the moment it starts, so the apps and the
pages showing them all switch together instead of waiting to hear about it. Nobody may
know what is coming, so a speed is only sent out just before it starts.
"""
import hmac
import json
import logging
import math
import os
import random
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("lobby")

LOST_AFTER = 10           # seconds without a check-in
LOBBY_LIFETIME = 24 * 3600
AHEAD = 5                 # speeds planned after the current one
START_DELAY = 4           # seconds for the app to hear, check it can restore, and write
CHANGE_DELAY = 3          # the same without the check
APP_SOON = 12             # how early a player's app gets a speed: enough to outlast LOST_AFTER
SHOWN_SOON = 2.5          # and everything that shows it: enough for the slowest poll
DEFAULTS = {"interval": 20.0, "min": 0.6, "max": 1.6}
MAX_LOBBIES, MAX_PLAYERS, MAX_EVENTS = 200, 32, 60
MAX_CREATED = 10          # lobbies per visitor per minute
MAX_BODY = 4096
MIN_MULTIPLIER, MAX_MULTIPLIER, MIN_INTERVAL, MAX_INTERVAL = 0.1, 10.0, 3.0, 3600.0
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
STATES = {"normal", "running", "paused", "error"}
STOPPED = {"quit": "closed the app", "killed": "force-closed the app (or it crashed)",
           "left": "left the lobby"}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or not low <= value <= high:
        raise ApiError(400, f"{name} must be a number from {low:g} to {high:g}.")
    return float(value)


def text(value, limit, name):
    value = " ".join(value.split()) if isinstance(value, str) else ""
    value = "".join(c for c in value if c.isprintable())[:limit]
    if not value:
        raise ApiError(400, f"{name} is missing.")
    return value


def without_paths(error):
    """Apps up to version 3 sent file paths, which often hold a Windows user name."""
    return re.sub(r"""[\s:"'(]*(?<![A-Za-z])(?:[A-Za-z]:[\\/]|\\\\).*""", " (see app.log)", error, flags=re.S)


class Lobbies:
    """All state. Every public method takes the lock and is one transaction."""

    def __init__(self, path=None, clock=time.time, rng=random):
        self.path, self.clock, self.rng = path, clock, rng
        self.lock = threading.Lock()
        self.newest = 0    # the app version the site hands out, 0 if none
        self.created = []  # (time, visitor) over the last minute
        self.lobbies = {}
        if path and path.exists():
            try:
                self.lobbies = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                log.exception("ignoring damaged state file")
            for lobby in self.lobbies.values():
                if "min" not in lobby:  # saved when each player had their own settings
                    for p in lobby["players"].values():
                        p["plan"] = []
                for k, v in DEFAULTS.items():
                    lobby.setdefault(k, v)

    def _save(self):
        if self.path:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.lobbies), encoding="utf-8")
            os.replace(tmp, self.path)

    def _event(self, lobby, player, what, at=None):
        lobby["events"].append(
            {"at": at or self.clock(), "name": player["name"], "what": what})
        del lobby["events"][:-MAX_EVENTS]

    def _sweep(self):
        now = self.clock()
        for code in [c for c, l in self.lobbies.items() if now - l["used"] > LOBBY_LIFETIME]:
            del self.lobbies[code]
        for lobby in self.lobbies.values():
            for p in lobby["players"].values():
                if p["state"] in STATES and now - p["seen"] > LOST_AFTER:
                    p["state"] = "lost"
                    self._event(lobby, p, "lost contact", p["seen"] + LOST_AFTER)

    # --- host ---

    def create(self, visitor=""):
        """Open to anyone. The key, not the code, controls the lobby."""
        with self.lock:
            now = self.clock()
            self.created = [(t, v) for t, v in self.created if now - t < 60]
            if sum(v == visitor for _, v in self.created) >= MAX_CREATED:
                raise ApiError(429, "Too many new lobbies. Wait a minute.")
            self._sweep()
            if len(self.lobbies) >= MAX_LOBBIES:
                # An open host page keeps its lobby's "used" fresh.
                empty = [c for c, l in self.lobbies.items() if not l["players"]]
                if not empty:
                    raise ApiError(429, "Too many open lobbies.")
                del self.lobbies[min(empty, key=lambda c: self.lobbies[c]["used"])]
            self.created.append((now, visitor))
            code = ""
            while not code or code in self.lobbies:
                code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
            key = secrets.token_urlsafe(24)
            self.lobbies[code] = {"key": key, "used": now, "hidden": False, **DEFAULTS,
                                  "players": {}, "events": []}
            self._save()
            return {"code": code, "key": key}

    def _hosted(self, key):
        self._sweep()
        for code, lobby in self.lobbies.items():
            if isinstance(key, str) and hmac.compare_digest(
                    key.encode(), lobby["key"].encode()):
                lobby["used"] = self.clock()
                return code, lobby
        raise ApiError(403, "This lobby has ended.")

    def view(self, key):
        with self.lock:
            code, lobby = self._hosted(key)
            shown = ("id", "name", "state", "error", "enabled", "applied")
            return {"code": code, "hidden": lobby["hidden"], "now": self.clock(),
                    "interval": lobby["interval"], "min": lobby["min"], "max": lobby["max"],
                    "players": [{**{k: p[k] for k in shown},
                                 "plan": self._plan(lobby, p, SHOWN_SOON),
                                 "outdated": self._outdated(p)}
                                for p in lobby["players"].values()],
                    "events": lobby["events"][::-1]}

    def change(self, key, body):
        with self.lock:
            code, lobby = self._hosted(key)
            action = body.get("action")
            if action == "end":  # the apps hear "no longer in the lobby" and go back to normal
                del self.lobbies[code]
            elif action == "all":
                for p in lobby["players"].values():
                    self._enable(lobby, p, bool(body.get("enabled")))
            elif action == "hidden":
                lobby["hidden"] = bool(body.get("hidden"))
            elif action == "interval":
                self._pace(lobby, body.get("interval"))
            elif action == "range":
                self._range(lobby, body.get("min"), body.get("max"))
            elif action in ("set", "remove"):
                token, p = next(((t, p) for t, p in lobby["players"].items()
                                 if p["id"] == body.get("id")), (None, None))
                if p is None:
                    raise ApiError(404, "That player is gone.")
                if action == "remove":
                    del lobby["players"][token]
                else:
                    # Apps from before these were one setting for everyone.
                    if "min" in body or "max" in body:
                        self._range(lobby, body.get("min", lobby["min"]), body.get("max", lobby["max"]))
                    if "interval" in body:
                        self._pace(lobby, body["interval"])
                    if "enabled" in body:
                        self._enable(lobby, p, bool(body["enabled"]))
            else:
                raise ApiError(400, "Unknown action.")
            self._save()
            return {}

    def _pace(self, lobby, seconds):
        seconds = number(seconds, MIN_INTERVAL, MAX_INTERVAL, "Seconds")
        if seconds != lobby["interval"]:
            lobby["interval"] = seconds
            for p in lobby["players"].values():
                self._replan(lobby, p)

    def _range(self, lobby, low, high):
        """Every speed of every player is picked from this range."""
        low = number(low, MIN_MULTIPLIER, MAX_MULTIPLIER, "Min")
        high = number(high, MIN_MULTIPLIER, MAX_MULTIPLIER, "Max")
        if low > high:
            raise ApiError(400, "Min can't be larger than max.")
        if (low, high) != (lobby["min"], lobby["max"]):
            lobby.update(min=low, max=high)
            for p in lobby["players"].values():
                self._replan(lobby, p)

    def _enable(self, lobby, p, enabled):
        if enabled != p["enabled"]:
            p.update(enabled=enabled, plan=[])
            self._plan(lobby, p)

    # --- the plan: [[when it starts, speed], ...], the current one first ---

    def _pick(self, lobby):
        # Even on a ratio scale, so 0.5x is as likely as 2x.
        low, high = lobby["min"], lobby["max"]
        pick = math.exp(self.rng.uniform(math.log(low), math.log(high)))
        return min(max(round(pick, 3), low), high)

    def _plan(self, lobby, p, soon=math.inf):
        """Brings a player's plan up to date and returns the part starting within `soon`
        seconds. It is a copy, since replies are turned into text after the lock is let go."""
        now, every, plan = self.clock(), lobby["interval"], p.setdefault("plan", [])
        if not p["enabled"]:
            plan.clear()
            return []
        if not plan:
            plan.append([round(now + START_DELAY, 3), self._pick(lobby)])
        missed = int((now - plan[-1][0]) // every)
        if missed > 0:  # nobody asked for a while; keep to the same beat
            plan[:] = [[round(plan[-1][0] + missed * every, 3), self._pick(lobby)]]
        while len(plan) > 1 and plan[1][0] <= now:
            del plan[0]
        while len(plan) <= AHEAD:
            plan.append([round(plan[-1][0] + every, 3), self._pick(lobby)])
        return [list(e) for e in plan if e[0] <= now + soon]

    def _replan(self, lobby, p):
        """New speeds for new settings. The current one stays until the first starts."""
        plan, now = self._plan(lobby, p), self.clock()
        if plan:
            current = [e for e in plan if e[0] <= now]
            start = now + CHANGE_DELAY if current else max(now + CHANGE_DELAY, plan[0][0])
            p["plan"] = current + [[round(start, 3), self._pick(lobby)]]
            self._plan(lobby, p)

    def _outdated(self, p):
        return p["state"] in STATES and p.get("version", 0) < self.newest

    # --- player ---

    def join(self, code, name, token=None, key=None):
        name = text(name, 24, "Your name")
        code = text(code, 12, "The join code").upper().replace(" ", "")
        with self.lock:
            self._sweep()
            lobby = self.lobbies.get(code)
            if lobby is None:
                raise ApiError(404, "No lobby has that code.")
            now = self.clock()
            p = lobby["players"].get(token) if isinstance(token, str) else None
            if p is None:
                if len(lobby["players"]) >= MAX_PLAYERS:
                    raise ApiError(429, "That lobby is full.")
                token = secrets.token_urlsafe(24)
                p = lobby["players"][token] = {
                    "id": secrets.token_hex(4),
                    "enabled": False, "plan": []}
            host = isinstance(key, str) and hmac.compare_digest(key.encode(), lobby["key"].encode())
            p.update(name=name, state="normal", error="", applied=1.0, seen=now, host=host)
            lobby["used"] = now
            self._event(lobby, p, "joined")
            self._save()
            return {"token": token}

    def _player(self, token):
        for lobby in self.lobbies.values():
            if isinstance(token, str) and token in lobby["players"]:
                return lobby, lobby["players"][token]
        raise ApiError(404, "You are no longer in the lobby.")

    def checkin(self, body):
        state = body.get("state")
        if state not in STATES:
            raise ApiError(400, "Unknown state.")
        applied = number(body.get("applied"), MIN_MULTIPLIER, MAX_MULTIPLIER, "Applied")
        error = body.get("error")
        error = without_paths(" ".join(error.split()))[:200] if isinstance(error, str) else ""
        version = body.get("version")
        version = version if type(version) is int and 0 <= version < 10**9 else 0
        with self.lock:
            self._sweep()
            lobby, p = self._player(body.get("token"))
            now, before = self.clock(), p["state"]
            if state != before:
                if state == "paused":
                    self._event(lobby, p, "paused with the hotkey or menu")
                elif state == "error":
                    self._event(lobby, p, f"has a problem: {error}")
                elif before == "paused":
                    self._event(lobby, p, "resumed")
                elif before not in STATES:
                    self._event(lobby, p, "reconnected")
            p.update(state=state, error=error, applied=applied, seen=now, version=version)
            lobby["used"] = now
            plan = self._plan(lobby, p)
            following = next((at for at, _ in plan if at > now), None)
            plan = [e for e in plan if e[0] <= now + APP_SOON]
            # "next" is only when, never what. "target" is for apps from before there was a plan.
            return {"now": now, "plan": plan, "next": following, "newest": self.newest,
                    "target": plan[0][1] if plan and plan[0][0] <= now else None,
                    "hidden": lobby["hidden"], "lobby": self._roster(lobby, p)}

    def _roster(self, lobby, me):
        """What every player may see: no keys or tokens, and no speeds if hidden."""
        code = next(c for c, l in self.lobbies.items() if l is lobby)
        players = []
        for p in lobby["players"].values():
            shown = {k: p[k] for k in ("id", "name", "state", "enabled")}
            live = p["state"] in STATES and not lobby["hidden"]
            shown.update({k: lobby[k] for k in DEFAULTS})  # where apps from before these were shared look
            players.append({**shown, "host": p.get("host", False), "you": p is me,
                            "outdated": self._outdated(p),
                            "applied": p["applied"] if live else None,
                            "plan": self._plan(lobby, p, SHOWN_SOON) if live else []})
        return {"code": code, **{k: lobby[k] for k in DEFAULTS}, "players": players,
                "events": lobby["events"][:-6:-1]}

    def stopped(self, token, reason):
        if reason not in STOPPED:
            raise ApiError(400, "Unknown reason.")
        with self.lock:
            self._sweep()
            lobby, p = self._player(token)
            p.update(state="stopped", seen=self.clock(), applied=1.0)
            self._event(lobby, p, STOPPED[reason])
            self._save()
            return {}


PAGE = Path(__file__).with_name("index.html")
ICON = Path(__file__).with_name("icon.svg")
RELEASES = "https://github.com/ryan-schunk/sens-randomizer/releases"
INSTALLER = RELEASES + "/latest/download/SensRandSetup.exe"


class Handler(BaseHTTPRequestHandler):
    lobbies = None
    release = None  # what launcher.py needs to know about the newest one
    timeout = 15
    protocol_version = "HTTP/1.1"

    def reply(self, status, body, kind="application/json", extra=()):
        """`body` is JSON-able, or bytes."""
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in [("Content-Type", kind), ("Content-Length", str(len(body))),
                     ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"), *extra]:
            self.send_header(k, v)
        if self.headers.get("X-Forwarded-Proto") == "https":  # browsers then stop trying http
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def insecure(self):
        """Came to the public site over http://. Only the proxy in front of it says so;
        a site at home has no certificate, so there http is fine."""
        return self.headers.get("X-Forwarded-Proto") == "http"

    def do_GET(self):
        path = self.path.split("?")[0]
        if self.insecure() and self.headers.get("Host"):
            self.reply(301, b"", extra=[("Location", f"https://{self.headers['Host']}{self.path}")])
        elif path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/icon.svg":
            self.reply(200, ICON.read_bytes(), "image/svg+xml")
        elif path == "/healthz":
            self.reply(200, {"ok": True})
        elif path == "/download":  # nothing to install is kept here
            self.reply(302, b"", extra=[("Location", INSTALLER)])
        elif path == "/update" and self.release:
            self.reply(200, self.release)
        else:
            self.reply(404, {"error": "Not found."})

    do_HEAD = do_GET

    def do_POST(self):
        try:
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_BODY:
                self.close_connection = True
                raise ApiError(413, "Bad request size.")
            try:
                body = json.loads(self.rfile.read(size))
            except ValueError:
                body = None
            if self.insecure():
                raise ApiError(400, "Use https:// at the start of the server address.")
            if not isinstance(body, dict):
                raise ApiError(400, "Expected JSON.")
            calls = {
                "/api/create": lambda b: self.lobbies.create(
                    self.headers.get("CF-Connecting-IP") or self.client_address[0]),
                "/api/view": lambda b: self.lobbies.view(b.get("key")),
                "/api/change": lambda b: self.lobbies.change(b.get("key"), b),
                "/api/join": lambda b: self.lobbies.join(b.get("code"), b.get("name"), b.get("token"), b.get("key")),
                "/api/checkin": self.lobbies.checkin,
                "/api/stopped": lambda b: self.lobbies.stopped(b.get("token"), b.get("reason"))}
            if self.path not in calls:
                raise ApiError(404, "Not found.")
            self.reply(200, calls[self.path](body))
        except ApiError as e:
            self.reply(e.status, {"error": str(e)})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            log.exception("request failed")
            self.reply(500, {"error": "Something went wrong on the site."})

    def log_message(self, *args):
        pass  # a line per check-in would drown everything else


def read_release(path):
    """{"version", "runtime"} of the newest release, which the build puts beside this file."""
    try:
        about = json.loads(path.read_text(encoding="utf-8"))
        return {"version": int(about["version"]), "runtime": int(about["runtime"])}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        log.exception("ignoring damaged release file")
        return None


def serve(lobbies, port, host="0.0.0.0", release=None):
    if release:
        lobbies.newest = release["version"]
        release = {"url": f"{RELEASES}/download/v{release['version']}/SensRandUpdate.bin", **release}
    handler = type("LobbyHandler", (Handler,), {"lobbies": lobbies, "release": release})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    data = Path(os.environ.get("DATA_DIR", "/data"))
    data.mkdir(parents=True, exist_ok=True)
    server = serve(Lobbies(data / "lobbies.json"), int(os.environ.get("PORT", "8080")),
                   release=read_release(PAGE.with_name("release.json")))
    log.info("listening on %s", server.server_address)
    server.serve_forever()


if __name__ == "__main__":
    main()
