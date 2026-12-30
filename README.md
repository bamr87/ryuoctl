# ryuoctl

Control the **ASUS ROG Ryuo IV** cooler's 6.67" AMOLED screen from Linux without ASUS software. ryuoctl shows live CPU, GPU, RAM, disk and fan readings on the screen, along with your own colours, brightness setting, layout, images and videos.

![The live dashboard](docs/img/dashboard.png)

- **A live dashboard** fills the whole panel: CPU and GPU ring gauges coloured by temperature, 2-minute usage and temperature graphs, per-thread load bars, VRAM and GPU power against the card's limit, memory, disk, network graphs, sensors and a clock (`ryuoctl dash on`).
- **Live telemetry** from the kernel's own sensors. AMD, Intel and NVIDIA are supported. On a desktop with integrated graphics, ryuoctl picks the discrete card.
- **Six widget slots** using any item the screen can render, including the ones ASUS's Info Hub never offers: GPU Power, Memory Utilization, Memory Frequency and disk temperature.
- **Custom readouts.** Put any number on the screen under your own label, read from a hwmon sensor, a file or a command.
- **Colours:** static, thermal (labels turn blue, green, yellow or red with temperature) or rainbow.
- **Your own media.** ryuoctl converts videos to the panel's native 2240×1080 HEVC format and uploads them. It also handles images, GIFs, playlists and the split-screen layout.
- **Background service.** A systemd user service keeps the screen fed. It survives unplugging, suspend and cooler reboots, and picks up config edits within a second.
- **Light while you play.** The service runs at the lowest CPU priority and needs about a millisecond a second. When a game keeps the GPU busy, game mode updates the screen every 2 s instead of every second (`telemetry.game_mode`, `telemetry.game_interval`).
- **A desktop app.** A GTK app, packaged as a Flatpak, covers everything the command line does, adds a live screenshot of the panel, and has a btop-style **Monitor** page with live CPU, GPU, memory, network and disk graphs. It shares one config file with the command line.
- **No dependencies.** The command line needs only Python 3.11+ and ships as one file, so it works on SteamOS and other read-only-root distributions without root.

## Install

### Desktop app (Flatpak)

The app, the command line and the background service in one Flatpak. Build it from a checkout and install it for your user:

```bash
git clone https://github.com/bamr87/ryuoctl && cd ryuoctl
scripts/build-flatpak.sh            # add --bundle to also write dist/ryuoctl.flatpak
```

