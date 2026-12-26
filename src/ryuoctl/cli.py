# SPDX-License-Identifier: GPL-3.0-or-later
"""ryuoctl command line."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from . import config as cfgmod
from . import proto
from . import runtime
from .device import Device, DeviceError, DeviceGone, find_devices
from .gui import APP_ID

ABOUT = f"""ryuoctl {__version__} -- Linux control for the ASUS ROG Ryuo IV cooler screen
https://github.com/bamr87/ryuoctl

Copyright (C) 2026 ryuoctl contributors.
License GPL-3.0-or-later: <https://www.gnu.org/licenses/gpl-3.0.html>
This is free software: you are free to change and redistribute it.
There is NO WARRANTY, to the extent permitted by law.

Credits
  Protocol research and the wire-format module (ryuoctl/proto.py) by
  FoxPodZ (foxpodz.de) -- https://github.com/foxpodz/ryuo-iv-screen
  Used under GPL-3.0-or-later with the section 7(b) attribution term.
  The dashboard's app_process overlay technique follows shorti1996's
  ryuo-display -- https://github.com/shorti1996/ryuo-display

Not affiliated with or endorsed by ASUS or Baiyi. ROG and Ryuo are trademarks
of ASUSTeK Computer Inc.
"""

# A background helper: it gives way to games and everything else. The service
# lowers its own priority too (daemon.py); these lines cover what it can't
# set for itself, like the I/O class.
UNIT_PRIORITY = """Nice=19
CPUSchedulingPolicy=batch
IOSchedulingClass=idle
"""

UNIT_TEMPLATE = """[Unit]
Description=ASUS ROG Ryuo IV screen telemetry (ryuoctl)
Documentation=https://github.com/bamr87/ryuoctl

[Service]
Type=simple
ExecStart={exec_start} run
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure
RestartSec=5
""" + UNIT_PRIORITY + """
[Install]
WantedBy=default.target
"""

# The unit the desktop app (Flatpak) installs for its own background service.
FLATPAK_UNIT = "ryuoctl-flatpak.service"

FLATPAK_UNIT_TEXT = f"""[Unit]
Description=ASUS ROG Ryuo IV screen telemetry (ryuoctl app)
Documentation=https://github.com/bamr87/ryuoctl

