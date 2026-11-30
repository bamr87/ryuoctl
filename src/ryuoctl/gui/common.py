# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers shared by the app's pages."""

from __future__ import annotations

import threading

from gi.repository import Adw, Gdk, GLib, Gtk


def run_async(fn, on_done, *args) -> None:
    """Run fn(*args) on a worker thread; call on_done(result, error) on the main loop."""
    def work():
        try:
            res, err = fn(*args), None
        except Exception as e:  # noqa: BLE001 -- reported to the UI, never swallowed
            res, err = None, e
        GLib.idle_add(lambda: (on_done(res, err), False)[1])
    threading.Thread(target=work, daemon=True).start()


# ------------------------------------------------------------ colours
def hex_to_rgba(value: str) -> Gdk.RGBA:
    """'#RRGGBB' or the device's '#AARRGGBB' -> Gdk.RGBA."""
    rgba = Gdk.RGBA()
    v = value.lstrip("#")
    if len(v) == 8:                       # alpha first on the device
        a, v = int(v[:2], 16) / 255, v[2:]
    else:
        a = 1.0
    if not rgba.parse("#" + v):
        rgba.parse("#ffffff")
    rgba.alpha = a
    return rgba


def rgba_to_hex(rgba: Gdk.RGBA) -> str:
    r, g, b = (max(0, min(255, round(x * 255))) for x in (rgba.red, rgba.green, rgba.blue))
    a = max(0, min(255, round(rgba.alpha * 255)))
    rgb = f"{r:02X}{g:02X}{b:02X}"
    return f"#{rgb}" if a == 255 else f"#{a:02X}{rgb}"


def color_button(alpha: bool = False) -> Gtk.ColorDialogButton:
    dialog = Gtk.ColorDialog(with_alpha=alpha, modal=True)
    btn = Gtk.ColorDialogButton(dialog=dialog, valign=Gtk.Align.CENTER)
    return btn


def bind_color(binder, button: Gtk.ColorDialogButton, section: str, key: str) -> None:
    def changed(b, _p):
        if not binder.updating:
            binder.store.set(section, key, rgba_to_hex(b.get_rgba()))
    button.connect("notify::rgba", changed)
    binder.on_refresh(lambda c: c[section][key] and button.set_rgba(hex_to_rgba(c[section][key])))


# ------------------------------------------------------------ widgets
def action_row(title: str, subtitle: str = "", *suffixes, activatable=None) -> Adw.ActionRow:
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    for s in suffixes:
        row.add_suffix(s)
    if activatable is not None:
        row.set_activatable_widget(activatable)
    return row


def icon_button(icon: str, tooltip: str, on_click=None, flat: bool = True) -> Gtk.Button:
    b = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    if flat:
        b.add_css_class("flat")
    if on_click:
        b.connect("clicked", lambda *_: on_click())
    return b


def combo_row(title: str, labels: list[str], subtitle: str = "") -> Adw.ComboRow:
    return Adw.ComboRow(title=title, subtitle=subtitle, model=Gtk.StringList.new(labels))


def spin_row(title: str, lo: float, hi: float, step: float, digits: int = 0,
             subtitle: str = "") -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(lo, hi, step)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_digits(digits)
    return row


def toast(widget: Gtk.Widget, text: str, timeout: int = 4) -> None:
    """Show a toast in the window that holds `widget`."""
    win = widget.get_root()
    overlay = getattr(win, "toasts", None)
    if overlay is not None:
        t = Adw.Toast.new(text)
        t.set_timeout(timeout)
        overlay.add_toast(t)


def fmt_temp(celsius: float | int | None, fahrenheit: bool) -> str:
    if not celsius:
        return "–"
    return f"{celsius * 9 / 5 + 32:.0f} °F" if fahrenheit else f"{celsius:.0f} °C"


class AspectBin(Gtk.Widget):
    """Holds one child at a fixed width:height ratio, as tall as its width allows."""

    def __init__(self, child: Gtk.Widget, ratio: float, natural_width: int = 560):
        super().__init__()
        self.ratio = ratio
        self.natural_width = natural_width
        self.child = child
        child.set_parent(self)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, self.natural_width, -1, -1
        width = for_size if for_size > 0 else self.natural_width
        h = round(width / self.ratio)
        return h, h, -1, -1

    def do_size_allocate(self, width, height, baseline):
        self.child.allocate(width, height, baseline, None)

    def do_dispose(self):
        if self.child is not None:
            self.child.unparent()
            self.child = None
