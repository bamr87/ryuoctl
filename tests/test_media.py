# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from ryuoctl.media import safe_name


class Names(unittest.TestCase):
    def test_safe_names(self):
        self.assertEqual(safe_name("My Clip (final).MP4"), "My_Clip_final.mp4")
        self.assertEqual(safe_name("/home/x/../RYUO_IV_HW_Info_02.mp4"), "my_RYUO_IV_HW_Info_02.mp4")
        self.assertEqual(safe_name("???.png"), "media.png")


if __name__ == "__main__":
    unittest.main()
