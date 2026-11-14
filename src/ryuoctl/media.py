# SPDX-License-Identifier: GPL-3.0-or-later
"""Getting your own images and videos onto the screen.

There is no working upload over HID (PROTOCOL.md section 4, `transport`), so
files go on with `adb push` into /sdcard/pcMedia/. The cooler's adb is an
unauthenticated *root* shell; this module only ever runs `adb push` to that one
directory plus a read-only `adb get-state`, and refuses names with a path in
them.

Videos are re-encoded with ffmpeg to HEVC at the panel's native size, because
the decoder black-screens H.264 above 1920 px wide (PROTOCOL.md section 7).
Stills and GIFs go through unchanged; the device scales them itself.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import proto

DEVICE_DIR = "/sdcard/pcMedia/"
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
STILL_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
GIF_EXT = {".gif"}

SIZES = {"full": proto.PANEL, "zone1": proto.ZONE1, "zone2": proto.ZONE2}


class MediaError(Exception):
    pass


def find_adb() -> str | None:
    cands = [os.environ.get("RYUOCTL_ADB"), shutil.which("adb"),
             str(Path.home() / ".local/opt/platform-tools/adb"),
             str(Path.home() / "Android/Sdk/platform-tools/adb")]
    for c in cands:
        if c and os.access(c, os.X_OK):
            return c
    return None


def _adb(serial: str | None) -> list[str]:
    adb = find_adb()
    if not adb:
        raise MediaError(
            "adb not found. Install Android platform-tools (distro package 'android-tools', "
            "or unzip https://dl.google.com/android/repository/platform-tools-latest-linux.zip "
            "into ~/.local/opt) or set RYUOCTL_ADB=/path/to/adb")
    return [adb] + (["-s", serial] if serial else [])


def adb_state(serial: str | None = None) -> str:
    try:
        r = subprocess.run(_adb(serial) + ["get-state"], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return "timeout"
    return (r.stdout.strip() or r.stderr.strip() or "unknown")


def safe_name(name: str) -> str:
    """A device file name: bare, ASCII-safe, and not starting with RYUO.

    Names starting with 'RYUO' are looked up in pcMediaPreset/ instead of
    pcMedia/ by the device, so an upload called that would never be found.
    """
    stem, ext = os.path.splitext(os.path.basename(name))
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "media"
    if stem.upper().startswith("RYUO"):
        stem = "my_" + stem
    out = (stem[:48] + ext.lower())
    return proto.check_media_name(out)


def convert(src: Path, target: str = "full", *, codec: str = "libx265",
            crf: int = 24, out_dir: Path | None = None) -> Path:
    """Re-encode a video for the panel. Returns the new file's path."""
    if target not in SIZES:
        raise MediaError(f"target must be one of {list(SIZES)}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaError("ffmpeg not found; install it or pass --no-convert with a ready-made HEVC .mp4")
    w, h = SIZES[target]
    out_dir = out_dir or Path(tempfile.mkdtemp(prefix="ryuoctl-"))
    dst = out_dir / (Path(safe_name(src.name)).stem + ".mp4")
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"setsar=1,crop={w}:{h}")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", str(src),
           "-vf", vf, "-c:v", codec]
    if codec == "libx265":
        cmd += ["-crf", str(crf), "-preset", "medium", "-x265-params", "log-level=error"]
    cmd += ["-tag:v", "hvc1", "-pix_fmt", "yuv420p", "-maxrate", "8M", "-bufsize", "16M",
            "-movflags", "+faststart", "-an", str(dst)]
    r = subprocess.run(cmd)
    if r.returncode != 0 or not dst.exists():
        raise MediaError(f"ffmpeg failed converting {src}")
    return dst


def prepare(src: Path, target: str = "full", convert_video: bool = True) -> tuple[Path, str]:
    """(local file to push, device file name)."""
    if not src.is_file():
        raise MediaError(f"{src}: no such file")
    ext = src.suffix.lower()
    if ext in VIDEO_EXT:
        if convert_video:
            out = convert(src, target)
            return out, out.name
        if ext != ".mp4":
            raise MediaError("the device plays .mp4 only; drop --no-convert to re-encode")
        return src, safe_name(src.name)
    if ext in STILL_EXT or ext in GIF_EXT:
        return src, safe_name(src.name)
    raise MediaError(f"unsupported file type {ext!r}")


def push(local: Path, name: str, serial: str | None = None) -> None:
    proto.check_media_name(name)
    state = adb_state(serial)
    if state != "device":
        raise MediaError(f"the cooler is not reachable over adb (state: {state}). "
                         f"Check `adb devices`; it shows up as 'cm16'.")
    r = subprocess.run(_adb(serial) + ["push", str(local), DEVICE_DIR + name])
    if r.returncode != 0:
        raise MediaError(f"adb push failed for {name}")
