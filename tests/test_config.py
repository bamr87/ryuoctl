# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import os
import tempfile
import tomllib
import unittest
from pathlib import Path

from ryuoctl import config as c
from ryuoctl import proto


class Config(unittest.TestCase):
    def cfg(self):
        return copy.deepcopy(c.DEFAULTS)

    def test_defaults_are_valid_and_fit_one_report(self):
        c.validate(self.cfg())
        c.check_fits(self.cfg(), "AMD Ryzen 9 9950X3D2", "AMD Radeon RX 9070 XT")

    def test_play_mode_is_case_sensitive(self):
        x = self.cfg()
        x["screen"]["media"] = ["a.mp4"]
        x["screen"]["play_mode"] = "single"
        with self.assertRaises(c.ConfigError):
            c.validate(x)

    def test_random_needs_media(self):
        x = self.cfg()
        x["screen"]["play_mode"] = "Random"
        with self.assertRaises(c.ConfigError):
            c.validate(x)

    def test_bad_values(self):
        for sec, key, val in [("screen", "brightness", 103), ("screen", "title_color", "red"),
                              ("screen", "widgets", ["a"] * 7), ("screen", "media", ["../x.mp4"]),
                              ("telemetry", "interval", 30), ("screen", "nope", 1),
                              ("telemetry", "game_mode", "yes"), ("telemetry", "game_interval", 0.5),
                              ("telemetry", "game_interval", 6), ("telemetry", "game_interval", True)]:
            x = self.cfg()
            x[sec][key] = val
            with self.assertRaises((c.ConfigError, ValueError), msg=key):
                c.validate(x)

    def test_game_mode_is_on_by_default(self):
        t = self.cfg()["telemetry"]
        self.assertIs(t["game_mode"], True)
        self.assertEqual(t["game_interval"], 2.0)

    def test_sensor_settings_ignore_timing_keys(self):
        a, b = self.cfg(), self.cfg()
        b["telemetry"].update(interval=2.0, game_mode=False, game_interval=4)
        self.assertEqual(c.sensor_settings(a), c.sensor_settings(b))
        b["telemetry"]["gpu"] = "none"
        self.assertNotEqual(c.sensor_settings(a), c.sensor_settings(b))

    def test_too_many_media_names_do_not_fit(self):
        x = self.cfg()
        x["screen"]["media"] = [f"a-really-long-video-file-name-number-{i:03}.mp4" for i in range(30)]
        with self.assertRaises(c.ConfigError):
            c.check_fits(x)

    def test_round_trip_through_toml(self):
        x = self.cfg()
        x["screen"]["media"] = ["clip ü.mp4"]
        x["readout"] = [{"label": "Pump", "source": "hwmon:nct6799/fan2_input", "scale": 1}]
        self.assertEqual(tomllib.loads(c.dumps(x)), x)

    def test_load_merges_partial_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text('[screen]\nbrightness = 50\n')
            x = c.load(p)
            self.assertEqual(x["screen"]["brightness"], 50)
            self.assertEqual(x["screen"]["unit"], "Celsius")

    def test_split_payload_shape(self):
        x = self.cfg()
        x["screen"].update(layout="split", media=["a.mp4"], media2=["b.png"])
        sc = c.screen_config(x)
        self.assertEqual(sc["screenMode"], proto.MODE_SPLIT)
        self.assertEqual(sc["media"], [["a.mp4"], ["b.png"]])
        self.assertEqual(len(sc["sysinfoDisplay"]), 6)


class Cli(unittest.TestCase):
    def test_set_and_widgets_write_the_config(self):
        from ryuoctl.cli import main
        with tempfile.TemporaryDirectory() as d:
            os.environ["RYUOCTL_CONFIG"] = str(Path(d) / "c.toml")
            os.environ["XDG_RUNTIME_DIR"] = d
            try:
                self.assertEqual(main(["set", "brightness", "60"]), 0)
                self.assertEqual(main(["set", "unit", "f"]), 0)
                self.assertEqual(main(["widgets", "CPU Temperature,-", "Date&Time"]), 0)
                self.assertEqual(main(["set", "play-mode", "random"]), 1)   # no media yet
                x = c.load()
                self.assertEqual(x["screen"]["brightness"], 60)
                self.assertEqual(x["screen"]["unit"], "Fahrenheit")
                self.assertEqual(x["screen"]["widgets"], ["CPU Temperature", "", "Date&Time"])
            finally:
                del os.environ["RYUOCTL_CONFIG"]


if __name__ == "__main__":
    unittest.main()
