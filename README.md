# APK:plugin:SERIAL_COM

SERIAL_COM (was RS232) — this machine's serial ports on the bus, and nothing opened.

| | |
|---|---|
| **Recipe** | `Docker/docker-compose.yml` — service `serial_com`, container `Plugin-SERIAL_COM`, the default plugin image (`apk-plugins:local`), `command: ["apk-serial-com"]`, profile `instruments` |
| **Entry point** | `apk-serial-com` (`SRC/src/bin/apk-serial-com.rs`) on `apk-plugin-runner` — reads `/sys` for every real serial port and publishes it. `apk-serial-com-list` prints the same documents as JSON and exits (no broker) |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) — crate `apkaudio-serial-com`, a member of the `discovery/SRC` workspace: `src/sysfs.rs` (the reader), `src/lib.rs` (settings, aliases, the publish loop), `src/self_test.rs` |
| **Config** | `SRC/config.ini` `[serial_com]` — compiled in, published retained by the runner; `APK_PLUGIN_CONFIG` replaces it with a file |
| **Aliases** | `SRC/aliases/aliases.ini` — `[port:<identity>]` sections, bind-mounted read-only at `/etc/apk/serial_com/` and re-read every pass, so an edit is live without a rebuild |
| **Supervised by** | the Discovery Engine (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`): a real serial port in sysfs raises it; unplugging the last one executes it |
| **Talks to** | nothing yet — it never opens a port (opening raises DTR, which resets Arduino-shaped boards) |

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

**Next:** talking to a port on request. That needs `device_cgroup_rules` for ttyUSB/ttyACM/ttyS and
`group_add: [dialout]` in the compose file — deliberately not granted until something uses it.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*
