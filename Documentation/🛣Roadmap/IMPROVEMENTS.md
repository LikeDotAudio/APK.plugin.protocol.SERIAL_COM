# 🛣 Improvements — PLUGIN.SERIAL_COM (from the 2026-10-30 architecture audit)

What this repo should change to meet the standard, most valuable first. Source: [🔍Audits/ARCHITECTURE-AUDIT.md](../%F0%9F%94%8DAudits/ARCHITECTURE-AUDIT.md).
← [Roadmap](INDEX.md)

| # | Improvement | Category | Effort (S/M/L) | Evidence |
|---|---|---|---|---|
| 1 | Adopt an SDK bus session instead of the local rumqttc loop. **Waiting on foundation W02.** | Duplication Control | M | SRC/src/lib.rs `MqttOptions` |
| 2 | Rename the GitHub remote to match SERIAL_COM (keep a redirect) and update `.gitmodules`. **Needs owner** (GitHub settings). | Change management | S | Documentation/🧩Manual and Artifacts/SMOKE.md |
| 3 | Tag releases; move the SDK pin to the next tag once it carries `serial_settings`. **Needs owner** (publishing tags). | Change management | S | SRC/Cargo.toml |
| 4 | Use `module_incoming`/`module_outgoing` once the contract declares `ports`, `port/{id}`, `exchange`, `open` (RP-07). **Waiting on contracts (handoff filed).** | Duplication Control | S | SRC/src/lib.rs `incoming()` |

Delivered items: see [🌍Publishing/DELIVERY.md](../%F0%9F%8C%8DPublishing/DELIVERY.md).
