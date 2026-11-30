#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render monitoring/grafana/dashboards/ryuoctl.json, the Grafana dashboard.

    python3 monitoring/make_dashboard.py          # write the JSON
    python3 monitoring/make_dashboard.py --check  # exit 1 if the file is stale

The JSON is generated so it stays reviewable; edit this file, not the JSON
(tests/test_metrics.py holds them equal). The dashboard picks its Prometheus
data source and the ryuoctl instance from variables, so it imports into any
Grafana (Dashboards > New > Import), not only the stack in this folder.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent / "grafana" / "dashboards" / "ryuoctl.json"
DS = {"type": "prometheus", "uid": "${datasource}"}
SEL = '{instance=~"$instance"}'
TEMP_BLUE = "#5b8def"

_ids = iter(range(1, 1000))


def q(expr: str, legend: str = "", ref: str = "A") -> dict:
    return {"refId": ref, "datasource": DS, "expr": expr, "legendFormat": legend or "__auto",
            "range": True, "instant": False}


def thresholds(*steps) -> dict:
    out = [{"color": "green", "value": None}]
    out += [{"color": c, "value": v} for v, c in zip(steps, ("yellow", "red"))]
    return {"mode": "absolute", "steps": out}


def override(name: str, **props) -> dict:
    keymap = {"unit": "unit", "axis": "custom.axisPlacement", "fill": "custom.fillOpacity",
              "transform": "custom.transform", "min": "min", "max": "max",
              "dash": "custom.lineStyle", "width": "custom.lineWidth"}
    ps = []
    for k, v in props.items():
        if k == "color":
            ps.append({"id": "color", "value": {"mode": "fixed", "fixedColor": v}})
        else:
            ps.append({"id": keymap[k], "value": v})
    return {"matcher": {"id": "byName", "options": name}, "properties": ps}


def stat(title, expr, x, y, w=4, h=4, unit="none", steps=(), mappings=None, decimals=None,
         graph=True) -> dict:
    d = {"unit": unit, "color": {"mode": "thresholds"}, "thresholds": thresholds(*steps)}
    if decimals is not None:
        d["decimals"] = decimals
    if mappings:
        d["mappings"] = mappings
    return {"id": next(_ids), "type": "stat", "title": title, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": [q(expr)],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": "value", "graphMode": "area" if graph else "none",
                        "justifyMode": "auto", "textMode": "value", "orientation": "auto"}}


