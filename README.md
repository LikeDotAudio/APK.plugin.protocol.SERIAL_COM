# APK:plugin:RS232

RS232 — the serial explorer: find a port, prove what is on it, talk to it.

| | |
|---|---|
| **Recipe** | none yet — no `Docker/`. `SERIAL.py` is a Tkinter bench tool with no headless entry point (PLAN-3316.01 step 6.6) |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.plugin.protocol.RS232.git) — `SERIAL.py`, `config.ini` (ports, aliases), `presets.json`, `34401A.komand.json` |
| **Profile** | `instruments`, once it is a container |
| **Talks to** | `/dev/ttyS*`, `/dev/ttyUSB*` on the machine it runs on |

Was `APK:BareMetal/PLUGINS/PLUGIN:protocol:RS232`. The `plugins-python` image already carries pyserial for it; what is missing is a process that runs without a display.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*
