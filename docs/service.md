# The background service

> What keeps the screen fed: the units that start it, what happens when it starts, game mode, its files and its timings.

The cooler shows your configuration only while telemetry keeps arriving. After about 10 seconds of silence it goes back to the ASUS animation. So one process has to run all the time, on the desktop and in SteamOS's Game Mode alike, and that is a systemd **user** service.

## Which service

| Install | Unit | Turned on by |
| --- | --- | --- |
| Command line | `ryuoctl.service` | `ryuoctl service install` |
| Desktop app (Flatpak) | `ryuoctl-flatpak.service` | **Run in the background** on the Status page |
| Arch package | `ryuoctl.service`, in `/usr/lib/systemd/user/` | `systemctl --user enable --now ryuoctl` |
| No systemd | none | `ryuoctl run` from your session's autostart |

Only one drives the screen. A second one logs that another is already driving it, checks every 5 seconds, and takes over when the first stops.

## What happens when it starts

1. It takes the lock, starts the metrics server if that is on, and looks for the cooler every 3 seconds until it finds it.
2. It waits 8 seconds in silence. The cooler only leaves its standby screen when data arrives after a pause, so every start has this delay, with the ASUS animation on the screen.
3. It sends the whole configuration, then telemetry every `telemetry.interval` seconds.
4. After each update it checks the config file. A change to the look goes out as the smallest command that covers it; a change to the media, the layout or a name resends the configuration.
5. If the cooler is unplugged, reboots, or stops answering for 20 seconds, it closes the device and goes back to looking for it, keeping the lock.
6. When stopped, it tells the cooler that the host is leaving, and the panel returns to standby at once.

## Game mode

When the GPU has been at least 40% busy for 5 seconds, the service updates the screen every `telemetry.game_interval` seconds (2 by default) and pauses the rainbow animation. It goes back after 20 seconds under 15%, so a loading screen or a menu doesn't switch it. Other heavy GPU work counts as a game too, because the only signal is how busy the GPU is. A GPU whose driver doesn't report that reads as idle, so game mode never starts there. Turn it off with `game_mode = false`.

It is a light process in any case: it runs at nice 19 in the batch scheduling class, sleeps between updates, and reads the slow sensors (DIMM and NVMe temperatures) every 15 seconds at most.

## Its files

They live in `$XDG_RUNTIME_DIR/ryuoctl/`, where the host and the Flatpak see the same ones. A logout or a reboot clears them.

| File | Holds |
| --- | --- |
| `service.lock` | Locked for as long as a service runs. This is how everything else knows that one is up |
| `state.json` | The last state: `connected`, `device`, `telemetry`, `replies`, `dash`, `game`, `flatpak`, `pid`, `updated` |
| `service.log` | The log the app shows, cut to half when it passes 128 KiB. `ryuoctl service logs` reads the journal, and this file where there is no `journalctl` |
| `stop-request` | Written by `ryuoctl stop`. It names the install it is meant for |

## Stopping and reloading

`ryuoctl service stop` is the usual way. `SIGTERM` and `SIGINT` stop the service, and `SIGHUP` (`systemctl --user reload ryuoctl`) makes it read the config again. Inside the Flatpak systemd's signal never reaches the service, so its unit runs `ryuoctl stop`, which leaves `stop-request` for the service to find within a second.

## Timings

`tests/test_docs.py` checks these against the code.

| Constant | Seconds | What waits that long |
| --- | --- | --- |
| `daemon.RESET_SILENCE` | 8 | The silence at the start of a session. 3 was not always enough on firmware 1.0.10 |
| `daemon.SETTLE_AFTER_CONFIG` | 1.6 | The cooler rebuilding its screen after a configuration |
| `daemon.RECONNECT_DELAY` | 3 | Between attempts to find or reopen the cooler |
| `daemon.REPLY_WATCHDOG` | 20 | No reply for this long means a new session |
| `daemon.DASH_RETRY` | 30 | Between attempts to start the dashboard |
| `daemon.LOCK_RETRY` | 5 | Between checks while another service holds the lock |
| `daemon.STOP_POLL` | 1 | Between checks for `ryuoctl stop` |
| `device.MIN_WRITE_INTERVAL` | 0.13 | Between two writes, to stay under the cooler's 8 replies a second |
| `sensors.SLOW_TTL` | 15 | Between reads of the slow sensors |
| `gaming.ENTER_AFTER` | 5 | A busy GPU before game mode starts |
| `gaming.LEAVE_AFTER` | 20 | A quiet GPU before it ends |
