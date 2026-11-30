# SPDX-License-Identifier: GPL-3.0-or-later
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryuoctl import config as c
from ryuoctl import runtime


class Runtime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"XDG_RUNTIME_DIR": self.tmp.name}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        os.environ.pop("FLATPAK_ID", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_everything_lives_in_one_directory(self):
        d = Path(self.tmp.name) / "ryuoctl"
        self.assertEqual(runtime.runtime_dir(), d)
        for p in (runtime.state_path(), runtime.lock_path(), runtime.log_path()):
            self.assertEqual(p.parent, d)

    def test_no_lock_file_means_no_service(self):
        self.assertFalse(runtime.service_running())
        self.assertIsNone(runtime.read_state())

    def test_the_lock_is_exclusive_and_marks_the_service_running(self):
        a, b = runtime.ServiceLock(), runtime.ServiceLock()
        self.assertTrue(a.acquire())
        try:
            self.assertFalse(b.acquire())                 # a second service has to wait
            self.assertTrue(runtime.service_running())
            runtime.write_state({"connected": True, "flatpak": False})
            self.assertEqual(runtime.read_state()["connected"], True)
        finally:
            a.release()
        self.assertFalse(runtime.service_running())
        self.assertIsNone(runtime.read_state())          # stale state is ignored
        self.assertTrue(b.acquire())
        b.release()

    def test_state_without_a_file_is_empty_not_missing(self):
        lock = runtime.ServiceLock()
        self.assertTrue(lock.acquire())
        try:
            self.assertEqual(runtime.read_state(), {})
        finally:
            lock.release()

    def test_log_is_trimmed_and_tail_returns_the_newest_lines(self):
        with mock.patch.object(runtime, "LOG_MAX", 2000):
            for i in range(200):
                runtime.append_log(f"line {i}")
            self.assertLessEqual(runtime.log_path().stat().st_size, 2000)
            tail = runtime.tail_log(3)
        self.assertEqual(len(tail), 3)
        self.assertTrue(tail[-1].endswith("line 199"))

    def test_flatpak_uses_the_hosts_config_and_the_apps_data_dir_for_disk_stats(self):
        data = Path(self.tmp.name) / "data"
        data.mkdir()
        with mock.patch.dict(os.environ, {"FLATPAK_ID": "io.github.bamr87.Ryuoctl",
                                          "XDG_CONFIG_HOME": "/sandbox/config",
                                          "HOST_XDG_CONFIG_HOME": "/host/config",
                                          "XDG_DATA_HOME": str(data)}):
            os.environ.pop("RYUOCTL_CONFIG", None)
            self.assertEqual(c.config_dir(), Path("/host/config/ryuoctl"))
            self.assertTrue(runtime.in_flatpak())
            self.assertEqual(runtime.home_fs_probe(), str(data))

    def test_stop_asks_the_running_service_and_waits_for_it(self):
        import threading
        import time
        self.assertEqual(runtime.stop_service(1), "not-running")
        lock = runtime.ServiceLock()
        self.assertTrue(lock.acquire())
        runtime.write_state({"flatpak": False, "connected": True})

        def service():                       # what the daemon's loop does
            while not runtime.stop_requested():
                time.sleep(0.05)
            runtime.clear_state()
            lock.release()
        t = threading.Thread(target=service)
        t.start()
        self.assertEqual(runtime.stop_service(5), "stopped")
        t.join(2)
        self.assertFalse(runtime.service_running())
        self.assertFalse(runtime.stop_request_path().exists())

    def test_stop_leaves_the_other_installs_service_alone(self):
        lock = runtime.ServiceLock()
        self.assertTrue(lock.acquire())
        try:
            runtime.write_state({"flatpak": True})          # we are the host install
            self.assertEqual(runtime.stop_service(1), "not-running")
            self.assertFalse(runtime.stop_request_path().exists())
        finally:
            lock.release()

    def test_outside_flatpak_config_follows_xdg(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/config"}):
            self.assertEqual(c.config_dir(), Path("/x/config/ryuoctl"))


if __name__ == "__main__":
    unittest.main()
