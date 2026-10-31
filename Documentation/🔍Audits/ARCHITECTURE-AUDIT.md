# 🔍 Architecture audit — PLUGIN.SERIAL_COM (2026-10-30)

Audited against the APK.audio multi-repo architecture standard: coupling, boundaries, duplication, contracts.
← [Audits](INDEX.md) · Improvements: [🛣Roadmap/IMPROVEMENTS.md](../%F0%9F%9B%A3Roadmap/IMPROVEMENTS.md)

## Bounded context
This machine's serial ports as retained documents under `APK.audio/System/Protocols/serial_com/incoming/`, and one requested exchange on a named port (`outgoing/open` → `incoming/exchange`). Rust 2024, ~2 k lines (all files read).

## Context map
| Talks to | How (topic / endpoint / file / import) | Relationship |
|---|---|---|
| APK.plugin.SDK (`apk-plugin-runner`, `apkaudio-contracts`) | Cargo git dep, `tag = "sdk-v0.5"` ([SRC/Cargo.toml](../../SRC/Cargo.toml)) | Conformist to the SDK (Shared Kernel for topic grammar, self-test, presence, broker auth/backoff) |
| DISCOVERY.Engine | compose `extends: ../../../DISCOVERY.Engine/Docker/plugin-base.yml`; the engine's compose `include:`s this file (`x-apk-plugin: true`) | Customer–Supplier (engine supplies the base service) — by sibling file path, not via the SDK's published `docker/plugin-base.yml` |
| DATABASE.volume.Log-STORAGE | named volume `apk-audio-logs` bound to `Documentation/LOGS`, declared identically here | Shared mutable state (by design: one log volume per node) |
| NODE.BareMetal supervisor / `GET /plugins` | retained `…/incoming/api` written by the runner | Published Language |
| DockTor | container labels `audio.apk.purpose*`, `audio.apk.endpoint.*` | Published Language (labels read by `docker inspect`) |
| DISCOVERY.Engine `serial.rs` | engine raises/executes the container by compose service name `serial_com` (`SERVICE` const) | Customer–Supplier, coupled by a string both sides must keep equal |
| PLUGIN.VISA | same `APK_SERIAL_SETTINGS` grammar; own `parse_settings` | Shared Kernel by copy |
| Host `/dev`, `/sys` | read-only bind `/dev → /host-dev`, sysfs walk, `device_cgroup_rules` | Conformist to the kernel tty ABI |

## Scorecard
| Category | Score (0–3) | Finding |
|---|---|---|
| Coupling & Cohesion | 3 | No source reach; the launcher key is a published label held to the service and token by a test (the engine reading it is filed); `extends` by sibling path is the plugin-base design. |
| Boundary Integrity | 3 | `libc` termios/ioctl/poll is only in `tty.rs`, sysfs reading only in `sysfs.rs`; topics come from two helpers in `lib.rs`. |
| Duplication Control | 2 | The settings grammar is the contract's; the MQTT session is still a per-plugin copy (waiting on the W02 runner session). |
| Testing & Contracts | 3 | 29 tests incl. the shared parser and the launcher-key test; plugin CI pinned to `@sdk-v0.5`. |
| Change management | 2 | SDK and CI pinned by tag; the GitHub remote still says RS232 and no release is tagged (owner actions). |
Score key: 3 meets the standard · 2 minor gaps · 1 significant gaps · 0 absent / violated.

## Findings
1. GOOD — the hardware boundary is two adapters: [SRC/src/tty.rs](../../SRC/src/tty.rs) (only file using `libc`) and [SRC/src/sysfs.rs](../../SRC/src/sysfs.rs) (tested against a fixture tree with `by-id`/`by-path` links).
2. GOOD — topics are built by `incoming()`/`outgoing()` in [SRC/src/lib.rs](../../SRC/src/lib.rs); the watch never opens a port, and an exchange without settings is refused rather than laddered ([SRC/config.ini](../../SRC/config.ini)).
3. Own MQTT session in [SRC/src/lib.rs](../../SRC/src/lib.rs) (`MqttOptions`, ConnAck → retained `state` + subscribe). **Waiting on foundation W02** (the runner's shared session constructor).
4. **Needs owner: rename the GitHub remote** `APK.plugin.protocol.RS232` → a SERIAL_COM name (GitHub keeps a redirect), then update the root `.gitmodules` URL and [SMOKE.md](../%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md). GitHub settings are the owner's.
5. **Needs owner: tag releases** — crate `0.1.0` is untagged; publishing tags is the owner's.
6. **Needs owner: the next SDK tag.** `apkaudio_contracts::serial_settings` is in contracts 0.2.0 but not in `sdk-v0.5`, so the standalone build (plugin CI) fails until the SDK is re-tagged and this crate's pin moved; the monorepo (engine workspace `[patch]`) builds and tests it.
7. **Mailbox leaves undeclared in the contract (RP-07, SDK/contracts audit).** `incoming/ports`, `incoming/port/{identity}`, `incoming/exchange`, `outgoing/open` are spelled by `incoming()`/`outgoing()` because `baremetal_io` declares none of them. **Waiting on contracts (handoff filed).**
8. Kept by design — compose `extends` by sibling path and the volumes block ([Docker/docker-compose.yml](../../Docker/docker-compose.yml)): `extends` reaching `DISCOVERY.Engine/Docker/plugin-base.yml` is the plugin-base design (plugin CI places the file where it looks), and compose does not carry top-level `volumes:` through `extends`, so each file must declare the log and OUI-cache volumes identical to the owner's (hash rule, LOOSE-plugin-osc).

Delivered findings are recorded in [🌍Publishing/DELIVERY.md](../%F0%9F%8C%8DPublishing/DELIVERY.md).
