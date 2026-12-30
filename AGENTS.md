<!-- AGENTS.md is the canonical agent instructions file for this repo (UPS-AGENT-07/08). Keep the `##` headings. -->

# ryuoctl

Guidance for AI coding agents (Claude Code, Copilot, Cursor) working in ryuoctl.

## What this repo is

ryuoctl controls the **ASUS ROG Ryuo IV** cooler's AMOLED screen from Linux, SteamOS included, with no ASUS software. It does telemetry widgets, colours, the user's media, a live dashboard rendered on the cooler, a background systemd user service, a GTK/Flatpak desktop app and a Prometheus exporter. [README.md](README.md) is the user manual. The wire format comes from [FoxPodZ/ryuo-iv-screen](https://github.com/foxpodz/ryuo-iv-screen) (`PROTOCOL.md`). Done means the behaviour is implemented, covered by a hardware-free unit test, and described in README.md and CHANGELOG.md.

## Stack & commands

Python 3.11+, **standard library only** for the command line and the service (`dependencies = []` in `pyproject.toml`). The desktop app needs PyGObject with GTK 4 and libadwaita, which the Flatpak provides. The on-cooler renderer is Java (`android/RyuoDash.java`), compiled to dex.

```bash
PYTHONPATH=src python -W error::ResourceWarning -m unittest discover -s tests -t . -v   # unit tests, no hardware (what CI runs)
scripts/build-pyz.sh && python dist/ryuoctl.pyz --version                            # single-file app
python -m pip install build && python -m build                                       # wheel + sdist
shellcheck install.sh scripts/*.sh                                                   # shell lint
scripts/build-dash.sh          # rebuild src/ryuoctl/assets/ryuoctl-dash.jar after changing android/RyuoDash.java (needs JDK, r8, android.jar)
scripts/build-flatpak.sh       # build and install the Flatpak locally (--bundle writes dist/ryuoctl.flatpak)
python monitoring/make_dashboard.py   # regenerate monitoring/grafana/dashboards/ryuoctl.json (never edit the JSON)
```

CI (`.github/workflows/ci.yml`) runs the tests on Python 3.11–3.14, builds the pyz and the wheel, runs shellcheck, and recompiles the renderer. `release.yml` runs on a `v*` tag. The tag must equal `ryuoctl.__version__`, and the Flatpak metainfo must have a matching `<release>` entry.

## Layout

- `src/ryuoctl/`: the package. `proto.py` is the wire format, `device.py` is hidraw I/O, `sensors.py` and `readouts.py` gather telemetry, `daemon.py` and `runtime.py` are the service and its lock and state, `config.py` handles TOML load, validate and save, `media.py` handles adb upload and ffmpeg conversion, `dash.py` is the dashboard host side, `metrics.py` is the Prometheus exporter, `cli.py` is the command line, and `gui/` is the GTK app (one `page_*.py` per page).
- `src/ryuoctl/assets/ryuoctl-dash.jar`: the **committed** renderer binary that gets shipped. It is built from `android/RyuoDash.java`.
- `tests/`: `unittest` suites with fakes in `tests/helpers.py`. No test may need real hardware, adb or ffmpeg.
- `packaging/`: the udev rule, the systemd unit, the Arch `PKGBUILD` and the Flatpak manifest, metainfo and desktop file.
- `monitoring/`: the Prometheus + Grafana compose stack, with the dashboard generator `make_dashboard.py`.
- `scripts/`: the pyz, renderer and Flatpak builds. `install.sh` is the no-root installer.
- `docs/`: the reference ([index](docs/README.md)): commands, configuration, the service, metrics, troubleshooting and architecture. `docs/img/` holds the screenshots.

## Conventions

- **Commits:** Conventional Commits, `type(scope): description` (`feat`/`fix`/`docs`/`refactor`/`test`/`chore`/`ci`/`perf`). Branch from `main` and open a PR; never push to `main` directly.
- **No runtime dependencies** in the command line or the service. Use the standard library, and keep GTK imports inside `gui/`.
- **`proto.py` is third-party code** taken unmodified from FoxPodZ (see [NOTICE.md](NOTICE.md)). Keep its header and the attribution in `ryuoctl about` and the app's About dialog. That is a GPL-3.0 section 7(b) term.
- **Hardware safety:**
  - Never widen the udev rule to vendor `0b05` alone, because that also matches the motherboard's Aura controller.
  - The cooler's adb is an unauthenticated root shell. Media goes only to `/sdcard/pcMedia/`, and the renderer only to `/data/local/tmp/`. Don't add new adb commands without saying so in the PR and in the README's **Safety** table, which the tests hold.
  - The config frame must fit one 1024-byte HID report (`config.check_fits`).
- **Renderer:** when `android/RyuoDash.java` changes, rebuild the jar with `scripts/build-dash.sh` and commit both files in the same PR.
- **Config:** every key is documented in `config.example.toml` and validated in `config.validate()`. Add both together.
- **Flatpak:** a new sandbox permission (`finish-args`) must be named in the README's **Permissions** paragraph.
- **Docs:** README-First, README-Last. Read README.md before changing a feature, and update it in the same PR. README.md stays under 2,000 words, and the detail goes in `docs/`. `tests/test_docs.py` compares the documents with the code: a new command, option, setting, `RYUOCTL_*` variable, metric or adb command needs its line in the same PR. Add a line to `CHANGELOG.md` for user-visible changes, under the next version heading in the existing `## X.Y.Z — YYYY-MM-DD` style (the changelog is hand-written).
- Don't leave empty exception handlers that hide device errors. Catch the specific exception and log it.

## Fleet context

This repo is one of ~40 managed by the [bamr87/bamr87 hub](https://github.com/bamr87/bamr87) (registry: `_data/projects.yml`, see bamr87/bamr87#1091; tiered baseline: `docs/STANDARDS.md`; the Universal Project Standard: `docs/specs/`). Commit and push changes **here** first. The hub only bumps its pointer afterwards. Prefer the hub's shared kits in `templates/` over hand-rolled equivalents. Gaps against the standard are tracked in #9.

## Standard deviations

- **Hand-written `CHANGELOG.md`**, with no release-please yet. Releases are cut by pushing a `v*` tag.
- **Committed binary**: `src/ryuoctl/assets/ryuoctl-dash.jar` ships from the repo (provenance check in #7).
- **UPS-DOC-04**: `NOTICE.md` stays at the root. It carries the attribution that the GPL section 7(b) term requires, and the wheel and the single-file app ship it.
- **Standard-library-only runtime** on purpose, so the single-file app runs on read-only-root distributions like SteamOS.

## Governance

The governance kit (`docs/constitution.md`, `docs/amendments/`) is not adopted yet (#9). Until it is, README.md and this file are the rules. The product requirements are in `PRD.md`, and the feature catalog is `features/features.yml` (ids `RYUO-NNN`), once #13 lands. The PRD's "Feature catalog" block is generated (`python3 <bamr87/bamr87>/tools/governance_lint.py prd-sync . --write`). Never hand-edit it. Agents propose changes. Only the maintainer merges.
