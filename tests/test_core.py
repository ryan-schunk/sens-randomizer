import json
import random
import unittest
import unittest.mock

from sensrand import core, restore as restore_cmd
from sensrand.core import AppLock, Config, RandomizerError, Runner, Store
from sensrand.hotkey import parse_hotkey

from .helpers import Case, make_settings, wait_for


class SettingsTest(unittest.TestCase):
    def test_scaling_changes_only_the_sensitivity_of_every_profile(self):
        before = make_settings()
        after = core.scale_settings(before, 1.5)
        self.assertEqual([p["Output DPI"] for p in after["profiles"]], [1500, 1200])
        for p, dpi in zip(after["profiles"], (1000.0, 800.0)):
            p["Output DPI"] = dpi
        self.assertEqual(after, before)
        self.assertEqual(before, make_settings())

    def test_rejects_settings_it_does_not_understand(self):
        for bad in (b"{", b"[]", b"{}", b'{"profiles": []}', b'{"profiles": [1]}',
                    b'{"profiles": [{"Sensitivity multiplier": 1}]}',
                    b'{"profiles": [{"Output DPI": "1000"}]}',
                    b'{"profiles": [{"Output DPI": 0}]}', b"\xff\xfe"):
            with self.subTest(bad), self.assertRaises(RandomizerError):
                core.parse_settings(bad)


class ConfigTest(Case):
    def test_picks_stay_in_range_and_are_even_on_a_ratio_scale(self):
        config, rng = Config("", 0.5, 2.0), random.Random(1)
        picks = [config.pick(rng) for _ in range(4000)]
        self.assertTrue(all(0.5 <= p <= 2 for p in picks))
        self.assertAlmostEqual(sum(p < 1 for p in picks) / len(picks), 0.5, delta=0.04)
        self.assertEqual(Config("", 1.3, 1.3).pick(), 1.3)

    def test_validation(self):
        Config().validate()
        for bad in ((0, 1, 20), (2, 1, 20), (1, 11, 20), (1, 2, 2.9),
                    (float("nan"), 1, 20), (1, 2, float("inf"))):
            with self.subTest(bad), self.assertRaises(RandomizerError):
                Config("", *bad).validate()

    def test_round_trip_and_damaged_file(self):
        self.config.save(self.store.config)
        self.assertEqual(Config.load(self.store.config), self.config)
        self.store.config.write_bytes(b'\xef\xbb\xbf{"site": "http://x"}')
        self.assertEqual(Config.load(self.store.config).site, "http://x")
        self.store.config.write_text('{"min_multiplier": "x"}')
        self.assertEqual(Config.load(self.store.config), Config())


class HotkeyTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_hotkey("ctrl+alt+f9"), (3, 0x78))
        self.assertEqual(parse_hotkey("Shift + P"), (4, ord("P")))
        self.assertEqual(parse_hotkey("F24"), (0, 0x87))
        for bad in ("", "p", "f25", "ctrl+", "hyper+p", "ctrl+f9+p"):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse_hotkey(bad)


