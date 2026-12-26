# SPDX-License-Identifier: GPL-3.0-or-later
"""The keep-alive service: config once, telemetry every second, forever.

The screen holds a host's configuration only while it keeps receiving
`POST all`; ~10 s of silence and it reverts to the stock standby clip
(PROTOCOL.md section 10). So this runs as a systemd user service.

It survives unplugs, host suspend and cooler reboots by reconnecting, and it
re-reads the config file whenever it changes, applying the cheapest command
that covers the change (brightness / temperature / preset / full config).

It stays out of the way of games: it runs at the lowest CPU priority, sleeps
between ticks instead of polling, and in game mode (gaming.py) it updates the
screen less often and pauses the rainbow animation.

The fan lights (lights.py) run on their own thread, whether or not the screen
is connected.
"""

from __future__ import annotations

import os
import select
import signal
import sys
import time
from pathlib import Path

from . import config as cfgmod
from . import proto
from . import runtime
from .dash import Dash, DashError
from .device import Device, DeviceError, DeviceGone, find_devices
from .gaming import GameDetector
from .lights import Lights
from .readouts import Readouts
from .sensors import Sensors

RECONNECT_DELAY = 3.0
SETTLE_AFTER_CONFIG = 1.6      # MainActivity rebuilds for ~1.6 s after `config`
# HomeUI only clears its standby screen ("hindStandby") on its reconnect path,
# which it takes only when data arrives after a few seconds of host silence.
# A `config` sent soon after a `disconn` (any service restart) is applied but
# leaves standby.mp4 running, and every loop of that clip wipes the widgets
# again (~17 s). Measured on fw 1.0.10: a 3 s gap is not enough, 6 s always is.
# So every session starts with this much silence, whatever state it finds.
RESET_SILENCE = 8.0
REPLY_WATCHDOG = 20.0          # no reply for this long -> reopen and resend config
RAINBOW_MAX_PER_SEC = 5        # + 1 telemetry frame stays under ~8 req/s
DASH_RETRY = 30.0              # seconds between attempts to (re)start the dashboard


LOCK_RETRY = 5.0               # seconds between checks while another service holds the lock
STOP_POLL = 1.0                # seconds between checks for `ryuoctl stop`'s request file


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)
    runtime.append_log(msg)


state_path = runtime.state_path     # kept for callers of the 0.2 API


