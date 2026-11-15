# Changelog

## 0.2.0 — 2026-11-14

- Live dashboard (`ryuoctl dash on`): a renderer that runs on the cooler through `app_process` and draws its own full-panel layer. It shows CPU and GPU ring gauges, 2-minute usage and temperature graphs, per-thread load, VRAM and GPU power against the card's limit, memory, disk, network graphs, sensors, host name, uptime and a clock. Values are interpolated, the layout drifts to protect against burn-in, and the panel falls back to the ASUS screen if the dashboard stops.
- Sensors: per-thread load, VRAM used and total, and the GPU power limit (amdgpu, and NVIDIA through nvidia-smi).
- `[dash]` config section, plus the `dash-fps` and `dash-accent` keys for `ryuoctl set`.
- CI rebuilds the renderer from `android/RyuoDash.java`.

### Fixed

- After any service restart, the screen dropped back to the ASUS standby animation about 17 s later and stayed there, even though telemetry kept flowing. On firmware 1.0.10 a `config` sent soon after a `disconn` is applied, but the firmware skips its reconnect path. `standby.mp4` keeps playing underneath, and each loop of it wipes the widgets. The daemon now opens every session with 8 s of silence, which always triggers the reconnect path (3 s doesn't; 6 s always does). A regression test guards it.
- Stopping the dashboard no longer matches its own `pkill` shell on the cooler.

## 0.1.0 — 2026-11-14

First release.

- Keep-alive service (`ryuoctl run`, `ryuoctl service install`) that pushes live telemetry every second, reconnects after unplug, suspend or a cooler reboot, and applies config edits live.
- Vendor-neutral sensors from sysfs: AMD (k10temp, zenpower, amdgpu, picks the discrete card over an iGPU), Intel (coretemp, i915/xe) and NVIDIA (nvidia-smi).
- Widgets, colours (static, thermal, rainbow), brightness, units, split layout, screen on/off.
- Custom labelled readouts from hwmon, files or commands.
- Media: convert videos to panel-native HEVC and upload over adb; list and delete over HID.
- Single-file `ryuoctl.pyz` (stdlib only) and an installer for SteamOS and other read-only-root distributions; wheel for pipx; udev rule, systemd user unit and an Arch PKGBUILD for packagers.
- Tested on firmware V1.0.10 (hardware V1.1).
