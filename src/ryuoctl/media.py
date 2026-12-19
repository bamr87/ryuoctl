# SPDX-License-Identifier: GPL-3.0-or-later
"""Getting your own images and videos onto the screen.

There is no working upload over HID (PROTOCOL.md section 4, `transport`), so
files go on with `adb push` into /sdcard/pcMedia/. The cooler's adb is an
unauthenticated *root* shell; this module only ever runs `adb push` to that one
directory, plus the read-only `adb get-state` and `adb exec-out screencap`, and
refuses names with a path in them.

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
from collections.abc import Callable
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


def _duration(src: Path) -> float:
    """Length of a video in seconds, or 0 if ffprobe can't tell."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(src)],
                           capture_output=True, text=True, timeout=30)
        return max(0.0, float(r.stdout.strip() or 0))
    except (subprocess.SubprocessError, ValueError, OSError):
        return 0.0


def convert(src: Path, target: str = "full", *, codec: str = "libx265",
            crf: int = 24, out_dir: Path | None = None,
            progress: Callable[[float], None] | None = None) -> Path:
    """Re-encode a video for the panel. Returns the new file's path.

    `progress`, if given, is called with the fraction done (0-1) as ffmpeg
    works, or with -1 when the length is unknown; ffmpeg's own progress line
    is printed only when there is no callback.
    """
    if target not in SIZES:
        raise MediaError(f"target must be one of {list(SIZES)}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaError("ffmpeg not found; install it or pass --no-convert with a ready-made HEVC .mp4")
    w, h = SIZES[target]
    created = out_dir is None
    out_dir = out_dir or Path(tempfile.mkdtemp(prefix="ryuoctl-"))
    try:
        dst = _encode(ffmpeg, src, out_dir, w, h, codec, crf, progress)
    except BaseException:
        # A failed or interrupted encode leaves a partial file behind; the
        # directory is ours to remove only if we created it.
        if created:
            shutil.rmtree(out_dir, ignore_errors=True)
        raise
    return dst


def _encode(ffmpeg: str, src: Path, out_dir: Path, w: int, h: int, codec: str, crf: int,
            progress: Callable[[float], None] | None) -> Path:
    dst = out_dir / (Path(safe_name(src.name)).stem + ".mp4")
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"setsar=1,crop={w}:{h}")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-vf", vf, "-c:v", codec]
    if codec == "libx265":
        cmd += ["-crf", str(crf), "-preset", "medium", "-x265-params", "log-level=error"]
    cmd += ["-tag:v", "hvc1", "-pix_fmt", "yuv420p", "-maxrate", "8M", "-bufsize", "16M",
            "-movflags", "+faststart", "-an", str(dst)]
    if progress is None:
        r = subprocess.run(cmd[:4] + ["-stats"] + cmd[4:])
        rc, detail = r.returncode, ""
    else:
        total = _duration(src)
        # stderr goes to a file, not a second pipe: reading stdout to EOF while
        # ffmpeg blocks on a full stderr pipe would deadlock both processes.
        with tempfile.TemporaryFile(mode="w+", errors="replace") as err:
            proc = subprocess.Popen(cmd[:4] + ["-nostats", "-progress", "pipe:1"] + cmd[4:],
                                    stdout=subprocess.PIPE, stderr=err, text=True)
            try:
                for line in proc.stdout:
                    key, _, val = line.strip().partition("=")
                    if key == "out_time_us" and val.isdigit():
                        progress(min(1.0, int(val) / 1e6 / total) if total else -1)
            except BaseException:
                proc.kill()
                proc.wait()
                raise
            finally:
                proc.stdout.close()
            rc = proc.wait()
            err.seek(0)
            detail = err.read().strip()
    if rc != 0 or not dst.exists():
        raise MediaError(f"ffmpeg failed converting {src.name}" + (f": {detail}" if detail else ""))
    return dst


def prepare(src: Path, target: str = "full", convert_video: bool = True,
            progress: Callable[[float], None] | None = None) -> tuple[Path, str]:
    """(local file to push, device file name)."""
    if not src.is_file():
        raise MediaError(f"{src}: no such file")
    ext = src.suffix.lower()
    if ext in VIDEO_EXT:
        if convert_video:
            out = convert(src, target, progress=progress)
            return out, out.name
        if ext != ".mp4":
            raise MediaError("the device plays .mp4 only; drop --no-convert to re-encode")
        return src, safe_name(src.name)
    if ext in STILL_EXT or ext in GIF_EXT:
        return src, safe_name(src.name)
    raise MediaError(f"unsupported file type {ext!r}")


def screencap(serial: str | None = None, timeout: float = 15) -> bytes:
    """A PNG of what the panel shows right now (read-only)."""
    try:
        r = subprocess.run(_adb(serial) + ["exec-out", "screencap", "-p"],
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise MediaError("the cooler took too long to take a screenshot") from e
    if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
        msg = r.stderr.decode(errors="replace").strip() or "no image came back"
        raise MediaError(f"screenshot failed: {msg}")
    return r.stdout


def push(local: Path, name: str, serial: str | None = None, quiet: bool = False) -> None:
    """Copy a prepared file into /sdcard/pcMedia/ on the cooler."""
    proto.check_media_name(name)
    state = adb_state(serial)
    if state != "device":
        raise MediaError(f"the cooler is not reachable over adb (state: {state}). "
                         f"Check `adb devices`; it shows up as 'cm16'.")
    r = subprocess.run(_adb(serial) + ["push", str(local), DEVICE_DIR + name],
                       stdout=subprocess.DEVNULL if quiet else None, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        detail = r.stderr.strip()
        raise MediaError(f"adb push failed for {name}" + (f": {detail}" if detail else ""))
