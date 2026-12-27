import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path

from sensrand import guardian

from .helpers import Case, wait_for

# The app without its window: a runner plus its guardian.
APP = """
import sys, time
from sensrand import guardian
from sensrand.core import Config, Runner, Store, Writer
state, ra = sys.argv[1:]
store = Store(state)
runner = Runner(store, lambda d: Writer([sys.executable, ra + "/fake_writer.py"]))
g = guardian.spawn(store, runner.session)
runner.launch()
runner.start(Config(ra, 1.5, 2.0, 30))
while runner.status.state != "running": time.sleep(.01)
print(g.pid, flush=True)
time.sleep(60)
"""


@unittest.skipIf(os.name == "nt", "uses SIGKILL")
class GuardianTest(Case):
    def test_restores_after_the_app_is_killed(self):
        app = subprocess.Popen(
            [sys.executable, "-c", APP, str(self.store.dir), str(self.ra)],
            cwd=Path(__file__).parent.parent, stdout=subprocess.PIPE)
        self.addCleanup(app.stdout.close)
        self.assertTrue(app.stdout.readline())
        self.assertGreaterEqual(self.writes()[-1], 1500)
        app.send_signal(signal.SIGKILL)
        app.wait()
        wait_for(lambda: self.store.read_marker() is None)
        self.assertRestored()

    def test_leaves_another_sessions_marker_alone(self):
        self.store.backup.write_bytes(self.original)
        self.store.mark("newer", self.writer())
        g = guardian.spawn(self.store, "older")
        g.stdin.close()
        self.assertEqual(g.wait(15), 0)
        self.assertEqual(self.store.read_marker()["session"], "newer")
        self.assertEqual(self.writes(), [])
