"""Finds the newest version of the app, fetching it first if there is one, and runs it.

This is the part inside the installed .exe files, so changing it takes a new installer.
The app itself (sensrand/) is one small signed file: one comes with the installer, newer
ones are downloaded to the player's own folder. Nothing downloaded runs unless it was
signed with the key only the build has, whichever server it came from.
"""
import hashlib
import importlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

log = logging.getLogger("launcher")

# Raise this when sensrand/ starts to need something the installed .exe doesn't have: a
# newer Python, a new library, another Raw Accel. Older installs then ask for the installer.
RUNTIME = 1
SITE = "https://sens.ryanschunk.com"
RELEASES = "https://github.com/ryan-schunk/sens-randomizer/releases/"
PUBLIC_KEY = int(
    "AF134A2AF661CFAF2C9EE13DC7AE51A1EBE29706DCD4F1355AE8CC65AC2E5380435C79D6C86D67482635B47F64"
    "7BFF2D1F87C50F79C277A7B06E79B6A74749183DEE7200FBC2F65349D21AE8AC7C24E572E5A29931A21921762F"
    "EA10F678598FB895EF0A1DB70AECC63752C2E00C7A9F7FDB6594D8E43E741B3129DCF26F8C4F7D58E076767701"
    "5892E353A3A2D64281DFA831C2ABA1B3CB15F50CFAA90F28D409171BDA32F5ECD5D4FC95035C3B4BA02F6F26D8"
    "1D4667D08F8E94C2041D702F163F77308EC8C7E102B3E4C0FEA454FD724D2F4966C686F20519C027E32952B9F3"
    "0161D75184965166AAA1F319904F5F41E4E1C41FA4C551790813061D984DEA6AB73F794274AD8AE24151195C59"
    "BA348C8C7E35FF4DEDE75ADA720EDD8BAEB49EB8BED7643A0890910E7687A46A8FD07E431ED03C90A3F59EF85C"
    "469569EB3EC2E64E1534CE4E1FB6E4312E079BE720E81A66B26E037E1A8C387FCE329360BB68AF17BAE0B1514A"
    "C57DF88615336CC709FA254A5EFCE80B626300CD8D0CFA47", 16)
EXPONENT = 65537
MAX_SIZE = 5_000_000
PATIENCE = 8     # seconds to spend on updating before opening what is already here
TRIES = 2        # a version that dies this often while starting is given up on
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class Refused(Exception):
    pass


def check_signature(data):
    """`data` is an RSA signature (PKCS #1 v1.5, SHA-256) followed by a zip."""
    size = (PUBLIC_KEY.bit_length() + 7) // 8
    signature = int.from_bytes(data[:size], "big")
    end = SHA256_PREFIX + hashlib.sha256(data[size:]).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(end) - 3) + b"\x00" + end
    if signature >= PUBLIC_KEY or pow(signature, EXPONENT, PUBLIC_KEY).to_bytes(size, "big") != expected:
        raise Refused("not signed by us")


def read_about(data):
    """(version, the runtime it needs)"""
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            about = json.loads(z.read("about.json"))
        return int(about["version"]), int(about["runtime"])
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as e:
        raise Refused(f"damaged: {e!r}")


def state_dir():  # the same folder as sensrand.core.default_state_dir
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state"
    return Path(base) / "sensitivity-randomizer"


