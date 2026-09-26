#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""
🔌 APK:plugin:SERIAL_COM — the headless serial watcher (serial_com.py)
-----------------------------------------------------------------------
The entry point `SERIAL.py` never had: no Tkinter, no display, one loop. It is
what runs in `Plugin-SERIAL_COM`, the container the Discovery Engine raises when
it sees a real serial port on the machine and executes when the last one is
unplugged.

WHAT IT DOES. Every few seconds it reads the machine's serial ports out of sysfs
and puts them on the bus, retained:

    APK.audio/System/Protocols/serial_com/incoming/ports          the inventory
    APK.audio/System/Protocols/serial_com/incoming/port/<id>      one per port
    APK.audio/System/Protocols/serial_com/incoming/state          online | unavailable (the will)
    APK.audio/System/Protocols/serial_com/incoming/api            the self-description

A port that is unplugged has its `port/<id>` topic erased (zero-length retained),
so the tree only ever describes what is plugged in now.

WHAT IT DOES NOT DO: OPEN A PORT. Opening a tty raises DTR, and DTR is the reset
line of every Arduino-shaped board on a bench. Talking to a port — `SERIAL.py`'s
presets, the 34401A command set — is the next step, and it will be asked for,
never done on sight.

SYSFS, NOT pyserial's list_ports. `serial.tools.list_ports` globs `/dev/tty*`,
and a container has no host `/dev` — it would report nothing on a machine full
of adapters. `/sys` is the host's inside a container, so the kernel's own view
is read directly. The host's `/dev` is mounted read-only at APK_DEV_ROOT
(default /host-dev) only to read the `/dev/serial/by-id` names.

