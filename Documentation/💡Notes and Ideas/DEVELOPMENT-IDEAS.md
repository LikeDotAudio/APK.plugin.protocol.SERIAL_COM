# Development ideas in PLUGIN.SERIAL_COM

← [Notes and Ideas](INDEX.md) · [Wiki home](../README.md) · [Repo README](../../README.md)

These are directions that the code and its history show. This page holds no to-do list. Roadmap items live only in the monorepo `roadmap.htm`.

## Look first, open later

The inventory comes from sysfs only. The exchange is a second, explicit step with its own refusals.

## From RS232 to SERIAL_COM

The module was `RS232`, then a Python watcher with a Tkinter bench tool. The Rust agent publishes the same topics. The repository history keeps the old presets and komand snapshot (`a9a8a60`).

## Raised by need

The Discovery Engine raises the container when a port appears and stops it when the last port goes.

*Part of APK.audio. MIT Licence.*
