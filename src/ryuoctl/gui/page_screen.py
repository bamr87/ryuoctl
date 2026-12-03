# SPDX-License-Identifier: GPL-3.0-or-later
"""Pages that are mostly settings: Screen, Widgets, Dashboard, Sensors."""

from __future__ import annotations

from gi.repository import Adw, GObject, Gtk

from .. import config as cfgmod
from .. import proto
from ..readouts import read_source
from .common import (action_row, bind_color, color_button, combo_row, hex_to_rgba,
                     icon_button, rgba_to_hex, spin_row, toast)


# ====================================================================== Screen
class ScreenPage(Adw.PreferencesPage):
    def __init__(self, binder):
        super().__init__(title="Screen", icon_name="video-display-symbolic")
        self.binder = binder

        g = Adw.PreferencesGroup(title="Display")
        self.add(g)
        on = Adw.SwitchRow(title="Screen on", subtitle="Off turns the panel dark")
        binder.switch(on, "screen", "enabled")
        g.add(on)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 102, 1)
        scale.set_hexpand(True)
        scale.set_size_request(200, -1)
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.set_valign(Gtk.Align.CENTER)
        binder.scale(scale, "screen", "brightness")
        g.add(action_row("Brightness", "102 is the real maximum", scale))

        unit = combo_row("Temperature unit", ["Celsius", "Fahrenheit"])
        binder.combo(unit, "screen", "unit", list(cfgmod.UNITS))
        g.add(unit)

        layout = combo_row("Layout", ["Full screen", "Split: main area and side strip"],
                           subtitle="Split shows separate media on the 634 px strip past the bend")
        binder.combo(layout, "screen", "layout", list(cfgmod.LAYOUTS))
        g.add(layout)

        g = Adw.PreferencesGroup(title="Widget colours",
                                 description="The six text widgets: labels and values")
        self.add(g)
        b = color_button(alpha=True)
        bind_color(binder, b, "screen", "title_color")
        self.title_row = action_row("Label colour", "", b, activatable=b)
        g.add(self.title_row)
        b = color_button(alpha=True)
        bind_color(binder, b, "screen", "content_color")
        g.add(action_row("Value colour", "", b, activatable=b))

        modes = list(cfgmod.COLOR_MODES)
        self.mode = combo_row("Label colour mode",
                              ["Fixed colour", "Follows temperature", "Rainbow"])
        binder.combo(self.mode, "screen", "color_mode", modes)
        g.add(self.mode)
        self.thermal = combo_row("Temperature to follow",
                                 ["CPU", "GPU", "Hotter of the two"],
                                 subtitle="Green when cool, through amber, to a blinking red")
        binder.combo(self.thermal, "screen", "thermal_source", list(cfgmod.THERMAL_SOURCES))
        g.add(self.thermal)
        self.rainbow = spin_row("Rainbow speed", 0.01, 1.0, 0.01, digits=2,
                                subtitle="Turns of the colour wheel per second")
        binder.spin(self.rainbow, "screen", "rainbow_speed", cast=float, delay=500)
        g.add(self.rainbow)

        g = Adw.PreferencesGroup(title="Clock")
        self.add(g)
        tz = Adw.EntryRow(title="Time zone (IANA name, e.g. America/Denver; empty = this PC's)",
                          show_apply_button=True)
        binder.entry(tz, "screen", "time_zone")
        g.add(tz)

        binder.on_refresh(self._visibility)

    def _visibility(self, cfg) -> None:
        mode = cfg["screen"]["color_mode"]
        self.thermal.set_visible(mode == "thermal")
        self.rainbow.set_visible(mode == "rainbow")
        self.title_row.set_subtitle("" if mode == "static" else
                                    "Overridden by the colour mode below")


