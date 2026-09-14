#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""
🔌 APK:BareMetal RS232 Explorer (SERIAL.py)
--------------------------------------------------------------------------------------
Author: Anthony P. Kuzub (i @ Like . audio)
Location: APK:BareMetal/RS232/SERIAL.py

A Tkinter bench tool for finding a serial port, proving what is actually on the
other end of it, and talking to it.

What this module owns
---------------------
  · Discovery — enumerate every tty, and CLASSIFY it. `serial.tools.list_ports`
    reports 33 ports on this workstation and 32 of them are vapour: the 8250
    driver registers /dev/ttyS0..S31 whether or not silicon exists behind them.
    A scan that lists them is a scan that wasted the operator's afternoon, so
    every /dev/ttyS* is asked TIOCGSERIAL and the ones answering PORT_UNKNOWN
    are called PHANTOM. One real 16550A at 0x3f8 IRQ4 is the answer here.
  · A terminal — connect, TX, RX, hex or ASCII, line endings, modem lines.
  · Side tools — the deeper questions: baud sweep, *IDN?, loopback, break,
    DTR/RTS, line-state watch, single-port refresh.
  · Decoration and renaming — an emoji, a colour, an alias and a note per port,
    keyed by a STABLE identity (USB serial number, then /dev/serial/by-id, then
    the device path), written straight into `config.ini` as `[port:<identity>]`
    the moment it changes. Once a port has an alias, the alias is what every
    surface calls it — the tree, the port picker, the terminal banner, the probe
    transcript — with the node kept beside it, because a name is what you are
    looking for and a node is what you have to type.
  · Publishing — the inventory into the BareMetal SQLite exchange (tables
    `serial_ports` and `serial_port_scans`, both created here and written by
    nothing else), and optionally as retained JSON on the configured broker
    under <[topics] baremetal_base>/RS232/<host>/<node>.

Configuration
-------------
`<node>/Storage:MQTT/config.ini` first, then `./config.ini`, which WINS on any key
it repeats — the read order the Monitor Probes already use. The master's
directory is resolved by `_exchange_directory()` rather than spelled as a
literal, because that folder was renamed once already and the literal went
quiet; a master that is not found is now reported on stderr instead of skipped
in silence. Broker, topic base, database filename and the default line settings
all come from there; see the block above `load_configurations()`.

What it must not do
-------------------
  · It must not open a port behind the operator's back. Opening a tty asserts
    DTR, and asserting DTR resets an Arduino and can bump an instrument out of
    remote. The open-probe during a scan is therefore a CHECKBOX, defaulting on
    because a port you cannot open is the single most useful scan result, and
    switchable off the moment the bench has something resettable on it.
  · It must not install a udev rule silently. "Rename globally" writes the rule
    text and hands over the two commands; touching /etc/udev/rules.d is the
    operator's keystroke, under their sudo, not this program's.
  · It must not write anywhere but its own `[port:*]` sections in `config.ini`,
    the udev rule beside itself, and
    its own two tables in the exchange. It never inserts into `mqtt_logs` — that
    table holds messages that arrived on a broker, and a scan result filed there
    is a message nobody sent.
  · It must not reach a broker this shop does not own. `publish_to_broker` calls
    mqtt_broker_discovery.candidates() with no `allow_public`, so the inventory —
    host name, adapter serials, what is plugged in where — cannot leave the LAN.

Run it:  ./SERIAL.py            (needs python3-tk and pyserial)
"""

import configparser
import contextlib
import glob
import json
import os
import platform
import queue
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

try:
    import serial
    from serial.tools import list_ports
    PYSERIAL = True
except ImportError:                                     # the app still runs and says so
    PYSERIAL = False

try:
    import fcntl                                        # Linux/BSD only
except ImportError:
    fcntl = None


# ── Palette ───────────────────────────────────────────────────────────────────
# The Solar Orange theme, as APK:Softapps/Softapp:Crawler/src/styles.py states it. Copied
# rather than imported: that module sits behind a package whose parent directory
# name contains a colon, and this file is meant to be runnable on a bench that
# has nothing but this folder on a stick.
COLOR_PRIMARY = "#F4902C"
COLOR_PRIMARY_HOVER = "#FFB057"
COLOR_BACKGROUND_APP = "#121212"
COLOR_BACKGROUND_SURFACE = "#1E1E1E"
COLOR_BACKGROUND_INPUT = "#2C2C2C"
COLOR_BORDER = "#333333"
COLOR_TEXT_MAIN = "#E0E0E0"
COLOR_TEXT_MUTED = "#A0A0A0"
COLOR_OK = "#6a9955"
COLOR_WARN = "#d7ba7d"
COLOR_BAD = "#f14c4c"
COLOR_RX = "#4ec9b0"
COLOR_TX = "#569cd6"

MONO = ("Consolas", 10)
MONO_SMALL = ("Consolas", 9)

HERE = os.path.dirname(os.path.abspath(__file__))


# THE NODE ROOT IS FOUND, NOT COUNTED, AND THAT IS THE WHOLE POINT OF IT.
#
# Everything this file reaches outside its own folder is a SIBLING OF THE CRATE
# DIRECTORIES -- `Instruments:VISA/`, `Storage:MQTT/`, `Baremetal:Manager/` --
# so every one of them is `<node root>/<name>`, at whatever depth this crate
# happens to sit today. It has sat at three: `APK:BareMetal/RS232/`, then
# `backend/ComProtocols/Protocol-RS232/`, then the node root after the
# PLAN-337.01 flatten, and `Protocol/Protocol-RS232/` since 2026-09-07. A
# hard-coded `..` count was wrong after two of those four moves and SAID
# NOTHING EITHER TIME -- it does not raise, it builds a path that is simply not
# there, and the catalogue comes back empty at the moment an instrument is
# queried. The `rs232-known` lane is what read it aloud, both times.
#
# The markers are `Cargo.toml` beside `contracts/`: the workspace root and the
# shared-types crate, which have been at the node root through every rename and
# are the two things a group folder never carries. Bounded at five levels so a
# file dropped outside the node fails as a missing catalogue rather than
# climbing to `/`.
def _node_root(start):
    directory = start
    for _ in range(5):
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
        if (os.path.isfile(os.path.join(directory, "Cargo.toml"))
                and os.path.isdir(os.path.join(directory, "contracts"))):
            return directory
    # Not found: keep the pre-2026-09-07 meaning of one hop up, so the failure
    # is the same missing-file message it has always been.
    return os.path.dirname(start)


NODE_ROOT = _node_root(HERE)


# THE EXCHANGE DIRECTORY IS A LIST OF SPELLINGS, NOT A CONSTANT, and it is one
# list for the whole file. `MQTT Data base` became `Storage:MQTT` on 2026-09-04;
# `_exchange_database()` below was given a two-name walk that day and
# `MASTER_CONFIG` twelve lines down was not, so for three days the master
# configuration was resolved to a path that does not exist and read by nobody.
# Nothing reported it, because `configparser.read()` skips a missing file in
# silence and every key the master sets is also written here as a `fallback=`.
# Newest name first, and the NEWEST is returned when neither is on disk — so a
# node that has neither is named in the warning by its current spelling and a
# database created on a fresh node is created under it, not under the dead one.
# `_exchange_database()` used to return the last candidate instead, which would
# have re-created `MQTT Data base` on any node that had been cleaned. This is
# `node_paths._first_directory()`, kept local because a protocol crate must
# import nothing from the manager to read its own configuration (PLAN-688.01).
EXCHANGE_DIRECTORIES = ("Storage:MQTT", "MQTT Data base")


def _exchange_directory():
    for name in EXCHANGE_DIRECTORIES:
        candidate = os.path.normpath(os.path.join(NODE_ROOT, name))
        if os.path.isdir(candidate):
            return candidate
    return os.path.normpath(os.path.join(NODE_ROOT, EXCHANGE_DIRECTORIES[0]))


UDEV_RULE_PATH = os.path.join(HERE, "99-apk-rs232.rules")

# ── Configuration ─────────────────────────────────────────────────────────────
# Two files, and the order is not guessable from either of them — the same two,
# in the same order, that `Monitor Probes/Linux Desktop Monitor` reads:
#
#     <node>/Storage:MQTT/config.ini   read FIRST   (master, tree-wide)
#     ./config.ini                     read SECOND  (local, WINS)
#
# configparser.read() overlays, so a key set in both takes the LOCAL value and a
# key set only in the master survives. Editing the master and seeing no change
# means the local file also sets that key — there is no warning for it, and this
# comment is the only place that says so.
#
# Nothing here is hard-coded past a fallback: the broker, the topic base, the
# database filename and the line defaults all come from the ini, so a bench that
# moves its broker moves it once.
MASTER_CONFIG = os.path.join(_exchange_directory(), "config.ini")
LOCAL_CONFIG = os.path.join(HERE, "config.ini")


def load_configurations():
    # interpolation OFF. Port aliases are stored in this file and an operator may
    # type anything into one; with BasicInterpolation a single `%` in an alias
    # raises on READ, and the failure is not "that alias is odd", it is the whole
    # configuration failing to load and the app starting with no broker, no topic
    # base and no defaults.
    config = configparser.ConfigParser(interpolation=None)
    # A MISSING MASTER IS SAID OUT LOUD, ONCE, AND IS NOT FATAL. It was a silent
    # no-op until 2026-09-07 and that is precisely how a stale path survived a
    # rename for three days: every value it should have supplied is also a
    # `fallback=` below, so the program kept resolving correct settings from a
    # file it never opened. Not fatal, because a crate checked out on its own —
    # or a container that mounts only this directory — legitimately has no
    # master, and a bench tool that refuses to start over an overlay it does not
    # strictly need is worse than one that says which files it read.
    read = config.read([MASTER_CONFIG, LOCAL_CONFIG])
    if MASTER_CONFIG not in read:
        sys.stderr.write(
            "⚠️  master config not read: %s — using local + fallbacks\n" % MASTER_CONFIG)
    return config


CONFIG = load_configurations()

# WHICH VALUES CAME OUT OF A FILE, AND WHICH OUT OF THIS SOURCE FILE.
#
# The warning above catches a master that is missing outright. It does not catch
# the case that actually cost three days: a master resolved to the wrong path,
# skipped in silence by configparser, and every value still CORRECT because the
# same value is written twice — once in the ini and once as the `fallback=` on
# the line that reads it. Equal duplicates are not a safety net; they are what
# makes a broken read indistinguishable from a working one (PLAN-704.01,
# PLAN-746.01).
#
# So the fallbacks STAY — a protocol crate checked out alone, or a container
# mounting only this directory, has no master and must still run — and the
# duplication is made VISIBLE instead. `_setting()` returns exactly what the
# bare `CONFIG.get*(..., fallback=...)` call returned, including for a key that
# is present but malformed; it only records that nothing on disk supplied it.
# `report_configuration_provenance()` says so once, at startup, naming the keys.
#
# Scoped to the sections the master ini declares — [mqtt], [topics], [database].
# `[rs232]` is this program's own and has no master to disagree with.
_MASTER_SECTIONS = ("mqtt", "topics", "database")
_FROM_FALLBACK = []


def _setting(getter, section, option, fallback, declared=True):
    """One config value, plus a note when no file supplied it.

    `declared=False` for a key in a master-owned section that the master
    deliberately does NOT set — a warning that fires on every launch of a
    correctly configured bench is a warning the operator learns to skip, which
    is the same blindness this whole report exists to remove.
    """
    if declared and section in _MASTER_SECTIONS and not CONFIG.has_option(section, option):
        _FROM_FALLBACK.append("%s.%s" % (section, option))
    return getter(section, option, fallback=fallback)


def report_configuration_provenance():
    """Name the master-owned keys that no file supplied. Silent when none."""
    if not _FROM_FALLBACK:
        return
    sys.stderr.write(
        "⚠️  %d master-owned setting(s) came from a built-in fallback, not from "
        "%s or %s: %s\n" % (len(_FROM_FALLBACK), MASTER_CONFIG, LOCAL_CONFIG,
                            ", ".join(_FROM_FALLBACK)))


BROKER_HOST = _setting(CONFIG.get, "mqtt", "host", "127.0.0.1")
BROKER_PORT = _setting(CONFIG.getint, "mqtt", "tcp_port", 1883)
BROKER_KEEPALIVE = _setting(CONFIG.getint, "mqtt", "keep_alive", 60)
BROKER_QOS = _setting(CONFIG.getint, "mqtt", "qos", 1)
BROKER_RETAIN = _setting(CONFIG.getboolean, "mqtt", "retain_status", True)
BROKER_CLIENT_ID = _setting(CONFIG.get, "mqtt", "client_id", "APK_BareMetal_RS232_Explorer")
# Absent from the master ini today. Read anyway, because the day the bench broker
# turns off anonymous access is the day every probe in this tree needs somewhere
# to put a credential, and the ini is that somewhere.
BROKER_USERNAME = _setting(CONFIG.get, "mqtt", "username", "", declared=False)
BROKER_PASSWORD = _setting(CONFIG.get, "mqtt", "password", "", declared=False)
MQTT_ENABLED = _setting(CONFIG.getboolean, "mqtt", "enabled", True)

# linux/serial.h PORT_* — the answer TIOCGSERIAL gives for a /dev/ttyS*.
# 0 is the one that matters: the driver registered a node for a UART that the
# chipset does not have.
UART_TYPES = {
    0: "PORT_UNKNOWN — no UART behind this node",
    1: "8250", 2: "16450", 3: "16550", 4: "16550A", 5: "Cirrus", 6: "16650",
    7: "16650V2", 8: "16750", 9: "Startech", 10: "16C950/954", 11: "16654",
    12: "16850", 13: "RSA", 14: "NS16550A", 15: "XSCALE",
}
TIOCGSERIAL = 0x541E

BAUDS = [300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400,
         57600, 76800, 115200, 128000, 230400, 250000, 460800, 500000, 921600]
SWEEP_BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400]

LINE_ENDINGS = {"none": b"", "CR (\\r)": b"\r", "LF (\\n)": b"\n", "CRLF (\\r\\n)": b"\r\n"}

CUSTOM_PRESET = "— custom —"

# One glyph per instrument class, so a bench of four identical adapters reads as
# four different instruments in the tree.
CLASS_EMOJI = {
    "DMM": "🔬", "Oscilloscope": "📟", "Generator": "🎛", "Power": "⚡", "Load": "🪫",
    "Spectrum": "📡", "Counter": "🧭", "LCR": "🧪", "Router": "🔀", "SMU": "🔌",
    "DAQ": "🧰", "VNA": "🛰", "Distortion": "🎚",
}

DECOR_EMOJI = ["🔌", "🎛", "📟", "🔬", "⚡", "🎚", "🖨", "🛰", "🧪", "🎹",
               "📡", "🧭", "🔊", "🪫", "🧰", "🚨", "❄", "🔥", "⭐", "🏷"]
DECOR_COLORS = {
    "default": COLOR_TEXT_MAIN, "orange": COLOR_PRIMARY, "green": COLOR_OK,
    "amber": COLOR_WARN, "red": COLOR_BAD, "cyan": COLOR_RX, "blue": COLOR_TX,
    "muted": COLOR_TEXT_MUTED,
}


# ── Discovery ─────────────────────────────────────────────────────────────────

@dataclass
class PortRecord:
    """One tty, everything we could learn about it without being asked twice."""
    device: str
    description: str = ""
    hwid: str = ""
    manufacturer: str = ""
    product: str = ""
    serial_number: str = ""
    vid: int = None
    pid: int = None
    location: str = ""
    interface: str = ""
    kind: str = "unknown"          # usb · uart · phantom · bluetooth · virtual · other
    uart_type: str = ""
    io_port: str = ""
    irq: str = ""
    driver: str = ""
    by_id: list = field(default_factory=list)
    by_path: list = field(default_factory=list)
    openable: bool = None          # None = not probed
    open_error: str = ""
    lines: dict = field(default_factory=dict)   # CTS/DSR/CD/RI at probe time
    notes: list = field(default_factory=list)

    @property
    def usb_id(self):
        if self.vid is not None and self.pid is not None:
            return "%04x:%04x" % (self.vid, self.pid)
        return ""

    @property
    def identity_basis(self):
        """The unique detail a kept name hangs off — and whether it IS unique.

        Everything the registry keeps about a port — the alias, the emoji, the
        preset, the line, the running totals — is filed under `identity`, so the
        rung this ladder stops on decides what a remembered name actually means.
        A weak rung does not lose the name when the cable moves; it hands the name
        to whatever adapter took the old place, which is the worse failure and the
        silent one. So the rung is reported, not hidden: the detail panel and the
        Decorate dialog both say what the name is pinned to, and let the operator
        decide — a bench with exactly one CH340 on it is entitled to name it.

        Returns (key, unique, how).
        """
        if self.usb_id and self.serial_number:
            return ("usb:%s:%s" % (self.usb_id, self.serial_number), True,
                    "serial number %s — this adapter, in any port, on any boot"
                    % self.serial_number)
        if self.by_id:
            return ("byid:%s" % os.path.basename(self.by_id[0]), False,
                    "a /dev/serial/by-id name with no serial number in it — a second "
                    "adapter of the same model answers to the same key")
        if self.usb_id and self.location:
            return ("usbloc:%s:%s" % (self.usb_id, self.location), False,
                    "VID:PID plus USB port %s — move the cable to another socket and "
                    "the name stays behind on the socket" % self.location)
        if self.kind == "uart":
            return ("dev:%s" % self.device, True,
                    "the kernel node, which for a soldered-down UART is the same "
                    "silicon every boot")
        return ("dev:%s" % self.device, False,
                "the kernel node, which is enumeration order — whichever device came "
                "up first this boot holds this name")

    @property
    def identity(self):
        """Stable key for the registry — survives a replug onto another node."""
        return self.identity_basis[0]

    @property
    def identity_is_unique(self):
        """False when the key names a socket or a boot order, not a device."""
        return self.identity_basis[1]

    @property
    def is_real(self):
        return self.kind != "phantom"


# Every place a tty node can turn up. `scan_ports` walks it to enumerate and the
# hot-plug watcher walks it twice a second to notice arrivals, so it is one list.
TTY_GLOBS = ("/dev/ttyUSB*", "/dev/ttyACM*", "/dev/ttyAMA*", "/dev/ttyS*",
             "/dev/rfcomm*", "/dev/ttymxc*", "/dev/cu.*", "/dev/tty.*")


def present_devices():
    """Every tty node on this box right now — WITHOUT opening one of them.

    The watcher's whole budget. Opening a tty asserts DTR, so a poll that probed
    would reset an Arduino every two seconds; this only asks the filesystem and
    pyserial's enumeration what exists, which is enough to spot a cable going in.
    """
    found = set()
    if PYSERIAL:
        found.update(info.device for info in list_ports.comports())
    for pattern in TTY_GLOBS:
        found.update(glob.glob(pattern))
    return found


def human_span(seconds):
    """A duration a bench reads at a glance — 00:04:12, and days once it is long."""
    seconds = int(max(0, seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return "%dd %02dh %02dm" % (days, hours, minutes)
    return "%02d:%02d:%02d" % (hours, minutes, secs)


def _symlinks_by_target():
    """/dev/serial/by-id and by-path, resolved back to their targets."""
    by_id, by_path = {}, {}
    for base, sink in (("/dev/serial/by-id", by_id), ("/dev/serial/by-path", by_path)):
        if not os.path.isdir(base):
            continue
        for name in os.listdir(base):
            link = os.path.join(base, name)
            try:
                sink.setdefault(os.path.realpath(link), []).append(link)
            except OSError:
                pass
    return by_id, by_path


def _tiocgserial(device):
    """(type_int, io_port, irq) or None. Opens O_NONBLOCK|O_NOCTTY — no DTR."""
    if fcntl is None:
        return None
    try:
        fd = os.open(device, os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError:
        return None
    try:
        buffer = fcntl.ioctl(fd, TIOCGSERIAL, b"\0" * 72)
        type_, line, port, irq = struct.unpack("iiIi", buffer[:16])
        return type_, port, irq
    except OSError:
        return None
    finally:
        os.close(fd)


def _blank_if_placeholder(value):
    """pyserial fills `description` and `hwid` with the literal string "n/a"."""
    value = (value or "").strip()
    return "" if value.lower() in ("n/a", "none", "unknown") else value


def _sysfs_driver(device):
    """The driver bound to the node, when the answer means anything.

    /sys/class/tty/ttyS0/device/driver resolves onto the serial-base bookkeeping
    bus and answers "port" or "ctrl" on every motherboard UART alike — a field
    that is the same for everything is not a field. USB nodes answer properly
    (pl2303, ftdi_sio, cp210x, ch341), which is the case worth reporting.
    """
    node = os.path.basename(device)
    link = "/sys/class/tty/%s/device/driver" % node
    try:
        name = os.path.basename(os.readlink(link))
    except OSError:
        return ""
    return "" if name in ("port", "ctrl") else name


def _classify(record):
    node = os.path.basename(record.device)
    if record.usb_id or "USB" in record.hwid.upper():
        record.kind = "usb"
    elif node.startswith("rfcomm"):
        record.kind = "bluetooth"
    elif node.startswith(("pts", "ttyp", "ttyv")):
        record.kind = "virtual"
    elif node.startswith("ttyS"):
        probed = _tiocgserial(record.device)
        if probed is None:
            record.kind = "uart"
            record.uart_type = "unreadable (no TIOCGSERIAL)"
        else:
            type_, io_port, irq = probed
            record.uart_type = UART_TYPES.get(type_, "type %d" % type_)
            record.io_port = hex(io_port) if io_port else ""
            record.irq = str(irq) if irq else ""
            record.kind = "phantom" if type_ == 0 else "uart"
            if record.kind == "phantom":
                record.notes.append(
                    "The 8250 driver registers ttyS0..S31 unconditionally. This node "
                    "answers PORT_UNKNOWN, so there is no UART behind it — it is not a "
                    "port you can plug anything into.")
    elif node.startswith(("ttyAMA", "ttyUSB", "ttyACM", "ttymxc", "ttyO", "ttySC")):
        record.kind = "uart" if not node.startswith(("ttyUSB", "ttyACM")) else "usb"
    else:
        record.kind = "other"
    return record


def _open_probe(record, timeout=0.35):
    """Open, read the modem lines, close. This asserts DTR — caller decides."""
    if not PYSERIAL:
        record.openable, record.open_error = None, "pyserial not installed"
        return record
    try:
        with serial.Serial(record.device, 9600, timeout=timeout, write_timeout=timeout) as ser:
            record.openable = True
            try:
                record.lines = {"CTS": ser.cts, "DSR": ser.dsr, "CD": ser.cd, "RI": ser.ri}
            except (OSError, serial.SerialException):
                record.lines = {}
            try:
                waiting = ser.in_waiting
                if waiting:
                    record.notes.append("%d byte(s) already waiting — something is talking." % waiting)
            except (OSError, serial.SerialException):
                pass
    except serial.SerialException as exc:
        record.openable = False
        record.open_error = str(exc)
        low = record.open_error.lower()
        if "permission" in low:
            record.notes.append("Permission denied. `sudo usermod -aG dialout $USER`, then log out and in.")
        elif "busy" in low or "resource temporarily" in low:
            record.notes.append("Busy — another process holds it. `fuser -v %s` names it." % record.device)
    except OSError as exc:
        record.openable, record.open_error = False, str(exc)
    return record


def scan_ports(open_probe=True, progress=None):
    """Every tty this host offers, classified. The Scan button lands here."""
    records = []
    if not PYSERIAL:
        return records

    by_id, by_path = _symlinks_by_target()
    listed = {p.device: p for p in list_ports.comports()}

    # list_ports misses nodes it has no rule for; the glob catches the rest.
    for pattern in TTY_GLOBS:
        for device_path in glob.glob(pattern):
            listed.setdefault(device_path, None)

    def sort_key(device_path):
        m = re.match(r"^(\D+)(\d+)$", os.path.basename(device_path))
        return (m.group(1), int(m.group(2))) if m else (os.path.basename(device_path), -1)

    for scan_index, device_path in enumerate(sorted(listed, key=sort_key)):
        info = listed[device_path]
        record = PortRecord(device=device_path)
        if info is not None:
            record.description = _blank_if_placeholder(info.description)
            record.hwid = _blank_if_placeholder(info.hwid)
            record.manufacturer = info.manufacturer or ""
            record.product = info.product or ""
            record.serial_number = info.serial_number or ""
            record.vid, record.pid = info.vid, info.pid
            record.location = info.location or ""
            record.interface = info.interface or ""
        real = os.path.realpath(device_path)
        record.by_id = by_id.get(real, [])
        record.by_path = by_path.get(real, [])
        record.driver = _sysfs_driver(device_path)
        _classify(record)

        if progress:
            progress(scan_index + 1, len(listed), device_path)
        if open_probe and record.is_real:
            _open_probe(record)
        records.append(record)
    # Phantoms are RETURNED, not dropped: the count of nodes that are not ports
    # is a finding, and the operator toggles whether the tree shows them.
    return records


def read_one_port(device, open_probe=False):
    """Everything `scan_ports` learns, for ONE node.

    A full scan on a bench with 33 nodes is 33 opens, and both the Refresh button
    and the hot-plug watcher want exactly one. They share this so that a port
    adopted mid-session carries the same fields — driver, by-id, classification —
    as one that came out of a sweep; a watcher that filled in half of them would
    give the registry a different identity for the same adapter.
    """
    record = PortRecord(device=device)
    if PYSERIAL:
        for info in list_ports.comports():
            if info.device == device:
                record.description = _blank_if_placeholder(info.description)
                record.hwid = _blank_if_placeholder(info.hwid)
                record.manufacturer = info.manufacturer or ""
                record.product = info.product or ""
                record.serial_number = info.serial_number or ""
                record.vid, record.pid = info.vid, info.pid
                record.location = info.location or ""
                record.interface = info.interface or ""
                break
    by_id, by_path = _symlinks_by_target()
    real = os.path.realpath(device)
    record.by_id, record.by_path = by_id.get(real, []), by_path.get(real, [])
    record.driver = _sysfs_driver(device)
    _classify(record)
    if not os.path.exists(device):
        record.notes.append("The node is GONE — the device was unplugged.")
        record.openable, record.open_error = False, "no such device"
    elif open_probe and record.is_real:
        _open_probe(record)
    return record


# ── Registry: decoration and renaming ─────────────────────────────────────────

PORT_SECTION_PREFIX = "port:"
PORT_SECTION_BANNER = ("# ── ports ── written by SERIAL.py when a port is decorated or renamed. "
                       "Edit the values, not the section names.")
LEGACY_REGISTRY_PATH = os.path.join(HERE, "ports.json")

# What a kept name keeps BESIDES the name. An operator who found a meter's baud by
# sweeping for it should not have to find it twice, so the preset and the line live
# in the same `[port:<identity>]` section as the alias — under the same key, which
# means they follow the adapter and not the node.
LINE_KEYS = ("preset", "baud", "data_bits", "parity", "stop_bits",
             "flow_control", "line_ending")

# Accumulated across sessions, in whole seconds, on the same key.
TALLY_KEYS = ("connected_seconds", "present_seconds")


def line_summary(entry):
    """A kept line spelled the way `LinkSettings.short` spells a preset's."""
    if not entry.get("baud"):
        return ""
    try:
        stop = "%g" % float(entry.get("stop_bits", "1"))
    except ValueError:
        stop = entry.get("stop_bits", "1")
    return "%s %s%s%s %s ⏎%s" % (entry["baud"], entry.get("data_bits", "8"),
                                 entry.get("parity", "N"), stop,
                                 entry.get("flow_control", "none"),
                                 entry.get("line_ending", "LF (\\n)").split(" ")[0])


