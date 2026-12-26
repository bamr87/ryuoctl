# SPDX-License-Identifier: GPL-3.0-or-later
"""Set the colour of the cooler's fans through the motherboard's AURA controller.

The fans' LEDs are not wired to the cooler's USB device (device.py): their
cable goes to an RGB header on the motherboard, and an ASUS AURA controller
drives it. This module talks to that controller over hidraw.

What it may send is deliberately tiny. Two packets, both tested on hardware:

    EC 35 <channel> 00 00 01             put the channel in static mode
    EC 36 <mask hi> <mask lo> 00 RGB...  the colour of each LED in the mask

There is no raw write path and no save command (EC 3F), so the lighting stored
on the board never changes: a full power-off brings it back.

Only controllers in TESTED are used on their own. The others in FAMILY take
the same packets according to OpenRGB's source, but nobody has tried them with
ryuoctl, so the user has to name one in `lights.controller`. The vendor id
alone is never enough: 0b05 is on keyboards, mice and the cooler's own screen.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

from .device import SYSFS_HIDRAW

TESTED = ("0b05:1bed",)                 # ROG Crosshair X870E Dark Hero, firmware AULA3-AR36-0106
FAMILY = ("0b05:18f3", "0b05:1939", "0b05:19af", "0b05:1aa6", "0b05:1bed")

REPORT_ID = 0xEC
REPORT_LEN = 65                         # with the report id
MODE_STATIC = 0x01
MAX_CHANNEL = 7
MAX_LEDS = 16                           # the colour packet has a 16-bit LED mask
RETRY = 5.0                             # seconds between attempts to open the controller


class AuraError(Exception):
    pass


@dataclass(frozen=True)
class AuraInfo:
    hidraw: str
    usb_id: str
    name: str


def static_packet(channel: int) -> bytes:
    if not 0 <= channel <= MAX_CHANNEL:
        raise ValueError(f"channel must be 0-{MAX_CHANNEL}")
    return bytes((REPORT_ID, 0x35, channel, 0, 0, MODE_STATIC)).ljust(REPORT_LEN, b"\0")


def color_packet(rgb: tuple[int, int, int], leds: int = 1) -> bytes:
    """One colour on the first `leds` LEDs."""
    if not 1 <= leds <= MAX_LEDS:
        raise ValueError(f"leds must be 1-{MAX_LEDS}")
    mask = (1 << leds) - 1
    return (bytes((REPORT_ID, 0x36, mask >> 8, mask & 0xFF, 0)) + bytes(rgb) * leds
            ).ljust(REPORT_LEN, b"\0")


def find_controllers(sysfs: Path = SYSFS_HIDRAW, dev_root: str = "/dev") -> list[AuraInfo]:
    """Every AURA motherboard controller, tested or not."""
    found = []
    for node in sorted(sysfs.glob("hidraw*")):
        try:
            uevent = (node / "device" / "uevent").read_text()
            descriptor = (node / "device" / "report_descriptor").read_bytes()
        except OSError:
            continue                    # unplugged while we looked, or not a HID node
        fields = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
        try:
            bus, vid, pid = (int(x, 16) for x in fields.get("HID_ID", "").split(":"))
        except ValueError:
            continue
        usb_id = f"{vid:04x}:{pid:04x}"
        # a device can have several HID interfaces; the one we want declares report EC
        if bus == 0x03 and usb_id in FAMILY and bytes((0x85, REPORT_ID)) in descriptor:
            found.append(AuraInfo(f"{dev_root}/{node.name}", usb_id, fields.get("HID_NAME", "")))
    return found


def pick(controllers: list[AuraInfo], want: str = "auto") -> AuraInfo:
    """The controller to use, or AuraError saying why there is none."""
    allowed = TESTED if want == "auto" else (want,)
    for c in controllers:
        if c.usb_id in allowed:
            return c
    if want == "auto" and controllers:
        ids = ", ".join(c.usb_id for c in controllers)
        raise AuraError(f"found AURA controller {ids}, which ryuoctl has not been tested with; "
                        f"to try it, set lights.controller to that id")
    raise AuraError("no AURA controller found" if want == "auto" else
                    f"AURA controller {want} not found")


class Aura:
    """One channel of the controller. Reopens by itself after an unplug or an error."""

    def __init__(self, controller: str = "auto", channel: int = 0, leds: int = 1, *,
                 find=find_controllers, clock=time.monotonic):
        self.controller, self.channel, self.leds = controller, channel, leds
        self.info: AuraInfo | None = None
        self.error = ""                 # why the last attempt failed; "" while it works
        self._find, self._clock = find, clock
        self._fd: int | None = None
        self._retry_at = 0.0

    @property
    def connected(self) -> bool:
        return self._fd is not None

    def _write(self, packet: bytes) -> None:
        if os.write(self._fd, packet) != len(packet):
            raise OSError("short write")

    def _open(self) -> bool:
        now = self._clock()
        if now < self._retry_at:
            return False
        self._retry_at = now + RETRY
        try:
            info = pick(self._find(), self.controller)
            self._fd = os.open(info.hidraw, os.O_RDWR | os.O_CLOEXEC)
            self._write(static_packet(self.channel))
        except PermissionError:
            self._fail(f"no permission to open {info.hidraw}; install the udev rule "
                       f"(`ryuoctl udev-rule`)")
            return False
        except (AuraError, OSError) as e:
            self._fail(str(e))
            return False
        self.info, self.error = info, ""
        return True

    def _fail(self, why: str) -> None:
        self.close()
        self.error = why

    def show(self, rgb: tuple[int, int, int]) -> bool:
        """Set the colour. False (with `error` set) if the controller can't be reached."""
        if self._fd is None and not self._open():
            return False
        try:
            self._write(color_packet(rgb, self.leds))
        except OSError as e:
            self._fail(f"write failed: {e}")
            return False
        return True

    def reset(self) -> None:
        """Forget the open device, so the next colour sets the mode again (after a suspend)."""
        self.close()
        self._retry_at = 0.0

    def close(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)
        self.info = None
