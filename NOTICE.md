# Notices

## ryuoctl

Copyright (C) 2026 ryuoctl contributors. Licensed under the GNU General Public License, version 3 or (at your option) any later version. See [LICENSE](LICENSE).

## firmware/ (sensor-mesh)

The ESP32 sensor firmware in `firmware/`, imported from <https://github.com/bamr87/sensor-mesh> with its history, is a separate program under its own licence: MIT, copyright (c) 2026 Amr Abdel. See [firmware/LICENSE](firmware/LICENSE). It is not part of the ryuoctl package, the single-file app or the Flatpak.

## Third-party: ryuo-iv-screen by FoxPodZ

`src/ryuoctl/proto.py` (the wire format) is taken unmodified from **FoxPodZ (foxpodz.de)** — <https://github.com/foxpodz/ryuo-iv-screen>, commit `1d05b7b9b118959106f2f5473844cb3ad014fbe0` — and the device behaviour ryuoctl relies on is documented in that project's [PROTOCOL.md](https://github.com/foxpodz/ryuo-iv-screen/blob/main/PROTOCOL.md).

It is licensed GPL-3.0-or-later with this additional term under section 7(b) of the GPL v3, reproduced from the original `LICENSE-ADDITIONAL-TERMS.md`:

> You must preserve the author attribution — "FoxPodZ (foxpodz.de)" and a link to <https://github.com/foxpodz/ryuo-iv-screen> — in every file from this repository that carries it, source code and documentation alike, and in the Appropriate Legal Notices (an "About", "Credits" or equivalent screen) of any work that displays them.

ryuoctl displays this attribution in `ryuoctl about`. Keep it there, and keep the header of `proto.py`, if you redistribute or modify ryuoctl.

## Acknowledgement: ryuo-display by shorti1996

The way the dashboard reaches the panel follows the stream receiver in <https://github.com/shorti1996/ryuo-display> (GPL-3.0-or-later): an `app_process` program on the cooler that puts a SurfaceControl layer on layer stack 0 above HomeUI. ryuoctl's `android/RyuoDash.java` is its own code. It copies no source from that project.

## Acknowledgement: OpenRGB

The meaning of the two AURA controller packets in `src/ryuoctl/aura.py`, and the list of related controllers, were checked against [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB) (GPL-2.0-or-later). ryuoctl copies no source from that project.

## Trademarks

ASUS, ROG and Ryuo are trademarks of ASUSTeK Computer Inc. ryuoctl is not affiliated with or endorsed by ASUS or Baiyi.
