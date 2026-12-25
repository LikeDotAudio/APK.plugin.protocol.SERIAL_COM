# PLUGIN.SERIAL_COM operator manual

← [Manual and Artifacts](INDEX.md) · [Wiki home](../README.md) · [Repo README](../../README.md)

This manual is in ASD-STE100 Simplified Technical English.

## Purpose

This plugin lists the serial ports of the node on the bus. It talks to one port only when a request names that port.

## Before you start

- The broker must run on the node.
- The Discovery Engine normally starts the plugin when a serial port is present.
- Know the baud rate and the framing of your instrument.

WARNING: An exchange sends bytes to real hardware. Make sure that the port and the command are correct before you publish.

CAUTION: Anyone who can publish on the broker can send a request. Protect the broker.

## Start the plugin

1. Open a terminal in the APK.audio monorepo.
2. Start the container:

```sh
COMPOSE_PROFILES=instruments docker compose -f 'PODS/POD.THICK/PLUGINS/PLUGIN.SERIAL_COM/Docker/docker-compose.yml' up -d --build
```

3. Read `APK.audio/System/Protocols/serial_com/incoming/ports`.

## Install the udev rule

The rule stops a board reset on the first open after a plug.

1. Copy `host/99-apk-serial-nohupcl.rules` to `/etc/udev/rules.d/`.
2. Run `udevadm control --reload`.

## Screen description

The Discovery Engine shows the ports and all USB devices on its Serial tab. This plugin has no screen of its own.

![Keys of the shipped config.ini](../%F0%9F%93%B8Shots/config.png)

The picture shows the shipped `[serial_com]` section.

## Name an adapter

1. Read the `identity` field of the port document.
2. Add a `[port:<identity>]` section to `SRC/aliases/aliases.ini`.
3. Set `alias`, `emoji` or `color`.
4. Save the file. The next pass shows the values.

## Talk to a port

1. Subscribe to `…/serial_com/incoming/exchange`.
2. Publish one request to `…/serial_com/outgoing/open`. Do not retain it.
3. Read the answer.

```sh
mosquitto_pub -t APK.audio/System/Protocols/serial_com/outgoing/open \
  -m '{"port":"<by-id name>","send":"*IDN?\n","settings":"9600 7E2","id":"test-1"}'
```

## Troubleshooting

| Problem | Cause | Action |
|---|---|---|
| `no settings` refusal | The request has no settings and no pin exists | Add `settings` or set `APK_SERIAL_SETTINGS` |
| A `ttyUSB` index is refused | An index changes between plugs | Use the by-id name or the identity |
| `busy` | Another program holds the port | Close that program |
| `ok: true` with an empty `received` | The instrument did not answer | Check the settings and the terminator |
| An instrument beeps | The baud rate or framing is wrong | Stop, and correct the settings |

## Limits

- The plugin never scans baud rates.
- The plugin handles one request at a time and queues at most 8.
- Without the udev rule, the first open after a plug raises DTR once.

*Part of APK.audio. MIT Licence.*