# ====================================================================== Widgets
class WidgetsPage(Adw.PreferencesPage):
    def __init__(self, binder, sensors):
        super().__init__(title="Widgets", icon_name="view-grid-symbolic")
        self.binder = binder
        self.sensors = sensors
        self.items: list[str] = []

        g = Adw.PreferencesGroup(
            title="Widget slots",
            description="Six fixed slots, in screen order. The live dashboard covers "
                        "them while it runs.")
        self.add(g)
        self.slots: list[Adw.ComboRow] = []
        for i in range(proto.SLOTS):
            row = Adw.ComboRow(title=f"Slot {i + 1}")
            row.connect("notify::selected", self._slot_changed, i)
            g.add(row)
            self.slots.append(row)

        self.readouts = Adw.PreferencesGroup(
            title="Custom readouts",
            description="Any number, under any label, as a widget. The screen always "
                        "draws the unit as RPM.")
        add = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: ReadoutDialog(self).present(self))
        self.readouts.set_header_suffix(add)
        self.add(self.readouts)
        self._readout_rows: list[Gtk.Widget] = []

        binder.on_refresh(self._refresh)

    def _item_list(self, cfg) -> list[str]:
        items = [""] + list(proto.SYSINFO_ITEMS)
        try:
            items += [proto.fan_item(f["name"]) for f in self.sensors.fans()]
        except OSError:
            pass
        items += [proto.fan_item(r["label"]) for r in cfg["readout"]]
        for cur in cfg["screen"]["widgets"]:
            if cur not in items:
                items.append(cur)
        seen = set()
        return [x for x in items if not (x in seen or seen.add(x))]

    def _refresh(self, cfg) -> None:
        self.items = self._item_list(cfg)
        labels = [x or "(empty)" for x in self.items]
        current = cfgmod.widget_items(cfg)
        for row, cur in zip(self.slots, current):
            row.set_model(Gtk.StringList.new(labels))
            row.set_selected(self.items.index(cur) if cur in self.items else 0)
        for w in self._readout_rows:
            self.readouts.remove(w)
        self._readout_rows = []
        for idx, r in enumerate(cfg["readout"]):
            sub = r["source"] + (f" × {r['scale']}" if r.get("scale", 1) != 1 else "")
            row = action_row(r["label"], sub,
                             icon_button("user-trash-symbolic", "Remove this readout",
                                         lambda i=idx: self._remove_readout(i)))
            self.readouts.add(row)
            self._readout_rows.append(row)

    def _slot_changed(self, row, _p, idx: int) -> None:
        if self.binder.updating:
            return
        sel = row.get_selected()
        if not 0 <= sel < len(self.items):
            return
        widgets = cfgmod.widget_items(self.binder.store.cfg)
        widgets[idx] = self.items[sel]
        while widgets and widgets[-1] == "":
            widgets.pop()
        self.binder.store.set("screen", "widgets", widgets)

    def _remove_readout(self, idx: int) -> None:
        new = self.binder.store.copy()
        r = new["readout"].pop(idx)
        item = proto.fan_item(r["label"])
        new["screen"]["widgets"] = [w if w != item else "" for w in new["screen"]["widgets"]]
        if self.binder.store.apply(new):
            self.binder.refresh()

    def add_readout(self, spec: dict) -> bool:
        new = self.binder.store.copy()
        new["readout"] = new["readout"] + [spec]
        if self.binder.store.apply(new):
            self.binder.refresh()
            return True
        return False


class ReadoutDialog(Adw.Dialog):
    def __init__(self, page: WidgetsPage):
        super().__init__(title="Add a readout", content_width=520)
        self.page = page
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        self.add_btn = Gtk.Button(label="Add", sensitive=False)
        self.add_btn.add_css_class("suggested-action")
        self.add_btn.connect("clicked", self._add)
        header.pack_start(cancel)
        header.pack_end(self.add_btn)
        view.add_top_bar(header)

        pg = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(
            description="Sources: hwmon:<chip>/<file> (e.g. hwmon:nct6799/fan2_input), "
                        "file:<path>, or command:<shell command> (first number printed). "
                        "In the Flatpak, commands run inside the app's sandbox.")
        pg.add(g)
        self.label = Adw.EntryRow(title="Label on the screen")
        self.source = Adw.EntryRow(title="Source")
        self.scale = spin_row("Scale", 0.0001, 100000, 0.001, digits=4,
                              subtitle="Multiplies the raw number; 0.001 turns millidegrees "
                                       "into degrees")
        self.scale.set_value(1.0)
        self.value = action_row("Current value", "–")
        for w in (self.label, self.source, self.scale, self.value):
            g.add(w)
        for w in (self.label, self.source):
            w.connect("changed", self._changed)
        self.scale.connect("notify::value", self._changed)
        view.set_content(pg)
        self.set_child(view)

    def _spec(self) -> dict:
        spec = {"label": self.label.get_text().strip(), "source": self.source.get_text().strip()}
        scale = round(self.scale.get_value(), 4)
        if scale != 1:
            spec["scale"] = scale
        return spec

    def _changed(self, *_):
        spec = self._spec()
        ok = bool(spec["label"]) and spec["source"].startswith(cfgmod.READOUT_SOURCES)
        self.add_btn.set_sensitive(ok)
        if ok and not spec["source"].startswith("command:"):
            raw = read_source(spec["source"])
            self.value.set_subtitle("not readable" if raw is None else
                                    f"{round(raw * spec.get('scale', 1))}")
        else:
            self.value.set_subtitle("–")

    def _add(self, *_):
        if self.page.add_readout(self._spec()):
            toast(self.page, "Readout added; pick it in a widget slot")
            self.close()


