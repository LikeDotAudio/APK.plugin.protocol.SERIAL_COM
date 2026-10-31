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
(https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) is pushed with every other submodule by `.apk.scripts/deploy_all.py` at the APK.audio
root.

## Not automated

* No CI builds or tests it; the tests run by hand in the workspace.
* No release artefact or version: the image is built locally on each node (`up -d --build`).
* The git remote still carries the old name (`APK.plugin.protocol.RS232`); nothing renames it.
* `aliases.ini` is edited by hand on the node; there is no UI that writes it.
* No UI sends an `outgoing/open` request yet; it is asked from the bus (`mosquitto_pub`) or by another plugin.
* No pin ships: `APK_SERIAL_SETTINGS` is set on the host by whoever knows a port's settings.
