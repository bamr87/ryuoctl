# SPDX-License-Identifier: GPL-3.0-or-later
"""ryuoctl's desktop app (GTK 4 + libadwaita).

It is a front end over the same pieces as the command line: it edits
~/.config/ryuoctl/config.toml (the background service applies changes within
a second), reads the service's state from $XDG_RUNTIME_DIR/ryuoctl/, uploads
media over adb, and turns the background service on and off through systemd's
D-Bus API. It never writes to the screen's HID channel except for the same
`conn` handshake `ryuoctl media ls` uses to list files.
"""

from __future__ import annotations

import sys

APP_ID = "io.github.bamr87.Ryuoctl"


def main(argv: list[str] | None = None) -> int:
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gsk", "4.0")
        gi.require_version("Pango", "1.0")
    except (ImportError, ValueError) as e:
        print(f"ryuoctl-gui needs PyGObject with GTK 4 and libadwaita ({e}). "
              f"The Flatpak includes them; the command line `ryuoctl` works without.",
              file=sys.stderr)
        return 1
    from .app import App
    return App().run(sys.argv if argv is None else argv)