![The desktop app's Status page](docs/img/app-status.png)

The first build compiles adb from source and takes a few minutes. Then open **ryuoctl** from the app menu and turn on **Run in the background** on the Status page. The app installs a systemd user unit, `ryuoctl-flatpak.service`, because Game Mode on SteamOS doesn't run desktop autostart entries.

The app has seven places to work:

| Page | What it does |
| --- | --- |
| Monitor | Live graphs of this PC, sampled by the app itself every 0.25 to 2 s (0.5 s by default, with pause): CPU usage and temperature over 2 minutes with a bar per thread, GPU usage and temperature with VRAM and power against the card's limit, memory with cache and swap, network up and down, disk read, write and use. It works whether or not the background service runs. It samples only while it can be seen, and pauses while a game runs and the window is in the background. There is no process list, because the Flatpak can't see the host's processes. |
| Status | A screenshot of the panel, live readings, the background service switch and its log, device and firmware |
| Screen | On/off, brightness, temperature unit, layout, widget colours and colour mode, clock time zone |
| Widgets | The six widget slots, and custom readouts |
| Media | Upload images, GIFs and videos (converted to HEVC with a progress bar), edit the playlists, delete files on the cooler |
| Dashboard | The live dashboard: on/off, frame rate, accent colour |
| Sensors and Telemetry (menu, Ctrl+,) | What was detected, names on the screen, update interval, game mode, GPU and disk to report, memory speed |

The command line is in the Flatpak too: `flatpak run --command=ryuoctl io.github.bamr87.Ryuoctl status`. Inside the sandbox it can only read files in `~/.var/app/io.github.bamr87.Ryuoctl/`, so upload media through the app, or use the standalone `ryuoctl` below.

**Permissions.** The Flatpak asks for raw device access (the screen is a hidraw device and adb needs USB), the network (adb's client and server talk over localhost), `~/.config/ryuoctl` (the shared config), `$XDG_RUNTIME_DIR/ryuoctl` (the service's state), and `~/.config/systemd/user` plus the systemd D-Bus API to manage its service. The last two let the app start any user service, so the Flatpak is not a tight sandbox. Flathub would likely ask for changes before accepting it.

### Command line, any distribution, including SteamOS

From a checkout, with nothing but Python 3.11 or newer:

```bash
git clone https://github.com/bamr87/ryuoctl && cd ryuoctl
scripts/build-pyz.sh && ./install.sh --from dist/ryuoctl.pyz --service
```

This installs one file, `~/.local/bin/ryuoctl`, and starts the background service. Nothing outside your home directory is changed. With pipx instead:

```bash
pipx install git+https://github.com/bamr87/ryuoctl
ryuoctl service install
```

**No release is published yet** ([#4](https://github.com/bamr87/ryuoctl/issues/4)). Once one is, `install.sh` without `--from` downloads its `ryuoctl.pyz`, checks the checksum and installs it, and the release carries a ready-made `ryuoctl.flatpak`.

The standalone command line and the Flatpak work together: they read the same config and state, and only one background service drives the screen at a time. The app's Status page tells you which one is running and can switch to its own.

### Arch

A `PKGBUILD` is in [`packaging/arch/`](packaging/arch/). It also installs the udev rule and the systemd user unit.

## Quick start

```bash
ryuoctl status          # is the cooler found, can I open it, is the service running?
ryuoctl sensors         # what will be sent, and what was detected
ryuoctl service install # start feeding the screen (survives reboots)
```

## Usage

The service applies each change within a second:

```bash
ryuoctl widgets "CPU Temperature" "GPU Temperature" "GPU Power" "Memory Utilization" "Date&Time" "CPU Speed Average"
ryuoctl set color-mode thermal       # static | thermal | rainbow
ryuoctl set title-color "#00FF9C"
ryuoctl set brightness 60            # 0-102
ryuoctl set unit f                   # Fahrenheit
ryuoctl screen off                   # and `on`
```

![Thermal colour mode](docs/img/thermal.png)

### The live dashboard

The ASUS screen has only six fixed text widgets, and it caches background images, so it can't show live graphics. The dashboard gets around that:

```bash
ryuoctl dash on          # and `off`; needs adb (see below)
ryuoctl set dash-fps 30  # default 20 (about 30% of one of the cooler's four cores)
ryuoctl set dash-accent "#00E5FF"
```

ryuoctl copies a 16 KB renderer to the cooler's temporary folder and runs it with Android's `app_process`. Nothing is installed, and a cooler reboot removes it. The renderer draws its own layer above the ASUS UI at a steady frame rate, from about 1 KB/s of telemetry. Values glide toward each new reading, and the history graphs scroll smoothly.

The layer is shown only while telemetry keeps arriving. If ryuoctl stops, or you run `ryuoctl dash off`, the panel goes back to the ASUS screen and its widgets, which keep running underneath the whole time. To protect the AMOLED from burn-in, the whole layout slowly drifts a few pixels in an orbit, on a black background.

![Widgets over a custom video, without the dashboard](docs/img/media.png)

### Your own images and videos

The screen has no working upload over USB HID, so files go onto it with **adb**. The screen is a small Android device inside the cooler. Install adb with your distribution's `android-tools` package, or unzip Google's [platform-tools](https://dl.google.com/android/repository/platform-tools-latest-linux.zip) into `~/.local/opt/`.

```bash
ryuoctl media add ~/Videos/clip.mp4 --use      # convert to HEVC 2240x1080, upload, show it
ryuoctl media add a.png b.gif c.mp4 --append    # add to the playlist
ryuoctl media use a.png b.gif --play-mode cycle # Single | Random | Cycle
ryuoctl media ls                                # * marks what is playing
ryuoctl media rm clip.mp4
```

For the split layout (a 1606×1080 main face plus a 634×1080 strip past the bend), add strip media with `--zone 2`.

Conversion needs `ffmpeg`. Videos are re-encoded because the screen's decoder plays H.264 only up to 1920 px wide; full-width video has to be HEVC. Images and GIFs are uploaded unchanged.

### Custom readouts

Any number can become a widget. The screen labels it with your text and always shows the unit as RPM.

```toml
[[readout]]
label = "Pump"
source = "hwmon:nct6799/fan2_input"

[[readout]]
label = "Coolant"
source = "hwmon:asus_ec_sensors/temp6_input"
scale = 0.001
```

Then add `"Fan Speed Pump"` to `widgets`. `ryuoctl widgets` lists every item available on your machine, and [the reference](docs/configuration.md#custom-readouts) has the sources and options.

### Prometheus and Grafana

```bash
ryuoctl set metrics on                                # serve http://127.0.0.1:9787/metrics
docker compose -f monitoring/compose.yml up -d        # Prometheus and Grafana at http://127.0.0.1:3002
```

![The Grafana dashboard](docs/img/grafana.png)

The service exports this PC's sensors and the state of the cooler. [Metrics](docs/metrics.md) lists every one, and explains the stack, using your own Grafana and watching other machines.

## Configuration

All settings live in `~/.config/ryuoctl/config.toml`. `ryuoctl config edit` opens it and checks it when you save. [Configuration](docs/configuration.md) describes every key, and [`config.example.toml`](config.example.toml) is a commented copy to start from.

## Documentation

[docs/README.md](docs/README.md) is the index: every [command](docs/commands.md), [setting](docs/configuration.md) and [metric](docs/metrics.md), [the background service](docs/service.md), [troubleshooting](docs/troubleshooting.md) and [the architecture](docs/architecture.md).

## Safety

ryuoctl sends only commands that have been tested on hardware. It cannot send the firmware-update, rotate or pump commands, and every frame passes through an encoder that cannot produce the malformed frames known to crash the cooler's service.

The cooler's adb is an unauthenticated **root** shell. This is everything ryuoctl runs over it:

| adb command | Module | Why |
| --- | --- | --- |
| `get-state` | `media.py`, `dash.py` | Is the cooler reachable? |
| `push <file> /sdcard/pcMedia/<name>` | `media.py` | Upload your media |
| `exec-out screencap -p` | `media.py` | The app's screenshot of the panel |
| `shell cat > /data/local/tmp/ryuoctl-dash.jar` | `dash.py` | Copy the dashboard's renderer |
| `shell CLASSPATH=… exec app_process / RyuoDash …` | `dash.py` | Run it, as root |
| `shell pkill -f 'app_process / RyuoDas[h]'` | `dash.py` | Stop it |
| `forward tcp:0 localabstract:ryuoctl-dash` | `dash.py` | Reach it from the PC |
| `forward --remove tcp:<port>` | `dash.py` | Close that again |

It never remounts or changes the system partition. Leave that partition alone, because there is no recovery path if it breaks.

### Tested firmware and hardware

Tested on firmware **V1.0.10** (hardware V1.1). Other firmware should work, since the device is matched by product id `1c76` under either vendor id, but it hasn't been tested. Please open an issue with your `ryuoctl info` output.

## Project structure

| Path | Holds |
| --- | --- |
| `src/ryuoctl/` | The package: command line, service and `gui/`, the app ([modules](docs/architecture.md#modules)) |
| `android/` | The dashboard's renderer, which runs on the cooler |
| `packaging/` | udev rule, systemd unit, Arch `PKGBUILD`, Flatpak manifest |
| `monitoring/` | The Prometheus and Grafana stack |
| `tests/` | Unit tests. None needs the hardware |
| `firmware/` | ESP32 sensor firmware, a separate program (below) |

## Sensor firmware

`firmware/` holds the ESP32 sensor firmware that was [bamr87/sensor-mesh](https://github.com/bamr87/sensor-mesh), imported with its full history: cheap ESP32 nodes read environment sensors and publish JSON over MQTT, with a portable C core you can test on the PC. It is a separate program with its own [README](firmware/README.md), roadmap ([PRD](firmware/PRD.md)) and MIT licence, and nothing in the ryuoctl package, the single-file app or the Flatpak depends on it.

```bash
cd firmware
gcc -Wall -Wextra -Ilib/payload test/test_payload.c lib/payload/payload.c -o /tmp/test_payload && /tmp/test_payload
pio run                                                     # firmware for esp32dev (PlatformIO)
```

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t .   # no hardware needed
PYTHONPATH=src python3 -m ryuoctl status                    # against a real cooler
scripts/build-pyz.sh                                        # dist/ryuoctl.pyz
scripts/build-dash.sh                                       # rebuild the renderer jar (JDK + d8 + android.jar)
scripts/build-flatpak.sh                                    # build and install the Flatpak (--bundle: also dist/ryuoctl.flatpak)
# save a PNG of each page, then quit; inside the Flatpak the folder must be under ~/.var/app/io.github.bamr87.Ryuoctl/
RYUOCTL_GUI_SHOTS=~/.var/app/io.github.bamr87.Ryuoctl/shots RYUOCTL_GUI_SHOT_DELAY=30 flatpak run io.github.bamr87.Ryuoctl
```

## Contributing

Issues and pull requests are welcome. Branch from `main`, and add a test that needs no hardware. A new command, option, setting, variable, metric or adb command also needs its line in [docs/](docs/README.md); the tests name the one that is missing. [AGENTS.md](AGENTS.md) has the conventions and the safety rules.

## Credits and licence

GPL-3.0-or-later, except `firmware/`, which is MIT ([firmware/LICENSE](firmware/LICENSE)). Protocol research and `proto.py` by **FoxPodZ (foxpodz.de)**: <https://github.com/foxpodz/ryuo-iv-screen>. See [NOTICE.md](NOTICE.md); `ryuoctl about` shows the same credits.

The dashboard layer technique (an `app_process` SurfaceControl layer on the cooler) follows the stream receiver in [shorti1996/ryuo-display](https://github.com/shorti1996/ryuo-display). That project is a fuller desktop app with a web UI, tray icon and second-monitor mode.

ASUS, ROG and Ryuo are trademarks of ASUSTeK Computer Inc. This project is not affiliated with ASUS or Baiyi.