class PortRegistry:
    """Aliases, emoji, colours and notes, keyed by PortRecord.identity.

    Stored in `config.ini`, as `[port:<identity>]` sections. A name an operator
    typed for a port on this bench is configuration, and configuration here lives
    in an ini — a second file holding half of it is a second place to look.

    THE WRITER IS TEXTUAL, AND THAT IS THE POINT. `ConfigParser.write()` would
    render this file back without a single one of its comments, and the comments
    are what the file is for: why there is no public broker fallback, why the
    open-probe is a switch, what a null-modem cable has to do with anything. So
    `save()` keeps every byte that is not a `[port:*]` section and regenerates
    only those, at the end.
    """

    def __init__(self, path=LOCAL_CONFIG):
        self.path = path
        self.data = {}
        self.load()

    def load(self):
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(self.path, encoding="utf-8")
        except (OSError, configparser.Error):
            self.data = {}
            return
        self.data = {}
        for section in parser.sections():
            if section.startswith(PORT_SECTION_PREFIX):
                identity = section[len(PORT_SECTION_PREFIX):]
                self.data[identity] = {key: value for key, value
                                       in parser.items(section) if value != ""}
        self._migrate_legacy()

    def _migrate_legacy(self):
        """Carry decoration over from the ports.json this used to write.

        One-way and once: the json is renamed aside rather than deleted, because
        an operator who spent an afternoon naming twelve ports should not have to
        take this migration on trust.
        """
        if not os.path.exists(LEGACY_REGISTRY_PATH):
            return
        try:
            with open(LEGACY_REGISTRY_PATH, "r", encoding="utf-8") as fh:
                legacy = json.load(fh).get("ports", {})
        except (OSError, ValueError):
            return
        carried = 0
        for identity, entry in legacy.items():
            if identity not in self.data and isinstance(entry, dict):
                self.data[identity] = {key: str(value) for key, value
                                       in entry.items() if value not in ("", None)}
                carried += 1
        if carried:
            self.save()
        try:
            os.replace(LEGACY_REGISTRY_PATH, LEGACY_REGISTRY_PATH + ".migrated")
        except OSError:
            pass

    def save(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                original = fh.read()
        except OSError:
            original = ""

        kept, inside_port_section = [], False
        for line in original.splitlines():
            header = re.match(r"\s*\[([^\]]+)\]\s*$", line)
            if header:
                inside_port_section = header.group(1).startswith(PORT_SECTION_PREFIX)
            elif line.strip() == PORT_SECTION_BANNER.strip():
                continue          # ours; regenerated below rather than accumulated
            if not inside_port_section:
                kept.append(line)
        while kept and not kept[-1].strip():
            kept.pop()

        body = "\n".join(kept)
        if self.data:
            body += "\n\n" + PORT_SECTION_BANNER + "\n"
            for identity in sorted(self.data):
                entry = self.data[identity]
                if not entry:
                    continue
                body += "\n[%s%s]\n" % (PORT_SECTION_PREFIX, identity)
                for key in sorted(entry):
                    # An ini continues a value on indented lines, which is how a
                    # multi-line note survives the round trip.
                    value = str(entry[key]).replace("\n", "\n\t")
                    body += "%s = %s\n" % (key, value)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as fh:
            fh.write(body.rstrip("\n") + "\n")
        os.replace(temporary, self.path)

    def get(self, record):
        return self.data.get(record.identity, {})

    def set(self, record, **fields):
        """Write one port's decoration through to config.ini immediately.

        Every caller that changes a name lands here — the Decorate dialog, the
        Rename dialog, and the probe window naming ports from what answered — so
        there is one place that persists and it does so on the change, not at
        exit. An app that only saves when it closes loses the afternoon to a
        crash.
        """
        entry = dict(self.data.get(record.identity, {}))
        entry.update({key: value for key, value in fields.items() if value is not None})
        entry["device_last_seen"] = record.device
        self.data[record.identity] = {key: str(value) for key, value
                                      in entry.items() if str(value) != ""}
        self.save()

    def forget(self, record):
        self.data.pop(record.identity, None)
        self.save()

    def knows(self, record):
        """True when this exact device has been here before under a kept name."""
        return bool(self.get(record))

    def line(self, record):
        """The preset and link settings this port was last talked to on."""
        entry = self.get(record)
        return {key: entry[key] for key in LINE_KEYS if entry.get(key)}

    def remember_line(self, record, **fields):
        """Keep the link beside the name — but only for a port that HAS a name.

        Being named is what opts a port into being remembered. Without that gate,
        clicking through 33 nodes would put 33 `[port:*]` sections into config.ini,
        every one of them recording a default nobody chose. Returns True only when
        something actually changed, so a click that changes nothing writes nothing.
        """
        if not self.get(record):
            return False
        wanted = {key: str(value) for key, value in fields.items()
                  if key in LINE_KEYS and str(value) != ""}
        current = self.line(record)
        if not wanted or all(current.get(key) == value for key, value in wanted.items()):
            return False
        self.set(record, **wanted)
        return True

    def add_seconds(self, record, key, seconds):
        """Accumulate a duration onto a named port, in whole seconds.

        Only for a port with an entry: a running total against a node nobody named
        is a number about nothing in particular, and it would create the section.
        Returns the new total, or 0.0 when nothing was kept.
        """
        if key not in TALLY_KEYS or not self.get(record) or seconds < 1:
            return 0.0
        total = float(self.get(record).get(key, 0) or 0) + float(seconds)
        self.set(record, **{key: "%d" % round(total)})
        return total

    def tally(self, record, key):
        try:
            return float(self.get(record).get(key, 0) or 0)
        except ValueError:
            return 0.0

    def alias(self, record):
        """The name the operator gave this port, or "" if they have not."""
        return self.get(record).get("alias", "").strip()

    def label(self, record):
        entry = self.get(record)
        emoji = entry.get("emoji", "")
        name = (self.alias(record) or record.description
                or os.path.basename(record.device))
        return ("%s %s" % (emoji, name)).strip()

    def color(self, record):
        return DECOR_COLORS.get(self.get(record).get("color", "default"), COLOR_TEXT_MAIN)


def udev_rule_for(record, symlink_name):
    """The rule that renames this port system-wide, and why it matches that way."""
    # A slash survives: udev creates /dev/apk/<name> for SYMLINK+="apk/<name>",
    # which is how a bench keeps its ports out of the top of /dev.
    safe = re.sub(r"[^A-Za-z0-9_./-]", "_", symlink_name).strip("_/")
    safe = re.sub(r"/{2,}", "/", safe)
    if not safe:
        return None, "A symlink name is required."
    if record.usb_id and record.serial_number:
        vid, pid = record.usb_id.split(":")
        match = ('SUBSYSTEM=="tty", ATTRS{idVendor}=="%s", ATTRS{idProduct}=="%s", '
                 'ATTRS{serial}=="%s"' % (vid, pid, record.serial_number))
        why = "Matched on USB serial number — survives replugging into any port."
    elif record.usb_id:
        vid, pid = record.usb_id.split(":")
        match = ('SUBSYSTEM=="tty", ATTRS{idVendor}=="%s", ATTRS{idProduct}=="%s"'
                 % (vid, pid))
        why = ("This adapter reports no serial number, so the rule matches VID:PID "
               "alone — a second identical adapter would collide with it.")
    else:
        match = 'SUBSYSTEM=="tty", KERNEL=="%s"' % os.path.basename(record.device)
        why = ("Not a USB device, so the rule matches the kernel node name. That is "
               "stable for a motherboard UART and meaningless for anything hot-plugged.")
    rule = ('# APK.audio RS232 Explorer — %s\n%s, SYMLINK+="%s", MODE="0660", GROUP="dialout"\n'
            % (record.device, match, safe))
    return rule, why


# ── Publishing: the SQLite exchange, and the local broker ─────────────────────

# The BareMetal exchange, one directory up. `Storage:MQTT/mqtt_db_manager.py`
# owns mqtt_logs / manager_configs / telemetry_history; these two tables are
# ADDITIVE and this file is the only writer of them. Nothing here inserts into
# mqtt_logs — that table records messages that actually arrived on a broker, and
# a scan result written there would be a message no one sent.
#
# THE TWO WRITERS MUST RESOLVE THE SAME FILE, so this reads mqtt_db_manager's
# own APK_MQTT_DB first — the container sets it, because the exchange directory
# is named `Storage:MQTT` and a volume cannot be mounted on a path with a colon
# in it. Without this line the node would write the container's exchange to
# /var/lib/apkaudio and the RS232 scan to a second database inside the image,
# and both would look like they had worked.
#
# The directory is resolved by `_exchange_directory()` at the top of this file —
# ONE list of spellings for the whole module, not a second copy here. That
# distinction is the defect this file has already had twice: `MQTT Data base`
# became `Storage:MQTT` on 2026-09-04, the walk was added here, and
# `MASTER_CONFIG` kept its literal and went stale in silence.
def _exchange_database():
    override = os.environ.get("APK_MQTT_DB")
    if override:
        return override
    filename = _setting(CONFIG.get, "database", "db_file", "mqtt_exchange.db")
    return os.path.join(_exchange_directory(), filename)


DATABASE_PATH = _exchange_database()
# `[database] db_file` is a bare filename in the master ini and is resolved
# against the exchange directory, exactly as mqtt_db_manager.py resolves it —
# joining it onto THIS directory would create a second, empty database beside
# SERIAL.py, which is the mistake that file's header records having made.
MQTT_TOPIC_BASE = "%s/RS232" % _setting(
    CONFIG.get, "topics", "baremetal_base", "APK.audio/System/BareMetal").rstrip("/")

SCHEMA = """
CREATE TABLE IF NOT EXISTS serial_ports (
    identity       TEXT NOT NULL,
    host           TEXT NOT NULL,
    device         TEXT,
    kind           TEXT,
    description    TEXT,
    hwid           TEXT,
    vid            INTEGER,
    pid            INTEGER,
    serial_number  TEXT,
    manufacturer   TEXT,
    product        TEXT,
    location       TEXT,
    driver         TEXT,
    uart_type      TEXT,
    io_port        TEXT,
    irq            TEXT,
    by_id          TEXT,
    openable       INTEGER,
    open_error     TEXT,
    lines_json     TEXT,
    alias          TEXT,
    emoji          TEXT,
    color          TEXT,
    note           TEXT,
    symlink        TEXT,
    first_seen     REAL,
    last_seen      REAL,
    PRIMARY KEY (identity, host)
);
CREATE TABLE IF NOT EXISTS serial_port_scans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    host           TEXT,
    scanned_at     REAL,
    nodes          INTEGER,
    real_ports     INTEGER,
    openable       INTEGER,
    phantom        INTEGER,
    report         TEXT
);
CREATE INDEX IF NOT EXISTS idx_serial_ports_host ON serial_ports (host);
"""

PORT_COLUMNS = ["identity", "host", "device", "kind", "description", "hwid", "vid", "pid",
                "serial_number", "manufacturer", "product", "location", "driver", "uart_type",
                "io_port", "irq", "by_id", "openable", "open_error", "lines_json", "alias",
                "emoji", "color", "note", "symlink", "first_seen", "last_seen"]


class PortStore:
    """What the bench found, kept after the window closes.

    Keyed (identity, host): the same FTDI adapter carried to a second machine is
    a second row, because "which port is it here" is a per-host question. The row
    survives unplugging — `last_seen` is how you learn a port went away, and a
    row you can no longer find is exactly the thing worth knowing.
    """

    def __init__(self, path=DATABASE_PATH):
        self.path = path
        self.host = platform.node() or "unknown-host"

    @property
    def exists(self):
        return os.path.exists(self.path)

    def _connect(self):
        directory = os.path.dirname(self.path)
        if not os.path.isdir(directory):
            raise OSError("the exchange directory is missing: %s" % directory)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.executescript(SCHEMA)
        return connection

    def _row(self, record, entry, now):
        return {
            "identity": record.identity, "host": self.host, "device": record.device,
            "kind": record.kind, "description": record.description, "hwid": record.hwid,
            "vid": record.vid, "pid": record.pid, "serial_number": record.serial_number,
            "manufacturer": record.manufacturer, "product": record.product,
            "location": record.location, "driver": record.driver, "uart_type": record.uart_type,
            "io_port": record.io_port, "irq": record.irq, "by_id": ", ".join(record.by_id),
            "openable": None if record.openable is None else int(record.openable),
            "open_error": record.open_error,
            "lines_json": json.dumps(record.lines) if record.lines else "",
            "alias": entry.get("alias", ""), "emoji": entry.get("emoji", ""),
            "color": entry.get("color", ""), "note": entry.get("note", ""),
            "symlink": entry.get("symlink", ""),
            "first_seen": now, "last_seen": now,
        }

    def publish(self, records, registry, report="", include_phantoms=False):
        """Upsert every real port and append one scan row. Returns a summary."""
        now = time.time()
        wanted = [r for r in records if r.is_real or include_phantoms]
        columns = ", ".join(PORT_COLUMNS)
        placeholders = ", ".join(":" + c for c in PORT_COLUMNS)
        # first_seen is the one column an update must NOT overwrite — it is the
        # answer to "how long has this adapter been on this bench".
        updates = ", ".join("%s=excluded.%s" % (c, c) for c in PORT_COLUMNS
                            if c not in ("identity", "host", "first_seen"))
        sql = ("INSERT INTO serial_ports (%s) VALUES (%s) "
               "ON CONFLICT(identity, host) DO UPDATE SET %s, "
               "first_seen=MIN(serial_ports.first_seen, excluded.first_seen)"
               % (columns, placeholders, updates))
        real = [r for r in records if r.is_real]
        with self._connect() as connection:
            before = {row[0] for row in connection.execute(
                "SELECT identity FROM serial_ports WHERE host=?", (self.host,))}
            connection.executemany(sql, [self._row(r, registry.get(r), now) for r in wanted])
            connection.execute(
                "INSERT INTO serial_port_scans (host, scanned_at, nodes, real_ports, "
                "openable, phantom, report) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.host, now, len(records), len(real),
                 sum(1 for r in real if r.openable), len(records) - len(real), report))
            connection.commit()
        new = [r for r in wanted if r.identity not in before]
        return {"database": self.path, "host": self.host, "written": len(wanted),
                "new": len(new), "updated": len(wanted) - len(new),
                "skipped_phantoms": len(records) - len(real) if not include_phantoms else 0}

    def history(self):
        """Every port this host has ever published, newest sighting first."""
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM serial_ports WHERE host=? ORDER BY last_seen DESC, device",
                (self.host,)).fetchall()
            scans = connection.execute(
                "SELECT scanned_at, nodes, real_ports, openable, phantom "
                "FROM serial_port_scans WHERE host=? ORDER BY scanned_at DESC LIMIT 12",
                (self.host,)).fetchall()
        return [dict(r) for r in rows], [dict(s) for s in scans]


# THE SHARED BROKER LIST IS IN `Baremetal:Manager/`, NOT AT THE NODE ROOT.
#
# This import used to be `sys.path.insert(0, NODE_ROOT)` followed by a bare
# `import mqtt_broker_discovery`, and the module has never been at the node
# root -- so `publish_to_broker()` raised ModuleNotFoundError on its FIRST line
# of real work, on every bench, from whichever directory it was launched. The
# `[mqtt] enabled` guard above it does not hide this: `enabled` is not written
# in either config.ini, the fallback is True, and no lane calls this function,
# so the fault surfaced only at the moment an operator pressed publish.
#
# The other four callers -- `Monitor Probes/SpaceNavigator`, `Monitor Probes/
# Linux Desktop Monitor`, `test/check-broker-candidates.py` and
# `DockTor/SRC/manager/report.py` -- all name `Baremetal:Manager/`
# explicitly. This one was the outlier, and now it is not.
#
# It is a NAMED FUNCTION rather than three lines inline so that a test can
# import the module without a broker, without paho and without pressing
# publish: `.apk.scripts/check_rs232_known_devices.py` scenario 8 calls exactly
# this. A path only an operator's click reaches is a path no lane speaks for.
def broker_discovery_module():
    """`Baremetal:Manager/mqtt_broker_discovery.py`, imported by its real path.

    Raises ImportError naming the directory it looked in — an import error that
    says only "no module named mqtt_broker_discovery" costs the reader the one
    fact that settles it.
    """
    manager = os.path.join(NODE_ROOT, "Baremetal:Manager")
    # Idempotent: publish is a button, and a button gets pressed twice.
    if manager not in sys.path:
        sys.path.insert(0, manager)
    try:
        import mqtt_broker_discovery
    except ImportError as exc:
        raise ImportError(
            "the shared broker candidate list is not importable — expected "
            "mqtt_broker_discovery.py in %s (node root resolved to %s): %s"
            % (manager, NODE_ROOT, exc)) from exc
    return mqtt_broker_discovery


def publish_to_broker(records, registry, timeout=4.0):
    """Retained JSON per port on the CONFIGURED broker. Never a public one.

    `[mqtt] host` / `tcp_port` from the ini go ahead of the loopback, and
    mqtt_broker_discovery.candidates() is called without `allow_public` — so no
    environment variable can put a bench port inventory (host name, adapter
    serial numbers, what is plugged in where) onto a broker this shop does not
    own. qos, retain_status and client_id are the ini's too.
    """
    if not MQTT_ENABLED:
        raise OSError("[mqtt] enabled = false in the configuration — nothing was published")
    mqtt_broker_discovery = broker_discovery_module()
    import paho.mqtt.client as mqtt

    host = platform.node() or "unknown-host"
    last_error = None
    for broker_host, broker_port, label in mqtt_broker_discovery.candidates(
            configured=(BROKER_HOST, BROKER_PORT)):
        try:
            with socket.create_connection((broker_host, broker_port), timeout=1.5):
                pass
        except OSError as exc:
            last_error = "%s (%s:%s) — %s" % (label, broker_host, broker_port, exc)
            continue
        client_id = "%s_RS232_%d" % (BROKER_CLIENT_ID, os.getpid())
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        except (AttributeError, TypeError):             # paho 1.x
            client = mqtt.Client(client_id=client_id)
        if BROKER_USERNAME:
            client.username_pw_set(BROKER_USERNAME, BROKER_PASSWORD or None)
        # The broker states its own reason in the CONNACK. Guessing at it in the
        # error message instead of reading it here is how "check your broker"
        # becomes the whole of the diagnosis.
        refusal = []
        client.on_connect = lambda cl, ud, flags, rc, props=None: refusal.append(rc)
        try:
            client.connect(broker_host, broker_port, keepalive=BROKER_KEEPALIVE)
        except (OSError, ValueError) as exc:
            last_error = "%s (%s:%s) — %s" % (label, broker_host, broker_port, exc)
            continue
        client.loop_start()
        # A socket that opens is not a session that connected. CONNACK arrives on
        # the network loop, so a broker that refuses the client — anonymous
        # denied, bad credentials, client-id rejected — leaves publish() queueing
        # into a void and wait_for_publish() blocking on it forever. Wait for the
        # session, and give every wait a deadline.
        deadline = time.time() + timeout
        while not client.is_connected() and time.time() < deadline:
            time.sleep(0.05)
        if not client.is_connected():
            client.loop_stop()
            client.disconnect()
            said = str(refusal[0]) if refusal else "no CONNACK in %.0f s" % timeout
            hint = ""
            if "auth" in said.lower() or "not authorized" in said.lower():
                hint = (" The broker wants a credential — set [mqtt] username and password "
                        "in config.ini.")
            last_error = ("%s (%s:%s) refused the connection: %s.%s"
                          % (label, broker_host, broker_port, said, hint))
            continue
        published = 0
        try:
            for record in records:
                if not record.is_real:
                    continue
                entry = registry.get(record)
                payload = {
                    "host": host, "device": record.device, "identity": record.identity,
                    "kind": record.kind, "description": record.description,
                    "usb": record.usb_id, "serial_number": record.serial_number,
                    "manufacturer": record.manufacturer, "product": record.product,
                    "driver": record.driver, "uart": record.uart_type,
                    "openable": record.openable, "open_error": record.open_error,
                    "lines": record.lines, "alias": entry.get("alias", ""),
                    "emoji": entry.get("emoji", ""), "symlink": entry.get("symlink", ""),
                    "note": entry.get("note", ""), "scanned_at": time.time(),
                }
                topic = "%s/%s/%s" % (MQTT_TOPIC_BASE, host, os.path.basename(record.device))
                client.publish(topic, json.dumps(payload), qos=BROKER_QOS,
                               retain=BROKER_RETAIN).wait_for_publish(timeout=timeout)
                published += 1
            summary = {"host": host, "ports": published, "scanned_at": time.time()}
            client.publish("%s/%s/scan" % (MQTT_TOPIC_BASE, host), json.dumps(summary),
                           qos=BROKER_QOS, retain=BROKER_RETAIN).wait_for_publish(timeout=timeout)
        finally:
            client.loop_stop()
            client.disconnect()
        return "%s (%s:%s)" % (label, broker_host, broker_port), published
    raise OSError("no broker answered — %s" % (last_error or "no candidates"))


