# SPDX-License-Identifier: GPL-3.0-or-later
"""The main window: pages, the problem banner and the polling that keeps them current.

The polling follows whether anyone uses the window. Focused, it refreshes
every second. Unfocused or minimized, it refreshes every IDLE_POLL seconds and
stops asking adb. The Monitor page samples only while it can be seen, and
pauses while a game runs (the service reports game mode) and the window is in
the background.
"""

from __future__ import annotations

import os
import time

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import media as mediamod
from .. import runtime
from ..cli import UDEV_RULE
from ..device import Device, find_devices
from ..sensors import Sensors
from .common import run_async
from .page_lights import LightsPage
from .page_media import MediaPage
from .page_monitor import MonitorPage
from .page_screen import DashboardPage, ScreenPage, SensorsPage, WidgetsPage
from .page_status import StatusPage
from .service import Units
from .store import Binder, ConfigStore

IDLE_POLL = 5.0          # seconds between refreshes while the window is not in use

UDEV_COMMANDS = ("sudo tee /etc/udev/rules.d/70-ryuoctl.rules >/dev/null <<'EOF'\n"
                 + UDEV_RULE.strip() + "\nEOF\n"
                 "sudo udevadm control --reload && sudo udevadm trigger\n")


def _conn() -> dict:
    devs = find_devices()
    if not devs:
        return {}
    with Device(devs[0]) as dev:
        return dev.conn()


