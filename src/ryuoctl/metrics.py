# SPDX-License-Identifier: GPL-3.0-or-later
"""Prometheus metrics for this PC and the cooler screen.

With `[metrics] enabled = true` the background service serves
http://127.0.0.1:9787/metrics (`listen` changes the address). Anything that
reads the Prometheus text format can use it: Prometheus, Grafana Alloy,
VictoriaMetrics, Netdata, Telegraf. monitoring/ in the repository has a
ready-to-run Prometheus + Grafana stack with a dashboard.

The exporter samples at scrape time with its own Sensors instance, so its
rates cover exactly the time between two scrapes and it never touches the
screen loop's state. Byte and busy-time figures are counters (`_total`): use
rate() in PromQL. Units are SI base units (bytes, hertz, seconds, ratios
0-1), as Prometheus recommends.
"""

from __future__ import annotations

import http.server
import os
import threading
import time
from dataclasses import dataclass, field

from . import __version__, runtime
from .readouts import Readouts
from .sensors import Sensors

MB = 1024 * 1024
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@dataclass
class Family:
    name: str
    kind: str                       # gauge | counter
    help: str
    samples: list[tuple[dict, float]] = field(default_factory=list)

    def add(self, value, **labels) -> "Family":
        if value is not None:
            self.samples.append((labels, float(value)))
        return self


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _num(v: float) -> str:
    return str(int(v)) if v == int(v) and abs(v) < 1e15 else repr(v)


def render(families: list[Family]) -> str:
    """The Prometheus text exposition format (version 0.0.4)."""
    out = []
    for f in families:
        if not f.samples:
            continue
        out.append(f"# HELP {f.name} {f.help}")
        out.append(f"# TYPE {f.name} {f.kind}")
        for labels, value in f.samples:
            lab = ",".join(f'{k}="{_esc(v)}"' for k, v in labels.items())
            out.append(f"{f.name}{{{lab}}} {_num(value)}" if lab else f"{f.name} {_num(value)}")
    return "\n".join(out) + "\n"