# ── Known devices, komand verbs, and connection presets ───────────────────────
#
# None of the instrument knowledge below lives in this file.
# `Instruments:VISA/` is the catalogue — `_komand/knownDevices.json` names 181 models with their
# manufacturer, class and notes, and 16 of them carry a `.komand` holding the
# actual SCPI, sorted into `nab` (queries), `do` (actions), `set` and `rig`.
# `presets.json` beside this file adds the ONE thing the catalogue has no field
# for: what the RS-232 link has to be set to, and which verbs prove the box is
# alive. A step names a verb — "nab:Read_IDN" — and the SCPI is resolved out of
# the komand at run time, so correcting a command in the catalogue corrects the
# test and there is never a second copy to keep in step.
#
# Note `Instruments:VISA/DMM` held the real files since 2026-09-05. Every path here
# is opened rather than walked, because `find` without -L returns nothing at all.

# NO `..` COUNT AT ALL ANY MORE -- see `_node_root` above, which is the whole
# argument. This line carried three pardirs, then one, and was wrong in between
# both times: the PLAN-337.01 flatten lifted this crate out of
# backend/ComProtocols/ without recounting, so it resolved to
# <repo>/Vendors/Visa Instruments -- outside the node root, outside the
# checkout's meaning -- and nothing said so until PLAN-336.01 moved the
# catalogue and the lane finally read the path aloud. The catalogue is a sibling
# of the crate directories wherever they are, so that is what this asks for.
INSTRUMENTS_DIRECTORY = os.path.join(NODE_ROOT, "Instruments:VISA")
KNOWN_DEVICES_PATH = os.path.join(INSTRUMENTS_DIRECTORY, "_komand", "knownDevices.json")
PRESETS_PATH = os.path.join(HERE, "presets.json")

PARITY_NAMES = {"N": "None", "E": "Even", "O": "Odd", "M": "Mark", "S": "Space"}


@dataclass
class LinkSettings:
    """One row of the parameter space: what the UART is set to, and how a line ends."""
    baud: int = 9600
    word_bits: int = 8
    parity: str = "N"
    stop_bits: float = 1
    flow: str = "none"
    ending: str = "LF (\\n)"
    why: str = ""

    @property
    def frame(self):
        stop = "%g" % float(self.stop_bits)
        return "%d%s%s" % (self.word_bits, self.parity, stop)

    @property
    def short(self):
        return "%d %s %s ⏎%s" % (self.baud, self.frame, self.flow,
                                 self.ending.split(" ")[0])

    @property
    def key(self):
        return (self.baud, self.word_bits, self.parity, float(self.stop_bits),
                self.flow, self.ending)

    def replace(self, **fields):
        merged = dict(baud=self.baud, word_bits=self.word_bits, parity=self.parity,
                      stop_bits=self.stop_bits, flow=self.flow, ending=self.ending)
        why = fields.pop("why", "")
        merged.update({k: v for k, v in fields.items() if k in merged})
        return LinkSettings(why=why, **merged)

    def serial_kwargs(self, timeout=0.08):
        sizes = {5: serial.FIVEBITS, 6: serial.SIXBITS, 7: serial.SEVENBITS,
                 8: serial.EIGHTBITS}
        stops = {1.0: serial.STOPBITS_ONE, 1.5: serial.STOPBITS_ONE_POINT_FIVE,
                 2.0: serial.STOPBITS_TWO}
        return dict(baudrate=int(self.baud), bytesize=sizes[int(self.word_bits)],
                    parity=self.parity, stopbits=stops[float(self.stop_bits)],
                    rtscts=(self.flow == "RTS/CTS"), xonxoff=(self.flow == "XON/XOFF"),
                    dsrdtr=(self.flow == "DSR/DTR"), timeout=timeout, write_timeout=2.0)

    # presets.json spells three of these the way a datasheet does; the mapping is
    # explicit so that renaming a field here cannot silently start dropping a key
    # the JSON still sets.
    FIELD_NAMES = {"baud": "baud", "data_bits": "word_bits", "parity": "parity",
                   "stop_bits": "stop_bits", "flow_control": "flow",
                   "line_ending": "ending", "why": "why"}

    @classmethod
    def from_config(cls, data, base=None):
        link = base.replace() if base else cls()
        fields = {cls.FIELD_NAMES[key]: value for key, value in data.items()
                  if key in cls.FIELD_NAMES}
        return link.replace(**fields)


@dataclass
class Preset:
    """A connection preset, addressed the way the bench names it."""
    model: str
    vendor: str
    klass: str
    link: LinkSettings
    alternates: list = field(default_factory=list)
    sequence: list = field(default_factory=list)
    restore: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    identify_pattern: str = ""
    confidence: str = "family"
    known: dict = field(default_factory=dict)
    komand_path: str = ""
    snapshot_path: str = ""
    common: dict = field(default_factory=dict)

    @property
    def id(self):
        return "Vendors:%s:%s:%s" % (self.vendor, self.klass, self.model)

    @property
    def candidates(self):
        """The preset's own settings first, then its alternates, deduplicated."""
        out, seen = [], set()
        for link in [self.link] + list(self.alternates):
            if link.key not in seen:
                seen.add(link.key)
                out.append(link)
        return out


