# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import io
import os
import unittest
import zipfile

from ryuoctl import config as c
from ryuoctl.dash import jar_bytes


class Jar(unittest.TestCase):
    def test_shipped_renderer_is_dex(self):
        with zipfile.ZipFile(io.BytesIO(jar_bytes())) as z:
            dex = z.read("classes.dex")
        self.assertTrue(dex.startswith(b"dex\n"))
        self.assertIn(b"RyuoDash", dex)


class DashConfig(unittest.TestCase):
    def test_defaults_off(self):
        self.assertFalse(c.DEFAULTS["dash"]["enabled"])

    def test_validation(self):
        for key, val in [("fps", 0), ("fps", 61), ("fps", "30"), ("accent", "red"), ("enabled", "yes")]:
            x = copy.deepcopy(c.DEFAULTS)
            x["dash"][key] = val
            with self.assertRaises(c.ConfigError, msg=f"{key}={val!r}"):
                c.validate(x)


class Payload(unittest.TestCase):
    def test_payload_carries_telemetry_and_dash_extras(self):
        from ryuoctl.daemon import Daemon

        class FakeSensors:
            cpu_name, gpu_name = "Ryzen", "Radeon"
            def cores(self): return [5, 95]
            def uptime(self): return 3600
            def gpu_extra(self): return {"vramUsed": 1, "vramTotal": 2}

        d = Daemon.__new__(Daemon)
        d.cfg = copy.deepcopy(c.DEFAULTS)
        d.cfg["screen"]["time_zone"] = "Europe/Berlin"
        d.sensors = FakeSensors()
        p = d._dash_payload({"cpu": {"usage": 1}})
        self.assertEqual(p["cpu"], {"usage": 1})
        x = p["dash"]
        self.assertEqual((x["cpuName"], x["tz"], x["accent"], x["cores"], x["vramTotal"]),
                         ("Ryzen", "Europe/Berlin", "#E5252B", [5, 95], 2))


class SessionStart(unittest.TestCase):
    """Regression: a `config` soon after a `disconn` leaves the firmware stuck on
    standby.mp4, so every session must open with RESET_SILENCE of silence."""

    def test_config_waits_for_reset_silence(self):
        import time
        from ryuoctl import daemon as dmod, proto

        sent = []

        class FakeDev:
            info = type("I", (), {"hidraw": "/dev/fake", "serial": ""})()
            replies, last_reply = 0, 0.0
            def send(self, method, res, payload=None):
                sent.append((time.monotonic(), res))
                d.running = False                      # stop after the first frame
                return 1
            def drain(self): return []

        d = dmod.Daemon.__new__(dmod.Daemon)
        d.cfg = copy.deepcopy(c.DEFAULTS)
        d.running, d._state, d.dev = True, {}, FakeDev()
        d._wake_r, d._wake_w = os.pipe()
        self.addCleanup(os.close, d._wake_r)
        self.addCleanup(os.close, d._wake_w)
        d.sensors = type("S", (), {"cpu_name": "", "gpu_name": ""})()
        d._write_state = lambda **kw: None
        old = (dmod.RESET_SILENCE, dmod.SETTLE_AFTER_CONFIG)
        dmod.RESET_SILENCE, dmod.SETTLE_AFTER_CONFIG = 0.3, 0
        try:
            t0 = time.monotonic()
            d._session()
        finally:
            dmod.RESET_SILENCE, dmod.SETTLE_AFTER_CONFIG = old
        self.assertEqual(sent[0][1], proto.RES_CONFIG)
        self.assertGreaterEqual(sent[0][0] - t0, 0.3)
        self.assertGreaterEqual(old[0], 6.0)            # measured threshold on fw 1.0.10


if __name__ == "__main__":
    unittest.main()
