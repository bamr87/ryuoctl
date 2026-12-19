# SPDX-License-Identifier: GPL-3.0-or-later
"""Monitor page: live CPU, GPU, memory, network and disk graphs on the desktop.

The page samples the sensors itself on a worker thread (0.5 s by default), so
it works whether or not the background service runs and is not limited to the
screen's once-a-second telemetry. It reads the same sysfs/procfs sources as the
service (sensors.py). It shows no process list: inside the Flatpak the app has
its own PID namespace and can't see the host's processes.
"""

from __future__ import annotations

import os
import sys
import threading
import time

from gi.repository import Adw, GLib, Gtk, Pango

from ..sensors import Sensors
from .charts import DOWN, TEMP, UP, CoreBars, Graph, Meter, Series
from .common import fmt_temp

INTERVALS = [0.25, 0.5, 1.0, 2.0]
WINDOW_SECONDS = 120

CSS = b"""
.monitor-card { padding: 12px 14px 14px 14px; }
.monitor-big { font-size: 1.6em; font-weight: 700; }
.monitor-flow > flowboxchild { padding: 0; }
"""


def _hex(c) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(round(x * 255) for x in c))


def _rate(kb: float) -> str:
    if kb < 1000:
        return f"{kb:.0f} KB/s"
    if kb < 1000 * 1024:
        return f"{kb / 1024:.1f} MB/s"
    return f"{kb / 1024 ** 2:.2f} GB/s"


def _gb(mb: float) -> str:
    return f"{mb / 1024:.1f} GB"


