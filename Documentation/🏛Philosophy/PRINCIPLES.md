# Principles PLUGIN.SERIAL_COM keeps

Each rule is pointed at the code that keeps it; where the code bends one, it says so. Ecosystem
rules live in the root: [A frame may not write to hardware](../../../../../../Documentation/%F0%9F%8F%9BPhilosophy/Doctrine/readme.A%20frame%20may%20not%20write%20to%20hardware.md),
[Doctrine](../../../../../../Documentation/%F0%9F%8F%9BPhilosophy/Doctrine/readme.Doctrine.md).

← [Philosophy](INDEX.md) · [Repo README](../../README.md)

| Principle | Kept by |
|---|---|
| **Look, never open.** Ports are read from sysfs and the `/dev/serial/by-*` names only; no tty is opened, because opening raises DTR and resets Arduino-shaped boards. | [`SRC/src/sysfs.rs`](../../SRC/src/sysfs.rs) `read_ports` (`:141`); crate header [`SRC/src/lib.rs`](../../SRC/src/lib.rs) "What it does not do". |
| **No access granted ahead of a use.** The compose file gives no `devices:`, no `device_cgroup_rules`, no `dialout` and no capability. | [`Docker/docker-compose.yml`](../../Docker/docker-compose.yml) comment and service. |
| **Identity follows the adapter, not the socket.** The ladder `usb:<vid>:<pid>:<serial>` → `byid:` → `usbloc:` → `dev:` prefers the serial number, so an alias set once follows the cable. | `identity`, `SRC/src/sysfs.rs:228`; tests `a_usb_serial_adapter_is_named_by_its_serial_number`, `a_udev_name_outranks_the_socket`. |
| **Unplugged is gone.** A port that leaves is erased from the bus (zero-length retained), not left asserting itself. | `Watcher::pass`, `SRC/src/lib.rs:216`; test `a_pass_says_what_changed_and_erases_what_left`. |
| **Say only what changed; a new session hears everything.** Each pass is compared with what was last said; a reconnect or a refused publish makes the next pass say everything. | `Watcher`, `Watcher::forget` (`:209`); `run_agent` (`:289`). |
| **Declared config is read config.** Every `[serial_com]` key is read, and a missing one is an error, not a default. | `Settings::from_ini`, `SRC/src/lib.rs:93`; test `a_missing_key_is_said_not_defaulted`. |
| **Live config is a file edited while it runs.** `aliases.ini` is re-read every pass from a bound directory (not a file), so a rename-on-save editor is seen. | `run_agent`; the `../SRC/aliases` bind in compose. |
| **A wedged loop is an exit.** The watch loop ticks the runner every pass. | `apk_plugin_runner::tick()`, `SRC/src/lib.rs:348`. |
| **Raised by need.** The engine starts the container when a real serial port appears and stops it when the last one goes. | `DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`. |

## Where the code bends a rule

* **A missing config key restarts the container** rather than holding still: `run_agent` returns,
  the runner exits non-zero and Docker restarts it — loud, but a restart cannot fix a config.