IDENTITY IS `SERIAL.py`'s LADDER, so an alias set in the bench tool follows the
adapter here: `usb:<vid>:<pid>:<serial>`, then `byid:<name>`, then
`usbloc:<vid>:<pid>:<socket>`, then `dev:<node>`. The alias, emoji and preset
come from `config.ini`'s `[port:<identity>]` sections — the file SERIAL.py writes.
"""

import argparse
import configparser
import json
import os
import signal
import socket
import sys
import time

try:
    import paho.mqtt.client as mqtt
except ImportError:
    print("❌ Error: 'paho-mqtt' module is required. Install it using: pip install paho-mqtt")
    sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_CONFIG = os.path.join(SCRIPT_DIR, "config.ini")

# `apk_plugin_api` sits beside mqtt_broker_discovery.py at <NODE_ROOT>/Baremetal:Manager
# in the image — the same two-levels-up arithmetic every probe uses. Commentary,
# so a probe that cannot find it still runs.
for _manager in (os.path.join(SCRIPT_DIR, "..", "..", "Baremetal:Manager"),
                 os.path.join(SCRIPT_DIR, "..", "..", "..", "discovery", "SRC", "RUNNER", "python")):
    if os.path.isdir(_manager):
        sys.path.insert(0, os.path.abspath(_manager))
try:
    import apk_plugin_api
except ImportError:                                     # pragma: no cover
    apk_plugin_api = None

TOKEN = "serial_com"
ROOT = "APK.audio/System/Protocols/%s/incoming" % TOKEN
PORTS_TOPIC = ROOT + "/ports"
PORT_TOPIC = ROOT + "/port/%s"
STATE_TOPIC = ROOT + "/state"

SYS_ROOT = os.environ.get("APK_SYSFS_ROOT", "/sys")
DEV_ROOT = os.environ.get("APK_DEV_ROOT", "/host-dev")


# ─────────────────────────────────────────────────────────────── sysfs reading

def _read(path):
    try:
        with open(path) as f:
            value = f.read().strip()
            return value or None
    except OSError:
        return None


def _link_name(path):
    try:
        return os.path.basename(os.readlink(path))
    except OSError:
        return None


def _aliases(directory, tty):
    """Every name in `directory` that is a symlink resolving to `tty`."""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    out = []
    for name in names:
        try:
            if os.path.basename(os.readlink(os.path.join(directory, name))) == tty:
                out.append(os.path.join("/dev/serial", os.path.basename(directory), name))
        except OSError:
            pass
    return out


def read_ports(sys_root=SYS_ROOT, dev_root=DEV_ROOT):
    """Every tty the kernel has a real device behind, as dicts. No port opened."""
    ports = []
    class_dir = os.path.join(sys_root, "class", "tty")
    try:
        names = os.listdir(class_dir)
    except OSError:
        return ports
    for name in names:
        tty_dir = os.path.join(class_dir, name)
        device = os.path.realpath(os.path.join(tty_dir, "device"))
        if not os.path.exists(os.path.join(tty_dir, "device")):
            continue                     # a VT, a pty, the console — not a port
        uart_type = _read(os.path.join(tty_dir, "type"))
        # The 8250 driver reserves ttyS1…31 on every PC; type 0 is an empty slot.
        if name.startswith("ttyS") and uart_type == "0":
            continue

        usb_dir, interface, driver = None, None, None
        cur = device
        while cur and cur != "/":
            if driver is None:
                d = _link_name(os.path.join(cur, "driver"))
                if d and d not in ("port", "ctrl"):   # serial-core shims, not the driver
                    driver = d
            if interface is None and os.path.isfile(os.path.join(cur, "bInterfaceNumber")):
                interface = os.path.basename(cur)
            if os.path.isfile(os.path.join(cur, "idVendor")):
                usb_dir = cur
                break
            cur = os.path.dirname(cur)

        port = {
            "name": name,
            "device": "/dev/" + name,
            "driver": driver,
            "by_id": _aliases(os.path.join(dev_root, "serial", "by-id"), name),
            "by_path": _aliases(os.path.join(dev_root, "serial", "by-path"), name),
        }
        if usb_dir:
            port.update({
                "kind": "usb-cdc-acm" if name.startswith("ttyACM") else "usb-serial",
                "vid": _read(os.path.join(usb_dir, "idVendor")),
                "pid": _read(os.path.join(usb_dir, "idProduct")),
                "manufacturer": _read(os.path.join(usb_dir, "manufacturer")),
                "product": _read(os.path.join(usb_dir, "product")),
                "serial_number": _read(os.path.join(usb_dir, "serial")),
                "location": os.path.basename(usb_dir),
                "interface": interface,
            })
        else:
            port.update({
                "kind": "uart",
                "uart_type": int(uart_type) if uart_type and uart_type.isdigit() else None,
            })
        port["identity"], port["identity_unique"] = identity(port)
        ports.append(port)
    ports.sort(key=lambda p: (p["name"].rstrip("0123456789"),
                              int(p["name"][len(p["name"].rstrip("0123456789")):] or 0)))
    return ports


def identity(port):
    """SERIAL.py's ladder: (key, unique). See `SerialPort.identity_basis` there."""
    usb_id = "%s:%s" % (port.get("vid"), port.get("pid")) if port.get("vid") else ""
    if usb_id and port.get("serial_number"):
        return "usb:%s:%s" % (usb_id, port["serial_number"]), True
    if port.get("by_id"):
        return "byid:%s" % os.path.basename(port["by_id"][0]), False
    if usb_id and port.get("location"):
        return "usbloc:%s:%s" % (usb_id, port["location"]), False
    return "dev:%s" % port["device"], port.get("kind") == "uart"


def topic_segment(key):
    return "".join("_" if c in "/+# " else c for c in key)


# ───────────────────────────────────────────────────────────────── the probe