def _uptime(secs: int) -> str:
    d, r = divmod(int(secs), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return f"{d}d {h}h" if d else f"{h}h {m:02d}m"


LIVE = "Live from this PC's sensors"
GAME_PAUSE = "Paused while a game runs. Click this window to resume"


class Sampler:
    """Reads the sensors on a worker thread and hands each sample to the main loop.

    It stops completely, with no timer left running, while the user pauses it
    or the window holds it (hidden, another tab, a game running).
    """

    def __init__(self, cfg: dict, on_sample, interval: float = 0.5):
        t = cfg["telemetry"]
        self.sensors = Sensors(gpu=t["gpu"], disk_path=t["disk_path"], cpu_name=t["cpu_name"],
                               gpu_name=t["gpu_name"], memory_speed=t["memory_speed"])
        self.on_sample = on_sample
        self.interval = interval
        self.paused = False             # the Pause button
        self.held: str | None = None    # why the window holds it ("hidden", "game")
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._error_logged = False
        threading.Thread(target=self._loop, name="monitor-sampler", daemon=True).start()

    def collect(self) -> dict:
        s = self.sensors
        return {"cpu": s.cpu(), "cores": s.cores(), "gpu": s.gpu_stats(),
                "gpu_extra": s.gpu_extra(), "mem": s.memory_detail(), "net": s.network(),
                "disk": s.disk(), "load": os.getloadavg(), "uptime": s.uptime()}

    def _loop(self) -> None:
        due = time.monotonic()
        while not self._stop.is_set():
            if self.paused or self.held:
                self._wake.wait()           # until resumed, released or stopped
                self._wake.clear()
                due = time.monotonic()
                continue
            try:
                data = self.collect()
            except Exception as e:  # noqa: BLE001 -- keep sampling; say why once
                if not self._error_logged:
                    print(f"ryuoctl monitor: sampling failed: {e}", file=sys.stderr)
                    self._error_logged = True
            else:
                GLib.idle_add(self._deliver, data)
            due += self.interval
            delay = due - time.monotonic()
            if delay < 0:
                due, delay = time.monotonic(), 0
            if self._wake.wait(delay):
                self._wake.clear()
                due = time.monotonic()

    def _deliver(self, data) -> bool:
        if not self._stop.is_set():
            self.on_sample(data)
        return False

    def set_interval(self, secs: float) -> None:
        self.interval = secs
        self._wake.set()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self._wake.set()

    def hold(self, reason: str | None) -> None:
        if reason != self.held:
            self.held = reason
            self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()


class Card(Gtk.Box):
    """A titled card: title, subtitle and a big value on one line, details below."""

    def __init__(self, title: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("card")
        self.add_css_class("monitor-card")
        head = Gtk.Box(spacing=8)
        t = Gtk.Label(label=title, xalign=0)
        t.add_css_class("heading")
        self.sub = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.sub.add_css_class("dim-label")
        self.big = Gtk.Label(xalign=1)
        self.big.add_css_class("monitor-big")
        self.big.add_css_class("numeric")
        for w in (t, self.sub, self.big):
            head.append(w)
        self.append(head)
        self.stats = Gtk.Label(xalign=0, wrap=True, use_markup=True)
        self.stats.add_css_class("numeric")
        self.stats.add_css_class("caption")
        self.append(self.stats)

    def meter_row(self, name: str, color=None) -> tuple[Meter, Gtk.Label, Gtk.Box]:
        row = Gtk.Box(spacing=10)
        n = Gtk.Label(label=name, xalign=0, width_chars=7)
        n.add_css_class("caption")
        m = Meter(color=color)
        v = Gtk.Label(xalign=1, width_chars=16)
        v.add_css_class("caption")
        v.add_css_class("numeric")
        for w in (n, m, v):
            row.append(w)
        self.append(row)
        return m, v, row


def _legend(*items) -> str:
    return "   ".join(f'<span foreground="{_hex(c)}">{mark}</span> {name}'
                       for mark, c, name in items)


class MonitorPage(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = window
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS, len(CSS))
        Gtk.StyleContext.add_provider_for_display(
            window.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=12, margin_bottom=18, margin_start=12, margin_end=12)

        # ---------------------------------------------------- toolbar
        bar = Gtk.Box(spacing=8)
        self.note = note = Gtk.Label(label=LIVE, xalign=0, hexpand=True, wrap=True)
        note.add_css_class("dim-label")
        bar.append(note)
        bar.append(Gtk.Label(label="Every"))
        self.every = Gtk.DropDown.new_from_strings([f"{s:g} s" for s in INTERVALS])
        self.every.set_selected(INTERVALS.index(0.5))
        self.every.connect("notify::selected", self._interval_changed)
        bar.append(self.every)
        self.pause = Gtk.ToggleButton(icon_name="media-playback-pause-symbolic",
                                      tooltip_text="Pause")
        self.pause.connect("toggled", self._pause_toggled)
        bar.append(self.pause)
        content.append(bar)

        # ---------------------------------------------------- CPU
        self.cpu = Card("CPU")
        self.cpu_graph = Graph(height=150)
        self.cpu_use = self.cpu_graph.add(Series("heat"))
        self.cpu_temp = self.cpu_graph.add(Series("line", TEMP, scale=100.0))
        self.cpu.append(self.cpu_graph)
        self.cores = CoreBars()
        self.cpu.append(self.cores)
        content.append(self.cpu)

        # ---------------------------------------------------- GPU
        self.gpu = Card("GPU")
        self.gpu_graph = Graph(height=130)
        self.gpu_use = self.gpu_graph.add(Series("heat"))
        self.gpu_temp = self.gpu_graph.add(Series("line", TEMP, scale=100.0))
        self.gpu.append(self.gpu_graph)
        self.vram, self.vram_v, self.vram_row = self.gpu.meter_row("VRAM")
        self.gpow, self.gpow_v, self.gpow_row = self.gpu.meter_row("Power")
        content.append(self.gpu)

        # ---------------------------------------------------- memory, network, disk
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=1, max_children_per_line=3,
                           column_spacing=12, row_spacing=12)
        flow.add_css_class("monitor-flow")
        self.mem = Card("Memory")
        self.mem_graph = Graph(height=90)
        self.mem_use = self.mem_graph.add(Series("heat"))
        self.mem.append(self.mem_graph)
        self.mem_used, self.mem_used_v, _ = self.mem.meter_row("Used")
        self.mem_cache, self.mem_cache_v, _ = self.mem.meter_row("Cached", color=DOWN)
        self.swap, self.swap_v, self.swap_row = self.mem.meter_row("Swap")

        self.net = Card("Network")
        self.net_graph = Graph(height=120, mirrored=True, floor=16)
        self.net_up = self.net_graph.add(Series("area", UP, scale=None))
        self.net_down = self.net_graph.add(Series("area", DOWN, scale=None, below=True))
        self.net.append(self.net_graph)

        self.disk = Card("Disk")
        self.disk_graph = Graph(height=120, mirrored=True, floor=64)
        self.disk_read = self.disk_graph.add(Series("area", DOWN, scale=None))
        self.disk_write = self.disk_graph.add(Series("area", UP, scale=None, below=True))
        self.disk.append(self.disk_graph)
        self.disk_used, self.disk_used_v, _ = self.disk.meter_row("Used")

        for c in (self.mem, self.net, self.disk):
            c.set_size_request(300, -1)
            child = Gtk.FlowBoxChild(child=c, focusable=False)
            flow.append(child)
        content.append(flow)

        clamp = Adw.Clamp(maximum_size=1400, tightening_threshold=1100, child=content)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
                                      child=clamp)
        self.append(scroller)

        self.graphs = [self.cpu_graph, self.gpu_graph, self.mem_graph, self.net_graph,
                       self.disk_graph]
        self.sampler = Sampler(window.store.cfg, self._on_sample)
        self._set_window(self.sampler.interval)
        self._static_labels()

    # ------------------------------------------------------------ controls
    def _set_window(self, interval: float) -> None:
        for g in self.graphs:
            g.window = max(10, round(WINDOW_SECONDS / interval))

    def _interval_changed(self, dd, _p) -> None:
        secs = INTERVALS[dd.get_selected()]
        for g in self.graphs:
            g.clear()
        self._set_window(secs)
        self.sampler.set_interval(secs)

    def _pause_toggled(self, btn) -> None:
        self.sampler.set_paused(btn.get_active())
        btn.set_icon_name("media-playback-start-symbolic" if btn.get_active()
                          else "media-playback-pause-symbolic")
        btn.set_tooltip_text("Resume" if btn.get_active() else "Pause")

    def stop(self) -> None:
        self.sampler.stop()

    def hold(self, reason: str | None) -> None:
        """The window's say: sample only while someone can see the page."""
        self.sampler.hold(reason)
        self.note.set_label(GAME_PAUSE if reason == "game" else LIVE)

    def _static_labels(self) -> None:
        d = self.sampler.sensors.describe()
        self.cpu.sub.set_label(d["cpu"] or "")
        self.gpu.sub.set_label(d["gpu"] or "")
        self.gpu.set_visible(bool(d["gpu"]))
        self.disk.sub.set_label(d["disk"] or "")

    # ------------------------------------------------------------ samples
    def _on_sample(self, d: dict) -> None:
        f = self.win.store.cfg["screen"]["unit"] == "Fahrenheit"

        c = d["cpu"]
        self.cpu_use.push(c["usage"])
        self.cpu_temp.push(c["temperature"])
        self.cpu.big.set_label(f"{c['usage']} %")
        la = " ".join(f"{x:.2f}" for x in d["load"])
        bits = [fmt_temp(c["temperature"], f)
                + (f" (package {fmt_temp(c['temperaturePackage'], f)})"
                   if c["temperaturePackage"] and c["temperaturePackage"] != c["temperature"]
                   else ""),
                f"{c['speedAverage'] / 1000:.2f} GHz"]
        if c["power"]:
            bits.append(f"{c['power']} W")
        bits += [f"load {la}", f"up {_uptime(d['uptime'])}"]
        self.cpu.stats.set_markup(" · ".join(bits) + "     "
                                  + _legend(("■", (0.80, 0.75, 0.42), "usage"),
                                            ("━", TEMP, "temperature")))
        self.cores.set_values(d["cores"])

        g, gx = d["gpu"], d["gpu_extra"]
        if self.gpu.get_visible():
            self.gpu_use.push(g["load"])
            self.gpu_temp.push(g["temperature"])
            self.gpu.big.set_label(f"{g['load']} %")
            bits = [fmt_temp(g["temperature"], f), f"{g['speed']} MHz"]
            if g["fan"]:
                bits.append(f"fan {g['fan']} RPM")
            if g["voltage"]:
                bits.append(f"{g['voltage']:.3f} V")
            self.gpu.stats.set_markup(" · ".join(bits) + "     "
                                      + _legend(("■", (0.80, 0.75, 0.42), "usage"),
                                                ("━", TEMP, "temperature")))
            if gx.get("vramTotal"):
                self.vram.set_fraction(gx["vramUsed"] / gx["vramTotal"])
                self.vram_v.set_label(f"{_gb(gx['vramUsed'])} / {_gb(gx['vramTotal'])}")
            self.vram_row.set_visible(bool(gx.get("vramTotal")))
            cap = gx.get("gpuPowerCap") or 0
            self.gpow.set_fraction(g["power"] / cap if cap else 0)
            self.gpow_v.set_label(f"{g['power']} / {cap} W" if cap else f"{g['power']} W")
            self.gpow_row.set_visible(bool(g["power"] or cap))

        m = d["mem"]
        if m["total"]:
            frac = m["used"] / m["total"]
            self.mem_use.push(frac * 100)
            self.mem.big.set_label(f"{frac * 100:.0f} %")
            self.mem.sub.set_label(f"{_gb(m['total'])} total")
            self.mem_used.set_fraction(frac)
            self.mem_used_v.set_label(f"{_gb(m['used'])} / {_gb(m['total'])}")
            self.mem_cache.set_fraction(m["cached"] / m["total"])
            self.mem_cache_v.set_label(_gb(m["cached"]))
            self.mem.stats.set_label(f"{_gb(m['available'])} available")
        if m["swap_total"]:
            self.swap.set_fraction(m["swap_used"] / m["swap_total"])
            self.swap_v.set_label(f"{_gb(m['swap_used'])} / {_gb(m['swap_total'])}")
        self.swap_row.set_visible(bool(m["swap_total"]))

        n = d["net"]
        self.net_up.push(n["upload"])
        self.net_down.push(n["download"])
        self.net.big.set_label("")
        self.net.stats.set_markup(
            _legend(("▲", UP, f"up {_rate(n['upload'])}"),
                    ("▼", DOWN, f"down {_rate(n['download'])}"))
            + f"     scale {_rate(self.net_graph.peak)}")

        k = d["disk"]
        self.disk_read.push(k["readSpeed"])
        self.disk_write.push(k["writeSpeed"])
        if k["total"]:
            self.disk_used.set_fraction(k["used"] / k["total"])
            self.disk_used_v.set_label(f"{k['used']} / {k['total']} GB")
            self.disk.big.set_label(f"{k['load']} %")
        bits = [_legend(("▲", DOWN, f"read {_rate(k['readSpeed'])}"),
                        ("▼", UP, f"write {_rate(k['writeSpeed'])}")),
                f"busy {k['activity']} %"]
        if k["temperature"]:
            bits.append(fmt_temp(k["temperature"], f))
        self.disk.stats.set_markup("     ".join(bits[:1]) + "     " + " · ".join(bits[1:]))

        for gr in self.graphs:
            gr.queue_draw()
