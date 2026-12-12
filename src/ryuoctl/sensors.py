# SPDX-License-Identifier: GPL-3.0-or-later
"""Host telemetry for the screen, read from sysfs/procfs with the stdlib only.

Vendor-neutral: AMD (amdgpu, k10temp, zenpower), Intel (coretemp, i915/xe)
and NVIDIA (nvidia-smi, if installed). Every reading is optional; anything
that can't be read is sent as 0, which is what ASUS's own software does.

`root` lets tests point the whole module at a fake filesystem tree.

Cost matters: the service samples every second for as long as the PC is on,
games included. So file lookups (globs, labels) happen once, and the two slow
sensors are read at most every `slow_ttl` seconds: DIMM temperatures
(spd5118/jc42 sit on the SMBus, ~2 ms per DIMM) and the NVMe temperature (an
admin command to the drive, ~1 ms, and it keeps the drive out of its deepest
power state). Both move slowly.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .runtime import home_fs_probe

SLOW_TTL = 15.0         # seconds between reads of the slow sensors (DIMM and NVMe temperatures)


def _read(p: Path) -> str | None:
    try:
        return p.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def _num(p: Path) -> float | None:
    s = _read(p)
    if s is None:
        return None
    try:
        return float(s.split()[0])
    except (ValueError, IndexError):
        return None


@dataclass
class Hwmon:
    path: Path
    name: str
    _files: dict = field(default_factory=dict, repr=False, compare=False)

    def files(self, prefix: str, suffix: str = "_input"):
        """[(index, label, path)] for e.g. temp*_input, sorted by index.

        Cached: a driver's sensor files and labels don't change while it is loaded.
        """
        key = (prefix, suffix)
        if key not in self._files:
            self._files[key] = self._scan(prefix, suffix)
        return self._files[key]

    def _scan(self, prefix: str, suffix: str):
        out = []
        for f in self.path.glob(f"{prefix}*{suffix}"):
            m = re.fullmatch(rf"{prefix}(\d+){suffix}", f.name)
            if not m:
                continue
            idx = int(m.group(1))
            label = _read(self.path / f"{prefix}{idx}_label") or ""
            out.append((idx, label, f))
        return sorted(out)

    def find(self, prefix: str, *labels: str, suffix: str = "_input") -> Path | None:
        """First file whose label matches one of `labels` (case-insensitive), in order given."""
        files = self.files(prefix, suffix)
        for want in labels:
            for _, label, f in files:
                if label.lower() == want.lower():
                    return f
        return None

    def first(self, prefix: str, suffix: str = "_input") -> Path | None:
        files = self.files(prefix, suffix)
        return files[0][2] if files else None


@dataclass
class Gpu:
    vendor: str            # amd | intel | nvidia
    name: str
    device: Path | None    # PCI device dir (sysfs), None for nvidia-smi
    hwmon: Hwmon | None
    discrete: bool


PCI_VENDORS = {"0x1002": "amd", "0x8086": "intel", "0x10de": "nvidia"}


class Sensors:
    def __init__(self, root: str | Path = "/", *, gpu: str = "auto",
                 disk_path: str = "", cpu_name: str = "", gpu_name: str = "",
                 memory_speed: int = 0, use_nvidia_smi: bool = True):
        self.root = Path(root)
        self.disk_path = disk_path or (home_fs_probe() if root == "/" else "/")
        self.memory_speed = memory_speed
        self.slow_ttl = SLOW_TTL
        self._prev: dict[str, tuple[float, ...]] = {}
        self._slow_cache: dict[str, tuple[float, object]] = {}
        self._memo: dict[str, object] = {}
        self.hwmons = self._scan_hwmon()
        self.cpu_name = cpu_name or self._cpu_model()
        self.gpu = self._pick_gpu(gpu, use_nvidia_smi)
        self.gpu_name = gpu_name or (self.gpu.name if self.gpu else "")
        self._disk_block = self._block_for(self.disk_path)
        self._disk_temp = self._find_disk_temp()
        self._freq_files = sorted(self._p("/sys/devices/system/cpu").glob(
            "cpu[0-9]*/cpufreq/scaling_cur_freq"))
        self._dimm_temps = [f for h in self.hwmons if h.name in ("spd5118", "jc42")
                            if (f := h.first("temp"))]

    # ------------------------------------------------------------ discovery
    def _p(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def _scan_hwmon(self) -> list[Hwmon]:
        out = []
        for h in sorted(self._p("/sys/class/hwmon").glob("hwmon*"),
                        key=lambda p: int(re.sub(r"\D", "", p.name) or 0)):
            name = _read(h / "name")
            if name:
                out.append(Hwmon(h, name))
        return out

    def hwmon(self, *names: str) -> Hwmon | None:
        for n in names:
            for h in self.hwmons:
                if h.name == n:
                    return h
        return None

    def _cpu_model(self) -> str:
        info = _read(self._p("/proc/cpuinfo")) or ""
        m = re.search(r"^model name\s*:\s*(.+)$", info, re.M)
        if not m:
            return ""
        name = re.sub(r"\s+", " ", m.group(1))
        name = re.sub(r"\s*\d+-Core Processor$", "", name)
        return name.replace("(R)", "").replace("(TM)", "").strip()

    def _pci_name(self, vendor: str, device: str) -> str:
        """Device name from pci.ids, e.g. 'Navi 48 [Radeon RX 9070/9070 XT/9070 GRE]'."""
        v, d = vendor.lower().removeprefix("0x"), device.lower().removeprefix("0x")
        for cand in ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids"):
            path = self._p(cand)
            if not path.exists():
                continue
            in_vendor = False
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if not line.strip() or line.startswith("#"):
                            continue
                        if not line.startswith("\t"):
                            if in_vendor:
                                break
                            in_vendor = line[:4].lower() == v
                        elif in_vendor and not line.startswith("\t\t") and line[1:5].lower() == d:
                            return line[5:].strip()
            except OSError:
                continue
        return ""

    @staticmethod
    def _pretty_gpu(vendor: str, raw: str) -> str:
        # 'Navi 48 [Radeon RX 9070/9070 XT/9070 GRE]' -> 'Radeon RX 9070/9070 XT/9070 GRE'
        m = re.search(r"\[(.+)\]", raw)
        name = m.group(1) if m else raw
        prefix = {"amd": "AMD ", "intel": "Intel ", "nvidia": "NVIDIA "}.get(vendor, "")
        return (prefix + name).strip() if name else ""

    def _pick_gpu(self, want: str, use_nvidia_smi: bool) -> Gpu | None:
        if want == "none":
            return None
        cands: list[Gpu] = []
        seen = set()
        for card in sorted(self._p("/sys/class/drm").glob("card[0-9]*")):
            if not re.fullmatch(r"card\d+", card.name):
                continue
            dev = (card / "device")
            vendor = PCI_VENDORS.get(_read(dev / "vendor") or "")
            if not vendor:
                continue
            key = dev.resolve()
            if key in seen:
                continue
            seen.add(key)
            hw = None
            for h in sorted(dev.glob("hwmon/hwmon*")):
                name = _read(h / "name")
                if name:
                    hw = Hwmon(h, name)
            vram = _num(dev / "mem_info_vram_total") or 0
            if vendor == "amd":
                discrete = vram > 2 * 1024 ** 3
            elif vendor == "intel":
                discrete = (_read(dev / "boot_vga") == "1" and vram > 0) or "xe" == (hw.name if hw else "")
            else:
                discrete = True
            raw = self._pci_name(_read(dev / "vendor") or "", _read(dev / "device") or "")
            cands.append(Gpu(vendor, self._pretty_gpu(vendor, raw), dev, hw, discrete))
        if want not in ("auto", "amd", "intel", "nvidia"):
            # explicit card, e.g. "card1"
            for g in cands:
                if g.device and g.device.parent.name == want:
                    return g
        if want in ("amd", "intel", "nvidia"):
            cands = [g for g in cands if g.vendor == want]
        if any(g.vendor == "nvidia" for g in cands) and use_nvidia_smi and shutil.which("nvidia-smi"):
            nv = next(g for g in cands if g.vendor == "nvidia")
            return Gpu("nvidia", nv.name, nv.device, nv.hwmon, True)
        cands = [g for g in cands if g.vendor != "nvidia"] or cands
        cands.sort(key=lambda g: (not g.discrete, g.vendor != "amd"))
        return cands[0] if cands else None

    def _block_for(self, path: str) -> str | None:
        """Kernel name of the whole disk holding `path`, e.g. 'nvme0n1'."""
        if self.root != Path("/"):
            return _read(self._p("/ryuoctl-test-disk"))   # tests set this
        real = None
        try:
            st = os.stat(path)
            cand = Path(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
            if cand.exists():
                real = cand.resolve()
        except OSError:
            return None
        if real is None:
            # btrfs/overlay report an anonymous device; ask mountinfo for the source
            src = self._mount_source(os.path.realpath(path))
            if src and src.startswith("/dev/"):
                cand = Path("/sys/class/block") / Path(os.path.realpath(src)).name
                if cand.exists():
                    real = cand.resolve()
        if real is None:
            return None
        if (real / "partition").exists():
            real = real.parent
        # dm/luks/lvm: follow slaves down to a physical disk
        for _ in range(4):
            slaves = sorted((real / "slaves").glob("*")) if (real / "slaves").exists() else []
            if not slaves:
                break
            real = slaves[0].resolve()
            if (real / "partition").exists():
                real = real.parent
        return real.name or None

    @staticmethod
    def _mount_source(path: str) -> str | None:
        best, src = "", None
        try:
            with open("/proc/self/mountinfo") as fh:
                for line in fh:
                    pre, _, post = line.partition(" - ")
                    mnt = pre.split()[4].replace("\\040", " ")
                    if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
                        best, src = mnt, post.split()[1]
        except (OSError, IndexError):
            return None
        return src

    # ------------------------------------------------------------ caches
    def _slow(self, key: str, read):
        """read(), at most once every `slow_ttl` seconds; the last value in between."""
        now = time.monotonic()
        hit = self._slow_cache.get(key)
        if hit is not None and now - hit[0] < self.slow_ttl:
            return hit[1]
        value = read()
        self._slow_cache[key] = (now, value)
        return value

    def _once(self, key: str, find):
        """find() the first time, then its result (a path or None) from then on."""
        if key not in self._memo:
            self._memo[key] = find()
        return self._memo[key]

    def _find_disk_temp(self) -> Path | None:
        if not self._disk_block:
            return None
        dev = self._p(f"/sys/block/{self._disk_block}/device")
        for h in sorted(list(dev.glob("hwmon/hwmon*")) + list(dev.glob("hwmon*"))):
            hw = Hwmon(h, _read(h / "name") or "")
            f = hw.find("temp", "Composite") or hw.first("temp")
            if f:
                return f
        return None

    # ------------------------------------------------------------ rates
    def _rate(self, key: str, *values: float) -> tuple[float, ...] | None:
        """Per-second deltas since the previous call with the same key."""
        now = time.monotonic()
        prev = self._prev.get(key)
        self._prev[key] = (now, *values)
        if not prev:
            return None
        dt = now - prev[0]
        if dt <= 0:
            return None
        return tuple((v - p) / dt for v, p in zip(values, prev[1:]))

    # ------------------------------------------------------------ CPU
    def cpu(self) -> dict:
        out = {"load": 0, "temperature": 0, "temperaturePackage": 0,
               "speedAverage": 0, "power": 0, "voltage": 0, "usage": 0}
        stat = _read(self._p("/proc/stat")) or ""
        m = re.match(r"cpu\s+(.+)", stat)
        if m:
            f = [float(x) for x in m.group(1).split()]
            idle = f[3] + (f[4] if len(f) > 4 else 0)
            total = sum(f[:8])
            prev = self._prev.get("cpu")
            self._prev["cpu"] = (idle, total)
            if prev and total > prev[1]:
                busy = 1 - (idle - prev[0]) / (total - prev[1])
                out["load"] = out["usage"] = round(max(0.0, min(1.0, busy)) * 100)
        temp, pkg = self._cpu_temps()
        out["temperature"], out["temperaturePackage"] = temp, pkg
        freqs = [x for f in self._freq_files if (x := _num(f))]
        if freqs:
            out["speedAverage"] = round(sum(freqs) / len(freqs) / 1000)
        out["power"] = self._cpu_power()
        out["voltage"] = self._cpu_voltage()
        return out

    def _cpu_temps(self) -> tuple[int, int]:
        h = self.hwmon("k10temp")
        if h:
            pkg = h.find("temp", "Tctl", "Tdie") or h.first("temp")
            ccds = [_num(f) for _, lbl, f in h.files("temp") if lbl.startswith("Tccd")]
            ccds = [c for c in ccds if c]
            p = (_num(pkg) or 0) / 1000 if pkg else 0
            core = max(ccds) / 1000 if ccds else p
            return round(core), round(p)
        h = self.hwmon("zenpower")
        if h:
            p = (_num(h.find("temp", "Tdie", "Tctl") or h.first("temp")) or 0) / 1000
            return round(p), round(p)
        h = self.hwmon("coretemp")
        if h:
            pkg = h.find("temp", "Package id 0")
            cores = [_num(f) for _, lbl, f in h.files("temp") if lbl.startswith("Core")]
            cores = [c for c in cores if c]
            p = (_num(pkg) or 0) / 1000 if pkg else 0
            core = max(cores) / 1000 if cores else p
            return round(core), round(p or core)
        h = self.hwmon("cpu_thermal", "acpitz")
        if h and (f := h.first("temp")):
            t = (_num(f) or 0) / 1000
            return round(t), round(t)
        return 0, 0

    def _cpu_power(self) -> float:
        h = self.hwmon("zenpower")
        if h and (f := h.find("power", "SVI2_P_Core")):
            return round((_num(f) or 0) / 1e6, 1)
        # RAPL (Intel and AMD). Root-only on most kernels since CVE-2020-8694.
        e = self._p("/sys/class/powercap/intel-rapl:0/energy_uj")
        v = _num(e)
        if v is not None:
            r = self._rate("rapl", v)
            if r and r[0] >= 0:
                return round(r[0] / 1e6, 1)
        return 0

    def _cpu_voltage(self) -> float:
        def find():
            return [f for h in self.hwmons
                    if (f := h.find("in", "Vcore", "CPU Core", "VDDCR_CPU", "SVI2_Core",
                                    "vddcr_cpu"))]
        for f in self._once("vcore", find):
            v = _num(f)
            if v:
                return round(v / 1000, 3)
        return 0

    # ------------------------------------------------------------ GPU
    def gpu_stats(self) -> dict:
        out = {"hasDedicated": bool(self.gpu and self.gpu.discrete), "load": 0,
               "temperature": 0, "fan": 0, "speed": 0, "power": 0, "voltage": 0}
        g = self.gpu
        if not g:
            return out
        if g.vendor == "nvidia":
            return self._nvidia(out)
        busy = _num(g.device / "gpu_busy_percent") if g.device else None
        if busy is not None:
            out["load"] = round(busy)
        h = g.hwmon
        if h:
            t = h.find("temp", "junction", "edge") or h.first("temp")
            if t:
                out["temperature"] = round((_num(t) or 0) / 1000)
            p = h.first("power", "_average") or h.first("power", "_input")
            if p:
                out["power"] = round((_num(p) or 0) / 1e6)
            elif (e := h.first("energy", "_input")) is not None:     # i915 / xe
                r = self._rate("gpu-energy", _num(e) or 0)
                if r:
                    out["power"] = round(r[0] / 1e6)
            f = h.find("freq", "sclk") or h.first("freq")
            if f:
                out["speed"] = round((_num(f) or 0) / 1e6)
            v = h.find("in", "vddgfx") or h.first("in")
            if v:
                out["voltage"] = round((_num(v) or 0) / 1000, 3)
            fan = h.first("fan")
            if fan:
                out["fan"] = round(_num(fan) or 0)
        if g.vendor == "intel" and not out["speed"] and g.device:
            card = next(iter(sorted((g.device / "drm").glob("card*"))), None)
            if card:
                out["speed"] = round(_num(card / "gt_act_freq_mhz") or _num(card / "gt_cur_freq_mhz") or 0)
        return out

    def _nvidia(self, out: dict) -> dict:
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,fan.speed,"
                 "clocks.gr,power.draw,memory.used,memory.total,power.limit",
                 "--format=csv,noheader,nounits", "-i", "0"],
                capture_output=True, text=True, timeout=2)
            vals = [v.strip() for v in r.stdout.splitlines()[0].split(",")]
        except (OSError, subprocess.SubprocessError, IndexError):
            return out

        def n(i):
            try:
                return float(vals[i])
            except (ValueError, IndexError):
                return 0.0
        out.update(load=round(n(0)), temperature=round(n(1)),
                   fan=round(n(2)), speed=round(n(3)), power=round(n(4)))
        self._nv_extra = {"vramUsed": round(n(5)), "vramTotal": round(n(6)),
                          "gpuPowerCap": round(n(7))}
        return out

    # ------------------------------------------------------------ dashboard extras
    def cores(self) -> list[int]:
        """Per-thread usage % from /proc/stat (needs two calls for a delta)."""
        out = []
        prev = self._prev.get("cores", {})
        cur = {}
        for line in (_read(self._p("/proc/stat")) or "").splitlines():
            m = re.match(r"(cpu\d+)\s+(.+)", line)
            if not m:
                continue
            f = [float(x) for x in m.group(2).split()]
            idle, total = f[3] + (f[4] if len(f) > 4 else 0), sum(f[:8])
            cur[m.group(1)] = (idle, total)
            p = prev.get(m.group(1))
            if p and total > p[1]:
                out.append(round(max(0.0, min(1.0, 1 - (idle - p[0]) / (total - p[1]))) * 100))
            else:
                out.append(0)
        self._prev["cores"] = cur
        return out

    def gpu_extra(self) -> dict:
        """VRAM used/total in MB and the board power limit in W, where readable."""
        g = self.gpu
        if not g:
            return {}
        if g.vendor == "nvidia":
            return dict(getattr(self, "_nv_extra", {}))
        out = {}
        if g.device:
            used, total = _num(g.device / "mem_info_vram_used"), _num(g.device / "mem_info_vram_total")
            if total:
                out["vramUsed"] = round((used or 0) / 1024 ** 2)
                out["vramTotal"] = round(total / 1024 ** 2)
        if g.hwmon and (cap := _num(g.hwmon.path / "power1_cap")):
            out["gpuPowerCap"] = round(cap / 1e6)
        return out

    def uptime(self) -> int:
        try:
            return int(float((_read(self._p("/proc/uptime")) or "0").split()[0]))
        except ValueError:
            return 0

    # ------------------------------------------------------------ memory/disk/net
    def memory(self) -> dict:
        info = _read(self._p("/proc/meminfo")) or ""
        kv = {k: int(v.split()[0]) for k, v in re.findall(r"^(\w+):\s+(\d+ ?\w*)", info, re.M)}
        total = kv.get("MemTotal", 0) // 1024
        avail = kv.get("MemAvailable", kv.get("MemFree", 0)) // 1024
        used = max(0, total - avail)
        temps = self._slow("dimm", lambda: [t / 1000 for f in self._dimm_temps if (t := _num(f))])
        return {"total": total, "used": used,
                "load": round(used * 100 / total) if total else 0,
                "temperature": round(max(temps)) if temps else 0,
                "speed": self.memory_speed}

    def memory_detail(self) -> dict:
        """MB figures for the desktop monitor (not sent to the screen).

        `cached` is page cache the kernel can drop (Cached + SReclaimable - Shmem),
        as `free` and btop count it; `used` matches memory().
        """
        info = _read(self._p("/proc/meminfo")) or ""
        kv = {k: int(v) // 1024 for k, v in re.findall(r"^(\w+):\s+(\d+)", info, re.M)}
        total = kv.get("MemTotal", 0)
        avail = kv.get("MemAvailable", kv.get("MemFree", 0))
        cached = max(0, kv.get("Cached", 0) + kv.get("SReclaimable", 0) - kv.get("Shmem", 0))
        swap_total = kv.get("SwapTotal", 0)
        return {"total": total, "used": max(0, total - avail), "available": avail,
                "cached": cached, "swap_total": swap_total,
                "swap_used": max(0, swap_total - kv.get("SwapFree", 0))}

    def disk(self) -> dict:
        out = {"total": 0, "used": 0, "load": 0, "activity": 0, "temperature": 0,
               "readSpeed": 0, "writeSpeed": 0}
        try:
            st = os.statvfs(self._p(self.disk_path) if self.root != Path("/") else self.disk_path)
            total = st.f_blocks * st.f_frsize
            free = st.f_bavail * st.f_frsize
            out["total"] = round(total / 1e9)
            out["used"] = round((total - free) / 1e9)
            out["load"] = round((total - free) * 100 / total) if total else 0
        except OSError:
            pass
        blk = self._disk_block
        if not blk:
            return out
        if self._disk_temp:
            t = self._slow("disk-temp", lambda: _num(self._disk_temp))
            if t:
                out["temperature"] = round(t / 1000)
        stat = _read(self._p(f"/sys/block/{blk}/stat"))
        if stat:
            f = [float(x) for x in stat.split()]
            r = self._rate("disk", f[2], f[6], f[9])       # sectors read, written, io_ticks ms
            if r:
                out["readSpeed"] = round(r[0] * 512 / 1024)
                out["writeSpeed"] = round(r[1] * 512 / 1024)
                out["activity"] = round(min(100.0, r[2] / 10))
        return out

    def _net_totals(self) -> tuple[float, float]:
        """Bytes received and sent since boot, over the physical-ish interfaces."""
        text = _read(self._p("/proc/net/dev")) or ""
        rx = tx = 0.0
        for line in text.splitlines()[2:]:
            name, _, data = line.partition(":")
            name = name.strip()
            if name == "lo" or name.startswith(("veth", "docker", "br-", "virbr")):
                continue
            f = data.split()
            if len(f) >= 9:
                rx += float(f[0])
                tx += float(f[8])
        return rx, tx

    def counters(self) -> dict:
        """Raw cumulative counters for metrics exporters (not sent to the screen)."""
        rx, tx = self._net_totals()
        out = {"net_rx_bytes": rx, "net_tx_bytes": tx}
        stat = _read(self._p(f"/sys/block/{self._disk_block}/stat")) if self._disk_block else None
        if stat:
            f = [float(x) for x in stat.split()]
            out.update(disk_read_bytes=f[2] * 512, disk_write_bytes=f[6] * 512,
                       disk_io_seconds=f[9] / 1000)
        return out

    def network(self) -> dict:
        rx, tx = self._net_totals()
        r = self._rate("net", rx, tx)
        if not r:
            return {"upload": 0, "download": 0}
        return {"upload": max(0, round(r[1] / 1024)), "download": max(0, round(r[0] / 1024))}

    # ------------------------------------------------------------ board
    def motherboard(self) -> dict:
        temp = chipset = 0
        h = self.hwmon("asus_ec_sensors")
        if h:
            if (f := h.find("temp", "Motherboard")):
                temp = round((_num(f) or 0) / 1000)
            if (f := h.find("temp", "Chipset")):
                chipset = round((_num(f) or 0) / 1000)
        if not temp:
            for h in self.hwmons:
                if h.name.startswith(("nct6", "it87", "it86", "w83")):
                    f = h.find("temp", "SYSTIN", "Motherboard", "MB Temp", "System")
                    if f and (t := _num(f)):
                        temp = round(t / 1000)
                        break
        if not temp and (h := self.hwmon("acpitz")) and (f := h.first("temp")):
            temp = round((_num(f) or 0) / 1000)
        return {"temperature": temp, "chipsetTemperature": chipset}

    def _fan_files(self) -> list[tuple[str, Path]]:
        gpu_hw = self.gpu.hwmon.path.resolve() if self.gpu and self.gpu.hwmon else None
        return [(label or f"{h.name} fan{idx}", f)
                for h in self.hwmons if not (gpu_hw and h.path.resolve() == gpu_hw)
                for idx, label, f in h.files("fan")]

    def fans(self) -> list[dict]:
        """Every hwmon fan on the board, named after its label (or 'chip fanN')."""
        out = []
        for name, f in self._once("fans", self._fan_files):
            v = _num(f)
            if v is not None:
                out.append({"onBoard": True, "name": name, "value": round(v)})
        return out

    # ------------------------------------------------------------ all
    def sample(self) -> dict:
        return {
            "network": self.network(),
            "memory": self.memory(),
            "cpu": self.cpu(),
            "gpu": self.gpu_stats(),
            "disk": self.disk(),
            "fans": self.fans(),
            "motherboard": self.motherboard(),
            "timestamp": int(time.time() * 1000),
        }

    def describe(self) -> dict:
        """What was detected, for `ryuoctl sensors`."""
        return {
            "cpu": self.cpu_name,
            "cpu_sensor": next((h.name for h in self.hwmons
                                if h.name in ("k10temp", "zenpower", "coretemp")), None),
            "gpu": self.gpu_name,
            "gpu_vendor": self.gpu.vendor if self.gpu else None,
            "gpu_device": str(self.gpu.device.resolve()) if self.gpu and self.gpu.device else None,
            "gpu_discrete": self.gpu.discrete if self.gpu else None,
            "disk": self._disk_block,
            "hwmon": [h.name for h in self.hwmons],
        }