[Service]
Type=simple
# --die-with-parent: nothing in the sandbox outlives the unit. ExecStop lets the
# service send its goodbye to the screen first; systemd's own SIGTERM only
# reaches flatpak's outer bwrap, never the service inside the sandbox.
ExecStart=flatpak run --die-with-parent --command=ryuoctl {APP_ID} run
ExecStop=flatpak run --command=ryuoctl {APP_ID} stop
TimeoutStopSec=30
Restart=on-failure
RestartSec=5
{UNIT_PRIORITY}
[Install]
WantedBy=default.target
"""

UDEV_RULE = """# ryuoctl: let the locally logged-in user reach the ASUS ROG Ryuo IV screen.
# Matches on product id 1c76 together with a vendor id; never widen this to
# vendor 0b05 alone, which also matches keyboards, mice and other ASUS devices.
KERNEL=="hidraw*", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1c76", TAG+="uaccess"
KERNEL=="hidraw*", ATTRS{idVendor}=="1c75", ATTRS{idProduct}=="1c76", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="0b05", ATTR{idProduct}=="1c76", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="1c75", ATTR{idProduct}=="1c76", TAG+="uaccess"
# The motherboard's AURA LED controller, for the cooler's fan lights ([lights]).
KERNEL=="hidraw*", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1bed", TAG+="uaccess"
"""

SET_KEYS = {
    # cli key: (section, key, parser)
    "brightness": ("screen", "brightness", int),
    "unit": ("screen", "unit", lambda v: {"c": "Celsius", "f": "Fahrenheit"}.get(v.lower()[:1], v)),
    "layout": ("screen", "layout", str),
    "play-mode": ("screen", "play_mode", lambda v: v.capitalize()),
    "play-mode2": ("screen", "play_mode2", lambda v: v.capitalize()),
    "title-color": ("screen", "title_color", str),
    "content-color": ("screen", "content_color", str),
    "color-mode": ("screen", "color_mode", str),
    "thermal-source": ("screen", "thermal_source", str),
    "rainbow-speed": ("screen", "rainbow_speed", float),
    "time-zone": ("screen", "time_zone", str),
    "interval": ("telemetry", "interval", float),
    "gpu": ("telemetry", "gpu", str),
    "cpu-name": ("telemetry", "cpu_name", str),
    "gpu-name": ("telemetry", "gpu_name", str),
    "disk-path": ("telemetry", "disk_path", str),
    "memory-speed": ("telemetry", "memory_speed", int),
    "dash-fps": ("dash", "fps", int),
    "dash-accent": ("dash", "accent", str),
    "metrics": ("metrics", "enabled", lambda v: _bool(v)),
    "metrics-listen": ("metrics", "listen", str),
    "lights-mode": ("lights", "mode", str.lower),
    "lights-color": ("lights", "color", str),
    "lights-brightness": ("lights", "brightness", int),
    "lights-saturation": ("lights", "saturation", int),
    "lights-cycle": ("lights", "cycle_seconds", float),
    "lights-breathe": ("lights", "breathe_seconds", float),
    "lights-thermal-source": ("lights", "thermal_source", str),
    "lights-cool-temp": ("lights", "cool_temp", float),
    "lights-hot-temp": ("lights", "hot_temp", float),
    "lights-music": ("lights", "music", lambda v: _bool(v)),
    "lights-music-style": ("lights", "music_style", str),
    "lights-music-floor": ("lights", "music_floor", int),
    "lights-music-decay": ("lights", "music_decay", float),
    "lights-music-hue-kick": ("lights", "music_hue_kick", float),
    "lights-music-silence": ("lights", "music_silence", float),
    "lights-audio-source": ("lights", "audio_source", str),
    "lights-fps": ("lights", "fps", int),
    "lights-exit-color": ("lights", "exit_color", str),
    "lights-controller": ("lights", "controller", str.lower),
    "lights-channel": ("lights", "channel", int),
    "lights-leds": ("lights", "leds", int),
}


def _bool(v: str) -> bool:
    v = v.strip().lower()
    if v in ("on", "true", "yes", "1"):
        return True
    if v in ("off", "false", "no", "0"):
        return False
    raise ValueError(v)


def err(msg: str) -> int:
    print(f"ryuoctl: {msg}", file=sys.stderr)
    return 1


def _open() -> Device:
    devs = find_devices()
    if not devs:
        raise DeviceGone("no Ryuo IV screen found (USB product id 1c76). Is the cooler's "
                         "USB cable connected to a motherboard header?")
    return Device(devs[0])


def _lights_text(cfg: dict, st: dict | None) -> str:
    """One line on the fan lights, for `status` and `lights status`."""
    if not cfg["lights"]["enabled"]:
        return "not controlled (`ryuoctl lights enable`)"
    what = cfg["lights"]["mode"] + (" + music" if cfg["lights"]["music"] else "")
    if st is None:
        return f"{what} (waiting for the service)"
    now = st.get("lights")
    if not now:
        return f"{what} (the running service hasn't started them; if it is older than 0.4, restart it)"
    if now.get("error"):
        return f"{what} -- NOT WORKING: {now['error']}"
    text = f"{what}, {now.get('color') or 'starting'} on {now.get('device') or '?'}"
    if now.get("music_error"):
        text += f"; can't hear music: {now['music_error']}"
    elif now.get("music"):
        text += "; following music"
    return text


def _daemon_state() -> dict | None:
    return runtime.read_state()


def _systemctl(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, check=check)


def _save_and_notify(cfg: dict) -> int:
    from .sensors import Sensors
    try:
        s = Sensors(gpu=cfg["telemetry"]["gpu"], cpu_name=cfg["telemetry"]["cpu_name"],
                    gpu_name=cfg["telemetry"]["gpu_name"])
        cfgmod.check_fits(cfg, s.cpu_name, s.gpu_name)
        path = cfgmod.save(cfg)
    except cfgmod.ConfigError as e:
        return err(str(e))
    print(f"saved {path}")
    if _daemon_state():
        print("the running service applies it within a second")
    else:
        print("note: the service is not running, so nothing is on the screen yet. "
              "Start it with `ryuoctl service install` (or `ryuoctl run` in a terminal).")
    return 0


# ------------------------------------------------------------ commands
def cmd_status(a) -> int:
    ok = True
    devs = find_devices()
    if devs:
        d = devs[0]
        access = os.access(d.hidraw, os.R_OK | os.W_OK)
        print(f"device     {d.name} ({d.usb_id}) at {d.hidraw}")
        print(f"access     {'ok' if access else 'NO PERMISSION -- run `ryuoctl udev-rule`'}")
        ok &= access
        if access and not a.no_probe:
            try:
                with Device(d) as dev:
                    info = dev.conn()
                v = info.get("version", {})
                print(f"firmware   {v.get('firmware', '?')} (hardware {v.get('hardware', '?')}), "
                      f"product {info.get('product', '?')!r}")
            except DeviceError as e:
                print(f"firmware   (no reply: {e})")
                ok = False
    else:
        print("device     NOT FOUND (USB product id 1c76)")
        ok = False
    st = _daemon_state()
    if st:
        where = "Flatpak app's service" if st.get("flatpak") else f"pid {st.get('pid', '?')}"
        print(f"service    running ({where}), "
              f"{'connected' if st.get('connected') else 'waiting for device'}"
              f"{'; game mode (GPU busy, updating less often)' if st.get('game') else ''}")
    else:
        print("service    not running")
    dash_on = cfgmod.load()["dash"]["enabled"]
    print(f"dashboard  {'on' if dash_on else 'off'}"
          + (f" ({'running on the cooler' if st and st.get('dash') else 'not running yet'})"
             if dash_on else " (`ryuoctl dash on` for the live dashboard)"))
    print(f"fan lights {_lights_text(cfgmod.load(), st)}")
    if shutil.which("systemctl"):
        for unit in ("ryuoctl.service", FLATPAK_UNIT):
            en = _systemctl("is-enabled", unit).stdout.strip() or "not installed"
            if en == "not-found":
                en = "not installed"
            if unit == FLATPAK_UNIT and en == "not installed":
                continue
            print(f"systemd    {unit}: {en}")
    from .media import find_adb, adb_state
    adb = find_adb()
    if adb:
        serial = devs[0].serial if devs else None
        print(f"adb        {adb} (cooler: {adb_state(serial)})")
    else:
        print("adb        not installed (only needed for `ryuoctl media add`)")
    print(f"config     {cfgmod.config_path()}"
          f"{'' if cfgmod.config_path().exists() else ' (not created; defaults in use)'}")
    return 0 if ok else 1


def cmd_info(a) -> int:
    with _open() as dev:
        info = dev.conn()
    if not a.serial:
        info = proto.redact_conn(info)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_sensors(a) -> int:
    from .readouts import Readouts
    from .sensors import Sensors
    cfg = cfgmod.load()
    t = cfg["telemetry"]
    s = Sensors(gpu=t["gpu"], disk_path=t["disk_path"], cpu_name=t["cpu_name"],
                gpu_name=t["gpu_name"], memory_speed=t["memory_speed"])
    s.sample()
    time.sleep(1.0)                       # rates need two samples
    info = s.sample()
    info["fans"] += Readouts(cfg["readout"]).values()
    if a.json:
        print(json.dumps({"detected": s.describe(), "telemetry": info}, indent=2))
        return 0
    d = s.describe()
    print(f"CPU   {d['cpu'] or '?'}  [{d['cpu_sensor'] or 'no temperature sensor'}]")
    c = info["cpu"]
    print(f"      {c['usage']}%  {c['temperature']}°C (package {c['temperaturePackage']}°C)  "
          f"{c['speedAverage']} MHz  {c['power'] or '-'} W  {c['voltage'] or '-'} V")
    print(f"GPU   {d['gpu'] or 'none'}  [{d['gpu_vendor'] or '-'}"
          f"{', discrete' if d['gpu_discrete'] else ''}]")
    g = info["gpu"]
    print(f"      {g['load']}%  {g['temperature']}°C  {g['speed']} MHz  {g['power']} W  "
          f"{g['voltage']} V  fan {g['fan']} RPM")
    m = info["memory"]
    print(f"RAM   {m['used']}/{m['total']} MB ({m['load']}%)  {m['temperature'] or '-'}°C")
    k = info["disk"]
    print(f"Disk  {d['disk'] or '?'}: {k['used']}/{k['total']} GB ({k['load']}%)  "
          f"{k['temperature'] or '-'}°C")
    n = info["network"]
    print(f"Net   up {n['upload']} KB/s  down {n['download']} KB/s")
    mb = info["motherboard"]
    print(f"Board {mb['temperature'] or '-'}°C (chipset {mb['chipsetTemperature'] or '-'}°C)")
    if info["fans"]:
        print("Fans / readouts (widget name -> value):")
        for f in info["fans"]:
            print(f"      {proto.fan_item(f['name'])!r:34} {f['value']}")
    else:
        print("Fans  none found (load your board's sensor driver, e.g. nct6775 or asus_ec_sensors)")
    return 0


def cmd_run(a) -> int:
    from .daemon import Daemon
    try:
        return Daemon(verbose=a.verbose).run()
    except cfgmod.ConfigError as e:
        return err(str(e))


def cmd_stop(a) -> int:
    result = runtime.stop_service(a.timeout)
    if result == "not-running":
        print("no service from this install is driving the screen")
        return 0
    if result == "stopped":
        print("stopped")
        return 0
    return err(f"the service did not stop within {a.timeout:.0f} s")


def cmd_init(a) -> int:
    path = cfgmod.config_path()
    if path.exists() and not a.force:
        return err(f"{path} already exists (use --force to overwrite)")
    cfgmod.save(cfgmod.load(Path("/nonexistent")), path)
    print(f"wrote {path}")
    return 0


def cmd_config(a) -> int:
    path = cfgmod.config_path()
    if a.action == "path":
        print(path)
    elif a.action == "show":
        print(cfgmod.dumps(cfgmod.load()))
    elif a.action == "edit":
        if not path.exists():
            cfgmod.save(cfgmod.load())
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        subprocess.call([editor, str(path)])
        try:
            cfgmod.load()
            print("config is valid")
        except cfgmod.ConfigError as e:
            return err(f"config is invalid: {e}")
    return 0


def cmd_set(a) -> int:
    cfg = cfgmod.load()
    if a.key not in SET_KEYS:
        return err(f"unknown key {a.key!r}; one of: {', '.join(SET_KEYS)}")
    sec, key, parse = SET_KEYS[a.key]
    try:
        cfg[sec][key] = parse(a.value)
    except ValueError:
        return err(f"bad value for {a.key}: {a.value!r}")
    rc = _save_and_notify(cfg)
    if rc == 0 and sec == "lights" and not cfg["lights"]["enabled"]:
        print("note: ryuoctl isn't controlling the fan lights yet; `ryuoctl lights enable` starts it")
    return rc


def cmd_screen(a) -> int:
    cfg = cfgmod.load()
    cfg["screen"]["enabled"] = a.state == "on"
    return _save_and_notify(cfg)


def cmd_dash(a) -> int:
    cfg = cfgmod.load()
    if a.state == "status":
        st = _daemon_state()
        print(f"dashboard {'enabled' if cfg['dash']['enabled'] else 'disabled'}, "
              f"{cfg['dash']['fps']} fps; "
              f"{'running on the cooler' if st and st.get('dash') else 'not running'}")
        return 0
    if a.state == "on":
        from .media import find_adb
        if not find_adb():
            return err("the dashboard needs adb (Android platform-tools); see `ryuoctl media --help`")
    cfg["dash"]["enabled"] = a.state == "on"
    rc = _save_and_notify(cfg)
    if rc == 0 and a.state == "on":
        print("the dashboard takes a few seconds to start; `ryuoctl service logs` shows progress")
    return rc


def cmd_lights(a) -> int:
    cfg = cfgmod.load()
    if a.action == "listen":
        return _lights_listen(cfg, a.seconds)
    if a.action == "status":
        from .aura import TESTED, find_controllers
        print(f"fan lights {_lights_text(cfg, _daemon_state())}")
        found = find_controllers()
        for c in found:
            access = os.access(c.hidraw, os.R_OK | os.W_OK)
            print(f"controller {c.name or 'AURA'} ({c.usb_id}) at {c.hidraw}, "
                  f"{'access ok' if access else 'NO PERMISSION -- run `ryuoctl udev-rule`'}"
                  f"{'' if c.usb_id in TESTED else ', untested with ryuoctl'}")
        if not found:
            print("controller NOT FOUND (no ASUS AURA motherboard controller)")
        return 0
    cfg["lights"]["enabled"] = a.action == "enable"
    rc = _save_and_notify(cfg)
    if rc == 0 and a.action == "disable" and not cfg["lights"]["exit_color"]:
        print("the fans keep their last colour; for dark fans use "
              "`ryuoctl lights enable` and `ryuoctl set lights-mode off`")
    return rc


def _lights_listen(cfg: dict, seconds: float) -> int:
    """Show what the music follower hears. Doesn't touch the lights."""
    from .lights import AudioCapture
    audio = AudioCapture(cfg["lights"]["audio_source"], log=lambda m: None).start()
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            time.sleep(0.25)
            if audio.error:
                return err(audio.error)
            onset, level = audio.bass.take()
            heard = audio.playing(time.monotonic(), cfg["lights"]["music_silence"])
            print(f"{'sound ' if heard else 'silent'}  hit {'#' * round(onset * 20):20}  "
                  f"level {'#' * round(level * 20):20}", flush=True)
    finally:
        audio.close()
    return 0


