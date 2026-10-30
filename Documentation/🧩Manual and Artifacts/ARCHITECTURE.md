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

## Entry points

| File | What |
|---|---|
| [`SRC/src/bin/apk-serial-com.rs`](../../SRC/src/bin/apk-serial-com.rs) | the agent on `apk-plugin-runner`, running `run_agent` |
| [`SRC/src/bin/apk-serial-com-list.rs`](../../SRC/src/bin/apk-serial-com-list.rs) | `survey` once, printed as JSON |
| [`SRC/src/sysfs.rs`](../../SRC/src/sysfs.rs) | `read_ports`: walks `/sys/class/tty`, skips empty 8250 slots, reads USB ancestry, driver, udev `by-id` / `by-path` names; `identity` |
| [`SRC/src/lib.rs`](../../SRC/src/lib.rs) | `Settings`, `read_aliases`, `port_document`, `survey`, `Watcher`, `run_agent` |
| [`SRC/src/self_test.rs`](../../SRC/src/self_test.rs) | the self test the runner serves |
| [`SRC/config.ini`](../../SRC/config.ini) | `[serial_com]`: `interval_s`, `sysfs_root`, `dev_root`, `aliases_file`, `decoration_keys` |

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

The runner owns the retained `config`, `incoming/state`, `incoming/api`, telemetry and the self test.