def _adb_state(serial: str | None) -> str:
    adb = mediamod.find_adb()
    if not adb:
        return ""
    return mediamod.adb_state(serial)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, **kw):
        super().__init__(title="ryuoctl", default_width=1200, default_height=860, **kw)
        self.set_size_request(360, 480)
        self.store = ConfigStore()
        self.binder = Binder(self.store)
        t = self.store.cfg["telemetry"]
        self.sensors = Sensors(gpu=t["gpu"], disk_path=t["disk_path"], cpu_name=t["cpu_name"],
                               gpu_name=t["gpu_name"], memory_speed=t["memory_speed"])
        self.store.set_detected_names(self.sensors.cpu_name, self.sensors.gpu_name)
        self.units = Units()
        self.svc_status: dict | None = None
        self.device = None
        self.device_access = False
        self.conn: dict | None = None
        self.adb = "checking…"
        self._conn_busy = False
        self._adb_busy = False
        self._svc_busy = False
        self._due = {"adb": 0.0, "service": 0.0, "log": 0.0}
        self._idle_next = 0.0
        self._first_shot = False
        self._banner_action = None

        # ---------------------------------------------------- pages
        stack = Adw.ViewStack()
        self.monitor = MonitorPage(self)
        stack.add_titled_with_icon(self.monitor, "monitor", "Monitor", "ryuoctl-monitor-symbolic")
        self.status = StatusPage(self)
        self.screen = ScreenPage(self.binder)
        self.widgets = WidgetsPage(self.binder, self.sensors)
        self.lights = LightsPage(self.binder)
        self.media = MediaPage(self.binder)
        self.dash = DashboardPage(self.binder, bool(mediamod.find_adb()))
        self.prefs = Adw.PreferencesDialog(title="Preferences", search_enabled=False)
        self.prefs.add(SensorsPage(self.binder, self.sensors))
        for name, page in (("status", self.status), ("screen", self.screen),
                           ("widgets", self.widgets), ("media", self.media),
                           ("dashboard", self.dash), ("lights", self.lights)):
            stack.add_titled_with_icon(page, name, page.get_title(), page.get_icon_name())
        self.stack = stack

        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        menu = Gtk.Builder.new_from_string("""
<interface>
  <menu id="menu">
    <section>
      <item><attribute name="label">Sensors and Telemetry</attribute>
            <attribute name="action">win.preferences</attribute></item>
      <item><attribute name="label">Open Config Folder</attribute>
            <attribute name="action">app.open-config</attribute></item>
      <item><attribute name="label">About ryuoctl</attribute>
            <attribute name="action">app.about</attribute></item>
    </section>
  </menu>
</interface>""", -1).get_object("menu")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text="Main Menu"))
        self.banner = Adw.Banner(revealed=False)
        self.banner.connect("button-clicked", lambda *_: self._banner_action and
                            self._banner_action())
        self.toasts = Adw.ToastOverlay(child=stack)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.add_top_bar(self.banner)
        view.set_content(self.toasts)
        bar = Adw.ViewSwitcherBar(stack=stack)
        view.add_bottom_bar(bar)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1100sp"))
        bp.add_setter(bar, "reveal", True)
        bp.add_setter(switcher, "visible", False)
        self.add_breakpoint(bp)
        self.set_content(view)

        prefs = Gio.SimpleAction.new("preferences", None)
        prefs.connect("activate", lambda *_: self.prefs.present(self))
        self.add_action(prefs)
        self.store.connect("error", lambda _s, msg: self.toast(msg, 6))
        self.binder.refresh()
        if self.store.broken:
            GLib.idle_add(lambda: self.toast(f"The config file has a problem: {self.store.broken}",
                                             10) and False)
        self.connect("close-request", self._on_close)
        self.connect("notify::is-active", self._use_changed)
        self.connect("map", self._use_changed)
        self.connect("unmap", self._use_changed)
        if self.find_property("suspended"):                  # GTK 4.12+
            self.connect("notify::suspended", self._use_changed)
        stack.connect("notify::visible-child-name", self._use_changed)
        self._tick()
        GLib.timeout_add(1000, self._tick)
        if self.units.available:
            run_async(self.units.upgrade, self._unit_upgraded)
        if shots := os.environ.get("RYUOCTL_GUI_SHOTS"):
            size = os.environ.get("RYUOCTL_GUI_SHOT_SIZE", "")          # e.g. 880x1400
            if "x" in size:
                w, h = (int(v) for v in size.split("x", 1))
                self.set_default_size(w, h)
            delay = int(float(os.environ.get("RYUOCTL_GUI_SHOT_DELAY", "4")) * 1000)
            GLib.timeout_add(delay, self._shots, shots, [p for p in os.environ.get(
                "RYUOCTL_GUI_SHOT_PAGES", "monitor,status,screen,widgets,media,dashboard,lights"
            ).split(",") if p])

    # ------------------------------------------------------------ screenshots
    def _shots(self, out_dir: str, pages: list[str]) -> bool:
        """Save a PNG of each page to out_dir, then quit (docs and testing)."""
        if not pages:
            self.get_application().quit()
            return False
        name = pages[0]
        if self.stack.get_visible_child_name() != name:
            self.stack.set_visible_child_name(name)
            GLib.timeout_add(1200, self._shots, out_dir, pages)
            return False
        from gi.repository import Graphene
        w, h = self.get_width(), self.get_height()
        snap = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(self).snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            tex = self.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
            tex.save_to_png(os.path.join(out_dir, f"{name}.png"))
        GLib.timeout_add(200, self._shots, out_dir, pages[1:])
        return False

    # ------------------------------------------------------------ helpers
    def toast(self, text: str, timeout: int = 4) -> None:
        t = Adw.Toast.new(text)
        t.set_timeout(timeout)
        self.toasts.add_toast(t)

    def _on_close(self, *_):
        self.monitor.stop()
        self.store.flush()
        return False

    def _unit_upgraded(self, changed, err) -> None:
        if err:
            self.toast(f"Could not update the service's unit file: {err}", 6)
        elif changed:
            self.refresh_service()

    # ------------------------------------------------------------ polling
    def _hidden(self) -> bool:
        """Not shown, minimized or on another desktop: nobody can see it."""
        if not self.get_mapped():
            return True
        suspended = getattr(self, "is_suspended", None)       # GTK 4.12+
        return bool(suspended and suspended())

    def _in_use(self) -> bool:
        return self.is_active() and not self._hidden()

    def _use_changed(self, *_) -> None:
        self._idle_next = 0.0
        if self._in_use():
            self._tick()                     # refresh at once on coming back
        else:
            self._update_monitor(runtime.read_state())

    def _update_monitor(self, state: dict | None) -> None:
        if self._hidden() or self.stack.get_visible_child_name() != "monitor":
            self.monitor.hold("hidden")
        elif state and state.get("game") and not self.is_active():
            self.monitor.hold("game")
        else:
            self.monitor.hold(None)

    def _due_now(self, what: str, now: float, every: float) -> bool:
        if now < self._due[what]:
            return False
        self._due[what] = now + every
        return True

    def _tick(self) -> bool:
        now = time.monotonic()
        in_use = self._in_use()
        if not in_use:
            if now < self._idle_next:
                return True
            self._idle_next = now + IDLE_POLL
        devs = find_devices()
        dev = devs[0] if devs else None
        if (dev and dev.hidraw) != (self.device and self.device.hidraw):
            self.conn = None                         # (re)plugged: ask again
        self.device = dev
        self.device_access = bool(dev and os.access(dev.hidraw, os.R_OK | os.W_OK))
        state = runtime.read_state()

        if self.device_access and self.conn is None and not self._conn_busy:
            self._probe_device()
        # adb is a separate program; ask it only while someone looks at the window
        if in_use and not self._adb_busy and self._due_now("adb", now, 5):
            self._adb_busy = True
            run_async(_adb_state, self._adb_done, dev.serial if dev else None)
        if self._due_now("service", now, 3):
            self.refresh_service()
        if self._due_now("log", now, 2):
            self.status.update_log()

        self.status.update_readings(state)
        self.status.update_device(dev, self.device_access, self.conn, self.adb)
        self.status.update_service(state, self.svc_status)
        self.dash.update(state)
        self.lights.update(state)
        self._update_banner(dev, state)
        self._update_monitor(state)
        return True

    def _probe_device(self) -> None:
        self._conn_busy = True

        def done(info, err):
            self._conn_busy = False
            if err:
                self.conn = {}
                return
            self.conn = info or {}
            m = self.conn.get("media")
            if isinstance(m, dict):
                self.media.set_listing({"custom": list(m.get("custom") or []),
                                        "preset": list(m.get("preset") or [])})
        run_async(_conn, done)

    def _adb_done(self, state, err) -> None:
        self._adb_busy = False
        if err:
            state = f"error: {err}"
        if state == "":
            self.adb = "not installed (needed for media uploads, the dashboard and screenshots)"
            problem = "adb was not found."
        elif state == "device":
            self.adb = "connected to the cooler"
            problem = ""
            if not self._first_shot:
                self._first_shot = True
                self.status.refresh_preview()
        else:
            self.adb = f"the cooler is not reachable over adb ({state})"
            problem = f"The cooler is not reachable over adb ({state})."
        self.media.set_adb_state(problem)

    def refresh_service(self) -> None:
        if self._svc_busy:
            return
        self._svc_busy = True

        def done(st, err):
            self._svc_busy = False
            self.svc_status = st if not err else {"available": False, "error": str(err)}
            self.status.update_service(runtime.read_state(), self.svc_status)
        run_async(self.units.status, done)

    # ------------------------------------------------------------ banner
    def _update_banner(self, dev, state) -> None:
        title, button, action = "", None, None
        if not dev:
            title = ("No Ryuo IV screen found. Is the cooler's USB cable connected "
                     "to a motherboard header?")
        elif not self.device_access:
            title = "No permission to talk to the cooler. Install the udev rule once."
            button, action = "Show How", self._show_udev
        elif state is None and self.svc_status and self.svc_status.get("available"):
            title = "The background service is off, so the screen shows the ASUS standby clip."
            button, action = "Turn On", lambda: self.status.switch.set_active(True)
        if title:
            self.banner.set_title(title)
            self.banner.set_button_label(button)
            self._banner_action = action
        self.banner.set_revealed(bool(title))

    def _show_udev(self) -> None:
        dlg = Adw.AlertDialog(
            heading="Allow access to the cooler",
            body="Run these commands once in a terminal on this PC (Konsole). They let "
                 "the logged-in user talk to the cooler without root. On SteamOS, set a "
                 "password with `passwd` first if you have never used sudo.")
        tv = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.CHAR,
                          top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        tv.get_buffer().set_text(UDEV_COMMANDS)
        tv.add_css_class("card")
        dlg.set_extra_child(tv)
        dlg.add_response("copy", "Copy Commands")
        dlg.add_response("close", "Close")
        dlg.set_default_response("close")

        def resp(_d, r):
            if r == "copy":
                Gdk.Display.get_default().get_clipboard().set(UDEV_COMMANDS)
                self.toast("Copied")
        dlg.connect("response", resp)
        dlg.present(self)
