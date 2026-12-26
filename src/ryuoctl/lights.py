# SPDX-License-Identifier: GPL-3.0-or-later
"""The fan lights: colour effects that can pulse to music.

The controller channel the fans hang on shows one colour for all of them and
doesn't run the board's own animations, so every effect is made here, frame by
frame: a fixed colour, breathing, a rainbow, or a colour that follows the CPU
or GPU temperature. With `lights.music` on, the brightness also follows the
bass of whatever the PC is playing.

The background service runs this on its own thread. It doesn't depend on the
cooler's screen: a screen that reconnects, or none at all, leaves the lights
running. It sleeps as long as the effect allows: about once a second for a
fixed colour, `lights.fps` times a second only while something moves.

Sound comes from `parec` (PulseAudio, or PipeWire's PulseAudio server) reading
the default output's monitor. It is reduced to two numbers in memory and never
stored or sent anywhere. parec rather than pw-record, because pw-record hands
audio over in 256 ms bursts, which puts the pulses visibly off the beat.
"""

from __future__ import annotations

import array
import colorsys
import math
import shutil
import subprocess
import sys
import threading
import time

from .aura import Aura

RATE = 8000                     # Hz, mono; plenty for bass
CHUNK = 128                     # samples per analysis step: 16 ms
SOUND_FLOOR = 120.0             # RMS; below this (about -49 dBFS) counts as silence
BASS_FLOOR = 250.0 ** 2         # bass energy that can light anything up
LEVEL_RANGE_DB = 15.0           # "level" style: this far below the loudest bass is dark
GAMMA = 2.2                     # perceived brightness -> LED drive

IDLE_INTERVAL = 1.0             # seconds between frames when nothing moves
THERMAL_INTERVAL = 0.2          # the temperature colour glides, slowly
GAME_INTERVAL = 0.1             # slowest rate for a moving effect while a game runs
TEMP_EVERY = 2.0                # seconds between temperature reads
RESEND = 10.0                   # repeat an unchanged colour this often; notices an unplug
AUDIO_RETRY = 5.0


def parse_rgb(value: str) -> tuple[int, int, int]:
    """'#RRGGBB', or the screen's '#AARRGGBB' with the alpha ignored."""
    v = value.lstrip("#")[-6:]
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def base_color(cfg: dict) -> tuple[int, int, int]:
    """The fixed colour: the lights' own, or the screen's label colour if that is empty."""
    return parse_rgb(cfg["lights"]["color"] or cfg["screen"]["title_color"])


def thermal_hue(temp: float, cool: float, hot: float) -> float:
    """Blue at `cool` and below, through green and yellow, to red at `hot` and above."""
    x = max(0.0, min(1.0, (temp - cool) / (hot - cool)))
    return (1.0 - x) * 2 / 3


