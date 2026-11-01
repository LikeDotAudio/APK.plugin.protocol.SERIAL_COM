// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! The machine's serial ports, read out of sysfs — and nothing opened.
//!
//! SYSFS, NOT A GLOB OF `/dev/tty*`. A container has no host `/dev`, so a glob
//! would report nothing on a machine full of adapters; `/sys` is the host's
//! inside any container, so the kernel's own view is read directly. The host's
//! `/dev` is mounted read-only (at [`Roots::dev`]) only to read the
//! `/dev/serial/by-id` and `/dev/serial/by-path` names udev made.
//!
//! EVERYTHING IS ASKED OF THE TREE, NOTHING IS LISTED HERE. There is no table
//! of vendor ids, drivers or tty names: a port is a `class/tty` entry with a
//! `device` behind it, an empty UART slot is one whose `type` the kernel says
//! is 0 (PORT_UNKNOWN), a USB port is one with an `idVendor` above it, and the
//! driver is the one the kernel says is bound. The only spellings below are the
//! kernel's and udev's own names for their directories — wire constants.
//!
//! The Discovery Engine reads the same tree (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`)
//! to decide whether this plugin runs at all. The two are separate readers
//! because the engine is a binary crate with nothing to link against; the VISA
//! hunter's reader is hard-wired to `/sys` and sits inside a crate that brings
//! pyo3 and tokio with it. A shared `lib:SERIAL` would be the place for all
//! three — not something this port could do without editing the other two.

use std::fs;
use std::path::{Path, PathBuf};

/// The bus the serial core parks its `port` and `ctrl` shims on (Linux 6.5+).
/// A driver bound there is the serial core's own plumbing, not the thing that
/// drives the UART, so the driver worth naming is the next one up. The kernel's
/// name for the bus — a wire constant, not a list of drivers.
const SERIAL_CORE_BUS: &str = "serial-base";

/// The value of a tty's `type` attribute that means "no UART in this slot"
/// (`PORT_UNKNOWN` in `include/uapi/linux/serial_core.h`). The 8250 driver
/// reserves ttyS1…31 on every PC whether or not anything is behind them.
const PORT_UNKNOWN: u32 = 0;

/// Where to look. Both are roots so a test can build a fake tree, and both come
/// from `config.ini` / the environment — see `crate::Settings`.
#[derive(Debug, Clone)]
pub struct Roots {
    /// The host's sysfs (`/sys` in any container).
    pub sys: PathBuf,
    /// The host's `/dev`, mounted read-only, for the udev symlink names.
    pub dev: PathBuf,
}

/// The USB half of a port: the device the adapter IS, not where it plugs in.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Usb {
    pub vid: Option<String>,
    pub pid: Option<String>,
    pub manufacturer: Option<String>,
    pub product: Option<String>,
    pub serial_number: Option<String>,
    /// sysfs name of the USB device — the physical socket chain, `1-6.1.1`.
    pub location: String,
    /// sysfs name of the interface the tty hangs off, `1-6.1.1:1.0`.
    pub interface: Option<String>,
    /// True when the tty is bound straight onto the USB interface (a class
    /// driver owning the tty itself, as CDC-ACM does) rather than onto a
    /// usb-serial port device beneath it.
    pub tty_on_interface: bool,
}

/// One serial port the kernel has a real device behind.
#[derive(Debug, Clone, PartialEq)]
pub struct Port {
    /// `ttyUSB0`, `ttyACM0`, `ttyS0`…
    pub name: String,
    /// `/dev/<name>` — the HOST's path, which is what a reader will open.
    pub device: String,
    pub driver: Option<String>,
    /// `/dev/serial/by-id/<name>` for every udev name that resolves to it.
    pub by_id: Vec<String>,
    pub by_path: Vec<String>,
    /// The USB device behind it, when there is one.
    pub usb: Option<Usb>,
    /// The serial core's UART type number for a non-USB port (4 = 16550A).
    pub uart_type: Option<i64>,
    pub identity: String,
    pub identity_unique: bool,
}

