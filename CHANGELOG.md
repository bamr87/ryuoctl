# Changelog

## Unreleased

- Fixed: a failed or interrupted video conversion no longer leaves a `ryuoctl-*` directory (with the partial HEVC file) in the temp directory; a directory the caller passed as `out_dir` is kept. With a progress callback, ffmpeg's stderr now goes to a temporary file instead of a second pipe, so a decoder that prints a lot of errors can no longer deadlock the conversion.
- The ESP32 sensor firmware from [bamr87/sensor-mesh](https://github.com/bamr87/sensor-mesh) now lives in `firmware/`, with its full history: a portable C payload encoder (host-tested in CI's new `firmware` job) and a PlatformIO skeleton for publishing readings as JSON over MQTT. It is MIT-licensed and built separately; the ryuoctl package, the single-file app and the Flatpak do not include it.

## 0.3.0 — 2026-11-29

- Desktop app (`ryuoctl-gui`, GTK 4 + libadwaita), packaged as the Flatpak `io.github.bamr87.Ryuoctl` together with the command line, adb (built from source) and the background service. Pages: Monitor, Status (a screenshot of the panel over adb, live readings, the service switch and log, device and firmware), Screen, Widgets (with custom readouts), Media (upload with conversion progress, playlists, delete), Dashboard, and Sensors and Telemetry. Changes are saved to the same `config.toml`, and the app follows edits made with the command line.
- The app manages its own systemd user unit, `ryuoctl-flatpak.service`, through systemd's D-Bus API, so the screen is fed in SteamOS Game Mode too. It can take over from the command line's `ryuoctl.service`.
- The service's state now lives in `$XDG_RUNTIME_DIR/ryuoctl/` (`state.json`, `service.lock`, `service.log`). The service holds an exclusive lock while it runs, so a second service waits instead of fighting over the screen, and `ryuoctl status` works across the host and the Flatpak. `ryuoctl service logs` falls back to `service.log` where there is no journal.
- Monitor page in the app: btop-style live graphs of CPU (usage and temperature, a bar per thread), GPU (usage, temperature, VRAM, power against the limit), memory (cache, swap), network and disk, sampled by the app every 0.25-2 s. `Sensors.memory_detail()` adds cache and swap figures; nothing new is sent to the screen.
- Prometheus metrics (`[metrics]`, `ryuoctl set metrics on`): the background service serves http://127.0.0.1:9787/metrics with CPU, per-thread, GPU, VRAM, memory, swap, disk and network counters, board temperatures, fans, readouts and the screen's state. `monitoring/` has a Prometheus + Grafana stack (loopback only, 2 s scrape) and a generated Grafana dashboard that imports into any Grafana. The app's Sensors and Telemetry dialog has the switch.
- Releases attach `ryuoctl.flatpak` (and its `.sha256`), built in `flatpak/flatpak-github-actions`' GNOME 51 image. Running the Release workflow by hand builds the bundle as a workflow artifact and publishes nothing. A release now also fails if the Flatpak's AppStream metadata has no `<release>` entry for the tagged version.
- `ryuoctl stop` asks this install's running service to stop and waits. The app's unit uses it as `ExecStop=` with `flatpak run --die-with-parent`, because systemd's SIGTERM never reaches a service inside a Flatpak sandbox.
- `media.convert()` reports progress to a callback; `media.screencap()` returns a PNG of the panel.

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
