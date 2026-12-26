# SPDX-License-Identifier: GPL-3.0-or-later
import array
import copy
import math
import os
import random
import stat
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from ryuoctl import aura, cli
from ryuoctl import config as c
from ryuoctl import lights as li

from .helpers import make_hidraw

AURA_DESCRIPTOR = bytes.fromhex("0672ff09a1a10185ec09101500")


def config(**kw) -> dict:
    cfg = copy.deepcopy(c.DEFAULTS)
    cfg["lights"].update(enabled=True, **kw)
    return cfg


def wait_for(cond, secs=5.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Packets(unittest.TestCase):
    def test_the_two_packets_are_the_ones_tested_on_hardware(self):
        self.assertEqual(aura.static_packet(0), bytes.fromhex("ec3500000001") + bytes(59))
        self.assertEqual(aura.color_packet((0x11, 0x22, 0x33)),
                         bytes.fromhex("ec36000100112233") + bytes(57))

    def test_several_leds_share_the_colour(self):
        p = aura.color_packet((1, 2, 3), 16)
        self.assertEqual(p[:5], bytes.fromhex("ec36ffff00"))
        self.assertEqual(p[5:53], bytes((1, 2, 3)) * 16)
        self.assertEqual(len(p), 65)

    def test_out_of_range_is_refused(self):
        for bad in (0, 17):
            with self.assertRaises(ValueError):
                aura.color_packet((0, 0, 0), bad)
        with self.assertRaises(ValueError):
            aura.static_packet(8)


class Discovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def node(self, n, pid, descriptor=AURA_DESCRIPTOR):
        make_hidraw(self.root, n, 0x0B05, pid, "02", "AURA")
        (self.root / "class/hidraw" / f"hidraw{n}" / "device/report_descriptor").write_bytes(descriptor)

    def find(self):
        return aura.find_controllers(self.root / "class/hidraw")

    def test_finds_the_controller_and_not_other_asus_devices(self):
        self.node(0, 0x1C76)                                   # the cooler's screen
        self.node(1, 0x1BED, bytes.fromhex("06c0ff0901"))      # right id, another interface
        self.node(2, 0x1BED)
        self.assertEqual([x.hidraw for x in self.find()], ["/dev/hidraw2"])

    def test_auto_uses_only_tested_controllers(self):
        self.node(0, 0x19AF)
        with self.assertRaisesRegex(aura.AuraError, "0b05:19af.*not been tested"):
            aura.pick(self.find())
        self.assertEqual(aura.pick(self.find(), "0b05:19af").usb_id, "0b05:19af")

    def test_nothing_there(self):
        with self.assertRaisesRegex(aura.AuraError, "no AURA controller"):
            aura.pick(self.find())


class Controller(unittest.TestCase):
    """Aura against a plain file standing in for /dev/hidrawN."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "hidraw"
        self.path.touch()
        self.found = [aura.AuraInfo(str(self.path), "0b05:1bed", "AURA")]
        self.now = 100.0
        self.a = aura.Aura(find=lambda: self.found, clock=lambda: self.now)
        self.addCleanup(self.a.close)

    def packets(self):
        raw = self.path.read_bytes()
        return [raw[i:i + 65] for i in range(0, len(raw), 65)]

    def test_static_mode_once_then_colours(self):
        self.assertTrue(self.a.show((1, 2, 3)))
        self.assertTrue(self.a.show((4, 5, 6)))
        self.assertEqual(self.packets(), [aura.static_packet(0), aura.color_packet((1, 2, 3)),
                                          aura.color_packet((4, 5, 6))])

    def test_reset_sets_the_mode_again(self):
        self.a.show((1, 2, 3))
        self.path.write_bytes(b"")
        self.a.reset()
        self.assertTrue(self.a.show((1, 2, 3)))
        self.assertEqual(self.packets()[0], aura.static_packet(0))

    def test_missing_controller_is_retried_later_not_at_once(self):
        found, self.found = self.found, []
        self.assertFalse(self.a.show((0, 0, 0)))
        self.assertIn("no AURA controller", self.a.error)
        self.found = found
        self.assertFalse(self.a.show((0, 0, 0)))
        self.now += aura.RETRY
        self.assertTrue(self.a.show((0, 0, 0)))
        self.assertEqual(self.a.error, "")

    def test_no_permission_points_to_the_udev_rule(self):
        with mock.patch.object(aura.os, "open", side_effect=PermissionError):
            self.assertFalse(self.a.show((0, 0, 0)))
        self.assertIn("udev-rule", self.a.error)

    def test_a_failed_write_closes_and_reports(self):
        self.a.show((0, 0, 0))
        with mock.patch.object(aura.os, "write", side_effect=OSError("gone")):
            self.assertFalse(self.a.show((1, 1, 1)))
        self.assertFalse(self.a.connected)
        self.assertIn("gone", self.a.error)


class Effects(unittest.TestCase):
    def test_static_shows_its_colour_or_the_screens(self):
        r = li.Renderer()
        self.assertEqual(r.frame(config(mode="static", color="#FF8000"), 0.1), (255, 128, 0))
        x = config(mode="static")
        x["screen"]["title_color"] = "#80E5252B"                 # with the screen's alpha
        self.assertEqual(r.frame(x, 0.1), (0xE5, 0x25, 0x2B))

    def test_off_is_dark_and_brightness_dims(self):
        r = li.Renderer()
        self.assertEqual(r.frame(config(mode="off"), 0.1, playing=True, onset=1), (0, 0, 0))
        dim = r.frame(config(mode="static", color="#FFFFFF", brightness=50), 0.1)
        self.assertEqual(dim, (55, 55, 55))                     # half as bright to the eye

    def test_rainbow_goes_round_in_cycle_seconds(self):
        r, x = li.Renderer(), config(mode="rainbow", cycle_seconds=10.0)
        seen = [r.frame(x, 0.1) for _ in range(100)]
        self.assertAlmostEqual(min(r.phase, 1 - r.phase), 0, places=6)
        self.assertGreater(len(set(seen)), 90)
        for channel in range(3):
            self.assertEqual({0, 255} & {rgb[channel] for rgb in seen}, {0, 255})

    def test_breathing_goes_dark_and_back(self):
        r, x = li.Renderer(), config(mode="breathing", color="#00FF00", breathe_seconds=2.0)
        greens = [r.frame(x, 0.1)[1] for _ in range(20)]
        self.assertEqual(min(greens), 0)
        self.assertEqual(max(greens), 255)

    def test_thermal_runs_from_blue_to_red(self):
        x = config(mode="thermal", cool_temp=40, hot_temp=80)
        for temp, want in ((20, (0, 0, 255)), (60, (0, 255, 0)), (95, (255, 0, 0))):
            self.assertEqual(li.Renderer().frame(x, 0.2, temp=temp), want)

    def test_thermal_glides_and_keeps_the_last_colour_without_a_reading(self):
        r, x = li.Renderer(), config(mode="thermal")
        r.frame(x, 0.2, temp=30)
        after = r.frame(x, 0.2, temp=100)
        self.assertGreater(after[2], after[0])                 # still bluish
        self.assertEqual(r.frame(x, 0.2, temp=None), after)

    def test_music_dips_to_the_floor_and_flashes_on_a_hit(self):
        for style, hit in (("onset", {"onset": 1.0}), ("level", {"level": 1.0})):
            r = li.Renderer()
            x = config(mode="static", color="#FFFFFF", music=True, music_style=style)
            for _ in range(200):
                low = r.frame(x, 0.03, playing=True)
            self.assertLess(low[0], 40)
            self.assertGreater(r.frame(x, 0.03, playing=True, **hit)[0], 240)
            for _ in range(200):
                back = r.frame(x, 0.03)
            self.assertGreater(back[0], 250)                   # silence: the plain colour again

    def test_it_only_hurries_while_something_moves(self):
        r = li.Renderer()
        idle = dict(playing=False, gaming=False)
        self.assertEqual(r.interval(config(mode="static"), **idle), li.IDLE_INTERVAL)
        self.assertEqual(r.interval(config(mode="thermal"), **idle), li.THERMAL_INTERVAL)
        self.assertAlmostEqual(r.interval(config(mode="rainbow"), **idle), 1 / 30)
        self.assertEqual(r.interval(config(mode="rainbow"), playing=False, gaming=True),
                         li.GAME_INTERVAL)
        self.assertAlmostEqual(r.interval(config(mode="static"), playing=True, gaming=True), 1 / 30)


class Bass(unittest.TestCase):
    def test_hits_land_on_the_kicks_of_a_120_bpm_track(self):
        rnd, rate = random.Random(1), li.RATE
        every, f = rate // 2, li.BassFollower()
        hits = []
        for start in range(0, 10 * rate, li.CHUNK):
            chunk = array.array("h")
            for i in range(start, start + li.CHUNK):
                t, k = i / rate, i % every
                pad = 1500 * math.sin(2 * math.pi * 220 * t) + rnd.uniform(-800, 800)
                kick = 14000 * math.exp(-k / (0.06 * rate)) * math.sin(2 * math.pi * 60 * k / rate)
                chunk.append(int(pad + kick))
            f.feed(chunk, start / rate)
            if f.take()[0] ** 1.5 > 0.5 and start > 2 * rate:
                hits.append((start % every) / rate)
        self.assertGreaterEqual(len(hits), 14)                 # 16 kicks in 8 s
        self.assertTrue(all(h < 0.1 or h > 0.48 for h in hits), hits)

    def test_silence_is_silence(self):
        f = li.BassFollower()
        f.feed(array.array("h", bytes(256)), 1.0)
        self.assertEqual(f.take(), (0.0, 0.0))
        self.assertEqual(f.last_sound, -math.inf)


class Audio(unittest.TestCase):
    """AudioCapture with a script standing in for parec."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"PATH": self.tmp.name + os.pathsep + os.environ["PATH"]})
        env.start()
        self.addCleanup(env.stop)
        self.log = []

    def parec(self, script):
        p = Path(self.tmp.name) / "parec"
        p.write_text("#!/bin/sh\n" + script)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def capture(self, **kw):
        a = li.AudioCapture(log=self.log.append, **kw).start()
        self.addCleanup(a.close)
        return a

    def test_hears_sound_and_stops_promptly(self):
        self.parec("exec tr '\\0' '\\100' < /dev/zero\n")            # a loud constant
        woke = threading.Event()
        a = self.capture(on_sound=woke.set)
        self.assertTrue(woke.wait(5))
        self.assertTrue(a.playing(time.monotonic(), 2))
        t0 = time.monotonic()
        a.close()
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(self.log, [])                          # our own stop is not an error

    def test_says_why_once_when_parec_fails(self):
        self.parec("echo 'Connection failure: Connection refused' >&2; exit 1\n")
        with mock.patch.object(li, "AUDIO_RETRY", 0.02):
            a = self.capture()
            time.sleep(0.4)
            a.close()
        self.assertEqual(len(self.log), 1)
        self.assertIn("Connection refused", self.log[0])

    def test_the_source_can_be_chosen(self):
        self.assertIn("--device=@DEFAULT_MONITOR@", li.AudioCapture().command())
        self.assertIn("--device=mic", li.AudioCapture("mic").command())


class FakeAura:
    made = []

    def __init__(self, *args):
        self.args, self.shown, self.error, self.resets = args, [], "", 0
        self.info = aura.AuraInfo("/dev/hidraw9", "0b05:1bed", "AURA")
        self.connected = True
        FakeAura.made.append(self)

    def show(self, rgb):
        self.shown.append(rgb)
        return True

    def reset(self):
        self.resets += 1

    def close(self):
        self.connected = False


class Worker(unittest.TestCase):
    def setUp(self):
        FakeAura.made = []
        self.log = []

    def start(self, cfg, **kw):
        w = li.Lights(cfg, log=self.log.append, aura_factory=FakeAura, **kw).start()
        self.addCleanup(w.close)
        self.assertTrue(wait_for(lambda: FakeAura.made and FakeAura.made[0].shown))
        return w

    def test_a_config_change_shows_at_once(self):
        w = self.start(config(mode="static", color="#FF0000"))
        self.assertEqual(FakeAura.made[0].shown, [(255, 0, 0)])
        t0 = time.monotonic()
        w.update(config(mode="static", color="#0000FF"))
        self.assertTrue(wait_for(lambda: FakeAura.made[0].shown[-1] == (0, 0, 255)))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(len(FakeAura.made), 1)                 # no need to reopen
        self.assertEqual(w.status()["color"], "#0000FF")
        self.assertEqual(w.status()["device"], "/dev/hidraw9")

    def test_a_fixed_colour_is_not_sent_over_and_over(self):
        self.start(config(mode="static", color="#FF0000"))
        time.sleep(1.3)
        self.assertEqual(len(FakeAura.made[0].shown), 1)

    def test_a_new_channel_reopens_the_controller(self):
        w = self.start(config(mode="static"))
        w.update(config(mode="static", channel=3))
        self.assertTrue(wait_for(lambda: len(FakeAura.made) == 2))
        self.assertEqual(FakeAura.made[1].args, ("auto", 3, 1))
        self.assertFalse(FakeAura.made[0].connected)

    def test_a_suspend_sets_the_mode_again(self):
        slept = [0.0]
        with mock.patch.object(li, "_asleep", lambda: slept[0]):
            w = self.start(config(mode="static"))
            slept[0] = 60.0
            w._wake.set()
            self.assertTrue(wait_for(lambda: FakeAura.made[0].resets == 1))
            self.assertTrue(wait_for(lambda: len(FakeAura.made[0].shown) == 2))
            w.close()

    def test_exit_colour(self):
        w = self.start(config(mode="static", color="#FF0000", exit_color="#010203"))
        w.close()
        self.assertEqual(FakeAura.made[0].shown[-1], (1, 2, 3))
        self.assertFalse(FakeAura.made[0].connected)

    def test_sound_is_captured_only_when_asked_for(self):
        made = []

        def audio(*args):
            m = mock.Mock(source=args[0], error="")
            m.start.return_value = m
            m.playing.return_value = False
            m.bass.take.return_value = (0.0, 0.0)
            made.append(m)
            return m
        w = self.start(config(mode="static"), audio_factory=audio)
        self.assertEqual(made, [])
        w.update(config(mode="static", music=True))
        self.assertTrue(wait_for(lambda: made))
        w.update(config(mode="off", music=True))
        self.assertTrue(wait_for(lambda: made[0].close.called))

    def test_a_bug_in_the_lights_is_logged_and_contained(self):
        with mock.patch.object(li.Renderer, "frame", side_effect=RuntimeError("boom")):
            w = li.Lights(config(), log=self.log.append, aura_factory=FakeAura).start()
            self.assertTrue(wait_for(lambda: self.log))
            w.close()
        self.assertIn("boom", self.log[0])
        self.assertIn("boom", w.status()["error"])


class Config(unittest.TestCase):
    def test_bad_values(self):
        for key, val in [("mode", "disco"), ("color", "red"), ("color", "#80FF0000"),
                         ("brightness", 101), ("brightness", 50.5), ("fps", 0), ("fps", True),
                         ("cycle_seconds", 0), ("cycle_seconds", math.nan), ("music", 1),
                         ("music_decay", 0), ("music_style", "x"), ("hot_temp", 40),
                         ("controller", "0b05:1c76"), ("channel", 8), ("leds", 0),
                         ("audio_source", 1), ("exit_color", "x"), ("nope", 1)]:
            with self.assertRaises(c.ConfigError, msg=f"{key}={val}"):
                c.validate(config(**{key: val}))

    def test_off_by_default(self):
        self.assertIs(c.DEFAULTS["lights"]["enabled"], False)
        self.assertIs(c.DEFAULTS["lights"]["music"], False)

    def test_the_section_is_saved_only_once_used(self):
        # ryuoctl 0.3 refuses a config with a section it doesn't know
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            c.save(copy.deepcopy(c.DEFAULTS), p)
            self.assertNotIn("lights", tomllib.loads(p.read_text()))
            x = config(mode="thermal")
            c.save(x, p)
            self.assertEqual(c.load(p), x)

    def test_every_key_is_in_the_example_file(self):
        example = Path(__file__).resolve().parent.parent / "config.example.toml"
        self.assertEqual(tomllib.loads(example.read_text())["lights"], c.DEFAULTS["lights"])


class Packaging(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_the_udev_rule_names_every_product_and_matches_the_packaged_one(self):
        self.assertEqual((self.ROOT / "packaging/70-ryuoctl.rules").read_text(), cli.UDEV_RULE)
        for line in cli.UDEV_RULE.splitlines():
            if not line.startswith("#"):
                self.assertIn("{idProduct}==", line)
        for usb_id in aura.TESTED:
            self.assertIn(f'ATTRS{{idProduct}}=="{usb_id.split(":")[1]}"', cli.UDEV_RULE)

    def test_the_flatpak_can_hear_music(self):
        text = (self.ROOT / "packaging/flatpak/io.github.bamr87.Ryuoctl.yml").read_text()
        self.assertIn("  - --socket=pulseaudio\n", text)


class Cli(unittest.TestCase):
    def test_enable_set_and_disable(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"RYUOCTL_CONFIG": str(Path(d) / "c.toml"), "XDG_RUNTIME_DIR": d}), \
                mock.patch("builtins.print") as out:
            self.assertEqual(cli.main(["set", "lights-mode", "Static"]), 0)
            self.assertIn("lights enable", out.call_args[0][0])
            self.assertEqual(cli.main(["lights", "enable"]), 0)
            self.assertEqual(cli.main(["set", "lights-color", "#00FF9C"]), 0)
            self.assertEqual(cli.main(["set", "lights-color", "green"]), 1)
            self.assertEqual(cli.main(["set", "lights-music", "on"]), 0)
            got = c.load()["lights"]
            self.assertEqual((got["enabled"], got["mode"], got["color"], got["music"]),
                             (True, "static", "#00FF9C", True))
            self.assertEqual(cli.main(["lights", "disable"]), 0)
            self.assertIs(c.load()["lights"]["enabled"], False)

    def test_every_setting_has_a_set_key(self):
        settable = {key for sec, key, _ in cli.SET_KEYS.values() if sec == "lights"}
        self.assertEqual(settable, set(c.DEFAULTS["lights"]) - {"enabled"})

    def test_status_text(self):
        x = config(mode="rainbow", music=True)
        self.assertIn("lights enable", cli._lights_text(c.DEFAULTS, None))
        self.assertIn("waiting", cli._lights_text(x, None))
        self.assertIn("restart", cli._lights_text(x, {"pid": 1}))       # an older service
        self.assertIn("NOT WORKING: gone", cli._lights_text(x, {"lights": {"error": "gone"}}))
        self.assertIn("#FF0000", cli._lights_text(x, {"lights": {"color": "#FF0000", "error": ""}}))


if __name__ == "__main__":
    unittest.main()