class DeviceCatalog:
    """knownDevices.json + presets.json + the komand files, joined on the model.

    Every load failure is collected rather than raised: a bench tool that will
    not open because one JSON file moved is a bench tool nobody can use to find
    out that the JSON file moved.
    """

    def __init__(self):
        self.known = {}
        self.presets = []
        self.defaults = {}
        self.identify = {}
        self.families = {}
        self.errors = []
        self._komand_cache = {}
        self.load()

    def load(self):
        try:
            with open(KNOWN_DEVICES_PATH, "r", encoding="utf-8") as fh:
                self.known = {k: v for k, v in json.load(fh).items()
                              if not k.startswith("_")}
        except (OSError, ValueError) as exc:
            self.errors.append("knownDevices.json — %s" % exc)
        try:
            with open(PRESETS_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            self.errors.append("presets.json — %s" % exc)
            return
        self.families = data.get("families", {})
        self.identify = data.get("identify", {})
        self.defaults = data.get("_default_sequence", {})
        for model, entry in data.get("devices", {}).items():
            if model.startswith("_"):
                continue
            family = self.families.get(entry.get("family", ""), {})
            link = LinkSettings.from_config(family.get("link", {}))
            link = LinkSettings.from_config(entry.get("link", {}), base=link)
            alternates = [LinkSettings.from_config(alt, base=link)
                          for alt in family.get("alternates", [])]
            alternates += [LinkSettings.from_config(alt, base=link)
                           for alt in entry.get("alternates", [])]
            known = self.known.get(model, {})
            self.presets.append(Preset(
                model=model, vendor=entry.get("vendor", "UNKNOWN"),
                klass=entry.get("class", known.get("type", "Instrument")),
                link=link, alternates=alternates,
                sequence=entry.get("sequence") or self.defaults.get("sequence", []),
                restore=entry.get("restore") or self.defaults.get("restore", []),
                notes=entry.get("notes", []) + ([family["description"]]
                                                if family.get("description") else []),
                identify_pattern=entry.get("identify_pattern", ""),
                confidence=entry.get("confidence", "family"),
                known=known,
                komand_path=self._komand_path(known),
                snapshot_path=(os.path.join(HERE, entry["komand_snapshot"])
                               if entry.get("komand_snapshot") else ""),
                common=entry.get("common", {})))
        self.presets.sort(key=lambda p: p.id)

    def snapshot_drift(self, preset):
        """Does the local snapshot still say what the catalogue says?

        A copy nothing compares is a fork, and this repository already carries
        eleven documents that forked exactly this way. Returns a sentence when
        they differ, "" when they agree, and None when there is nothing to
        compare.
        """
        if not preset.snapshot_path or not preset.komand_path:
            return None
        try:
            with open(preset.snapshot_path, "r", encoding="utf-8") as fh:
                local = json.load(fh)
        except (OSError, ValueError) as exc:
            return "the snapshot %s cannot be read — %s" % (
                os.path.basename(preset.snapshot_path), exc)
        book = self.komand(preset)
        if book is None:
            return None
        differences = []
        for section in ("nab", "do", "set", "rig"):
            catalogue = {name: entry.get("scpi") for name, entry in book.get(section, {}).items()}
            copied = {name: entry.get("scpi") for name, entry in local.get(section, {}).items()}
            if catalogue != copied:
                differences.append("%s (%d in the catalogue, %d here)"
                                   % (section, len(catalogue), len(copied)))
        if not differences:
            return ""
        return ("%s has drifted from the catalogue in %s — the catalogue wins, and this panel "
                "is sending its verbs, not the copy's."
                % (os.path.basename(preset.snapshot_path), ", ".join(differences)))

    @staticmethod
    def _komand_path(known):
        rel = known.get("commands")
        if not rel:
            return ""
        path = os.path.join(INSTRUMENTS_DIRECTORY, rel)
        return path if os.path.exists(path) else ""

    def preset_by_id(self, preset_id):
        for preset in self.presets:
            if preset.id == preset_id:
                return preset
        return None

    def preset_for_model(self, model):
        """Exact key, then case-insensitive, then the longest key the string contains."""
        if not model:
            return None
        direct = self.preset_by_model_exact(model)
        if direct:
            return direct
        lowered = model.strip().lower()
        for preset in self.presets:
            if preset.model.lower() == lowered:
                return preset
        hits = [p for p in self.presets if p.model.lower() in lowered]
        return max(hits, key=lambda p: len(p.model)) if hits else None

    def preset_by_model_exact(self, model):
        for preset in self.presets:
            if preset.model == model.strip():
                return preset
        return None

    def known_for_model(self, model):
        """The catalogue entry for a model string, by the same widening match."""
        if not model:
            return None, ""
        model = model.strip()
        if model in self.known:
            return self.known[model], model
        lowered = model.lower()
        for key, entry in self.known.items():
            if key.lower() == lowered:
                return entry, key
        hits = [k for k in self.known if k.lower() in lowered]
        if hits:
            best = max(hits, key=len)
            return self.known[best], best
        return None, ""

    def komand(self, preset):
        """The model's command set — from the catalogue, or from the snapshot.

        Order matters and is not negotiable: the catalogue under `Instruments/`
        is the record, and the copy beside this file is read only when that path
        cannot be. A fallback that ran first would be a fork with a schedule.
        """
        for path in (preset.komand_path, preset.snapshot_path):
            if not path:
                continue
            if path not in self._komand_cache:
                try:
                    with open(path, "r", encoding="utf-8") as fh:
                        self._komand_cache[path] = json.load(fh)
                except (OSError, ValueError) as exc:
                    self.errors.append("%s — %s" % (path, exc))
                    self._komand_cache[path] = None
            if self._komand_cache[path] is not None:
                return self._komand_cache[path]
        return None

    def resolve(self, preset, step):
        """A step's SCPI, from the komand verb it names. (text, source, error)."""
        verb_reference = step.get("komand", "")
        if verb_reference:
            book = self.komand(preset)
            section, _, name = verb_reference.partition(":")
            if book is None:
                if step.get("fallback_scpi"):
                    return step["fallback_scpi"], "fallback (no komand file)", ""
                return "", "", "no komand file for %s — cannot resolve %s" % (preset.model, verb_reference)
            entry = (book.get(section) or {}).get(name)
            if entry is None:
                if step.get("fallback_scpi"):
                    return step["fallback_scpi"], "fallback (%s absent)" % verb_reference, ""
                return "", "", "%s has no %s" % (os.path.basename(preset.komand_path), verb_reference)
            scpi = entry.get("scpi") or entry.get("scpiFast") or ""
            if "<" in scpi:
                # A parameterised verb is not a probe. Sending ":MEAS:VOLT:DC?
                # <range>,<resolution>" literally asks the meter to parse a
                # placeholder, and it answers with an error, not a reading.
                scpi = scpi.split("<")[0].strip().rstrip(",").strip()
            return scpi, "%s · %s" % (os.path.basename(preset.komand_path), verb_reference), ""
        if step.get("scpi"):
            return step["scpi"], "presets.json", ""
        return "", "", "step names neither a komand verb nor an scpi string"


# ── Talking: one transaction, and the sweep that tries all of them ────────────

IDN_FIELDS = 3          # manufacturer, model, serial — firmware is often blank


def _parse_idn_single(raw):
    text = raw.decode("utf-8", "replace").strip().strip("\x00")
    text = "".join(ch for ch in text if ch >= " " or ch in "\t")
    parts = [p.strip() for p in text.split(",")]
    if len(parts) < IDN_FIELDS or not parts[0] or not parts[1]:
        return None
    if len(parts[0]) > 48 or len(parts[1]) > 48:
        return None            # a comma in a wall of noise is not an identity
    return {"manufacturer": parts[0], "model": parts[1],
            "serial": parts[2] if len(parts) > 2 else "",
            "firmware": parts[3] if len(parts) > 3 else "", "raw": text}


def parse_idn(raw):
    """The four fields of a *IDN? answer, or None if this is not one.

    Tries raw bytes first. If parity bit is set (e.g. 7E1 read in 8-bit mode),
    strips the 8th bit (0x7F) so HEWLETT-PACKARD parses cleanly.
    """
    res = _parse_idn_single(raw)
    if res:
        return res
    # Try stripping 8th bit (parity bit in 7-bit modes read in 8-bit framing)
    stripped_bytes = bytes(b & 0x7F for b in raw)
    res_stripped = _parse_idn_single(stripped_bytes)
    if res_stripped:
        res_stripped["parity_stripped"] = True
        return res_stripped
    return None


def printable_ratio(data):
    if not data:
        return 0.0
    return sum(1 for b in data if 32 <= b < 127 or b in (9, 10, 13)) / len(data)


def open_port(port, link, attempts=3, settle=0.3):
    """Open, and give the kernel a moment to finish the last close.

    Closing a USB-serial tty and reopening it inside the same tenth of a second
    returns EBUSY from the driver, not from another process. A baud sweep does
    exactly that nine times in a row, and the resulting `[Errno 16] Device or
    resource busy` sent an operator to `fuser`, which correctly reported no
    holder. So a busy open is retried before it is believed.
    """
    last = None
    for attempt in range(attempts):
        try:
            return serial.Serial(port, **link.serial_kwargs())
        except serial.SerialException as exc:
            if "busy" not in str(exc).lower() and "errno 16" not in str(exc).lower():
                raise
            last = exc
            time.sleep(settle)
    raise last


def read_reply(ser, deadline, quiet=0.25):
    """Read until the far end goes quiet, or the deadline passes."""
    received, last = b"", time.time()
    while time.time() < deadline:
        try:
            chunk = ser.read(ser.in_waiting or 1)
        except (serial.SerialException, OSError):
            break
        if chunk:
            received += chunk
            last = time.time()
        elif received and (time.time() - last) > quiet:
            break
        else:
            time.sleep(0.01)
    return received


def transact(ser, text, ending, read_seconds=1.0, quiet=0.25):
    """Write one line, read what comes back. Returns (sent, received)."""
    payload = text.encode("ascii", "replace") + LINE_ENDINGS.get(ending, b"\n")
    try:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
    except (serial.SerialException, OSError):
        pass
    ser.write(payload)
    try:
        ser.flush()
    except (serial.SerialException, OSError):
        pass                    # XOFF held by the far end; the deadline still applies
    return payload, read_reply(ser, time.time() + read_seconds, quiet)


def classify_reply(sent, got):
    """What the bytes mean. The distinctions here are the whole point of a poke."""
    if not got:
        return "silent", "nothing came back"
    idn = parse_idn(got)
    if idn:
        return "identified", "%s %s" % (idn["manufacturer"], idn["model"])
    stripped = got.strip()
    if stripped and stripped == sent.strip():
        return "echo", ("the far end returned exactly what was sent — that is a loopback "
                        "plug or an echoing terminal, not an instrument")
    ratio = printable_ratio(got)
    if ratio > 0.85:
        return "answered", "%d byte(s) of readable text" % len(got)
    if ratio < 0.4:
        return "garbage", ("%d byte(s), %d%% readable — something IS transmitting and the "
                           "baud or framing is wrong" % (len(got), ratio * 100))
    return "answered", "%d byte(s), %d%% readable" % (len(got), ratio * 100)


# Each setting costs one open, a passive listen and up to three probes, so a
# SILENT port is the slow case: roughly 3.5 s per setting. The counts here are
# what sweep_matrix() actually produces for a preset-led sweep.
SWEEP_DEPTHS = {
    "quick": "the preset and its alternates — ~10 settings, under a minute on a silent port",
    "wide": "every baud × 8N1/8N2 × flow × terminator — ~74 settings, several minutes if silent",
    "exhaustive": "adds 7E1/7O1 framings, bare CR and RTS/CTS — ~156 settings",
}


def sweep_matrix(catalog, depth="quick", preferred=None):
    """The parameter space to walk, most likely first.

    Ordered, not sorted: the first candidate is the one the preset says, because
    the answer is usually the first row and every row costs a second.
    """
    out, seen = [], set()

    def add(link):
        if link.key not in seen:
            seen.add(link.key)
            out.append(link)

    for preset in ([preferred] if preferred else []):
        for link in preset.candidates:
            add(link)
    if not preferred:
        for family in ("agilent_legacy_scpi", "scpi_generic"):
            family_entry = catalog.families.get(family)
            if not family_entry:
                continue
            base = LinkSettings.from_config(family_entry.get("link", {}))
            add(base)
            for alt in family_entry.get("alternates", []):
                add(LinkSettings.from_config(alt, base=base))
    if depth == "quick":
        return out

    for baud in SWEEP_BAUDS:
        for frame in ((8, "N", 1), (8, "N", 2)):
            for flow in ("none", "XON/XOFF"):
                for ending in ("LF (\\n)", "CRLF (\\r\\n)"):
                    add(LinkSettings(baud=baud, word_bits=frame[0], parity=frame[1],
                                     stop_bits=frame[2], flow=flow, ending=ending))
    if depth != "exhaustive":
        return out
    for baud in SWEEP_BAUDS:
        for frame in ((7, "E", 1), (7, "O", 1), (7, "E", 2)):
            for ending in ("LF (\\n)", "CRLF (\\r\\n)", "CR (\\r)"):
                add(LinkSettings(baud=baud, word_bits=frame[0], parity=frame[1],
                                 stop_bits=frame[2], flow="XON/XOFF", ending=ending))
    for baud in (9600, 19200, 115200):
        add(LinkSettings(baud=baud, flow="RTS/CTS"))
    return out


def ping_and_poke(port, catalog, depth="quick", preferred=None, emit=None,
                  cancel=None, listen_first=True):
    """Try all of them, and say what is up.

    PING is the passive half: open at each candidate and listen, because a device
    that talks unprompted needs no command and answering one proves nothing about
    the direction that matters. POKE is the active half: send each probe string
    and classify what returns — identified, echo (a loopback plug), readable,
    garbage (something transmits and the framing is wrong), or silence.
    """
    emit = emit or (lambda *a: None)
    probes = [p.get("scpi") for p in catalog.identify.get("quiet_probes", [])
              if p.get("scpi")] or ["*IDN?"]
    matrix = sweep_matrix(catalog, depth, preferred)
    hits = []
    emit("log", ("📡 %s — %d link setting(s) × %d probe(s)\n"
                 % (port, len(matrix), len(probes)), "sys"))
    for index, link in enumerate(matrix, 1):
        if cancel is not None and cancel.is_set():
            emit("log", ("■ stopped after %d of %d\n" % (index - 1, len(matrix)), "warn"))
            break
        emit("progress", (index, len(matrix), link.short))
        echoes = 0
        try:
            ser = open_port(port, link)
        except (serial.SerialException, ValueError, OSError) as exc:
            busy = "busy" in str(exc).lower()
            emit("row", {"settings": link.short, "sent": "", "got": "",
                         "verdict": "busy" if busy else "cannot open",
                         "detail": str(exc) + (
                             "  — still busy after three tries: the terminal is connected, "
                             "or another tool holds it. Disconnect and retry."
                             if busy else "")})
            continue
        try:
            if listen_first:
                quiet_bytes = read_reply(ser, time.time() + 0.35, quiet=0.2)
                if quiet_bytes:
                    verdict, detail = classify_reply(b"", quiet_bytes)
                    hits.append((link, "(passive listen)", quiet_bytes, verdict))
                    emit("row", {"settings": link.short, "sent": "(listening)",
                                 "got": _preview(quiet_bytes), "verdict": verdict,
                                 "detail": detail})
            for probe in probes:
                if cancel is not None and cancel.is_set():
                    break
                try:
                    sent, got = transact(ser, probe, link.ending, read_seconds=1.0)
                except (serial.SerialException, OSError) as exc:
                    emit("row", {"settings": link.short, "sent": probe, "got": "",
                                 "verdict": "write failed", "detail": str(exc)})
                    break
                verdict, detail = classify_reply(sent, got)
                if verdict == "echo":
                    echoes += 1
                if verdict != "silent":
                    hits.append((link, probe, got, verdict))
                    emit("row", {"settings": link.short, "sent": probe,
                                 "got": _preview(got), "verdict": verdict, "detail": detail})
                    if verdict == "identified":
                        emit("log", ("✔ %s answered *IDN? at %s\n   %s\n"
                                     % (port, link.short,
                                        got.decode("utf-8", "replace").strip()), "ok"))
                        return hits
                else:
                    emit("row", {"settings": link.short, "sent": probe, "got": "",
                                 "verdict": "silent", "detail": ""})
        finally:
            try:
                ser.close()
            except (serial.SerialException, OSError):
                pass
        if echoes >= len(probes):
            # Every probe at this setting came back verbatim. A loopback plug does
            # that at every baud there is, so the remaining rows would each say the
            # same thing more slowly.
            emit("log", ("■ every probe echoed at %s — that is a loopback, and it will "
                         "echo at every other setting too. Stopping.\n" % link.short,
                         "warn"))
            break
    return hits


def _preview(data, limit=56):
    text = data.decode("utf-8", "replace").strip()
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    return text[:limit] + ("…" if len(text) > limit else "")


@dataclass
class DeviceTestResult:
    port: str
    preset: object = None
    link: object = None
    idn: dict = None
    catalog_entry: dict = None
    catalog_key: str = ""
    steps: list = field(default_factory=list)
    passed: bool = False
    summary: str = ""


def identify_on_port(port, catalog, depth="quick", preferred=None, emit=None, cancel=None):
    """(link, idn) for the first candidate that answers *IDN?, or (None, None)."""
    emit = emit or (lambda *a: None)
    for link, probe, got, verdict in ping_and_poke(
            port, catalog, depth=depth, preferred=preferred, emit=emit, cancel=cancel):
        if verdict == "identified":
            return link, parse_idn(got)
    return None, None


def run_device_test(port, catalog, preset=None, depth="quick", emit=None, cancel=None):
    """Identify what is on a port, then run that model's own sequence against it.

    The restore steps run in a `finally`. A test that leaves a 34401A in REMote
    because it failed at step three has locked the front panel of an instrument
    someone is standing in front of.
    """
    emit = emit or (lambda *a: None)
    result = DeviceTestResult(port=port, preset=preset)
    emit("log", ("\n🔬 %s — identifying\n" % port, "sys"))
    link, idn = identify_on_port(port, catalog, depth=depth, preferred=preset,
                                 emit=emit, cancel=cancel)
    result.link, result.idn = link, idn
    if idn is None:
        result.summary = "no *IDN? answer at any setting tried"
        emit("log", ("… %s — %s\n" % (port, result.summary), "warn"))
        return result

    entry, key = catalog.known_for_model(idn["model"])
    result.catalog_entry, result.catalog_key = entry, key
    if entry:
        emit("log", ("✔ %s is a KNOWN device: %s %s — %s (%s)\n"
                     % (port, entry.get("manufacturer", ""), key,
                        entry.get("notes", ""), entry.get("type", "")), "ok"))
    else:
        emit("log", ("△ %s answered as %r, which knownDevices.json does not list. "
                     "The link works; the catalogue is short an entry.\n"
                     % (port, idn["model"]), "warn"))

    matched = catalog.preset_for_model(idn["model"])
    if matched and matched is not preset:
        emit("log", ("   using the preset for the model that answered: %s\n"
                     % matched.id, "sys"))
        preset = matched
    if preset is None:
        # Identified, and no preset names it. Running only the identification and
        # calling that a pass would report "tested" for a device nothing tested —
        # so it gets the default sequence, which is identity and the error queue
        # and nothing model-specific. A measurement command guessed at a stranger
        # is how a test sequence reconfigures someone's power supply.
        preset = Preset(model=idn["model"], vendor=idn["manufacturer"].upper(),
                        klass=(entry or {}).get("type", "Instrument"), link=link,
                        sequence=catalog.defaults.get("sequence", []),
                        restore=catalog.defaults.get("restore", []),
                        known=entry or {}, confidence="unlisted",
                        komand_path=DeviceCatalog._komand_path(entry or {}))
        emit("log", ("   no preset for %s — running the default sequence "
                     "(identity and error queue only)\n" % idn["model"], "sys"))
    result.preset = preset

    if preset.identify_pattern and not re.search(preset.identify_pattern, idn["raw"], re.I):
        emit("log", ("△ the answer does not match %s's expected identity pattern — this "
                     "is a different instrument on this port.\n" % preset.model, "warn"))

    try:
        ser = open_port(port, link)
    except (serial.SerialException, OSError) as exc:
        result.summary = "could not reopen at the matched settings — %s" % exc
        return result

    ok = True
    try:
        for step in preset.sequence:
            if cancel is not None and cancel.is_set():
                emit("log", ("■ cancelled — restoring\n", "warn"))
                ok = False
                break
            ok = _run_step(ser, catalog, preset, step, link, emit, result) and ok
    finally:
        for step in preset.restore:
            _run_step(ser, catalog, preset, dict(step, expect=None), link, emit,
                      result, restoring=True)
        try:
            ser.close()
        except (serial.SerialException, OSError):
            pass

    result.passed = ok
    result.summary = ("passed %d/%d step(s) at %s"
                      % (sum(1 for s in result.steps if s["ok"] and not s["restoring"]),
                         sum(1 for s in result.steps if not s["restoring"]), link.short))
    emit("log", ("%s %s — %s\n" % ("✔" if ok else "✖", port, result.summary),
                 "ok" if ok else "err"))
    return result


def _run_step(ser, catalog, preset, step, link, emit, result, restoring=False):
    scpi, source, error = catalog.resolve(preset, step)
    label = step.get("komand") or step.get("scpi") or "?"
    if error:
        emit("row", {"settings": link.short, "sent": label, "got": "",
                     "verdict": "unresolved", "detail": error})
        result.steps.append({"step": label, "ok": bool(step.get("optional")),
                             "detail": error, "restoring": restoring})
        return bool(step.get("optional"))

    read_seconds = float(step.get("timeout", 2.0))
    expects = "?" in scpi or step.get("expect")
    try:
        sent, got = transact(ser, scpi, link.ending,
                             read_seconds=read_seconds if expects else 0.35)
    except (serial.SerialException, OSError) as exc:
        emit("row", {"settings": link.short, "sent": scpi, "got": "",
                     "verdict": "write failed", "detail": str(exc)})
        result.steps.append({"step": scpi, "ok": False, "detail": str(exc),
                             "restoring": restoring})
        return False

    pattern = step.get("expect")
    text = got.decode("utf-8", "replace").strip()
    if pattern:
        ok = bool(re.search(pattern, text, re.I))
        detail = ("matched" if ok else "expected /%s/, got %r" % (pattern, text[:60]))
    elif expects:
        ok = bool(text)
        detail = "answered" if ok else "no answer"
    else:
        ok = True
        detail = "sent (no answer expected)"
    if step.get("optional") and not ok:
        ok, detail = True, detail + " — optional, not a failure"

    emit("row", {"settings": link.short, "sent": scpi,
                 "got": _preview(got) or ("—" if not expects else ""),
                 "verdict": ("restored" if restoring else ("pass" if ok else "FAIL")),
                 "detail": "%s · %s%s" % (source, detail,
                                          "  ⟵ " + step["why"] if step.get("why") else "")})
    result.steps.append({"step": scpi, "ok": ok, "detail": detail, "restoring": restoring,
                         "reply": text})
    return ok


# ── The application ───────────────────────────────────────────────────────────

class SerialExplorer(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("🔌 APK.audio · RS232 Explorer")
        self.geometry("1440x900")
        self.minsize(1100, 700)
        self.configure(bg=COLOR_BACKGROUND_APP)

        self.registry = PortRegistry()
        self.catalog = DeviceCatalog()
        self.records = []                 # PortRecord, scan order
        self.by_device = {}
        self.scan_queue = queue.Queue()
        self.rx_queue = queue.Queue()
        self.serial = None                # live serial.Serial while connected
        self.reader = None
        self.reader_stop = threading.Event()
        # ONE reader on an open port, always. Two threads calling read() on the
        # same tty is not a race that loses bytes politely: the kernel wakes both,
        # one of them gets zero bytes, and pyserial raises "device reports
        # readiness to read but returned no data (device disconnected or multiple
        # access on port?)" — an error message that names disconnection first and
        # sends you looking at the cable. The reply is not corrupted, it is SPLIT.
        # So a tool that needs to talk takes the port away from the reader for the
        # length of one transaction, rather than reading alongside it.
        self.reader_paused = threading.Event()
        self.port_lock = threading.RLock()
        self.tx_history, self.tx_cursor = [], 0
        self.last_scan_at = None
        self.findings_window = None
        self.busy = False

        # The hot-plug watcher and the two clocks. `_suspend_line_memory` is held
        # while the app itself moves the line comboboxes, so restoring a port's
        # kept settings does not read back as the operator changing them.
        self._watched = set()             # tty nodes the watcher last saw
        self._present_since = {}          # identity → when this session first saw it
        self._suspend_line_memory = False
        self._restored_identity = None
        self._connected_at = None
        self._connected_record = None

        self._build_style()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if not PYSERIAL:
            self._set_status("pyserial is not installed — `pip install pyserial`", COLOR_BAD)
            self.scan_btn.config(state="disabled")
        else:
            self.after(200, self.start_scan)
        self.after(60, self._drain_queues)
        self.after(2000, self._watch_tick)
        self.after(1000, self._tick_connected)

    # -- chrome ---------------------------------------------------------------

    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=COLOR_BACKGROUND_APP, foreground=COLOR_TEXT_MAIN,
                        fieldbackground=COLOR_BACKGROUND_INPUT, bordercolor=COLOR_BORDER)
        style.configure("TFrame", background=COLOR_BACKGROUND_APP)
        style.configure("Surface.TFrame", background=COLOR_BACKGROUND_SURFACE)
        style.configure("TLabel", background=COLOR_BACKGROUND_APP, foreground=COLOR_TEXT_MAIN)
        style.configure("Muted.TLabel", foreground=COLOR_TEXT_MUTED)
        style.configure("TLabelframe", background=COLOR_BACKGROUND_APP,
                        bordercolor=COLOR_BORDER, foreground=COLOR_PRIMARY)
        style.configure("TLabelframe.Label", background=COLOR_BACKGROUND_APP,
                        foreground=COLOR_PRIMARY, font=("Segoe UI", 9, "bold"))
        style.configure("TButton", background=COLOR_BACKGROUND_INPUT,
                        foreground=COLOR_TEXT_MAIN, borderwidth=1, padding=(8, 4))
        style.map("TButton",
                  background=[("active", COLOR_BORDER), ("disabled", COLOR_BACKGROUND_SURFACE)],
                  foreground=[("disabled", COLOR_TEXT_MUTED)])
        style.configure("Accent.TButton", background=COLOR_PRIMARY, foreground="#101010",
                        font=("Segoe UI", 9, "bold"))
        style.map("Accent.TButton", background=[("active", COLOR_PRIMARY_HOVER)])
        style.configure("Treeview", background=COLOR_BACKGROUND_SURFACE,
                        fieldbackground=COLOR_BACKGROUND_SURFACE, foreground=COLOR_TEXT_MAIN,
                        rowheight=24, borderwidth=0)
        style.configure("Treeview.Heading", background=COLOR_BACKGROUND_INPUT,
                        foreground=COLOR_PRIMARY, font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", COLOR_PRIMARY)],
                  foreground=[("selected", "#101010")])
        style.configure("TCheckbutton", background=COLOR_BACKGROUND_APP, foreground=COLOR_TEXT_MAIN)
        style.map("TCheckbutton", background=[("active", COLOR_BACKGROUND_APP)])
        # A ttk Combobox has THREE surfaces and configuring one of them is what
        # produced white-on-light-grey: `fieldbackground` paints the entry only
        # while it is editable, a readonly one draws its text through
        # select{background,foreground}, and the drop-down list is not a ttk
        # widget at all — it is a Tk Listbox reachable only through the option
        # database. All three are set here, and the state map covers readonly and
        # disabled explicitly, because clam's defaults for those two states are a
        # light theme's.
        style.configure("TCombobox", fieldbackground=COLOR_BACKGROUND_INPUT,
                        background=COLOR_BACKGROUND_INPUT, foreground=COLOR_TEXT_MAIN,
                        arrowcolor=COLOR_PRIMARY, bordercolor=COLOR_BORDER,
                        lightcolor=COLOR_BACKGROUND_INPUT, darkcolor=COLOR_BACKGROUND_INPUT,
                        insertcolor=COLOR_TEXT_MAIN, padding=(6, 3))
        style.map("TCombobox",
                  fieldbackground=[("readonly", COLOR_BACKGROUND_INPUT),
                                   ("disabled", COLOR_BACKGROUND_SURFACE)],
                  background=[("readonly", COLOR_BACKGROUND_INPUT),
                              ("active", COLOR_BORDER)],
                  foreground=[("readonly", COLOR_TEXT_MAIN),
                              ("disabled", COLOR_TEXT_MUTED)],
                  selectbackground=[("readonly", COLOR_BACKGROUND_INPUT),
                                    ("focus", COLOR_BACKGROUND_INPUT)],
                  selectforeground=[("readonly", COLOR_TEXT_MAIN),
                                    ("focus", COLOR_TEXT_MAIN)],
                  arrowcolor=[("disabled", COLOR_TEXT_MUTED)])
        for option, value in (("*TCombobox*Listbox.background", COLOR_BACKGROUND_SURFACE),
                              ("*TCombobox*Listbox.foreground", COLOR_TEXT_MAIN),
                              ("*TCombobox*Listbox.selectBackground", COLOR_PRIMARY),
                              ("*TCombobox*Listbox.selectForeground", "#101010"),
                              ("*TCombobox*Listbox.borderWidth", 0),
                              ("*TCombobox*Listbox.font", "TkDefaultFont")):
            self.option_add(option, value)
        style.configure("TEntry", fieldbackground=COLOR_BACKGROUND_INPUT,
                        foreground=COLOR_TEXT_MAIN, insertcolor=COLOR_TEXT_MAIN,
                        bordercolor=COLOR_BORDER, lightcolor=COLOR_BACKGROUND_INPUT,
                        darkcolor=COLOR_BACKGROUND_INPUT, padding=(6, 3))
        style.map("TEntry",
                  fieldbackground=[("disabled", COLOR_BACKGROUND_SURFACE)],
                  foreground=[("disabled", COLOR_TEXT_MUTED)],
                  selectbackground=[("!focus", COLOR_BORDER)])
        style.configure("TScrollbar", background=COLOR_BACKGROUND_INPUT,
                        troughcolor=COLOR_BACKGROUND_APP, bordercolor=COLOR_BORDER,
                        arrowcolor=COLOR_TEXT_MUTED)
        style.map("TScrollbar", background=[("active", COLOR_BORDER)])
        style.configure("TPanedwindow", background=COLOR_BACKGROUND_APP)
        style.configure("TNotebook", background=COLOR_BACKGROUND_APP, borderwidth=0)
        style.configure("TNotebook.Tab", background=COLOR_BACKGROUND_INPUT,
                        foreground=COLOR_TEXT_MUTED, padding=(12, 5))
        style.map("TNotebook.Tab", background=[("selected", COLOR_BACKGROUND_SURFACE)],
                  foreground=[("selected", COLOR_PRIMARY)])

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))

        self.scan_btn = ttk.Button(bar, text=" 🔍  SCAN PORTS ", style="Accent.TButton",
                                   command=self.start_scan)
        self.scan_btn.pack(side="left")
        ttk.Button(bar, text=" ♻️ Refresh Port ", command=self.refresh_selected).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=" 📋 Findings ", command=self.open_findings).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=" 🎨 Decorate ", command=self.decorate_selected).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=" 🏷 Rename Globally ", command=self.rename_selected).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=" 🗄 Publish to DB ", command=self.open_publish).pack(side="left", padx=(8, 0))

        self.probe_open = tk.BooleanVar(
            value=CONFIG.getboolean("rs232", "open_probe", fallback=True))
        ttk.Checkbutton(bar, text="probe by opening (asserts DTR)", variable=self.probe_open)\
            .pack(side="left", padx=(18, 0))
        self.show_phantoms = tk.BooleanVar(
            value=CONFIG.getboolean("rs232", "show_phantoms", fallback=False))
        ttk.Checkbutton(bar, text="show phantom ttyS", variable=self.show_phantoms,
                        command=self._repopulate).pack(side="left", padx=(10, 0))

        self.status = ttk.Label(bar, text="Ready.", style="Muted.TLabel")
        self.status.pack(side="left", padx=18)
        self.count_label = ttk.Label(bar, text="", style="Muted.TLabel")
        self.count_label.pack(side="right")

        outer = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        outer.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        # ── left: the ports ──
        left = ttk.Frame(outer)
        outer.add(left, weight=3)
        left.grid_rowconfigure(0, weight=3)
        left.grid_rowconfigure(1, weight=2)
        left.grid_columnconfigure(0, weight=1)

        tree_box = ttk.LabelFrame(left, text=" 🔌 DISCOVERED PORTS ")
        tree_box.grid(row=0, column=0, sticky="nsew")
        tree_box.grid_rowconfigure(0, weight=1)
        tree_box.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(tree_box, columns=("device", "kind", "detail", "status"),
                                 show="tree headings", selectmode="browse")
        self.tree.heading("#0", text=" Port ", anchor="w")
        self.tree.heading("device", text=" Node ", anchor="w")
        self.tree.heading("kind", text=" Kind ", anchor="w")
        self.tree.heading("detail", text=" Detail ", anchor="w")
        self.tree.heading("status", text=" Status ", anchor="w")
        self.tree.column("#0", width=250, stretch=False)
        self.tree.column("device", width=130, stretch=False)
        self.tree.column("kind", width=90, stretch=False)
        self.tree.column("detail", width=300)
        self.tree.column("status", width=170, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        vsb = ttk.Scrollbar(tree_box, orient="vertical", command=self.tree.yview)
        vsb.grid(row=0, column=1, sticky="ns", pady=6, padx=(0, 6))
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda e: self.decorate_selected())
        for name, color in DECOR_COLORS.items():
            self.tree.tag_configure("c_" + name, foreground=color)
        self.tree.tag_configure("phantom", foreground="#555555")

        detail_box = ttk.LabelFrame(left, text=" 📝 PORT DETAIL ")
        detail_box.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        detail_box.grid_rowconfigure(0, weight=1)
        detail_box.grid_columnconfigure(0, weight=1)
        self.detail = self._text_widget(detail_box, wrap="word")
        self.detail.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        dvsb = ttk.Scrollbar(detail_box, orient="vertical", command=self.detail.yview)
        dvsb.grid(row=0, column=1, sticky="ns", pady=6, padx=(0, 6))
        self.detail.configure(yscrollcommand=dvsb.set, state="disabled")

        # ── right: terminal + tools ──
        right = ttk.Frame(outer)
        outer.add(right, weight=4)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        self._build_connect_bar(right)
        self._build_terminal(right)
        self._build_tools(right)

    def _text_widget(self, parent, **kw):
        options = dict(bg=COLOR_BACKGROUND_SURFACE, fg=COLOR_TEXT_MAIN, font=MONO_SMALL,
                    bd=0, insertbackground=COLOR_TEXT_MAIN, highlightthickness=1,
                    highlightbackground=COLOR_BORDER, selectbackground=COLOR_PRIMARY,
                    selectforeground="#101010", wrap="none")
        options.update(kw)
        return tk.Text(parent, **options)

    def _build_connect_bar(self, parent):
        box = ttk.LabelFrame(parent, text=" 🔗 CONNECTION ")
        box.grid(row=0, column=0, sticky="ew")
        row = ttk.Frame(box)
        row.pack(fill="x", padx=8, pady=8)

        # Two variables on purpose: `port_var` carries the DEVICE PATH, which is
        # what every open, probe and subprocess needs, and `port_display_var`
        # carries what the operator called it. Putting the label into the one the
        # rest of the code reads would mean resolving a display string back to a
        # path at every call site, and one missed resolution is an open() on a
        # string with an emoji in it.
        self.port_var = tk.StringVar(value="")
        self.port_display_var = tk.StringVar(value="")
        self._port_by_display = {}
        ttk.Label(row, text="Port").pack(side="left")
        self.port_combo = ttk.Combobox(row, textvariable=self.port_display_var, width=34,
                                       state="readonly")
        self.port_combo.pack(side="left", padx=(4, 12))
        self.port_combo.bind("<<ComboboxSelected>>", self._on_port_picked)

        # CONNECT and TRY AGAIN are packed BEFORE the line comboboxes, not after.
        # `pack` hands out space in call order, so a right-packed button declared
        # last is the first thing a narrow window clips — which is how the one
        # control that opens the port walked off the edge at 1280 wide.
        self.connect_btn = ttk.Button(row, text=" ▶ CONNECT ", style="Accent.TButton",
                                      command=self.toggle_connection)
        self.connect_btn.pack(side="right")
        self.retry_btn = ttk.Button(row, text=" ⟳ Try again ", command=self.reconnect)
        self.retry_btn.pack(side="right", padx=(0, 6))

        # Every one of these has to REPORT a change rather than sit quietly in its
        # var: the line is kept per port beside the alias (see `_remember_line`).
        line_fields = [
            ("Baud", "baud_var", "baud", "9600", 8, "normal", [str(b) for b in BAUDS]),
            ("Data", "bits_var", "data_bits", "8", 3, "readonly", ["5", "6", "7", "8"]),
            ("Parity", "parity_var", "parity", "N", 3, "readonly", ["N", "E", "O", "M", "S"]),
            ("Stop", "stop_var", "stop_bits", "1", 4, "readonly", ["1", "1.5", "2"]),
            ("Flow", "flow_var", "flow_control", "none", 8, "readonly",
             ["none", "RTS/CTS", "XON/XOFF", "DSR/DTR"]),
        ]
        for label, attribute, key, fallback, width, state, values in line_fields:
            var = tk.StringVar(value=CONFIG.get("rs232", key, fallback=fallback))
            setattr(self, attribute, var)
            ttk.Label(row, text=label).pack(side="left")
            combo = ttk.Combobox(row, textvariable=var, width=width, state=state,
                                 values=values)
            combo.pack(side="left", padx=(4, 12))
            combo.bind("<<ComboboxSelected>>", self._remember_line)
            combo.bind("<FocusOut>", self._remember_line)

        preset_row = ttk.Frame(box)
        preset_row.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(preset_row, text="Preset").pack(side="left")
        self.preset_var = tk.StringVar(value=CUSTOM_PRESET)
        self.preset_combo = ttk.Combobox(
            preset_row, textvariable=self.preset_var, state="readonly", width=42,
            values=[CUSTOM_PRESET] + [p.id for p in self.catalog.presets])
        self.preset_combo.pack(side="left", padx=(4, 8))
        self.preset_combo.bind("<<ComboboxSelected>>", self._apply_preset)
        self.preset_note = ttk.Label(preset_row, text="", style="Muted.TLabel")
        self.preset_note.pack(side="left")
        if self.catalog.errors:
            self.preset_note.config(text="catalogue: %s" % self.catalog.errors[0],
                                    foreground=COLOR_BAD)

        lines = ttk.Frame(box)
        lines.pack(fill="x", padx=8, pady=(0, 8))
        self.dtr_var = tk.BooleanVar(value=True)
        self.rts_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(lines, text="DTR", variable=self.dtr_var,
                        command=lambda: self._set_line("dtr")).pack(side="left")
        ttk.Checkbutton(lines, text="RTS", variable=self.rts_var,
                        command=lambda: self._set_line("rts")).pack(side="left", padx=(6, 16))
        self.line_labels = {}
        for name in ("CTS", "DSR", "CD", "RI"):
            line_label = ttk.Label(lines, text="%s ○" % name, style="Muted.TLabel", font=MONO_SMALL)
            line_label.pack(side="left", padx=6)
            self.line_labels[name] = line_label
        self.conn_status = ttk.Label(lines, text="disconnected", style="Muted.TLabel")
        self.conn_status.pack(side="right")

    def _build_terminal(self, parent):
        box = ttk.LabelFrame(parent, text=" 🖥 TERMINAL ")
        box.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)

        self.term = self._text_widget(box, font=MONO, wrap="char")
        self.term.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        tvsb = ttk.Scrollbar(box, orient="vertical", command=self.term.yview)
        tvsb.grid(row=0, column=1, sticky="ns", pady=6, padx=(0, 6))
        self.term.configure(yscrollcommand=tvsb.set, state="disabled")
        self.term.tag_configure("rx", foreground=COLOR_RX)
        self.term.tag_configure("tx", foreground=COLOR_TX)
        self.term.tag_configure("sys", foreground=COLOR_TEXT_MUTED)
        self.term.tag_configure("err", foreground=COLOR_BAD)
        self.term.tag_configure("ok", foreground=COLOR_OK)

        options = ttk.Frame(box)
        options.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8)
        self.hex_rx = tk.BooleanVar(value=False)
        self.timestamps = tk.BooleanVar(value=False)
        self.echo_tx = tk.BooleanVar(value=True)
        self.autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="hex RX", variable=self.hex_rx).pack(side="left")
        ttk.Checkbutton(options, text="timestamps", variable=self.timestamps).pack(side="left", padx=8)
        ttk.Checkbutton(options, text="echo TX", variable=self.echo_tx).pack(side="left")
        ttk.Checkbutton(options, text="autoscroll", variable=self.autoscroll).pack(side="left", padx=8)
        ttk.Button(options, text=" Clear ", command=self.clear_terminal).pack(side="right")
        ttk.Button(options, text=" Save log ", command=self.save_log).pack(side="right", padx=6)

        send = ttk.Frame(box)
        send.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        self.hex_tx = tk.BooleanVar(value=False)
        self.tx_entry = ttk.Entry(send, font=MONO)
        self.tx_entry.pack(side="left", fill="x", expand=True)
        self.tx_entry.bind("<Return>", lambda e: self.send_line())
        self.tx_entry.bind("<Up>", self._history_up)
        self.tx_entry.bind("<Down>", self._history_down)
        # A line_ending the ini spells differently than LINE_ENDINGS keys it would
        # be a KeyError on the first SEND, an hour after the typo.
        configured_ending = CONFIG.get("rs232", "line_ending", fallback="CRLF (\\r\\n)")
        if configured_ending not in LINE_ENDINGS:
            configured_ending = "CRLF (\\r\\n)"
        self.ending_var = tk.StringVar(value=configured_ending)
        ending_combo = ttk.Combobox(send, textvariable=self.ending_var, width=12,
                                    state="readonly", values=list(LINE_ENDINGS))
        ending_combo.pack(side="left", padx=6)
        ending_combo.bind("<<ComboboxSelected>>", self._remember_line)
        ttk.Checkbutton(send, text="hex TX", variable=self.hex_tx).pack(side="left")
        ttk.Button(send, text=" SEND ", style="Accent.TButton",
                   command=self.send_line).pack(side="left", padx=6)

    def _build_tools(self, parent):
        box = ttk.LabelFrame(parent, text=" 🧰 SIDE TOOLS — the deeper questions ")
        box.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        grid = ttk.Frame(box)
        grid.pack(fill="x", padx=8, pady=8)
        tools = [
            ("🆔 *IDN? probe", self.tool_idn,
             "SCPI identify at the current settings — the fastest way to name a lab box."),
            ("🎚 Baud sweep", self.tool_baud_sweep,
             "Try nine baud rates, score what comes back as printable text."),
            ("🔁 Loopback test", self.tool_loopback,
             "Needs pins 2-3 jumpered. Proves the cable and the UART, not the far end."),
            ("📶 Watch lines", self.tool_watch_lines,
             "Poll CTS/DSR/CD/RI for five seconds — is anything actually plugged in?"),
            ("🧨 Send break", self.tool_break,
             "250 ms break condition."),
            ("🧾 Hex dump 5 s", self.tool_hexdump,
             "Capture everything arriving for five seconds and print it as hex."),
            ("🔍 Who holds it", self.tool_who_holds,
             "fuser/lsof the port when it comes back busy."),
            ("📖 Read settings", self.tool_read_settings,
             "stty -F on the node: what the kernel thinks the line is set to."),
            ("🗄 DB history", self.open_history,
             "Every port this host has ever published — including the ones now unplugged."),
            ("📡 Ping & Poke", self.tool_ping_poke,
             "Listen at every link setting, then send every probe at each — and say what "
             "came back: an identity, an echo from a loopback plug, readable text, framing "
             "garbage at the wrong baud, or silence."),
            ("🎛 Komands", self.open_komands,
             "Every verb in this model's komand as a button — 163 of them for the 34401A — "
             "grouped by section, filterable, with the twenty of each a bench actually presses "
             "on the first tab."),
            ("🔬 Known devices", self.tool_known_devices,
             "Identify what is on every port against the 181-model catalogue, then run that "
             "model's own komand sequence against it. Hands the front panel back afterwards."),
        ]
        for i, (label, fn, tip) in enumerate(tools):
            btn = ttk.Button(grid, text=label, command=fn, width=18)
            btn.grid(row=i // 4, column=i % 4, padx=3, pady=3, sticky="ew")
            self._tooltip(btn, tip)
        for c in range(4):
            grid.grid_columnconfigure(c, weight=1)

    def _tooltip(self, widget, text):
        tip = {"win": None}

        def enter(_):
            if tip["win"]:
                return
            x = widget.winfo_rootx() + 10
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            win = tk.Toplevel(widget)
            win.wm_overrideredirect(True)
            win.wm_geometry("+%d+%d" % (x, y))
            tk.Label(win, text=text, bg=COLOR_BACKGROUND_INPUT, fg=COLOR_TEXT_MAIN,
                     font=("Segoe UI", 8), padx=8, pady=4, justify="left",
                     highlightthickness=1, highlightbackground=COLOR_BORDER).pack()
            tip["win"] = win

        def leave(_):
            if tip["win"]:
                tip["win"].destroy()
                tip["win"] = None

        widget.bind("<Enter>", enter)
        widget.bind("<Leave>", leave)

    # -- scanning -------------------------------------------------------------

    def start_scan(self):
        if self.busy:
            return
        self.busy = True
        self.scan_btn.config(state="disabled")
        self._set_status("Scanning…", COLOR_PRIMARY)
        probe = self.probe_open.get()
        threading.Thread(target=self._scan_thread, args=(probe,), daemon=True).start()

    def _scan_thread(self, probe):
        try:
            def progress(i, total, scanned_device):
                self.scan_queue.put(("progress", (i, total, scanned_device)))
            records = scan_ports(open_probe=probe, progress=progress)
            self.scan_queue.put(("done", records))
        except Exception as exc:                        # a scan must never kill the app
            self.scan_queue.put(("error", str(exc)))

    def _drain_queues(self):
        try:
            while True:
                kind, payload = self.scan_queue.get_nowait()
                if kind == "progress":
                    i, total, scanned_device = payload
                    self._set_status("Scanning %d/%d — %s" % (i, total, scanned_device), COLOR_PRIMARY)
                elif kind == "done":
                    self._scan_finished(payload)
                elif kind == "error":
                    self.busy = False
                    self.scan_btn.config(state="normal")
                    self._set_status("Scan failed: %s" % payload, COLOR_BAD)
                elif kind == "log":
                    text, tag = payload
                    self._append(text, tag)
                elif kind == "toolend":
                    self.busy = False
                    self._set_status(payload, COLOR_OK)
        except queue.Empty:
            pass
        try:
            while True:
                data = self.rx_queue.get_nowait()
                self._render_rx(data)
        except queue.Empty:
            pass
        if self.serial is not None and self.serial.is_open:
            self._poll_lines()
        self.after(60, self._drain_queues)

    def _scan_finished(self, records):
        self.busy = False
        self.scan_btn.config(state="normal")
        self.records = records
        self.by_device = {r.device: r for r in records}
        self.last_scan_at = time.strftime("%Y-%m-%d %H:%M:%S")
        real = [r for r in records if r.is_real]
        phantom = len(records) - len(real)
        usable = [r for r in real if r.openable]
        # The watcher's baseline is whatever this sweep just saw, so a cable that
        # goes in one second later reads as an arrival and not as a first sighting.
        self._watched = present_devices()
        now = time.time()
        for record in real:
            self._present_since.setdefault(record.identity, now)
        known = self._greet_known(real)
        self._repopulate()
        counted = ("%d real port(s), %d openable, %d phantom ttyS hidden."
                   % (len(real), len(usable), phantom))
        self._set_status("👋 %s · %s" % (known, counted) if known else counted,
                         COLOR_OK if real else COLOR_WARN)
        self.count_label.config(text="scanned %s" % self.last_scan_at)
        if self.findings_window is not None and tk.Toplevel.winfo_exists(self.findings_window):
            self._fill_findings()

    def _repopulate(self):
        self.tree.delete(*self.tree.get_children())
        shown = []
        for record in self.records:
            if record.kind == "phantom" and not self.show_phantoms.get():
                continue
            shown.append(record)
            entry = self.registry.get(record)
            tags = ["phantom"] if record.kind == "phantom" else ["c_" + entry.get("color", "default")]
            self.tree.insert("", "end", iid=record.device, text=" " + self.registry.label(record),
                             values=(record.device, record.kind, self._detail_line(record),
                                     self._status_line(record)), tags=tags)
        self._sync_port_picker()
        if shown:
            first = self.port_var.get() or shown[0].device
            if self.tree.exists(first):
                self.tree.selection_set(first)
                self.tree.focus(first)

    def _detail_line(self, record):
        bits = []
        if record.usb_id:
            bits.append(record.usb_id)
        if record.manufacturer:
            bits.append(record.manufacturer)
        if record.product and record.product != record.manufacturer:
            bits.append(record.product)
        if record.serial_number:
            bits.append("sn " + record.serial_number)
        if record.uart_type:
            bits.append(record.uart_type.split(" —")[0])
        if record.io_port:
            bits.append("%s irq %s" % (record.io_port, record.irq or "?"))
        if not bits and record.description:
            bits.append(record.description)
        return " · ".join(bits)

    def _status_line(self, record):
        if record.kind == "phantom":
            return "phantom — no UART"
        if record.openable is None:
            return "not probed"
        if record.openable:
            lines = "".join(k for k, v in record.lines.items() if v)
            return "open ok" + (" · %s high" % lines if lines else "")
        low = record.open_error.lower()
        if "permission" in low:
            return "permission denied"
        if "busy" in low or "resource temporarily" in low:
            return "busy"
        return "cannot open"

    # -- selection ------------------------------------------------------------

    def selected(self):
        tree_selection = self.tree.selection()
        return self.by_device.get(tree_selection[0]) if tree_selection else None

    def _on_select(self, _=None):
        record = self.selected()
        if record is None:
            return
        if record.is_real and record.openable is not False:
            self.port_var.set(record.device)
            self.port_display_var.set(self.port_label(record.device))
            self._restore_line(record)
        self._show_detail(record)

    def _show_detail(self, record):
        entry = self.registry.get(record)
        rows = [
            ("Port", self.registry.label(record)),
            ("Node", record.device),
            ("Called", self.port_label(record.device)),
            ("Identity key", record.identity),
            ("Kind", record.kind),
            ("Description", record.description),
            ("Hardware id", record.hwid),
            ("USB VID:PID", record.usb_id),
            ("Manufacturer", record.manufacturer),
            ("Product", record.product),
            ("Serial number", record.serial_number),
            ("USB location", record.location),
            ("Interface", record.interface),
            ("Driver", record.driver),
            ("UART", record.uart_type),
            ("I/O port", record.io_port),
            ("IRQ", record.irq),
            ("by-id", ", ".join(record.by_id)),
            ("by-path", ", ".join(record.by_path)),
            ("Open probe", "not probed" if record.openable is None
                           else ("succeeded" if record.openable else "failed: " + record.open_error)),
            ("Modem lines", ", ".join("%s=%s" % (k, "high" if v else "low")
                                      for k, v in record.lines.items())),
            ("Alias", entry.get("alias", "")),
            ("Emoji", entry.get("emoji", "")),
            ("Colour", entry.get("color", "")),
            ("Global symlink", entry.get("symlink", "")),
            ("Note", entry.get("note", "")),
        ]
        self.detail.config(state="normal")
        self.detail.delete("1.0", "end")
        for key, value in rows:
            if value in ("", None):
                continue
            self.detail.insert("end", "%-16s" % key, "key")
            self.detail.insert("end", "%s\n" % value)
        for note in record.notes:
            self.detail.insert("end", "\n⚠  %s\n" % note, "warn")
        self.detail.tag_configure("key", foreground=COLOR_PRIMARY)
        self.detail.tag_configure("warn", foreground=COLOR_WARN)
        self.detail.config(state="disabled")

    def refresh_selected(self):
        """Re-probe ONE port. A full scan on a bench with 33 nodes is 33 opens."""
        record = self.selected()
        if record is None:
            self._set_status("Select a port to refresh.", COLOR_WARN)
            return
        if self.serial is not None and self.serial.is_open and self.serial.port == record.device:
            self._set_status("%s is connected — disconnect before refreshing it."
                             % self.port_label(record.device), COLOR_WARN)
            return
        fresh = read_one_port(record.device, open_probe=self.probe_open.get())
        position = self.records.index(record)
        self.records[position] = fresh
        self.by_device[fresh.device] = fresh
        self._repopulate()
        if self.tree.exists(fresh.device):
            self.tree.selection_set(fresh.device)
        self._show_detail(fresh)
        self._set_status("Refreshed %s — %s" % (self.port_label(fresh.device),
                                                 self._status_line(fresh)),
                         COLOR_OK if fresh.openable else COLOR_WARN)

    # -- decoration and renaming ---------------------------------------------

    def decorate_selected(self):
        record = self.selected()
        if record is None:
            self._set_status("Select a port to decorate.", COLOR_WARN)
            return
        DecorateDialog(self, record, self.registry, self._after_decorate)

    def _after_decorate(self):
        self._repopulate()
        record = self.selected()
        if record is not None:
            self._show_detail(record)
        self._set_status("Decoration written to %s" % os.path.basename(self.registry.path),
                         COLOR_OK)

    def rename_selected(self):
        record = self.selected()
        if record is None:
            self._set_status("Select a port to rename.", COLOR_WARN)
            return
        RenameDialog(self, record, self.registry, self._after_decorate)

    # -- findings -------------------------------------------------------------

    def open_findings(self):
        if self.findings_window is not None and tk.Toplevel.winfo_exists(self.findings_window):
            self.findings_window.lift()
            self._fill_findings()
            return
        win = tk.Toplevel(self)
        win.title("📋 RS232 Explorer · Findings")
        win.geometry("1000x720")
        win.configure(bg=COLOR_BACKGROUND_APP)
        win.grid_rowconfigure(0, weight=1)
        win.grid_columnconfigure(0, weight=1)
        text = self._text_widget(win, font=MONO_SMALL, wrap="word")
        text.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        vsb = ttk.Scrollbar(win, orient="vertical", command=text.yview)
        vsb.grid(row=0, column=1, sticky="ns", pady=10, padx=(0, 10))
        text.configure(yscrollcommand=vsb.set)
        text.tag_configure("h", foreground=COLOR_PRIMARY, font=("Consolas", 11, "bold"))
        text.tag_configure("k", foreground=COLOR_TEXT_MUTED)
        text.tag_configure("ok", foreground=COLOR_OK)
        text.tag_configure("warn", foreground=COLOR_WARN)
        text.tag_configure("bad", foreground=COLOR_BAD)
        bar = ttk.Frame(win)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 10))
        ttk.Button(bar, text=" 💾 Save report ", command=self._save_findings).pack(side="left")
        ttk.Button(bar, text=" 🔄 Rescan ", command=self.start_scan).pack(side="left", padx=6)
        ttk.Button(bar, text=" Close ", command=win.destroy).pack(side="right")
        self.findings_window, self.findings_text = win, text
        self._fill_findings()

    def _findings_report(self):
        out = []
        out.append("APK.audio · RS232 Explorer — scan findings")
        out.append("host %s · %s · %s" % (platform.node(), platform.platform(),
                                          self.last_scan_at or "not scanned"))
        real = [r for r in self.records if r.is_real]
        phantom = [r for r in self.records if not r.is_real]
        openable = [r for r in real if r.openable]
        blocked = [r for r in real if r.openable is False]
        out.append("")
        out.append("%d node(s) enumerated · %d real · %d openable · %d blocked · %d phantom"
                   % (len(self.records), len(real), len(openable), len(blocked), len(phantom)))
        out.append("")
        for record in real:
            entry = self.registry.get(record)
            out.append("─" * 88)
            out.append("%s   [%s]" % (self.registry.label(record), record.device))
            out.append("    kind          %s" % record.kind)
            for key, value in (("description", record.description), ("hwid", record.hwid),
                               ("usb", record.usb_id), ("manufacturer", record.manufacturer),
                               ("product", record.product), ("serial", record.serial_number),
                               ("location", record.location), ("driver", record.driver),
                               ("uart", record.uart_type), ("io", record.io_port), ("irq", record.irq)):
                if value:
                    out.append("    %-13s %s" % (key, value))
            for link in record.by_id:
                out.append("    by-id         %s" % link)
            for link in record.by_path:
                out.append("    by-path       %s" % link)
            out.append("    open          %s" % ("not probed" if record.openable is None else
                                                 ("ok" if record.openable else record.open_error)))
            if record.lines:
                out.append("    lines         " + "  ".join(
                    "%s=%s" % (k, "HIGH" if v else "low") for k, v in record.lines.items()))
            if entry:
                out.append("    decoration    " + json.dumps(entry, ensure_ascii=False))
            for note in record.notes:
                out.append("    ⚠  %s" % note)
        if phantom:
            out.append("─" * 88)
            out.append("PHANTOM NODES (%d) — the 8250 driver registers ttyS0..S31 whether or not"
                       % len(phantom))
            out.append("silicon exists. These answered TIOCGSERIAL with PORT_UNKNOWN. Nothing can")
            out.append("be plugged into them, and `list_ports` reports them as ports anyway.")
            out.append("    " + ", ".join(r.device for r in phantom))
        if not real:
            out.append("")
            out.append("No real port found. On a laptop with no DB9 that is the correct answer —")
            out.append("plug in a USB-serial adapter (FTDI, CP210x, CH340, PL2303) and rescan.")
        return "\n".join(out)

    def _fill_findings(self):
        text = self.findings_text
        text.config(state="normal")
        text.delete("1.0", "end")
        for line in self._findings_report().split("\n"):
            tag = ""
            if line.startswith(("APK.audio", "PHANTOM")):
                tag = "h"
            elif "⚠" in line:
                tag = "warn"
            elif line.strip().startswith("open          ok"):
                tag = "ok"
            elif "denied" in line or "busy" in line.lower():
                tag = "bad"
            elif line.startswith("    "):
                tag = "k"
            text.insert("end", line + "\n", tag)
        text.config(state="disabled")

    def _save_findings(self):
        path = filedialog.asksaveasfilename(
            parent=self.findings_window, defaultextension=".txt",
            initialfile="rs232-findings-%s.txt" % time.strftime("%Y%m%d-%H%M%S"),
            filetypes=[("Text", "*.txt"), ("All files", "*")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self._findings_report() + "\n")
        self._set_status("Findings written to %s" % path, COLOR_OK)

    # -- connection -----------------------------------------------------------

    def toggle_connection(self):
        if self.serial is not None and self.serial.is_open:
            self.disconnect()
        else:
            self.connect()

    def _serial_kwargs(self):
        bytesizes = {"5": serial.FIVEBITS, "6": serial.SIXBITS,
                     "7": serial.SEVENBITS, "8": serial.EIGHTBITS}
        stopbits = {"1": serial.STOPBITS_ONE, "1.5": serial.STOPBITS_ONE_POINT_FIVE,
                    "2": serial.STOPBITS_TWO}
        flow = self.flow_var.get()
        return dict(
            baudrate=int(self.baud_var.get()),
            bytesize=bytesizes[self.bits_var.get()],
            parity=self.parity_var.get(),
            stopbits=stopbits[self.stop_var.get()],
            rtscts=(flow == "RTS/CTS"),
            xonxoff=(flow == "XON/XOFF"),
            dsrdtr=(flow == "DSR/DTR"),
            timeout=0.05,
            write_timeout=2.0,
        )

    def connect(self):
        port = self.port_var.get()
        if not port:
            self._set_status("No port selected.", COLOR_WARN)
            return
        try:
            with self.port_lock:
                self.serial = serial.Serial(port, **self._serial_kwargs())
        except (serial.SerialException, ValueError, OSError) as exc:
            self.serial = None
            self._append("✖ cannot open %s — %s\n" % (self.port_label(port), exc), "err")
            self._append("   ⟳ Try again reopens it; 📶 Watch lines says whether "
                         "anything is on the other end.\n", "sys")
            self._set_status("Open failed: %s — ⟳ Try again." % exc, COLOR_BAD)
            return
        try:
            self.serial.dtr = self.dtr_var.get()
            self.serial.rts = self.rts_var.get()
        except (OSError, serial.SerialException):
            pass
        self.reader_stop.clear()
        self.reader = threading.Thread(target=self._reader_thread, daemon=True)
        self.reader.start()
        self.connect_btn.config(text=" ⏹ DISCONNECT ")
        self.conn_status.config(
            text="connected · %s @ %s" % (self.port_label(port, with_node=False) or port,
                                          self.baud_var.get()), foreground=COLOR_OK)
        self._append("▶ connected %s  %s baud  %s%s%s  flow %s\n" % (
            self.port_label(port), self.baud_var.get(), self.bits_var.get(),
            self.parity_var.get(), self.stop_var.get(), self.flow_var.get()), "ok")
        # The line that actually opened the port is the one worth keeping — it is
        # the only one proven to be typed correctly, baud included.
        self._connected_at = time.time()
        self._connected_record = self.by_device.get(port)
        self._remember_line()
        self._update_connected_status()
        self._set_status("Connected to %s." % self.port_label(port), COLOR_OK)

    def disconnect(self):
        self.reader_stop.set()
        if self.reader is not None:
            self.reader.join(timeout=1.0)
            self.reader = None
        with self.port_lock:
            if self.serial is not None:
                try:
                    self.serial.close()
                except (OSError, serial.SerialException):
                    pass
                self.serial = None
        time.sleep(0.15)        # the driver's close, before anything reopens it
        self.connect_btn.config(text=" ▶ CONNECT ")
        for name, status_label in self.line_labels.items():
            status_label.config(text="%s ○" % name, foreground=COLOR_TEXT_MUTED)
        elapsed, record = 0.0, self._connected_record
        if self._connected_at is not None:
            elapsed = time.time() - self._connected_at
        self._connected_at, self._connected_record = None, None
        total = (self.registry.add_seconds(record, "connected_seconds", elapsed)
                 if record is not None else 0.0)
        self.conn_status.config(
            text="disconnected after %s" % human_span(elapsed) if elapsed >= 1
                 else "disconnected", foreground=COLOR_TEXT_MUTED)
        self._append("⏹ disconnected after %s%s\n"
                     % (human_span(elapsed),
                        " — %s open on this port all told" % human_span(total)
                        if total > elapsed else ""), "sys")

    def _reader_thread(self):
        while not self.reader_stop.is_set():
            if self.reader_paused.is_set():
                time.sleep(0.02)
                continue
            try:
                with self.port_lock:
                    port_object = self.serial
                    if port_object is None or not port_object.is_open:
                        return
                    data = port_object.read(port_object.in_waiting or 1)
                if data:
                    self.rx_queue.put(data)
            except (serial.SerialException, OSError, TypeError, AttributeError) as exc:
                if self.reader_stop.is_set() or self.reader_paused.is_set():
                    return          # we are being taken off the port, not failing on it
                self.rx_queue.put(("__error__", str(exc)))
                return
            except Exception:
                return

    @contextlib.contextmanager
    def _hold_port(self):
        """Take the open port away from the reader for one transaction.

        Yields the live `serial.Serial`, or None when the port is not open —
        which a tool must check, because `disconnect()` can land between the
        guard that let the tool start and the moment it runs.
        """
        self.reader_paused.set()
        time.sleep(0.09)            # let an in-flight read() reach its timeout
        try:
            with self.port_lock:
                port_object = self.serial
                yield port_object if (port_object is not None
                                      and port_object.is_open) else None
        finally:
            self.reader_paused.clear()

    def _poll_lines(self):
        try:
            states = {"CTS": self.serial.cts, "DSR": self.serial.dsr,
                      "CD": self.serial.cd, "RI": self.serial.ri}
        except (OSError, serial.SerialException, AttributeError):
            return
        for name, high in states.items():
            self.line_labels[name].config(
                text="%s %s" % (name, "●" if high else "○"),
                foreground=COLOR_OK if high else COLOR_TEXT_MUTED)

    def _set_line(self, which):
        if self.serial is None or not self.serial.is_open:
            return
        try:
            if which == "dtr":
                self.serial.dtr = self.dtr_var.get()
                self._append("· DTR %s\n" % ("high" if self.dtr_var.get() else "low"), "sys")
            else:
                self.serial.rts = self.rts_var.get()
                self._append("· RTS %s\n" % ("high" if self.rts_var.get() else "low"), "sys")
        except (OSError, serial.SerialException) as exc:
            self._append("✖ %s\n" % exc, "err")

    # -- terminal -------------------------------------------------------------

    def _stamp(self):
        return time.strftime("[%H:%M:%S] ") if self.timestamps.get() else ""

    def _append(self, text, tag=""):
        self.term.config(state="normal")
        self.term.insert("end", text, tag)
        self.term.config(state="disabled")
        if self.autoscroll.get():
            self.term.see("end")

    def _render_rx(self, data):
        if isinstance(data, tuple):
            self._append("✖ reader stopped — %s\n" % data[1], "err")
            self.disconnect()
            return
        if self.hex_rx.get():
            text = self._stamp() + " ".join("%02X" % b for b in data) + "\n"
        else:
            text = self._stamp() + data.decode("utf-8", errors="replace")
        self._append(text, "rx")

    def _parse_tx(self, raw):
        if self.hex_tx.get():
            cleaned = re.sub(r"[\s,]|0x", " ", raw).split()
            try:
                return bytes(int(tok, 16) for tok in cleaned)
            except ValueError:
                raise ValueError("hex TX expects bytes like `01 A5 FF`")
        return raw.encode("utf-8", errors="replace") + LINE_ENDINGS[self.ending_var.get()]

    def send_line(self):
        raw = self.tx_entry.get()
        if self.serial is None or not self.serial.is_open:
            self._set_status("Not connected.", COLOR_WARN)
            return
        try:
            payload = self._parse_tx(raw)
        except ValueError as exc:
            self._append("✖ %s\n" % exc, "err")
            return
        try:
            self.serial.write(payload)
            self.serial.flush()
        except (serial.SerialException, OSError) as exc:
            self._append("✖ write failed — %s\n" % exc, "err")
            return
        if self.echo_tx.get():
            shown = (" ".join("%02X" % b for b in payload) if self.hex_tx.get() else raw)
            self._append("%s» %s\n" % (self._stamp(), shown), "tx")
        if raw and (not self.tx_history or self.tx_history[-1] != raw):
            self.tx_history.append(raw)
        self.tx_cursor = len(self.tx_history)
        self.tx_entry.delete(0, "end")

    def _history_up(self, _):
        if not self.tx_history:
            return
        self.tx_cursor = max(0, self.tx_cursor - 1)
        self.tx_entry.delete(0, "end")
        self.tx_entry.insert(0, self.tx_history[self.tx_cursor])

    def _history_down(self, _):
        if not self.tx_history:
            return
        self.tx_cursor = min(len(self.tx_history), self.tx_cursor + 1)
        self.tx_entry.delete(0, "end")
        if self.tx_cursor < len(self.tx_history):
            self.tx_entry.insert(0, self.tx_history[self.tx_cursor])

    def clear_terminal(self):
        self.term.config(state="normal")
        self.term.delete("1.0", "end")
        self.term.config(state="disabled")

    def save_log(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".log",
            initialfile="rs232-%s.log" % time.strftime("%Y%m%d-%H%M%S"),
            filetypes=[("Log", "*.log"), ("Text", "*.txt"), ("All files", "*")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.term.get("1.0", "end"))
        self._set_status("Terminal log written to %s" % path, COLOR_OK)

    # -- side tools -----------------------------------------------------------

    def _tool_guard(self, need_connection=True, need_disconnected=False):
        if not PYSERIAL:
            self._set_status("pyserial is not installed.", COLOR_BAD)
            return None
        if self.busy:
            self._set_status("Busy — wait for the running tool.", COLOR_WARN)
            return None
        connected = self.serial is not None and self.serial.is_open
        if need_connection and not connected:
            self._set_status("Connect first — this tool talks on the open port.", COLOR_WARN)
            return None
        if need_disconnected and connected:
            self._set_status("Disconnect first — this tool opens the port itself.", COLOR_WARN)
            return None
        port = self.port_var.get()
        if not port:
            self._set_status("No port selected.", COLOR_WARN)
            return None
        return port

    def _run_tool(self, fn, done_message):
        self.busy = True

        def wrapper():
            try:
                fn()
            except Exception as exc:
                self.scan_queue.put(("log", ("✖ tool failed — %s\n" % exc, "err")))
            finally:
                self.scan_queue.put(("toolend", done_message))

        threading.Thread(target=wrapper, daemon=True).start()

    def _log(self, text, tag="sys"):
        self.scan_queue.put(("log", (text, tag)))

    def tool_idn(self):
        """SCPI *IDN? — the one question every bench instrument answers."""
        if self._tool_guard(need_connection=True) is None:
            return

        def run():
            self._log("\n🆔 *IDN? …\n")
            with self._hold_port() as port_object:
                if port_object is None:
                    self._log("✖ the port closed before the probe ran.\n", "err")
                    return
                try:
                    _, buffer = transact(port_object, "*IDN?", self.ending_var.get(),
                                         read_seconds=2.0)
                except (serial.SerialException, OSError) as exc:
                    self._log("✖ %s\n" % exc, "err")
                    return
            if not buffer:
                self._log("… no answer in 2 s. Not SCPI, wrong baud, or wrong line ending.\n",
                          "warn")
                return
            self._log("✔ %s\n" % buffer.decode("utf-8", "replace").strip(), "ok")
            identity = parse_idn(buffer)
            if identity:
                entry, key = self.catalog.known_for_model(identity["model"])
                if entry:
                    self._log("   catalogue: %s %s · %s · %s\n"
                              % (entry.get("manufacturer", ""), key, entry.get("type", ""),
                                 entry.get("notes", "")), "ok")
            elif printable_ratio(buffer) < 0.85:
                self._log("   %s\n" % " ".join("%02X" % b for b in buffer[:32]), "sys")
                self._log("   That is an answer, not silence — so the far end is alive and the "
                          "framing is wrong. Run 📡 Ping & Poke to find the setting it reads "
                          "cleanly at.\n", "warn")

        self._run_tool(run, "*IDN? probe finished.")

    def tool_baud_sweep(self):
        """Nine bauds, scored on printable ratio. The port must be free."""
        port = self._tool_guard(need_connection=False, need_disconnected=True)
        if port is None:
            return

        def run():
            self._log("\n🎚 baud sweep on %s — listening 0.6 s per rate\n" % port)
            results = []
            for baud in SWEEP_BAUDS:
                try:
                    with open_port(port, LinkSettings(baud=baud)) as ser:
                        ser.reset_input_buffer()
                        time.sleep(0.6)
                        data = ser.read(ser.in_waiting or 1)
                except (serial.SerialException, OSError) as exc:
                    hint = ("  — the terminal is still connected, or a tool holds it"
                            if "busy" in str(exc).lower() else "")
                    self._log("  %7d  ✖ %s%s\n" % (baud, exc, hint), "err")
                    continue
                time.sleep(0.15)        # let the close settle before the next open
                if not data:
                    self._log("  %7d  silent\n" % baud, "sys")
                    continue
                printable = sum(1 for b in data if 32 <= b < 127 or b in (9, 10, 13))
                score = printable / len(data)
                results.append((score, baud, data))
                tag = "ok" if score > 0.9 else ("warn" if score > 0.5 else "sys")
                sample = data[:48].decode("utf-8", "replace").replace("\n", "\\n").replace("\r", "\\r")
                self._log("  %7d  %3d bytes  %3d%% printable  %s\n"
                          % (baud, len(data), score * 100, sample), tag)
            if results:
                results.sort(reverse=True)
                score, baud, _ = results[0]
                if score > 0.85:
                    self._log("✔ best guess %d baud (%d%% printable)\n" % (baud, score * 100), "ok")
                else:
                    self._log("… data at every rate but nothing reads as text — it may be binary.\n",
                              "warn")
            else:
                self._log("… nothing arrived at any rate. The far end is not transmitting "
                          "unprompted; try *IDN? at a fixed rate instead.\n", "warn")

        self._run_tool(run, "Baud sweep finished.")

    def tool_loopback(self):
        """TX→RX jumper test. Proves the UART and the cable, never the far end."""
        if self._tool_guard(need_connection=True) is None:
            return

        def run():
            pattern = bytes(range(0x20, 0x7F))
            self._log("\n🔁 loopback — writing 95 bytes, expecting them straight back\n")
            buffer = b""
            with self._hold_port() as port_object:
                if port_object is None:
                    self._log("✖ the port closed before the test ran.\n", "err")
                    return
                try:
                    port_object.reset_input_buffer()
                    port_object.write(pattern)
                    deadline = time.time() + 1.5
                    while time.time() < deadline and len(buffer) < len(pattern):
                        buffer += port_object.read(port_object.in_waiting or 1)
                        time.sleep(0.02)
                except (serial.SerialException, OSError) as exc:
                    self._log("✖ %s\n" % exc, "err")
                    return
            if buffer == pattern:
                self._log("✔ perfect loopback — pins 2 and 3 are jumpered and the UART works.\n", "ok")
            elif not buffer:
                self._log("… nothing came back. Either no jumper, or the far end is a real device "
                          "(which is the normal case — this test wants a loopback plug).\n", "warn")
            else:
                self._log("△ %d/%d bytes back, and they differ. Framing or baud is wrong, or the "
                          "far end is echoing rather than looping.\n" % (len(buffer), len(pattern)), "warn")
                self._log("   got: %s\n" % buffer[:64].decode("utf-8", "replace"), "sys")

        self._run_tool(run, "Loopback test finished.")

    def tool_watch_lines(self):
        if self._tool_guard(need_connection=True) is None:
            return

        def run():
            self._log("\n📶 watching CTS/DSR/CD/RI for 5 s — move the cable and watch\n")
            last = None
            deadline = time.time() + 5.0
            while time.time() < deadline:
                port_object = self.serial
                if port_object is None or not port_object.is_open:
                    return
                try:
                    with self.port_lock:
                        now = (port_object.cts, port_object.dsr,
                               port_object.cd, port_object.ri)
                except (serial.SerialException, OSError, AttributeError):
                    return
                if now != last:
                    self._log("  %s  CTS=%s DSR=%s CD=%s RI=%s\n" % (
                        time.strftime("%H:%M:%S"),
                        *["HIGH" if v else "low " for v in now]), "sys")
                    last = now
                time.sleep(0.1)
            if last and not any(last):
                self._log("… every line stayed low for 5 s. On a real cable with a powered device "
                          "at the far end at least DSR or CTS is usually asserted.\n", "warn")

        self._run_tool(run, "Line watch finished.")

    def tool_break(self):
        if self._tool_guard(need_connection=True) is None:
            return

        def run():
            self._log("\n🧨 sending 250 ms break\n")
            with self._hold_port() as port_object:
                if port_object is None:
                    self._log("✖ the port closed before the break was sent.\n", "err")
                    return
                try:
                    port_object.send_break(0.25)
                    self._log("✔ break sent\n", "ok")
                except (serial.SerialException, OSError, NotImplementedError) as exc:
                    self._log("✖ %s\n" % exc, "err")

        self._run_tool(run, "Break sent.")

    def tool_hexdump(self):
        if self._tool_guard(need_connection=True) is None:
            return

        def run():
            self._log("\n🧾 hex dump — capturing 5 s\n")
            deadline, buffer = time.time() + 5.0, b""
            with self._hold_port() as port_object:
                if port_object is None:
                    self._log("✖ the port closed before the capture ran.\n", "err")
                    return
                while time.time() < deadline:
                    try:
                        buffer += port_object.read(port_object.in_waiting or 1)
                    except (serial.SerialException, OSError):
                        break
                    time.sleep(0.02)
            if not buffer:
                self._log("… 0 bytes in 5 s.\n", "warn")
                return
            for offset in range(0, len(buffer), 16):
                chunk = buffer[offset:offset + 16]
                hexes = " ".join("%02X" % b for b in chunk)
                ascii_ = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
                self._log("  %08X  %-47s  |%s|\n" % (offset, hexes, ascii_), "sys")
            self._log("✔ %d byte(s)\n" % len(buffer), "ok")

        self._run_tool(run, "Hex dump finished.")

    def tool_who_holds(self):
        """`busy` is only useful once it names the process."""
        record = self.selected()
        device = record.device if record else self.port_var.get()
        if not device:
            self._set_status("No port selected.", COLOR_WARN)
            return

        def run():
            self._log("\n🔍 who holds %s\n" % self.port_label(device))
            found = False
            for command_line in (["fuser", "-v", device], ["lsof", device]):
                if shutil.which(command_line[0]) is None:
                    continue
                found = True
                try:
                    out = subprocess.run(command_line, capture_output=True, text=True, timeout=6)
                    # lsof warns about every docker overlay and netns it cannot
                    # stat — twenty lines of noise around the one line that answers
                    # the question.
                    body = "\n".join(
                        line for line in (out.stdout + out.stderr).splitlines()
                        if line.strip() and not line.startswith("lsof: WARNING")
                        and "Output information may be incomplete" not in line).strip()
                    self._log("  $ %s\n%s\n" % (" ".join(command_line), body or "  (no holder)"), "sys")
                except (subprocess.SubprocessError, OSError) as exc:
                    self._log("  %s failed — %s\n" % (command_line[0], exc), "err")
            if not found:
                self._log("  neither fuser nor lsof is installed.\n", "warn")

        self._run_tool(run, "Holder check finished.")

    def tool_read_settings(self):
        device = self.port_var.get() or (self.selected().device if self.selected() else "")
        if not device:
            self._set_status("No port selected.", COLOR_WARN)
            return
        if shutil.which("stty") is None:
            self._set_status("stty is not installed.", COLOR_WARN)
            return

        def run():
            self._log("\n📖 stty -F %s -a   (%s)\n" % (device, self.port_label(device)))
            try:
                out = subprocess.run(["stty", "-F", device, "-a"],
                                     capture_output=True, text=True, timeout=6)
                self._log((out.stdout + out.stderr).rstrip() + "\n", "sys")
            except (subprocess.SubprocessError, OSError) as exc:
                self._log("✖ %s\n" % exc, "err")

        self._run_tool(run, "Line settings read.")

    # -- presets and device tests ---------------------------------------------

    def _apply_preset(self, _=None, quiet=False):
        """Selecting a preset sets the whole line, and says what the cable must be.

        `quiet` is for the restore path: putting a named port's kept preset back
        should not reprint its whole catalogue entry every time the operator clicks
        another row in the tree.
        """
        preset = self.catalog.preset_by_id(self.preset_var.get())
        if preset is None:
            self.preset_note.config(text="", foreground=COLOR_TEXT_MUTED)
            return
        link = preset.link
        self.baud_var.set(str(link.baud))
        self.bits_var.set(str(link.word_bits))
        self.parity_var.set(link.parity)
        self.stop_var.set("%g" % float(link.stop_bits))
        self.flow_var.set(link.flow)
        if link.ending in LINE_ENDINGS:
            self.ending_var.set(link.ending)
        known = preset.known
        self.preset_note.config(
            text="%s · %s%s" % (link.short, known.get("notes", preset.klass),
                                "" if preset.confidence == "datasheet"
                                else "  (family default — verify with Ping & Poke)"),
            foreground=COLOR_OK if preset.confidence == "datasheet" else COLOR_WARN)
        if not quiet:
            self._append("\n🎛 preset %s\n" % preset.id, "sys")
            self._append("   link      %s\n" % link.short, "sys")
            if known:
                self._append("   catalogue %s %s — %s\n"
                             % (known.get("manufacturer", ""), preset.model,
                                known.get("notes", "")), "sys")
            if preset.komand_path:
                self._append("   commands  %s\n"
                             % os.path.relpath(preset.komand_path, HERE), "sys")
            for note in preset.notes:
                self._append("   · %s\n" % note, "sys")
        self._remember_line()

    def port_label(self, device, with_node=True):
        """What to call this port on screen.

        Once an operator has typed an alias, the alias leads — everywhere, not
        only in the tree they typed it into. The node stays beside it because the
        alias is what you are looking for and `/dev/ttyUSB0` is what you have to
        type into `stty`, `fuser` and everything else outside this window.
        """
        record = self.by_device.get(device)
        if record is None:
            return device
        alias = self.registry.alias(record)
        if not alias:
            return device
        emoji = self.registry.get(record).get("emoji", "")
        name = ("%s %s" % (emoji, alias)).strip()
        return "%s — %s" % (name, os.path.basename(device)) if with_node else name

    def _sync_port_picker(self):
        """Rebuild the picker's display names, keeping the chosen device."""
        openable = [record.device for record in self.records
                    if record.is_real and record.openable is not False]
        self._port_by_display = {self.port_label(device): device for device in openable}
        self.port_combo.config(values=list(self._port_by_display))
        if self.port_var.get() not in openable:
            self.port_var.set(openable[0] if openable else "")
        self.port_display_var.set(self.port_label(self.port_var.get())
                                  if self.port_var.get() else "")

    def _on_port_picked(self, _=None):
        self.port_var.set(self._port_by_display.get(self.port_display_var.get(), ""))
        self._restore_line(self.by_device.get(self.port_var.get()))

    # -- recognition: what this bench already knows ---------------------------

    def _greet_known(self, real):
        """Say the part a sweep otherwise leaves the operator to work out again.

        Recognition is free — every alias, preset and line is filed under
        `PortRecord.identity`, so a port named here before answers to the same key
        however it enumerated this time. Two things are worth saying out loud: what
        the name is PINNED to, because a name pinned to a socket will one day greet
        the wrong adapter, and that a known device came back on a DIFFERENT node,
        because that is the entire reason the key is not the node.

        Returns a short phrase for the status bar, or "".
        """
        known = [record for record in real if self.registry.knows(record)]
        self._greeted = {record.identity for record in known}
        missing = self._named_but_absent(real)
        if not known and not missing:
            return ""
        if known:
            msg = "👋 YO… I know that thing." if len(known) == 1 else "👋 YO… I know %d of these." % len(known)
            self._append("\n%s\n" % msg, "ok")
        for record in known:
            entry = self.registry.get(record)
            _key, unique, how = record.identity_basis
            self._append("   %s   %s\n" % (self.registry.label(record), record.device), "ok")
            self._append("      kept by  %s\n" % how, "sys" if unique else "err")
            was = entry.get("device_last_seen", "")
            if was and was != record.device:
                self._append("      moved    it was %s last time — the name followed the "
                             "adapter, not the node.\n" % was, "sys")
            kept = self.registry.line(record)
            if kept:
                preset = kept.get("preset", CUSTOM_PRESET)
                self._append("      line     %s%s\n"
                             % (line_summary(kept) or "—",
                                "" if preset == CUSTOM_PRESET else "  ·  preset " + preset),
                             "sys")
            talked = self.registry.tally(record, "connected_seconds")
            if talked >= 1:
                self._append("      talked   %s open on this port all told\n"
                             % human_span(talked), "sys")
            self.registry.set(record)          # device_last_seen, as of now
        if missing:
            self._append("   %d named port(s) not plugged in: %s\n"
                         % (len(missing), ", ".join(missing)), "sys")
        names = [self.registry.alias(r) or os.path.basename(r.device) for r in known]
        if not names:
            return ""
        return "I know " + ", ".join(names[:3]) + (", …" if len(names) > 3 else "")

    def _named_but_absent(self, real):
        """Aliases in config.ini with nothing on the bench answering to them."""
        here = {record.identity for record in real}
        return [entry["alias"] for identity, entry in sorted(self.registry.data.items())
                if identity not in here and entry.get("alias")]

    # -- the line rides with the name -----------------------------------------

    def _restore_line(self, record, announce=True):
        """Put back the preset and the line this port was last talked to on.

        The alias is the cheap half of what an operator learns about a port; the
        baud they found by sweeping for it is the expensive half. Both live in the
        same `[port:<identity>]` section, so both follow the adapter.

        Never while the port is open — the widgets would then describe a line the
        driver is not using, which is worse than describing nothing.
        """
        if record is None or (self.serial is not None and self.serial.is_open):
            return False
        kept = self.registry.line(record)
        if not kept:
            self._restored_identity = record.identity
            return False
        first_time = self._restored_identity != record.identity
        self._restored_identity = record.identity
        self._suspend_line_memory = True
        try:
            preset_id = kept.get("preset", "")
            if preset_id and self.catalog.preset_by_id(preset_id) is not None:
                self.preset_var.set(preset_id)
                self._apply_preset(quiet=not first_time)
            elif preset_id == CUSTOM_PRESET:
                self.preset_var.set(CUSTOM_PRESET)
            # The kept values land AFTER the preset: an operator who moved off the
            # preset's line did so on purpose, and that is what was written down.
            for key, var in (("baud", self.baud_var), ("data_bits", self.bits_var),
                             ("parity", self.parity_var), ("stop_bits", self.stop_var),
                             ("flow_control", self.flow_var)):
                if kept.get(key):
                    var.set(kept[key])
            if kept.get("line_ending") in LINE_ENDINGS:
                self.ending_var.set(kept["line_ending"])
        finally:
            self._suspend_line_memory = False
        greeted = getattr(self, "_greeted", set())
        if announce and first_time and record.identity not in greeted:
            self._append("👋 %s — %s, as it was last set here.\n"
                         % (self.registry.label(record), line_summary(kept) or "kept line"),
                         "ok")
        greeted.discard(record.identity)       # the sweep's greeting is spent
        return True

    def _remember_line(self, _=None):
        """Write the line back onto the selected port, if that port has a name."""
        if self._suspend_line_memory:
            return
        record = self.by_device.get(self.port_var.get())
        if record is None:
            return
        changed = self.registry.remember_line(
            record, preset=self.preset_var.get(), baud=self.baud_var.get(),
            data_bits=self.bits_var.get(), parity=self.parity_var.get(),
            stop_bits=self.stop_var.get(), flow_control=self.flow_var.get(),
            line_ending=self.ending_var.get())
        if changed and self.selected() is record:
            self._show_detail(record)

    # -- the watcher: a cable going in, without being asked to scan -----------

    def _watch_tick(self):
        """Notice a port arriving or leaving, twice a second's worth of effort.

        `present_devices()` NEVER opens anything, so this cannot reset an Arduino
        or bump a meter out of remote the way the sweep's open-probe can. An
        arrival gets ONE targeted probe, under the same open-probe checkbox as the
        sweep, and is then matched against the registry — which is where "YO, I
        know that thing" comes from for a device that was not there at startup.
        """
        if not self.busy:
            try:
                present = present_devices()
            except OSError:
                present = self._watched
            if present != self._watched:
                arrived = sorted(present - self._watched)
                departed = sorted(self._watched - present)
                self._watched = present
                for device in departed:
                    self._on_port_departed(device)
                for device in arrived:
                    self._on_port_arrived(device)
        self.after(2000, self._watch_tick)

    def _on_port_arrived(self, device):
        record = read_one_port(device, open_probe=self.probe_open.get())
        if device in self.by_device:
            self.records[self.records.index(self.by_device[device])] = record
        else:
            self.records.append(record)
        self.by_device[device] = record
        self._present_since[record.identity] = time.time()
        self._repopulate()
        if self.registry.knows(record):
            _key, unique, how = record.identity_basis
            self._append("\n🔌 %s just plugged in on %s — YO… I know that thing.\n"
                         % (self.registry.label(record), device), "ok")
            self._append("   kept by  %s\n" % how, "sys" if unique else "err")
            was = self.registry.get(record).get("device_last_seen", "")
            if was and was != device:
                self._append("   it was %s last time; the name followed the adapter.\n"
                             % was, "sys")
            self.registry.set(record)
            self._set_status("👋 %s is back, on %s."
                             % (self.registry.label(record), device), COLOR_OK)
        else:
            detail = self._detail_line(record)
            self._append("\n🔌 new port %s%s — nobody has named this one yet.\n"
                         % (device, "  ·  " + detail if detail else ""), "sys")
            self._set_status("New port %s appeared — Decorate it to keep its name."
                             % device, COLOR_PRIMARY)
        # Selecting it would steal the operator's place in the tree mid-transaction,
        # so an arrival only takes the selection when nothing is open.
        if (self.serial is None or not self.serial.is_open) and self.tree.exists(device):
            self.tree.selection_set(device)
            self.tree.focus(device)

    def _on_port_departed(self, device):
        record = self.by_device.get(device)
        name = self.registry.label(record) if record is not None else device
        if record is not None:
            self._bank_presence(record)
            self.records = [r for r in self.records if r.device != device]
            self.by_device.pop(device, None)
            self._repopulate()
        self._append("\n🔌 %s unplugged from %s.\n" % (name, device), "sys")
        self._set_status("%s unplugged." % name, COLOR_WARN)
        if self.serial is not None and self.serial.is_open and self.serial.port == device:
            self._append("   it was the open port — closing it before the reader trips.\n",
                         "err")
            self.disconnect()

    def _bank_presence(self, record):
        """Fold this session's plugged-in time into the port's running total."""
        since = self._present_since.pop(record.identity, None)
        if since is not None:
            self.registry.add_seconds(record, "present_seconds", time.time() - since)

    # -- CONNECTED FOR --------------------------------------------------------

    def _update_connected_status(self):
        if self._connected_at is not None:
            elapsed = time.time() - self._connected_at
            banked = (self.registry.tally(self._connected_record, "connected_seconds")
                      if self._connected_record is not None else 0.0)
            self.conn_status.config(
                text="CONNECTED FOR %s%s" % (
                    human_span(elapsed),
                    "   ·   %s all told" % human_span(banked + elapsed) if banked >= 1 else ""),
                foreground=COLOR_OK)

    def _tick_connected(self):
        """The clock the bench actually wants: how long this port has been open.

        A serial session has no event that tells you how long it has been up, and
        "since 13:46" is arithmetic nobody should be doing while watching a meter.
        The second figure is every second this IDENTITY has ever been open here,
        kept in its `[port:*]` section and therefore surviving the reboot.
        """
        self._update_connected_status()
        self.after(1000, self._tick_connected)

    def reconnect(self):
        """Close and open the same port again — the first thing anyone tries."""
        port = self.port_var.get()
        if not port:
            self._set_status("No port selected.", COLOR_WARN)
            return
        if self.serial is not None and self.serial.is_open:
            self.disconnect()
        self._append("⟳ trying %s again\n" % self.port_label(port), "sys")
        self.connect()

    def open_komands(self):
        preset = self.catalog.preset_by_id(self.preset_var.get())
        if preset is None:
            self._set_status("Pick a preset first — the buttons are built from its komand.",
                             COLOR_WARN)
            return
        if self.catalog.komand(preset) is None:
            self._set_status("%s has no komand in the catalogue — nothing to build buttons from."
                             % preset.model, COLOR_WARN)
            return
        KomandWindow(self, preset)

    def _probe_targets(self):
        """The selected port if one is chosen, else every real port."""
        selected_record = self.selected()
        if selected_record is not None and selected_record.is_real:
            return [selected_record.device]
        return [r.device for r in self.records if r.is_real]

    def tool_ping_poke(self):
        if not PYSERIAL:
            self._set_status("pyserial is not installed.", COLOR_BAD)
            return
        targets = self._probe_targets()
        if not targets:
            self._set_status("Scan first — no real port to poke.", COLOR_WARN)
            return
        if self.serial is not None and self.serial.is_open:
            self._set_status("Disconnect first — the sweep opens the port itself.", COLOR_WARN)
            return
        ProbeWindow(self, "poke", targets)

    def tool_known_devices(self):
        if not PYSERIAL:
            self._set_status("pyserial is not installed.", COLOR_BAD)
            return
        targets = self._probe_targets()
        if not targets:
            self._set_status("Scan first — no real port to test.", COLOR_WARN)
            return
        if self.serial is not None and self.serial.is_open:
            self._set_status("Disconnect first — the test opens the port itself.", COLOR_WARN)
            return
        ProbeWindow(self, "known", targets)

    # -- publishing -----------------------------------------------------------

    def open_publish(self):
        if not self.records:
            self._set_status("Scan first — there is nothing to publish.", COLOR_WARN)
            return
        PublishDialog(self, self.records, self.registry, self._findings_report(),
                      self._set_status)

    def open_history(self):
        store = PortStore()
        if not store.exists:
            self._set_status("No exchange database yet at %s — publish once to create it."
                             % DATABASE_PATH, COLOR_WARN)
            return
        try:
            ports, scans = store.history()
        except (sqlite3.Error, OSError) as exc:
            self._set_status("Database read failed: %s" % exc, COLOR_BAD)
            return
        HistoryWindow(self, store, ports, scans, set(self.by_device))

    # -- misc -----------------------------------------------------------------

    def _set_status(self, text, color=COLOR_TEXT_MUTED):
        self.status.config(text=text, foreground=color)

    def _on_close(self):
        try:
            self.disconnect()
        except Exception:
            pass
        self.destroy()


# ── Dialogs ───────────────────────────────────────────────────────────────────

def _make_modal(dialog):
    """Grab input for a dialog, and survive not being able to.

    `grab_set` throws "window not viewable" when the window manager has not
    mapped the Toplevel yet — which happens on a slow compositor and whenever the
    parent is withdrawn. Modality is a nicety here; opening at all is not.
    """
    try:
        dialog.update_idletasks()
        dialog.wait_visibility()
        dialog.grab_set()
    except tk.TclError:
        pass


class DecorateDialog(tk.Toplevel):
    """Emoji, colour, alias and a note — a bench where every port is named."""

    def __init__(self, parent, record, registry, on_saved):
        super().__init__(parent)
        self.parent = parent
        self.record, self.registry, self.on_saved = record, registry, on_saved
        entry = registry.get(record)
        self.title("🎨 Decorate %s" % record.device)
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.transient(parent)
        self.resizable(False, False)

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=14, pady=14)

        ttk.Label(frame, text=record.device, font=("Segoe UI", 11, "bold"),
                  foreground=COLOR_PRIMARY).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(frame, text="identity  %s" % record.identity, style="Muted.TLabel",
                  font=MONO_SMALL).grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 12))

        ttk.Label(frame, text="Alias").grid(row=2, column=0, sticky="w")
        self.alias = ttk.Entry(frame, width=42)
        self.alias.insert(0, entry.get("alias", ""))
        self.alias.grid(row=2, column=1, columnspan=3, sticky="ew", pady=3)

        ttk.Label(frame, text="Preset").grid(row=3, column=0, sticky="w", pady=(6, 0))
        initial_preset = entry.get("preset", getattr(parent, "preset_var", tk.StringVar()).get() or CUSTOM_PRESET)
        preset_values = [CUSTOM_PRESET] + [p.id for p in parent.catalog.presets]
        self.preset_var = tk.StringVar(value=initial_preset)
        self.preset_combo = ttk.Combobox(frame, textvariable=self.preset_var, state="readonly",
                                         width=42, values=preset_values)
        self.preset_combo.grid(row=3, column=1, columnspan=3, sticky="ew", pady=(6, 0))

        ttk.Label(frame, text="Emoji").grid(row=4, column=0, sticky="nw", pady=(8, 0))
        emoji_box = ttk.Frame(frame)
        emoji_box.grid(row=4, column=1, columnspan=3, sticky="w", pady=(8, 0))
        self.emoji_var = tk.StringVar(value=entry.get("emoji", ""))
        for emoji_index, glyph in enumerate(DECOR_EMOJI):
            tk.Radiobutton(emoji_box, text=glyph, value=glyph, variable=self.emoji_var,
                           indicatoron=False, width=3, font=("Segoe UI", 12),
                           bg=COLOR_BACKGROUND_INPUT, fg=COLOR_TEXT_MAIN,
                           selectcolor=COLOR_PRIMARY, bd=1, relief="flat",
                           activebackground=COLOR_PRIMARY_HOVER
                           ).grid(row=emoji_index // 10, column=emoji_index % 10, padx=1, pady=1)

        ttk.Label(frame, text="Colour").grid(row=5, column=0, sticky="w", pady=(10, 0))
        self.color_var = tk.StringVar(value=entry.get("color", "default"))
        color_box = ttk.Frame(frame)
        color_box.grid(row=5, column=1, columnspan=3, sticky="w", pady=(10, 0))
        for i, (name, hexv) in enumerate(DECOR_COLORS.items()):
            tk.Radiobutton(color_box, text=name, value=name, variable=self.color_var,
                           indicatoron=False, bg=COLOR_BACKGROUND_INPUT, fg=hexv,
                           selectcolor=COLOR_BORDER, bd=1, relief="flat", width=8,
                           font=("Segoe UI", 8, "bold")).grid(row=0, column=i, padx=1)

        ttk.Label(frame, text="Note").grid(row=6, column=0, sticky="nw", pady=(10, 0))
        self.note = tk.Text(frame, height=4, width=42, bg=COLOR_BACKGROUND_INPUT,
                            fg=COLOR_TEXT_MAIN, insertbackground=COLOR_TEXT_MAIN,
                            bd=0, highlightthickness=1, highlightbackground=COLOR_BORDER,
                            font=MONO_SMALL, wrap="word")
        self.note.insert("1.0", entry.get("note", ""))
        self.note.grid(row=6, column=1, columnspan=3, sticky="ew", pady=(10, 0))

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(16, 0))
        ttk.Button(buttons, text=" Save ", style="Accent.TButton",
                   command=self._save).pack(side="right")
        ttk.Button(buttons, text=" Cancel ", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(buttons, text=" Clear decoration ", command=self._forget).pack(side="left")

        self.alias.focus_set()
        self.bind("<Escape>", lambda e: self.destroy())
        _make_modal(self)

    def _save(self):
        preset_id = self.preset_var.get()
        fields = {
            "alias": self.alias.get().strip(),
            "preset": preset_id,
            "emoji": self.emoji_var.get(),
            "color": self.color_var.get(),
            "note": self.note.get("1.0", "end").strip(),
        }
        if preset_id and preset_id != CUSTOM_PRESET:
            preset = self.parent.catalog.preset_by_id(preset_id)
            if preset:
                link = preset.link
                fields.update({
                    "baud": str(link.baud),
                    "data_bits": str(link.word_bits),
                    "parity": link.parity,
                    "stop_bits": "%g" % float(link.stop_bits),
                    "flow_control": link.flow,
                    "line_ending": link.ending,
                })
        self.registry.set(self.record, **fields)
        self.on_saved()
        self.destroy()

    def _forget(self):
        self.registry.forget(self.record)
        self.on_saved()
        self.destroy()


class RenameDialog(tk.Toplevel):
    """A global rename is a udev SYMLINK rule. This writes it; you install it."""

    def __init__(self, parent, record, registry, on_saved):
        super().__init__(parent)
        self.record, self.registry, self.on_saved = record, registry, on_saved
        self.title("🏷 Rename %s globally" % record.device)
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.transient(parent)
        self.geometry("820x560")

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=14, pady=14)
        frame.grid_columnconfigure(1, weight=1)
        frame.grid_rowconfigure(4, weight=1)

        ttk.Label(frame, text="Global name for %s" % record.device,
                  font=("Segoe UI", 11, "bold"), foreground=COLOR_PRIMARY)\
            .grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, style="Muted.TLabel", wraplength=780, justify="left",
                  text="A rename that survives a reboot is a udev SYMLINK rule: udev keeps the "
                       "kernel node and adds /dev/<name> beside it. The rule is written here; "
                       "installing it into /etc/udev/rules.d is your keystroke, under your sudo.")\
            .grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 12))

        ttk.Label(frame, text="/dev/").grid(row=2, column=0, sticky="e")
        entry = registry.get(record)
        self.name = ttk.Entry(frame, font=MONO)
        self.name.insert(0, entry.get("symlink", "") or self._suggest())
        self.name.grid(row=2, column=1, sticky="ew", padx=4)
        ttk.Button(frame, text=" Build rule ", style="Accent.TButton",
                   command=self._build).grid(row=2, column=2, padx=(6, 0))

        self.why = ttk.Label(frame, style="Muted.TLabel", wraplength=780, justify="left", text="")
        self.why.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 4))

        self.text = tk.Text(frame, bg=COLOR_BACKGROUND_SURFACE, fg=COLOR_TEXT_MAIN, bd=0,
                            font=MONO_SMALL, highlightthickness=1,
                            highlightbackground=COLOR_BORDER, wrap="word",
                            insertbackground=COLOR_TEXT_MAIN)
        self.text.grid(row=4, column=0, columnspan=3, sticky="nsew")
        self.text.tag_configure("h", foreground=COLOR_PRIMARY)
        self.text.tag_configure("warn", foreground=COLOR_WARN)

        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text=" 💾 Write rule file ", command=self._write_rule).pack(side="left")
        ttk.Button(buttons, text=" 📋 Copy install commands ",
                   command=self._copy).pack(side="left", padx=6)
        ttk.Button(buttons, text=" Save alias only ", command=self._save_alias).pack(side="left")
        ttk.Button(buttons, text=" Close ", command=self.destroy).pack(side="right")

        self.bind("<Escape>", lambda e: self.destroy())
        self._build()
        _make_modal(self)

    def _suggest(self):
        base = (self.registry.get(self.record).get("alias", "")
                or self.record.product or self.record.manufacturer
                or os.path.basename(self.record.device))
        return "apk/" + re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_").lower()

    def _build(self):
        rule, why = udev_rule_for(self.record, self.name.get().strip())
        self.text.delete("1.0", "end")
        if rule is None:
            self.text.insert("end", why, "warn")
            return
        self.why.config(text=why)
        self.text.insert("end", "# %s\n" % UDEV_RULE_PATH, "h")
        self.text.insert("end", rule + "\n")
        self.text.insert("end", "\n# Install it:\n", "h")
        self.text.insert("end", self._commands())
        if not self.record.serial_number and self.record.usb_id:
            self.text.insert("end",
                             "\n⚠  No serial number on this adapter. Two of the same model would "
                             "both claim the name, and which one wins is a race.\n", "warn")

    def _commands(self):
        return ("sudo cp '%s' /etc/udev/rules.d/99-apk-rs232.rules\n"
                "sudo udevadm control --reload-rules && sudo udevadm trigger\n"
                "ls -l /dev/%s\n" % (UDEV_RULE_PATH, self.name.get().strip()))

    def _write_rule(self):
        rule, _ = udev_rule_for(self.record, self.name.get().strip())
        if rule is None:
            return
        existing = ""
        if os.path.exists(UDEV_RULE_PATH):
            with open(UDEV_RULE_PATH, "r", encoding="utf-8") as fh:
                existing = fh.read()
            if rule in existing:
                messagebox.showinfo("Already there", "That rule is already in the file.",
                                    parent=self)
                return
        with open(UDEV_RULE_PATH, "a" if existing else "w", encoding="utf-8") as fh:
            if not existing:
                fh.write("# APK.audio RS232 Explorer — udev symlinks for bench serial ports.\n"
                         "# Install:  sudo cp this /etc/udev/rules.d/ && sudo udevadm control "
                         "--reload-rules && sudo udevadm trigger\n\n")
            fh.write(rule)
        self._save_alias()
        messagebox.showinfo("Rule written",
                            "Appended to %s.\n\nRun the two commands shown to make the rename "
                            "take effect." % UDEV_RULE_PATH, parent=self)

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append(self._commands())
        self.why.config(text="Install commands copied to the clipboard.")

    def _save_alias(self):
        name = self.name.get().strip()
        self.registry.set(self.record, symlink=name,
                          alias=self.registry.get(self.record).get("alias") or os.path.basename(name))
        self.on_saved()