def cmd_widgets(a) -> int:
    cfg = cfgmod.load()
    if a.items:
        items = [i.strip() for part in a.items for i in part.split(",")]
        items = [i if i != "-" else "" for i in items]
        cfg["screen"]["widgets"] = items
        return _save_and_notify(cfg)
    print("Current slots:")
    for i, item in enumerate(cfgmod.widget_items(cfg), 1):
        print(f"  {i}. {item or '(empty)'}")
    print("\nBuilt-in items:")
    for item in proto.SYSINFO_ITEMS:
        print(f"  {item}")
    from .sensors import Sensors
    from .readouts import Readouts
    fans = Sensors(gpu=cfg["telemetry"]["gpu"]).fans() + Readouts(cfg["readout"]).values()
    if fans:
        print("\nFans and custom readouts on this machine:")
        for f in fans:
            print(f"  {proto.fan_item(f['name'])}")
    print('\nSet with: ryuoctl widgets "CPU Temperature" "GPU Temperature" Date\\&Time  '
          '(use - for an empty slot)')
    return 0


def cmd_media(a) -> int:
    from . import media
    if a.action == "ls":
        with _open() as dev:
            info = dev.conn()
        m = info.get("media", {})
        cfg = cfgmod.load()
        active = set(cfg["screen"]["media"]) | set(cfg["screen"]["media2"])
        print("On the cooler (/sdcard/pcMedia):")
        for n in m.get("custom", []) or ["(none)"]:
            print(f"  {'*' if n in active else ' '} {n}")
        if m.get("preset"):
            print("ASUS presets:")
            for n in m["preset"]:
                print(f"  {'*' if n in active else ' '} {n}")
        return 0
    if a.action == "add":
        devs = find_devices()
        serial = devs[0].serial if devs else None
        cfg = cfgmod.load()
        target = "full" if cfg["screen"]["layout"] == "full" and a.zone == 1 else f"zone{a.zone}"
        names = []
        for f in a.files:
            local, name = media.prepare(Path(f), target, convert_video=not a.no_convert)
            try:
                print(f"pushing {name} ...")
                media.push(local, name, serial)
            finally:
                if local.parent.name.startswith("ryuoctl-") and local != Path(f):
                    shutil.rmtree(local.parent, ignore_errors=True)
            names.append(name)
        if a.use or a.append:
            key = "media" if a.zone == 1 else "media2"
            cfg["screen"][key] = (cfg["screen"][key] if a.append else []) + names
            if a.zone == 2:
                cfg["screen"]["layout"] = "split"
            return _save_and_notify(cfg)
        print("uploaded; show it with `ryuoctl media use " + " ".join(names) + "`")
        return 0
    if a.action == "use":
        cfg = cfgmod.load()
        key, mode = ("media", "play_mode") if a.zone == 1 else ("media2", "play_mode2")
        cfg["screen"][key] = [n for n in a.files if n != "-"]
        if a.play_mode:
            cfg["screen"][mode] = a.play_mode.capitalize()
        if a.zone == 2:
            cfg["screen"]["layout"] = "split"
        return _save_and_notify(cfg)
    if a.action == "rm":
        for n in a.files:
            proto.check_media_name(n)
        with _open() as dev:
            dev.request(proto.POST, proto.RES_MEDIA_DELETE, proto.media_delete_payload(include=a.files))
        cfg = cfgmod.load()
        changed = False
        for key, mode in (("media", "play_mode"), ("media2", "play_mode2")):
            keep = [n for n in cfg["screen"][key] if n not in a.files]
            if keep != cfg["screen"][key]:
                cfg["screen"][key] = keep
                if not keep:
                    cfg["screen"][mode] = "Single"
                changed = True
        print("deleted " + ", ".join(a.files))
        return _save_and_notify(cfg) if changed else 0
    return 1


