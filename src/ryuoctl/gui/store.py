# SPDX-License-Identifier: GPL-3.0-or-later
"""The config file as the app sees it: one dict, validated before every save.

Controls write through ConfigStore.set()/apply(); slider-like controls pass a
delay so a drag becomes one save. The file is watched, so a change made with
the command line (or by hand) shows up in the app, and the app never saves
over a file it could not parse.
"""

from __future__ import annotations

import copy

from gi.repository import Gio, GLib, GObject

from .. import config as cfgmod


class ConfigStore(GObject.Object):
    __gsignals__ = {
        # the config changed under the controls (file edited elsewhere, or a
        # rejected value): every control should show self.cfg again
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # a value was rejected or the file can't be used; the argument says why
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # the file was written
        "saved": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__()
        self.path = cfgmod.config_path()
        self.broken: str | None = None
        self.cpu_name = ""
        self.gpu_name = ""
        self._save_id = 0
        self._reload_id = 0
        self.cfg = self._load_or_defaults()
        gfile = Gio.File.new_for_path(str(self.path))
        try:
            self._monitor = gfile.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self._monitor.connect("changed", self._on_file_changed)
        except GLib.Error:
            self._monitor = None

    # ------------------------------------------------------------ loading
    def _load_or_defaults(self) -> dict:
        try:
            cfg = cfgmod.load(self.path)
            self.broken = None
            return cfg
        except (cfgmod.ConfigError, ValueError, OSError) as e:
            self.broken = str(e)
            return cfgmod.load(self.path.with_name("nonexistent.toml"))

    def set_detected_names(self, cpu: str, gpu: str) -> None:
        self.cpu_name, self.gpu_name = cpu, gpu

    def _on_file_changed(self, _mon, _f, _other, event) -> None:
        if event in (Gio.FileMonitorEvent.CHANGES_DONE_HINT, Gio.FileMonitorEvent.CREATED,
                     Gio.FileMonitorEvent.RENAMED, Gio.FileMonitorEvent.MOVED_IN,
                     Gio.FileMonitorEvent.DELETED, Gio.FileMonitorEvent.CHANGED):
            if self._reload_id:
                GLib.source_remove(self._reload_id)
            self._reload_id = GLib.timeout_add(250, self._reload)

    def _reload(self) -> bool:
        self._reload_id = 0
        if self._save_id:              # our own pending save wins; it will be written next
            return False
        was_broken = self.broken
        try:
            new = cfgmod.load(self.path)
        except (cfgmod.ConfigError, ValueError, OSError) as e:
            self.broken = str(e)
            if self.broken != was_broken:
                self.emit("error", f"The config file has a problem: {e}")
            return False
        self.broken = None
        if new != self.cfg or was_broken:
            self.cfg = new
            self.emit("changed")
        return False

    # ------------------------------------------------------------ saving
    def get(self, section: str, key: str):
        return self.cfg[section][key]

    def copy(self) -> dict:
        return copy.deepcopy(self.cfg)

    def set(self, section: str, key: str, value, delay: int = 0) -> bool:
        if self.cfg[section][key] == value:
            return True
        new = self.copy()
        new[section][key] = value
        return self.apply(new, delay)

    def apply(self, new: dict, delay: int = 0) -> bool:
        """Validate and (after `delay` ms) save. False, with an error emitted, if rejected."""
        if self.broken:
            self.emit("error", f"Fix the config file first ({self.path}): {self.broken}")
            self.emit("changed")
            return False
        try:
            cfgmod.validate(new)
            cfgmod.check_fits(new, new["telemetry"]["cpu_name"] or self.cpu_name,
                              new["telemetry"]["gpu_name"] or self.gpu_name)
        except cfgmod.ConfigError as e:
            self.emit("error", str(e))
            self.emit("changed")
            return False
        self.cfg = new
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(max(0, delay), self._save)
        return True

    def _save(self) -> bool:
        self._save_id = 0
        try:
            cfgmod.save(self.cfg, self.path)
        except (cfgmod.ConfigError, OSError) as e:
            self.emit("error", f"Could not save {self.path}: {e}")
            return False
        self.emit("saved")
        return False

    def flush(self) -> None:
        """Write a pending save now (the window is closing)."""
        if self._save_id:
            GLib.source_remove(self._save_id)
            self._save()


class Binder:
    """Two-way links between simple controls and config keys."""

    def __init__(self, store: ConfigStore):
        self.store = store
        self.updating = False
        self._refreshers: list = []
        store.connect("changed", lambda *_: self.refresh())

    def on_refresh(self, fn) -> None:
        """fn(cfg) runs whenever the controls must show the config again."""
        self._refreshers.append(fn)

    def refresh(self) -> None:
        self.updating = True
        try:
            for fn in self._refreshers:
                fn(self.store.cfg)
        finally:
            self.updating = False

    def _set(self, section, key, value, delay=0):
        if not self.updating:
            self.store.set(section, key, value, delay)

    # ------------------------------------------------------------ control kinds
    def switch(self, row, section: str, key: str, invert: bool = False) -> None:
        row.connect("notify::active",
                    lambda r, _p: self._set(section, key, r.get_active() != invert))
        self.on_refresh(lambda c: row.set_active(bool(c[section][key]) != invert))

    def spin(self, row, section: str, key: str, cast=int, delay: int = 400) -> None:
        row.connect("notify::value",
                    lambda r, _p: self._set(section, key, cast(round(r.get_value(), 3)), delay))
        self.on_refresh(lambda c: row.set_value(float(c[section][key])))

    def scale(self, scale, section: str, key: str, delay: int = 250) -> None:
        scale.connect("value-changed",
                      lambda s: self._set(section, key, int(round(s.get_value())), delay))
        self.on_refresh(lambda c: scale.set_value(float(c[section][key])))

    def combo(self, row, section: str, key: str, values: list) -> None:
        def changed(r, _p):
            i = r.get_selected()
            if 0 <= i < len(values):
                self._set(section, key, values[i])
        row.connect("notify::selected", changed)
        self.on_refresh(lambda c: row.set_selected(
            values.index(c[section][key]) if c[section][key] in values else 0))

    def entry(self, row, section: str, key: str) -> None:
        """An Adw.EntryRow with an apply button; saves on apply."""
        row.connect("apply", lambda r: self._set(section, key, r.get_text().strip()))
        self.on_refresh(lambda c: row.set_text(str(c[section][key])))
