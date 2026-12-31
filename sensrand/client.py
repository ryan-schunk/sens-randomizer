"""Follows the lobby site: checks in every second and applies what it says.

The site only ever supplies multipliers and when each starts. They are range-checked
here, so nothing the site sends can do more than change mouse speed within the usual
limits. Each change starts early enough to land on its moment by the site's clock.
"""
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

from .core import (MAX_MULTIPLIER, MIN_MULTIPLIER, Config, RandomizerError, atomic_write)

log = logging.getLogger("sensrand")
CHECK_SECONDS = 1.0
LOST_AFTER = 10.0        # without the site for this long, go back to normal
HOLD_SECONDS = 86400.0   # the site times the changes, not the Runner


class SiteError(RandomizerError):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def post(site, path, body, timeout=4):
    request = urllib.request.Request(
        site.rstrip("/") + path, json.dumps(body).encode(),
        {"Content-Type": "application/json", "User-Agent": "SensRand/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            answer = json.loads(r.read(65536))
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read(65536))["error"]
        except (ValueError, KeyError, TypeError, OSError):
            # Not our site's answer (a proxy's, say), so not a verdict on us.
            raise SiteError(f"The site answered with an error ({e.code}).")
        raise SiteError(str(message), e.code)
    except (OSError, ValueError) as e:
        log.warning("%s%s failed: %s", site, path, e)
        raise SiteError(f"Can't reach {site}. Check your internet connection, "
                        "or the server address in Settings.")
    if not isinstance(answer, dict):
        raise SiteError("The site sent something unexpected.")
    return answer


class Membership:
    """This PC's place in a lobby, on disk so the guardian can report a kill.
    `app` is the running app's session, or "" after a clean exit."""

    def __init__(self, store):
        self.path = store.dir / "lobby.json"

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and data.get("token") else None
        except (FileNotFoundError, ValueError):
            return None

    def write(self, site, token, app, key=None):
        """`key` controls the lobby; only the player who created it has one."""
        atomic_write(self.path, json.dumps(
            {"site": site, "token": token, "app": app, "key": key}).encode())

    def clear(self):
        self.path.unlink(missing_ok=True)


def report_killed(store, session):
    member = Membership(store).read()
    if member and member.get("app") == session:
        post(member["site"], "/api/stopped", {"token": member["token"], "reason": "killed"})
        if Membership(store).read() == member:  # else the app was opened again
            Membership(store).write(member["site"], member["token"], "", member.get("key"))


def for_others(error):
    """An error as the rest of the lobby may see it. A file's path often holds the
    person's Windows user name, so everything from a path on is left out."""
    return re.sub(r"""[\s:"'(]*(?<![A-Za-z])(?:[A-Za-z]:[\\/]|\\\\).*""", " (see app.log)", error, flags=re.S)


class SiteClock:
    """The site's time, whatever this PC's clock says. Each reply gives an estimate
    that is off by at most half its round trip, so the fastest recent one is used."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.samples = deque(maxlen=20)  # (round trip, site time minus ours)

    def heard(self, sent, got, site_now):
        trip, offset = got - sent, site_now - (sent + got) / 2
        if self.samples:
            best, known = min(self.samples)
            if abs(offset - known) > (trip + best) / 2 + 0.25:
                self.samples.clear()  # a clock was changed, or the PC slept
        self.samples.append((trip, offset))

    def now(self):
        return self.clock() + (min(self.samples)[1] if self.samples else 0)


def read_plan(raw):
    """[(when it starts, multiplier), ...] in order; refuses anything unsafe."""
    try:
        plan = [(float(at), float(value)) for at, value in raw]
    except (TypeError, ValueError):
        raise SiteError("The site sent something unexpected.")
    if any(math.isnan(at) or not MIN_MULTIPLIER <= value <= MAX_MULTIPLIER for at, value in plan):
        raise SiteError("The site sent a sensitivity outside the allowed range.")
    return sorted(plan)


def value_at(plan, when):
    return next((value for at, value in reversed(plan) if at <= when), None)


def next_after(plan, when):
    return next((at for at, _ in plan if at > when), math.inf)


def read_lobby(raw):
    """The lobby as the window shows it, or None if the site sent nonsense."""
    try:
        low, high = (float(raw[k]) for k in ("min", "max"))
        every = float(raw["interval"])
        if not 0 < low <= high < math.inf or not 0 < every < math.inf:
            return None
        return {"code": str(raw["code"]), "interval": every, "min": low, "max": high,
                "players": [{
                    "id": str(p["id"]), "name": str(p["name"]), "state": str(p["state"]),
                    "enabled": bool(p["enabled"]),
                    "host": bool(p["host"]), "you": bool(p["you"]),
                    "outdated": bool(p.get("outdated")),
                    "applied": None if p["applied"] is None else float(p["applied"]),
                    "plan": read_plan(p.get("plan") or [])}
                    for p in raw["players"]],
                "events": [(float(e["at"]), str(e["name"]), str(e["what"]))
                           for e in raw["events"]]}
    except (KeyError, TypeError, ValueError, SiteError):
        return None


class Client:
    def __init__(self, store, runner, config, clock=time.monotonic, version=0):
        self.version = version
        self.newest = 0          # the version the site has
        self.store, self.runner, self.config, self.clock = store, runner, config, clock
        self.member = Membership(store)
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.token = None
        self.key = None          # set if this player created the lobby
        self.lobby = None        # see read_lobby
        self.paused = False
        self.hidden = False
        self.connected = False
        self.message = ""
        self.site_clock = SiteClock(clock)
        self.moved = threading.Event()  # the plan may have changed
        self._plan = []          # this player's, see read_plan
        self._next = None        # when this player's speed changes next, by the site's clock
        self._reached = -math.inf  # how far through it, by the site's clock
        self._applied = None     # last target handed to the Runner
        self._heard = 0.0
        self._quit = False
        self._thread = threading.Thread(target=self._loop, name="lobby", daemon=True)
        self._follower = threading.Thread(target=self._follow_loop, name="plan", daemon=True)
        saved = self.member.read()
        if saved and saved.get("site") == config.site:
            self.token, self.key = saved["token"], saved.get("key")
            self.member.write(config.site, self.token, runner.session, self.key)

    def launch(self):
        self._thread.start()
        self._follower.start()

    # --- what the person does ---

    def set_site(self, address):
        address = address.strip()
        if "://" not in address:  # home servers rarely have a certificate
            host = address.split("/")[0].split(":")[0]
            address = ("http://" if host.replace(".", "").isdigit() or host == "localhost"
                       else "https://") + address
        try:
            parts = urllib.parse.urlsplit(address)
            valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
        except ValueError:
            valid = False
        if not valid or any(c.isspace() for c in address):
            raise RandomizerError("That server address doesn't look right.")
        address = address.rstrip("/")
        with self.lock:
            if self.token and address != self.config.site:
                raise RandomizerError("Leave the lobby before changing the server address.")
            self.config.site = address
            self.config.save(self.store.config)

    def create(self, name):
        if not name:
            raise RandomizerError("Enter your name first.")
        made = post(self.config.site, "/api/create", {})
        self.join(name, made["code"], made["key"])

    def change(self, **what):
        """A host's change. The next check-in brings the result back."""
        post(self.config.site, "/api/change", {"key": self.key, **what})
        self.wake.set()

    def join(self, name, code, key=None):
        old = self.token or (self.member.read() or {}).get("token")
        token = post(self.config.site, "/api/join",
                     {"name": name, "code": code, "token": old, "key": key})["token"]
        with self.lock:
            self.token, self.key, self.lobby = token, key, None
            self.paused, self.message = False, ""
            self.member.write(self.config.site, token, self.runner.session, key)
            self.config.name, self.config.code = name, code
            self.config.save(self.store.config)
        self.wake.set()

    def toggle(self):
        with self.lock:
            if self.runner.status.state == "restore_failed":
                self.runner.pause()  # tries the restore again
                return
            if self.token:
                self.paused = not self.paused
            if self.paused or not self.token:
                self._apply(None)
        self.moved.set()
        self.wake.set()

    def leave(self):
        """A host who leaves ends the lobby: nobody else could control it."""
        if self.key:
            try:
                self.change(action="end")
            except SiteError as e:
                if e.status != 403:  # 403 means it had already ended
                    raise
        self._stop("left")
        self.key = None
        self.member.clear()

    def quit(self):
        """Restores and reports. Returns once the site knows, or can't be told."""
        self._quit = True
        self.runner.shutdown()
        token = self._stop("quit")
        if token:
            self.member.write(self.config.site, token, "", self.key)
        self.wake.set()

    def _stop(self, reason):
        with self.lock:
            token, self.token = self.token, None
            self.connected, self.lobby = False, None
            self._drop_plan()
        if token:
            try:
                post(self.config.site, "/api/stopped", {"token": token, "reason": reason})
            except SiteError as e:
                log.warning("could not report %s: %s", reason, e)
        return token

    # --- following the site ---

    def report(self):
        s = self.runner.status
        if s.error or s.state == "restore_failed":
            state = "error"
        elif self.paused:
            state = "paused"
        else:
            state = "running" if s.state == "running" else "normal"
        return {"token": self.token, "state": state, "applied": s.multiplier, "error": for_others(s.error),
                "version": self.version}

    def _apply(self, target):
        """Call with the lock held."""
        if target is None or self.paused:
            self._applied = None
            if self.runner.wants_running:
                self.runner.pause()
        elif target != self._applied:
            self._applied = target
            self.runner.start(Config(self.config.rawaccel_dir, target, target, HOLD_SECONDS))

    def _drop_plan(self):
        """Call with the lock held."""
        self._plan, self._next = [], None
        self._apply(None)

    def follow(self):
        """Applies what the plan says and returns the seconds until it says more."""
        with self.lock:
            if not self._plan or self.paused or not self.token:
                return 1.0
            # Starting also writes the original settings once, to prove it can restore.
            writes = 1 if self.runner.wants_running else 2
            when = self.site_clock.now() + writes * self.runner.write_seconds
            # The head start shrinks once running. Don't step back to what came before.
            if 0 < self._reached - when < 7:
                when = self._reached
            self._reached = when
            self._apply(value_at(self._plan, when))
            return min(max(next_after(self._plan, when) - when, 0.01), 1.0)

    def _follow_loop(self):
        while not self._quit:
            try:
                wait = self.follow()
            except Exception:
                log.exception("following the plan crashed")
                with self.lock:
                    self._drop_plan()
                wait = 1.0
            self.moved.wait(wait)
            self.moved.clear()

    @property
    def starting(self):
        return bool(self._plan)

    def speed_of(self, player):
        """What to show for someone in the lobby: the plan's word if they are on it,
        so it changes as their mouse does, else what their app last reported."""
        if player["enabled"] and player["state"] in ("running", "normal"):
            return value_at(player["plan"], self.site_clock.now()) or player["applied"]
        return player["applied"]

    def countdown(self):
        """(seconds until this player's speed changes, the share of the wait that is),
        or None if it isn't going to."""
        with self.lock:
            at, lobby = self._next, self.lobby
            if at is None or not lobby or self.paused or not self.token:
                return None
            left, every = at - self.site_clock.now(), lobby["interval"]
            if left < 0:  # just changed, and the site hasn't been asked since
                left %= every
            return left, min(left / every, 1.0)

    def tick(self):
        with self.lock:
            if not self.token:
                return
            body = self.report()
        try:
            sent = self.clock()
            answer = post(self.config.site, "/api/checkin", body)
            got = self.clock()
            if "plan" not in answer:  # a site from before there were plans
                target = answer.get("target")
                answer["plan"] = [] if target is None else [(-math.inf, target)]
            plan = read_plan(answer["plan"])
        except SiteError as e:
            with self.lock:
                if self.token != body["token"]:
                    return
                if self.connected or not self.message:
                    log.warning("check-in failed: %s", e)
                self.connected, self.message = False, str(e)
                if e.status == 404:  # removed, or the lobby ended
                    self.token = self.key = self.lobby = None
                    self.member.clear()
                    self._drop_plan()
                elif self.clock() - self._heard > LOST_AFTER:
                    self._drop_plan()
            return
        with self.lock:
            if self.token != body["token"]:
                return  # left or rejoined while this was in flight
            self._heard = got
            if isinstance(answer.get("now"), (int, float)):
                self.site_clock.heard(sent, got, answer["now"])
            self.connected, self.message = True, ""
            newest = answer.get("newest")
            self.newest = newest if isinstance(newest, int) else 0
            self.hidden = bool(answer.get("hidden"))
            self.lobby = read_lobby(answer.get("lobby")) or self.lobby
            self._plan = plan
            following = answer.get("next")
            self._next = following if isinstance(following, (int, float)) \
                and math.isfinite(following) else None
            if not plan:
                self._apply(None)
        self.moved.set()

    def _loop(self):
        while not self._quit:
            try:
                self.tick()
            except Exception:
                log.exception("check-in crashed")
                with self.lock:
                    self.message = "Something went wrong. See app.log."
                    self._drop_plan()
            self.wake.wait(CHECK_SECONDS)
            self.wake.clear()
