# Configuration

> Every key of `config.toml` with its default and limits, the name `ryuoctl set` knows it by, custom readouts, and the environment variables.

The file is `~/.config/ryuoctl/config.toml` (`ryuoctl config path` prints it). Every key is optional, and [`config.example.toml`](../config.example.toml) is a commented copy to start from. The service re-reads the file within a second of a save. An unknown section or key, or a value it checks and refuses, keeps the old settings in force and puts the reason in the log.

The command line, the app and the service share this one file. In the Flatpak it is still the host's `~/.config/ryuoctl/`.

## Every key

"Checked" values are refused when they are wrong. The rest are taken as they are.

### `[screen]`

| Key | `ryuoctl set` | Default | Values |
| --- | --- | --- | --- |
| `enabled` | `ryuoctl screen` | `true` | `false` turns the panel off |
| `brightness` | `brightness` | `85` | 0 to 102, checked. 100 is about 98% of full, and 102 is the maximum |
| `unit` | `unit` | `"Celsius"` | `Celsius` or `Fahrenheit`, checked. `set` also takes `c` and `f` |
| `layout` | `layout` | `"full"` | `full` or `split`, checked. Split is a 1606×1080 main face and a 634×1080 side strip |
| `media` | `ryuoctl media use` | `[]` | Files on the cooler, by bare name. Empty is a black background |
| `play_mode` | `play-mode` | `"Single"` | `Single`, `Random` or `Cycle`, checked. Must be `Single` while `media` is empty |
| `media2` | `ryuoctl media use --zone 2` | `[]` | The side strip's files. Used in the split layout only |
| `play_mode2` | `play-mode2` | `"Single"` | As `play_mode`, for `media2` |
| `widgets` | `ryuoctl widgets` | see below | At most six items in screen order, checked. `""` leaves a slot empty |
| `title_color` | `title-color` | `"#E5252B"` | Widget labels: `#RRGGBB` or `#AARRGGBB`, checked |
| `content_color` | `content-color` | `"#FFFFFF"` | Widget values, in the same form, checked |
| `color_mode` | `color-mode` | `"static"` | `static`, `thermal` or `rainbow`, checked |
| `thermal_source` | `thermal-source` | `"max"` | What thermal mode follows: `cpu`, `gpu` or `max`, checked |
| `rainbow_speed` | `rainbow-speed` | `0.05` | Hue turns per second in rainbow mode |
| `time_zone` | `time-zone` | `""` | The clock's zone as an IANA name such as `America/Denver`. Empty is this PC's |

The default widgets are CPU Temperature, GPU Temperature, CPU Usage, GPU Usage, Memory Utilization and Date&Time. `ryuoctl widgets` lists every item.

In thermal mode the labels are blue below 34 °C, green below 61, yellow below 81 and red below 96, and blink from there up.

### `[telemetry]`

| Key | `ryuoctl set` | Default | Values |
| --- | --- | --- | --- |
| `interval` | `interval` | `1.0` | Seconds between updates, 0.5 to 5, checked |
| `cpu_name` | `cpu-name` | `""` | The name shown for the CPU. Empty detects it |
| `gpu_name` | `gpu-name` | `""` | The name shown for the GPU. Empty detects it |
| `gpu` | `gpu` | `"auto"` | Which GPU to read: `auto` (a discrete one first), `amd`, `intel`, `nvidia`, `none`, or a card such as `card1` |
| `disk_path` | `disk-path` | `""` | A path on the disk to report. Empty is your home directory's |
| `memory_speed` | `memory-speed` | `0` | MT/s for the Memory Frequency widget. Reading it needs root, so set it by hand |
| `game_mode` | file only | `true` | Ease off while a game keeps the GPU busy ([game mode](service.md#game-mode)) |
| `game_interval` | file only | `2.0` | Seconds between updates in game mode, 1 to 5, checked |

### `[dash]`

| Key | `ryuoctl set` | Default | Values |
| --- | --- | --- | --- |
| `enabled` | `ryuoctl dash` | `false` | The live dashboard. It needs adb |
| `fps` | `dash-fps` | `20` | Frames a second, 5 to 60, checked |
| `accent` | `dash-accent` | `""` | The label colour. Empty is `screen.title_color` |

### `[metrics]`

| Key | `ryuoctl set` | Default | Values |
| --- | --- | --- | --- |
| `enabled` | `metrics` | `false` | Serve [Prometheus metrics](metrics.md). `set` takes `on` and `off` |
| `listen` | `metrics-listen` | `"127.0.0.1:9787"` | `host:port`, checked. `:9787` listens on every interface, with no login |

## Custom readouts

Each `[[readout]]` turns one number into a widget called `Fan Speed <label>`, which the screen draws under your label with the unit RPM.

| Key | Needed | Meaning |
| --- | --- | --- |
| `label` | yes | The text on the screen, up to 50 characters |
| `source` | yes | Where the number comes from (below) |
| `scale` | no | Multiplies the number, for example `0.001` for millidegrees. The result is rounded to a whole number |
| `every` | no | Seconds a reading is kept: 1 by default, 5 for a command |

| Source | Reads |
| --- | --- |
| `hwmon:<chip>/<file>` | A file of the hwmon chip with that name, such as `hwmon:nct6799/fan2_input` |
| `file:<path>` | The first number in a file |
| `command:<shell command>` | The first number the command prints. It gets one second, and it runs in a shell as you |

A source that fails keeps its last value, or 0 if it never had one. To see the chip names: `grep . /sys/class/hwmon/hwmon*/name`.

```toml
[[readout]]
label = "Players"
source = "command:curl -s http://localhost:8080/players"
every = 10
```

Then put `Fan Speed Players` in a widget slot.

## Limits that span keys

- The whole configuration must fit one 1024-byte report, or the cooler drops it. `ryuoctl set` refuses a config that is too large: use fewer or shorter media names.
- `Random` and `Cycle` with an empty playlist black-screen the cooler, so they are refused.

## Environment variables

| Variable | Effect |
| --- | --- |
| `RYUOCTL_CONFIG` | Use this config file instead of the usual one |
| `RYUOCTL_ADB` | Use this adb. Otherwise: the one on `PATH`, then `~/.local/opt/platform-tools/adb`, then `~/Android/Sdk/platform-tools/adb` |
| `RYUOCTL_BIN_DIR` | Where `install.sh` puts `ryuoctl` (default `~/.local/bin`) |
| `RYUOCTL_GUI_SHOTS` | The app saves a PNG of each page to this folder and quits. The folder must exist |
| `RYUOCTL_GUI_SHOT_DELAY` | Seconds before the first one (default 4) |
| `RYUOCTL_GUI_SHOT_SIZE` | Window size for them, such as `880x1400` |
| `RYUOCTL_GUI_SHOT_PAGES` | Which pages, separated by commas (default `monitor,status,screen,widgets,media,dashboard`) |

`XDG_CONFIG_HOME` and `XDG_RUNTIME_DIR` move the config file and the [service's files](service.md#its-files), as in any desktop program. `VISUAL` and `EDITOR` choose the editor of `ryuoctl config edit`, and `TZ` the clock's zone when `time_zone` is empty.
