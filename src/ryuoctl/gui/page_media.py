# SPDX-License-Identifier: GPL-3.0-or-later
"""Media page: upload images and videos, edit the playlists, delete files."""

from __future__ import annotations

import shutil
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import media as mediamod
from .. import proto
from ..device import Device, find_devices
from .common import action_row, combo_row, icon_button, run_async, toast

PLAY_LABELS = ["Repeat the first item", "Shuffle", "Play all in order"]
MIME = ["image/png", "image/jpeg", "image/webp", "image/bmp", "image/gif", "video/*"]


def _list_media() -> dict:
    devs = find_devices()
    if not devs:
        raise mediamod.MediaError("the cooler is not connected")
    with Device(devs[0]) as dev:
        info = dev.conn()
    m = info.get("media") or {}
    return {"custom": list(m.get("custom") or []), "preset": list(m.get("preset") or [])}


def _delete_media(names: list[str]) -> None:
    for n in names:
        proto.check_media_name(n)
    devs = find_devices()
    if not devs:
        raise mediamod.MediaError("the cooler is not connected")
    with Device(devs[0]) as dev:
        dev.request(proto.POST, proto.RES_MEDIA_DELETE, proto.media_delete_payload(include=names))


class Playlist(Adw.PreferencesGroup):
    """One zone's playlist: ordered names plus its play mode."""

    def __init__(self, page, key: str, mode_key: str, title: str):
        super().__init__(title=title)
        self.page, self.key, self.mode_key = page, key, mode_key
        self.mode = combo_row("Play", PLAY_LABELS,
                              subtitle="Stills stay up for 7 s before the next item")
        self.mode.connect("notify::selected", self._mode_changed)
        self.add(self.mode)
        self._rows: list[Gtk.Widget] = []

    def refresh(self, cfg) -> None:
        names = cfg["screen"][self.key]
        for w in self._rows:
            self.remove(w)
        self._rows = []
        if not names:
            row = action_row("Empty", "A black background behind the widgets")
            self.add(row)
            self._rows.append(row)
        for i, n in enumerate(names):
            box = Gtk.Box(spacing=0)
            up = icon_button("go-up-symbolic", "Move up", lambda i=i: self._move(i, -1))
            down = icon_button("go-down-symbolic", "Move down", lambda i=i: self._move(i, 1))
            up.set_sensitive(i > 0)
            down.set_sensitive(i < len(names) - 1)
            for b in (up, down, icon_button("list-remove-symbolic", "Remove from the playlist",
                                            lambda i=i: self._remove(i))):
                box.append(b)
            row = action_row(n, "", box)
            self.add(row)
            self._rows.append(row)
        self.mode.set_sensitive(bool(names))
        mode = cfg["screen"][self.mode_key]
        self.mode.set_selected(proto.PLAY_MODES.index(mode) if mode in proto.PLAY_MODES else 0)

    def _edit(self, fn) -> None:
        new = self.page.store.copy()
        s = new["screen"]
        s[self.key] = fn(list(s[self.key]))
        if not s[self.key]:
            s[self.mode_key] = proto.PLAY_SINGLE   # Random/Cycle with nothing black-screens it
        if self.page.store.apply(new):
            self.page.binder.refresh()

    def _move(self, i: int, d: int) -> None:
        def fn(names):
            j = i + d
            if 0 <= j < len(names):
                names[i], names[j] = names[j], names[i]
            return names
        self._edit(fn)

    def _remove(self, i: int) -> None:
        self._edit(lambda names: names[:i] + names[i + 1:])

    def _mode_changed(self, row, _p) -> None:
        if self.page.binder.updating:
            return
        i = row.get_selected()
        if 0 <= i < len(proto.PLAY_MODES):
            self.page.store.set("screen", self.mode_key, proto.PLAY_MODES[i])


