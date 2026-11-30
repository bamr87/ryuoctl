# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawing widgets for the Monitor page: history graphs, per-thread bars, meters.

The look follows btop: filled history graphs whose colour runs green ->
yellow -> red with height, and per-thread bars coloured by their load. Data
colours are fixed so they read the same in light and dark themes; grid lines
and text take the theme's foreground colour.
"""

from __future__ import annotations

import math
from collections import deque

import cairo
from gi.repository import Graphene, Gsk, Gtk, Pango

HISTORY = 2400                      # samples kept per series (10 min at 0.25 s)

# btop's default theme: cpu_start, cpu_mid, cpu_end
HEAT = [(0.0, (0.467, 0.792, 0.608)), (0.5, (0.796, 0.753, 0.424)),
        (1.0, (0.863, 0.298, 0.298))]
TEMP = (0.36, 0.55, 0.94)           # temperature lines
UP = (0.78, 0.47, 0.87)             # upload / disk write
DOWN = (0.34, 0.71, 0.76)           # download / disk read


def heat(f: float) -> tuple[float, float, float]:
    f = max(0.0, min(1.0, f))
    for (a, ca), (b, cb) in zip(HEAT, HEAT[1:]):
        if f <= b:
            t = (f - a) / (b - a)
            return tuple(x + (y - x) * t for x, y in zip(ca, cb))
    return HEAT[-1][1]


def rgba(c, a: float = 1.0):
    from gi.repository import Gdk
    v = Gdk.RGBA()
    v.red, v.green, v.blue, v.alpha = c[0], c[1], c[2], a
    return v


def _rounded(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Series:
    """One line of history.

    kind: 'heat' (filled, btop gradient), 'line' (stroked), 'area' (filled in `color`).
    scale: the value at full height; None autoscales (mirrored graphs share one scale).
    """

    def __init__(self, kind: str = "heat", color=None, scale: float | None = 100.0,
                 below: bool = False):
        self.kind, self.color, self.scale, self.below = kind, color, scale, below
        self.values: deque[float] = deque(maxlen=HISTORY)

    def push(self, v: float) -> None:
        self.values.append(max(0.0, float(v or 0)))


class Graph(Gtk.Widget):
    """A scrolling history graph; the newest sample is at the right edge.

    mirrored: series with below=True grow down from the centre line, the
    others up from it, sharing an autoscaled maximum (network, disk).
    """

    def __init__(self, height: int = 120, mirrored: bool = False, floor: float = 1.0):
        super().__init__()
        self.series: list[Series] = []
        self.mirrored = mirrored
        self.floor = floor              # smallest autoscale maximum
        self.window = 240               # samples shown across the width
        self.peak = floor
        self.set_size_request(120, height)
        self.set_hexpand(True)

    def add(self, s: Series) -> Series:
        self.series.append(s)
        return s

    def clear(self) -> None:
        for s in self.series:
            s.values.clear()
        self.queue_draw()

    def _auto_max(self) -> float:
        peak = self.floor
        for s in self.series:
            if s.scale is None and s.values:
                peak = max(peak, max(list(s.values)[-self.window:]))
        # round up to a 1-2-5 step so the scale doesn't wobble every sample
        mag = 10 ** math.floor(math.log10(peak)) if peak > 0 else 1
        for m in (1, 2, 5, 10):
            if peak <= m * mag:
                return m * mag
        return peak

    def do_snapshot(self, snap) -> None:
        w, h = self.get_width(), self.get_height()
        if w < 4 or h < 4:
            return
        fg = self.get_color()
        cr = snap.append_cairo(Graphene.Rect().init(0, 0, w, h))
        _rounded(cr, 0, 0, w, h, 8)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.04)
        cr.fill_preserve()
        cr.clip()
        cr.set_line_width(1)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.08)
        for f in (0.25, 0.5, 0.75):
            y = round(h * f) + 0.5
            cr.move_to(0, y)
            cr.line_to(w, y)
            cr.stroke()
        if self.mirrored:
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.18)
            y = round(h / 2) + 0.5
            cr.move_to(0, y)
            cr.line_to(w, y)
            cr.stroke()
        self.peak = self._auto_max()
        for s in self.series:
            self._draw(cr, s, w, h)

    def _draw(self, cr, s: Series, w: int, h: int) -> None:
        vals = list(s.values)[-self.window:]
        n = len(vals)
        if n < 2:
            return
        scale = s.scale if s.scale is not None else self.peak
        step = w / max(1, self.window - 1)
        x0 = w - (n - 1) * step
        if self.mirrored:
            base, span, sign = h / 2, h / 2 - 2, (1 if s.below else -1)
        else:
            base, span, sign = h, h - 3, -1
        pts = [(x0 + i * step, base + sign * min(1.0, v / scale) * span)
               for i, v in enumerate(vals)]

        def path():
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)

        if s.kind in ("heat", "area"):
            path()
            cr.line_to(pts[-1][0], base)
            cr.line_to(pts[0][0], base)
            cr.close_path()
            tip = base + sign * span
            g = cairo.LinearGradient(0, base, 0, tip)
            if s.kind == "heat":
                for stop, c in HEAT:
                    g.add_color_stop_rgba(stop, *c, 0.85)
            else:
                g.add_color_stop_rgba(0, *s.color, 0.10)
                g.add_color_stop_rgba(1, *s.color, 0.75)
            cr.set_source(g)
            cr.fill()
        cr.set_line_width(1.6 if s.kind == "line" else 1.2)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        path()
        if s.kind == "heat":
            g = cairo.LinearGradient(0, base, 0, base + sign * span)
            for stop, c in HEAT:
                g.add_color_stop_rgb(stop, *c)
            cr.set_source(g)
        else:
            cr.set_source_rgb(*s.color)
        cr.stroke()


class CoreBars(Gtk.Widget):
    """One small bar per CPU thread, laid out in as many columns as fit."""

    CELL_W = 128
    CELL_H = 20

    def __init__(self):
        super().__init__()
        self.values: list[int] = []
        self.set_hexpand(True)

    def set_values(self, values: list[int]) -> None:
        resize = len(values) != len(self.values)
        self.values = list(values)
        self.queue_resize() if resize else self.queue_draw()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def _cols(self, width: int) -> int:
        return max(1, int(width // self.CELL_W))

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self.CELL_W, self.CELL_W * 4, -1, -1
        cols = self._cols(for_size if for_size > 0 else self.CELL_W * 4)
        rows = math.ceil(len(self.values) / cols) if self.values else 1
        return rows * self.CELL_H, rows * self.CELL_H, -1, -1

    def do_snapshot(self, snap) -> None:
        if not self.values:
            return
        w = self.get_width()
        cols = self._cols(w)
        cell_w = w / cols
        fg = self.get_color()
        dim = rgba((fg.red, fg.green, fg.blue), 0.65)
        track = rgba((fg.red, fg.green, fg.blue), 0.10)
        layout = self.create_pango_layout("")
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_font_features_new("tnum"))
        attrs.insert(Pango.attr_scale_new(0.85))
        layout.set_attributes(attrs)
        label_w, pct_w, gap = 30, 38, 6
        for i, v in enumerate(self.values):
            col, row = i % cols, i // cols
            x, y = col * cell_w, row * self.CELL_H
            layout.set_text(f"C{i}", -1)
            self._text(snap, layout, x, y, dim)
            bar_x = x + label_w
            bar_w = max(8, cell_w - label_w - pct_w - gap)
            bar = Graphene.Rect().init(bar_x, y + self.CELL_H / 2 - 3, bar_w, 6)
            clip = Gsk.RoundedRect()
            clip.init_from_rect(bar, 3)
            snap.push_rounded_clip(clip)
            snap.append_color(track, bar)
            if v > 0:
                snap.append_color(rgba(heat(v / 100)),
                                  Graphene.Rect().init(bar_x, bar.get_y(), bar_w * v / 100, 6))
            snap.pop()
            layout.set_text(f"{v:3d}%", -1)
            _, ext = layout.get_pixel_extents()
            self._text(snap, layout, x + cell_w - gap - ext.width, y, dim)

    def _text(self, snap, layout, x, y, color) -> None:
        _, ext = layout.get_pixel_extents()
        snap.save()
        snap.translate(Graphene.Point().init(x, y + (self.CELL_H - ext.height) / 2))
        snap.append_layout(layout, color)
        snap.restore()


class Meter(Gtk.Widget):
    """A thin horizontal bar: heat-coloured by its fraction, or a fixed colour."""

    def __init__(self, color=None, height: int = 8):
        super().__init__()
        self.fraction = 0.0
        self.color = color
        self.set_size_request(60, height)
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.CENTER)

    def set_fraction(self, f: float) -> None:
        f = max(0.0, min(1.0, f))
        if abs(f - self.fraction) > 0.001:
            self.fraction = f
            self.queue_draw()

    def do_snapshot(self, snap) -> None:
        w, h = self.get_width(), self.get_height()
        fg = self.get_color()
        rect = Graphene.Rect().init(0, 0, w, h)
        clip = Gsk.RoundedRect()
        clip.init_from_rect(rect, h / 2)
        snap.push_rounded_clip(clip)
        snap.append_color(rgba((fg.red, fg.green, fg.blue), 0.10), rect)
        if self.fraction > 0:
            c = self.color or heat(self.fraction)
            snap.append_color(rgba(c), Graphene.Rect().init(0, 0, w * self.fraction, h))
        snap.pop()