class RunnerTest(Case):
    def runner(self, **kw):
        r = Runner(self.store, kw.pop("make_writer", self.writer), **kw)
        self.addCleanup(lambda: (r.shutdown(), r.join(20)))
        r.launch()
        return r

    def wait_state(self, runner, state):
        wait_for(lambda: runner.status.state == state)

    def test_start_then_pause_restores(self):
        r = self.runner()
        r.start(self.config)
        self.wait_state(r, "running")
        m = r.status.multiplier
        self.assertAlmostEqual(self.driver()["profiles"][0]["Output DPI"], 1000 * m)
        self.assertAlmostEqual(self.driver()["profiles"][1]["Output DPI"], 800 * m)
        self.assertEqual(self.store.read_marker()["session"], r.session)
        self.assertEqual(self.store.backup.read_bytes(), self.original)
        r.pause()
        self.wait_state(r, "paused")
        self.assertEqual(r.status.multiplier, 1.0)
        self.assertRestored()

    def test_changes_on_the_timer(self):
        self.config.interval_seconds = 0.1
        r = self.runner()
        # Faster than the app allows, to keep the test short
        with unittest.mock.patch.object(Config, "validate"):
            r.start(self.config)
        wait_for(lambda: len(self.writes()) >= 5)
        r.pause()
        self.wait_state(r, "paused")
        writes = self.writes()
        self.assertEqual((writes[0], writes[-1]), (1000, 1000))
        self.assertEqual(len(set(writes[1:-1])), len(writes) - 2)
        self.assertRestored()

    def test_shutdown_while_running_restores(self):
        r = self.runner()
        r.start(self.config)
        self.wait_state(r, "running")
        r.shutdown()
        self.assertTrue(r.join(10))
        self.assertRestored()

    def test_failure_before_any_change_reports_and_stays_clean(self):
        self.mode("fail")
        r = self.runner()
        r.start(self.config)
        wait_for(lambda: r.status.error)
        self.assertEqual(r.status.state, "paused")
        self.assertIn("exit 1", r.status.error)
        self.assertIsNone(self.store.read_marker())
        self.assertEqual(self.writes(), [])

    def test_missing_settings_file(self):
        (self.ra / "settings.json").unlink()
        r = self.runner()
        r.start(self.config)
        wait_for(lambda: r.status.error)
        self.assertIn("click Apply", r.status.error)

    def test_missing_writer(self):
        r = self.runner(make_writer=core.Writer.in_dir)
        r.start(self.config)
        wait_for(lambda: r.status.error)
        self.assertIn("writer.exe not found", r.status.error)

    def test_hung_writer_times_out(self):
        self.mode("hang")
        r = self.runner(make_writer=lambda d: self.writer(timeout=0.3))
        r.start(self.config)
        wait_for(lambda: r.status.error)
        self.assertIn("did not finish", r.status.error)

    def test_failed_restore_keeps_marker_until_retry_works(self):
        r = self.runner()
        r.start(self.config)
        self.wait_state(r, "running")
        self.mode("fail")
        r.pause()
        self.wait_state(r, "restore_failed")
        self.assertIsNotNone(self.store.read_marker())
        self.mode("")
        r.pause()
        self.wait_state(r, "paused")
        self.assertRestored()

    def test_error_midway_restores_and_keeps_the_message(self):
        class BadRandom:
            def uniform(self, a, b):
                raise RuntimeError("boom")
        r = self.runner(rng=BadRandom())
        r.start(self.config)
        wait_for(lambda: r.status.state == "paused" and r.status.error)
        self.assertIn("boom", r.status.error)
        self.assertRestored()

    def leave_killed_state(self):
        self.store.backup.write_bytes(self.original)
        self.store.mark("dead", self.writer())
        self.store.scaled.write_text(json.dumps(core.scale_settings(make_settings(), 2)))
        self.writer().write(self.store.scaled)

    def test_next_launch_restores_after_a_kill(self):
        self.leave_killed_state()
        r = self.runner()
        self.wait_state(r, "paused")
        self.assertRestored()

    def test_start_pressed_during_recovery_still_restores_first(self):
        self.leave_killed_state()
        r = Runner(self.store, self.writer)
        r.start(self.config)
        self.addCleanup(lambda: (r.shutdown(), r.join(20)))
        r.launch()
        self.wait_state(r, "running")
        self.assertEqual(self.writes()[:3], [2000, 1000, 1000])


class RestoreCommandTest(Case):
    def setUp(self):
        super().setUp()
        self.store.backup.write_bytes(self.original)
        self.store.mark("dead", self.writer())

    def test_restores_and_clears(self):
        self.assertEqual(restore_cmd.main(self.store), 0)
        self.assertRestored()

    def test_keeps_marker_while_app_is_open(self):
        lock = AppLock(self.store.lock)
        self.addCleanup(lock.close)
        self.assertTrue(lock.acquire())
        self.assertEqual(restore_cmd.main(self.store), 0)
        self.assertIsNotNone(self.store.read_marker())

    def test_reports_failure(self):
        self.mode("fail")
        self.assertEqual(restore_cmd.main(self.store), 1)
        self.assertIsNotNone(self.store.read_marker())

    def test_no_backup(self):
        self.assertEqual(restore_cmd.main(Store(self.ra / "empty")), 1)

    def test_moved_folder_falls_back_to_the_configured_one(self):
        new = self.ra / "new"
        new.mkdir()
        (new / "writer.exe").touch()
        self.store.mark("dead", core.Writer([self.ra / "gone" / "writer.exe"]))
        Config(str(new)).save(self.store.config)
        command = core.writer_for_restore(self.store).command
        self.assertEqual(command, [str((new / "writer.exe").resolve())])