# ====================================================================== Dashboard
class DashboardPage(Adw.PreferencesPage):
    def __init__(self, binder, adb_available: bool):
        super().__init__(title="Dashboard", icon_name="ryuoctl-dashboard-symbolic")
        self.binder = binder

        g = Adw.PreferencesGroup(
            title="Live dashboard",
            description="A full-panel dashboard drawn by ryuoctl: per-core load, "
                        "temperatures, clocks, memory, network and more. It runs on the "
                        "cooler through adb and covers the ASUS widgets while it runs. "
                        "Nothing is installed on the cooler; a cooler restart removes it.")
        self.add(g)
        self.enabled = Adw.SwitchRow(title="Show the live dashboard")
        binder.switch(self.enabled, "dash", "enabled")
        if not adb_available:
            self.enabled.set_sensitive(False)
            self.enabled.set_subtitle("adb is not available, so the dashboard can't start")
        g.add(self.enabled)
        self.state = action_row("Status", "–")
        g.add(self.state)

        g = Adw.PreferencesGroup(title="Look")
        self.add(g)
        fps = spin_row("Frame rate", 5, 60, 1,
                       subtitle="20 fps uses about 30% of one of the cooler's four cores")
        binder.spin(fps, "dash", "fps", cast=int, delay=600)
        g.add(fps)
        self.follow = Adw.SwitchRow(title="Accent follows the widget label colour")
        self.follow.connect("notify::active", self._follow_changed)
        g.add(self.follow)
        self.accent_btn = color_button(alpha=False)
        self.accent_btn.connect("notify::rgba", self._accent_changed)
        self.accent_row = action_row("Accent colour", "", self.accent_btn,
                                     activatable=self.accent_btn)
        g.add(self.accent_row)
        binder.on_refresh(self._refresh)

    def _refresh(self, cfg) -> None:
        accent = cfg["dash"]["accent"]
        self.follow.set_active(not accent)
        self.accent_row.set_visible(bool(accent))
        self.accent_btn.set_rgba(hex_to_rgba(accent or cfg["screen"]["title_color"]))

    def _follow_changed(self, row, _p) -> None:
        self.accent_row.set_visible(not row.get_active())
        if self.binder.updating:
            return
        accent = "" if row.get_active() else rgba_to_hex(self.accent_btn.get_rgba())
        self.binder.store.set("dash", "accent", accent)

    def _accent_changed(self, btn, _p) -> None:
        if not self.binder.updating and not self.follow.get_active():
            self.binder.store.set("dash", "accent", rgba_to_hex(btn.get_rgba()))

    def update(self, state: dict | None) -> None:
        cfg = self.binder.store.cfg
        if not cfg["dash"]["enabled"]:
            text = "Off"
        elif not state:
            text = "Waiting for the background service"
        elif state.get("dash"):
            text = "Running on the cooler"
        elif not state.get("connected"):
            text = "Waiting for the cooler"
        else:
            text = "Starting (this takes a few seconds)"
        self.state.set_subtitle(text)


