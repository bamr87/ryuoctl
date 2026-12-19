# SPDX-License-Identifier: GPL-3.0-or-later
"""The background service, managed through the systemd user manager's D-Bus API.

The screen needs a frame every second or it falls back to the ASUS standby
clip, so something has to run all the time, in Desktop Mode and Game Mode
alike. SteamOS's Game Mode does not process XDG autostart entries, so a
systemd user unit (WantedBy=default.target) is the one thing that runs in both.

Inside the Flatpak the app owns `ryuoctl-flatpak.service`, which starts the
service with `flatpak run`; the command line install owns `ryuoctl.service`.
Either can drive the screen; the shared lock in $XDG_RUNTIME_DIR/ryuoctl/
keeps them from doing it at the same time. The Flatpak needs
--talk-name=org.freedesktop.systemd1 and xdg-config/systemd/user for this.
"""

from __future__ import annotations

import os
from pathlib import Path

from gi.repository import Gio, GLib

from .. import runtime
from ..cli import FLATPAK_UNIT, FLATPAK_UNIT_TEXT, UNIT_TEMPLATE, _exec_start

BUS = "org.freedesktop.systemd1"
PATH = "/org/freedesktop/systemd1"
MANAGER = "org.freedesktop.systemd1.Manager"
CLI_UNIT = "ryuoctl.service"


class ServiceError(Exception):
    pass


def _unit_dir() -> Path:
    if runtime.in_flatpak():
        base = os.environ.get("HOST_XDG_CONFIG_HOME") or str(Path.home() / ".config")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


class Units:
    """This install's unit ('mine') and the other install's unit ('other')."""

    def __init__(self):
        flatpak = runtime.in_flatpak()
        self.mine = FLATPAK_UNIT if flatpak else CLI_UNIT
        self.other = CLI_UNIT if flatpak else FLATPAK_UNIT
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            self.bus = None
        self.error = ""
        self.available = self._probe()

    # ------------------------------------------------------------ D-Bus
    def _call(self, method: str, args: GLib.Variant | None = None, *,
              iface: str = MANAGER, path: str = PATH, timeout: int = 10000):
        if not self.bus:
            raise ServiceError("no session bus")
        try:
            r = self.bus.call_sync(BUS, path, iface, method, args, None,
                                   Gio.DBusCallFlags.NONE, timeout, None)
        except GLib.Error as e:
            raise ServiceError(e.message) from e
        return r.unpack() if r is not None else ()

    def _probe(self) -> bool:
        try:
            self._call("Get", GLib.Variant("(ss)", (MANAGER, "Version")),
                       iface="org.freedesktop.DBus.Properties")
            return True
        except ServiceError as e:
            self.error = str(e)
            return False

    def file_state(self, unit: str) -> str:
        """'enabled', 'disabled', ... or '' when the unit file does not exist."""
        try:
            return self._call("GetUnitFileState", GLib.Variant("(s)", (unit,)))[0]
        except ServiceError:
            return ""

    def active_state(self, unit: str) -> str:
        """'active', 'activating', 'inactive', 'failed', ... ('' if unknown)."""
        try:
            path = self._call("LoadUnit", GLib.Variant("(s)", (unit,)))[0]
            return self._call("Get", GLib.Variant("(ss)", ("org.freedesktop.systemd1.Unit",
                                                           "ActiveState")),
                              iface="org.freedesktop.DBus.Properties", path=path)[0]
        except ServiceError:
            return ""

    def status(self) -> dict:
        """One snapshot for the UI (call off the main thread)."""
        if not self.available:
            return {"available": False, "error": self.error}
        return {
            "available": True,
            "mine": self.mine, "mine_file": self.file_state(self.mine),
            "mine_active": self.active_state(self.mine),
            "other": self.other, "other_file": self.file_state(self.other),
            "other_active": self.active_state(self.other),
        }

    # ------------------------------------------------------------ actions
    def _unit_text(self) -> str:
        if runtime.in_flatpak():
            return FLATPAK_UNIT_TEXT
        return UNIT_TEMPLATE.format(exec_start=_exec_start())

    def enable(self, stop_other: bool = False) -> None:
        """Install, enable and start this install's unit."""
        if stop_other:
            self.disable(self.other, remove=False)
        d = _unit_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / (self.mine + ".tmp")
            tmp.write_text(self._unit_text())
            os.replace(tmp, d / self.mine)
        except OSError as e:
            raise ServiceError(f"could not write {d / self.mine}: {e}") from e
        self._call("EnableUnitFiles", GLib.Variant("(asbb)", ([self.mine], False, True)))
        self._call("Reload")
        self._call("RestartUnit", GLib.Variant("(ss)", (self.mine, "replace")))

    def upgrade(self) -> bool:
        """Rewrite this install's unit file if an older version wrote it.

        The new text applies from the service's next start; nothing restarts
        here. Returns whether the file changed.
        """
        f = _unit_dir() / self.mine
        try:
            current = f.read_text()
        except OSError:
            return False                           # not installed: nothing to upgrade
        want = self._unit_text()
        if current == want:
            return False
        try:
            tmp = f.with_name(f.name + ".tmp")
            tmp.write_text(want)
            os.replace(tmp, f)
        except OSError as e:
            raise ServiceError(f"could not update {f}: {e}") from e
        self._call("Reload")
        return True

    def disable(self, unit: str | None = None, remove: bool = True) -> None:
        """Stop and disable a unit; remove its file if it is this install's."""
        unit = unit or self.mine
        try:
            self._call("StopUnit", GLib.Variant("(ss)", (unit, "replace")))
        except ServiceError:
            pass                                   # not loaded / not running
        if self.file_state(unit):
            self._call("DisableUnitFiles", GLib.Variant("(asb)", ([unit], False)))
        if remove and unit == self.mine:
            try:
                (_unit_dir() / unit).unlink()
            except OSError:
                pass
        self._call("Reload")

    def restart(self, unit: str) -> None:
        self._call("RestartUnit", GLib.Variant("(ss)", (unit, "replace")))
