# sensor-mesh

> Sensor Mesh's direction is to become the ultimate open home for all things open sensor telemetry: data, tools, resources and transparency, with host-testable ESP32 firmware, MQTT JSON and inspectable fleet telemetry for everyone ([constitution](docs/constitution.md) §1).

Cheap sensors, real telemetry: ESP32 nodes read environment sensors and publish JSON over MQTT to a broker the fleet can observe.

**Status:** foundation (phase 1). Part of the [bamr87 fleet](https://github.com/bamr87/bamr87).

**Home:** this firmware lives in [bamr87/ryuoctl](https://github.com/bamr87/ryuoctl) under `firmware/`, imported on 2026-12-03 with its full history from [bamr87/sensor-mesh](https://github.com/bamr87/sensor-mesh), where its earlier issues and pull requests stay. Its host test runs in ryuoctl's root CI (the `firmware` job). The workflows in `firmware/.github/` do not run from a subdirectory: they are kept as the reference for adopting the fleet kit at the root.

## Goals

- PlatformIO firmware for ESP32 publishing sensor readings over MQTT
- Host-testable payload/encoding core in portable C
- Bridge readings into fleet-observe dashboards

## Skills learned

- Embedded C on ESP32 (ESP-IDF/Arduino)
- MQTT and IoT messaging
- Power management and OTA updates
- Hardware-in-the-loop testing

## Fleet tie-in

Feeds sensor metrics into fleet-observe and fleet-mobile; deployable broker on fleet-infra.

## Quick start

```bash
host test via gcc (see CI); firmware: pio run
```

## How it grows

The roadmap lives in [PRD.md](PRD.md) and [features/features.yml](features/features.yml) (ids `SMESH-NNN`, most `status: planned`). Work arrives as pull requests from the hub's evolution and fan-out loops, the `@claude` handler, or the local `evolve` lane (off until `EVOLVE_ENABLED=true`). A human merges every PR. Rules: [docs/constitution.md](docs/constitution.md) · agent guide: [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
