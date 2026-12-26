# SPDX-License-Identifier: GPL-3.0-or-later
"""~/.config/ryuoctl/config.toml: load, validate, save.

Reading uses tomllib (stdlib). Writing uses the small serializer below, which
covers exactly the types this schema uses, so `ryuoctl set` can edit the file
without a third-party TOML library. Comments in a hand-edited file are not kept
by `ryuoctl set`; the shipped example documents every key instead.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tomllib
from pathlib import Path

from . import aura, proto

COLOR_MODES = ("static", "thermal", "rainbow")
THERMAL_SOURCES = ("cpu", "gpu", "max")
UNITS = ("Celsius", "Fahrenheit")
LAYOUTS = ("full", "split")
LIGHT_MODES = ("off", "static", "breathing", "rainbow", "thermal")
MUSIC_STYLES = ("onset", "level")
HEX = re.compile(r"^#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")
RGB = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULTS: dict = {
    "screen": {
        "enabled": True,
        "brightness": 85,                 # 0-102 (100 is ~98% of max)
        "unit": "Celsius",
        "layout": "full",                 # full | split
        "media": [],                      # file names in /sdcard/pcMedia (zone 1)
        "play_mode": "Single",            # Single | Random | Cycle
        "media2": [],                     # split layout only: zone 2 (side strip)
        "play_mode2": "Single",
        "widgets": ["CPU Temperature", "GPU Temperature", "CPU Usage",
                    "GPU Usage", "Memory Utilization", "Date&Time"],
        "title_color": "#E5252B",
        "content_color": "#FFFFFF",
        "color_mode": "static",           # static | thermal | rainbow
        "thermal_source": "max",          # cpu | gpu | max
        "rainbow_speed": 0.05,            # hue turns per second
        "time_zone": "",                  # IANA name; "" = detect
    },
    "telemetry": {
        "interval": 1.0,                  # seconds; the screen reverts after ~10 s of silence
        "cpu_name": "",                   # "" = detect
        "gpu_name": "",
        "gpu": "auto",                    # auto | amd | intel | nvidia | none | cardN
        "disk_path": "",                  # "" = your home directory's disk
        "memory_speed": 0,                # MT/s; needs root to detect, so set it by hand
        "game_mode": True,                # ease off while a game keeps the GPU busy
        "game_interval": 2.0,             # seconds between updates in game mode (1-5)
    },
    "dash": {
        "enabled": False,                 # live dashboard drawn by ryuoctl (needs adb)
        "fps": 20,                        # 5-60
        "accent": "",                     # "" = screen.title_color
    },
    "metrics": {
        "enabled": False,                 # Prometheus metrics at http://<listen>/metrics
        "listen": "127.0.0.1:9787",       # host:port; keep it on loopback unless you mean it
    },
    "lights": {                           # the cooler's fan LEDs, on the motherboard's AURA controller
        "enabled": False,                 # False = ryuoctl never touches them
        "mode": "rainbow",                # off | static | breathing | rainbow | thermal
        "color": "",                      # static, breathing; "" = screen.title_color
        "brightness": 100,                # percent
        "saturation": 100,                # percent; 0 = white
        "cycle_seconds": 60.0,            # rainbow: one trip round the colour wheel
        "breathe_seconds": 6.0,           # breathing: one breath
        "thermal_source": "max",          # cpu | gpu | max
        "cool_temp": 40,                  # thermal: blue at this many degrees C and below...
        "hot_temp": 85,                   # ...red at this many and above
        "music": False,                   # pulse to whatever the PC is playing
        "music_style": "onset",           # onset = flash on bass hits | level = VU meter
        "music_floor": 35,                # percent brightness between hits
        "music_decay": 0.25,              # seconds for a flash to fade
        "music_hue_kick": 0.0,            # rainbow: colour step per hit, in turns of the wheel
        "music_silence": 2.0,             # seconds without sound before the plain effect returns
        "audio_source": "",               # PulseAudio source; "" = the default output's monitor
        "fps": 30,                        # colour updates per second while something moves
        "exit_color": "",                 # colour to leave behind; "" = the last one shown
        "controller": "auto",             # auto = tested ones only, or a USB id
        "channel": 0,                     # the controller's effect channel
        "leds": 1,                        # LEDs on that channel to set
    },
    # [[readout]] label = "Pump"  source = "hwmon:nct6799/fan2_input"  scale = 1
    "readout": [],
}

SECTIONS = ("screen", "telemetry", "dash", "metrics", "lights")
READOUT_SOURCES = ("hwmon:", "file:", "command:")


def config_dir() -> Path:
    # Inside the Flatpak, XDG_CONFIG_HOME is the app's private ~/.var/app/<id>/config.
    # The app is granted the host's ~/.config/ryuoctl instead, so the desktop app,
    # its background service and the command line all edit one file.
    if os.environ.get("FLATPAK_ID"):
        base = os.environ.get("HOST_XDG_CONFIG_HOME") or str(Path.home() / ".config")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "ryuoctl"


def config_path() -> Path:
    return Path(os.environ.get("RYUOCTL_CONFIG") or config_dir() / "config.toml")


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class ConfigError(ValueError):
    pass


# [lights] numbers: key -> (lowest, highest, whole numbers only)
LIGHT_RANGES = {
    "brightness": (0, 100, True), "saturation": (0, 100, True),
    "cycle_seconds": (1, 3600, False), "breathe_seconds": (1, 60, False),
    "cool_temp": (0, 120, False), "hot_temp": (0, 120, False),
    "music_floor": (0, 100, True), "music_decay": (0.05, 5, False),
    "music_hue_kick": (0, 0.5, False), "music_silence": (0.5, 60, False),
    "fps": (5, 60, True),
    "channel": (0, aura.MAX_CHANNEL, True), "leds": (1, aura.MAX_LEDS, True),
}


def _validate_lights(c: dict) -> None:
    for key in ("enabled", "music"):
        if not isinstance(c[key], bool):
            raise ConfigError(f"lights.{key} must be true or false")
    for key, allowed in (("mode", LIGHT_MODES), ("thermal_source", THERMAL_SOURCES),
                         ("music_style", MUSIC_STYLES), ("controller", ("auto",) + aura.FAMILY)):
        if c[key] not in allowed:
            raise ConfigError(f"lights.{key} must be one of {allowed}")
    for key in ("color", "exit_color"):
        if not isinstance(c[key], str) or (c[key] and not RGB.match(c[key])):
            raise ConfigError(f"lights.{key} must be #RRGGBB or empty")
    if not isinstance(c["audio_source"], str):
        raise ConfigError("lights.audio_source must be a PulseAudio source name or empty")
    for key, (lo, hi, whole) in LIGHT_RANGES.items():
        v = c[key]
        if isinstance(v, bool) or not isinstance(v, int if whole else (int, float)) \
                or not lo <= v <= hi:
            raise ConfigError(f"lights.{key} must be {'an integer' if whole else 'a number'} "
                              f"{lo}-{hi}")
    if c["cool_temp"] >= c["hot_temp"]:
        raise ConfigError("lights.cool_temp must be below lights.hot_temp")


def validate(cfg: dict) -> dict:
    """Raise ConfigError for anything the device would mis-handle silently."""
    s, t = cfg["screen"], cfg["telemetry"]
    unknown = set(cfg) - set(DEFAULTS)
    if unknown:
        raise ConfigError(f"unknown section(s): {', '.join(sorted(unknown))}")
    for sec in SECTIONS:
        bad = set(cfg[sec]) - set(DEFAULTS[sec])
        if bad:
            raise ConfigError(f"unknown key(s) in [{sec}]: {', '.join(sorted(bad))}")
    if not isinstance(s["brightness"], int) or not 0 <= s["brightness"] <= 102:
        raise ConfigError("screen.brightness must be an integer 0-102")
    if s["unit"] not in UNITS:
        raise ConfigError(f"screen.unit must be one of {UNITS}")
    if s["layout"] not in LAYOUTS:
        raise ConfigError(f"screen.layout must be one of {LAYOUTS}")
    for key in ("play_mode", "play_mode2"):
        # Case-sensitive on the device; anything else black-screens it.
        if s[key] not in proto.PLAY_MODES:
            raise ConfigError(f"screen.{key} must be exactly one of {proto.PLAY_MODES}")
    for key, mode in (("media", "play_mode"), ("media2", "play_mode2")):
        if not isinstance(s[key], list) or not all(isinstance(x, str) for x in s[key]):
            raise ConfigError(f"screen.{key} must be a list of file names")
        for name in s[key]:
            proto.check_media_name(name)
        if not s[key] and s[mode] != "Single":
            raise ConfigError(f"screen.{mode} must be Single while screen.{key} is empty "
                              f"(Random/Cycle with no media black-screens the device)")
    w = s["widgets"]
    if not isinstance(w, list) or len(w) > proto.SLOTS or not all(isinstance(x, str) for x in w):
        raise ConfigError(f"screen.widgets must be a list of at most {proto.SLOTS} strings")
    for key in ("title_color", "content_color"):
        if not HEX.match(s[key]):
            raise ConfigError(f"screen.{key} must be #RRGGBB or #AARRGGBB")
    if s["color_mode"] not in COLOR_MODES:
        raise ConfigError(f"screen.color_mode must be one of {COLOR_MODES}")
    if s["thermal_source"] not in THERMAL_SOURCES:
        raise ConfigError(f"screen.thermal_source must be one of {THERMAL_SOURCES}")
    if not isinstance(t["interval"], (int, float)) or not 0.5 <= t["interval"] <= 5:
        raise ConfigError("telemetry.interval must be between 0.5 and 5 seconds")
    if not isinstance(t["game_mode"], bool):
        raise ConfigError("telemetry.game_mode must be true or false")
    gi = t["game_interval"]
    if isinstance(gi, bool) or not isinstance(gi, (int, float)) or not 1 <= gi <= 5:
        raise ConfigError("telemetry.game_interval must be between 1 and 5 seconds")
    d = cfg["dash"]
    if not isinstance(d["enabled"], bool):
        raise ConfigError("dash.enabled must be true or false")
    if not isinstance(d["fps"], int) or not 5 <= d["fps"] <= 60:
        raise ConfigError("dash.fps must be an integer 5-60")
    if d["accent"] and not HEX.match(d["accent"]):
        raise ConfigError("dash.accent must be #RRGGBB, #AARRGGBB or empty")
    mt = cfg["metrics"]
    if not isinstance(mt["enabled"], bool):
        raise ConfigError("metrics.enabled must be true or false")
    try:
        parse_listen(mt["listen"])
    except ValueError as e:
        raise ConfigError(f"metrics.listen: {e}") from e
    _validate_lights(cfg["lights"])
    for r in cfg["readout"]:
        if not isinstance(r, dict) or not r.get("label") or not r.get("source"):
            raise ConfigError("each [[readout]] needs a label and a source")
        if not str(r["source"]).startswith(READOUT_SOURCES):
            raise ConfigError(f"readout source must start with one of {READOUT_SOURCES}")
        if len("Fan Speed " + r["label"]) > 60:
            raise ConfigError(f"readout label {r['label']!r} is too long")
    return cfg


# The [telemetry] keys that change what is read; the others only change how often.
SENSOR_KEYS = ("gpu", "disk_path", "cpu_name", "gpu_name", "memory_speed")


def sensor_settings(cfg: dict) -> dict:
    return {k: cfg["telemetry"][k] for k in SENSOR_KEYS}


def parse_listen(value: str) -> tuple[str, int]:
    """'127.0.0.1:9787', '[::1]:9787' or ':9787' (all interfaces) -> (host, port)."""
    if not isinstance(value, str) or ":" not in value:
        raise ValueError(f"expected host:port, got {value!r}")
    host, _, port = value.rpartition(":")
    host = host.strip("[]")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"bad port in {value!r}")
    return host, int(port)


def load(path: Path | None = None) -> dict:
    path = path or config_path()
    data = {}
    if path.exists():
        try:
            data = tomllib.loads(path.read_text())
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from e
    return validate(_merge(DEFAULTS, data))


# ------------------------------------------------------------ writing
def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)     # TOML basic strings == JSON strings
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")


def dumps(cfg: dict, sections=SECTIONS) -> str:
    lines = ["# ryuoctl configuration. Every key is documented in",
             "# https://github.com/bamr87/ryuoctl/blob/main/config.example.toml", ""]
    for sec in sections:
        lines.append(f"[{sec}]")
        for k, v in cfg[sec].items():
            lines.append(f"{k} = {_val(v)}")
        lines.append("")
    for r in cfg.get("readout", []):
        lines.append("[[readout]]")
        for k, v in r.items():
            lines.append(f"{k} = {_val(v)}")
        lines.append("")
    return "\n".join(lines)


def save(cfg: dict, path: Path | None = None) -> Path:
    path = path or config_path()
    validate(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # ryuoctl 0.3 and older refuse a file with a section they don't know, and an old
    # command line may share this file with a newer app. So [lights] is written only
    # once it says something.
    sections = [s for s in SECTIONS if s != "lights" or cfg[s] != DEFAULTS[s]]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(dumps(cfg, sections))
    os.replace(tmp, path)
    return path


# ------------------------------------------------------------ payloads
def widget_items(cfg: dict) -> list[str]:
    return proto.sysinfo_slots(*cfg["screen"]["widgets"])


def screen_config(cfg: dict, title_color: str | None = None) -> dict:
    s = cfg["screen"]
    split = s["layout"] == "split"
    return proto.screen_config(
        media=s["media"], play_mode=s["play_mode"],
        media2=s["media2"] if split else None,
        play_mode2=s["play_mode2"] if split else None,
        sysinfo=widget_items(cfg),
        title_color=title_color or s["title_color"],
        content_color=s["content_color"],
        time_zone=s["time_zone"] or None,
    )


def config_payload(cfg: dict, cpu_name: str, gpu_name: str) -> dict:
    s = cfg["screen"]
    return proto.config_payload(
        unit=s["unit"], enable=s["enabled"], brightness=s["brightness"],
        config=screen_config(cfg), cpu_name=cpu_name, gpu_name=gpu_name)


def check_fits(cfg: dict, cpu_name: str = "", gpu_name: str = "") -> None:
    """The config frame must fit one 1024-byte report or the device drops it."""
    try:
        proto.request(proto.POST, proto.RES_CONFIG, config_payload(cfg, cpu_name, gpu_name), seq=99999)
    except ValueError as e:
        raise ConfigError(f"configuration too large for the device: {e}. "
                          f"Use fewer or shorter media file names.") from e