class Collector:
    def __init__(self, cfg: dict):
        t = cfg["telemetry"]
        self.cfg = cfg
        self.sensors = Sensors(gpu=t["gpu"], disk_path=t["disk_path"], cpu_name=t["cpu_name"],
                               gpu_name=t["gpu_name"], memory_speed=t["memory_speed"])
        self.readouts = Readouts(cfg["readout"])
        self.lock = threading.Lock()
        self.sensors.cpu()              # prime the deltas so the first scrape has rates
        self.sensors.cores()

    def collect(self) -> list[Family]:
        with self.lock:
            return self._collect()

    def _collect(self) -> list[Family]:
        s, F = self.sensors, Family
        started = time.monotonic()
        cpu, cores, gpu, gx = s.cpu(), s.cores(), s.gpu_stats(), s.gpu_extra()
        mem, mm, ctr = s.memory_detail(), s.memory(), s.counters()
        board, fans, reads = s.motherboard(), s.fans(), self.readouts.values()
        d = s.describe()
        fam: list[Family] = []

        fam.append(F("ryuoctl_info", "gauge", "ryuoctl version and what it detected").add(
            1, version=__version__, cpu=s.cpu_name, gpu=s.gpu_name, host=os.uname().nodename,
            flatpak=str(runtime.in_flatpak()).lower()))
        fam.append(F("ryuoctl_host_uptime_seconds", "gauge", "Seconds since the PC booted")
                   .add(s.uptime()))
        la = F("ryuoctl_load_average", "gauge", "System load average")
        for period, v in zip(("1m", "5m", "15m"), os.getloadavg()):
            la.add(v, period=period)
        fam.append(la)

        # ---------------------------------------------------- CPU
        fam.append(F("ryuoctl_cpu_usage_ratio", "gauge", "CPU busy time since the last scrape, 0-1")
                   .add(cpu["usage"] / 100))
        th = F("ryuoctl_cpu_thread_usage_ratio", "gauge",
               "Busy time of each CPU thread, 0-1 (thread is zero-padded so it sorts)")
        width = len(str(max(0, len(cores) - 1)))
        for i, v in enumerate(cores):
            th.add(v / 100, thread=f"{i:0{width}d}")
        fam.append(th)
        ct = F("ryuoctl_cpu_temperature_celsius", "gauge",
               "CPU temperature: hottest core die (core) and package/control (package)")
        if cpu["temperature"]:
            ct.add(cpu["temperature"], sensor="core")
        if cpu["temperaturePackage"]:
            ct.add(cpu["temperaturePackage"], sensor="package")
        fam.append(ct)
        fam.append(F("ryuoctl_cpu_frequency_hertz", "gauge", "Average CPU clock across threads")
                   .add(cpu["speedAverage"] * 1e6))
        if cpu["power"]:
            fam.append(F("ryuoctl_cpu_power_watts", "gauge", "CPU package power").add(cpu["power"]))
        if cpu["voltage"]:
            fam.append(F("ryuoctl_cpu_voltage_volts", "gauge", "CPU core voltage").add(cpu["voltage"]))

        # ---------------------------------------------------- GPU
        if s.gpu:
            g = {"gpu": s.gpu_name}
            fam += [
                F("ryuoctl_gpu_usage_ratio", "gauge", "GPU busy, 0-1").add(gpu["load"] / 100, **g),
                F("ryuoctl_gpu_temperature_celsius", "gauge", "GPU temperature (junction if known)")
                .add(gpu["temperature"] or None, **g),
                F("ryuoctl_gpu_frequency_hertz", "gauge", "GPU core clock")
                .add(gpu["speed"] * 1e6 if gpu["speed"] else None, **g),
                F("ryuoctl_gpu_power_watts", "gauge", "GPU board power").add(gpu["power"], **g),
                F("ryuoctl_gpu_power_limit_watts", "gauge", "GPU board power limit")
                .add(gx.get("gpuPowerCap"), **g),
                F("ryuoctl_gpu_fan_rpm", "gauge", "GPU fan speed (0 when it is stopped)")
                .add(gpu["fan"], **g),
                F("ryuoctl_gpu_voltage_volts", "gauge", "GPU core voltage")
                .add(gpu["voltage"] or None, **g),
                F("ryuoctl_gpu_memory_used_bytes", "gauge", "VRAM in use")
                .add(gx["vramUsed"] * MB if "vramUsed" in gx else None, **g),
                F("ryuoctl_gpu_memory_total_bytes", "gauge", "VRAM size")
                .add(gx["vramTotal"] * MB if "vramTotal" in gx else None, **g),
            ]

        # ---------------------------------------------------- memory
        fam += [
            F("ryuoctl_memory_total_bytes", "gauge", "RAM size").add(mem["total"] * MB),
            F("ryuoctl_memory_used_bytes", "gauge", "RAM in use (total minus available)")
            .add(mem["used"] * MB),
            F("ryuoctl_memory_available_bytes", "gauge", "RAM available to new programs")
            .add(mem["available"] * MB),
            F("ryuoctl_memory_cached_bytes", "gauge", "Page cache the kernel can drop")
            .add(mem["cached"] * MB),
            F("ryuoctl_swap_total_bytes", "gauge", "Swap size").add(mem["swap_total"] * MB),
            F("ryuoctl_swap_used_bytes", "gauge", "Swap in use").add(mem["swap_used"] * MB),
        ]
        if mm["temperature"]:
            fam.append(F("ryuoctl_memory_temperature_celsius", "gauge",
                         "Hottest DIMM (spd5118/jc42)").add(mm["temperature"]))

        # ---------------------------------------------------- disk and network
        dev = {"device": d["disk"] or "unknown"}
        try:
            st = os.statvfs(s.disk_path)
            fam += [
                F("ryuoctl_disk_size_bytes", "gauge", "Size of the filesystem ryuoctl reports")
                .add(st.f_blocks * st.f_frsize, **dev),
                F("ryuoctl_disk_used_bytes", "gauge", "Used space on that filesystem")
                .add((st.f_blocks - st.f_bavail) * st.f_frsize, **dev),
            ]
        except OSError:
            pass
        disk = s.disk()
        if disk["temperature"]:
            fam.append(F("ryuoctl_disk_temperature_celsius", "gauge", "Disk temperature")
                       .add(disk["temperature"], **dev))
        if "disk_read_bytes" in ctr:
            fam += [
                F("ryuoctl_disk_read_bytes_total", "counter", "Bytes read from the disk")
                .add(ctr["disk_read_bytes"], **dev),
                F("ryuoctl_disk_written_bytes_total", "counter", "Bytes written to the disk")
                .add(ctr["disk_write_bytes"], **dev),
                F("ryuoctl_disk_io_time_seconds_total", "counter", "Time the disk was busy")
                .add(ctr["disk_io_seconds"], **dev),
            ]
        fam += [
            F("ryuoctl_network_receive_bytes_total", "counter", "Bytes received, all real interfaces")
            .add(ctr["net_rx_bytes"]),
            F("ryuoctl_network_transmit_bytes_total", "counter", "Bytes sent, all real interfaces")
            .add(ctr["net_tx_bytes"]),
        ]

        # ---------------------------------------------------- board, fans, readouts
        bt = F("ryuoctl_board_temperature_celsius", "gauge", "Motherboard and chipset temperature")
        if board["temperature"]:
            bt.add(board["temperature"], sensor="board")
        if board["chipsetTemperature"]:
            bt.add(board["chipsetTemperature"], sensor="chipset")
        fam.append(bt)
        fr = F("ryuoctl_fan_rpm", "gauge", "Motherboard fan speeds")
        for f in fans:
            fr.add(f["value"], fan=f["name"])
        fam.append(fr)
        rd = F("ryuoctl_readout_value", "gauge", "Custom [[readout]] values, scaled")
        for r in reads:
            rd.add(r["value"], label=r["name"])
        fam.append(rd)

        # ---------------------------------------------------- the cooler screen
        state = runtime.read_state()
        sc = self.cfg["screen"]
        fam += [
            F("ryuoctl_service_up", "gauge", "1 while a ryuoctl service drives the screen")
            .add(1 if state is not None else 0),
            F("ryuoctl_screen_connected", "gauge", "1 while the service is connected to the screen")
            .add(1 if state and state.get("connected") else 0),
            F("ryuoctl_screen_dashboard_running", "gauge", "1 while the live dashboard runs on the cooler")
            .add(1 if state and state.get("dash") else 0),
            F("ryuoctl_fan_lights_connected", "gauge",
              "1 while the service controls the fan lights (absent when they are not enabled)")
            .add((1 if state["lights"].get("device") else 0)
                 if state and state.get("lights") else None),
            F("ryuoctl_game_mode", "gauge",
              "1 while the service eases off because the GPU is busy (a game, usually)")
            .add(1 if state and state.get("game") else 0),
            F("ryuoctl_screen_replies_total", "counter",
              "Replies the screen has sent this session (resets when the service reconnects)")
            .add(state.get("replies") if state else None),
            F("ryuoctl_screen_enabled", "gauge", "Screen on (1) or off (0) in the config")
            .add(1 if sc["enabled"] else 0),
            F("ryuoctl_screen_brightness", "gauge", "Configured brightness, 0-102").add(sc["brightness"]),
            F("ryuoctl_scrape_duration_seconds", "gauge", "Time this scrape took to read the sensors")
            .add(round(time.monotonic() - started, 4)),
        ]
        return fam


class Exporter:
    """A small HTTP server for /metrics, on its own threads."""

    def __init__(self, cfg: dict, host: str, port: int):
        collector = Collector(cfg)

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = f"ryuoctl/{__version__}"

            def do_GET(self):
                if self.path.split("?")[0] == "/metrics":
                    body, ctype, code = render(collector.collect()).encode(), CONTENT_TYPE, 200
                elif self.path == "/":
                    body = (b"<html><body><h1>ryuoctl</h1>"
                            b'<p><a href="/metrics">/metrics</a></p></body></html>')
                    ctype, code = "text/html; charset=utf-8", 200
                else:
                    body, ctype, code = b"not found\n", "text/plain", 404
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                # one line per scrape would flood the service log; errors still
                # surface through send_error()/exceptions
                return

        self.server = http.server.ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        # serve_forever wakes every poll_interval to check for shutdown(); a
        # request still wakes it at once. 2 s keeps an idle exporter quiet and
        # close() quick enough.
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 2.0},
                                       name="metrics", daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        host = f"[{host}]" if ":" in host else host
        return f"http://{host}:{port}/metrics"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