# ------------------------------------------------------------ sound
class BassFollower:
    """Turns 8 kHz samples into `onset` (how hard the bass just hit) and `level` (how
    loud it is), both 0-1 and scaled to the recent past.

    They are continuous on purpose. An earlier version decided beat / no beat, and the
    wrong decisions showed up as flashes at random moments.
    """

    def __init__(self):
        self._alpha = 1.0 - math.exp(-2.0 * math.pi * 150.0 / RATE)   # one-pole low-pass, 150 Hz
        self._lp = 0.0
        self._prev_db: float | None = None
        self._rise_mean = 0.0           # ~1.5 s average of the rise per step
        self._peak_rise = 1.0           # recent biggest rise, slow release
        self._peak_db = 0.0             # recent loudest bass, slow release
        self._onset = self._level = 0.0
        self._lock = threading.Lock()   # feed() and take() run on different threads
        self.rms = 0.0
        self.last_sound = -math.inf

    def feed(self, samples, now: float) -> None:
        n = len(samples)
        if not n:
            return
        lp, a, bass, total = self._lp, self._alpha, 0.0, 0
        for x in samples:
            lp += a * (x - lp)
            bass += lp * lp
            total += x * x
        self._lp = lp
        bass /= n
        self.rms = math.sqrt(total / n)
        if self.rms > SOUND_FLOOR:
            self.last_sound = now
        db = 10.0 * math.log10(1e4 + bass)
        rise = 0.0 if self._prev_db is None else max(0.0, db - self._prev_db)
        self._prev_db = db
        if bass > BASS_FLOOR:
            self._peak_rise = max(rise, self._peak_rise * 0.995, 1.0)     # half-life ~2 s
            span = self._peak_rise - self._rise_mean
            onset = (rise - self._rise_mean) / span if span > 0.5 else 0.0
            self._peak_db = max(db, self._peak_db - 0.02)                 # ~1.2 dB/s
            level = 1.0 + (db - self._peak_db) / LEVEL_RANGE_DB
            with self._lock:
                self._onset = max(self._onset, min(1.0, onset))
                self._level = max(self._level, level)
        self._rise_mean += min(1.0, n / RATE / 1.5) * (rise - self._rise_mean)

    def take(self) -> tuple[float, float]:
        """The largest (onset, level) since the last call."""
        with self._lock:
            out = self._onset, self._level
            self._onset = self._level = 0.0
        return out


