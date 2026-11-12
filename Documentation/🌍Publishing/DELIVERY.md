# PLUGIN.SERIAL_COM delivery

← [Publishing](INDEX.md) · [Repo README](../../README.md)

## Built and tested

The crate `apkaudio-serial-com` (`SRC/`) is a member of the plugin workspace
`PODS/POD.THICK/DISCOVERY.Engine/SRC`: `cargo test -p apkaudio-serial-com` there, or standalone from the
APK.audio root with `cargo test --manifest-path PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM/SRC/Cargo.toml`.
The request tests (`open_on_request`) need `/dev/ptmx` — a pty pair stands in for a port, so no
hardware is touched; the self test at `self` depth touches none either. For the tty the crate depends
on `libc` (`SRC/src/tty.rs`), already in the engine's `--locked` lockfile; the lock gains only the
`apkaudio-serial-com -> libc` edge. The binary `apk-serial-com` is
compiled with every other plugin into the shared image `apk-plugins:local` by
[`DISCOVERY.Engine/Docker/Dockerfile`](../../../../DISCOVERY.Engine/Docker/Dockerfile) (target
`plugins`; the build context is the APK.audio repo root). This repo has no Dockerfile.

## Shipped

As the container `Plugin-SERIAL_COM` from [`Docker/docker-compose.yml`](../../Docker/docker-compose.yml):
service `serial_com`, profile `instruments`, host network, `device_cgroup_rules` for ttyUSB (188), ttyACM (166) and ttyS0–3 (4:64–67), `group_add: [dialout]`, `APK_SERIAL_SETTINGS` passed through from the host (empty by default — nothing pinned), the host `/dev` bound read-only at `/host-dev` and `SRC/aliases/` bound read-only at `/etc/apk/serial_com`, `extends: plugin-host` in
[`plugin-base.yml`](../../../../DISCOVERY.Engine/Docker/plugin-base.yml) (image, `cap_drop: [ALL]`,
read-only root, broker variables, log and OUI-cache volumes, the runner's healthcheck).
`DISCOVERY.Engine/Docker/docker-compose.yml` `include:`s this file into the compose project
`apk-audio`, so it starts with the other plugins on a node whose role list names `instruments`.
In practice the Discovery Engine (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`) raises it when a real serial port appears in sysfs and stops it when the last one goes; `apk-serial-com-list` is built beside it for a one-shot print.

It lands on the node's broker, under `APK.audio/System/Protocols/serial_com/incoming/…` (retained; an unplugged port is erased), and answers requests on `…/outgoing/open` with `…/incoming/exchange` (neither retained). The dashboard's Serial tab is the engine's own sysfs read, not this plugin's output. There is no live URL. The repository
(https://github.com/LikeDotAudio/APK.plugin.protocol.SERIAL_COM.git) is pushed with every other submodule by `.apk.scripts/deploy_all.py` at the APK.audio
root.

## Not automated

* CI: `.github/workflows/ci.yml` calls `plugin-ci.yml@sdk-v0.9` (Cargo pins `sdk-v0.9` too); in the monorepo `cargo test -p apkaudio-serial-com` in `DISCOVERY.Engine/SRC`. Nothing runs it on a push here; it is run by hand.
* No release artefact or version: the image is built locally on each node (`up -d --build`).
* The udev rule `host/99-apk-serial-nohupcl.rules` is installed by hand on each host (`sudo install … /etc/udev/rules.d/` + `udevadm control --reload`, README); no image or script puts it there.
* `aliases.ini` is edited by hand on the node; there is no UI that writes it.
* No UI sends an `outgoing/open` request yet; it is asked from the bus (`mosquitto_pub`) or by another plugin.
* No pin ships: `APK_SERIAL_SETTINGS` is set on the host by whoever knows a port's settings.
- **PLAN-3426.01's bench proof runs on the machine the meters are cabled to, not APK-Shop.** With the four HP 34401A USB-serial adapters plugged in and one pinned in `APK_SERIAL_SETTINGS`, an `outgoing/open` naming one meter by its `/dev/serial/by-id` name must return that meter's `*IDN?` while the other three stay quiet (`SRC/src/exchange.rs`). On 2026-10-31 the meters were on another host (owner), and APK-Shop has no `/dev/ttyUSB*`. The udev rule `host/99-apk-serial-nohupcl.rules` is installed on APK-Shop; install it on that host too. (Was roadmap loose end LOOSE-serial-bench-idn.)

## Delivered from the 2026-10-30 audit
- **Plugin CI compose step** — SDK `sdk-v0.7` ships `docker/plugin-volumes.yml`; CI and Cargo pin `sdk-v0.7`.
- **GitHub remote renamed** — `APK.plugin.protocol.RS232` → `APK.plugin.protocol.SERIAL_COM` (GitHub keeps a redirect) on 2026-10-31 with the owner's go-ahead; local origin updated; root `.gitmodules` URL update handed to the root owner.
- **Release tag `serial-com-v0.1.0`** — pushed 2026-10-31 with the owner's go-ahead.

- **One `APK_SERIAL_SETTINGS` grammar** — `parse_settings`, `LineSettings` and `Flow` are now `apkaudio_contracts::serial_settings` (re-exported from `exchange.rs`/`tty.rs`); `exchange::pinned` resolves through the contract's `SerialPins` (serial > tty name > `*`) and only logs its `rejected` entries. PLUGIN.VISA reads the same module. Verified: `cargo test -p apkaudio-serial-com` in `DISCOVERY.Engine/SRC` — 29 pass, incl. the old grammar test against the shared parser. Standalone build needs the next SDK tag (Needs owner, see the audit). Part of the plugin image `apk-plugins:local` (Plugin-SERIAL_COM).
- **Launcher key published** — the service carries `audio.apk.launcher: "serial_com"` (`Docker/docker-compose.yml`) and `launcher_key::the_launcher_key_is_the_service_and_the_token` fails when the service name, the label and `TOKEN` disagree. The engine reading the label instead of its `SERVICE` constant is DISCOVERY.Engine's change (handoff filed).
- **CI pinned** — `.github/workflows/ci.yml` → `plugin-ci.yml@sdk-v0.5` (now `@sdk-v0.7`, above).
- **RP-10 connect state** (from the SDK/contracts audit) — already delivered by commit ea57358 (`listening` from the contract, not free-text `online`).
- **RP-07 mailbox leaves from the contract** (SDK/contracts audit, round 3) — `incoming()`/`outgoing()`/`port_topic()` in `src/lib.rs` now call `baremetal_io::module_incoming`/`module_outgoing`/`module_port` with the contract's `LEAF_PORTS`, `LEAF_EXCHANGE`, `LEAF_OPEN` (W01); the retain flag published is the contract's; `exchange::LEAF_*` are the contract constants; `topic_segment` maps every non-address character to `_` so `module_port` accepts it. Test `the_mailbox_leaves_are_the_contracts` pins the spellings and flags (unchanged on the wire).
- **SDK bus session** — `run_agent` builds its client with `apk_plugin_runner::session::Session` (W02: credentials, keep-alive, capacity), keeping the `APK_SerialCom_<host>` client id for broker ACLs; the backoff loop is the contract's `broker_backoff::step`.
- **Shared plugin volumes** — the top-level `volumes:` copy is gone; `Docker/docker-compose.yml` `include:`s `DISCOVERY.Engine/Docker/plugin-volumes.yml` (W02). Verified: `docker compose config` byte-identical before/after; the engine aggregator still parses.

Verified (round 3): `cargo test -p apkaudio-serial-com` in `DISCOVERY.Engine/SRC` — 30 pass.
- **SDK pin verified** — `sdk-v0.6` (peer repin 0d11fdc) carries `serial_settings`, the mailbox leaves and the runner session: a standalone `git archive` tree tests green (30 pass).

## Delivered after the audit

- **First-open DTR edge absorbed at plug-in (LOOSE-serial-first-open-dtr)** — `host/99-apk-serial-nohupcl.rules` runs `stty -F /dev/%k -hupcl` as a ttyUSB/ttyACM appears, while the board is resetting from power anyway, so DTR stays up and the plugin's first open finds no edge; onboard UARTs are left alone. README and PRINCIPLES say how to install it (`a3deb7d`). Verified: `udevadm verify` 1 passed; `stty -hupcl` clears `HUPCL` on a pty. Not installed by anything (see Not automated). Measured 2026-10-31: `cargo test --manifest-path PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM/SRC/Cargo.toml` 30 pass (`sdk-v0.7`).
- **SDK `sdk-v0.9`** (PLAN-3432.01) — `SRC/Cargo.toml` takes the SDK at `tag = "sdk-v0.9"`; `.github/workflows/ci.yml` calls `plugin-ci.yml@sdk-v0.9`. Verified 2026-10-31: the tree alone (`git archive`, no `.cargo` patch) against GitHub, `cargo test --workspace --locked` in `SRC` — 30 pass; one `apkaudio-contracts` in the lock.

## Delivered 2026-11-11 – 2026-11-12

From this repository's own commits (the commit message is the record):

- pin sdk-v2.4 (ROAD-3731: contracts 2.4.0 published) (`470b4db`)
- ROAD-3731: error/warn prints go through apk_plugin_runner::elog! (7 lines) so they reach System/Log/<token>/<level> (`f510063`)
- wiki: lanes, README and smoke result refreshed (wiki.py + smoke.py) (`d2e31eb`)

## Releases
- **Released `2.0.0`, tag `v2.0.0`** (2026-11-01, ROAD-3452, the owner's V2) — on `sdk-v2.0` (contracts 2.0.0); every manifest says 2.0.0; GitHub release `v2.0.0`.
