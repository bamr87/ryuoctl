# SPDX-License-Identifier: GPL-3.0-or-later
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ryuoctl import cli
from ryuoctl import daemon as d
from ryuoctl.gaming import GameDetector

SRC = str(Path(__file__).resolve().parent.parent / "src")


class Daemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name,
                                                "RYUOCTL_CONFIG": str(Path(self.tmp.name) / "c.toml")})
        self.env.start()
        self.quiet = mock.patch.object(d, "log")
        self.quiet.start()
        self.dmn = d.Daemon()
        self.dmn.game = GameDetector(enter_after=0, leave_after=0)    # react at once

    def tearDown(self):
        os.close(self.dmn._wake_r)
        os.close(self.dmn._wake_w)
        self.quiet.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_game_mode_slows_the_updates(self):
        self.assertEqual(self.dmn._interval(), 1.0)
        self.dmn._update_game_mode({"gpu": {"load": 90}})
        self.assertTrue(self.dmn.gaming)
        self.assertEqual(self.dmn._interval(), 2.0)
        self.dmn._update_game_mode({"gpu": {"load": 3}})
        self.assertFalse(self.dmn.gaming)
        self.assertEqual(self.dmn._interval(), 1.0)

    def test_game_mode_never_speeds_updates_up(self):
        self.dmn.cfg["telemetry"]["interval"] = 3.0
        self.dmn._update_game_mode({"gpu": {"load": 90}})
        self.assertEqual(self.dmn._interval(), 3.0)

    def test_game_mode_can_be_turned_off(self):
        self.dmn._update_game_mode({"gpu": {"load": 90}})
        self.dmn.cfg["telemetry"]["game_mode"] = False
        self.dmn._update_game_mode({"gpu": {"load": 90}})
        self.assertFalse(self.dmn.gaming)

    def test_no_gpu_reading_means_no_game_mode(self):
        self.dmn._update_game_mode({"gpu": {}})
        self.assertFalse(self.dmn.gaming)

    def test_a_signal_cuts_a_nap_short(self):
        old = signal.signal(signal.SIGHUP, self.dmn._signal)
        try:
            threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGHUP)).start()
            t0 = time.monotonic()
            self.dmn._nap(10)
            self.assertLess(time.monotonic() - t0, 3)
            self.assertEqual(self.dmn._mtime, -1)         # SIGHUP: reload on the next tick
            self.assertTrue(self.dmn.running)
        finally:
            signal.signal(signal.SIGHUP, old)

    def test_a_nap_lasts_its_time_without_a_signal(self):
        t0 = time.monotonic()
        self.dmn._nap(0.3)
        self.assertGreaterEqual(time.monotonic() - t0, 0.25)

    def test_stop_request_is_seen_within_a_poll(self):
        from ryuoctl import runtime
        runtime.request_stop()
        t0 = time.monotonic()
        self.dmn._sleep(10)
        self.assertLess(time.monotonic() - t0, d.STOP_POLL + 1)
        self.assertFalse(self.dmn.running)


    def test_lights_follow_the_config_without_a_screen(self):
        from ryuoctl import config as cfgmod
        with mock.patch.object(d, "Lights") as lights:
            running = lights.return_value.start.return_value
            running.status.return_value = {"mode": "static"}
            self.dmn._sync_lights()
            lights.assert_not_called()                     # off by default
            cfg = cfgmod.load(self.dmn.path)
            cfg["lights"]["enabled"] = True
            cfgmod.save(cfg, self.dmn.path)
            self.dmn._maybe_reload()                       # self.dmn.dev is None: no screen
            self.assertIs(self.dmn.lights, running)
            self.dmn._write_state(connected=False)
            self.assertEqual(self.dmn._state["lights"], {"mode": "static"})
            cfg["screen"]["title_color"] = "#00FF00"       # the lights may borrow this colour
            cfgmod.save(cfg, self.dmn.path)
            self.dmn._mtime = -1
            self.dmn._maybe_reload()
            running.update.assert_called_once_with(self.dmn.cfg)
            cfg["lights"]["enabled"] = False
            cfgmod.save(cfg, self.dmn.path)
            self.dmn._mtime = -1
            self.dmn._maybe_reload()
            running.close.assert_called_once()
            self.assertIsNone(self.dmn.lights)

    def test_config_changes_apply_while_the_screen_keeps_failing(self):
        for error in (d.DeviceError("no permission"), d.DeviceGone("gone")):
            with self.subTest(error), mock.patch.object(self.dmn, "_connect", side_effect=error), \
                    mock.patch.object(self.dmn, "_maybe_reload") as reload, \
                    mock.patch.object(self.dmn, "_write_state") as state:
                rounds = []

                def sleep(_secs):
                    rounds.append(1)
                    self.dmn.running = len(rounds) < 2
                self.dmn.running = True
                with mock.patch.object(self.dmn, "_sleep", sleep):
                    self.dmn._run_locked()
                self.assertEqual(reload.call_count, 2)     # once per attempt
                state.assert_called_with(connected=False)


class Priority(unittest.TestCase):
    def test_the_service_lowers_its_own_priority(self):
        # in a child process: a lowered priority can't be raised again
        code = ("import os; from ryuoctl.daemon import Daemon; Daemon._lower_priority(); "
                "print(os.getpriority(os.PRIO_PROCESS, 0), os.sched_getscheduler(0) == os.SCHED_BATCH)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                             env=dict(os.environ, PYTHONPATH=SRC)).stdout.split()
        self.assertEqual(out, ["19", "True"])

    def test_both_units_run_the_service_at_low_priority(self):
        for text in (cli.UNIT_TEMPLATE.format(exec_start="/usr/bin/ryuoctl"), cli.FLATPAK_UNIT_TEXT):
            service = text.split("[Service]")[1].split("[Install]")[0]
            for line in ("Nice=19", "CPUSchedulingPolicy=batch", "IOSchedulingClass=idle"):
                self.assertIn(line + "\n", service)


if __name__ == "__main__":
    unittest.main()
