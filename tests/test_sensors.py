# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path

from ryuoctl.sensors import Sensors

from .helpers import link, write

PCI_IDS = """1002  Advanced Micro Devices, Inc. [AMD/ATI]
\t13c0  Granite Ridge [Radeon Graphics]
\t7550  Navi 48 [Radeon RX 9070/9070 XT/9070 GRE]
10de  NVIDIA Corporation
"""


def hwmon(root, n, name, files, device=None):
    h = root / f"sys/devices/hw/hwmon{n}"
    write(h / "name", name)
    for k, v in files.items():
        write(h / k, str(v))
    link(root / f"sys/class/hwmon/hwmon{n}", h)
    if device is not None:
        link(device / "hwmon" / f"hwmon{n}", h)
    return h


def amd_gpu(root, card, dev_id, vram, pci):
    dev = root / f"sys/devices/pci/{pci}"
    write(dev / "vendor", "0x1002")
    write(dev / "device", dev_id)
    write(dev / "mem_info_vram_total", str(vram))
    write(dev / "gpu_busy_percent", "37")
    write(dev / "mem_info_vram_used", str(4 * 1024 ** 3))
    link(root / f"sys/class/drm/{card}/device", dev)
    return dev


class FakeAmdBox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = Path(self.tmp.name)
        write(r / "proc/cpuinfo", "model name\t: AMD Ryzen 9 9950X3D 16-Core Processor\n")
        write(r / "proc/stat", "cpu  100 0 100 800 0 0 0 0 0 0\n"
                               "cpu0 50 0 50 400 0 0 0 0 0 0\ncpu1 50 0 50 400 0 0 0 0 0 0\n")
        write(r / "proc/uptime", "112233.45 900000.00\n")
        write(r / "proc/meminfo", "MemTotal: 65536000 kB\nMemAvailable: 49152000 kB\n")
        write(r / "proc/net/dev", "h1\nh2\n  lo: 999 0 0 0 0 0 0 0 999 0\n eth0: 1024 0 0 0 0 0 0 0 2048 0\n")
        write(r / "usr/share/hwdata/pci.ids", PCI_IDS)
        hwmon(r, 0, "k10temp", {"temp1_input": 55125, "temp1_label": "Tctl",
                                "temp3_input": 48000, "temp3_label": "Tccd1",
                                "temp4_input": 51900, "temp4_label": "Tccd2"})
        igpu = amd_gpu(r, "card1", "0x13c0", 512 * 1024 ** 2, "0000:7d:00.0")
        hwmon(r, 1, "amdgpu", {"temp1_input": 40000, "temp1_label": "edge"}, igpu)
        dgpu = amd_gpu(r, "card0", "0x7550", 16 * 1024 ** 3, "0000:03:00.0")
        hwmon(r, 2, "amdgpu", {"temp1_input": 50000, "temp1_label": "edge",
                               "temp2_input": 61000, "temp2_label": "junction",
                               "power1_average": 213000000, "freq1_input": 2450000000,
                               "freq1_label": "sclk", "in0_input": 1050, "in0_label": "vddgfx",
                               "fan1_input": 1200, "power1_cap": 304000000}, dgpu)
        hwmon(r, 3, "nct6799", {"fan1_input": 900, "fan1_label": "CPU", "fan2_input": 2900,
                                "temp1_input": 33000, "temp1_label": "SYSTIN"})
        hwmon(r, 4, "spd5118", {"temp1_input": 36250})
        self.s = Sensors(r, use_nvidia_smi=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_identity(self):
        self.assertEqual(self.s.cpu_name, "AMD Ryzen 9 9950X3D")
        self.assertEqual(self.s.gpu.vendor, "amd")
        self.assertTrue(self.s.gpu.discrete)
        self.assertEqual(self.s.gpu_name, "AMD Radeon RX 9070/9070 XT/9070 GRE")

    def test_cpu(self):
        self.s.cpu()
        write(self.root / "proc/stat", "cpu  150 0 150 900 0 0 0 0 0 0\n")
        c = self.s.cpu()
        self.assertEqual(c["usage"], 50)
        self.assertEqual(c["temperature"], 52)          # hottest CCD
        self.assertEqual(c["temperaturePackage"], 55)   # Tctl

    def test_discrete_gpu_not_igpu(self):
        g = self.s.gpu_stats()
        self.assertEqual(g, {"hasDedicated": True, "load": 37, "temperature": 61, "fan": 1200,
                             "speed": 2450, "power": 213, "voltage": 1.05})

    def test_memory_board_fans(self):
        m = self.s.memory()
        self.assertEqual((m["total"], m["used"], m["load"], m["temperature"]), (64000, 16000, 25, 36))
        self.assertEqual(self.s.motherboard()["temperature"], 33)
        names = {f["name"]: f["value"] for f in self.s.fans()}
        self.assertEqual(names, {"CPU": 900, "nct6799 fan2": 2900})   # GPU fan not duplicated

    def test_dimm_temperature_is_read_at_most_every_slow_ttl(self):
        self.assertEqual(self.s.memory()["temperature"], 36)
        dimm = next(self.root.glob("sys/class/hwmon/hwmon4/temp1_input"))
        write(dimm.resolve(), "41000")
        self.assertEqual(self.s.memory()["temperature"], 36)      # cached: an SMBus read is slow
        self.s.slow_ttl = 0
        self.assertEqual(self.s.memory()["temperature"], 41)

    def test_sample_has_every_key_the_device_expects(self):
        s = self.s.sample()
        self.assertEqual(set(s), {"network", "memory", "cpu", "gpu", "disk", "fans",
                                  "motherboard", "timestamp"})
        self.assertEqual(set(s["cpu"]), {"load", "temperature", "temperaturePackage",
                                         "speedAverage", "power", "voltage", "usage"})

    def test_dashboard_extras(self):
        self.s.cores()
        write(self.root / "proc/stat", "cpu  150 0 150 900 0 0 0 0 0 0\n"
                                       "cpu0 100 0 100 400 0 0 0 0 0 0\ncpu1 50 0 50 500 0 0 0 0 0 0\n")
        self.assertEqual(self.s.cores(), [100, 0])
        self.assertEqual(self.s.gpu_extra(), {"vramUsed": 4096, "vramTotal": 16384, "gpuPowerCap": 304})
        self.assertEqual(self.s.uptime(), 112233)

    def test_memory_detail_for_the_monitor(self):
        write(self.root / "proc/meminfo",
              "MemTotal: 65536000 kB\nMemFree: 8192000 kB\nMemAvailable: 49152000 kB\n"
              "Cached: 20480000 kB\nSReclaimable: 2048000 kB\nShmem: 1024000 kB\n"
              "SwapTotal: 8192000 kB\nSwapFree: 7168000 kB\n")
        m = self.s.memory_detail()
        self.assertEqual(m, {"total": 64000, "used": 16000, "available": 48000,
                             "cached": 21000, "swap_total": 8000, "swap_used": 1000})
        self.assertEqual(self.s.memory()["used"], m["used"])     # same figure as the screen gets

    def test_gpu_none(self):
        self.assertIsNone(Sensors(self.root, gpu="none").gpu)


if __name__ == "__main__":
    unittest.main()