class MediaPage(Adw.PreferencesPage):
    def __init__(self, binder):
        super().__init__(title="Media", icon_name="folder-pictures-symbolic")
        self.binder = binder
        self.store = binder.store
        self.listing: dict | None = None
        self._busy = False

        # ---------------------------------------------------- upload
        g = Adw.PreferencesGroup(
            title="Upload",
            description="Images (PNG, JPEG, WebP, BMP), GIFs and videos. Videos are "
                        "converted to HEVC at the panel's resolution first, which can take "
                        "a while for long clips.")
        self.add(g)
        self.zone = combo_row("Put it in", ["Main area", "Side strip (split layout)"])
        g.add(self.zone)
        self.after = combo_row("After uploading", ["Show it now",
                                                   "Add to the playlist",
                                                   "Only upload"],
                               subtitle="Show it now replaces the playlist")
        g.add(self.after)
        self.choose = Gtk.Button(label="Choose Files…", valign=Gtk.Align.CENTER)
        self.choose.add_css_class("suggested-action")
        self.choose.connect("clicked", self._choose)
        g.add(action_row("Files", "Pick one or more", self.choose))
        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True)
        self.progress.set_size_request(160, -1)
        self.progress_row = action_row("Uploading", "", self.progress)
        self.progress_row.set_visible(False)
        g.add(self.progress_row)
        self.adb_problem = action_row("Uploading needs adb", "")
        self.adb_problem.add_css_class("error")
        self.adb_problem.set_visible(False)
        g.add(self.adb_problem)

        # ---------------------------------------------------- playlists
        self.zone1 = Playlist(self, "media", "play_mode", "Main area playlist")
        self.add(self.zone1)
        self.zone2 = Playlist(self, "media2", "play_mode2", "Side strip playlist")
        self.add(self.zone2)

        # ---------------------------------------------------- on the cooler
        self.files = Adw.PreferencesGroup(title="On the cooler",
                                          description="Files in /sdcard/pcMedia")
        hdr = Gtk.Box(spacing=6)
        self.spinner = Adw.Spinner(visible=False)
        hdr.append(self.spinner)
        hdr.append(icon_button("view-refresh-symbolic", "Refresh the list", self.refresh_listing))
        self.files.set_header_suffix(hdr)
        self.add(self.files)
        self._file_rows: list[Gtk.Widget] = []

        binder.on_refresh(self._refresh)
        self.connect("map", lambda *_: self.listing is None and self.refresh_listing())

    # ------------------------------------------------------------ state
    def _refresh(self, cfg) -> None:
        split = cfg["screen"]["layout"] == "split"
        self.zone2.set_visible(split)
        self.zone1.set_title("Main area playlist" if split else "Playlist")
        self.zone1.refresh(cfg)
        self.zone2.refresh(cfg)
        self._render_listing()

    def set_adb_state(self, problem: str) -> None:
        self.adb_problem.set_visible(bool(problem))
        self.adb_problem.set_subtitle(problem)

    # ------------------------------------------------------------ listing
    def refresh_listing(self) -> None:
        self.spinner.set_visible(True)
        run_async(_list_media, self._listed)

    def set_listing(self, listing: dict) -> None:
        self._listed(listing, None)

    def _listed(self, res, err) -> None:
        self.spinner.set_visible(False)
        if err:
            self.listing = {"error": str(err)}
        else:
            self.listing = res
        self._render_listing()

    def _render_listing(self) -> None:
        for w in self._file_rows:
            self.files.remove(w)
        self._file_rows = []
        lst = self.listing
        if lst is None:
            rows = [action_row("Loading…")]
        elif "error" in lst:
            rows = [action_row("Could not list the files", lst["error"])]
        else:
            s = self.store.cfg["screen"]
            rows = []
            for name in lst["custom"] + lst["preset"]:
                preset = name in lst["preset"]
                where = []
                if name in s["media"]:
                    where.append("in the playlist" if s["layout"] == "full" else "in the main area")
                if name in s["media2"] and s["layout"] == "split":
                    where.append("in the side strip")
                sub = ", ".join(where)
                if preset:
                    sub = "ASUS preset" + (f", {sub}" if sub else "")
                box = Gtk.Box()
                box.append(icon_button("media-playback-start-symbolic", "Show only this now",
                                       lambda n=name: self._show(n)))
                box.append(icon_button("list-add-symbolic", "Add to the end of the playlist",
                                       lambda n=name: self._append(n)))
                if not preset:
                    box.append(icon_button("user-trash-symbolic", "Delete from the cooler",
                                           lambda n=name: self._confirm_delete(n)))
                rows.append(action_row(name, sub, box))
            if not rows:
                rows = [action_row("Nothing uploaded yet")]
        for r in rows:
            self.files.add(r)
            self._file_rows.append(r)

    def _zone_keys(self) -> tuple[str, str, int]:
        z = self.zone.get_selected() + 1
        return ("media", "play_mode", z) if z == 1 else ("media2", "play_mode2", z)

    def _show(self, name: str) -> None:
        new = self.store.copy()
        new["screen"]["media"] = [name]
        new["screen"]["play_mode"] = proto.PLAY_SINGLE
        if self.store.apply(new):
            self.binder.refresh()
            toast(self, f"Showing {name}")

    def _append(self, name: str) -> None:
        new = self.store.copy()
        if name not in new["screen"]["media"]:
            new["screen"]["media"].append(name)
        if self.store.apply(new):
            self.binder.refresh()

    def _confirm_delete(self, name: str) -> None:
        dlg = Adw.AlertDialog(heading=f"Delete {name}?",
                              body="It is removed from the cooler and from any playlist.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.connect("response", lambda _d, r: r == "delete" and self._delete(name))
        dlg.present(self)

    def _delete(self, name: str) -> None:
        self.spinner.set_visible(True)

        def done(_res, err):
            self.spinner.set_visible(False)
            if err:
                toast(self, f"Could not delete {name}: {err}")
                return
            new = self.store.copy()
            s = new["screen"]
            for key, mode in (("media", "play_mode"), ("media2", "play_mode2")):
                s[key] = [n for n in s[key] if n != name]
                if not s[key]:
                    s[mode] = proto.PLAY_SINGLE
            if new != self.store.cfg and self.store.apply(new):
                self.binder.refresh()
            toast(self, f"Deleted {name}")
            self.refresh_listing()
        run_async(_delete_media, done, [name])

    # ------------------------------------------------------------ upload
    def _choose(self, *_):
        filt = Gtk.FileFilter(name="Images and videos")
        for m in MIME:
            filt.add_mime_type(m)
        for ext in sorted(mediamod.VIDEO_EXT | mediamod.STILL_EXT | mediamod.GIF_EXT):
            filt.add_suffix(ext.lstrip("."))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dlg = Gtk.FileDialog(title="Upload to the cooler", filters=filters, default_filter=filt)
        dlg.open_multiple(self.get_root(), None, self._chosen)

    def _chosen(self, dlg, result) -> None:
        try:
            files = dlg.open_multiple_finish(result)
        except GLib.Error:
            return                                   # cancelled
        paths = [Path(f.get_path()) for f in files if f.get_path()]
        if paths:
            self._upload(paths)

    def _upload(self, paths: list[Path]) -> None:
        if self._busy:
            return
        cfg = self.store.cfg
        key, mode_key, zone = self._zone_keys()
        target = "full" if cfg["screen"]["layout"] == "full" and zone == 1 else f"zone{zone}"
        after = self.after.get_selected()          # 0 show, 1 append, 2 upload only
        devs = find_devices()
        serial = devs[0].serial if devs else None
        self._busy = True
        self._pulsing = True
        self.choose.set_sensitive(False)
        self.progress_row.set_visible(True)
        self.progress.set_fraction(0)

        def pulse():
            if self._pulsing:
                self.progress.pulse()
            return self._busy
        GLib.timeout_add(150, pulse)

        def report(title: str, sub: str, frac: float | None):
            def ui():
                self.progress_row.set_title(title)
                self.progress_row.set_subtitle(sub)
                self._pulsing = frac is None or frac < 0
                if not self._pulsing:
                    self.progress.set_fraction(frac)
                return False
            GLib.idle_add(ui)

        def work():
            names = []
            for n, src in enumerate(paths, 1):
                count = f" ({n} of {len(paths)})" if len(paths) > 1 else ""
                is_video = src.suffix.lower() in mediamod.VIDEO_EXT
                report(f"Preparing {src.name}{count}",
                       "Converting the video" if is_video else "", None if is_video else 0)
                local, name = mediamod.prepare(
                    src, target, progress=lambda f: report(
                        f"Converting {src.name}{count}", "Re-encoding to HEVC", f))
                try:
                    report(f"Copying {name}{count}", "Sending to the cooler over adb", None)
                    mediamod.push(local, name, serial, quiet=True)
                finally:
                    if local != src and local.parent.name.startswith("ryuoctl-"):
                        shutil.rmtree(local.parent, ignore_errors=True)
                names.append(name)
            return names

        def done(names, err):
            self._busy = False
            self.choose.set_sensitive(True)
            self.progress_row.set_visible(False)
            if err:
                toast(self, f"Upload failed: {err}", timeout=8)
                return
            if after in (0, 1):
                new = self.store.copy()
                s = new["screen"]
                s[key] = (s[key] if after == 1 else []) + [n for n in names
                                                           if after == 0 or n not in s[key]]
                if zone == 2:
                    s["layout"] = "split"
                if self.store.apply(new):
                    self.binder.refresh()
            toast(self, f"Uploaded {', '.join(names)}")
            self.refresh_listing()

        run_async(work, done)
