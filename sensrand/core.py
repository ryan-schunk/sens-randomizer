"""Everything that decides what gets written to Raw Accel, and when.

Facts about Raw Accel (source: RawAccelOfficial/rawaccel, tag v1.7.1):
  * `writer.exe <settings file>` sends a file to the driver. Exit code 0 means
    written; on error it shows a message box and exits 1 once that is closed.
  * The driver sleeps one second on every write.
  * A profile's sensitivity multiplier is "Output DPI" / 1000.
  * writer.exe cannot read the driver's settings back, so the original is taken
    from the settings.json that the Raw Accel GUI saves on Apply. That file is
    only ever read here, never changed.
"""
import copy
import json
import logging
import math
import os
import random
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger("sensrand")

SENS_KEY = "Output DPI"
MIN_MULTIPLIER, MAX_MULTIPLIER = 0.1, 10.0
MIN_INTERVAL = 3.0  # the driver's one-second delay plus writer.exe's startup
WRITE_TIMEOUT = 15.0


class RandomizerError(Exception):
    """A problem worth showing to the person as is."""


def atomic_write(path, data):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# --- Raw Accel settings ----------------------------------------------------

def parse_settings(data):
    try:
        settings = json.loads(data.decode("utf-8-sig"))
    except ValueError as e:
        raise RandomizerError(f"Raw Accel's settings.json is not readable: {e}")
    profiles = settings.get("profiles") if isinstance(settings, dict) else None
    if not isinstance(profiles, list) or not profiles:
        raise RandomizerError("Raw Accel's settings.json has no profiles. "
                              "Open Raw Accel and click Apply once.")
    for p in profiles:
        dpi = p.get(SENS_KEY) if isinstance(p, dict) else None
        if isinstance(dpi, bool) or not isinstance(dpi, (int, float)) or not dpi:
            raise RandomizerError(f'settings.json has no usable "{SENS_KEY}". '
                                  "This app needs Raw Accel 1.7.")
    return settings


def scale_settings(settings, multiplier):
    """A copy with every profile's sensitivity scaled; nothing else differs."""
    scaled = copy.deepcopy(settings)
    for p in scaled["profiles"]:
        p[SENS_KEY] = p[SENS_KEY] * multiplier
    return scaled


# --- Configuration ---------------------------------------------------------

@dataclass
class Config:
    rawaccel_dir: str = ""
    min_multiplier: float = 0.6
    max_multiplier: float = 1.6
    interval_seconds: float = 20.0
    hotkey: str = "ctrl+alt+f9"
    site: str = "https://sens.ryanschunk.com"  # lobby mode only, as are these:
    name: str = ""
    code: str = ""
    on_top: bool = True
    mini: bool = False

    def validate(self):
        for v in (self.min_multiplier, self.max_multiplier, self.interval_seconds):
            if not math.isfinite(v):
                raise RandomizerError("Min, max and interval must be normal numbers.")
        if not MIN_MULTIPLIER <= self.min_multiplier <= self.max_multiplier <= MAX_MULTIPLIER:
            raise RandomizerError(f"Multipliers must be {MIN_MULTIPLIER:g} to "
                                  f"{MAX_MULTIPLIER:g}, with min no larger than max.")
        if self.interval_seconds < MIN_INTERVAL:
            raise RandomizerError(f"Interval must be at least {MIN_INTERVAL:g} seconds.")

    def pick(self, rng=random):
        """Even on a ratio scale, so 0.5x is as likely as 2x."""
        low, high = math.log(self.min_multiplier), math.log(self.max_multiplier)
        value = math.exp(rng.uniform(low, high))
        return min(max(value, self.min_multiplier), self.max_multiplier)

    @classmethod
    def load(cls, path):
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))  # PowerShell adds a BOM
            known = {f.name: type(f.default) for f in fields(cls)}
            return cls(**{k: known[k](v) for k, v in raw.items() if k in known})
        except FileNotFoundError:
            return cls()
        except (ValueError, TypeError, AttributeError) as e:
            log.warning("ignoring unreadable config: %s", e)
            return cls()

    def save(self, path):
        atomic_write(path, json.dumps(asdict(self), indent=2).encode())