def _exec_start() -> str:
    """How systemd should start this same installation of ryuoctl."""
    import shlex
    exe = shlex.quote(sys.executable)
    loader = getattr(sys.modules["ryuoctl"], "__loader__", None)
    archive = getattr(loader, "archive", None)          # running from the .pyz zipapp
    if archive:
        return f"{exe} {shlex.quote(archive)}"
    return f"{exe} -m ryuoctl"                           # pip/pipx install: same interpreter


def cmd_service(a) -> int:
    unit_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
    unit = unit_dir / "ryuoctl.service"
    if runtime.in_flatpak():
        return err("inside the Flatpak, turn the background service on and off in the app "
                   "(Status page); `ryuoctl status` shows whether it runs")
    if not shutil.which("systemctl"):
        return err("systemctl not found; run `ryuoctl run` from your session's autostart instead")
    if a.action == "install":
        unit_dir.mkdir(parents=True, exist_ok=True)
        unit.write_text(UNIT_TEMPLATE.format(exec_start=_exec_start()))
        if not cfgmod.config_path().exists():
            cfgmod.save(cfgmod.load())
            print(f"wrote default config {cfgmod.config_path()}")
        _systemctl("daemon-reload")
        r = _systemctl("enable", "--now", "ryuoctl.service")
        if r.returncode:
            return err(r.stderr.strip())
        _systemctl("restart", "ryuoctl.service")
        print(f"installed and started {unit}")
        print("logs: journalctl --user -u ryuoctl -f")
        return 0
    if a.action == "uninstall":
        _systemctl("disable", "--now", "ryuoctl.service")
        if unit.exists():
            unit.unlink()
        _systemctl("daemon-reload")
        print("service removed (config kept)")
        return 0
    if a.action in ("start", "stop", "restart", "status"):
        return subprocess.call(["systemctl", "--user", a.action, "ryuoctl.service"])
    if a.action == "logs":
        if shutil.which("journalctl"):
            return subprocess.call(["journalctl", "--user", "-u", "ryuoctl", "-u", FLATPAK_UNIT,
                                    "-n", "50", "--no-pager"])
        print("\n".join(runtime.tail_log(50)))
        return 0
    return 1