impl Port {
    /// The published `kind`: the wire vocabulary `serial_com.py` spoke.
    pub fn kind(&self) -> &'static str {
        match &self.usb {
            Some(u) if u.tty_on_interface => "usb-cdc-acm",
            Some(_) => "usb-serial",
            None => "uart",
        }
    }
}

fn read_trim(p: &Path) -> Option<String> {
    fs::read_to_string(p)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

/// `(bus, driver)` of the driver bound at `dir`, from where its link points:
/// `…/bus/<bus>/drivers/<driver>`.
fn bound_driver(dir: &Path) -> Option<(String, String)> {
    let target = fs::read_link(dir.join("driver")).ok()?;
    let parts: Vec<String> = target
        .components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .collect();
    let name = parts.last()?.clone();
    let bus = parts.len().checked_sub(3).map(|i| parts[i].clone()).unwrap_or_default();
    Some((bus, name))
}

/// Every name in `directory` that is a symlink resolving to `tty`, spelled as
/// the host spells it (`/dev/serial/<by-id|by-path>/<name>`), sorted.
fn udev_names(directory: &Path, tty: &str) -> Vec<String> {
    let Ok(entries) = fs::read_dir(directory) else {
        return Vec::new();
    };
    let kind = directory.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    let mut names: Vec<String> = entries
        .flatten()
        .filter(|e| {
            fs::read_link(e.path())
                .ok()
                .and_then(|t| t.file_name().map(|n| n == tty))
                .unwrap_or(false)
        })
        .map(|e| format!("/dev/serial/{kind}/{}", e.file_name().to_string_lossy()))
        .collect();
    names.sort();
    names
}

/// Every tty the kernel has a real device behind, sorted `ttyACM0, ttyS0, ttyS4,
/// ttyUSB0, ttyUSB10`. No port is opened: opening a tty raises DTR, and DTR is
/// the reset line of every Arduino-shaped board on a bench.
pub fn read_ports(roots: &Roots) -> Vec<Port> {
    let class_dir = roots.sys.join("class").join("tty");
    let Ok(entries) = fs::read_dir(&class_dir) else {
        return Vec::new();
    };
    // OBSERVATION, counted for the loopback telemetry (ROAD-3478): this agent
    // never opens a port, so what it "receives" is the kernel's tty class —
    // one successful read of <sysfs>/class/tty is one packet, ports in it or
    // not. An unreadable sysfs counts nothing.
    apk_plugin_runner::loopback::packet_received();
    // The walk up from a port stops at the sysfs root: above it is the
    // container's filesystem (or a test's tempdir), not the kernel's tree.
    let sys_top = fs::canonicalize(&roots.sys).unwrap_or_else(|_| roots.sys.clone());
    let mut ports: Vec<Port> = entries
        .flatten()
        .filter_map(|e| read_port(&e.path(), &sys_top, roots))
        .collect();
    ports.sort_by(|a, b| sort_key(&a.name).cmp(&sort_key(&b.name)));
    ports
}

/// `ttyUSB10` → (`ttyUSB`, 10), so ttyUSB2 sorts before ttyUSB10.
fn sort_key(name: &str) -> (String, u64) {
    let stem = name.trim_end_matches(|c: char| c.is_ascii_digit());
    (stem.to_string(), name[stem.len()..].parse().unwrap_or(0))
}

fn read_port(tty_dir: &Path, sys_top: &Path, roots: &Roots) -> Option<Port> {
    let name = tty_dir.file_name()?.to_string_lossy().to_string();
    // No `device` link: a virtual terminal, a pty, the console — not a port.
    let device = fs::canonicalize(tty_dir.join("device")).ok()?;
    let uart_type = read_trim(&tty_dir.join("type"));
    if uart_type.as_deref().and_then(|t| t.parse::<u32>().ok()) == Some(PORT_UNKNOWN) {
        return None;
    }

    // One walk up from the port's device: the first driver that is not the
    // serial core's shim, the nearest USB interface, and the USB device itself
    // (the nearest ancestor with an `idVendor`), which ends the walk.
    let mut driver = None;
    let mut interface = None;
    let mut usb_dir = None;
    let mut cur = Some(device.as_path());
    while let Some(dir) = cur.filter(|d| d.starts_with(sys_top) && *d != sys_top) {
        if driver.is_none() {
            driver = bound_driver(dir).filter(|(bus, _)| bus != SERIAL_CORE_BUS).map(|(_, d)| d);
        }
        if interface.is_none() && dir.join("bInterfaceNumber").is_file() {
            interface = dir.file_name().map(|n| n.to_string_lossy().to_string());
        }
        if dir.join("idVendor").is_file() {
            usb_dir = Some(dir.to_path_buf());
            break;
        }
        cur = dir.parent();
    }

    let usb = usb_dir.map(|u| Usb {
        vid: read_trim(&u.join("idVendor")),
        pid: read_trim(&u.join("idProduct")),
        manufacturer: read_trim(&u.join("manufacturer")),
        product: read_trim(&u.join("product")),
        serial_number: read_trim(&u.join("serial")),
        location: u.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default(),
        interface: interface.clone(),
        tty_on_interface: device.join("bInterfaceNumber").is_file(),
    });
    let serial_dir = roots.dev.join("serial");
    let mut port = Port {
        device: format!("/dev/{name}"),
        driver,
        by_id: udev_names(&serial_dir.join("by-id"), &name),
        by_path: udev_names(&serial_dir.join("by-path"), &name),
        uart_type: if usb.is_none() { uart_type.and_then(|t| t.parse().ok()) } else { None },
        usb,
        name,
        identity: String::new(),
        identity_unique: false,
    };
    (port.identity, port.identity_unique) = identity(&port);
    Some(port)
}

/// The identity ladder `SERIAL.py` used, so an alias set against one follows
/// the adapter here: `(key, unique)`.
///
/// 1. `usb:<vid>:<pid>:<serial>` — the adapter itself, into any socket.
/// 2. `byid:<name>` — udev's name, which carries the serial when sysfs did not
///    show one.
/// 3. `usbloc:<vid>:<pid>:<socket>` — no serial anywhere: the socket is all
///    there is, so moving it renames it.
/// 4. `dev:<node>` — the node; unique only for a fixed UART, which cannot move.
pub fn identity(port: &Port) -> (String, bool) {
    let usb_id = port
        .usb
        .as_ref()
        .and_then(|u| u.vid.as_ref().map(|v| format!("{v}:{}", u.pid.as_deref().unwrap_or_default())));
    if let (Some(id), Some(serial)) = (&usb_id, port.usb.as_ref().and_then(|u| u.serial_number.as_ref())) {
        return (format!("usb:{id}:{serial}"), true);
    }
    if let Some(first) = port.by_id.first() {
        let base = first.rsplit('/').next().unwrap_or(first);
        return (format!("byid:{base}"), false);
    }
    if let (Some(id), Some(u)) = (&usb_id, &port.usb)
        && !u.location.is_empty()
    {
        return (format!("usbloc:{id}:{}", u.location), false);
    }
    (format!("dev:{}", port.device), port.kind() == "uart")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    /// A throwaway tree under the system temp dir, removed on drop.
    struct Fixture {
        root: PathBuf,
    }

    impl Fixture {
        fn new(tag: &str) -> Self {
            let root = std::env::temp_dir().join(format!(
                "apk-serial-com-{tag}-{}-{:?}",
                std::process::id(),
                std::thread::current().id()
            ));
            let _ = fs::remove_dir_all(&root);
            fs::create_dir_all(&root).unwrap();
            Self { root }
        }
        fn roots(&self) -> Roots {
            Roots { sys: self.root.join("sys"), dev: self.root.join("dev") }
        }
        fn file(&self, rel: &str, body: &str) {
            let p = self.root.join(rel);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, format!("{body}\n")).unwrap();
        }
        fn dir(&self, rel: &str) {
            fs::create_dir_all(self.root.join(rel)).unwrap();
        }
        fn link(&self, rel: &str, target: &str) {
            let p = self.root.join(rel);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            symlink(target, p).unwrap();
        }
        /// `class/tty/<tty>` with its `device` link pointing at `devices/<dev>`.
        fn tty(&self, tty: &str, dev: &str) {
            self.dir(&format!("sys/devices/{dev}"));
            self.link(&format!("sys/class/tty/{tty}/device"), self.root.join("sys/devices").join(dev).to_str().unwrap());
        }
        /// `<dir>/driver` → `sys/bus/<bus>/drivers/<name>`.
        fn driver(&self, dir: &str, bus: &str, name: &str) {
            let target = format!("sys/bus/{bus}/drivers/{name}");
            self.dir(&target);
            self.link(&format!("sys/devices/{dir}/driver"), self.root.join(target).to_str().unwrap());
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    const FTDI: &str = "pci0000:00/usb1/1-6/1-6.1";
    const ACM: &str = "pci0000:00/usb1/1-7";

    /// A bench in miniature: a usb-serial adapter with a serial number, a
    /// CDC-ACM board without one, an onboard UART behind the serial core's
    /// shims, an empty 8250 slot and a virtual terminal.
    fn bench() -> Fixture {
        let f = Fixture::new("bench");
        // usb-serial: tty under the interface, driver on the usb-serial bus.
        f.file(&format!("sys/devices/{FTDI}/idVendor"), "067b");
        f.file(&format!("sys/devices/{FTDI}/idProduct"), "23a3");
        f.file(&format!("sys/devices/{FTDI}/serial"), "BGA5b2A8J14");
        f.file(&format!("sys/devices/{FTDI}/manufacturer"), "Prolific Technology Inc.");
        f.file(&format!("sys/devices/{FTDI}/product"), "USB-Serial Controller");
        f.file(&format!("sys/devices/{FTDI}/1-6.1:1.0/bInterfaceNumber"), "00");
        f.tty("ttyUSB0", &format!("{FTDI}/1-6.1:1.0/ttyUSB0"));
        f.driver(&format!("{FTDI}/1-6.1:1.0/ttyUSB0"), "usb-serial", "pl2303");
        f.driver(&format!("{FTDI}/1-6.1:1.0"), "usb", "pl2303");
        f.link("dev/serial/by-id/usb-Prolific_BGA5b2A8J14-if00-port0", "../../ttyUSB0");
        f.link("dev/serial/by-path/pci-0000:00:14.0-usb-0:6.1:1.0-port0", "../../ttyUSB0");
        // CDC-ACM: tty bound straight onto the interface, no serial number.
        f.file(&format!("sys/devices/{ACM}/idVendor"), "2341");
        f.file(&format!("sys/devices/{ACM}/idProduct"), "0043");
        f.file(&format!("sys/devices/{ACM}/1-7:1.0/bInterfaceNumber"), "00");
        f.tty("ttyACM0", &format!("{ACM}/1-7:1.0"));
        f.driver(&format!("{ACM}/1-7:1.0"), "usb", "cdc_acm");
        // Onboard UART: port → ctrl shims on the serial core bus, then pnp.
        f.tty("ttyS0", "pnp0/00:01/00:01:0/00:01:0.0");
        f.file("sys/class/tty/ttyS0/type", "4");
        f.driver("pnp0/00:01/00:01:0/00:01:0.0", "serial-base", "port");
        f.driver("pnp0/00:01/00:01:0", "serial-base", "ctrl");
        f.driver("pnp0/00:01", "pnp", "serial");
        // An empty 8250 slot the kernel reserved, and a VT with no device.
        f.tty("ttyS1", "platform/serial8250/serial8250:0/serial8250:0.1");
        f.file("sys/class/tty/ttyS1/type", "0");
        f.dir("sys/class/tty/tty0");
        f
    }

    #[test]
    fn only_real_ports_are_listed_and_in_natural_order() {
        let f = bench();
        let names: Vec<String> = read_ports(&f.roots()).into_iter().map(|p| p.name).collect();
        assert_eq!(names, ["ttyACM0", "ttyS0", "ttyUSB0"]);
    }

    #[test]
    fn a_usb_serial_adapter_is_named_by_its_serial_number() {
        let f = bench();
        let ports = read_ports(&f.roots());
        let p = ports.iter().find(|p| p.name == "ttyUSB0").unwrap();
        assert_eq!(p.kind(), "usb-serial");
        assert_eq!(p.driver.as_deref(), Some("pl2303"));
        assert_eq!(p.identity, "usb:067b:23a3:BGA5b2A8J14");
        assert!(p.identity_unique);
        let u = p.usb.as_ref().unwrap();
        assert_eq!(u.location, "1-6.1");
        assert_eq!(u.interface.as_deref(), Some("1-6.1:1.0"));
        assert_eq!(u.product.as_deref(), Some("USB-Serial Controller"));
        assert_eq!(p.by_id, ["/dev/serial/by-id/usb-Prolific_BGA5b2A8J14-if00-port0"]);
        assert_eq!(p.by_path.len(), 1);
        assert_eq!(p.uart_type, None);
    }

    #[test]
    fn a_cdc_acm_board_without_a_serial_is_named_by_its_socket() {
        let f = bench();
        let ports = read_ports(&f.roots());
        let p = ports.iter().find(|p| p.name == "ttyACM0").unwrap();
        assert_eq!(p.kind(), "usb-cdc-acm");
        assert_eq!(p.driver.as_deref(), Some("cdc_acm"));
        assert_eq!(p.identity, "usbloc:2341:0043:1-7");
        assert!(!p.identity_unique);
    }

    #[test]
    fn a_udev_name_outranks_the_socket() {
        let f = bench();
        f.link("dev/serial/by-id/usb-Arduino_Uno-if00", "../../ttyACM0");
        let ports = read_ports(&f.roots());
        let p = ports.iter().find(|p| p.name == "ttyACM0").unwrap();
        assert_eq!(p.identity, "byid:usb-Arduino_Uno-if00");
        assert!(!p.identity_unique);
    }

    #[test]
    fn an_onboard_uart_names_its_real_driver_not_the_serial_core_shim() {
        let f = bench();
        let ports = read_ports(&f.roots());
        let p = ports.iter().find(|p| p.name == "ttyS0").unwrap();
        assert_eq!(p.kind(), "uart");
        assert_eq!(p.driver.as_deref(), Some("serial"));
        assert_eq!(p.uart_type, Some(4));
        assert_eq!(p.identity, "dev:/dev/ttyS0");
        assert!(p.identity_unique, "a fixed UART cannot move, so its node is its identity");
    }

    #[test]
    fn no_sysfs_is_no_ports_not_a_panic() {
        let f = Fixture::new("empty");
        assert!(read_ports(&f.roots()).is_empty());
    }

    #[test]
    fn the_walk_stops_at_the_sysfs_root() {
        // An idVendor ABOVE the sysfs root belongs to whatever holds the tree,
        // not to a port inside it.
        let f = Fixture::new("above");
        f.file("idVendor", "dead");
        f.tty("ttyS4", "platform/uart4");
        f.file("sys/class/tty/ttyS4/type", "4");
        let ports = read_ports(&f.roots());
        assert_eq!(ports.len(), 1);
        assert!(ports[0].usb.is_none());
    }
}
