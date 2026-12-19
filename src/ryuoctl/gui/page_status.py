# SPDX-License-Identifier: GPL-3.0-or-later
"""Status page: a screenshot of the panel, live readings, the background service."""

from __future__ import annotations

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import media as mediamod
from .. import proto, runtime
from .common import AspectBin, action_row, fmt_temp, icon_button, run_async, toast


class StatusPage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__(title="Status", icon_name="computer-symbolic")
        self.win = window
        self._shot_busy = False
        self._service_busy = False

        # ---------------------------------------------------- preview
        g = Adw.PreferencesGroup(title="Cooler screen",
                                 description="A screenshot of the panel, taken over adb")
        hdr = Gtk.Box(spacing=6)
        self.shot_spinner = Adw.Spinner(visible=False)
        hdr.append(self.shot_spinner)
        self.shot_btn = icon_button("view-refresh-symbolic", "Take a new screenshot",
                                    self.refresh_preview)
        hdr.append(self.shot_btn)
        g.set_header_suffix(hdr)
        self.preview_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.preview_label = Gtk.Label(label="No screenshot yet", wrap=True,
                                       justify=Gtk.Justification.CENTER)
        self.preview_label.add_css_class("dim-label")
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        self.preview_stack.add_named(self.preview_label, "empty")
        self.preview_stack.add_named(self.picture, "shot")
        self.preview_stack.add_css_class("card")
        self.preview_stack.set_overflow(Gtk.Overflow.HIDDEN)
        g.add(AspectBin(self.preview_stack, proto.PANEL[0] / proto.PANEL[1]))
        self.add(g)

        # ---------------------------------------------------- readings
        g = Adw.PreferencesGroup(title="Live readings",
                                 description="What the background service is sending to the screen")
        self.rows = {}
        for key, title in (("cpu", "CPU"), ("gpu", "GPU"), ("memory", "Memory"),
                           ("disk", "Disk"), ("network", "Network"), ("board", "Motherboard"),
                           ("fans", "Fans and readouts")):
            row = action_row(title, "–")
            row.set_subtitle_lines(3)
            g.add(row)
            self.rows[key] = row
        self.add(g)

        # ---------------------------------------------------- service
        g = Adw.PreferencesGroup(
            title="Background service",
            description="Keeps the screen fed in Desktop Mode and Game Mode. Without it "
                        "the cooler falls back to the ASUS standby clip after ~10 s.")
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch_handler = self.switch.connect("notify::active", self._switch_toggled)
        self.restart_btn = icon_button("view-refresh-symbolic", "Restart the service",
                                       self._restart)
        self.service_row = action_row("Run in the background", "–", self.restart_btn,
                                      self.switch, activatable=self.switch)
        self.service_row.set_subtitle_lines(3)
        g.add(self.service_row)
        self.other_row = action_row("", "")
        self.other_btn = Gtk.Button(label="Switch", valign=Gtk.Align.CENTER)
        self.other_btn.connect("clicked", lambda *_: self._enable(stop_other=True))
        self.other_row.add_suffix(self.other_btn)
        self.other_row.set_visible(False)
        g.add(self.other_row)
        self.log_row = Adw.ExpanderRow(title="Recent log")
        self.log_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                     top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        sw = Gtk.ScrolledWindow(min_content_height=220, max_content_height=320,
                                propagate_natural_height=True)
        sw.set_child(self.log_view)
        self.log_row.add_row(sw)
        self.log_row.connect("notify::expanded", lambda *_: self.update_log())
        g.add(self.log_row)
        self.add(g)

        # ---------------------------------------------------- device
        g = Adw.PreferencesGroup(title="Device")
        self.dev_row = action_row("Cooler", "–")
        self.fw_row = action_row("Firmware", "–")
        self.adb_row = action_row("adb", "–")
        self.cfg_row = action_row("Config file", str(window.store.path))
        self.cfg_row.set_subtitle_selectable(True)
        for r in (self.dev_row, self.fw_row, self.adb_row, self.cfg_row):
            g.add(r)
        self.add(g)

    # ------------------------------------------------------------ preview
    def refresh_preview(self) -> None:
        if self._shot_busy:
            return
        if not mediamod.find_adb():
            self.preview_label.set_label("Screenshots need adb, which was not found")
            return
        self._shot_busy = True
        self.shot_spinner.set_visible(True)
        self.shot_btn.set_sensitive(False)
        serial = self.win.device.serial if self.win.device else None
        run_async(mediamod.screencap, self._shot_done, serial)

    def _shot_done(self, png, err) -> None:
        self._shot_busy = False
        self.shot_spinner.set_visible(False)
        self.shot_btn.set_sensitive(True)
        if err:
            self.preview_label.set_label(f"No screenshot: {err}")
            self.preview_stack.set_visible_child_name("empty")
            return
        try:
            tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(png))
        except GLib.Error as e:
            self.preview_label.set_label(f"No screenshot: {e.message}")
            return
        self.picture.set_paintable(tex)
        self.preview_stack.set_visible_child_name("shot")

    # ------------------------------------------------------------ readings
    def update_readings(self, state: dict | None) -> None:
        t = (state or {}).get("telemetry")
        if not t:
            for r in self.rows.values():
                r.set_subtitle("–")
            return
        f = self.win.store.cfg["screen"]["unit"] == "Fahrenheit"
        c, g, m, d, n, b = (t.get(k, {}) for k in ("cpu", "gpu", "memory", "disk",
                                                    "network", "motherboard"))
        self.rows["cpu"].set_subtitle(
            f"{fmt_temp(c.get('temperature'), f)} · {c.get('usage', 0)} % · "
            f"{c.get('speedAverage', 0)} MHz" + (f" · {c['power']} W" if c.get("power") else ""))
        self.rows["gpu"].set_subtitle(
            f"{fmt_temp(g.get('temperature'), f)} · {g.get('load', 0)} % · {g.get('speed', 0)} MHz"
            + (f" · {g['power']} W" if g.get("power") else "")
            + (f" · fan {g['fan']} RPM" if g.get("fan") else ""))
        self.rows["memory"].set_subtitle(
            f"{m.get('used', 0) / 1024:.1f} of {m.get('total', 0) / 1024:.1f} GB "
            f"({m.get('load', 0)} %)")
        self.rows["disk"].set_subtitle(
            f"{d.get('used', 0)} of {d.get('total', 0)} GB ({d.get('load', 0)} %)"
            + (f" · {fmt_temp(d['temperature'], f)}" if d.get("temperature") else ""))
        self.rows["network"].set_subtitle(
            f"↑ {n.get('upload', 0)} KB/s · ↓ {n.get('download', 0)} KB/s")
        self.rows["board"].set_subtitle(
            fmt_temp(b.get("temperature"), f)
            + (f" · chipset {fmt_temp(b['chipsetTemperature'], f)}"
               if b.get("chipsetTemperature") else ""))
        fans = t.get("fans") or []
        self.rows["fans"].set_subtitle(
            " · ".join(f"{x['name']} {x['value']}" for x in fans) if fans else
            "None (load your board's sensor driver to see fan speeds)")

    # ------------------------------------------------------------ device
    def update_device(self, dev, access: bool, conn: dict | None, adb: str) -> None:
        if not dev:
            self.dev_row.set_subtitle("Not found (USB product id 1c76)")
        else:
            self.dev_row.set_subtitle(f"{dev.name} ({dev.usb_id}) at {dev.hidraw}"
                                      + ("" if access else " · no permission"))
        if conn:
            v = conn.get("version", {})
            self.fw_row.set_subtitle(f"{v.get('firmware', '?')} (hardware "
                                     f"{v.get('hardware', '?')}) · {conn.get('product', '?')}")
        self.adb_row.set_subtitle(adb)

    # ------------------------------------------------------------ service
    def update_service(self, state: dict | None, svc: dict | None) -> None:
        if self._service_busy:
            return
        running = state is not None
        if running:
            who = "this app" if state.get("flatpak") == runtime.in_flatpak() else (
                "the Flatpak app" if state.get("flatpak") else "the command-line install")
            link = ("connected to the cooler" if state.get("connected") else
                    "waiting for the cooler")
            text = f"Running ({who}), {link}"
            if state.get("game"):
                text += ". Game mode: the GPU is busy, so it updates less often"
        else:
            text = "Off: the screen shows the ASUS standby clip"
        other_active = False
        if svc and svc.get("available"):
            mine_on = svc["mine_file"] in ("enabled", "enabled-runtime", "linked") or \
                svc["mine_active"] in ("active", "activating", "reloading")
            other_active = svc["other_active"] in ("active", "activating")
            if svc["mine_active"] == "failed":
                text += f". {svc['mine']} failed; see the log below"
            elif mine_on and not running and svc["mine_active"] in ("active", "activating"):
                text = "Starting…"
            self.switch.handler_block(self.switch_handler)
            self.switch.set_active(mine_on)
            self.switch.handler_unblock(self.switch_handler)
            self.switch.set_sensitive(True)
            self.restart_btn.set_sensitive(svc["mine_active"] in ("active", "activating")
                                           or other_active)
        elif svc is not None:
            self.switch.set_sensitive(False)
            self.restart_btn.set_sensitive(False)
            text += (". The app can't reach systemd here, so start the service yourself: "
                     "flatpak run --command=ryuoctl io.github.bamr87.Ryuoctl run")
        self.service_row.set_subtitle(text)
        self.other_row.set_visible(other_active)
        if other_active:
            label = ("the command-line install's" if svc["other"] == "ryuoctl.service"
                     else "the Flatpak app's")
            self.other_row.set_title(f"Using {label} service ({svc['other']})")
            self.other_row.set_subtitle("It works the same way. Switch if you want the app "
                                        "to manage the service from now on.")

    def _switch_toggled(self, sw, _p) -> None:
        if sw.get_active():
            svc = self.win.svc_status or {}
            if svc.get("other_active") in ("active", "activating"):
                self._ask_switch()
                return
            self._enable(stop_other=False)
        else:
            self._run(lambda: self.win.units.disable(), "Background service turned off")

    def _ask_switch(self) -> None:
        dlg = Adw.AlertDialog(
            heading="Switch to the app's service?",
            body="The command-line install's service (ryuoctl.service) is driving the "
                 "screen. The app stops and disables it and starts its own, which uses "
                 "the same settings. You can switch back with `ryuoctl service install`.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("switch", "Switch")
        dlg.set_response_appearance("switch", Adw.ResponseAppearance.SUGGESTED)

        def resp(_d, r):
            if r == "switch":
                self._enable(stop_other=True)
            else:
                self.win.refresh_service()
        dlg.connect("response", resp)
        dlg.present(self)

    def _enable(self, stop_other: bool) -> None:
        self._run(lambda: self.win.units.enable(stop_other=stop_other),
                  "Background service on; the screen updates in about 10 seconds")

    def _restart(self) -> None:
        svc = self.win.svc_status or {}
        unit = svc.get("mine") if svc.get("mine_active") in ("active", "activating") \
            else svc.get("other")
        if unit:
            self._run(lambda: self.win.units.restart(unit),
                      "Restarting; the screen updates in about 10 seconds")

    def _run(self, fn, ok_text: str) -> None:
        self._service_busy = True
        self.service_row.set_subtitle("Working…")
        self.switch.set_sensitive(False)

        def done(_res, err):
            self._service_busy = False
            toast(self, f"Service: {err}" if err else ok_text, timeout=6 if err else 4)
            self.win.refresh_service()
        run_async(fn, done)

    def update_log(self) -> None:
        if not self.log_row.get_expanded():
            return
        lines = runtime.tail_log(150)
        buf = self.log_view.get_buffer()
        text = "\n".join(lines) or "(nothing logged yet)"
        if buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) != text:
            buf.set_text(text)
