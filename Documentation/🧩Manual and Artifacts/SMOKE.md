# Smoke test — PLUGIN.SERIAL_COM

Is `PLUGIN.SERIAL_COM` deployed? Written by `.apk.scripts/smoke.py` from the module's own shape; what each check means is in that script's header.

← [Wiki home](../README.md)

**✅ PASS** — 2/2 checks, since 2026-10-30 12:51 EDT

| Check | Target | Result | Detail |
|---|---|---|---|
| pushed | [APK.plugin.protocol.RS232](https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) | ✅ | HEAD is on origin |
| container | `Plugin-SERIAL_COM` | ✅ | running, healthy |

Re-run: `python3 .apk.scripts/smoke.py PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM`

<!-- smoke:sig 8bf3c28ff038 since 2026-10-30 12:51 EDT -->
