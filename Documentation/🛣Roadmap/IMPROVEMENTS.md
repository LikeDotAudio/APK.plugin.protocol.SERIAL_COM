# 🛣 Improvements — PLUGIN.SERIAL_COM (from the 2026-10-30 architecture audit)

What this repo should change to meet the standard, most valuable first. Source: [🔍Audits/ARCHITECTURE-AUDIT.md](../%F0%9F%94%8DAudits/ARCHITECTURE-AUDIT.md).
← [Roadmap](INDEX.md)

| # | Improvement | Category | Effort (S/M/L) | Evidence |
|---|---|---|---|---|
| 1 | Rename the GitHub remote to match SERIAL_COM (keep a redirect) and update `.gitmodules`. **Needs owner** (GitHub settings). | Change management | S | Documentation/🧩Manual and Artifacts/SMOKE.md |
| 2 | Tag the release `serial-com-v0.1.0` (crate 0.1.0). **TAG-REQUEST to the coordinator** (publishing tags is the owner's). | Change management | S | SRC/Cargo.toml |
| 3 | Plugin CI step 4 (`docker compose config`) needs `docker/plugin-volumes.yml` in the SDK: `sdk-v0.6` ships only `plugin-base.yml`. **Waiting on owner: the next SDK publish** (root publish_sdk.py copies it — W02 handoff). | Change management | S | Docker/docker-compose.yml `include:` |

Delivered items: see [🌍Publishing/DELIVERY.md](../%F0%9F%8C%8DPublishing/DELIVERY.md).