# --- Writing to the driver -------------------------------------------------

class Writer:
    def __init__(self, command, timeout=WRITE_TIMEOUT):
        self.command = [str(c) for c in command]
        self.timeout = timeout

    @classmethod
    def in_dir(cls, rawaccel_dir):
        exe = Path(rawaccel_dir) / "writer.exe"
        if not rawaccel_dir or not exe.is_file():
            raise RandomizerError("writer.exe not found. Choose the folder you "
                                  "extracted Raw Accel into.")
        return cls([exe.resolve()])

    def write(self, settings_path):
        try:
            done = subprocess.run(
                self.command + [str(Path(settings_path).resolve())],
                cwd=Path(self.command[0]).parent,
                stdin=subprocess.DEVNULL, timeout=self.timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RandomizerError(
                "Raw Accel's writer.exe did not finish. It was probably showing an "
                "error box: check the driver is installed and the PC was restarted.")
        except OSError as e:
            raise RandomizerError(f"Could not run Raw Accel's writer.exe: {e}")
        if done.returncode != 0:
            raise RandomizerError(f"Raw Accel's writer.exe failed (exit {done.returncode}).")


# --- Backup and restore ----------------------------------------------------

def default_state_dir():
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state"
    return Path(base) / "sensitivity-randomizer"


class Store:
    """On-disk state. The marker exists exactly while the driver may hold a
    randomized sensitivity, so anything that finds it knows to restore."""

    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config = self.dir / "config.json"
        self.backup = self.dir / "original-settings.json"
        self.scaled = self.dir / "randomized-settings.json"
        self.marker = self.dir / "active.json"
        self.lock = self.dir / "app.lock"

    def mark(self, session, writer):
        atomic_write(self.marker, json.dumps(
            {"session": session, "writer": writer.command}).encode())

    def read_marker(self):
        try:
            data = json.loads(self.marker.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return None
        except ValueError:
            return {}  # damaged, but still means "restore needed"

    def clear_marker(self):
        self.marker.unlink(missing_ok=True)


def restore(store, writer, attempts=2, clear=True):
    if not store.backup.is_file():
        raise RandomizerError("There is no backup to restore.")
    for left in reversed(range(attempts)):
        try:
            writer.write(store.backup)
            break
        except RandomizerError:
            if not left:
                raise
            time.sleep(0.5)
    if clear:
        store.clear_marker()


def writer_for_restore(store):
    """The writer used by the interrupted session, else the configured one."""
    command = (store.read_marker() or {}).get("writer")
    if command and Path(command[0]).is_file():  # it may have been moved since
        return Writer(command)
    return Writer.in_dir(Config.load(store.config).rawaccel_dir)


class AppLock:
    """Held for the app's lifetime; the OS releases it if the app is killed."""

    def __init__(self, path):
        self.file = open(path, "a+b")

    def acquire(self):
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def close(self):
        self.file.close()


# --- The timer -------------------------------------------------------------

@dataclass(frozen=True)
class Status:
    state: str          # paused | starting | running | restoring | restore_failed
    multiplier: float   # last value known to be in the driver
    next_change: float  # time.monotonic() of the next change, 0 if none
    error: str = ""


class Runner:
    """One worker thread does every write, so writes can never overlap."""

    def __init__(self, store, make_writer=Writer.in_dir, rng=random):
        self.store = store
        self.session = uuid.uuid4().hex
        self._make_writer = make_writer
        self._rng = rng
        self._cond = threading.Condition()
        self._want = False
        self._quit = False
        self._retry = False
        self._config = Config()
        self._writer = None
        self._settings = None
        self.write_seconds = 1.3  # how long a change takes to reach the mouse, measured
        # A marker left by a killed run: restore before anything else.
        self._dirty = store.read_marker() is not None
        self.status = Status("restoring" if self._dirty else "paused", 1.0, 0)
        self._thread = threading.Thread(target=self._loop, name="runner", daemon=True)

    def launch(self):
        self._thread.start()

    def start(self, config):
        config.validate()
        with self._cond:
            self._config = copy.copy(config)
            self._want = self._retry = True
            self._cond.notify_all()

    def pause(self):
        with self._cond:
            self._want = False
            self._retry = True
            self._cond.notify_all()

    @property
    def wants_running(self):
        return self._want

    def shutdown(self):
        """Ask for a restore and stop. Use join() to wait for it."""
        with self._cond:
            self._want = False
            self._quit = self._retry = True
            self._cond.notify_all()

    def join(self, timeout=None):
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _set(self, state, multiplier=None, next_change=0, error=""):
        if multiplier is None:
            multiplier = self.status.multiplier
        self.status = Status(state, multiplier, next_change, error)

    def _loop(self):
        error = ""
        while True:
            # No settings while dirty means an earlier run was killed.
            if self._dirty and (not self._want or self._settings is None):
                with self._cond:
                    self._retry = False
                if not self._restore(error):
                    with self._cond:
                        if self._quit and not self._retry:
                            return
                        self._cond.wait_for(lambda: self._retry)
                        self._want = False  # this press retries the restore only
                    continue
            with self._cond:
                if self._quit:
                    return
                if not self._want:
                    self._cond.wait_for(lambda: self._want or self._quit)
                    continue
                config = self._config
            error = ""
            try:
                if not self._dirty:
                    self._begin(config)
                self._randomize(config)
            except Exception as e:
                error = str(e) if isinstance(e, RandomizerError) else f"Unexpected error: {e!r}"
                log.exception("stopped")
                with self._cond:
                    self._want = False
                if not self._dirty:
                    self._set("paused", error=error)

    def _begin(self, config):
        self._set("starting", 1.0)
        self._writer = self._make_writer(config.rawaccel_dir)
        source = Path(config.rawaccel_dir) / "settings.json"
        try:
            data = source.read_bytes()
        except FileNotFoundError:
            raise RandomizerError("Raw Accel has no settings.json yet. Open Raw "
                                  "Accel, click Apply once, then close it.")
        self._settings = parse_settings(data)
        atomic_write(self.store.backup, data)
        # Proves the restore path works before anything is changed.
        self._writer.write(self.store.backup)
        self.store.mark(self.session, self._writer)
        self._dirty = True

    def _randomize(self, config):
        if not self._want:
            return
        multiplier = config.pick(self._rng)
        scaled = scale_settings(self._settings, multiplier)
        atomic_write(self.store.scaled, json.dumps(scaled, indent=2).encode())
        began = time.monotonic()
        self._writer.write(self.store.scaled)
        # The driver waits its second first and then applies, so the end is the change.
        self.write_seconds += (min(time.monotonic() - began, 3) - self.write_seconds) / 2
        log.info("multiplier %.3f", multiplier)
        self._set("running", multiplier, time.monotonic() + config.interval_seconds)
        with self._cond:
            # start() while running swaps the config, which applies it right away.
            self._cond.wait_for(lambda: not self._want or self._config is not config,
                                config.interval_seconds)

    def _restore(self, error):
        self._set("restoring")
        try:
            # Claim a killed run's marker so its guardian leaves it to us.
            writer = self._writer or writer_for_restore(self.store)
            self.store.mark(self.session, writer)
            restore(self.store, writer)
        except Exception as e:
            log.exception("restore failed")
            self._set("restore_failed", error=f"Could not restore: {e}")
            return False
        log.info("restored original settings")
        self._dirty = False
        self._set("paused", 1.0, error=error)
        return True
