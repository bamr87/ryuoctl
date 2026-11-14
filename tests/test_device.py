# SPDX-License-Identifier: GPL-3.0-or-later
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from ryuoctl import proto
from ryuoctl.device import Device, DeviceError, DeviceInfo, find_devices

from .helpers import make_hidraw


class FindDevices(unittest.TestCase):
    def test_matches_product_id_on_interface_zero_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            make_hidraw(root, 1, 0x0B05, 0x19AF, "00", "AURA LED Controller")   # same vendor, wrong product
            make_hidraw(root, 2, 0x0B05, 0x1C76, "01", "adb side")              # wrong interface
            make_hidraw(root, 3, 0x0B05, 0x1C76, "00", "ASUS ROG RYUO IV Standard")
            make_hidraw(root, 4, 0x1C75, 0x1C76, "00", "HID Interface")         # fw 1.0.7 vendor
            make_hidraw(root, 5, 0x1234, 0x1C76, "00", "someone else")          # unknown vendor
            found = find_devices(root / "class/hidraw")
            self.assertEqual([f.hidraw for f in found], ["/dev/hidraw3", "/dev/hidraw4"])
            self.assertEqual(found[0].serial, "SERIAL3")
            self.assertEqual(found[0].usb_id, "0b05:1c76")


class FakeCooler(threading.Thread):
    """Answers every request like the firmware does, after first injecting a
    reply meant for some other client (as hidraw delivers to every handle)."""

    def __init__(self, sock):
        super().__init__(daemon=True)
        self.sock = sock
        self.seen = []

    def run(self):
        while True:
            try:
                data = self.sock.recv(2048)
            except OSError:
                return
            if not data:
                return
            self.assertish(len(data) == 1025 and data[0] == 0)
            frame = data[1:].rstrip(b"\x00")
            body = proto.decode(frame).decode()
            self.seen.append(body.split("\r\n")[0])
            seq = int(proto.reply_ack(body.replace("SeqNumber", "AckNumber")))
            for ack in (seq + 1000, seq + 1):        # a foreign reply first, then ours
                reply = proto.build_body("1 200", '{"ok":%d}' % ack, ack=ack)
                self.sock.send(proto.pad_for_hid(proto.encode(reply)))

    @staticmethod
    def assertish(cond):
        if not cond:
            raise AssertionError("bad report shape")


class DeviceIO(unittest.TestCase):
    def setUp(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.cooler = FakeCooler(b)
        self.cooler.start()
        self.dev = Device.__new__(Device)
        self.dev.info = DeviceInfo("/dev/fake", 0x0B05, 0x1C76, "fake", "/sys/fake")
        self.dev.fd = a.detach()
        self.dev._seq, self.dev._buf, self.dev._last_write = 10, bytearray(), 0.0
        self.dev.last_reply, self.dev.replies = 0.0, 0

    def tearDown(self):
        self.dev.close()
        self.cooler.sock.close()
        self.cooler.join(1)

    def test_request_matches_ack_number(self):
        r = self.dev.request_json(proto.GET, proto.RES_SPEC)
        self.assertEqual(r, {"ok": 12})               # seq 11 -> ack 12, not the foreign 1011
        self.assertEqual(self.cooler.seen, ["GET spec 1"])

    def test_refuses_dangerous_resources(self):
        for res in (proto.RES_UPGRADE, proto.RES_ROTATE, proto.RES_TURBO_PUMP, "transported"):
            with self.assertRaises(DeviceError):
                self.dev.send(proto.POST, res, {})

    def test_oversized_frame_is_refused_before_writing(self):
        with self.assertRaises(ValueError):
            self.dev.send(proto.POST, proto.RES_CONFIG, {"x": "a" * 2000})
        self.assertEqual(self.cooler.seen, [])


if __name__ == "__main__":
    unittest.main()