def cmd_udev(a) -> int:
    print(UDEV_RULE)
    print("Install it with:\n"
          "  ryuoctl udev-rule --raw | sudo tee /etc/udev/rules.d/70-ryuoctl.rules\n"
          "  sudo udevadm control --reload && sudo udevadm trigger", file=sys.stderr)
    return 0


def cmd_about(a) -> int:
    print(ABOUT)
    return 0


# ------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ryuoctl",
                                description="Control the ASUS ROG Ryuo IV cooler screen and fan lights on Linux.")
    p.add_argument("--version", action="version", version=f"ryuoctl {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND")

    s = sub.add_parser("status", help="check device, permissions, service and adb")
    s.add_argument("--no-probe", action="store_true", help="don't talk to the device")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("info", help="device handshake: firmware, product, media listing")
    s.add_argument("--serial", action="store_true", help="show the serial number")
    s.set_defaults(fn=cmd_info)
    s = sub.add_parser("sensors", help="show the telemetry that would be sent")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_sensors)
    s = sub.add_parser("run", help="run the keep-alive service in the foreground")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("stop", help="ask this install's running service to stop, and wait")
    s.add_argument("--timeout", type=float, default=15.0)
    s.set_defaults(fn=cmd_stop)
    s = sub.add_parser("init", help="write a default config file")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)
    s = sub.add_parser("config", help="config file: path | show | edit")
    s.add_argument("action", choices=["path", "show", "edit"])
    s.set_defaults(fn=cmd_config)
    s = sub.add_parser("set", help="change one setting", description="Keys: " + ", ".join(SET_KEYS))
    s.add_argument("key")
    s.add_argument("value")
    s.set_defaults(fn=cmd_set)
    s = sub.add_parser("screen", help="turn the screen on or off")
    s.add_argument("state", choices=["on", "off"])
    s.set_defaults(fn=cmd_screen)
    s = sub.add_parser("dash", help="live dashboard drawn by ryuoctl: on | off | status")
    s.add_argument("state", choices=["on", "off", "status"])
    s.set_defaults(fn=cmd_dash)
    s = sub.add_parser("lights", help="the cooler's fan lights: enable | disable | status | listen",
                       description="Effects and colours: `ryuoctl set lights-mode "
                                   "off|static|breathing|rainbow|thermal`, `ryuoctl set "
                                   "lights-color '#RRGGBB'`, `ryuoctl set lights-music on`.")
    s.add_argument("action", choices=["enable", "disable", "status", "listen"])
    s.add_argument("seconds", nargs="?", type=float, default=15.0,
                   help="listen: how long to show what the music follower hears")
    s.set_defaults(fn=cmd_lights)
    s = sub.add_parser("widgets", help="list widget items, or set the six slots")
    s.add_argument("items", nargs="*")
    s.set_defaults(fn=cmd_widgets)

    s = sub.add_parser("media", help="images and videos on the cooler")
    ms = s.add_subparsers(dest="action", required=True)
    m = ms.add_parser("ls", help="list media on the cooler")
    m.set_defaults(fn=cmd_media)
    m = ms.add_parser("add", help="convert (videos) and upload over adb")
    m.add_argument("files", nargs="+")
    m.add_argument("--zone", type=int, choices=[1, 2], default=1,
                   help="split layout zone (2 = the narrow strip)")
    m.add_argument("--no-convert", action="store_true", help="upload videos as they are")
    g = m.add_mutually_exclusive_group()
    g.add_argument("--use", action="store_true", help="show it now (replaces the playlist)")
    g.add_argument("--append", action="store_true", help="add it to the playlist")
    m.set_defaults(fn=cmd_media)
    m = ms.add_parser("use", help="set the playlist (names already on the cooler; - for none)")
    m.add_argument("files", nargs="+")
    m.add_argument("--zone", type=int, choices=[1, 2], default=1)
    m.add_argument("--play-mode", choices=["single", "random", "cycle"])
    m.set_defaults(fn=cmd_media)
    m = ms.add_parser("rm", help="delete media from the cooler")
    m.add_argument("files", nargs="+")
    m.set_defaults(fn=cmd_media)

    s = sub.add_parser("service", help="systemd user service: install | uninstall | start | "
                                       "stop | restart | status | logs")
    s.add_argument("action", choices=["install", "uninstall", "start", "stop", "restart",
                                      "status", "logs"])
    s.set_defaults(fn=cmd_service)
    s = sub.add_parser("udev-rule", help="print the udev rule for non-root access")
    s.add_argument("--raw", action="store_true", help="rule only (for piping to tee)")
    s.set_defaults(fn=lambda a: (print(UDEV_RULE, end=""), 0)[1] if a.raw else cmd_udev(a))
    s = sub.add_parser("about", help="version, licence and credits")
    s.set_defaults(fn=cmd_about)
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    a = p.parse_args(argv)
    if not getattr(a, "fn", None):
        p.print_help()
        return 0
    try:
        return a.fn(a) or 0
    except (DeviceError, cfgmod.ConfigError) as e:
        return err(str(e))
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001 -- media errors etc. get a one-line message
        from .media import MediaError
        if isinstance(e, (MediaError, ValueError)):
            return err(str(e))
        raise
