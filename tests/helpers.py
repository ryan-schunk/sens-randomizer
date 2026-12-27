import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from sensrand.core import Config, Store, Writer

TESTS = Path(__file__).parent


def make_settings():
    """Field names and order as serialized by wrapper.cpp in Raw Accel v1.7.1."""
    accel = {
        "mode": "noaccel", "Gain / Velocity": True, "inputOffset": 0.0,
        "outputOffset": 0.0, "acceleration": 0.005, "decayRate": 0.1, "gamma": 1.0,
        "motivity": 1.5, "exponentClassic": 2.0, "scale": 1.0, "exponentPower": 0.05,
        "limit": 1.5, "syncSpeed": 5.0, "smooth": 0.5,
        "Cap / Jump": {"x": 15.0, "y": 1.5}, "Cap mode": "output", "data": []}

    def profile(name, dpi):
        return {
            "name": name,
            "Stretches domain for horizontal vs vertical inputs": {"x": 1.0, "y": 1.0},
            "Stretches accel range for horizontal vs vertical inputs": {"x": 1.0, "y": 1.0},
            "Whole or horizontal accel parameters": dict(accel),
            "Vertical accel parameters": dict(accel),
            "Input speed calculation parameters": {
                "Whole/combined accel (set false for 'by component' mode)": True,
                "lpNorm": 2.0,
                "Time in ms after which an input is weighted at half its original value.": 0.0,
                "Time in ms after which scale is weighted at half its original value.": 0.0,
                "Time in ms after which an output is weighted at half its original value.": 0.0},
            "Output DPI": dpi,
            "Y/X output DPI ratio (vertical sens multiplier)": 1.0,
            "L/R output DPI ratio (left sens multiplier)": 1.0,
            "U/D output DPI ratio (up sens multiplier)": 1.0,
            "Degrees of rotation": 0.0, "Degrees of angle snapping": 0.0,
            "Input Speed Cap": 0.0}

    return {
        "### Accel modes ###": "classic | jump | natural | synchronous | power | lut | noaccel",
        "### Cap modes ###": "in_out | input | output",
        "version": "1.7.1",
        "defaultDeviceConfig": {
            "disable": False,
            "Use constant time interval based on polling rate": False,
            "DPI (normalizes input speed unit: counts/ms -> in/s)": 0,
            "Polling rate Hz (keep at 0 for automatic adjustment)": 0},
        "profiles": [profile("default", 1000.0), profile("Zoë", 800.0)],
        "devices": []}


def wait_for(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("timed out waiting")


class Case(unittest.TestCase):
    """A fake Raw Accel folder and an empty state directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ra = Path(tmp.name) / "Raw Accel"
        self.ra.mkdir()
        shutil.copy(TESTS / "fake_writer.py", self.ra)
        # CRLF, BOM and odd spacing: restoring must keep the bytes as they are.
        self.original = b"\xef\xbb\xbf" + json.dumps(
            make_settings(), indent=3, ensure_ascii=False).replace("\n", "\r\n").encode()
        (self.ra / "settings.json").write_bytes(self.original)
        self.store = Store(Path(tmp.name) / "state")
        self.config = Config(str(self.ra), 0.5, 2.0, 3)

    def writer(self, _dir=None, timeout=5):
        return Writer([sys.executable, self.ra / "fake_writer.py"], timeout)

    def mode(self, value):
        (self.ra / "mode").write_text(value)

    def driver(self):
        return json.loads((self.ra / "driver.json").read_text(encoding="utf-8"))

    def writes(self):
        log = self.ra / "writes.log"
        return [float(x) for x in log.read_text().split()] if log.exists() else []

    def assertRestored(self):
        self.assertEqual(self.driver(), make_settings())
        self.assertIsNone(self.store.read_marker())
        self.assertEqual((self.ra / "settings.json").read_bytes(), self.original)
