# SPDX-License-Identifier: GPL-3.0-or-later
"""Fake filesystem trees for hardware-free tests."""
from __future__ import annotations

import os
from pathlib import Path


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def link(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def make_hidraw(root: Path, n: int, vid: int, pid: int, iface: str, name: str = "dev") -> None:
    usb = root / "devices" / f"usb{n}" / f"{n}-1"
    write(usb / "serial", f"SERIAL{n}")
    ifdir = usb / f"{n}-1:1.{int(iface)}"
    write(ifdir / "bInterfaceNumber", iface)
    hid = ifdir / f"0003:{vid:04X}:{pid:04X}.000{n}"
    write(hid / "uevent", f"DRIVER=hid-generic\nHID_ID=0003:{vid:08X}:{pid:08X}\nHID_NAME={name}\n")
    link(root / "class/hidraw" / f"hidraw{n}" / "device", hid)
