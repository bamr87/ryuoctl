# SPDX-License-Identifier: GPL-3.0-or-later
"""The Adw.Application: actions, the About dialog."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import __version__
from .. import config as cfgmod
from . import APP_ID


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        GLib.set_application_name("ryuoctl")
        self._action("quit", self._quit, ["<primary>q"])
        self._action("about", self._about)
        self._action("open-config", self._open_config)

    def _action(self, name, cb, accels=()):
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", cb)
        self.add_action(a)
        if accels:
            self.set_accels_for_action(f"app.{name}", list(accels))

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.set_accels_for_action("win.preferences", ["<primary>comma"])
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.IconTheme.get_for_display(display).add_search_path(
                str(Path(__file__).parent / "icons"))

    def do_activate(self):
        from .window import MainWindow
        Gtk.Window.set_default_icon_name(APP_ID)
        win = self.props.active_window or MainWindow(application=self)
        win.present()

    def _quit(self, *_):
        # close() runs each window's close-request handler, which saves pending
        # changes and stops the monitor's sampler; quit() alone would skip that
        for win in list(self.get_windows()):
            win.close()
        self.quit()

    def _open_config(self, *_):
        d = cfgmod.config_dir()
        d.mkdir(parents=True, exist_ok=True)
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(d))).launch(
            self.props.active_window, None, None)

    def _about(self, *_):
        about = Adw.AboutDialog(
            application_name="ryuoctl",
            application_icon=APP_ID,
            developer_name="ryuoctl contributors",
            version=__version__,
            comments="Control the screen on the ASUS ROG Ryuo IV liquid cooler: live "
                     "telemetry, widgets, colours, brightness, your own media, a live "
                     "dashboard, and the fans' lights.",
            website="https://github.com/bamr87/ryuoctl",
            issue_url="https://github.com/bamr87/ryuoctl/issues",
            copyright="© 2026 ryuoctl contributors",
            license_type=Gtk.License.GPL_3_0,
        )
        about.add_credit_section("Protocol research and wire format",
                                 ["FoxPodZ (foxpodz.de) https://github.com/foxpodz/ryuo-iv-screen"])
        about.add_credit_section("Dashboard overlay technique",
                                 ["shorti1996's ryuo-display https://github.com/shorti1996/ryuo-display"])
        about.add_legal_section(
            "Protocol module (ryuoctl/proto.py)", "© FoxPodZ (foxpodz.de)",
            Gtk.License.GPL_3_0,
            "Used under GPL-3.0-or-later with the section 7(b) attribution term: protocol "
            "research and the wire-format module by FoxPodZ (foxpodz.de), "
            "https://github.com/foxpodz/ryuo-iv-screen")
        about.add_legal_section(
            "Trademarks", None, Gtk.License.CUSTOM,
            "Not affiliated with or endorsed by ASUS or Baiyi. ROG and Ryuo are trademarks "
            "of ASUSTeK Computer Inc.")
        about.present(self.props.active_window)
