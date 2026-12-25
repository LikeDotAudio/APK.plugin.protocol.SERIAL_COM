# PLUGIN.SERIAL_COM contracts

← [Standards and Protocols](INDEX.md) · [Wiki home](../README.md) · [Repo README](../../README.md)

Every contract that this code keeps. The paths are under `SRC/`.

## MQTT topics (under `APK.audio/System/Protocols/serial_com/`)

| Topic | Direction | Retained | Payload | Kept by |
|---|---|---|---|---|
| `incoming/ports` | publish | yes | `{host, count, ports}` | `SRC/src/lib.rs:254` |
| `incoming/port/<identity>` | publish | yes; empty when unplugged | one port document | `SRC/src/lib.rs:208` |
| `incoming/state` | publish | yes | `listening` or `unavailable` | `SRC/src/lib.rs:350` |
| `outgoing/open` | subscribe | a retained request is ignored | `{port, send, settings?, terminator?, timeout_ms?, dtr?, rts?, id?}` | `SRC/src/exchange.rs:66` |
| `incoming/exchange` | publish | no | the answer or `{ok: false, error}` | `SRC/src/exchange.rs:180` |

In `<identity>` the characters `/`, `+`, `#` and space become `_` (`SRC/src/lib.rs:184`).

## Identity

`usb:<vid>:<pid>:<serial>`, then `byid:<name>`, then `usbloc:<vid>:<pid>:<socket>`, then `dev:<node>` (`src/sysfs.rs`).

## Line settings

`<baud> <framing> [flow]`, for example `9600 7E2`. Pins are `key=settings` in `APK_SERIAL_SETTINGS`; `*` matches all. The grammar is the contracts crate `serial_settings` (`SRC/src/exchange.rs:78`).

## Configuration (`config.ini`, `[serial_com]`)

| Key | Environment override |
|---|---|
| `interval_s` 2 | |
| `sysfs_root` `/sys` | `APK_SYSFS_ROOT` |
| `dev_root` `/host-dev` | `APK_DEV_ROOT` |
| `aliases_file` | `APK_SERIAL_ALIASES` |
| `decoration_keys` | |
| `serial_settings` | `APK_SERIAL_SETTINGS` |
| `exchange_timeout_ms` 2000, `exchange_timeout_max_ms` 30000, `exchange_max_bytes` 4096 | |

A missing key stops the agent with its name (`SRC/src/lib.rs:109`). The engine reads `APK_SERIAL_SCAN_SECS`.

## File formats

`aliases.ini`: one `[port:<identity>]` section for each adapter; the keys in `decoration_keys` are published (`SRC/src/lib.rs:164`).

## Command line

`apk-serial-com` runs the agent. `apk-serial-com-list` prints the port documents as JSON.

## Shared runner contracts

The binary is built on `apk-plugin-runner` (the `APK.plugin.SDK` repository). The runner keeps these contracts for this module. The file paths are those of the monorepo engine tree.

| Contract | Value | Kept by |
|---|---|---|
| Broker | `MQTT_HOST`, `MQTT_PORT`, `APK_MQTT_USERNAME`, `APK_MQTT_PASSWORD` | `DISCOVERY.Engine/SRC/RUNNER/src/lib.rs:338`, `DISCOVERY.Engine/SRC/RUNNER/src/session.rs:27` |
| Config, retained | `APK.audio/System/Protocols/serial_com/config` (`config.ini` as JSON), `/status` = `online`, `/host` on a broker that the bench owns | `DISCOVERY.Engine/SRC/RUNNER/src/wire.rs:181` |
| Last will, retained | `APK.audio/System/Protocols/serial_com/incoming/state` = `unavailable` | `DISCOVERY.Engine/SRC/RUNNER/src/wire.rs:36` |
| Tick | `APK.audio/System/Protocols/serial_com/incoming/telemetry` with `uptime_s`, `pid`, `last_tick_age_s` | `DISCOVERY.Engine/SRC/RUNNER/src/wire.rs:68` |
| API description, retained | `APK.audio/System/Protocols/serial_com/incoming/api`; `APK.audio/System/Protocols/serial_com/outgoing/api_get` asks for it again | `DISCOVERY.Engine/SRC/RUNNER/src/api.rs:5` |
| Self test | `APK.audio/System/Protocols/serial_com/outgoing/selftest` and `/outgoing/selftest_run`; the result comes back in `incoming/` | `DISCOVERY.Engine/SRC/RUNNER/src/wire.rs:337` |
| Config override | `APK_PLUGIN_CONFIG` = a `config.ini` file that replaces the compiled-in one | `DISCOVERY.Engine/SRC/RUNNER/src/group.rs:34` |
| Watchdog and stop | `APK_PLUGIN_STALL_SECS` (default 120), `APK_PLUGIN_DRAIN_SECS` (default 8), `APK_POD` | `DISCOVERY.Engine/SRC/RUNNER/src/lib.rs:370` |
| Command line | no argument runs the agent; `--help` and `--version` print and exit | `DISCOVERY.Engine/SRC/RUNNER/src/lib.rs:365` |
| Disable | `enabled = false`: the process idles and reports "disabled in config" | `DISCOVERY.Engine/SRC/RUNNER/src/lib.rs:434` |
| Loopback telemetry | `GET /status` and `GET /telemetry` on `127.0.0.1:8214`; `APK_TELEMETRY_PORT` moves it, `0` turns it off | `agent.toml` `[telemetry]`, `DISCOVERY.Engine/SRC/RUNNER/src/loopback.rs:53` |

*Part of APK.audio. MIT Licence.*
