# APK:plugin:SERIAL_COM

SERIAL_COM (was RS232) — this machine's serial ports on the bus, and nothing opened.

**Wiki:** [Documentation/README.md](Documentation/README.md) — principles, architecture and delivery, each checked against the code.

| | |
|---|---|
| **Recipe** | `Docker/docker-compose.yml` — service `serial_com`, container `Plugin-SERIAL_COM`, the default plugin image (`apk-plugins:local`), `command: ["apk-serial-com"]`, profile `instruments` |
| **Entry point** | `apk-serial-com` (`SRC/src/bin/apk-serial-com.rs`) on `apk-plugin-runner` — reads `/sys` for every real serial port and publishes it. `apk-serial-com-list` prints the same documents as JSON and exits (no broker) |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) — crate `apkaudio-serial-com`, a member of the `PODS/POD.THICK/DISCOVERY.Engine/SRC` cargo workspace: `src/sysfs.rs` (the reader), `src/lib.rs` (settings, aliases, the publish loop), `src/self_test.rs` |
| **Config** | `SRC/config.ini` `[serial_com]` — compiled in, published retained by the runner; `APK_PLUGIN_CONFIG` replaces it with a file |
| **Aliases** | `SRC/aliases/aliases.ini` — `[port:<identity>]` sections, bind-mounted read-only at `/etc/apk/serial_com/` and re-read every pass, so an edit is live without a rebuild |
| **Supervised by** | the Discovery Engine (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`): a real serial port in sysfs raises it; unplugging the last one executes it |
| **Talks to** | nothing yet — it never opens a port (opening raises DTR, which resets Arduino-shaped boards) |

## Run, build, test

```bash
# Normally the Discovery Engine raises it. By hand:
COMPOSE_PROFILES=instruments docker compose -f 'PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM/Docker/docker-compose.yml' up -d --build

# From PODS/POD.THICK/DISCOVERY.Engine/SRC (the workspace root):
cargo test -p apkaudio-serial-com
# The documents it would publish, printed, no broker. Outside the container the
# compiled-in paths need overriding:
APK_DEV_ROOT=/dev APK_SERIAL_ALIASES=../../PLUGINS/PLUGIN.SERIAL_COM/SRC/aliases/aliases.ini \
  cargo run -q -p apkaudio-serial-com --bin apk-serial-com-list
```

## How it is discovered

The engine reads `/sys/bus/usb/devices` and `/sys/class/tty` every `APK_SERIAL_SCAN_SECS` (default 2). The
dashboard's **🔌 Serial** tab lists every serial port (USB-serial, CDC-ACM, onboard/PCI UARTs — empty 8250
slots are skipped) and every USB device, with VID:PID, serial number, socket, speed, drivers and the
`/dev/serial/by-id` name. A plug is an event in the Live Activity Log; an unplug is a death in the Graveyard.
Any port present is the "traffic" that raises `Plugin-SERIAL_COM`.

## On the bus

| Topic | Retained | What |
|---|---|---|
| `APK.audio/System/Protocols/serial_com/incoming/ports` | yes | the inventory: `{host, count, ports: [{identity, device, kind, alias, product}]}` |
| `APK.audio/System/Protocols/serial_com/incoming/port/<identity>` | yes | one port in full — erased (zero-length) when unplugged |
| `APK.audio/System/Protocols/serial_com/incoming/state` | yes | `online` on connect / `unavailable` (the runner's last will) |
| `APK.audio/System/Protocols/serial_com/incoming/api` | yes | the shared plugin self-description (`GET /plugins`), from the runner |
| `APK.audio/System/Protocols/serial_com/config` | yes | `config.ini` as loaded, from the runner |

A port document carries `name`, `device`, `driver`, `by_id`, `by_path`, `kind` (`usb-serial` / `usb-cdc-acm` /
`uart`), `identity`, `identity_unique`, `host`; a USB port adds `vid`, `pid`, `manufacturer`, `product`,
`serial_number`, `location` (the socket, `1-6.1`) and `interface`; a UART adds `uart_type`. The keys of its
`[port:*]` alias section named in `decoration_keys` ride along. In `<identity>` the characters `/ + #` and space
become `_`.

Identity is a ladder: `usb:<vid>:<pid>:<serial>` → `byid:<name>` → `usbloc:<vid>:<pid>:<socket>` → `dev:<node>`,
so an alias follows the adapter into any socket.

## Config (`SRC/config.ini`, `[serial_com]`)

| Key | Env override | What |
|---|---|---|
| `interval_s` | | seconds between passes |
| `sysfs_root` | `APK_SYSFS_ROOT` | the host's sysfs |
| `dev_root` | `APK_DEV_ROOT` | the host's `/dev`, read only for `serial/by-id` and `serial/by-path` names |
| `aliases_file` | `APK_SERIAL_ALIASES` | the `[port:<identity>]` file |
| `decoration_keys` | | which alias keys are published |

Was `APK:BareMetal/PLUGINS/PLUGIN:protocol:RS232`, then `PLUGIN:RS232`, then a Python watcher (`serial_com.py`)
beside the Tkinter bench tool `SERIAL.py`. Both are gone; `SERIAL.py`'s connection presets (`presets.json`) and
its 34401A komand snapshot (`34401A.komand.json`) went with it, since nothing else read them — they are in this
repository's history (`a9a8a60`) for whoever builds the next step. The git remote keeps the old name.

## When something goes wrong

- A config key missing from `config.ini` is said, not defaulted (`Settings::from_ini`, test
  `a_missing_key_is_said_not_defaulted`): `run_agent` prints why and returns, the runner exits non-zero and
  Docker restarts the container — loud, though a restart does not fix a config.
- No aliases file is a warning, not a stop: ports go out undecorated (`run_agent`).
- The broker going away is paced by `apkaudio_contracts::broker_backoff`; while disconnected the watch loop
  keeps ticking and publishes nothing. A reconnect, or a publish the queue refuses, makes the next pass say
  everything again (`Watcher::forget`), so nothing is left half-said.
- The watch loop calls `apk_plugin_runner::tick()` every pass, so a wedged loop is a stall the runner exits on
  (`APK_PLUGIN_STALL_SECS`, default 120).

## Philosophy

- **Look, never open.** Ports are read out of sysfs and `/dev/serial/by-*` names only; no tty is opened, because
  opening raises DTR and resets Arduino-shaped boards (`SRC/Cargo.toml` "sysfs reading only", `SRC/src/sysfs.rs`).
  The compose file grants no `devices:` and no capability for the same reason (`Docker/docker-compose.yml`).
- **Identity follows the adapter, not the socket.** The identity ladder prefers the USB serial number and falls
  back to by-id, socket, then node (`sysfs.rs::identity`), so an alias set once follows the cable.
- **Unplugged is gone.** A port that leaves is erased from the bus (zero-length retained), not left asserting
  itself (`Watcher::pass`, test `a_pass_says_what_changed_and_erases_what_left`).
- **Say only what changed.** Each pass compares against what was last said; a fresh broker session re-says
  everything (`Watcher`, `run_agent`).
- **Live config is a file edited while it runs.** `aliases.ini` is re-read every pass from a bind-mounted
  directory, not a file, so a rename-on-save editor is seen (`Docker/docker-compose.yml`, `run_agent`).
- **Declared config is read config.** `config.ini` names only keys the agent reads, and a missing one is an
  error rather than a silent default (`Settings::from_ini`).
- **Raised by need.** The plugin is not started by hand: the Discovery Engine raises it when a real serial port
  appears and executes it when the last one goes (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`).

- **No access granted ahead of a use.** The compose file has no `device_cgroup_rules` for ttyUSB/ttyACM/ttyS
  and no `group_add: [dialout]`; they are added only with code that opens a port (`Docker/docker-compose.yml`).

Plans (talking to a port on request among them) live only in `Documentation/🛣Roadmap/roadmap.htm` at the root
of APK.audio, never here.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*

<!-- wiki:smoke -->
**Smoke test** — ✅ PASS 2/2 since 2026-10-30 12:51 EDT — [results](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md)
<!-- /wiki:smoke -->