class Daemon:
    def __init__(self, path: Path | None = None, verbose: bool = False):
        self.path = path or cfgmod.config_path()
        self.verbose = verbose
        self.running = True
        self.cfg = cfgmod.load(self.path)
        self._mtime = self._stat()
        self._build_sources()
        self.dev: Device | None = None
        self._last_title: str | None = None
        self._hue = 0.0
        self._blink = False
        self._state: dict = {}
        self.dash: Dash | None = None
        self._dash_fps = 0
        self._dash_retry_at = 0.0
        self.metrics = None             # metrics.Exporter while [metrics] is enabled
        self.lights: Lights | None = None       # while [lights] is enabled
        self.game = GameDetector()
        self.gaming = False
        # A signal handler writes to this pipe, so a sleeping service wakes at once.
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)

    # ------------------------------------------------------------ setup
    def _stat(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0

    def _build_sources(self) -> None:
        t = self.cfg["telemetry"]
        self.sensors = Sensors(gpu=t["gpu"], disk_path=t["disk_path"], cpu_name=t["cpu_name"],
                               gpu_name=t["gpu_name"], memory_speed=t["memory_speed"])
        self.readouts = Readouts(self.cfg["readout"])
        cfgmod.check_fits(self.cfg, self.sensors.cpu_name, self.sensors.gpu_name)

    def _signal(self, signum, _frame) -> None:
        if signum == signal.SIGHUP:
            self._mtime = -1            # force a reload on the next tick
        else:
            self.running = False
        if self._wake_w >= 0:
            try:
                os.write(self._wake_w, b"!")
            except OSError:
                pass                    # pipe full: a wake-up is already pending

    @staticmethod
    def _lower_priority() -> None:
        """Run as the lowest-priority CPU work, so games get every cycle they want.

        Nice 19 and SCHED_BATCH apply to this thread and everything it starts
        later (the metrics threads, adb). The service needs about a millisecond
        a second, so it keeps the screen fed even when a game loads every core.
        The systemd units ask for the same; this covers `ryuoctl run` by hand
        and unit files written by older versions.
        """
        try:
            os.setpriority(os.PRIO_PROCESS, 0, 19)
        except OSError:
            pass
        try:
            os.sched_setscheduler(0, os.SCHED_BATCH, os.sched_param(0))
        except (OSError, AttributeError):
            pass

    # ------------------------------------------------------------ state file
    def _write_state(self, **kw) -> None:
        self._state.update(kw, pid=os.getpid(), updated=time.time(),
                           flatpak=runtime.in_flatpak(),
                           lights=self.lights.status() if self.lights else None)
        runtime.write_state(self._state)

    # ------------------------------------------------------------ device
    def _connect(self) -> Device | None:
        devs = find_devices()
        if not devs:
            return None
        dev = Device(devs[0])
        log(f"connected: {dev.info.name} {dev.info.usb_id} on {dev.info.hidraw}")
        return dev

    def _push_config(self) -> None:
        payload = cfgmod.config_payload(self.cfg, self.sensors.cpu_name, self.sensors.gpu_name)
        self.dev.send(proto.POST, proto.RES_CONFIG, payload)
        self._last_title = self.cfg["screen"]["title_color"]
        # Keep the session alive during the settle time without touching the UI.
        time.sleep(SETTLE_AFTER_CONFIG)
        self.dev.drain()
        log("configuration applied")

    def _telemetry(self) -> dict:
        info = self.sensors.sample()
        info["fans"] = info["fans"] + self.readouts.values()
        return info

    def _title_color(self, info: dict) -> str | None:
        s = self.cfg["screen"]
        if s["color_mode"] == "thermal":
            src = s["thermal_source"]
            temp = {"cpu": info["cpu"]["temperature"],
                    "gpu": info["gpu"]["temperature"]}.get(src) or \
                max(info["cpu"]["temperature"], info["gpu"]["temperature"])
            self._blink = not self._blink
            return proto.thermal_hex(temp, self._blink)
        return None

    # ------------------------------------------------------------ dashboard
    def _dash_payload(self, info: dict) -> dict:
        s, d = self.cfg["screen"], self.cfg["dash"]
        extra = {
            "cpuName": self.sensors.cpu_name, "gpuName": self.sensors.gpu_name,
            "tz": s["time_zone"] or proto._local_tz(),
            "fahrenheit": s["unit"] == "Fahrenheit",
            "accent": d["accent"] or s["title_color"],
            "cores": self.sensors.cores(),
            "host": os.uname().nodename,
            "uptime": self.sensors.uptime(),
        }
        extra.update(self.sensors.gpu_extra())
        return dict(info, dash=extra)

    def _dash_tick(self, info: dict) -> None:
        want = self.cfg["dash"]["enabled"]
        fps = self.cfg["dash"]["fps"]
        if self.dash and (not want or fps != self._dash_fps or not self.dash.alive()):
            if want and not self.dash.alive():
                log("dashboard stopped on the cooler; restarting")
                self._dash_retry_at = time.monotonic() + 3
            self._stop_dash()
        if not want:
            return
        if not self.dash:
            if time.monotonic() < self._dash_retry_at:
                return
            dash = Dash(self.dev.info.serial or None, fps, log=log)
            try:
                dash.start()
            except DashError as e:
                log(f"dashboard unavailable: {e}; retrying in {DASH_RETRY:.0f} s")
                self._dash_retry_at = time.monotonic() + DASH_RETRY
                return
            self.dash, self._dash_fps = dash, fps
        try:
            self.dash.send(self._dash_payload(info))
        except DashError as e:
            log(f"dashboard: {e}")
            self._stop_dash()
            self._dash_retry_at = time.monotonic() + 3

    def _stop_dash(self) -> None:
        if self.dash:
            try:
                self.dash.stop()
            finally:
                self.dash = None
                log("dashboard stopped")

    def _preset(self, title: str) -> None:
        s = self.cfg["screen"]
        settings = proto.preset_payload(cfgmod.widget_items(self.cfg), title_color=title,
                                        content_color=s["content_color"])
        self.dev.send(proto.POST, proto.RES_PRESET, settings)
        self._last_title = title

    # ------------------------------------------------------------ metrics
    def _start_metrics(self) -> None:
        if not self.cfg["metrics"]["enabled"]:
            return
        from .metrics import Exporter
        host, port = cfgmod.parse_listen(self.cfg["metrics"]["listen"])
        try:
            self.metrics = Exporter(self.cfg, host, port)
        except OSError as e:
            log(f"metrics: can't listen on {self.cfg['metrics']['listen']}: {e}")
            return
        log(f"metrics: serving {self.metrics.url}")

    def _stop_metrics(self) -> None:
        if self.metrics:
            self.metrics.close()
            self.metrics = None
            log("metrics: stopped")

    # ------------------------------------------------------------ fan lights
    def _sync_lights(self) -> None:
        """Start, update or stop the fan lights to match the config."""
        if self.cfg["lights"]["enabled"]:
            if self.lights:
                self.lights.update(self.cfg)
            else:
                self.lights = Lights(self.cfg, log=log).start()
                self.lights.set_gaming(self.gaming)
        else:
            self._stop_lights()

    def _stop_lights(self) -> None:
        if self.lights:
            self.lights.close()
            self.lights = None
            log("lights: stopped")

    # ------------------------------------------------------------ reload
    def _maybe_reload(self) -> None:
        m = self._stat()
        if m == self._mtime:
            return
        self._mtime = m
        try:
            new = cfgmod.load(self.path)
        except (cfgmod.ConfigError, ValueError) as e:
            log(f"config not reloaded: {e}")
            return
        old, self.cfg = self.cfg, new
        sensors_changed = cfgmod.sensor_settings(old) != cfgmod.sensor_settings(new)
        if sensors_changed or old["readout"] != new["readout"]:
            try:
                self._build_sources()
            except cfgmod.ConfigError as e:
                log(f"config not reloaded: {e}")
                self.cfg = old
                return
        if sensors_changed or (old["metrics"], old["readout"]) != (new["metrics"], new["readout"]):
            self._stop_metrics()
            self._start_metrics()
        elif self.metrics and old["screen"] != new["screen"]:
            self._stop_metrics()           # it reports the screen settings too
            self._start_metrics()
        so, sn = old["screen"], new["screen"]
        changed = {k for k in sn if sn[k] != so[k]}
        if old != new:
            self._sync_lights()            # the screen's colours and [telemetry] matter to it too
        sections = [sec for sec in ("telemetry", "dash", "metrics", "lights", "readout") if old[sec] != new[sec]]
        log(f"config changed: {', '.join(sorted(changed) + sections) or 'nothing'}")
        if not self.dev:
            return
        cheap = {"brightness", "unit", "enabled", "widgets", "title_color", "content_color",
                 "color_mode", "thermal_source", "rainbow_speed"}
        if changed - cheap or (old["telemetry"]["cpu_name"], old["telemetry"]["gpu_name"]) != \
                (new["telemetry"]["cpu_name"], new["telemetry"]["gpu_name"]):
            self._push_config()
            return
        if "brightness" in changed:
            self.dev.send(proto.POST, proto.RES_BRIGHTNESS, {"value": sn["brightness"]})
        if "unit" in changed:
            self.dev.send(proto.POST, proto.RES_TEMPERATURE, {"value": sn["unit"]})
        if "enabled" in changed:
            self.dev.send(proto.POST, proto.RES_WATERBLOCK_SCREEN, {"enable": sn["enabled"]})
        if changed & {"widgets", "title_color", "content_color", "color_mode"}:
            self._preset(sn["title_color"])

    # ------------------------------------------------------------ main loop
    def _session(self) -> None:
        self._write_state(connected=True, device=self.dev.info.hidraw)
        log(f"resetting the screen session ({RESET_SILENCE:.0f} s of silence)")
        self._sleep(RESET_SILENCE)
        if not self.running:
            return
        self.dev.drain()
        started = time.monotonic()
        self._push_config()
        next_tick = time.monotonic()
        while self.running:
            info = self._telemetry()
            self._update_game_mode(info)
            self.dev.send(proto.POST, proto.RES_ALL, info)
            if (title := self._title_color(info)) and title != self._last_title:
                self._preset(title)
            self.dev.drain()
            self._dash_tick(info)
            self._write_state(connected=True, device=self.dev.info.hidraw,
                              telemetry=info, replies=self.dev.replies,
                              dash=bool(self.dash and self.dash.alive()), game=self.gaming)
            if time.monotonic() - (self.dev.last_reply or started) > REPLY_WATCHDOG:
                # SerialService can crash and restart on the cooler; reopen and resend config
                raise DeviceGone("device stopped replying")
            self._maybe_reload()
            interval = self._interval()
            next_tick += interval
            self._idle_until(next_tick)
            if time.monotonic() - next_tick > interval * 3:   # suspended / stalled
                next_tick = time.monotonic()

    def _interval(self) -> float:
        t = self.cfg["telemetry"]
        if self.gaming:
            return max(t["interval"], t["game_interval"])
        return t["interval"]

    def _update_game_mode(self, info: dict) -> None:
        if not self.cfg["telemetry"]["game_mode"]:
            self.game.reset()
            on = False
        else:
            on = self.game.update(float(info["gpu"].get("load") or 0))
        if on != self.gaming:
            self.gaming = on
            if self.lights:
                self.lights.set_gaming(on)
            log(f"game mode on (GPU busy): updating every {self._interval():g} s" if on
                else "game mode off")

    def _nap(self, secs: float) -> None:
        """Sleep up to `secs`; a signal (stop, reload) cuts it short."""
        if secs <= 0:
            return
        try:
            ready, _, _ = select.select([self._wake_r], [], [], secs)
        except InterruptedError:
            return
        if ready:
            try:
                while os.read(self._wake_r, 64):
                    pass
            except (BlockingIOError, OSError):
                pass

    def _idle_until(self, deadline: float) -> None:
        s = self.cfg["screen"]
        while self.running:
            left = deadline - time.monotonic()
            if left <= 0:
                return
            if s["color_mode"] == "rainbow" and not self.gaming:
                step = 1 / RAINBOW_MAX_PER_SEC
                self._nap(min(step, left))
                self._hue = (self._hue + float(s["rainbow_speed"]) * step) % 1.0
                if deadline - time.monotonic() > 0.15:
                    self._preset(proto.hsv_hex(self._hue))
                    self.dev.drain()
            else:
                self._nap(min(STOP_POLL, left))
            self._check_stop()

    def _check_stop(self) -> None:
        """`ryuoctl stop` (the Flatpak unit's ExecStop) asks via a file; see runtime.py."""
        if self.running and runtime.stop_requested():
            log("stop requested")
            self.running = False

    def _take_lock(self, lock: runtime.ServiceLock) -> bool:
        """Become the one service that drives the screen; wait while another one does."""
        if lock.acquire():
            return True
        log(f"another ryuoctl service is already driving the screen ({runtime.lock_path()}); "
            f"waiting for it to stop")
        while self.running:
            self._sleep(LOCK_RETRY, honour_stop=False)
            if self.running and lock.acquire():
                log("the other service stopped; taking over")
                return True
        return False

    def run(self) -> int:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, self._signal)
        self._lower_priority()
        lock = runtime.ServiceLock()
        if not self._take_lock(lock):
            return 0
        runtime.clear_stop_request()                # a stale one from an earlier run
        try:
            self._start_metrics()
            self._sync_lights()
            return self._run_locked()
        finally:
            self._stop_lights()
            self._stop_metrics()
            runtime.clear_state()
            lock.release()
            w, self._wake_w = self._wake_w, -1      # the handlers stay installed
            os.close(w)
            os.close(self._wake_r)

    def _run_locked(self) -> int:
        where = " (Flatpak)" if runtime.in_flatpak() else ""
        log(f"ryuoctl daemon{where}: config {self.path}; CPU {self.sensors.cpu_name!r}; "
            f"GPU {self.sensors.gpu_name!r}")
        waiting_logged = False
        while self.running:
            # before connecting, so that every retry picks up changes: the fan
            # lights must obey the config however the screen is failing
            self._maybe_reload()
            try:
                self.dev = self._connect()
                if not self.dev:
                    if not waiting_logged:
                        log("waiting for the Ryuo IV screen (USB product id 1c76)...")
                        waiting_logged = True
                    self._write_state(connected=False)
                    self._sleep(RECONNECT_DELAY)
                    continue
                waiting_logged = False
                self._session()
            except DeviceGone as e:
                log(f"lost the device: {e}; reconnecting")
                self._write_state(connected=False)
                self._sleep(RECONNECT_DELAY)
            except DeviceError as e:
                log(f"device error: {e}; retrying")
                self._write_state(connected=False)
                self._sleep(RECONNECT_DELAY)
            finally:
                self._stop_dash()
                if self.dev and not self.running:
                    try:
                        self.dev.send(proto.POST, proto.RES_DISCONN)
                        log("sent disconn; screen returns to standby")
                    except DeviceError:
                        pass
                if self.dev:
                    self.dev.close()
                    self.dev = None
        return 0

    def _sleep(self, secs: float, honour_stop: bool = True) -> None:
        end = time.monotonic() + secs
        while self.running and (left := end - time.monotonic()) > 0:
            self._nap(min(STOP_POLL, left))
            if honour_stop:
                self._check_stop()