class SerialComProbe:
    def __init__(self, broker, port, interval, client_id=None):
        self.hostname = socket.gethostname()
        self.broker = broker
        self.port = port
        self.interval = interval
        self.client_id = client_id or "APK_SerialCom_%s" % self.hostname
        self.running = True
        self.config = configparser.ConfigParser(interpolation=None)
        self.config.read(LOCAL_CONFIG)
        self.published = {}         # identity -> payload last published
        self.inventory = None       # the last `ports` payload
        self.connected = False
        self.last_tick = time.monotonic()

        self.api = apk_plugin_api.PluginApi(
            TOKEN,
            config={"serial_com": {"interval_s": interval, "sysfs": SYS_ROOT, "dev": DEV_ROOT}},
            config_source=LOCAL_CONFIG,
            broker_host=broker, broker_port=port,
            authenticated=bool(os.environ.get("APK_MQTT_USERNAME")),
        ) if apk_plugin_api else None

        try:
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.client_id)
        except AttributeError:      # paho < 2
            self.client = mqtt.Client(client_id=self.client_id)
        user = os.environ.get("APK_MQTT_USERNAME")
        if user:
            self.client.username_pw_set(user, os.environ.get("APK_MQTT_PASSWORD") or None)
        self.client.will_set(STATE_TOPIC, "unavailable", qos=1, retain=True)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message

    def decoration(self, key):
        """What SERIAL.py has been told about this adapter: alias, emoji, preset."""
        section = "port:%s" % key
        if not self.config.has_section(section):
            return {}
        return {k: self.config.get(section, k) for k in
                ("alias", "emoji", "color", "preset", "baud") if self.config.has_option(section, k)}

    # -- bus ------------------------------------------------------------------

    def on_connect(self, client, userdata, flags, rc, properties=None):
        if getattr(rc, "is_failure", rc != 0):
            print("❌ [serial_com] broker refused the connection: %s" % rc)
            return
        self.connected = True
        print("✅ [serial_com] connected to %s:%s" % (self.broker, self.port))
        client.publish(STATE_TOPIC, "online", qos=1, retain=True)
        # A broker that lost its retained store lost the tree too: say it all again.
        self.published.clear()
        self.inventory = None
        if self.api:
            self.api.attach(client)
            self.api.publish(client, **self.api_fields())

    def on_disconnect(self, client, userdata, *args):
        self.connected = False

    def on_message(self, client, userdata, message):
        if self.api:
            self.api.handle(message, **self.api_fields())

    def api_fields(self):
        return {
            "agents": ["serial-watch"],
            "presence_online": len(self.published),
            "last_tick_age_s": int(time.monotonic() - self.last_tick),
            "extra": {"ports": sorted(self.published)},
        }

    # -- the loop -------------------------------------------------------------

    def tick(self):
        self.last_tick = time.monotonic()
        ports = read_ports()
        now = {}
        for p in ports:
            p.update(self.decoration(p["identity"]))
            p["host"] = self.hostname
            now[p["identity"]] = p

        for key, p in now.items():
            payload = json.dumps(p, sort_keys=True)
            if self.published.get(key) != payload:
                if key not in self.published:
                    print("🔌 [serial_com] %s — %s" % (p["device"], p.get("alias") or p.get("product") or p["kind"]))
                self.client.publish(PORT_TOPIC % topic_segment(key), payload, qos=1, retain=True)
                self.published[key] = payload
        for key in [k for k in self.published if k not in now]:
            print("🔌 [serial_com] unplugged: %s" % key)
            self.client.publish(PORT_TOPIC % topic_segment(key), b"", qos=1, retain=True)
            del self.published[key]

        inventory = json.dumps({
            "host": self.hostname,
            "count": len(now),
            "ports": [{"identity": k, "device": p["device"], "kind": p["kind"],
                       "alias": p.get("alias"), "product": p.get("product")} for k, p in now.items()],
        }, sort_keys=True)
        if inventory != self.inventory:
            self.client.publish(PORTS_TOPIC, inventory, qos=1, retain=True)
            self.inventory = inventory
            if self.api:
                self.api.publish(self.client, **self.api_fields())

    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "running", False))
        print("🔌 [serial_com] watching %s every %ss; broker %s:%s" % (SYS_ROOT, self.interval, self.broker, self.port))
        self.client.connect_async(self.broker, self.port, keepalive=30)
        self.client.loop_start()
        try:
            while self.running:
                if self.connected:
                    self.tick()
                time.sleep(self.interval)
        except KeyboardInterrupt:
            pass
        finally:
            # A clean stop is not a crash: say so, rather than leaving it to the will.
            if self.connected:
                self.client.publish(STATE_TOPIC, "unavailable", qos=1, retain=True).wait_for_publish(2)
            self.client.loop_stop()
            self.client.disconnect()


def main():
    parser = argparse.ArgumentParser(description="APK.audio headless serial-port watcher")
    parser.add_argument("--broker", default=os.environ.get("MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--client-id", default=None)
    parser.add_argument("--list", action="store_true", help="print the ports as JSON and exit")
    args = parser.parse_args()
    if args.list:
        print(json.dumps(read_ports(), indent=2))
        return
    SerialComProbe(args.broker, args.port, args.interval, args.client_id).run()


if __name__ == "__main__":
    main()