class AudioCapture:
    """Runs parec on its own thread and feeds a BassFollower."""

    def __init__(self, source: str = "", log=print, on_sound=None):
        self.source = source
        self.bass = BassFollower()
        self.error = ""
        self._log, self._on_sound = log, on_sound
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()   # guards _proc against close()
        self._thread = threading.Thread(target=self._run, name="lights-audio", daemon=True)

    def start(self) -> "AudioCapture":
        self._thread.start()
        return self

    def command(self) -> list[str]:
        return ["parec", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le",
                f"--device={self.source or '@DEFAULT_MONITOR@'}", "--latency-msec=20",
                "--client-name=ryuoctl", "--stream-name=Fan lights (music)"]

    def playing(self, now: float, silence: float) -> bool:
        return now - self.bass.last_sound < silence

    def _run(self) -> None:
        while not self._stop.is_set():
            why = self._capture()
            if self._stop.is_set():
                return
            if why != self.error:       # once per reason, not every retry
                self.error = why
                self._log(f"lights: no sound to follow: {why}; retrying every {AUDIO_RETRY:.0f} s")
            self._stop.wait(AUDIO_RETRY)

    def _capture(self) -> str:
        """Read until parec ends; returns why it did."""
        if not shutil.which("parec"):
            return "parec is not installed (it comes with PulseAudio's client tools)"
        with self._lock:
            if self._stop.is_set():
                return ""
            try:
                proc = self._proc = subprocess.Popen(
                    self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE)
            except OSError as e:
                return str(e)
        try:
            size, quiet = CHUNK * 2, True
            while len(data := proc.stdout.read(size)) == size:
                samples = array.array("h", data)
                if sys.byteorder == "big":
                    samples.byteswap()
                now = time.monotonic()
                self.bass.feed(samples, now)
                self.error = ""
                was, quiet = quiet, not self.playing(now, 0.5)
                if was and not quiet and self._on_sound:
                    self._on_sound()
            message = proc.stderr.read().decode(errors="replace").strip().splitlines()
            return message[-1] if message else "parec stopped"
        finally:
            self._reap(proc)

    @staticmethod
    def _reap(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()  # ends the reader's blocking read
        if self._thread.is_alive():
            self._thread.join(3)


# ------------------------------------------------------------ effects
class Renderer:
    """Time, temperature and sound in; one colour out. No I/O, so it is easy to test."""

    def __init__(self):
        self.phase = 0.0                # position in the rainbow or the breath, 0-1
        self.hue: float | None = None   # the temperature colour, gliding
        self.mix = 0.0                  # 0 = plain effect, 1 = fully following the music
        self.pulse = 0.0

    def frame(self, cfg: dict, dt: float, *, temp: float | None = None, playing: bool = False,
              onset: float = 0.0, level: float = 0.0) -> tuple[int, int, int]:
        c = cfg["lights"]
        mode = c["mode"]
        if mode == "off":
            return 0, 0, 0
        hit = 0.0
        if playing:
            hit = onset ** 1.5 if c["music_style"] == "onset" else level ** 2     # big hits count
        self.mix += ((1.0 if playing else 0.0) - self.mix) * min(1.0, dt / 0.6)
        self.pulse = max(self.pulse * math.exp(-dt / c["music_decay"]), hit)

        value = 1.0
        if mode == "rainbow":
            self.phase = (self.phase + dt / c["cycle_seconds"] + c["music_hue_kick"] * hit) % 1.0
            hue, sat = self.phase, 1.0
        elif mode == "thermal":
            if temp:                    # no reading: keep the last colour
                want = thermal_hue(temp, c["cool_temp"], c["hot_temp"])
                self.hue = want if self.hue is None else \
                    self.hue + (want - self.hue) * min(1.0, dt / 2.0)
            hue, sat = 1 / 3 if self.hue is None else self.hue, 1.0
        else:
            hue, sat, value = colorsys.rgb_to_hsv(*(x / 255 for x in base_color(cfg)))
            if mode == "breathing":
                self.phase = (self.phase + dt / c["breathe_seconds"]) % 1.0
                value *= (0.5 + 0.5 * math.cos(2 * math.pi * self.phase)) ** GAMMA

        floor = c["music_floor"] / 100
        music = 1.0 - self.mix + self.mix * (floor + (1.0 - floor) * self.pulse)
        value *= (c["brightness"] / 100 * music) ** GAMMA
        r, g, b = colorsys.hsv_to_rgb(hue, sat * c["saturation"] / 100, value)
        return round(r * 255), round(g * 255), round(b * 255)

    def interval(self, cfg: dict, *, playing: bool, gaming: bool) -> float:
        """Seconds until the next frame is worth drawing."""
        c = cfg["lights"]
        fast = 1.0 / c["fps"]
        if c["mode"] == "off":
            return IDLE_INTERVAL
        if playing or self.mix > 0.004:
            return fast
        if c["mode"] == "static":
            return IDLE_INTERVAL
        if c["mode"] == "thermal":
            return THERMAL_INTERVAL
        return max(fast, GAME_INTERVAL) if gaming else fast


class Temperatures:
    """The temperature `lights.thermal_source` names, read at most every TEMP_EVERY seconds.

    It has its own Sensors, as the metrics exporter does, so the colour keeps
    following the temperature while the screen is away.
    """

    def __init__(self):
        self._sensors = None
        self._settings: dict | None = None
        self._read_at = -math.inf
        self._value: float | None = None

    def get(self, cfg: dict, now: float) -> float | None:
        from .config import sensor_settings
        from .sensors import Sensors
        settings = sensor_settings(cfg)
        if settings != self._settings:
            self._sensors, self._settings = Sensors(**settings), settings
            self._read_at = -math.inf
        if now - self._read_at >= TEMP_EVERY:
            self._read_at = now
            src = cfg["lights"]["thermal_source"]
            temps = []
            if src in ("cpu", "max"):
                temps.append(self._sensors.cpu()["temperature"])
            if src in ("gpu", "max"):
                temps.append(self._sensors.gpu_stats()["temperature"])
            self._value = max((t for t in temps if t), default=None)
        return self._value


# ------------------------------------------------------------ the worker
def _asleep() -> float:
    """Seconds this PC has spent suspended since boot."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)


class Lights:
    """The thread that keeps the fans lit. Create one while `[lights]` is enabled."""

    def __init__(self, cfg: dict, log=print, aura_factory=Aura, audio_factory=AudioCapture):
        self._cfg = cfg
        self._log = log
        self._new_aura, self._new_audio = aura_factory, audio_factory
        self._gaming = False
        self._audio: AudioCapture | None = None
        self._aura: Aura | None = None
        self._status: dict = {"device": None, "error": "", "color": None}
        self._wake = threading.Event()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="lights", daemon=True)

    def start(self) -> "Lights":
        self._thread.start()
        return self

    def update(self, cfg: dict) -> None:
        """Apply a changed config on the next frame, which is now."""
        self._cfg = cfg
        self._wake.set()

    def set_gaming(self, on: bool) -> None:
        self._gaming = on

    def status(self) -> dict:
        """For the state file: what the lights are doing."""
        a = self._audio
        c = self._cfg["lights"]
        return dict(self._status, mode=c["mode"],
                    music=bool(a and a.playing(time.monotonic(), c["music_silence"])),
                    music_error=a.error if a else "")

    def close(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(8)        # a hidraw write to a stuck device gives up after 5 s

    # -------------------------------------------------------- on the thread
    def _run(self) -> None:
        try:
            self._loop()
        except Exception as e:  # noqa: BLE001 -- the screen must outlive a bug in the lights
            self._log(f"lights: stopped by an error: {type(e).__name__}: {e}")
            self._status = {"device": None, "error": f"{type(e).__name__}: {e}", "color": None}
        finally:
            if self._audio:
                self._audio.close()
            if self._aura:
                self._aura.close()

    def _sync(self, c: dict, old: dict | None) -> None:
        """Open or replace whatever the changed settings affect."""
        hw = ("controller", "channel", "leds")
        if old is None or any(c[k] != old[k] for k in hw):
            if self._aura:
                self._aura.close()
            self._aura = self._new_aura(*(c[k] for k in hw))
        want = c["music"] and c["mode"] != "off"
        if self._audio and (not want or c["audio_source"] != self._audio.source):
            self._audio.close()
            self._audio = None
        if want and not self._audio:
            self._audio = self._new_audio(c["audio_source"], self._log, self._wake.set).start()

    def _loop(self) -> None:
        draw, temps = Renderer(), Temperatures()
        seen = shown = None
        sent_at = -math.inf
        asleep = _asleep()
        prev = time.monotonic()
        while not self._stopping:
            self._wake.clear()
            cfg = self._cfg
            c = cfg["lights"]
            if cfg is not seen:
                self._sync(c, seen and seen["lights"])
                seen, shown = cfg, None
            if (s := _asleep()) - asleep > 1:       # resumed: the controller lost its mode
                asleep = s
                self._aura.reset()
                shown = None

            now = time.monotonic()
            dt, prev = min(1.0, now - prev), now
            audio = self._audio
            playing = bool(audio and audio.playing(now, c["music_silence"]))
            onset, level = audio.bass.take() if audio else (0.0, 0.0)
            temp = temps.get(cfg, now) if c["mode"] == "thermal" else None
            rgb = draw.frame(cfg, dt, temp=temp, playing=playing, onset=onset, level=level)
            if rgb != shown or now - sent_at >= RESEND:
                shown = rgb if self._show(rgb) else None
                sent_at = now
            wait = draw.interval(cfg, playing=playing, gaming=self._gaming)
            if not self._aura.connected:
                wait = max(wait, IDLE_INTERVAL)     # nothing to animate until it is back
            self._wake.wait(max(0.0, now + wait - time.monotonic()))
        if color := self._cfg["lights"]["exit_color"]:
            self._show(parse_rgb(color))

    def _show(self, rgb: tuple[int, int, int]) -> bool:
        a, before = self._aura, self._status
        ok = a.show(rgb)
        self._status = {"device": a.info.hidraw if a.info else None, "error": a.error,
                        "color": "#{:02X}{:02X}{:02X}".format(*rgb) if ok else None}
        if ok and not before["device"]:
            self._log(f"lights: controlling {a.info.name or 'AURA controller'} "
                      f"({a.info.usb_id}) on {a.info.hidraw}")
        elif a.error and a.error != before["error"]:
            self._log(f"lights: {a.error}; retrying")
        return ok
