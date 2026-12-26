# ryuoctl

Control the **ASUS ROG Ryuo IV** cooler's 6.67" AMOLED screen from Linux without ASUS software. ryuoctl shows live CPU, GPU, RAM, disk and fan readings on the screen, along with your own colours, brightness setting, layout, images and videos.

![The live dashboard](docs/img/dashboard.png)

- **A live dashboard** fills the whole panel: CPU and GPU ring gauges coloured by temperature, 2-minute usage and temperature graphs, per-thread load bars, VRAM and GPU power against the card's limit, memory, disk, network graphs, sensors and a clock (`ryuoctl dash on`).
- **Live telemetry** from the kernel's own sensors. AMD, Intel and NVIDIA are supported. On a desktop with integrated graphics, ryuoctl picks the discrete card.
- **Six widget slots** using any item the screen can render, including the ones ASUS's Info Hub never offers: GPU Power, Memory Utilization, Memory Frequency and disk temperature.
- **Custom readouts.** Put any number on the screen under your own label, read from a hwmon sensor, a file or a command.
- **Colours:** static, thermal (labels turn blue, green, yellow or red with temperature) or rainbow.
- **The fans' lights too.** A fixed colour, breathing, a rainbow or a colour that follows the temperature, and any of them can pulse to your music (`ryuoctl lights enable`). This works through the motherboard's ASUS AURA controller.
- **Your own media.** ryuoctl converts videos to the panel's native 2240×1080 HEVC format and uploads them. It also handles images, GIFs, playlists and the split-screen layout.
- **Background service.** A systemd user service keeps the screen fed. It survives unplugging, suspend and cooler reboots, and picks up config edits within a second.
- **Light while you play.** The service runs at the lowest CPU priority and needs about a millisecond a second. When a game keeps the GPU busy, game mode updates the screen every 2 s instead of every second (`telemetry.game_mode`, `telemetry.game_interval`).
- **A desktop app.** A GTK app, packaged as a Flatpak, covers everything the command line does, adds a live screenshot of the panel, and has a btop-style **Monitor** page with live CPU, GPU, memory, network and disk graphs. It shares one config file with the command line.
- **No dependencies.** The command line needs only Python 3.11+ and ships as one file, so it works on SteamOS and other read-only-root distributions without root.

## Install

### Desktop app (Flatpak)

