# APK:plugin:SERIAL_COM

SERIAL_COM (was RS232) — the serial explorer: find a port, prove what is on it, talk to it.

| | |
|---|---|
| **Recipe** | `Docker/docker-compose.yml` — service `serial_com`, container `Plugin-SERIAL_COM`, image `apk-plugins-python:local`, profile `instruments` |
| **Entry point** | `SRC/serial_com.py` — headless: reads `/sys` for every real serial port and publishes it. `python3 serial_com.py --list` prints the ports and exits |
| **Bench tool** | `SRC/SERIAL.py` — the Tkinter explorer, unchanged; it writes the `[port:<identity>]` aliases in `config.ini` that `serial_com.py` publishes |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) — `serial_com.py`, `SERIAL.py`, `config.ini` (ports, aliases), `presets.json`, `34401A.komand.json` |
| **Supervised by** | the Discovery Engine (`discovery/SRC/ENGINE/src/serial.rs`): a real serial port in sysfs raises it; unplugging the last one executes it |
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
| `APK.audio/System/Protocols/serial_com/incoming/ports` | yes | the inventory: host, count, one line per port |
| `APK.audio/System/Protocols/serial_com/incoming/port/<identity>` | yes | one port in full — erased (zero-length) when unplugged |
| `APK.audio/System/Protocols/serial_com/incoming/state` | yes | `online` / `unavailable` (the will) |
| `APK.audio/System/Protocols/serial_com/incoming/api` | yes | the shared plugin self-description (`GET /plugins`) |

Identity is `SERIAL.py`'s ladder: `usb:<vid>:<pid>:<serial>` → `byid:<name>` → `usbloc:<vid>:<pid>:<socket>` →
`dev:<node>`, so an alias set in the bench tool follows the adapter into any socket.

Was `APK:BareMetal/PLUGINS/PLUGIN:protocol:RS232`, then `plugin:RS232`. The git remote keeps the old name.

**Next:** talking to a port on request (SERIAL.py's presets, the 34401A command set). That needs
`device_cgroup_rules` for ttyUSB/ttyACM/ttyS and `group_add: [dialout]` in the compose file — deliberately not
granted until something uses it.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*
