# The character of PLUGIN.SERIAL_COM

← [Philosophy](INDEX.md) · [Wiki home](../README.md) · [Repo README](../../README.md)

## What it cares about

It cares about not touching hardware by accident. Opening a port can reset a board, so the plugin opens nothing on sight.

## Its voice

"No ladder: unknown settings are refused" (`SRC/src/lib.rs:45`). The log marks a defect and continues: "cannot read ... — ignored" (`SRC/src/exchange.rs:82`).

## Odd choices, and the scars behind them

- **Four HP 34401A meters beeped.** A blind baud ladder sent `*IDN?` at wrong speeds, and each wrong line is a command error to a meter. The pin `APK_SERIAL_SETTINGS` replaced the ladder (PLAN-3329.01, README.md).
- **DTR is the reset line.** Linux raises DTR on open and drops it on close. The plugin clears `HUPCL`, and a udev rule absorbs the first edge (`host/99-apk-serial-nohupcl.rules`).
- **A name is not an index.** `ttyUSB3` is whichever adapter appeared fourth (`SRC/src/exchange.rs:88`).
- **Unplugged means erased.** A port that leaves gets an empty retained payload (`SRC/src/lib.rs:271`).

*Part of APK.audio. MIT Licence.*