# A verb that cannot be taken back. `CALibration:SECure:CODE` on a meter someone
# else calibrated is not an undo-able keystroke, and a wall of 163 buttons is
# exactly where a mis-click lives.
# The lookbehind is not decoration. `CAL` unanchored matches the `Cal` inside
# `SYSTem:LOCal`, so the safest verb on the meter — the one that hands the front
# panel back — asked for confirmation before every send. A confirmation that
# fires on a harmless verb is worse than none: it is what teaches an operator to
# click through the one that matters.
DANGEROUS_SCPI = re.compile(
    r"(?<![A-Za-z])(CAL(ibration)?|SEC(ure)?)(?![A-Za-z])|\*RST(?![A-Za-z])"
    r"|STAT(us)?:PRES(et)?", re.I)

def needs_confirmation(scpi):
    """True for a verb that changes state you cannot get back.

    A QUERY never does, whatever it asks about: `CALibration:COUNt?` reads the
    calibration counter and changes nothing, so confirming it spends the
    operator's attention on the wrong keystroke.
    """
    return "?" not in scpi and bool(DANGEROUS_SCPI.search(scpi))


SECTION_TABS = [
    ("common", "★ Common", "The twenty of each a bench actually presses"),
    ("nab", "📥 NAB — query", "Asks a question and reads the answer back"),
    ("do", "▶ DO — action", "Sends and expects nothing back"),
    ("set", "✎ SET — write", "Takes an argument"),
    ("rig", "⚙ RIG — configure", "Sets up a measurement, takes arguments"),
]


