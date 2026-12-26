# SPDX-License-Identifier: GPL-3.0-or-later
"""Lights page: the cooler's fan LEDs."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from .. import aura
from .. import config as cfgmod
from .common import (action_row, color_button, combo_row, hex_to_rgba, rgba_to_hex, spin_row)


class LightsPage(Adw.PreferencesPage):
    def __init__(self, binder):
        super().__init__(title="Lights", icon_name="ryuoctl-lights-symbolic")
        self.binder = binder

        g = Adw.PreferencesGroup(
            title="Fan lights",
            description="The LEDs on the cooler's fans, driven through the motherboard's AURA "
                        "controller. The fans share one colour. Nothing is saved on the board: "
                        "a full power-off brings its own lighting back.")
        self.add(g)
        on = Adw.SwitchRow(title="Control the fan lights",
                           subtitle="Close OpenRGB first: two programs would fight over them")
        binder.switch(on, "lights", "enabled")
        g.add(on)
        self.state = action_row("Status", "–")
        self.state.set_subtitle_lines(3)
        g.add(self.state)

        g = Adw.PreferencesGroup(title="Effect")
        self.add(g)
        mode = combo_row("Effect", ["Off (dark)", "Fixed colour", "Breathing", "Rainbow",
                                    "Follows temperature"])
        binder.combo(mode, "lights", "mode", list(cfgmod.LIGHT_MODES))
        g.add(mode)
        self.follow = Adw.SwitchRow(title="Same colour as the screen's labels")
        self.follow.connect("notify::active", self._follow_changed)
        g.add(self.follow)
        self.color_btn = color_button(alpha=False)
        self.color_btn.connect("notify::rgba", self._color_changed)
        self.color_row = action_row("Colour", "", self.color_btn, activatable=self.color_btn)
        g.add(self.color_row)
        self.cycle = self._spin(g, "cycle_seconds", "Rainbow length (seconds)", 5,
                                "One trip round the colour wheel")
        self.breathe = self._spin(g, "breathe_seconds", "Breath length (seconds)", 0.5, digits=1)
        self.source = combo_row("Temperature to follow", ["CPU", "GPU", "Hotter of the two"])
        binder.combo(self.source, "lights", "thermal_source", list(cfgmod.THERMAL_SOURCES))
        g.add(self.source)
        self.cool = self._spin(g, "cool_temp", "Blue at (°C)", 1, "And below")
        self.hot = self._spin(g, "hot_temp", "Red at (°C)", 1, "And above")
        self.brightness = self._percent(g, "brightness", "Brightness")
        self.saturation = self._percent(g, "saturation", "Saturation", "0 is white")

        g = Adw.PreferencesGroup(
            title="Music",
            description="Pulse to the bass of whatever this PC is playing. The sound is measured "
                        "as it plays and never recorded.")
        self.add(g)
        self.music = Adw.SwitchRow(title="Follow music")
        binder.switch(self.music, "lights", "music")
        g.add(self.music)
        self.style = combo_row("Style", ["Flash on each hit", "Follow the loudness"])
        binder.combo(self.style, "lights", "music_style", list(cfgmod.MUSIC_STYLES))
        g.add(self.style)
        self.music_rows = [
            self.style,
            self._percent(g, "music_floor", "Brightness between hits"),
            self._spin(g, "music_decay", "Fade time (seconds)", 0.05, digits=2),
            self._spin(g, "music_silence", "Back to the plain effect after (seconds)", 0.5,
                       "Without sound", digits=1),
        ]
        self.kick = self._spin(g, "music_hue_kick", "Colour step per hit", 0.01,
                               "Turns of the colour wheel; 0 is none", digits=2)

        g = Adw.PreferencesGroup(title="Advanced")
        self.add(g)
        more = Adw.ExpanderRow(title="Hardware and sound source")
        g.add(more)
        ids = ["auto", *aura.FAMILY]
        ctl = combo_row("AURA controller", ["Automatic (tested ones only)"] + [
            i if i in aura.TESTED else f"{i} (untested)" for i in aura.FAMILY])
        binder.combo(ctl, "lights", "controller", ids)
        more.add_row(ctl)
        for key, title, sub in (
                ("channel", "Channel", "0 on most boards; the RGB header's effect channel"),
                ("leds", "LEDs on the channel", "Raise it if only some of them light up"),
                ("fps", "Colour updates per second", "While something moves")):
            self._spin(more, key, title, 1, sub)
        for key, title in (
                ("exit_color", "Colour when the service stops (#RRGGBB; empty = keep the last)"),
                ("audio_source", "Sound source (PulseAudio name; empty = the default output)")):
            row = Adw.EntryRow(title=title, show_apply_button=True)
            binder.entry(row, "lights", key)
            more.add_row(row)

        binder.on_refresh(self._refresh)
        binder.store.connect("saved", lambda *_: self._visibility(binder.store.cfg))

    # ------------------------------------------------------------ rows
    def _spin(self, group, key: str, title: str, step: float, subtitle: str = "", digits: int = 0):
        lo, hi, whole = cfgmod.LIGHT_RANGES[key]
        row = spin_row(title, lo, hi, step, digits=digits, subtitle=subtitle)
        self.binder.spin(row, "lights", key, cast=int if whole else float)
        (group.add_row if isinstance(group, Adw.ExpanderRow) else group.add)(row)
        return row

    def _percent(self, group, key: str, title: str, subtitle: str = ""):
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        scale.set_hexpand(True)
        scale.set_size_request(200, -1)
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.set_valign(Gtk.Align.CENTER)
        self.binder.scale(scale, "lights", key)
        row = action_row(title, subtitle, scale)
        group.add(row)
        return row

    # ------------------------------------------------------------ colour
    def _follow_changed(self, row, _p) -> None:
        if not self.binder.updating:
            color = "" if row.get_active() else rgba_to_hex(self.color_btn.get_rgba())
            self.binder.store.set("lights", "color", color)

    def _color_changed(self, btn, _p) -> None:
        if not self.binder.updating and not self.follow.get_active():
            self.binder.store.set("lights", "color", rgba_to_hex(btn.get_rgba()))

    # ------------------------------------------------------------ state
    def _refresh(self, cfg) -> None:
        c = cfg["lights"]
        self.follow.set_active(not c["color"])
        # the screen's colour may carry an alpha, which LEDs don't have
        shown = hex_to_rgba(c["color"] or "#" + cfg["screen"]["title_color"][-6:])
        self.color_btn.set_rgba(shown)
        self._visibility(cfg)

    def _visibility(self, cfg) -> None:
        c = cfg["lights"]
        mode = c["mode"]
        fixed = mode in ("static", "breathing")
        self.follow.set_visible(fixed)
        self.color_row.set_visible(fixed and bool(c["color"]))
        self.cycle.set_visible(mode == "rainbow")
        self.breathe.set_visible(mode == "breathing")
        for row in (self.source, self.cool, self.hot):
            row.set_visible(mode == "thermal")
        for row in (self.brightness, self.saturation, self.music):
            row.set_sensitive(mode != "off")
        for row in self.music_rows:
            row.set_visible(c["music"])
        self.kick.set_visible(c["music"] and mode == "rainbow")

    def update(self, state: dict | None) -> None:
        now = (state or {}).get("lights")
        if not self.binder.store.cfg["lights"]["enabled"]:
            text = "Off: ryuoctl leaves the fan lights alone"
        elif state is None:
            text = "Waiting for the background service (Status page)"
        elif not now:
            text = "Starting. If this stays, restart the background service on the Status page"
        elif now.get("error"):
            text = f"Not working: {now['error']}"
        else:
            text = f"Showing {now.get('color') or '…'}"
            if now.get("music_error"):
                text += f". Can't hear music: {now['music_error']}"
            elif now.get("music"):
                text += ", following music"
        self.state.set_subtitle(text)
