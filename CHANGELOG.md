# Changelog

## Unreleased

- Fan lights (`ryuoctl lights enable`, the app's new **Lights** page, `[lights]` in the config): the LEDs on the cooler's fans, driven through the motherboard's ASUS AURA controller. Effects: off, fixed colour (your own, or the screen's label colour), breathing, rainbow, and a colour that follows the CPU or GPU temperature. Any of them can pulse to the music the PC plays. The background service runs them on their own thread, so they keep going while the screen reconnects, and it sets them again after a suspend. Off by default. Tested with controller `0b05:1bed`; four related ones can be tried by naming them in `lights.controller`. This replaces the separate `fan-lights` script.
- The udev rule now also covers AURA controller `0b05:1bed`, by its exact id. Install the rule again if your distribution doesn't already give you access.
- The Flatpak asks for sound access (`--socket=pulseaudio`), used only while the lights follow music.
- Fix: the service now picks up config changes, and reports the screen as disconnected, while it keeps failing to open the screen (no permission, for example). Before, it noticed them only once the screen worked again.
- New metric `ryuoctl_fan_lights_connected`, and a fan lights line in `ryuoctl status`.
- Compatibility: ryuoctl 0.3 and older refuse a config that has a `[lights]` section. It is written only once you change a light setting, so update every install that shares the config before you do.
- The ESP32 sensor firmware from [bamr87/sensor-mesh](https://github.com/bamr87/sensor-mesh) now lives in `firmware/`, with its full history: a portable C payload encoder (host-tested in CI's new `firmware` job) and a PlatformIO skeleton for publishing readings as JSON over MQTT. It is MIT-licensed and built separately; the ryuoctl package, the single-file app and the Flatpak do not include it.

## 0.3.1 — 2026-12-03

Less work while you play, and a launcher fix.

- Game mode: when the GPU stays over 40% busy for 5 s (a game, usually), the service updates the screen every `telemetry.game_interval` seconds (default 2) instead of every `interval`, and it pauses the rainbow animation. Game mode ends after 20 s under 15%, so loading screens and menus don't flip it. `telemetry.game_mode = false` turns it off; the app has both settings under Sensors and Telemetry. The app's Status page, `ryuoctl status` and the new `ryuoctl_game_mode` metric show when it is on.
- The service runs at the lowest CPU priority (nice 19, `SCHED_BATCH`), and both systemd units also give it idle I/O priority. It needs about a millisecond a second, so the screen stays fed even when a game loads every core. The app updates its unit file when it starts if an older version wrote it; the new settings apply from the service's next start.
- The service wakes once per update instead of 4-5 times a second. It sleeps until the next update, and a signal (stop, reload) wakes it at once. `ryuoctl stop` is seen within a second. The metrics server checks for shutdown every 2 s instead of every 0.5 s.
- Reading the sensors costs about a quarter of what it did: 0.7 ms per update on the test PC, down from 2.4 ms of CPU and 6.8 ms of wall time. The hwmon file lists, CPU frequency files and core-voltage sensor are found once, not on every update. DIMM and NVMe temperatures are read at most every 15 s. Each DIMM read is an SMBus transfer (about 2 ms per DIMM), and each NVMe read is an admin command that can keep the drive out of its deepest power state.
- The app does less in the background. The Monitor page samples only while it can be seen: it stops when the window is minimized or another page is open, and it pauses while a game runs and the window is in the background. Click the window to resume it. While the window isn't focused, it refreshes every 5 s instead of every second, and it stops polling adb.
- Changing only the update interval or the game mode settings no longer rebuilds the sensors or restarts the metrics server.

### Fixed

- The app did nothing when started from the app menu or taskbar after `scripts/build-flatpak.sh` installed it with the `org.flatpak.Builder` Flatpak. `flatpak-builder --install` ran that sandbox's own `flatpak`, which wrote `/app/bin/flatpak` into the exported launcher, and that path doesn't exist on the host. The script now builds into its repository and installs with the system's `flatpak`. If you installed 0.3.0 this way, run the script again or reinstall the bundle.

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