class Versions:
    """What is on this PC, and which of it has been seen to work."""

    def __init__(self, folder, builtin):
        self.folder, self.builtin = Path(folder), Path(builtin)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.builtin_version = read_about(self.builtin.read_bytes())[0]
        self.record = self.folder / "record.json"
        try:
            raw = json.loads(self.record.read_text(encoding="utf-8"))
            self.tries = {int(k): int(v) for k, v in raw["tries"].items()}
            self.good = {int(v) for v in raw["good"]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.tries, self.good = {}, set()

    def _save(self):
        self._write(self.record, json.dumps(
            {"tries": self.tries, "good": sorted(self.good)}).encode())

    @staticmethod
    def _write(path, data):
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def path(self, version):
        return self.builtin if version == self.builtin_version else self.folder / f"{version}.app"

    def bad(self, version):
        return self.tries.get(version, 0) >= TRIES and version not in self.good

    def usable(self, proven=False):
        """Newest first, ending with the installer's own."""
        found = []
        for path in self.folder.glob("*.app"):
            try:
                data = path.read_bytes()
                check_signature(data)
                version, runtime = read_about(data)
            except (OSError, Refused) as e:
                log.warning("skipping %s: %s", path.name, e)
                continue
            if version > self.builtin_version and runtime <= RUNTIME and path == self.path(version) \
                    and not self.bad(version) and (version in self.good or not proven):
                found.append(version)
        return sorted(found, reverse=True) + [self.builtin_version]

    def add(self, data):
        check_signature(data)
        version, runtime = read_about(data)
        if runtime > RUNTIME or version <= self.usable()[0]:
            raise Refused(f"version {version} is no use here")
        self._write(self.path(version), data)
        log.info("downloaded version %d", version)

    def tidy(self):
        """Keeps two to go back to, and drops what a newer installer replaced."""
        keep = self.usable()[:3]
        for path in self.folder.glob("*.app"):
            if path.stem.isdigit() and int(path.stem) not in keep:
                path.unlink(missing_ok=True)

    def starting(self, version):
        if version not in self.good and version != self.builtin_version:
            self.tries[version] = self.tries.get(version, 0) + 1
            self._save()

    def gave_up(self, version):
        self.tries[version] = TRIES
        self._save()

    def closed(self, version):
        """It ended normally, so an early exit doesn't count against it."""
        if self.tries.pop(version, None):
            self._save()

    def works(self, version):
        if version not in self.good and version != self.builtin_version:
            self.tries.pop(version, None)
            self.good.add(version)
            self._save()


def site_address():
    try:
        config = json.loads((state_dir() / "config.json").read_text(encoding="utf-8-sig"))
        return str(config["site"]).rstrip("/")
    except (OSError, ValueError, KeyError, TypeError):
        return SITE


class Update(threading.Thread):
    """Asks the site what is newest and fetches it from GitHub if it isn't here."""

    def __init__(self, versions, site):
        super().__init__(daemon=True)
        self.versions, self.site = versions, site
        self.fetching = self.needs_installer = self.gave_up = False

    def get(self, url, limit):
        request = urllib.request.Request(url, headers={"User-Agent": "SensRand/1.0"})
        with urllib.request.urlopen(request, timeout=4) as r:
            data = r.read(limit + 1)
        if len(data) > limit:
            raise Refused("too big")
        return data

    def run(self):
        try:
            newest = json.loads(self.get(self.site + "/update", 4096))
            version, runtime = int(newest["version"]), int(newest["runtime"])
            if version <= self.versions.usable()[0]:
                return
            if self.versions.bad(version):
                self.gave_up = True
                return
            if runtime > RUNTIME:
                self.needs_installer = True
                return
            url = str(newest["url"])
            if not url.startswith((RELEASES, self.site + "/")):
                raise Refused(f"won't download from {url}")
            self.fetching = True
            self.versions.add(self.get(url, MAX_SIZE))
        except Exception as e:  # whatever went wrong, the app still has to open
            log.warning("no update: %r", e)


def wait_for(update, seconds=PATIENCE):
    """Usually over before anyone would notice; shows a small window if not."""
    end = time.monotonic() + seconds
    update.join(0.7)
    if not update.is_alive():
        return
    try:
        import tkinter as tk
        root = tk.Tk()
        root.title("Sensitivity Randomizer")
        root.configure(bg="#12382a")
        root.resizable(False, False)
        text = tk.Label(root, bg="#12382a", fg="#f2f5ec", font=("Segoe UI", 12), width=30, pady=24)
        text.pack()
        root.eval("tk::PlaceWindow . center")

        def look():
            text.config(text="Updating…" if update.fetching else "Checking for updates…")
            if update.is_alive() and time.monotonic() < end:
                root.after(100, look)
            else:
                root.destroy()
        look()
        root.mainloop()
    except Exception:
        log.exception("no window")
        update.join(max(0, end - time.monotonic()))


class Info:
    """What the running app may ask of the launcher. Every version of the app gets this
    from whichever launcher was installed, so only ever add to it."""

    def __init__(self, version, needs_installer=False, gave_up=False, works=lambda: None):
        self.version, self.needs_installer = version, needs_installer
        self.gave_up = gave_up  # the newest version wouldn't start on this PC
        self.works, self.started = works, False

    def running(self):
        """The app calls this once it is up; before that, a crash means going back."""
        self.started = True
        self.works()


def load(versions, version, module):
    sys.path.insert(0, str(versions.path(version)))
    return importlib.import_module(module)


def unload(versions, version):
    sys.path.remove(str(versions.path(version)))
    for name in [m for m in sys.modules if m.split(".")[0] == "sensrand"]:
        del sys.modules[name]


def open_versions():
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(folder / "launcher.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return Versions(folder / "versions", Path(sys._MEIPASS) / "builtin.app")


def restart():
    subprocess.Popen([sys.executable], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    logging.shutdown()
    os._exit(1)  # what is left of the failed version must not linger


def run_app(versions=None, again=restart):
    versions = versions or open_versions()
    update = Update(versions, site_address())
    update.start()
    wait_for(update)
    version = versions.usable()[0]
    versions.tidy()
    os.environ["SENSRAND_VERSION"] = str(version)  # so the guardian runs the same one
    log.info("starting version %d", version)
    can_go_back = version != versions.builtin_version and version not in versions.good
    versions.starting(version)
    info = Info(version, update.needs_installer, update.gave_up, lambda: versions.works(version))
    try:
        code = load(versions, version, "sensrand.tray").main(info)
    except Exception:
        log.error("version %d failed\n%s", version, traceback.format_exc())
        if info.started:
            return 1
        if not can_go_back:
            raise
        versions.gave_up(version)
        return again()
    versions.closed(version)
    return code


def run_helper(module, versions=None):
    """The guardian or the restore command. They put the mouse back to normal, so if the
    chosen version won't even load, use the installer's own."""
    versions = versions or open_versions()
    wanted = os.environ.get("SENSRAND_VERSION", "")
    version = versions.usable(proven=True)[0]
    if wanted.isdigit() and int(wanted) in versions.usable():
        version = int(wanted)
    try:
        return load(versions, version, module)
    except Exception:
        log.error("version %d has no working %s\n%s", version, module, traceback.format_exc())
        unload(versions, version)
        return load(versions, versions.builtin_version, module)
