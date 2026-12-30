# Troubleshooting

> Symptoms on the screen, in the app and in the terminal, with the cause and the fix.

Start with `ryuoctl status`, then `ryuoctl service logs`. The first says what is missing, the second what the service tried.

| Symptom | Fix |
| --- | --- |
| `install.sh` stops with a 404 | No release is published yet. Build the file and install that: `scripts/build-pyz.sh && ./install.sh --from dist/ryuoctl.pyz` |
| `NO PERMISSION` in `ryuoctl status` | Install the udev rule: `ryuoctl udev-rule --raw \| sudo tee /etc/udev/rules.d/70-ryuoctl.rules && sudo udevadm control --reload && sudo udevadm trigger`. SteamOS and most desktop sessions already grant access. |
| Screen goes back to the ASUS animation | Nothing is feeding it. The screen reverts after about 10 seconds without telemetry. Check `ryuoctl service status` and `ryuoctl service logs`. Expect about 8 seconds of the ASUS animation every time the service starts: it deliberately stays silent first so the firmware resets its session cleanly. |
| No fans or motherboard temperature | Your board's sensor driver isn't loaded. On ASUS boards try `asus_ec_sensors` or `nct6775` (`sudo modprobe nct6775`). |
| Black screen after choosing media | The file isn't on the cooler (`ryuoctl media ls`), or it's an H.264 video wider than 1920 px. Upload it through `ryuoctl media add`, which converts it. |
| `GPU Power` shows °C | This is a bug in the cooler's firmware. The number is watts. |
| Widgets vanish for 2 seconds every ~5 minutes | This is the firmware's burn-in protection for the AMOLED, and it is intended. |
| Windows/Armoury Crate on the same PC | Don't run both. Each one sends its own configuration. |
| The app says the service is off, but the screen works | An older `ryuoctl` (0.2 or earlier) is running the service. It keeps its state elsewhere. Update it, or switch to the app's service on the Status page. |
| Dashboard doesn't appear | Run `ryuoctl status` and `ryuoctl service logs`. The dashboard needs adb to see the cooler (`adb devices` lists it as `cm16`). ryuoctl retries every 30 seconds. |
