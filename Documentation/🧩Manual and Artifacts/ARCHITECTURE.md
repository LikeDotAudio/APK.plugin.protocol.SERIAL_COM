# PLUGIN.SERIAL_COM architecture

How to use it, and how it works inside. Topics, document keys and config keys are tabled in the
[repo README](../../README.md).

← [Manual and Artifacts](INDEX.md)

## Use

```sh
# from PODS/POD.THICK/DISCOVERY.Engine/SRC (the cargo workspace)
cargo test -p apkaudio-serial-com
APK_DEV_ROOT=/dev APK_SERIAL_ALIASES=../../PLUGINS/PLUGIN.SERIAL_COM/SRC/aliases/aliases.ini \
  cargo run -q -p apkaudio-serial-com --bin apk-serial-com-list     # the documents, printed; no broker
```

Name an adapter by adding a `[port:<identity>]` section to
[`SRC/aliases/aliases.ini`](../../SRC/aliases/aliases.ini) (the identity is in the port's document);
the keys listed in `decoration_keys` ride along on the next pass, no rebuild.

Talk to a port by publishing a request, not retained, to
`APK.audio/System/Protocols/serial_com/outgoing/open` and reading the answer on `…/incoming/exchange`
(the request and answer keys are in the [repo README](../../README.md#talking-to-a-port)):

```sh
mosquitto_pub -t APK.audio/System/Protocols/serial_com/outgoing/open \
  -m '{"port":"<by-id name or adapter serial>","send":"*IDN?\n","settings":"9600 7E2"}'
```

```sh
# the request rules against a pty pair standing in for a port
cargo test --manifest-path PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM/SRC/Cargo.toml open_on_request
```

## Entry points

| File | What |
|---|---|
| [`SRC/src/bin/apk-serial-com.rs`](../../SRC/src/bin/apk-serial-com.rs) | the agent on `apk-plugin-runner`, running `run_agent` |
| [`SRC/src/bin/apk-serial-com-list.rs`](../../SRC/src/bin/apk-serial-com-list.rs) | `survey` once, printed as JSON |
| [`SRC/src/sysfs.rs`](../../SRC/src/sysfs.rs) | `read_ports`: walks `/sys/class/tty`, skips empty 8250 slots, reads USB ancestry, driver, udev `by-id` / `by-path` names; `identity` |
| [`SRC/src/lib.rs`](../../SRC/src/lib.rs) | `Settings`, `read_aliases`, `port_document`, `survey`, `Watcher`, `run_agent` (and its request worker) |
| [`SRC/src/exchange.rs`](../../SRC/src/exchange.rs) | one request: `resolve` (stable identity → port), `parse_settings`, `pinned` (`APK_SERIAL_SETTINGS`), `answer` (the `incoming/exchange` document) |
| [`SRC/src/tty.rs`](../../SRC/src/tty.rs) | the only open: `configure` (raw line, `HUPCL` cleared), `talk` (open, `TIOCEXCL`, DTR/RTS as asked, flush, send, read to terminator/timeout/cap, close); termios/ioctl/poll from `libc` |
| [`SRC/src/self_test.rs`](../../SRC/src/self_test.rs) | the self test the runner serves |
| [`SRC/config.ini`](../../SRC/config.ini) | `[serial_com]`: `interval_s`, `sysfs_root`, `dev_root`, `aliases_file`, `decoration_keys`, `serial_settings`, `exchange_timeout_ms`, `exchange_timeout_max_ms`, `exchange_max_bytes` |

## Data flow

1. `Settings::load` reads the compiled-in `config.ini` (or `APK_PLUGIN_CONFIG`), environment
   overrides winning.
2. Every `interval_s`: `tick()`, re-read the aliases file, `survey` = `read_ports` + `port_document`
   for each port, decorated by its alias.
3. `Watcher::pass` diffs against what was last said and returns the publishes: each changed
   `incoming/port/<identity>` (retained), a zero-length retained payload for each port that left,
   and the `incoming/ports` inventory when anything changed.
4. The broker session is paced by `broker_backoff`; a reconnect calls `Watcher::forget`, so the next
   pass says everything again.

### A request

1. On every ConnAck the session thread subscribes to `outgoing/open`. A live (not retained) publish
   there is queued for the one request worker (a bounded queue of 8; full is refused and said).
2. The worker reads the ports from sysfs afresh — an unplugged port is not answered from memory —
   and calls `exchange::answer`: parse the request, `resolve` the port by stable identity, take the
   request's settings or the port's pin, refuse if there are none.
3. `tty::talk` opens `<dev_root>/<tty>` non-blocking, sets the line with `HUPCL` cleared in one
   `tcsetattr`, takes `TIOCEXCL`, sets DTR/RTS only if asked, flushes, sends, polls and reads until
   the reply ends with the terminator, the timeout or `exchange_max_bytes`, then closes.
4. The document — what was sent and heard, or why not — is published on `incoming/exchange`, QoS 1,
   not retained.

The runner owns the retained `config`, `incoming/state`, `incoming/api`, telemetry and the self test.
