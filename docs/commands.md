# Commands

> Every `ryuoctl` command: what it does, its options, what it writes and how it exits.

`ryuoctl COMMAND --help` prints the options of one command, and `ryuoctl --version` prints the version. Commands that change a setting write [the config file](configuration.md); the running service applies the change within a second. When no service runs, they say so, and nothing changes on the screen until one does.

| Command | What it does |
| --- | --- |
| `ryuoctl status` | Is the cooler found, can you open it, is the service running? |
| `ryuoctl info` | What the cooler says about itself |
| `ryuoctl sensors` | What is measured on this PC, and what was detected |
| `ryuoctl widgets` | List or set the six widget slots |
| `ryuoctl set` | Change one setting |
| `ryuoctl screen` | Turn the panel on or off |
| `ryuoctl dash` | Turn the live dashboard on or off |
| `ryuoctl media` | Images and videos on the cooler |
| `ryuoctl config` | Print, show or edit the config file |
| `ryuoctl init` | Write a default config file |
| `ryuoctl service` | Install and control the background service |
| `ryuoctl run` | Run the service in this terminal |
| `ryuoctl stop` | Ask the running service to stop |
| `ryuoctl udev-rule` | Print the rule that lets you open the device without root |
| `ryuoctl about` | Version, licence and credits |

## Look

### `ryuoctl status`

Prints the device and its USB id, whether you may open it, its firmware, the service, the dashboard, the systemd units, adb, and the path of the config file.

- `ryuoctl status --no-probe` leaves out the firmware line, so nothing is sent to the cooler.

It exits 1 when the cooler isn't found, can't be opened or doesn't answer. A stopped service is not an error.

### `ryuoctl info`

Prints the cooler's handshake reply as JSON: firmware and hardware version, product, and the media on it. Attach it to a bug report about another firmware.

- `ryuoctl info --serial` keeps the serial number, which is otherwise removed.

### `ryuoctl sensors`

Samples the sensors twice, a second apart (rates need two samples), and prints the readings with the chip or driver each came from. The last block lists every fan and custom readout by its widget name.

- `ryuoctl sensors --json` prints what was detected and the exact telemetry as JSON.

A reading that can't be taken prints as `-` or 0. [Where the readings come from](architecture.md#where-the-readings-come-from) names the driver behind each.

## Change the screen

### `ryuoctl widgets`

With no arguments, lists the current slots, the 16 built-in items, and the fans and custom readouts of this PC. With arguments, sets the slots in screen order, at most six. `-` leaves a slot empty, and commas separate items as well as spaces do.

```bash
ryuoctl widgets "CPU Temperature" "GPU Power" - "Date&Time"
```

### `ryuoctl set`

`ryuoctl set KEY VALUE` changes one setting, checks the whole config and saves it. [The keys](configuration.md#every-key) are listed with the config keys they change. It rewrites the file, so your own comments in it are lost; edit the file by hand to keep them.

### `ryuoctl screen`

`ryuoctl screen on` and `ryuoctl screen off` set `screen.enabled`. The service keeps running while the panel is off.

### `ryuoctl dash`

`ryuoctl dash on`, `off` or `status`. `on` fails when adb isn't installed. The dashboard takes a few seconds to appear, and `ryuoctl service logs` shows its progress.

## Media

Only `add` needs [adb](../README.md#your-own-images-and-videos). `ls` and `rm` use the USB HID channel, and `use` edits the config.

### `ryuoctl media ls`

Lists the files on the cooler, yours and ASUS's presets. `*` marks what is in a playlist.

### `ryuoctl media add`

`ryuoctl media add FILE...` converts videos and uploads the files. Accepted types: `.mp4`, `.mkv`, `.mov`, `.webm`, `.avi`, `.m4v`; `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`; `.gif`. A name keeps its letters, digits, `.`, `_` and `-`; the rest becomes `_`, it is cut at 48 characters, and one that starts with `RYUO` gets `my_` in front, because the cooler looks those up among its presets.

- `--use` shows the files now and replaces the playlist; `--append` adds them to it. Give one or the other. With neither, the files are uploaded and not shown.
- `--zone 2` targets the side strip of the split layout (default 1). With `--use` or `--append` it also switches the layout to split.
- `--no-convert` uploads a video as it is. It must be an `.mp4` the panel can decode.

A video is cropped to fill its target: 2240×1080 for the full layout, 1606×1080 for zone 1 and 634×1080 for zone 2.

### `ryuoctl media use`

`ryuoctl media use NAME...` sets the playlist from names already on the cooler. `-` empties it.

- `--play-mode single`, `random` or `cycle`. An empty playlist must be `single`, because the other modes black-screen the cooler.
- `--zone 2` sets the side strip and switches to the split layout.

### `ryuoctl media rm`

`ryuoctl media rm NAME...` deletes files from the cooler and from both playlists. There is no undo on the cooler.

## The config file

### `ryuoctl config`

`ryuoctl config path` prints where the file is, `ryuoctl config show` prints the settings in force with every default filled in, and `ryuoctl config edit` opens the file in `$VISUAL`, `$EDITOR` or `nano` and checks it afterwards.

### `ryuoctl init`

Writes a config file with every default. It refuses to replace one that exists unless you pass `ryuoctl init --force`. You rarely need it: every key is optional, and `ryuoctl service install` writes the file when there is none.

## The service

[How the service behaves](service.md) covers the units, the files and the log.

### `ryuoctl service`

`ryuoctl service install` writes the systemd user unit `ryuoctl.service` for this copy of ryuoctl, enables it and starts it. `uninstall` stops and removes it and keeps the config. `start`, `stop`, `restart` and `status` pass through to `systemctl --user`. `logs` prints the last 50 lines.

Inside the Flatpak this command does nothing but say so: the app's Status page has the switch.

### `ryuoctl run`

Runs the service in the foreground, for a session without systemd or to watch the log. Ctrl+C stops it. `-v` and `--verbose` are accepted and change nothing yet.

### `ryuoctl stop`

Asks the running service of this install to stop and waits for it. `ryuoctl stop --timeout 30` waits longer than the default 15 seconds. A service that belongs to the other install (Flatpak or command line) is left alone.

## Setup

### `ryuoctl udev-rule`

Prints the udev rule, with the commands that install it on stderr. `ryuoctl udev-rule --raw` prints the rule alone, for a pipe:

```bash
ryuoctl udev-rule --raw | sudo tee /etc/udev/rules.d/70-ryuoctl.rules
sudo udevadm control --reload && sudo udevadm trigger
```

### `ryuoctl about`

Prints the version, the licence and the credits. The credit to FoxPodZ is a term of the licence ([NOTICE.md](../NOTICE.md)).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | It worked |
| 1 | It failed; the reason is one line on stderr that starts with `ryuoctl:` |
| 2 | The command line was wrong |
| 130 | You pressed Ctrl+C |

The single-file `ryuoctl.pyz` exits 0 in place of 1 and 130, because its launcher drops the code. A script that needs the code should use a pip or pipx install.