def series(title, targets, x, y, w, h, unit="none", lo=None, hi=None, heat=False,
           overrides=(), fill=18, stack=False, description="") -> dict:
    d = {"unit": unit,
         "custom": {"drawStyle": "line", "lineWidth": 2, "fillOpacity": fill,
                    "gradientMode": "scheme" if heat else "opacity", "showPoints": "never",
                    "spanNulls": True, "lineInterpolation": "smooth", "axisSoftMin": 0,
                    "stacking": {"mode": "normal" if stack else "none", "group": "A"}},
         "color": {"mode": "continuous-GrYlRd"} if heat else {"mode": "palette-classic"}}
    if lo is not None:
        d["min"] = lo
    if hi is not None:
        d["max"] = hi
    return {"id": next(_ids), "type": "timeseries", "title": title, "datasource": DS,
            "description": description, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": targets, "fieldConfig": {"defaults": d, "overrides": list(overrides)},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "none"}}}


def row(title, y) -> dict:
    return {"id": next(_ids), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def dashboard() -> dict:
    global _ids
    _ids = iter(range(1, 1000))
    S = SEL
    connected = [{"type": "value", "options": {
        "0": {"text": "Off", "color": "red", "index": 0},
        "1": {"text": "On", "color": "green", "index": 1}}}]
    panels = [
        # ------------------------------------------------ at a glance
        stat("CPU", f"ryuoctl_cpu_usage_ratio{S}", 0, 0, unit="percentunit", steps=(0.7, 0.9)),
        stat("CPU temperature", f'ryuoctl_cpu_temperature_celsius{{sensor="core",instance=~"$instance"}}',
             4, 0, unit="celsius", steps=(70, 85)),
        stat("GPU", f"ryuoctl_gpu_usage_ratio{S}", 8, 0, unit="percentunit", steps=(0.7, 0.9)),
        stat("GPU temperature", f"ryuoctl_gpu_temperature_celsius{S}", 12, 0, unit="celsius",
             steps=(75, 90)),
        stat("GPU power", f"ryuoctl_gpu_power_watts{S}", 16, 0, unit="watt", steps=(250, 300)),
        stat("Memory", f"ryuoctl_memory_used_bytes{S} / ryuoctl_memory_total_bytes{S}", 20, 0,
             unit="percentunit", steps=(0.8, 0.92)),
        stat("Cooler screen", f"ryuoctl_screen_connected{S}", 0, 4, h=3, mappings=connected,
             graph=False),
        stat("Cooler dashboard", f"ryuoctl_screen_dashboard_running{S}", 4, 4, h=3,
             mappings=connected, graph=False),
        stat("Load (1 min)", f'ryuoctl_load_average{{period="1m",instance=~"$instance"}}', 8, 4,
             h=3, decimals=2),
        stat("VRAM", f"ryuoctl_gpu_memory_used_bytes{S} / ryuoctl_gpu_memory_total_bytes{S}", 12, 4,
             h=3, unit="percentunit", steps=(0.8, 0.95)),
        stat("Disk used", f"ryuoctl_disk_used_bytes{S} / ryuoctl_disk_size_bytes{S}", 16, 4, h=3,
             unit="percentunit", steps=(0.8, 0.92), graph=False),
        stat("Uptime", f"ryuoctl_host_uptime_seconds{S}", 20, 4, h=3, unit="s", graph=False),

        # ------------------------------------------------ CPU
        row("CPU", 7),
        series("CPU usage and temperature",
               [q(f"ryuoctl_cpu_usage_ratio{S}", "usage"),
                q(f'ryuoctl_cpu_temperature_celsius{{sensor="core",instance=~"$instance"}}',
                  "temperature", "B")],
               0, 8, 16, 9, unit="percentunit", lo=0, hi=1, heat=True,
               overrides=[override("temperature", unit="celsius", axis="right", fill=0,
                                   color=TEMP_BLUE, min=0, max=100)]),
        series("Clocks",
               [q(f"ryuoctl_cpu_frequency_hertz{S}", "CPU average"),
                q(f"ryuoctl_gpu_frequency_hertz{S}", "GPU", "B")],
               16, 8, 8, 9, unit="hertz", lo=0, fill=0,
               overrides=[override("CPU average", color="green"),
                          override("GPU", color="purple")]),
        {"id": next(_ids), "type": "status-history", "title": "Threads over time",
         "description": "One row per CPU thread, coloured by how busy it was.",
         "datasource": DS, "gridPos": {"x": 0, "y": 17, "w": 24, "h": 11},
         "targets": [q(f"ryuoctl_cpu_thread_usage_ratio{S}", "C{{thread}}")],
         "fieldConfig": {"defaults": {"unit": "percentunit", "min": 0, "max": 1,
                                      "color": {"mode": "continuous-GrYlRd"},
                                      "custom": {"fillOpacity": 85, "lineWidth": 0}},
                         "overrides": []},
         "options": {"showValue": "never", "rowHeight": 0.9, "colWidth": 0.95,
                     "legend": {"showLegend": False}, "tooltip": {"mode": "single"}}},

        # ------------------------------------------------ GPU
        row("GPU", 28),
        series("GPU usage and temperature",
               [q(f"ryuoctl_gpu_usage_ratio{S}", "usage"),
                q(f"ryuoctl_gpu_temperature_celsius{S}", "temperature", "B")],
               0, 29, 12, 8, unit="percentunit", lo=0, hi=1, heat=True,
               overrides=[override("temperature", unit="celsius", axis="right", fill=0,
                                   color=TEMP_BLUE, min=0, max=110)]),
        series("GPU power",
               [q(f"ryuoctl_gpu_power_watts{S}", "power"),
                q(f"ryuoctl_gpu_power_limit_watts{S}", "limit", "B")],
               12, 29, 6, 8, unit="watt", lo=0,
               overrides=[override("power", color="orange"),
                          override("limit", fill=0, color="red",
                                   dash={"fill": "dash", "dash": [8, 6]}, width=1)]),
        series("VRAM",
               [q(f"ryuoctl_gpu_memory_used_bytes{S}", "used"),
                q(f"ryuoctl_gpu_memory_total_bytes{S}", "total", "B")],
               18, 29, 6, 8, unit="bytes", lo=0,
               overrides=[override("total", fill=0, color="text",
                                   dash={"fill": "dash", "dash": [8, 6]}, width=1)]),

        # ------------------------------------------------ memory, network, disk
        row("Memory, network and disk", 37),
        series("Memory",
               [q(f"ryuoctl_memory_used_bytes{S}", "used"),
                q(f"ryuoctl_memory_cached_bytes{S}", "cache", "B"),
                q(f"ryuoctl_swap_used_bytes{S}", "swap", "C"),
                q(f"ryuoctl_memory_total_bytes{S}", "total", "D")],
               0, 38, 8, 8, unit="bytes", lo=0,
               overrides=[override("total", fill=0, color="text",
                                   dash={"fill": "dash", "dash": [8, 6]}, width=1)]),
        series("Network",
               [q(f"rate(ryuoctl_network_receive_bytes_total{S}[$__rate_interval])", "down"),
                q(f"rate(ryuoctl_network_transmit_bytes_total{S}[$__rate_interval])", "up", "B")],
               8, 38, 8, 8, unit="Bps",
               description="Download above the line, upload below it.",
               overrides=[override("down", color="#56b6c2"),
                          override("up", color="#c678dd", transform="negative-Y")]),
        series("Disk",
               [q(f"rate(ryuoctl_disk_read_bytes_total{S}[$__rate_interval])", "read"),
                q(f"rate(ryuoctl_disk_written_bytes_total{S}[$__rate_interval])", "write", "B"),
                q(f"rate(ryuoctl_disk_io_time_seconds_total{S}[$__rate_interval])", "busy", "C")],
               16, 38, 8, 8, unit="Bps",
               description="Reads above the line, writes below it; busy is the share of time "
                           "the disk was working (right axis).",
               overrides=[override("read", color="#56b6c2"),
                          override("write", color="#c678dd", transform="negative-Y"),
                          override("busy", unit="percentunit", axis="right", fill=0,
                                   color="orange", min=0, max=1)]),

        # ------------------------------------------------ sensors
        row("Sensors", 46),
        series("Temperatures",
               [q(f'ryuoctl_cpu_temperature_celsius{{instance=~"$instance"}}', "CPU {{sensor}}"),
                q(f"ryuoctl_gpu_temperature_celsius{S}", "GPU", "B"),
                q(f"ryuoctl_memory_temperature_celsius{S}", "RAM", "C"),
                q(f"ryuoctl_disk_temperature_celsius{S}", "disk", "D"),
                q(f"ryuoctl_board_temperature_celsius{S}", "board {{sensor}}", "E")],
               0, 47, 12, 8, unit="celsius", fill=0),
        series("Fans and readouts",
               [q(f"ryuoctl_fan_rpm{S}", "{{fan}}"),
                q(f"ryuoctl_gpu_fan_rpm{S}", "GPU", "B"),
                q(f"ryuoctl_readout_value{S}", "{{label}}", "C")],
               12, 47, 12, 8, unit="rotrpm", fill=0,
               description="Motherboard fans need the board's sensor driver (nct6775 or "
                           "asus_ec_sensors). Custom readouts are drawn with the same unit."),
    ]
    return {
        "uid": "ryuoctl",
        "title": "ryuoctl: PC and cooler",
        "description": "Live CPU, GPU, memory, network, disk and sensors from ryuoctl's "
                       "Prometheus metrics, plus the ASUS ROG Ryuo IV screen's state.",
        "tags": ["ryuoctl", "hardware"],
        "editable": True,
        "graphTooltip": 1,
        "refresh": "5s",
        "time": {"from": "now-15m", "to": "now"},
        "timepicker": {"refresh_intervals": ["2s", "5s", "10s", "30s", "1m", "5m"]},
        "schemaVersion": 39,
        "version": 1,
        "links": [{"title": "ryuoctl", "type": "link", "url": "https://github.com/bamr87/ryuoctl",
                   "targetBlank": True, "icon": "external link"}],
        "templating": {"list": [
            {"name": "datasource", "label": "Data source", "type": "datasource",
             "query": "prometheus", "current": {}, "hide": 0, "refresh": 1},
            {"name": "instance", "label": "PC", "type": "query", "datasource": DS,
             "query": {"query": "label_values(ryuoctl_info, instance)", "refId": "instance"},
             "definition": "label_values(ryuoctl_info, instance)",
             "refresh": 1, "includeAll": True, "multi": False, "current": {}, "hide": 0,
             "sort": 1},
        ]},
        "annotations": {"list": []},
        "panels": panels,
    }


def render() -> str:
    return json.dumps(dashboard(), indent=2) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT} is stale; run python3 monitoring/make_dashboard.py", file=sys.stderr)
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
