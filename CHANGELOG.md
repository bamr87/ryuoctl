# Changelog

## 0.1.0 — 2026-11-14

First release.

- Keep-alive service (`ryuoctl run`, `ryuoctl service install`) that pushes live telemetry every second, reconnects after unplug, suspend or a cooler reboot, and applies config edits live.
- Vendor-neutral sensors from sysfs: AMD (k10temp, zenpower, amdgpu, picks the discrete card over an iGPU), Intel (coretemp, i915/xe) and NVIDIA (nvidia-smi).
- Widgets, colours (static, thermal, rainbow), brightness, units, split layout, screen on/off.
- Custom labelled readouts from hwmon, files or commands.
- Media: convert videos to panel-native HEVC and upload over adb; list and delete over HID.
- Single-file `ryuoctl.pyz` (stdlib only) and an installer for SteamOS and other read-only-root distributions; wheel for pipx; udev rule, systemd user unit and an Arch PKGBUILD for packagers.
- Tested on firmware V1.0.10 (hardware V1.1).
