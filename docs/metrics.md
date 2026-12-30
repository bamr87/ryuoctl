# Metrics

> Every Prometheus metric ryuoctl exports, with its labels and when it is missing, and the Prometheus and Grafana stack that reads them.

The background service serves the metrics once you turn them on:

```bash
ryuoctl set metrics on                    # http://127.0.0.1:9787/metrics
curl -s http://127.0.0.1:9787/metrics
```

Anything that reads the Prometheus text format can collect them: Prometheus, Grafana Alloy, VictoriaMetrics, Netdata or Telegraf. The sensors are read when a request arrives, and rates such as `ryuoctl_cpu_usage_ratio` cover the time since the previous request, so let one collector scrape it.

There is no login. The exporter listens on loopback by default. Run `ryuoctl set metrics-listen :9787` only when a Prometheus on another machine must reach it, and check your firewall first.

## Every metric

Values are in base units: bytes, hertz, seconds, and ratios from 0 to 1. A metric this PC has no sensor for is left out of the answer, except usage, clock, GPU power and GPU fan, which read 0.

### This PC

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `ryuoctl_info` | gauge | `version`, `cpu`, `gpu`, `host`, `flatpak` | Always 1. The labels say what was detected |
| `ryuoctl_host_uptime_seconds` | gauge | | Seconds since the PC started |
| `ryuoctl_load_average` | gauge | `period` | The load average over `1m`, `5m` and `15m` |
| `ryuoctl_cpu_usage_ratio` | gauge | | Busy time since the last scrape |
| `ryuoctl_cpu_thread_usage_ratio` | gauge | `thread` | The same for each thread. Numbers are zero-padded so they sort |
| `ryuoctl_cpu_temperature_celsius` | gauge | `sensor` | `core` is the hottest core or die, `package` the package |
| `ryuoctl_cpu_frequency_hertz` | gauge | | The average clock of all threads |
| `ryuoctl_cpu_power_watts` | gauge | | Package power. Usually missing, because most kernels let only root read it |
| `ryuoctl_cpu_voltage_volts` | gauge | | Core voltage, where the board reports it |
| `ryuoctl_gpu_usage_ratio` | gauge | `gpu` | How busy the GPU is |
| `ryuoctl_gpu_temperature_celsius` | gauge | `gpu` | The junction temperature where the card has one |
| `ryuoctl_gpu_frequency_hertz` | gauge | `gpu` | Core clock |
| `ryuoctl_gpu_power_watts` | gauge | `gpu` | Board power |
| `ryuoctl_gpu_power_limit_watts` | gauge | `gpu` | The board's power limit |
| `ryuoctl_gpu_fan_rpm` | gauge | `gpu` | Fan speed, 0 when it is stopped. On NVIDIA this is a percentage, which is what `nvidia-smi` gives |
| `ryuoctl_gpu_voltage_volts` | gauge | `gpu` | Core voltage. Missing on NVIDIA |
| `ryuoctl_gpu_memory_used_bytes` | gauge | `gpu` | VRAM in use |
| `ryuoctl_gpu_memory_total_bytes` | gauge | `gpu` | VRAM size |
| `ryuoctl_memory_total_bytes` | gauge | | RAM size |
| `ryuoctl_memory_used_bytes` | gauge | | Total minus available |
| `ryuoctl_memory_available_bytes` | gauge | | What new programs can still get |
| `ryuoctl_memory_cached_bytes` | gauge | | Page cache the kernel can drop |
| `ryuoctl_memory_temperature_celsius` | gauge | | The hottest DIMM. Needs the `spd5118` or `jc42` driver |
| `ryuoctl_swap_total_bytes` | gauge | | Swap size |
| `ryuoctl_swap_used_bytes` | gauge | | Swap in use |
| `ryuoctl_disk_size_bytes` | gauge | `device` | Size of the filesystem behind `telemetry.disk_path` |
| `ryuoctl_disk_used_bytes` | gauge | `device` | Used space on it |
| `ryuoctl_disk_temperature_celsius` | gauge | `device` | The drive's temperature |
| `ryuoctl_disk_read_bytes_total` | counter | `device` | Bytes read since the PC started |
| `ryuoctl_disk_written_bytes_total` | counter | `device` | Bytes written |
| `ryuoctl_disk_io_time_seconds_total` | counter | `device` | Time the disk was busy |
| `ryuoctl_network_receive_bytes_total` | counter | | Bytes received, without loopback, container and bridge interfaces |
| `ryuoctl_network_transmit_bytes_total` | counter | | Bytes sent, counted the same way |
| `ryuoctl_board_temperature_celsius` | gauge | `sensor` | `board` and `chipset` |
| `ryuoctl_fan_rpm` | gauge | `fan` | Each motherboard fan |
| `ryuoctl_readout_value` | gauge | `label` | Each [custom readout](configuration.md#custom-readouts), scaled and rounded |

### The cooler and the service

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `ryuoctl_service_up` | gauge | | 1 while a service drives the screen |
| `ryuoctl_screen_connected` | gauge | | 1 while the service is connected to the cooler |
| `ryuoctl_screen_dashboard_running` | gauge | | 1 while the live dashboard runs on the cooler |
| `ryuoctl_screen_enabled` | gauge | | 1 when the config has the panel on |
| `ryuoctl_screen_brightness` | gauge | | The configured brightness, 0 to 102 |
| `ryuoctl_screen_replies_total` | counter | | Replies from the cooler. It starts again when the service reconnects |
| `ryuoctl_game_mode` | gauge | | 1 while [game mode](service.md#game-mode) is on |
| `ryuoctl_scrape_duration_seconds` | gauge | | How long this scrape took to read the sensors |

Counters need `rate()`:

```promql
rate(ryuoctl_network_receive_bytes_total[1m])                      # bytes a second
ryuoctl_gpu_memory_used_bytes / ryuoctl_gpu_memory_total_bytes     # share of VRAM in use
rate(ryuoctl_screen_replies_total[1m]) == 0                        # the cooler stopped answering
```

## The Prometheus and Grafana stack

[`monitoring/`](../monitoring/) runs both, with the **ryuoctl: PC and cooler** dashboard loaded:

```bash
docker compose -f monitoring/compose.yml up -d        # or: podman compose -f monitoring/compose.yml up -d
```

| Service | Address | Notes |
| --- | --- | --- |
| Grafana | http://127.0.0.1:3002 | Viewing needs no login. To edit, sign in as `admin` / `admin`; Grafana asks you to change the password |
| Prometheus | http://127.0.0.1:9791 | Scrapes every 2 seconds and keeps 30 days, up to 1 GB |

Both use the host's network, so that Prometheus can reach the exporter on loopback, and both listen on 127.0.0.1 only.

**Grafana you already run:** import [`monitoring/grafana/dashboards/ryuoctl.json`](../monitoring/grafana/dashboards/ryuoctl.json) (Dashboards > New > Import), pick your Prometheus data source, and add `127.0.0.1:9787` as a scrape target. `monitoring/make_dashboard.py` generates that file; edit the script, not the JSON.

**Other machines:** add their exporters to [`monitoring/prometheus.yml`](../monitoring/prometheus.yml): node_exporter on Linux, macOS and BSD, windows_exporter on Windows, or another PC's ryuoctl.
