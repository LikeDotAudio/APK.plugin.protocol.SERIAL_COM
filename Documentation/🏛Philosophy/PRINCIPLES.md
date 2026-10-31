# Principles PLUGIN.SERIAL_COM keeps

Each rule is pointed at the code that keeps it; where the code bends one, it says so. Ecosystem
rules live in the root: [A frame may not write to hardware](../../../../../../Documentation/%F0%9F%8F%9BPhilosophy/Doctrine/readme.A%20frame%20may%20not%20write%20to%20hardware.md),
[Doctrine](../../../../../../Documentation/%F0%9F%8F%9BPhilosophy/Doctrine/readme.Doctrine.md).

← [Philosophy](INDEX.md) · [Repo README](../../README.md)

| Principle | Kept by |
|---|---|
| **Look, never open on sight.** The watch reads sysfs and the `/dev/serial/by-*` names only; a tty is opened only for an `outgoing/open` request that names it, because opening raises DTR and resets Arduino-shaped boards. A retained request is a replay and is ignored. | [`SRC/src/sysfs.rs`](../../SRC/src/sysfs.rs) `read_ports` (`:141`); [`SRC/src/exchange.rs`](../../SRC/src/exchange.rs) `answer` (`:210`), `is_request` (`:66`); test `no_request_opens_nothing`. |
| **An open does not reset a board.** `HUPCL` is cleared in the same `tcsetattr` that sets the line, so the close leaves DTR up and the next open makes no edge; DTR and RTS are touched only when the request names them. | [`SRC/src/tty.rs`](../../SRC/src/tty.rs) `configure` (`:157`), `talk` (`:219`); test `open_on_request_configures_raw_7e2_with_hupcl_cleared`. |
| **Unknown settings are refused, not guessed.** Settings come from the request or the port's `APK_SERIAL_SETTINGS` pin; with neither, nothing is opened. There is no ladder: a wrong-baud `*IDN?` is a command error to a meter. | `exchange::answer`, `exchange::pinned` (`:96`); test `an_unpinned_port_with_no_settings_is_refused`. |
| **A port is named by what it is, not where it landed.** By-id name, adapter serial or identity; a `ttyN` index is refused (a fixed UART's `dev:` identity, which cannot move, is accepted). | `exchange::resolve` (`:118`); test `a_tty_index_is_not_an_identity`. |
| **An exchange is a sample.** The answer goes out on `incoming/exchange` unretained, refusals included, so the asker always learns why and a later reader is not handed an old reply. | `run_agent`'s request worker, [`SRC/src/lib.rs`](../../SRC/src/lib.rs) (`:319`). |
| **No access granted ahead of a use.** `device_cgroup_rules` for ttyUSB (188), ttyACM (166) and ttyS0–3 (4:64–67) and `group_add: [dialout]` arrived in the same commit as the code that opens a port; still no `devices:` and no capability. | [`Docker/docker-compose.yml`](../../Docker/docker-compose.yml) comment and service. |
| **Identity follows the adapter, not the socket.** The ladder `usb:<vid>:<pid>:<serial>` → `byid:` → `usbloc:` → `dev:` prefers the serial number, so an alias set once follows the cable. | `identity`, `SRC/src/sysfs.rs:228`; tests `a_usb_serial_adapter_is_named_by_its_serial_number`, `a_udev_name_outranks_the_socket`. |
| **Unplugged is gone.** A port that leaves is erased from the bus (zero-length retained), not left asserting itself. | `Watcher::pass`, `SRC/src/lib.rs:246`; test `a_pass_says_what_changed_and_erases_what_left`. |
| **Say only what changed; a new session hears everything.** Each pass is compared with what was last said; a reconnect or a refused publish makes the next pass say everything. | `Watcher`, `Watcher::forget` (`:239`); `run_agent` (`:319`). |
| **Declared config is read config.** Every `[serial_com]` key is read, and a missing one is an error, not a default. | `Settings::from_ini`, `SRC/src/lib.rs:106`; test `a_missing_key_is_said_not_defaulted`. |
| **Live config is a file edited while it runs.** `aliases.ini` is re-read every pass from a bound directory (not a file), so a rename-on-save editor is seen. | `run_agent`; the `../SRC/aliases` bind in compose. |
| **A wedged loop is an exit.** The watch loop ticks the runner every pass. | `apk_plugin_runner::tick()`, `SRC/src/lib.rs:407`. |
| **Raised by need.** The engine starts the container when a real serial port appears and stops it when the last one goes. | `DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`. |

## Where the code bends a rule

* **The first open after a plug still raises DTR once.** Linux raises DTR and RTS in `open(2)`
  itself; `HUPCL` only governs the close. Until something has opened the port with `HUPCL` cleared,
  an Arduino-shaped board on it resets on its first requested exchange (`SRC/src/tty.rs` header).
  `host/99-apk-serial-nohupcl.rules` absorbs it: installed once on the host, udev runs
  `stty -F /dev/%k -hupcl` as a USB adapter appears — the moment the board is resetting from power
  anyway — so DTR stays up and the plugin's first open finds no edge.
* **termios comes from `libc`, Linux only.** `SRC/src/tty.rs` takes the struct, calls and constants
  from the `libc` crate the engine lockfile already carries, so every Linux architecture gets its own
  layout; a non-Linux build gets a `talk` that refuses (the baud table names Linux-only rates).
* **A missing config key restarts the container** rather than holding still: `run_agent` returns,
  the runner exits non-zero and Docker restarts it — loud, but a restart cannot fix a config.
