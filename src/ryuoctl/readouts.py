# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom labelled readouts ([[readout]] in the config).

The screen draws any `fans[]` entry as a widget "Fan Speed <name>" whose label
is <name> and whose unit is always RPM (PROTOCOL.md section 10). That makes
it a general-purpose numeric slot. Sources:

    hwmon:<chip>/<file>     e.g. hwmon:nct6799/fan2_input, hwmon:amdgpu/temp2_input
    file:<path>             first number in a file
    command:<shell cmd>     first number the command prints (1 s timeout)

`scale` multiplies the raw number (e.g. 0.001 for millidegrees).
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _first_number(text: str) -> float | None:
    m = NUM.search(text or "")
    return float(m.group()) if m else None


def read_source(source: str, root: Path = Path("/")) -> float | None:
    kind, _, arg = source.partition(":")
    try:
        if kind == "hwmon":
            chip, _, fname = arg.partition("/")
            for h in sorted((root / "sys/class/hwmon").glob("hwmon*")):
                try:
                    if (h / "name").read_text().strip() == chip and (h / fname).exists():
                        return _first_number((h / fname).read_text())
                except OSError:
                    continue
            return None
        if kind == "file":
            return _first_number(Path(arg).read_text())
        if kind == "command":
            r = subprocess.run(arg, shell=True, capture_output=True, text=True, timeout=1)
            return _first_number(r.stdout)
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class Readouts:
    def __init__(self, specs: list[dict], root: Path = Path("/")):
        self.specs = specs
        self.root = root
        self._cache: dict[str, tuple[float, float]] = {}

    def values(self) -> list[dict]:
        out = []
        now = time.monotonic()
        for spec in self.specs:
            src = spec["source"]
            every = float(spec.get("every", 1 if not src.startswith("command:") else 5))
            hit = self._cache.get(src)
            if hit and now - hit[0] < every:
                raw = hit[1]
            else:
                raw = read_source(src, self.root)
                if raw is not None:
                    self._cache[src] = (now, raw)
                elif hit:
                    raw = hit[1]
            value = round((raw or 0) * float(spec.get("scale", 1)))
            out.append({"onBoard": True, "name": spec["label"], "value": value})
        return out
