# APK:plugin:SERIAL_COM

**Documentation:** [Manual](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/MANUAL.md) · [Contracts](Documentation/%F0%9F%A4%9DStandards%20and%20Protocols/CONTRACTS.md) · [Character](Documentation/%F0%9F%8F%9BPhilosophy/CHARACTER.md) · [Development ideas](Documentation/%F0%9F%92%A1Notes%20and%20Ideas/DEVELOPMENT-IDEAS.md)

SERIAL_COM (was RS232) — this machine's serial ports on the bus, and one port talked to when a request names it.

**Wiki:** [Documentation/README.md](Documentation/README.md) — principles, architecture and delivery, each checked against the code.

| | |
|---|---|
| **Recipe** | `Docker/docker-compose.yml` — service `serial_com`, container `Plugin-SERIAL_COM`, the default plugin image (`apk-plugins:local`), `command: ["apk-serial-com"]`, profile `instruments` |
| **Entry point** | `apk-serial-com` (`SRC/src/bin/apk-serial-com.rs`) on `apk-plugin-runner` — reads `/sys` for every real serial port and publishes it, and answers `outgoing/open` requests. `apk-serial-com-list` prints the same documents as JSON and exits (no broker) |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.plugin.protocol.SERIAL_COM.git) — crate `apkaudio-serial-com`, a member of the `PODS/POD.THICK/DISCOVERY.Engine/SRC` cargo workspace: `src/sysfs.rs` (the reader), `src/lib.rs` (settings, aliases, the publish loop, the request worker), `src/exchange.rs` (a request: identity, settings, the answer), `src/tty.rs` (the one open: termios, `HUPCL`, DTR/RTS), `src/self_test.rs` |
| **Config** | `SRC/config.ini` `[serial_com]` — compiled in, published retained by the runner; `APK_PLUGIN_CONFIG` replaces it with a file |
| **Aliases** | `SRC/aliases/aliases.ini` — `[port:<identity>]` sections, bind-mounted read-only at `/etc/apk/serial_com/` and re-read every pass, so an edit is live without a rebuild |
| **Supervised by** | the Discovery Engine (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`): a real serial port in sysfs raises it; unplugging the last one executes it |
| **Talks to** | one port per request on `outgoing/open`, named by a stable identity, at settings the request gives or `APK_SERIAL_SETTINGS` pins — never on sight, never laddered (opening raises DTR, which resets Arduino-shaped boards) |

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
| `APK.audio/System/Protocols/serial_com/outgoing/open` | **no** (a retained one is ignored) | a request: `{port, send, settings?, terminator?, timeout_ms?, dtr?, rts?, id?}` — see *Talking to a port* |
| `APK.audio/System/Protocols/serial_com/incoming/exchange` | **no** | the answer to one request: `{id, port, identity, device, settings, settings_from, sent, received, received_hex, terminated, full, elapsed_ms, ok}`, or `{id, port, ok: false, error}` |
| `APK.audio/System/Protocols/serial_com/incoming/state` | yes | `listening` on connect (`agent_state::AgentReport`, also on `Agent/state`, `detail`, `interface`) / `unavailable` (the runner's last will) |
| `APK.audio/System/Protocols/serial_com/incoming/api` | yes | the shared plugin self-description (`GET /plugins`), from the runner |
| `APK.audio/System/Protocols/serial_com/config` | yes | `config.ini` as loaded, from the runner |

A port document carries `name`, `device`, `driver`, `by_id`, `by_path`, `kind` (`usb-serial` / `usb-cdc-acm` /
`uart`), `identity`, `identity_unique`, `host`; a USB port adds `vid`, `pid`, `manufacturer`, `product`,
`serial_number`, `location` (the socket, `1-6.1`) and `interface`; a UART adds `uart_type`. The keys of its
`[port:*]` alias section named in `decoration_keys` ride along. In `<identity>` the characters `/ + #` and space
become `_`.

Identity is a ladder: `usb:<vid>:<pid>:<serial>` → `byid:<name>` → `usbloc:<vid>:<pid>:<socket>` → `dev:<node>`,
so an alias follows the adapter into any socket.

## Talking to a port

Publish one JSON object, not retained, to `APK.audio/System/Protocols/serial_com/outgoing/open`:

```bash
mosquitto_pub -t APK.audio/System/Protocols/serial_com/outgoing/open -m \
  '{"port":"usb-Prolific_Technology_Inc._USB-Serial_Controller_BGA5b2A8J14-if00-port0",
    "send":"*IDN?\n","settings":"9600 7E2","terminator":"\n","id":"bench-1"}'
mosquitto_sub -t APK.audio/System/Protocols/serial_com/incoming/exchange
```

- **`port`** — a by-id name (bare or `/dev/serial/by-id/…`), the adapter's USB serial, or the port's
  published identity. A `ttyUSB3` index is refused: it is whichever adapter enumerated fourth. A fixed
  UART is named by its identity `dev:/dev/ttyS0`, which cannot move.
- **`settings`** — `baud framing [flow]` (`9600 7E2`, `19200 8N1 rtscts`). Absent: the port's pin in
  `APK_SERIAL_SETTINGS` (`serial_settings`). Neither: **refused, never guessed** — no baud ladder,
  because a wrong-baud `*IDN?` is a command error to a meter (four 34401As beeped, PLAN-3329.01).
- **`send`** — the bytes, as a JSON string; may be empty to just listen. **`terminator`** — reading
  stops when the reply ends with it (default `"\n"`; `""` reads to the timeout).
  **`timeout_ms`** — default `exchange_timeout_ms`, refused above `exchange_timeout_max_ms`.
- **`dtr`, `rts`** — `true`/`false` sets the line after the open; absent leaves it as the open left it.

One open, one exchange, one close, one request at a time (`src/exchange.rs::answer`,
`src/tty.rs::talk`). The port is opened with `HUPCL` cleared, so the close does not drop DTR and the
next open makes no edge; the first open after a plug still raises DTR once — that is the kernel's
`open(2)`. `TIOCEXCL` holds it for the exchange; a port another program holds exclusively is
answered `busy`.

## Config (`SRC/config.ini`, `[serial_com]`)

| Key | Env override | What |
|---|---|---|
| `interval_s` | | seconds between passes |
| `sysfs_root` | `APK_SYSFS_ROOT` | the host's sysfs |
| `dev_root` | `APK_DEV_ROOT` | the host's `/dev`: the `serial/by-id` and `serial/by-path` names, and the node a requested exchange opens |
| `aliases_file` | `APK_SERIAL_ALIASES` | the `[port:<identity>]` file |
| `decoration_keys` | | which alias keys are published |
| `serial_settings` | `APK_SERIAL_SETTINGS` | line-settings pins, `key=baud framing [flow]`; key = adapter serial, tty name or `*` (the contract's grammar, `apkaudio_contracts::serial_settings` — PLUGIN.VISA reads the same one). Empty in config and compose: nothing pinned |
| `exchange_timeout_ms` | | how long an exchange listens when the request names no `timeout_ms` |
| `exchange_timeout_max_ms` | | the longest a request may ask for |
| `exchange_max_bytes` | | reading stops here, terminator or not |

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
- A request that cannot be answered is answered anyway, `ok: false` with the reason on
  `incoming/exchange`: not JSON, no `port`/`send`, a tty index, a port not plugged in, unreadable or
  missing settings, a timeout above the cap, `busy`, or an open/`tcsetattr`/DTR failure. A full
  request queue (8) is refused the same way. Nothing is opened for any refusal before the open.
- No `*IDN?` answer is not an error: `ok: true` with `received: ""` and `terminated: false`.
- The watch loop calls `apk_plugin_runner::tick()` every pass, so a wedged loop is a stall the runner exits on
  (`APK_PLUGIN_STALL_SECS`, default 120).

## Philosophy

- **Look, never open on sight.** The watch reads sysfs and `/dev/serial/by-*` names only; a tty is opened only
  for a request that names it (`SRC/src/exchange.rs`), because opening raises DTR and resets Arduino-shaped
  boards. That open clears `HUPCL` and touches DTR/RTS only as asked (`SRC/src/tty.rs`); test
  `no_request_opens_nothing`.
- **Unknown settings are refused, not guessed.** Settings come from the request or the operator's
  `APK_SERIAL_SETTINGS` pin; there is no ladder (`exchange::answer`, test
  `an_unpinned_port_with_no_settings_is_refused`).
- **A port is named by what it is.** A by-id name, adapter serial or identity — never a `ttyN` index
  (`exchange::resolve`, test `a_tty_index_is_not_an_identity`).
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

- **No access granted ahead of a use.** `device_cgroup_rules` for ttyUSB/ttyACM/ttyS0–3 and
  `group_add: [dialout]` came in the same commit as the code that opens a port, and nothing more: no
  `devices:`, no capability (`Docker/docker-compose.yml`).

Plans live only in `Documentation/🛣Roadmap/roadmap.htm` at the root
of APK.audio, never here.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*

<!-- wiki:smoke -->
**Smoke test** — ✅ PASS 2/2 since 2026-11-12 00:15 EST — [results](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md)
<!-- /wiki:smoke -->

## Host setup: no reset on the first open

Install the udev rule once so a USB serial adapter's first open does not reset an Arduino-shaped
board (it clears `HUPCL` as the adapter appears):

```
sudo install -m 0644 host/99-apk-serial-nohupcl.rules /etc/udev/rules.d/
sudo udevadm control --reload
```
