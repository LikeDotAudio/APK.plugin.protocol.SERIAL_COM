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

A missing key stops the agent with its name (`SRC/src/lib.rs:109`). `APK_SERIAL_SCAN_SECS` is not read by this repository: the Discovery Engine reads it (`DISCOVERY.Engine/SRC/ENGINE/src/boot/watchers.rs:19`).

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

## Port document fields

`name`, `device`, `driver`, `by_id`, `by_path`, `kind` (`usb-serial`, `usb-cdc-acm`, `uart`), `identity`, `identity_unique`, `host`; for USB `vid`, `pid`, `manufacturer`, `product`, `serial_number`, `location`, `interface`; else `uart_type`; plus the decoration keys (`SRC/src/lib.rs:221`, `SRC/src/sysfs.rs:88`). `incoming/ports` entries have `identity`, `device`, `kind`, `alias`, `product` (`SRC/src/lib.rs:303`).

## Exchange request and answer

| Item | Contract | Kept by |
|---|---|---|
| `port` | published identity, by-id name or adapter serial; a `tty` index is refused, `dev:` only for a fixed UART | `SRC/src/exchange.rs:88` |
| `send` | required string (may be empty) | `SRC/src/exchange.rs:131` |
| `terminator` | default newline; reading stops at it | `SRC/src/exchange.rs:139` |
| `timeout_ms` | default and maximum from config | `SRC/src/exchange.rs:144` |
| Settings source | the request, else `APK_SERIAL_SETTINGS`, else refused (no ladder) | `SRC/src/exchange.rs:204` |
| Answer | `id`, `port`, `ok`, `error`; when resolved also `identity`, `device`, `settings`, `settings_from`, `sent`, `received`, `received_hex`, `terminated`, `full`, `elapsed_ms` | `SRC/src/exchange.rs:182` |
| Queue | 8 requests; more get `busy` | `SRC/src/lib.rs:391`, `:444` |
| Port use | `O_NOCTTY`, `O_NONBLOCK`, `TIOCEXCL`, input and output flushed before the send | `SRC/src/tty.rs:192` |
| Framing | 7 or 8 data bits; parity N, E, O; 1 or 2 stop bits; flow none, XON/XOFF, RTS/CTS; kernel baud table 50 to 4000000 | `SRC/src/tty.rs:72`, `:130` |

The MQTT client id is `APK_SerialCom_<host>`, keep-alive 30 s (`SRC/src/lib.rs:381`).

## Exported API

Crate `apkaudio_serial_com`: modules `exchange`, `sysfs`, `tty`, `self_test`; `Settings`, `Watcher`, `survey`, `port_document`, `read_aliases`, `topic_segment`, `host_name`, `run_agent`.

## Host contracts

| Item | Contract | Kept by |
|---|---|---|
| Device rules | cgroup `c 188:*`, `c 166:*`, `c 4:64` to `c 4:67`; group `dialout` | `Docker/docker-compose.yml:56` |
| Mounts | `/dev` on `/host-dev` read-only; `SRC/aliases` on `/etc/apk/serial_com` read-only | `Docker/docker-compose.yml:69` |
| udev rule | `stty -F /dev/%k -hupcl` for `ttyUSB*`, `ttyACM*` | `host/99-apk-serial-nohupcl.rules:16` |
| sysfs | `<sysfs_root>/class/tty`, `device`, `type`, `idVendor`, `idProduct`, `serial`, `bInterfaceNumber`; `<dev_root>/serial/by-id`, `by-path` | `SRC/src/sysfs.rs:141`, `:168` |
| Alias file keys | `alias`, `emoji`, `color`, `preset`, `baud` are published by default; other keys stay in the file | `SRC/config.ini:33`, `SRC/aliases/aliases.ini` |

## Container and build

| Item | Contract | Kept by |
|---|---|---|
| Compose | project `apk-audio`, service `serial_com`, container `Plugin-SERIAL_COM`, profile `instruments`, extends `plugin-host` | `Docker/docker-compose.yml` |
| Labels | `audio.apk.raise`, `audio.apk.serves`, `audio.apk.purpose` (with `.what`, `.why`), `audio.apk.launcher` = `serial_com` | `Docker/docker-compose.yml` |
| From `plugin-host` | host network, all capabilities dropped, read-only root, `/tmp` tmpfs, volumes `apk-audio-logs` on `/logs` and `apk-audio-mac-lookup-cache` on `/var/lib/apkaudio/mac`, healthcheck `apk-plugin-health` | `DISCOVERY.Engine/Docker/plugin-base.yml` |
| Environment from `plugin-host` | `MQTT_HOST` (from `APK_BAREMETAL_MQTT_HOST`, default `127.0.0.1`), `MQTT_PORT` (from `APK_BAREMETAL_MQTT_PORT`, default `1883`), `APK_MQTT_USERNAME`, `APK_MQTT_PASSWORD`, `APK_NODE`, `APK_IMAGE_REV` | `DISCOVERY.Engine/Docker/plugin-base.yml` |
| CI | reusable workflow `APK.plugin.SDK/.github/workflows/plugin-ci.yml@sdk-v2.5` | `.github/workflows/ci.yml` |

## Self-test checks

Names in the report, kept by `SRC/src/self_test.rs`: `landing_spots_build`, `config_section_still_names_this_module`, `the_config_is_complete`, `the_identity_ladder_prefers_the_serial_number`, `a_request_names_its_port_and_its_settings`, `the_host_sysfs_lists_ttys` (device depth). The exported entry is `self_test_json(depth_word)`.

## Log lines and problem records (shared runner)

| Topic | Retained | Content | Kept by (engine tree) |
|---|---|---|---|
| `APK.audio/System/Log/serial_com/{level}` | no | contract `LogLine` | `DISCOVERY.Engine/SRC/RUNNER/src/report.rs:5`, `:273` |
| `APK.audio/System/Problems/serial_com/{key}` | yes, cleared when the fault ends | contract `ProblemRecord` | `DISCOVERY.Engine/SRC/RUNNER/src/report.rs:177`, `:185` |

## Audit coverage

Line-by-line contract audit. Blank lines, punctuation-only lines, comment lines, Rust `use` lines and `#[cfg(test)]` modules were filtered out before reading; their contents are not audited.

Read: `Docker/docker-compose.yml`, `.github/workflows/ci.yml`, `SRC/Cargo.toml`, `SRC/agent.toml`, `SRC/config.ini`, `SRC/aliases/aliases.ini`, `SRC/src/bin/*.rs`, `exchange.rs`, `lib.rs`, `self_test.rs`, `sysfs.rs`, `tty.rs`, `host/99-apk-serial-nohupcl.rules`.

Not read: `README.md` and other `Documentation/` pages, lock files, pictures, `.gitignore`.

The runner line references under `DISCOVERY.Engine/SRC/RUNNER/` belong to another repository. Only those lines and their neighbours were checked, not that whole source.

*Part of APK.audio. MIT Licence.*
