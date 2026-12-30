# SPDX-License-Identifier: GPL-3.0-or-later
"""The live dashboard: a renderer running on the cooler, fed from the PC.

The stock screen only has six fixed text widgets, and it caches background
images by file name, so a background can't be refreshed. The dashboard goes
around that: ryuoctl pushes a small renderer (assets/ryuoctl-dash.jar, built
from android/RyuoDash.java) to the cooler over adb and runs it with
app_process. Nothing is installed; it lives as long as the adb shell that
started it, and a cooler reboot removes it. It draws its own layer above the
ASUS UI and shows it only while telemetry keeps arriving, so if ryuoctl stops
the panel falls back to the ASUS screen.

The PC sends one JSON object per line over an adb-forwarded local socket:
the same telemetry the ASUS session gets, plus a "dash" object with names,
time zone, accent colour, per-thread load and VRAM.

README.md, "Safety", lists every adb command run here. Add a new one there too.
"""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from importlib import resources

from .media import MediaError, _adb

DEVICE_JAR = "/data/local/tmp/ryuoctl-dash.jar"
SOCKET = "ryuoctl-dash"
MAIN_CLASS = "RyuoDash"
# `pkill -f "app_process / RyuoDash"` run through `adb shell` also matches the
# shell running it; the bracket keeps the pattern from matching itself.
KILL = "pkill -f 'app_process / RyuoDas[h]' ; true"


class DashError(Exception):
    pass


def jar_bytes() -> bytes:
    return resources.files("ryuoctl").joinpath("assets/ryuoctl-dash.jar").read_bytes()


class Dash:
    def __init__(self, serial: str | None, fps: int = 20, log=print):
        self.serial = serial
        self.fps = fps
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self.port: int | None = None
        self._ready = threading.Event()

    # ------------------------------------------------------------ lifecycle
    def _adb(self, *args: str, timeout: float = 15, input: bytes | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(_adb(self.serial) + list(args), capture_output=True,
                                  timeout=timeout, input=input)
        except (MediaError, subprocess.TimeoutExpired, OSError) as e:
            raise DashError(str(e)) from e

    def start(self) -> None:
        state = self._adb("get-state").stdout.decode().strip()
        if state != "device":
            raise DashError(f"the cooler is not reachable over adb (state: {state or 'unknown'})")
        # Stream the jar in through the shell so no temp file is needed on the PC.
        r = self._adb("shell", f"cat > {DEVICE_JAR}", input=jar_bytes())
        if r.returncode:
            raise DashError(f"could not copy the renderer: {r.stderr.decode().strip()}")
        self._adb("shell", KILL)
        self.proc = subprocess.Popen(
            _adb(self.serial) + ["shell", f"CLASSPATH={DEVICE_JAR} exec app_process / "
                                          f"{MAIN_CLASS} {SOCKET} {int(self.fps)}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        threading.Thread(target=self._pump_log, daemon=True).start()
        if not self._ready.wait(10):
            self.stop()
            raise DashError("the renderer did not start on the cooler")
        r = self._adb("forward", "tcp:0", f"localabstract:{SOCKET}")
        try:
            self.port = int(r.stdout.decode().strip())
        except ValueError as e:
            self.stop()
            raise DashError(f"adb forward failed: {r.stderr.decode().strip()}") from e
        for _ in range(20):
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=3)
                break
            except OSError:
                time.sleep(0.25)
        else:
            self.stop()
            raise DashError("could not connect to the renderer")
        self.log(f"dashboard started on the cooler ({self.fps} fps)")

    def _pump_log(self) -> None:
        proc = self.proc
        for line in proc.stdout:
            line = line.rstrip()
            if "listening on" in line:
                self._ready.set()
            if line:
                self.log(f"dash: {line.removeprefix('ryuoctl-dash: ')}")

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None and self.sock)

    def send(self, payload: dict) -> None:
        if not self.alive():
            raise DashError("renderer not running")
        try:
            self.sock.sendall((json.dumps(payload, separators=(",", ":")) + "\n").encode())
        except OSError as e:
            raise DashError(f"renderer connection lost: {e}") from e

    def stop(self) -> None:
        if self.sock:
            try:
                self.sock.sendall(b'{"cmd":"quit"}\n')
            except OSError:
                pass
            self.sock.close()
            self.sock = None
        if self.port:
            try:
                self._adb("forward", "--remove", f"tcp:{self.port}", timeout=5)
            except DashError:
                pass
            self.port = None
        if self.proc:
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
            self.proc = None
            try:
                self._adb("shell", KILL, timeout=5)
            except DashError:
                pass
