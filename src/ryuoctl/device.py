# SPDX-License-Identifier: GPL-3.0-or-later
"""Talk to the Ryuo IV screen over Linux hidraw, using only the stdlib.

Wire format lives in proto.py (vendored from FoxPodZ's ryuo-iv-screen). This
module does discovery and I/O:

* The device is found through sysfs by USB *product* id 0x1C76 on interface 0.
  The vendor id changes between firmware releases (0B05 / 1C75), and 0B05 alone
  also matches the motherboard's Aura controller, so it is never matched alone.
* Every write goes through proto.request(), which always emits a complete start
  line and headers and refuses frames over one report. A malformed frame can
  crash the cooler's SerialService (PROTOCOL.md section 3), so there is no raw
  write path here on purpose.
* Writes are paced below the device's ~8 replies/s, and replies are matched to
  requests by AckNumber == SeqNumber + 1.
"""

from __future__ import annotations

import errno
import os
import select
import time
from dataclasses import dataclass
from pathlib import Path

from . import proto

SYSFS_HIDRAW = Path("/sys/class/hidraw")

# Resources this tool is allowed to send. Firmware update, rotate, turboPump
# and transport/transported are deliberately absent (see PROTOCOL.md section 4).
ALLOWED = {
    proto.RES_ALL, proto.RES_CONFIG, proto.RES_PRESET, proto.RES_SPEC,
    proto.RES_SYSINFO_DISPLAY, proto.RES_BRIGHTNESS, proto.RES_TEMPERATURE,
    proto.RES_DISCONN, proto.RES_WATERBLOCK_SCREEN, proto.RES_CONN,
    proto.RES_MEDIA_DELETE,
}

MIN_WRITE_INTERVAL = 0.13   # ~7.7 writes/s, under the device's ~8.5 replies/s


class DeviceError(Exception):
    pass


class DeviceGone(DeviceError):
    """The hidraw node went away (unplug, suspend, cooler reboot)."""


class ReplyTimeout(DeviceError):
    pass


@dataclass
class DeviceInfo:
    hidraw: str          # e.g. /dev/hidraw4
    vendor_id: int
    product_id: int
    name: str
    usb_path: str        # sysfs path of the USB device
    serial: str = ""

    @property
    def usb_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def find_devices(sysfs: Path = SYSFS_HIDRAW, dev_root: str = "/dev") -> list[DeviceInfo]:
    """Every Ryuo IV screen HID node on the system (normally zero or one)."""
    found = []
    for node in sorted(sysfs.glob("hidraw*")):
        uevent = _read(node / "device" / "uevent")
        fields = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
        try:
            bus, vid, pid = (int(x, 16) for x in fields.get("HID_ID", "").split(":"))
        except ValueError:
            continue
        if bus != 0x03 or pid != proto.PID or vid not in proto.VIDS:
            continue
        hid_dev = (node / "device").resolve()
        iface = hid_dev.parent                      # .../3-8:1.0
        if _read(iface / "bInterfaceNumber") not in ("00", "0"):
            continue
        usb = iface.parent                          # .../3-8
        found.append(DeviceInfo(
            hidraw=f"{dev_root}/{node.name}",
            vendor_id=vid, product_id=pid,
            name=fields.get("HID_NAME", ""),
            usb_path=str(usb),
            serial=_read(usb / "serial"),
        ))
    return found


class Device:
    """One open handle on the screen's hidraw node."""

    def __init__(self, info: DeviceInfo):
        self.info = info
        try:
            self.fd = os.open(info.hidraw, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        except PermissionError as e:
            raise DeviceError(
                f"no permission to open {info.hidraw}; install the udev rule "
                f"(`ryuoctl udev-rule`) or check that you are logged in locally") from e
        except FileNotFoundError as e:
            raise DeviceGone(str(e)) from e
        self._seq = int(time.time()) % 100000 * 10   # avoid colliding with other clients
        self._buf = bytearray()
        self._last_write = 0.0
        self.last_reply = 0.0      # monotonic time of the last decoded reply
        self.replies = 0

    @classmethod
    def open_first(cls) -> "Device":
        devs = find_devices()
        if not devs:
            raise DeviceGone("no Ryuo IV screen found (USB product id 1c76)")
        return cls(devs[0])

    # ------------------------------------------------------------ lifecycle
    def close(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            finally:
                self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------ I/O
    def _io_error(self, e: OSError) -> DeviceError:
        if e.errno in (errno.ENODEV, errno.EIO, errno.ENOENT, errno.ESHUTDOWN, errno.EPIPE):
            return DeviceGone(f"{self.info.hidraw}: {e.strerror}")
        return DeviceError(f"{self.info.hidraw}: {e}")

    def send(self, method: str, resource: str, payload: dict | None = None) -> int:
        """Write one request without waiting for the reply. Returns its SeqNumber."""
        if resource not in ALLOWED:
            raise DeviceError(f"refusing to send unsupported resource {resource!r}")
        self._seq += 1
        seq = self._seq
        report = proto.request(method, resource, payload, seq=seq)
        wait = self._last_write + MIN_WRITE_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        data = b"\x00" + report          # report id 0: device uses unnumbered reports
        deadline = time.monotonic() + 2.0
        while True:
            try:
                os.write(self.fd, data)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise DeviceError("write timed out (device not reading)")
                select.select([], [self.fd], [], 0.05)
            except OSError as e:
                raise self._io_error(e) from e
        self._last_write = time.monotonic()
        return seq

    def _read_available(self, timeout: float) -> bool:
        """Read whatever reports are waiting (blocking up to `timeout` for the first)."""
        got = False
        r, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
        while r:
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            except OSError as e:
                raise self._io_error(e) from e
            if not chunk:
                break
            self._buf += chunk
            got = True
            r, _, _ = select.select([self.fd], [], [], 0)
        return got

    def _pop_bodies(self):
        while (body := proto.pop_reply(self._buf)) is not None:
            self.last_reply = time.monotonic()
            self.replies += 1
            yield body

    def drain(self) -> list[str]:
        """Consume replies that have already arrived, without blocking."""
        self._read_available(0)
        return list(self._pop_bodies())

    def wait_reply(self, seq: int, timeout: float = 3.0) -> str:
        deadline = time.monotonic() + timeout
        while True:
            for body in self._pop_bodies():
                if proto.is_reply_to(body, seq):
                    return body
            left = deadline - time.monotonic()
            if left <= 0:
                raise ReplyTimeout(f"no reply to request {seq} within {timeout}s")
            self._read_available(min(left, 0.25))

    def request(self, method: str, resource: str, payload: dict | None = None,
                timeout: float = 3.0) -> str:
        """Send and wait for the matching reply body."""
        return self.wait_reply(self.send(method, resource, payload), timeout)

    def request_json(self, method: str, resource: str, payload: dict | None = None,
                     timeout: float = 3.0):
        return proto.reply_json(self.request(method, resource, payload, timeout))

    # ------------------------------------------------------------ helpers
    def ping(self, timeout: float = 2.0) -> bool:
        try:
            self.request(proto.GET, proto.RES_SPEC, timeout=timeout)
            return True
        except ReplyTimeout:
            return False

    def conn(self) -> dict:
        return self.request_json(proto.POST, proto.RES_CONN, timeout=5.0) or {}