# ====================================================================== Sensors
class SensorsPage(Adw.PreferencesPage):
    def __init__(self, binder, sensors):
        super().__init__(title="Sensors and Telemetry", icon_name="computer-symbolic")
        self.binder = binder
        d = sensors.describe()

        g = Adw.PreferencesGroup(title="Detected on this PC")
        self.add(g)
        for title, sub in (
                ("CPU", f"{d['cpu'] or '?'} · {d['cpu_sensor'] or 'no temperature sensor'}"),
                ("GPU", f"{d['gpu'] or 'none'} · {d['gpu_vendor'] or '–'}"
                        f"{', discrete' if d['gpu_discrete'] else ''}"),
                ("Disk", d["disk"] or "?"),
                ("Sensor chips", ", ".join(d["hwmon"]) or "none")):
            row = action_row(title, sub)
            row.set_subtitle_selectable(True)
            g.add(row)
        fans = sensors.fans()
        if not fans:
            g.add(action_row("Fans", "None found. Load your board's sensor driver "
                                     "(nct6775 or asus_ec_sensors) to show fan speeds."))

        g = Adw.PreferencesGroup(title="Names on the screen",
                                 description="Leave empty to use the detected names above")
        self.add(g)
        for key, title in (("cpu_name", "CPU name"), ("gpu_name", "GPU name")):
            row = Adw.EntryRow(title=title, show_apply_button=True)
            binder.entry(row, "telemetry", key)
            g.add(row)

        g = Adw.PreferencesGroup(title="Telemetry")
        self.add(g)
        interval = spin_row("Update interval (seconds)", 0.5, 5, 0.5, digits=1,
                            subtitle="The screen falls back to standby after ~10 s without data")
        binder.spin(interval, "telemetry", "interval", cast=float, delay=500)
        g.add(interval)
        game = Adw.SwitchRow(title="Game mode",
                             subtitle="Update less often while a game keeps the GPU busy")
        binder.switch(game, "telemetry", "game_mode")
        g.add(game)
        game_every = spin_row("Game mode interval (seconds)", 1, 5, 0.5, digits=1,
                              subtitle="Used while game mode is on")
        binder.spin(game_every, "telemetry", "game_interval", cast=float, delay=500)
        game.bind_property("active", game_every, "sensitive",
                           GObject.BindingFlags.SYNC_CREATE)
        g.add(game_every)
        values = ["auto", "amd", "intel", "nvidia", "none"]
        cur = binder.store.cfg["telemetry"]["gpu"]
        if cur not in values:
            values.append(cur)
        labels = ["Automatic (prefers a discrete card)", "AMD", "Intel", "NVIDIA", "None"]
        labels += values[len(labels):]
        gpu = combo_row("GPU to report", labels)
        binder.combo(gpu, "telemetry", "gpu", values)
        g.add(gpu)
        disk = Adw.EntryRow(title="Disk to report: any path on it (empty = your home disk)",
                            show_apply_button=True)
        binder.entry(disk, "telemetry", "disk_path")
        g.add(disk)
        mem = spin_row("Memory speed (MT/s)", 0, 20000, 100,
                       subtitle="For the Memory Frequency widget; reading it needs root, "
                                "so set it here")
        binder.spin(mem, "telemetry", "memory_speed", cast=int, delay=600)
        g.add(mem)

        g = Adw.PreferencesGroup(
            title="Prometheus metrics",
            description="The background service can serve this PC's readings and the "
                        "cooler's state for Prometheus and Grafana. monitoring/ in the "
                        "ryuoctl repository has a ready-to-run stack with a dashboard.")
        self.add(g)
        on = Adw.SwitchRow(title="Serve metrics")
        binder.switch(on, "metrics", "enabled")
        g.add(on)
        listen = Adw.EntryRow(title="Address (host:port; keep 127.0.0.1 unless you mean the LAN)",
                              show_apply_button=True)
        binder.entry(listen, "metrics", "listen")
        g.add(listen)
        url = action_row("Scrape URL", "")
        url.set_subtitle_selectable(True)
        g.add(url)

        def show_url(cfg):
            host, _, port = cfg["metrics"]["listen"].rpartition(":")
            url.set_subtitle(f"http://{host or '127.0.0.1'}:{port}/metrics"
                             + ("" if cfg["metrics"]["enabled"] else " (off)"))
        binder.on_refresh(show_url)
        binder.store.connect("saved", lambda *_: show_url(binder.store.cfg))
