# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ryuoctl import media
from ryuoctl.media import MediaError, safe_name

# Fake ffmpeg bodies. The output path is always ffmpeg's last argument.
FAIL_PARTIAL = 'for a; do out="$a"; done\nhead -c 4096 /dev/zero > "$out"\necho "boom: bad input" >&2\nexit 1\n'
FAIL_CHATTY = ('for a; do out="$a"; done\nhead -c 4096 /dev/zero > "$out"\n'
               'head -c 200000 /dev/zero | tr "\\0" x >&2\necho "chatty decoder error" >&2\nexit 1\n')
SUCCEED = ('for a; do out="$a"; done\necho out_time_us=2500000\necho out_time_us=5000000\n'
           'echo progress=end\nhead -c 4096 /dev/zero > "$out"\nexit 0\n')
FFPROBE = 'echo 5.0\n'


class Names(unittest.TestCase):
    def test_safe_names(self):
        self.assertEqual(safe_name("My Clip (final).MP4"), "My_Clip_final.mp4")
        self.assertEqual(safe_name("/home/x/../RYUO_IV_HW_Info_02.mp4"), "my_RYUO_IV_HW_Info_02.mp4")
        self.assertEqual(safe_name("???.png"), "media.png")



class Convert(unittest.TestCase):
    """convert() against fake ffmpeg/ffprobe binaries on PATH, with a private TMPDIR."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="test-media-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.src = self.root / "in.mp4"
        self.src.write_bytes(b"not really a video")
        self._fake("ffprobe", FFPROBE)
        for p in (mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                               "TMPDIR": str(self.tmp)}),
                  mock.patch.object(tempfile, "tempdir", str(self.tmp))):
            p.start()
            self.addCleanup(p.stop)

    def _fake(self, name, body):
        f = self.bin / name
        f.write_text("#!/bin/sh\n" + body)
        f.chmod(f.stat().st_mode | stat.S_IXUSR)

    def _leftovers(self):
        return sorted(p.name for p in self.tmp.glob("ryuoctl-*"))

    def test_failure_removes_its_temp_dir(self):
        self._fake("ffmpeg", FAIL_PARTIAL)
        with self.assertRaises(MediaError):
            media.convert(self.src)
        self.assertEqual(self._leftovers(), [])

    def test_failure_with_progress_removes_its_temp_dir(self):
        self._fake("ffmpeg", FAIL_PARTIAL)
        with self.assertRaises(MediaError) as cm:
            media.convert(self.src, progress=lambda f: None)
        self.assertIn("boom: bad input", str(cm.exception))
        self.assertEqual(self._leftovers(), [])

    def test_failure_keeps_a_caller_supplied_dir(self):
        self._fake("ffmpeg", FAIL_PARTIAL)
        out = self.root / "mine"
        out.mkdir()
        for progress in (None, lambda f: None):
            with self.assertRaises(MediaError):
                media.convert(self.src, out_dir=out, progress=progress)
            self.assertTrue(out.is_dir())

    def test_chatty_stderr_does_not_deadlock(self):
        self._fake("ffmpeg", FAIL_CHATTY)
        result = {}

        def run():
            try:
                media.convert(self.src, progress=lambda f: None)
            except BaseException as e:  # noqa: BLE001 - handed back to the test thread
                result["error"] = e

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "convert() hung on a full stderr pipe")
        self.assertIsInstance(result.get("error"), MediaError)
        self.assertIn("chatty decoder error", str(result["error"]))
        self.assertEqual(self._leftovers(), [])

    def test_success_returns_dst_in_a_ryuoctl_dir_and_reports_progress(self):
        self._fake("ffmpeg", SUCCEED)
        seen = []
        dst = media.convert(self.src, progress=seen.append)
        self.assertTrue(dst.is_file())
        self.assertTrue(dst.parent.name.startswith("ryuoctl-"))
        self.assertEqual(dst.parent.parent, self.tmp)
        self.assertEqual(seen, [0.5, 1.0])
        dst2 = media.convert(self.src)
        self.assertTrue(dst2.is_file())
        self.assertTrue(dst2.parent.name.startswith("ryuoctl-"))


if __name__ == "__main__":
    unittest.main()
