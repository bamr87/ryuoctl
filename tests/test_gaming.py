# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from ryuoctl.gaming import GameDetector


def feed(det, loads, start=0.0, step=1.0):
    """Feed one reading per `step` seconds; return the state after each."""
    return [det.update(load, start + i * step) for i, load in enumerate(loads)]


class GameDetection(unittest.TestCase):
    def test_enters_after_the_gpu_stays_busy(self):
        d = GameDetector()
        states = feed(d, [90] * 7)
        self.assertEqual(states, [False] * 5 + [True] * 2)     # on at t=5 s

    def test_short_spikes_do_not_count(self):
        d = GameDetector()
        self.assertFalse(any(feed(d, [95, 95, 95, 10, 95, 95, 95, 10] * 3)))

    def test_leaves_only_after_a_long_quiet_spell(self):
        d = GameDetector()
        feed(d, [80] * 6)
        self.assertTrue(d.active)
        states = feed(d, [5] * 22, start=6)
        self.assertTrue(all(states[:20]))                        # loading screens, menus
        self.assertFalse(states[-1])

    def test_middling_load_keeps_the_current_state(self):
        d = GameDetector()
        self.assertFalse(any(feed(d, [30] * 60)))                # between the thresholds
        feed(d, [80] * 6, start=60)
        self.assertTrue(all(feed(d, [30] * 60, start=66)))

    def test_a_busy_reading_restarts_the_quiet_count(self):
        d = GameDetector()
        feed(d, [80] * 6)
        feed(d, [5] * 15, start=6)
        d.update(60, 21)
        self.assertTrue(all(feed(d, [5] * 15, start=22)))

    def test_reset(self):
        d = GameDetector()
        feed(d, [80] * 6)
        d.reset()
        self.assertFalse(d.active)
        self.assertFalse(d.update(80, 100))


if __name__ == "__main__":
    unittest.main()
