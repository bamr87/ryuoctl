# Architecture

> How ryuoctl is built: the path of a reading, the modules, the two channels to the cooler, and where each reading comes from.

## The path of a reading

```mermaid
flowchart LR
  kernel["sysfs, procfs, nvidia-smi"] --> sensors["sensors.py"]
  custom["[[readout]] sources"] --> readouts["readouts.py"]
  config["config.toml"] --> daemon
  sensors --> daemon["daemon.py: the service"]
  readouts --> daemon
  daemon -->|"USB HID, once a second"| device["device.py + proto.py"] --> asus["ASUS UI on the cooler"]
  daemon -->|"adb, JSON lines"| dash["dash.py"] --> renderer["RyuoDash on the cooler"]
  daemon --> state["state.json, service.log"] --> front["cli.py, gui/"]
  front -->|writes| config
  sensors --> metrics["metrics.py"] -->|"HTTP /metrics"| prom["Prometheus"]
```

The command line and the app don't drive the screen. They write the config file and read the service's state, and the service does the rest. All they send to the cooler themselves is the handshake behind `ryuoctl info` and the media list, and the request that deletes a file. That is why a change needs a running service, and why the two front ends can't disagree. [The background service](service.md) describes that loop.

## Modules

| Module | Role |
| --- | --- |
| `proto.py` | The wire format, from FoxPodZ (foxpodz.de), <https://github.com/foxpodz/ryuo-iv-screen>, unmodified |
| `device.py` | Finds the hidraw node, paces the writes, matches replies to requests, and refuses any resource that is not on its list |
| `sensors.py` | Telemetry from sysfs and procfs |
| `readouts.py` | Custom readouts: hwmon, file and command sources |
| `gaming.py` | Decides when game mode starts and ends |
| `daemon.py` | The service |
| `runtime.py` | The service's lock, state, log and stop request |
| `media.py` | ffmpeg conversion, and everything that finds or calls adb |
| `dash.py`, `android/RyuoDash.java` | The live dashboard: its lifecycle over adb on the PC, and the renderer on the cooler, shipped as `assets/ryuoctl-dash.jar` |
| `config.py`, `cli.py` | The TOML config and the `ryuoctl` command |
| `metrics.py` | The Prometheus exporter, inside the service |
| `gui/` | The desktop app (GTK 4 and libadwaita): one `page_*.py` per page, `store.py` for the config, `service.py` for systemd over D-Bus |

Only `gui/` may import GTK. Everything else uses the standard library alone, which is what lets one file run on a read-only system.

## The two channels

**USB HID** carries the configuration and the telemetry. The screen is a Rockchip RK3562 running Android 13. It takes HTTP-style text requests with JSON bodies, framed into 1024-byte reports. FoxPodZ reverse-engineered the protocol and documented it in [PROTOCOL.md](https://github.com/foxpodz/ryuo-iv-screen/blob/main/PROTOCOL.md).

- The device is found by product id `1c76` with vendor id `0b05` or `1c75`, on interface 0. The vendor id changed between firmware releases, and `0b05` alone also matches the motherboard's lighting controller.
- Every frame goes through `proto.request()`, because a malformed one can crash the service on the cooler. `device.py` has no raw write path on purpose.
- Writes are at least 0.13 seconds apart, and a reply belongs to the request whose number is one lower.

**adb** carries files and the dashboard, because the HID channel has no working upload. It is a root shell with no login, so [README § Safety](../README.md#safety) lists every command ryuoctl runs over it, and `tests/test_docs.py` fails when the code runs one that is not listed.

## The dashboard

`dash.py` streams the jar to the cooler's `/data/local/tmp/`, starts it with Android's `app_process`, forwards a local port to its socket and sends one JSON object per update: the same telemetry the ASUS screen gets, plus names, time zone, accent colour, the load of each thread and VRAM. Nothing is installed, and the program ends with the adb shell that started it. It draws a layer above the ASUS UI and hides it when the telemetry stops, so the panel falls back to the widgets underneath.

After a change to `android/RyuoDash.java`, run `scripts/build-dash.sh` and commit the jar with it. The script takes its tools from `JAVA_HOME`, `R8_JAR` and `ANDROID_JAR`.

## Where the readings come from

A reading that can't be taken is sent as 0, which is what ASUS's own software does.

| Reading | Source |
| --- | --- |
| CPU usage | `/proc/stat` |
| CPU temperature | `k10temp`, else `zenpower`, `coretemp`, `cpu_thermal` or `acpitz` |
| CPU clock | `scaling_cur_freq` of every thread, averaged |
| CPU power | `zenpower`, else the RAPL counter, which most kernels let only root read |
| CPU voltage | A hwmon input labelled Vcore or similar |
| AMD GPU | `gpu_busy_percent`, the `amdgpu` hwmon and `mem_info_vram_*` |
| Intel GPU | The `i915` or `xe` hwmon and `gt_act_freq_mhz`. Usage is read from `gpu_busy_percent`, and is 0 where the driver has none |
| NVIDIA GPU | `nvidia-smi`, the first card |
| Memory | `/proc/meminfo`; DIMM temperature from `spd5118` or `jc42` |
| Disk | `statvfs` on `telemetry.disk_path`, `/sys/block/<disk>/stat` and the drive's own hwmon |
| Network | `/proc/net/dev`, without `lo`, `veth*`, `docker*`, `br-*` and `virbr*` |
| Motherboard | `asus_ec_sensors`, else a `nct6*`, `it86*`, `it87*` or `w83*` chip, else `acpitz` |
| Fans | Every hwmon fan except the GPU's |

With `gpu = "auto"` a discrete card wins over integrated graphics. An AMD card counts as discrete above 2 GB of VRAM.

`ryuoctl sensors` prints what was found on your PC.
