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
- **No dependencies.** It needs only Python 3.11+ and ships as one file, so it works on SteamOS and other read-only-root distributions without root.

## Install

### Any distribution, including SteamOS

```bash
curl -fsSL https://raw.githubusercontent.com/bamr87/ryuoctl/main/install.sh | bash -s -- --service
```

This downloads the `ryuoctl.pyz` file from the latest release, checks its checksum, installs it as `~/.local/bin/ryuoctl`, and starts the background service. Nothing outside your home directory is changed.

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
| Dashboard doesn't appear | Run `ryuoctl status` and `ryuoctl service logs`. The dashboard needs adb to see the cooler (`adb devices` lists it as `cm16`). ryuoctl retries every 30 seconds. |

## Safety

ryuoctl sends only commands that have been tested on hardware. It cannot send the firmware-update, rotate or pump commands, and every frame passes through an encoder that cannot produce the malformed frames known to crash the cooler's service.

The cooler's adb is an unauthenticated **root** shell. ryuoctl uses it to push media into `/sdcard/pcMedia/` and, for the dashboard, to copy its renderer to `/data/local/tmp/` and run it. It never remounts or changes the system partition. Leave that partition alone, because there is no recovery path if it breaks.

Tested on firmware **V1.0.10** (hardware V1.1). Other firmware should work, since the device is matched by product id `1c76` under either vendor id, but it hasn't been tested. Please open an issue with your `ryuoctl info` output.

## How it works

The screen is a Rockchip RK3562 running Android 13. It talks to the PC as a USB HID device using HTTP-style text requests with JSON bodies, framed into 1024-byte reports. The PC sends a configuration once, then telemetry about once a second. If the telemetry stops, the screen reverts to its stock animation. The protocol was reverse-engineered and documented by **FoxPodZ** in [ryuo-iv-screen](https://github.com/foxpodz/ryuo-iv-screen) ([PROTOCOL.md](https://github.com/foxpodz/ryuo-iv-screen/blob/main/PROTOCOL.md)). ryuoctl uses that project's wire-format module unchanged and adds the Linux transport, sensors, service, media pipeline and packaging.

| Module | Role |
| --- | --- |
| `proto.py` | Wire format, from FoxPodZ (unmodified) |
| `device.py` | hidraw discovery and I/O, write pacing, reply matching, an allowlist of resources |
| `sensors.py` | sysfs/procfs telemetry |
| `daemon.py` | The keep-alive service |
| `media.py` | ffmpeg conversion and adb upload |
| `dash.py` + `android/RyuoDash.java` | The live dashboard: adb lifecycle on the PC, and the renderer on the cooler (shipped as `assets/ryuoctl-dash.jar`) |
| `config.py`, `cli.py` | TOML config and the `ryuoctl` command |

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t .   # no hardware needed
PYTHONPATH=src python3 -m ryuoctl status                    # against a real cooler
scripts/build-pyz.sh                                        # dist/ryuoctl.pyz
scripts/build-dash.sh                                       # rebuild the renderer jar (JDK + d8 + android.jar)
```

## Credits and licence

GPL-3.0-or-later. Protocol research and `proto.py` by **FoxPodZ (foxpodz.de)**: <https://github.com/foxpodz/ryuo-iv-screen>. See [NOTICE.md](NOTICE.md); `ryuoctl about` shows the same credits.

The dashboard layer technique (an `app_process` SurfaceControl layer on the cooler) follows the stream receiver in [shorti1996/ryuo-display](https://github.com/shorti1996/ryuo-display). That project is a fuller desktop app with a web UI, tray icon and second-monitor mode.

ASUS, ROG and Ryuo are trademarks of ASUSTeK Computer Inc. This project is not affiliated with ASUS or Baiyi.