class KomandWindow(tk.Toplevel):
    """Every verb in a model's komand, as a button.

    The buttons are BUILT FROM THE CATALOGUE, not from a list in this file. The
    34401A's komand carries 163 verbs — 75 queries, 36 actions, 47 parameterised
    writes and 5 rig-ups — and a hand-kept subset here would be a second command
    table drifting against the first one. So the panel reads the komand, groups
    it by section, and the only curation is `common.rx` / `common.tx` in
    presets.json naming which twenty of each open first.
    """

    def __init__(self, parent, preset):
        super().__init__(parent)
        self.app, self.preset = parent, preset
        self.catalog = parent.catalog
        self.book = self.catalog.komand(preset) or {}
        self.buttons = []               # (section, name, widget, haystack)

        self.title("🎛 Komands · %s" % preset.id)
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.geometry("1180x760")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=3)
        self.grid_rowconfigure(3, weight=1)

        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        counts = " · ".join("%s %d" % (section, len(self.book.get(section, {})))
                            for section, _, _ in SECTION_TABS if section != "common")
        ttk.Label(head, text="%s — %s" % (preset.model, counts),
                  font=("Segoe UI", 12, "bold"), foreground=COLOR_PRIMARY).pack(anchor="w")
        source = (os.path.relpath(preset.komand_path, HERE) if preset.komand_path
                  else os.path.basename(preset.snapshot_path) or "no command set")
        ttk.Label(head, style="Muted.TLabel", text="verbs resolved from %s" % source
                  ).pack(anchor="w")
        drift = self.catalog.snapshot_drift(preset)
        if drift:
            ttk.Label(head, text="⚠ " + drift, style="Muted.TLabel", wraplength=1120,
                      justify="left", foreground=COLOR_WARN).pack(anchor="w", pady=(4, 0))

        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 6))
        ttk.Label(bar, text="Filter").pack(side="left")
        self.filter_var = tk.StringVar()
        filter_entry = ttk.Entry(bar, textvariable=self.filter_var, width=26)
        filter_entry.pack(side="left", padx=(4, 12))
        self.filter_var.trace_add("write", lambda *a: self._apply_filter())
        ttk.Label(bar, text="Argument").pack(side="left")
        self.argument_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.argument_var, width=18).pack(side="left", padx=(4, 6))
        ttk.Label(bar, style="Muted.TLabel",
                  text="used by SET and RIG verbs; left empty, the verb asks"
                  ).pack(side="left")
        self.connection = ttk.Label(bar, text="", style="Muted.TLabel")
        self.connection.pack(side="right")

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=2, column=0, sticky="nsew", padx=12)
        for section, title, blurb in SECTION_TABS:
            self._build_tab(section, title, blurb)

        self.log = tk.Text(self, bg=COLOR_BACKGROUND_SURFACE, fg=COLOR_TEXT_MAIN, bd=0,
                           font=MONO_SMALL, wrap="word", highlightthickness=1,
                           highlightbackground=COLOR_BORDER, insertbackground=COLOR_TEXT_MAIN)
        self.log.grid(row=3, column=0, sticky="nsew", padx=12, pady=(8, 0))
        for tag, color in (("ok", COLOR_OK), ("warn", COLOR_WARN), ("err", COLOR_BAD),
                           ("tx", COLOR_TX), ("rx", COLOR_RX), ("sys", COLOR_TEXT_MUTED)):
            self.log.tag_configure(tag, foreground=color)

        foot = ttk.Frame(self)
        foot.grid(row=4, column=0, sticky="ew", padx=12, pady=(6, 12))
        ttk.Button(foot, text=" Clear ", command=lambda: self.log.delete("1.0", "end")
                   ).pack(side="right")
        ttk.Button(foot, text=" Close ", command=self.destroy).pack(side="right", padx=6)
        ttk.Label(foot, style="Muted.TLabel",
                  text="Sends over the terminal's open port. Replies land here and in the "
                       "terminal.").pack(side="left")

        self.bind("<Escape>", lambda e: self.destroy())
        self.after(400, self._refresh_connection)
        filter_entry.focus_set()

    # -- building -------------------------------------------------------------

    def _build_tab(self, section, title, blurb):
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text=title)
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        ttk.Label(frame, text=blurb, style="Muted.TLabel").grid(
            row=0, column=0, sticky="w", padx=8, pady=(6, 4))

        canvas = tk.Canvas(frame, bg=COLOR_BACKGROUND_APP, highlightthickness=0)
        canvas.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=1, column=1, sticky="ns", padx=(0, 8), pady=(0, 8))
        canvas.configure(yscrollcommand=scrollbar.set)
        inner = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.bind_all("<Button-4>", lambda e: canvas.yview_scroll(-2, "units"))
        canvas.bind_all("<Button-5>", lambda e: canvas.yview_scroll(2, "units"))

        for column in range(4):
            inner.grid_columnconfigure(column, weight=1, uniform="verb")
        for index, (verb_section, name) in enumerate(self._verbs_for(section)):
            entry = self.book.get(verb_section, {}).get(name)
            if entry is None:
                self._note_missing(inner, section, name, index)
                continue
            scpi = entry.get("scpi") or entry.get("scpiFast") or ""
            button = ttk.Button(
                inner, text=self._button_text(verb_section, name, scpi), width=26,
                command=lambda s=verb_section, n=name: self.send(s, n))
            button.grid(row=index // 4, column=index % 4, padx=3, pady=3, sticky="ew")
            self.app._tooltip(button, "%s\n%s%s" % (
                scpi, entry.get("description", "") if isinstance(entry.get("description"), str)
                else "", "\n⚠ confirmed before sending" if needs_confirmation(scpi) else ""))
            self.buttons.append((section, name, button,
                                 (name + " " + scpi + " " + str(entry.get("group", ""))).lower()))

    def _verbs_for(self, section):
        if section != "common":
            return [(section, name) for name in sorted(self.book.get(section, {}))]
        chosen = []
        for key, source_sections in (("rx", ("nab",)), ("tx", ("do", "set", "rig"))):
            for name in self.preset.common.get(key, []):
                for verb_section in source_sections:
                    if name in self.book.get(verb_section, {}):
                        chosen.append((verb_section, name))
                        break
                else:
                    chosen.append((source_sections[0], name))   # reported, not skipped
        return chosen

    def _note_missing(self, parent, section, name, index):
        """A curated name the komand does not carry is named, never dropped.

        Silently showing nineteen buttons where twenty were listed is how a typo
        in presets.json survives for a year.
        """
        label = ttk.Label(parent, text="⚠ %s — not in the komand" % name,
                          style="Muted.TLabel", foreground=COLOR_BAD)
        label.grid(row=index // 4, column=index % 4, padx=3, pady=3, sticky="w")
        self.buttons.append((section, name, label, name.lower()))

    def _button_text(self, section, name, scpi):
        mark = "⚠ " if needs_confirmation(scpi) else ""
        if section == "nab":
            mark += "📥 "
        elif section in ("set", "rig"):
            mark += "✎ "
        return mark + name.replace("_", " ")

    def _apply_filter(self):
        needle = self.filter_var.get().strip().lower()
        for section, name, widget, haystack in self.buttons:
            if not needle or needle in haystack:
                widget.grid()
            else:
                widget.grid_remove()

    def _refresh_connection(self):
        port_object = self.app.serial
        if port_object is not None and port_object.is_open:
            self.connection.config(text="connected · %s"
                                   % self.app.port_label(self.app.port_var.get()),
                                   foreground=COLOR_OK)
        else:
            self.connection.config(text="not connected — press CONNECT in the main window",
                                   foreground=COLOR_WARN)
        if self.winfo_exists():
            self.after(600, self._refresh_connection)

    # -- sending --------------------------------------------------------------

    def send(self, section, name):
        entry = self.book.get(section, {}).get(name)
        if entry is None:
            self._write("✖ %s is not in this komand.\n" % name, "err")
            return
        scpi = entry.get("scpi") or entry.get("scpiFast") or ""
        if "<" in scpi:
            scpi = self._fill_arguments(name, scpi)
            if scpi is None:
                return
        if needs_confirmation(scpi) and not messagebox.askyesno(
                "Confirm", "%s sends\n\n    %s\n\nto %s.\n\nThat is a calibration, reset or "
                "preset command — it changes state you cannot get back by pressing something "
                "else. Send it?"
                % (name, scpi, self.app.port_label(self.app.port_var.get())), parent=self):
            self._write("· %s not sent.\n" % name, "sys")
            return

        expects_reply = "?" in scpi
        port_object = self.app.serial
        if port_object is None or not port_object.is_open:
            self._write("✖ not connected — press CONNECT in the main window first.\n", "err")
            return
        self._write("» %s   %s\n" % (name, scpi), "tx")
        self.app._append("» %s\n" % scpi, "tx")

        with self.app._hold_port() as held:
            if held is None:
                self._write("✖ the port closed.\n", "err")
                return
            try:
                _, reply = transact(held, scpi, self.app.ending_var.get(),
                                    read_seconds=4.0 if expects_reply else 0.35)
            except (serial.SerialException, OSError) as exc:
                self._write("✖ %s\n" % exc, "err")
                return
        if reply:
            text = reply.decode("utf-8", "replace").strip()
            self._write("« %s\n" % text, "rx")
            self.app._append("« %s\n" % text, "rx")
        elif expects_reply:
            self._write("… no answer in 4 s. The verb is a query and nothing came back.\n",
                        "warn")
        else:
            self._write("✔ sent\n", "ok")

    def _fill_arguments(self, name, scpi):
        """Substitute a parameterised verb's placeholders, or None if cancelled."""
        placeholders = re.findall(r"<([^>]+)>", scpi)
        supplied = self.argument_var.get().strip()
        values = [value.strip() for value in supplied.split(",")] if supplied else []
        if len(values) < len(placeholders):
            answer = simpledialog.askstring(
                "Argument", "%s wants %s\n\n    %s\n\nComma-separated:"
                % (name, ", ".join("<%s>" % p for p in placeholders), scpi), parent=self)
            if answer is None:
                return None
            values = [value.strip() for value in answer.split(",")]
        if len(values) < len(placeholders):
            self._write("✖ %s needs %d argument(s), got %d.\n"
                        % (name, len(placeholders), len(values)), "err")
            return None
        for placeholder, value in zip(placeholders, values):
            scpi = scpi.replace("<%s>" % placeholder, value, 1)
        return scpi

    def _write(self, text, tag=""):
        self.log.insert("end", text, tag)
        self.log.see("end")


class ProbeWindow(tk.Toplevel):
    """Ping & Poke, and the known-devices test — both are one long conversation
    with a port, so both get the same window: every attempt as a row, the reason
    underneath it, and a Stop that is honoured between attempts rather than
    somewhere inside a blocking read.
    """

    MODES = {
        "poke": ("📡 Ping & Poke",
                 "Opens the port at each link setting in turn. PING is passive — listen "
                 "first, because a device that talks unprompted needs no command. POKE "
                 "sends each probe string and classifies the answer. Bytes ARE written to "
                 "whatever is on the far end; *IDN? and ID? are queries and no instrument "
                 "acts on them, but a device that is not an instrument sees them as input."),
        "known": ("🔬 Known devices test",
                  "Identifies what answers on each port against knownDevices.json, then "
                  "runs that model's own sequence out of its .komand file — remote, "
                  "identity, error queue, and for the 34401A an actual DC measurement. "
                  "The restore steps run even if the test fails, so the front panel comes "
                  "back."),
    }

    def __init__(self, parent, mode, targets):
        super().__init__(parent)
        self.app, self.mode, self.targets = parent, mode, targets
        self.catalog = parent.catalog
        self.queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.identified = {}        # device -> (idn, catalog entry, catalog key)
        self._details = {}          # tree row -> the reason behind its verdict

        title, blurb = self.MODES[mode]
        self.title("%s · %s" % (title, ", ".join(targets)))
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.geometry("1280x780")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=3)
        self.grid_rowconfigure(3, weight=2)

        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        ttk.Label(head, text=title, font=("Segoe UI", 12, "bold"),
                  foreground=COLOR_PRIMARY).pack(anchor="w")
        ttk.Label(head, text=blurb, style="Muted.TLabel", wraplength=1230,
                  justify="left").pack(anchor="w", pady=(4, 0))
        ttk.Label(head, style="Muted.TLabel", justify="left", wraplength=1230,
                  text="Ports: %s" % ", ".join(targets)).pack(anchor="w", pady=(6, 0))

        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 6))
        ttk.Label(bar, text="Preset").pack(side="left")
        self.preset_var = tk.StringVar(value=parent.preset_var.get())
        ttk.Combobox(bar, textvariable=self.preset_var, state="readonly", width=38,
                     values=[CUSTOM_PRESET] + [p.id for p in self.catalog.presets]
                     ).pack(side="left", padx=(4, 12))
        ttk.Label(bar, text="Depth").pack(side="left")
        self.depth_var = tk.StringVar(value="quick")
        depth = ttk.Combobox(bar, textvariable=self.depth_var, state="readonly", width=12,
                             values=list(SWEEP_DEPTHS))
        depth.pack(side="left", padx=(4, 8))
        depth.bind("<<ComboboxSelected>>", lambda e: self.depth_note.config(
            text=SWEEP_DEPTHS[self.depth_var.get()]))
        self.depth_note = ttk.Label(bar, text=SWEEP_DEPTHS["quick"], style="Muted.TLabel")
        self.depth_note.pack(side="left")

        self.start_btn = ttk.Button(bar, text=" ▶ START ", style="Accent.TButton",
                                    command=self.start)
        self.start_btn.pack(side="right")
        self.stop_btn = ttk.Button(bar, text=" ■ Stop ", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right", padx=6)

        columns = ("port", "settings", "sent", "got", "verdict")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        for key, text, width, stretch in (
                ("port", " Port ", 120, False), ("settings", " Link setting ", 190, False),
                ("sent", " Sent ", 210, False), ("got", " Got back ", 420, True),
                ("verdict", " Verdict ", 130, False)):
            self.tree.heading(key, text=text, anchor="w")
            self.tree.column(key, width=width, stretch=stretch)
        self.tree.grid(row=2, column=0, sticky="nsew", padx=(12, 0), pady=(0, 6))
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        vsb.grid(row=2, column=1, sticky="ns", padx=(0, 12), pady=(0, 6))
        self.tree.configure(yscrollcommand=vsb.set)
        for verdict, color in (("identified", COLOR_OK), ("pass", COLOR_OK),
                               ("answered", COLOR_RX), ("echo", COLOR_WARN),
                               ("garbage", COLOR_WARN), ("silent", COLOR_TEXT_MUTED),
                               ("FAIL", COLOR_BAD), ("cannot open", COLOR_BAD),
                               ("write failed", COLOR_BAD), ("unresolved", COLOR_BAD),
                               ("restored", COLOR_TX)):
            self.tree.tag_configure(verdict, foreground=color)
        self.tree.bind("<<TreeviewSelect>>", self._show_detail)

        self.log = tk.Text(self, bg=COLOR_BACKGROUND_SURFACE, fg=COLOR_TEXT_MAIN, bd=0,
                           font=MONO_SMALL, wrap="word", highlightthickness=1,
                           highlightbackground=COLOR_BORDER, insertbackground=COLOR_TEXT_MAIN)
        self.log.grid(row=3, column=0, sticky="nsew", padx=(12, 0), pady=(0, 6))
        lvsb = ttk.Scrollbar(self, orient="vertical", command=self.log.yview)
        lvsb.grid(row=3, column=1, sticky="ns", padx=(0, 12), pady=(0, 6))
        self.log.configure(yscrollcommand=lvsb.set)
        for tag, color in (("ok", COLOR_OK), ("warn", COLOR_WARN), ("err", COLOR_BAD),
                           ("sys", COLOR_TEXT_MUTED), ("h", COLOR_PRIMARY)):
            self.log.tag_configure(tag, foreground=color)

        foot = ttk.Frame(self)
        foot.grid(row=4, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        self.progress = ttk.Label(foot, text="idle", style="Muted.TLabel")
        self.progress.pack(side="left")
        self.name_btn = ttk.Button(foot, text=" 🏷 Name ports from results ",
                                   command=self.name_ports, state="disabled")
        self.name_btn.pack(side="right")
        ttk.Button(foot, text=" 💾 Save transcript ",
                   command=self.save).pack(side="right", padx=6)
        ttk.Button(foot, text=" Close ", command=self._close).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(80, self._drain)

    # -- running --------------------------------------------------------------

    def start(self):
        if self.worker is not None and self.worker.is_alive():
            return
        self.cancel.clear()
        self.tree.delete(*self.tree.get_children())
        self.identified.clear()
        self.name_btn.config(state="disabled")
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        preset = self.catalog.preset_by_id(self.preset_var.get())
        depth = self.depth_var.get()
        self.worker = threading.Thread(target=self._run, args=(preset, depth), daemon=True)
        self.worker.start()

    def stop(self):
        self.cancel.set()
        self.stop_btn.config(state="disabled")
        self._emit("log", ("■ stopping after the current attempt…\n", "warn"))

    def _run(self, preset, depth):
        try:
            for port in self.targets:
                if self.cancel.is_set():
                    break
                emit = lambda kind, payload, _p=port: self._emit(kind, payload, _p)
                self._emit("log", ("\n── %s ──\n" % port, "h"))
                if self.mode == "poke":
                    hits = ping_and_poke(port, self.catalog, depth=depth, preferred=preset,
                                         emit=emit, cancel=self.cancel)
                    self._summarise_poke(port, hits)
                else:
                    result = run_device_test(port, self.catalog, preset=preset, depth=depth,
                                             emit=emit, cancel=self.cancel)
                    if result.idn:
                        self.identified[port] = (result.idn, result.catalog_entry,
                                                 result.catalog_key)
        except Exception as exc:
            self._emit("log", ("✖ %s: %s\n" % (type(exc).__name__, exc), "err"))
        finally:
            self._emit("done", None)

    def _summarise_poke(self, port, hits):
        if not hits:
            self._emit("log", (
                "… %s said nothing at any setting tried.\n"
                "   Silence at every baud is a cable or a far end that is off — not a "
                "baud-rate problem, because a wrong baud produces GARBAGE, not quiet.\n"
                "   On an Agilent 34401A the usual causes, in order: a straight-through "
                "cable where a null-modem is needed; INTERFACE left on GPIB in "
                "[Shift]+[I/O]; the meter powered off.\n" % port, "warn"))
            return
        identified = [h for h in hits if h[3] == "identified"]
        echoes = [h for h in hits if h[3] == "echo"]
        garbage = [h for h in hits if h[3] == "garbage"]
        if identified:
            link, probe, got, _ = identified[0]
            idn = parse_idn(got)
            entry, key = self.catalog.known_for_model(idn["model"])
            self.identified[port] = (idn, entry, key)
            self._emit("log", ("✔ %s identified at %s — %s\n" % (port, link.short, idn["raw"]),
                               "ok"))
            if entry:
                self._emit("log", ("   catalogue: %s %s · %s · %s\n"
                                   % (entry.get("manufacturer", ""), key,
                                      entry.get("type", ""), entry.get("notes", "")), "ok"))
        elif echoes:
            self._emit("log", ("△ %s echoed every probe back. That is a loopback plug or a "
                               "device echoing its input — the port and the cable work, and "
                               "there is no instrument answering on them.\n" % port, "warn"))
        elif garbage:
            link = garbage[0][0]
            self._emit("log", ("△ %s returned unreadable bytes at %s — something IS "
                               "transmitting. Unreadable rather than silent means the baud "
                               "or the framing is wrong, not the cable. Widen the depth and "
                               "look for the setting whose answer reads as text.\n"
                               % (port, link.short), "warn"))
        else:
            link, probe, got, verdict = hits[0]
            self._emit("log", ("△ %s answered at %s but not with an identity: %r\n"
                               "   Something is there and it does not speak SCPI, or it "
                               "wants a different terminator.\n"
                               % (port, link.short, _preview(got)), "warn"))

    def _emit(self, kind, payload, port=""):
        self.queue.put((kind, payload, port))

    def _drain(self):
        try:
            while True:
                kind, payload, port = self.queue.get_nowait()
                if kind == "row":
                    row = dict(payload)
                    iid = self.tree.insert(
                        "", "end", values=(port, row.get("settings", ""), row.get("sent", ""),
                                           row.get("got", ""), row.get("verdict", "")),
                        tags=(row.get("verdict", ""),))
                    self._details[iid] = row.get("detail", "")
                    if self.tree.yview()[1] > 0.9:
                        self.tree.see(iid)
                elif kind == "log":
                    text, tag = payload
                    self.log.insert("end", text, tag)
                    self.log.see("end")
                elif kind == "progress":
                    index, total, label = payload
                    self.progress.config(text="%s — %d/%d  %s" % (port, index, total, label))
                elif kind == "done":
                    self.start_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.progress.config(text="finished — %d identified" % len(self.identified))
                    self.name_btn.config(state="normal" if self.identified else "disabled")
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(80, self._drain)

    def _show_detail(self, _=None):
        row_selection = self.tree.selection()
        if not row_selection:
            return
        detail = self._details.get(row_selection[0], "")
        if detail:
            self.log.insert("end", "   ↳ %s\n" % detail, "sys")
            self.log.see("end")

    # -- naming ---------------------------------------------------------------

    def name_ports(self):
        """Write what answered onto the port — the answer to four identical adapters.

        Four PL2303 cables are indistinguishable in `ls /dev`. What tells them
        apart is the instrument on the far end, and that is exactly what the test
        just read. The instrument's own serial number goes in the alias; the udev
        symlink is suggested from it, and still keys on the ADAPTER's serial,
        because udev names a USB device and not the thing plugged into it.
        """
        named = 0
        for port, (idn, entry, key) in self.identified.items():
            port_record = self.app.by_device.get(port)
            if port_record is None:
                continue
            klass = (entry or {}).get("type", "")
            model = key or idn["model"]
            serial_no = idn.get("serial", "").strip()
            alias = "%s %s" % (model, serial_no) if serial_no and serial_no != "0" else model
            # "0" is what a 34401A reports when it has no serial programmed. Four
            # meters that all serialise as 0 would all want /dev/apk/dmm-34401a-0.
            tail = serial_no if serial_no and serial_no != "0" else ""
            symlink = "apk/%s" % re.sub(
                r"[^a-z0-9]+", "-",
                ("%s-%s-%s" % (klass or "instrument", model, tail)).lower()).strip("-")
            note = "%s · %s%s" % (idn["manufacturer"], (entry or {}).get("notes", klass),
                                  "  [%s]" % idn["firmware"] if idn.get("firmware") else "")
            self.app.registry.set(port_record, alias=alias, emoji=CLASS_EMOJI.get(klass, "🔬"),
                                  color="orange", note=note, symlink=symlink)
            self._emit("log", ("🏷 %s → %s  (udev suggestion /dev/%s)\n"
                               % (port, alias, symlink), "ok"))
            named += 1
        if not unique_usb_serials(self.app.records):
            self._emit("log", (
                "⚠ Two or more adapters report the SAME USB serial number. udev cannot tell "
                "them apart, so a SYMLINK rule would race between them — identify these by "
                "the instrument's own *IDN? serial, and plug each into a fixed hub port.\n",
                "warn"))
        self.app._repopulate()
        self._emit("log", ("✔ named %d port(s); open 🏷 Rename Globally to make one "
                           "permanent.\n" % named, "ok"))

    def save(self):
        path = filedialog.asksaveasfilename(
            parent=self, defaultextension=".txt",
            initialfile="rs232-%s-%s.txt" % (self.mode, time.strftime("%Y%m%d-%H%M%S")),
            filetypes=[("Text", "*.txt"), ("All files", "*")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("%s — %s\n\n" % (self.MODES[self.mode][0], ", ".join(self.targets)))
            for iid in self.tree.get_children():
                values = self.tree.item(iid)["values"]
                fh.write("%-12s %-20s %-22s %-44s %s\n" % tuple(str(v)[:44] for v in values))
                if self._details.get(iid):
                    fh.write("             ↳ %s\n" % self._details[iid])
            fh.write("\n" + self.log.get("1.0", "end"))
        self._emit("log", ("💾 %s\n" % path, "ok"))

    def _close(self):
        self.cancel.set()
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=2.0)
        self.destroy()


def unique_usb_serials(records):
    """False when two USB adapters answer with the same serial number."""
    serials = [r.serial_number for r in records if r.kind == "usb" and r.serial_number]
    return len(serials) == len(set(serials))


class PublishDialog(tk.Toplevel):
    """Write the scan into the BareMetal exchange, and optionally onto the bus."""

    def __init__(self, parent, records, registry, report, status_callback):
        super().__init__(parent)
        self.records, self.registry, self.report = records, registry, report
        self.status_callback = status_callback
        self.store = PortStore()
        self.title("🗄 Publish port inventory")
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.transient(parent)
        self.geometry("880x560")

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=14, pady=14)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(4, weight=1)

        real = [r for r in records if r.is_real]
        phantom = len(records) - len(real)
        ttk.Label(frame, text="Publish %d real port(s)" % len(real),
                  font=("Segoe UI", 11, "bold"), foreground=COLOR_PRIMARY)\
            .grid(row=0, column=0, sticky="w")
        ttk.Label(frame, style="Muted.TLabel", justify="left", wraplength=830,
                  text="Target  %s\nTables  serial_ports (upsert on identity+host) · "
                       "serial_port_scans (one row per scan)\nHost    %s\n"
                       "%d phantom node(s) are NOT written — a node with no UART behind it is "
                       "not a port, and a row for it would be a row someone has to disprove "
                       "later."
                       % (DATABASE_PATH, self.store.host, phantom))\
            .grid(row=1, column=0, sticky="w", pady=(6, 10))

        self.to_broker = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, variable=self.to_broker,
                        text="also publish retained JSON to the LOCAL MQTT broker "
                             "(%s/<host>/<node>)" % MQTT_TOPIC_BASE)\
            .grid(row=2, column=0, sticky="w")
        ttk.Label(frame, style="Muted.TLabel", wraplength=830, justify="left",
                  text="Local only, by the contract in mqtt_broker_discovery.py — this call "
                       "passes no allow_public, so no environment variable can put your bench "
                       "inventory on someone else's broker. Retained, so a subscriber that "
                       "connects later still learns what is plugged in.")\
            .grid(row=3, column=0, sticky="w", padx=(24, 0), pady=(2, 10))

        self.log = tk.Text(frame, bg=COLOR_BACKGROUND_SURFACE, fg=COLOR_TEXT_MAIN, bd=0,
                           font=MONO_SMALL, highlightthickness=1, wrap="word",
                           highlightbackground=COLOR_BORDER, insertbackground=COLOR_TEXT_MAIN)
        self.log.grid(row=4, column=0, sticky="nsew")
        self.log.tag_configure("ok", foreground=COLOR_OK)
        self.log.tag_configure("err", foreground=COLOR_BAD)
        self.log.tag_configure("warn", foreground=COLOR_WARN)

        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self.go = ttk.Button(buttons, text=" 🗄 PUBLISH ", style="Accent.TButton",
                             command=self._publish)
        self.go.pack(side="right")
        ttk.Button(buttons, text=" Close ", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(buttons, text=" Open history ",
                   command=parent.open_history).pack(side="left")

        self.bind("<Escape>", lambda e: self.destroy())
        _make_modal(self)

    def _write(self, text, tag=""):
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.update_idletasks()

    def _publish(self):
        self.go.config(state="disabled")
        try:
            summary = self.store.publish(self.records, self.registry, self.report)
        except (sqlite3.Error, OSError) as exc:
            self._write("✖ database write failed — %s\n" % exc, "err")
            self.status_callback("Publish failed: %s" % exc, COLOR_BAD)
            self.go.config(state="normal")
            return
        self._write("✔ %s\n" % summary["database"], "ok")
        self._write("   %d port(s) written — %d new, %d updated, %d phantom skipped\n"
                    % (summary["written"], summary["new"], summary["updated"],
                       summary["skipped_phantoms"]))
        if self.to_broker.get():
            self._write("\n📡 publishing to the local broker…\n")
            try:
                broker, count = publish_to_broker(self.records, self.registry)
                self._write("✔ %s — %d retained port topic(s) + 1 scan summary\n"
                            % (broker, count), "ok")
            except ImportError as exc:
                self._write("… paho-mqtt is not installed (%s). The database write stands.\n"
                            % exc, "warn")
            except OSError as exc:
                self._write("… %s\n   Nothing was published to a bus. The database write "
                            "stands.\n" % exc, "warn")
            except Exception as exc:
                self._write("✖ broker publish failed — %s\n" % exc, "err")
        self.status_callback("Published %d port(s) to the exchange." % summary["written"], COLOR_OK)
        self.go.config(state="normal")


class HistoryWindow(tk.Toplevel):
    """What the exchange holds for this host — present and absent alike."""

    def __init__(self, parent, store, ports, scans, present):
        super().__init__(parent)
        self.title("🗄 Exchange history · %s" % store.host)
        self.configure(bg=COLOR_BACKGROUND_APP)
        self.geometry("1150x680")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        ttk.Label(self, text="%d port(s) on record · %s" % (len(ports), store.path),
                  style="Muted.TLabel").grid(row=0, column=0, sticky="w", padx=12, pady=(12, 6))

        tree = ttk.Treeview(self, show="headings", selectmode="browse",
                            columns=("port", "node", "kind", "detail", "seen", "state"))
        for key, title, width in (("port", " Port ", 220), ("node", " Node ", 120),
                                  ("kind", " Kind ", 80), ("detail", " Detail ", 330),
                                  ("seen", " Last seen ", 150), ("state", " State ", 130)):
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, stretch=(key == "detail"))
        tree.grid(row=1, column=0, sticky="nsew", padx=(12, 0), pady=(0, 8))
        vsb = ttk.Scrollbar(self, orient="vertical", command=tree.yview)
        vsb.grid(row=1, column=1, sticky="ns", padx=(0, 12), pady=(0, 8))
        tree.configure(yscrollcommand=vsb.set)
        tree.tag_configure("gone", foreground=COLOR_TEXT_MUTED)
        tree.tag_configure("here", foreground=COLOR_TEXT_MAIN)

        for row in ports:
            label = ("%s %s" % (row.get("emoji") or "", row.get("alias") or
                                row.get("description") or row.get("device") or "")).strip()
            detail = " · ".join(part for part in (
                ("%04x:%04x" % (row["vid"], row["pid"])) if row.get("vid") is not None else "",
                row.get("manufacturer") or "", row.get("product") or "",
                ("sn " + row["serial_number"]) if row.get("serial_number") else "",
                row.get("uart_type") or "",
                ("→ /dev/" + row["symlink"]) if row.get("symlink") else "") if part)
            here = row.get("device") in present
            tree.insert("", "end", values=(
                label, row.get("device", ""), row.get("kind", ""), detail,
                time.strftime("%Y-%m-%d %H:%M", time.localtime(row.get("last_seen") or 0)),
                "present" if here else "not present now"),
                tags=("here" if here else "gone",))

        bar = ttk.Frame(self)
        bar.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        if scans:
            last = scans[0]
            ttk.Label(bar, style="Muted.TLabel", text="last scan %s — %d node(s), %d real, "
                      "%d openable, %d phantom · %d scan(s) on record"
                      % (time.strftime("%Y-%m-%d %H:%M", time.localtime(last["scanned_at"])),
                         last["nodes"], last["real_ports"], last["openable"] or 0,
                         last["phantom"], len(scans))).pack(side="left")
        ttk.Button(bar, text=" Close ", command=self.destroy).pack(side="right")


def main():
    report_configuration_provenance()
    if not PYSERIAL:
        print("pyserial is missing — pip install pyserial", file=sys.stderr)
    SerialExplorer().mainloop()


if __name__ == "__main__":
    main()