The app, the command line and the background service in one Flatpak. Releases from 0.3.0 on attach `ryuoctl.flatpak`; download it and install it for your user (Flatpak fetches the GNOME runtime from Flathub if you don't have it):

```bash
flatpak install --user ryuoctl.flatpak
```

Or build it from a checkout and install it for your user:

```bash
git clone https://github.com/bamr87/ryuoctl && cd ryuoctl
scripts/build-flatpak.sh            # add --bundle to also write dist/ryuoctl.flatpak
```

![The desktop app's Status page](docs/img/app-status.png)

The first build compiles adb from source and takes a few minutes. Then open **ryuoctl** from the app menu and turn on **Run in the background** on the Status page. The app installs a systemd user unit, `ryuoctl-flatpak.service`, because Game Mode on SteamOS doesn't run desktop autostart entries.

The app has eight places to work:

| Page | What it does |
| --- | --- |
| Monitor | Live graphs of this PC, sampled by the app itself every 0.25 to 2 s (0.5 s by default, with pause): CPU usage and temperature over 2 minutes with a bar per thread, GPU usage and temperature with VRAM and power against the card's limit, memory with cache and swap, network up and down, disk read, write and use. It works whether or not the background service runs. It samples only while it can be seen, and pauses while a game runs and the window is in the background. There is no process list, because the Flatpak can't see the host's processes. |
| Status | A screenshot of the panel, live readings, the background service switch and its log, device and firmware |
| Screen | On/off, brightness, temperature unit, layout, widget colours and colour mode, clock time zone |
| Widgets | The six widget slots, and custom readouts |
| Media | Upload images, GIFs and videos (converted to HEVC with a progress bar), edit the playlists, delete files on the cooler |
| Dashboard | The live dashboard: on/off, frame rate, accent colour |
| Lights | The fans' LEDs: effect, colour, brightness, music, and which controller to use |
| Sensors and Telemetry (menu, Ctrl+,) | What was detected, names on the screen, update interval, game mode, GPU and disk to report, memory speed |

The command line is in the Flatpak too: `flatpak run --command=ryuoctl io.github.bamr87.Ryuoctl status`. Inside the sandbox it can only read files in `~/.var/app/io.github.bamr87.Ryuoctl/`, so upload media through the app, or use the standalone `ryuoctl` below.

**Permissions.** The Flatpak asks for raw device access (the screen and the fan lights' controller are hidraw devices, and adb needs USB), sound (lights that follow music listen to what the PC plays; Flatpak has no narrower permission, so this one covers playback and microphones too, and ryuoctl opens it only while **Follow music** is on), the network (adb's client and server talk over localhost), `~/.config/ryuoctl` (the shared config), `$XDG_RUNTIME_DIR/ryuoctl` (the service's state), and `~/.config/systemd/user` plus the systemd D-Bus API to manage its service. The last two let the app start any user service, so the Flatpak is not a tight sandbox. Flathub would likely ask for changes before accepting it.

### Command line, any distribution, including SteamOS

```bash
curl -fsSL https://raw.githubusercontent.com/bamr87/ryuoctl/main/install.sh | bash -s -- --service
```

This downloads the `ryuoctl.pyz` file from the latest release, checks its checksum, installs it as `~/.local/bin/ryuoctl`, and starts the background service. Nothing outside your home directory is changed.

The standalone command line and the Flatpak work together: they read the same config and state, and only one background service drives the screen at a time (a second one waits for the first to stop). The app's Status page tells you which one is running and can switch to its own.

### pipx

```bash
pipx install git+https://github.com/bamr87/ryuoctl
ryuoctl service install
```

### Arch

A `PKGBUILD` is in [`packaging/arch/`](packaging/arch/). It also installs the udev rule and the systemd user unit.

## Quick start

```bash
ryuoctl status          # is the cooler found, can I open it, is the service running?
ryuoctl sensors         # what will be sent, and what was detected
ryuoctl service install # start feeding the screen (survives reboots)
```

Then change things. The service applies each change within a second:

```bash
ryuoctl widgets "CPU Temperature" "GPU Temperature" "GPU Power" "Memory Utilization" "Date&Time" "CPU Speed Average"
ryuoctl set color-mode thermal       # static | thermal | rainbow
ryuoctl set title-color "#00FF9C"
ryuoctl set brightness 60            # 0-102
ryuoctl set unit f                   # Fahrenheit
ryuoctl screen off                   # and `on`
```

All settings live in `~/.config/ryuoctl/config.toml`. Every key is documented in [`config.example.toml`](config.example.toml). Run `ryuoctl config edit` to open the file; it is validated when you save.

![Thermal colour mode](docs/img/thermal.png)

## The live dashboard

The ASUS screen has only six fixed text widgets, and it caches background images, so it can't show live graphics. The dashboard gets around that:

```bash
ryuoctl dash on          # and `off`; needs adb (see below)
ryuoctl set dash-fps 30  # default 20 (about 30% of one of the cooler's four cores)
ryuoctl set dash-accent "#00E5FF"
```

ryuoctl copies a 16 KB renderer to the cooler's temporary folder and runs it with Android's `app_process`. Nothing is installed, and a cooler reboot removes it. The renderer draws its own layer above the ASUS UI at a steady frame rate, from about 1 KB/s of telemetry. Values glide toward each new reading, and the history graphs scroll smoothly.

The layer is shown only while telemetry keeps arriving. If ryuoctl stops, or you run `ryuoctl dash off`, the panel goes back to the ASUS screen and its widgets, which keep running underneath the whole time. To protect the AMOLED from burn-in, the whole layout slowly drifts a few pixels in an orbit, on a black background.

![Widgets over a custom video, without the dashboard](docs/img/media.png)

## Fan lights

The LEDs on the cooler's fans aren't connected to its USB cable. Their plug goes to an RGB header on the motherboard, so ryuoctl drives them through the board's ASUS AURA controller. This is off until you turn it on:

```bash
ryuoctl lights enable                    # and `disable`, `status`
ryuoctl set lights-mode thermal          # off (dark) | static | breathing | rainbow | thermal
ryuoctl set lights-color "#00E5FF"       # static and breathing; "" = the screen's label colour
ryuoctl set lights-brightness 60         # percent
ryuoctl set lights-music on              # pulse to whatever the PC is playing
ryuoctl set lights-music-style level     # onset (flash on bass hits) | level (follow the loudness)
```

`ryuoctl set --help` lists the other `lights-` keys, and the `[lights]` section of [`config.example.toml`](config.example.toml) explains each one. The app has them all on its **Lights** page. The background service runs the lights, applies changes as you make them, and keeps them going while the screen reconnects.

**What to expect:**

- All the fans show one colour. They share one channel of the controller, so a rainbow fades through its colours on every fan together instead of travelling round them.
- Music needs `parec`, from PulseAudio's client tools (it works with PipeWire, and the Flatpak includes it). The sound is measured in memory and never recorded or sent. `ryuoctl lights listen` shows what it hears without touching the lights. It follows all sound, so a game's explosions pulse the lights too.
- Close OpenRGB while ryuoctl controls the lights. If the fans stay dark after you used it, run `ryuoctl lights disable`, then `enable`.
- Nothing is saved on the board. `disable` leaves the last colour (or `exit_color`), and a full power-off brings back the board's own lighting.

**Boards.** Tested with the AURA controller `0b05:1bed` on a ROG Crosshair X870E Dark Hero, with the fans on the channel that OpenRGB calls "Aura Mainboard". Four older AURA controllers take the same commands according to OpenRGB's source, but nobody has tried them with ryuoctl, so it won't use one until you name it: `ryuoctl lights status` shows yours, then `ryuoctl set lights-controller 0b05:19af`. If nothing lights up, try another `lights-channel` (0-7), or a higher `lights-leds`. You may also need to copy the last line of the udev rule with your id. Fans on an addressable (ARGB) header aren't supported yet, and neither are boards from other makers; use OpenRGB for those.

## Your own images and videos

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

## Prometheus and Grafana

The background service can serve Prometheus metrics for this PC and the cooler: CPU (overall, per thread, temperatures, clock, power), GPU (usage, temperature, clock, power against its limit, VRAM, fan), memory and swap, disk and network counters, motherboard temperatures, fans, your custom readouts, and whether the screen and the dashboard are running. Anything that reads the Prometheus format can collect them: Prometheus, Grafana Alloy, VictoriaMetrics, Netdata or Telegraf.

```bash
ryuoctl set metrics on                                # serve http://127.0.0.1:9787/metrics (or use the app's Sensors and Telemetry dialog)
docker compose -f monitoring/compose.yml up -d        # or: podman compose -f monitoring/compose.yml up -d
```

Then open http://127.0.0.1:3002. The stack in [`monitoring/`](monitoring/) is Prometheus, scraping every 2 s and keeping 30 days, plus Grafana with the **ryuoctl: PC and cooler** dashboard already loaded. Both listen on 127.0.0.1 only. Viewing needs no login; to edit, sign in as `admin` / `admin` and Grafana asks you to change the password.

![The Grafana dashboard](docs/img/grafana.png)

Already run Grafana? Import [`monitoring/grafana/dashboards/ryuoctl.json`](monitoring/grafana/dashboards/ryuoctl.json) (Dashboards > New > Import) and pick your Prometheus data source; then add `127.0.0.1:9787` as a scrape target. The dashboard is generated by `monitoring/make_dashboard.py`; edit that, not the JSON.

To watch other machines on the same dashboard host, add their exporters to `monitoring/prometheus.yml`: node_exporter on Linux, macOS and BSD, windows_exporter on Windows. The exporter listens on loopback by default. Set `ryuoctl set metrics-listen :9787` only if a Prometheus on another machine must reach it, and check your firewall first.

## Custom readouts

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

Then add `"Fan Speed Pump"` to `widgets`. `ryuoctl widgets` lists every item available on your machine.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `NO PERMISSION` in `ryuoctl status` | Install the udev rule: `ryuoctl udev-rule --raw \| sudo tee /etc/udev/rules.d/70-ryuoctl.rules && sudo udevadm control --reload && sudo udevadm trigger`. SteamOS and most desktop sessions already grant access. |
| Screen goes back to the ASUS animation | Nothing is feeding it. The screen reverts after about 10 seconds without telemetry. Check `ryuoctl service status` and `ryuoctl service logs`. Expect about 8 seconds of the ASUS animation every time the service starts: it deliberately stays silent first so the firmware resets its session cleanly. |
| No fans or motherboard temperature | Your board's sensor driver isn't loaded. On ASUS boards try `asus_ec_sensors` or `nct6775` (`sudo modprobe nct6775`). |
| Black screen after choosing media | The file isn't on the cooler (`ryuoctl media ls`), or it's an H.264 video wider than 1920 px. Upload it through `ryuoctl media add`, which converts it. |
| `GPU Power` shows °C | This is a bug in the cooler's firmware. The number is watts. |
| Widgets vanish for 2 seconds every ~5 minutes | This is the firmware's burn-in protection for the AMOLED, and it is intended. |
| Windows/Armoury Crate on the same PC | Don't run both. Each one sends its own configuration. |
| The app says the service is off, but the screen works | An older `ryuoctl` (0.2 or earlier) is running the service. It keeps its state elsewhere. Update it, or switch to the app's service on the Status page. |
| Fan lights don't change | `ryuoctl lights status` says why. `NO PERMISSION`: install the udev rule again, because older versions didn't cover the lights' controller. Dark or flickering: close OpenRGB, then disable and enable the lights. |
| `unknown section(s): lights` | An older ryuoctl (0.3 or earlier) shares this config. Update it. |
| Dashboard doesn't appear | Run `ryuoctl status` and `ryuoctl service logs`. The dashboard needs adb to see the cooler (`adb devices` lists it as `cm16`). ryuoctl retries every 30 seconds. |

## Safety

ryuoctl sends only commands that have been tested on hardware. It cannot send the firmware-update, rotate or pump commands, and every frame passes through an encoder that cannot produce the malformed frames known to crash the cooler's service.

For the fan lights, ryuoctl sends the AURA controller two commands: "static mode" and "this colour". It has no code for the command that saves lighting to the board.

The cooler's adb is an unauthenticated **root** shell. ryuoctl uses it to push media into `/sdcard/pcMedia/` and, for the dashboard, to copy its renderer to `/data/local/tmp/` and run it. It never remounts or changes the system partition. Leave that partition alone, because there is no recovery path if it breaks.

Tested on firmware **V1.0.10** (hardware V1.1). Other firmware should work, since the device is matched by product id `1c76` under either vendor id, but it hasn't been tested. Please open an issue with your `ryuoctl info` output.

## How it works

The screen is a Rockchip RK3562 running Android 13. It talks to the PC as a USB HID device using HTTP-style text requests with JSON bodies, framed into 1024-byte reports. The PC sends a configuration once, then telemetry about once a second. If the telemetry stops, the screen reverts to its stock animation. The protocol was reverse-engineered and documented by **FoxPodZ** in [ryuo-iv-screen](https://github.com/foxpodz/ryuo-iv-screen) ([PROTOCOL.md](https://github.com/foxpodz/ryuo-iv-screen/blob/main/PROTOCOL.md)). ryuoctl uses that project's wire-format module unchanged and adds the Linux transport, sensors, service, media pipeline and packaging.

| Module | Role |
| --- | --- |
| `proto.py` | Wire format, from FoxPodZ (unmodified) |
| `device.py` | hidraw discovery and I/O, write pacing, reply matching, an allowlist of resources |
| `sensors.py` | sysfs/procfs telemetry |
| `lights.py`, `aura.py` | The fan lights: effects and music, and the AURA controller's two commands |
| `daemon.py` | The keep-alive service |
| `media.py` | ffmpeg conversion and adb upload |
| `dash.py` + `android/RyuoDash.java` | The live dashboard: adb lifecycle on the PC, and the renderer on the cooler (shipped as `assets/ryuoctl-dash.jar`) |
| `config.py`, `cli.py` | TOML config and the `ryuoctl` command |
| `runtime.py` | The service's shared state, lock and log in `$XDG_RUNTIME_DIR/ryuoctl/` |
| `metrics.py` | The Prometheus exporter (`[metrics]`), served by the background service |
| `monitoring/` | Prometheus + Grafana stack and the dashboard's generator |
| `gui/` | The desktop app (GTK 4 + libadwaita): edits the config, reads the state, manages the service over systemd's D-Bus API |
| `packaging/flatpak/` | Flatpak manifest, desktop entry, AppStream metadata and icon |
| `firmware/` | ESP32 sensor firmware that publishes readings as JSON over MQTT (see below) |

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

## Credits and licence

GPL-3.0-or-later, except `firmware/`, which is MIT ([firmware/LICENSE](firmware/LICENSE)). Protocol research and `proto.py` by **FoxPodZ (foxpodz.de)**: <https://github.com/foxpodz/ryuo-iv-screen>. See [NOTICE.md](NOTICE.md); `ryuoctl about` shows the same credits.

The dashboard layer technique (an `app_process` SurfaceControl layer on the cooler) follows the stream receiver in [shorti1996/ryuo-display](https://github.com/shorti1996/ryuo-display). That project is a fuller desktop app with a web UI, tray icon and second-monitor mode.

ASUS, ROG and Ryuo are trademarks of ASUSTeK Computer Inc. This project is not affiliated with ASUS or Baiyi.
