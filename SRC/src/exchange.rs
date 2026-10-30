// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! Talking to one port, because somebody asked — never on sight.
//!
//! ```text
//! APK.audio/System/Protocols/serial_com/outgoing/open      ← a request (not retained)
//! APK.audio/System/Protocols/serial_com/incoming/exchange  → what was sent and heard (not retained)
//! ```
//!
//! A request is one JSON object:
//!
//! ```json
//! {"port": "usb-Prolific_Technology_Inc._USB-Serial_Controller_BGA5b2A8J14-if00-port0",
//!  "send": "*IDN?\n", "settings": "9600 7E2", "terminator": "\n",
//!  "timeout_ms": 2000, "dtr": true, "rts": true, "id": "anything, echoed"}
//! ```
//!
//! Only `port` and `send` are required. The answer is published whether the
//! exchange happened or was refused, so the asker always learns why.
//!
//! THE RULES, EACH ONE A REFUSAL RATHER THAN A GUESS
//!
//! - **The port is named by what it is, not where it landed.** A by-id name,
//!   the adapter's USB serial, or its published identity
//!   (`usb:<vid>:<pid>:<serial>`, `byid:…`, `usbloc:…`). A `ttyUSB3` index is
//!   refused: it is whichever adapter enumerated fourth this boot. The one
//!   `dev:` identity accepted is a fixed UART's, which cannot move
//!   (`identity_unique`).
//! - **No settings, no open.** Settings come from the request or from the
//!   port's `APK_SERIAL_SETTINGS` pin (config `serial_settings`); with
//!   neither, the request is refused. There is no ladder: walking bauds and
//!   framings sends garbage at every wrong rung, and a meter reads garbage as
//!   a command error — four HP 34401A meters beeped until they were switched
//!   off (2026-09-26, PLAN-3329.01).
//! - **One open, one exchange, one close.** [`crate::tty::talk`] clears
//!   `HUPCL` and leaves DTR/RTS as the request says; nothing is held open
//!   between requests.
//! - **The exchange is a sample, not a conclusion.** Published unretained: a
//!   retained answer would hand a reader who arrives later a reply to a
//!   question it never asked. A retained REQUEST is ignored for the mirror
//!   reason — it would re-open the port on every reconnect.

use crate::sysfs::Port;
use crate::tty::{self, Ask, Flow, LineSettings};
use serde_json::{Value, json};
use std::path::Path;
use std::time::Duration;

/// The outgoing leaf a request arrives on.
pub const LEAF_OPEN: &str = "open";
/// The incoming leaf the exchange is published on.
pub const LEAF_EXCHANGE: &str = "exchange";

/// How long and how much, from `config.ini`.
#[derive(Debug, Clone, PartialEq)]
pub struct Limits {
    /// When the request names no `timeout_ms`.
    pub default_timeout: Duration,
    /// A request asking for longer is refused.
    pub max_timeout: Duration,
    /// Reading stops here.
    pub max_bytes: usize,
}

/// Only a live publish is a request; a retained one is a replay.
pub fn is_request(retained: bool) -> bool {
    !retained
}

/// Parse `9600 7E2` or `9600 7E2 rtscts` — `APK_SERIAL_SETTINGS`'s shape, read
/// the way `PLUGIN.VISA`'s `serial_hunter::parse_settings` reads it.
pub fn parse_settings(text: &str) -> Option<LineSettings> {
    let mut words = text.split_whitespace();
    let baud: u32 = words.next()?.parse().ok()?;
    let framing: Vec<char> = words.next()?.to_ascii_uppercase().chars().collect();
    let (bits, parity, stop_bits) = match framing.as_slice() {
        [b @ ('7' | '8'), p @ ('N' | 'E' | 'O'), s @ ('1' | '2')] => (*b as u8 - b'0', *p, *s as u8 - b'0'),
        _ => return None,
    };
    let flow = match words.next().map(|w| w.to_ascii_lowercase()) {
        None => Flow::None,
        Some(w) if w == "none" => Flow::None,
        Some(w) if w == "xonxoff" => Flow::XonXoff,
        Some(w) if w == "rtscts" => Flow::RtsCts,
        Some(_) => return None,
    };
    if words.next().is_some() {
        return None;
    }
    Some(LineSettings { baud, bits, parity, stop_bits, flow })
}

/// The port's pin in `APK_SERIAL_SETTINGS`: comma-separated `key=settings`,
/// the key a USB adapter serial, a bare tty name or `*`; the most specific
/// wins (serial, then name, then `*`). The meaning `PLUGIN.VISA` gave it.
pub fn pinned(spec: &str, port: &Port) -> Option<LineSettings> {
    let serial = port.usb.as_ref().and_then(|u| u.serial_number.as_deref()).unwrap_or("");
    let (mut by_serial, mut by_name, mut by_default) = (None, None, None);
    for entry in spec.split(',') {
        let Some((key, value)) = entry.split_once('=') else { continue };
        let key = key.trim().trim_start_matches("/dev/");
        let Some(settings) = parse_settings(value) else {
            eprintln!("🛑 [{}] APK_SERIAL_SETTINGS: cannot read `{}` — ignored", crate::TOKEN, entry.trim());
            continue;
        };
        if !serial.is_empty() && key == serial {
            by_serial = Some(settings);
        } else if key == port.name {
            by_name = Some(settings);
        } else if key == "*" {
            by_default = Some(settings);
        }
    }
    by_serial.or(by_name).or(by_default)
}

/// The one port `wanted` names by a stable identity, or why not.
pub fn resolve<'a>(ports: &'a [Port], wanted: &str) -> Result<&'a Port, String> {
    let wanted = wanted.trim();
    if wanted.is_empty() {
        return Err("the request names no port".into());
    }
    let bare = wanted.trim_start_matches("/dev/");
    let is_index = ports.iter().any(|p| p.name == bare) || bare.starts_with("tty");
    let fixed_uart = ports.iter().any(|p| p.identity == wanted && p.identity_unique && wanted.starts_with("dev:"));
    if is_index || (wanted.starts_with("dev:") && !fixed_uart) {
        return Err(format!(
            "`{wanted}` is a tty index, not a stable identity — name the port by its by-id name, its adapter serial or its published identity"
        ));
    }
    let by_id = wanted.trim_start_matches("/dev/serial/by-id/").trim_start_matches("byid:");
    let matches: Vec<&Port> = ports
        .iter()
        .filter(|p| {
            p.identity == wanted
                || p.by_id.iter().any(|n| n.rsplit('/').next() == Some(by_id))
                || p.usb.as_ref().and_then(|u| u.serial_number.as_deref()) == Some(wanted)
        })
        .collect();
    match matches.as_slice() {
        [one] => Ok(one),
        [] => Err(format!("no port named `{wanted}` is plugged in")),
        many => Err(format!(
            "`{wanted}` names {} ports ({}) — name one by its by-id name",
            many.len(),
            many.iter().map(|p| p.identity.as_str()).collect::<Vec<_>>().join(", ")
        )),
    }
}

/// A request, read and checked — nothing opened yet.
struct Request {
    port: String,
    ask: Ask,
    settings: Option<LineSettings>,
}

fn read_request(body: &Value, limits: &Limits) -> Result<Request, String> {
    let obj = body.as_object().ok_or("a request is a JSON object")?;
    let port = obj.get("port").and_then(Value::as_str).ok_or("the request names no `port`")?.to_string();
    let send = obj.get("send").and_then(Value::as_str).ok_or("the request has no `send` (a string; may be empty)")?;
    let settings = match obj.get("settings") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) => {
            Some(parse_settings(s).ok_or_else(|| format!("settings `{s}` do not read as `baud framing [flow]` (e.g. `9600 7E2`)"))?)
        }
        Some(other) => return Err(format!("settings must be a string like `9600 7E2`, not {other}")),
    };
    let terminator = match obj.get("terminator") {
        None | Some(Value::Null) => "\n".to_string(),
        Some(Value::String(s)) => s.clone(),
        Some(other) => return Err(format!("terminator must be a string, not {other}")),
    };
    let timeout = match obj.get("timeout_ms") {
        None | Some(Value::Null) => limits.default_timeout,
        Some(v) => Duration::from_millis(v.as_u64().ok_or_else(|| format!("timeout_ms must be a whole number, not {v}"))?),
    };
    if timeout > limits.max_timeout {
        return Err(format!("timeout_ms {} is above exchange_timeout_max_ms {}", timeout.as_millis(), limits.max_timeout.as_millis()));
    }
    let line = |name: &str| -> Result<Option<bool>, String> {
        match obj.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::Bool(b)) => Ok(Some(*b)),
            Some(other) => Err(format!("{name} must be true, false or absent, not {other}")),
        }
    };
    Ok(Request {
        port,
        settings,
        ask: Ask {
            send: send.as_bytes().to_vec(),
            terminator: terminator.into_bytes(),
            timeout,
            max_bytes: limits.max_bytes,
            dtr: line("dtr")?,
            rts: line("rts")?,
        },
    })
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect::<Vec<_>>().join(" ")
}

/// Answer one request: resolve, settle the settings, talk, describe. The
/// returned document is what goes out on `incoming/exchange`, refusals too.
/// `dev_root` is where the port's node is opened (`<dev_root>/<ttyname>` —
/// the host's `/dev`, bound at `/host-dev` in the container).
pub fn answer(payload: &[u8], ports: &[Port], dev_root: &Path, pins: &str, limits: &Limits) -> Value {
    let body: Value = serde_json::from_slice(payload).unwrap_or(Value::Null);
    let mut doc = json!({
        "id": body.get("id").cloned().unwrap_or(Value::Null),
        "port": body.get("port").cloned().unwrap_or(Value::Null),
        "ok": false,
    });
    let refuse = |mut doc: Value, why: String| {
        doc["error"] = json!(why);
        doc
    };
    if body.is_null() {
        return refuse(doc, "the request is not JSON".into());
    }
    let request = match read_request(&body, limits) {
        Ok(r) => r,
        Err(why) => return refuse(doc, why),
    };
    let port = match resolve(ports, &request.port) {
        Ok(p) => p,
        Err(why) => return refuse(doc, why),
    };
    doc["identity"] = json!(port.identity);
    doc["device"] = json!(port.device);
    let (settings, from) = match (request.settings, pinned(pins, port)) {
        (Some(s), _) => (s, "request"),
        (None, Some(s)) => (s, "APK_SERIAL_SETTINGS"),
        (None, None) => {
            return refuse(
                doc,
                format!(
                    "no settings for {} — none in the request and no APK_SERIAL_SETTINGS pin; not guessed (no ladder)",
                    port.identity
                ),
            );
        }
    };
    doc["settings"] = json!(settings.label());
    doc["settings_from"] = json!(from);
    doc["sent"] = json!(String::from_utf8_lossy(&request.ask.send));
    match tty::talk(&dev_root.join(&port.name), &settings, &request.ask) {
        Ok(heard) => {
            println!(
                "🔌 [{}] open on request: {} at {} — {} byte(s) heard{}",
                crate::TOKEN,
                port.identity,
                settings.label(),
                heard.bytes.len(),
                if heard.terminated { "" } else { ", no terminator" }
            );
            doc["ok"] = json!(true);
            doc["received"] = json!(String::from_utf8_lossy(&heard.bytes));
            doc["received_hex"] = json!(hex(&heard.bytes));
            doc["terminated"] = json!(heard.terminated);
            doc["full"] = json!(heard.full);
            doc["elapsed_ms"] = json!(heard.elapsed.as_millis() as u64);
            doc
        }
        Err(why) => {
            eprintln!("🛑 [{}] open on request: {} — {why}", crate::TOKEN, port.identity);
            refuse(doc, why)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sysfs::{Roots, read_ports};
    use std::ffi::{c_char, c_int};
    use std::fs::{self, File};
    use std::io::{ErrorKind, Read, Write};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::{OpenOptionsExt, symlink};
    use std::path::PathBuf;

    unsafe extern "C" {
        fn grantpt(fd: c_int) -> c_int;
        fn unlockpt(fd: c_int) -> c_int;
        fn ptsname_r(fd: c_int, buf: *mut c_char, len: usize) -> c_int;
    }

    /// A pty pair: the master is the test's instrument; the slave is the port.
    struct Pty {
        master: File,
        slave: PathBuf,
    }

    impl Pty {
        fn new() -> Self {
            const O_NOCTTY: i32 = 0o400;
            const O_NONBLOCK: i32 = 0o4000;
            let master = fs::OpenOptions::new()
                .read(true)
                .write(true)
                .custom_flags(O_NOCTTY | O_NONBLOCK)
                .open("/dev/ptmx")
                .expect("/dev/ptmx");
            let fd = master.as_raw_fd();
            let mut buf = [0 as c_char; 128];
            // SAFETY: valid master fd; buf is writable for its length.
            unsafe {
                assert_eq!(grantpt(fd), 0);
                assert_eq!(unlockpt(fd), 0);
                assert_eq!(ptsname_r(fd, buf.as_mut_ptr(), buf.len()), 0);
            }
            // SAFETY: ptsname_r wrote a NUL-terminated string.
            let name = unsafe { std::ffi::CStr::from_ptr(buf.as_ptr()) }.to_string_lossy().to_string();
            Self { master, slave: PathBuf::from(name) }
        }

        /// What the master can tell about the slave without touching it: never
        /// opened reads as WouldBlock; opened and closed again reads as EIO.
        /// Drains anything written first.
        fn slave_was_opened(&mut self) -> bool {
            let mut buf = [0u8; 256];
            loop {
                match self.master.read(&mut buf) {
                    Ok(_) => continue,
                    Err(e) if e.kind() == ErrorKind::WouldBlock => return false,
                    Err(e) if e.raw_os_error() == Some(5) => return true,
                    Err(e) => panic!("pty master: {e}"),
                }
            }
        }
    }

    /// A one-adapter host: sysfs says `ttyUSB9` is a usb-serial port with
    /// serial `PTY0001`; `/dev/ttyUSB9` is the pty's slave; udev named it.
    struct Bench {
        root: PathBuf,
        pty: Pty,
    }

    const BY_ID: &str = "usb-APK_Test_Meter_PTY0001-if00-port0";

    impl Bench {
        fn new(tag: &str) -> Self {
            let root = std::env::temp_dir().join(format!("apk-serial-com-open-{tag}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            let usb = root.join("sys/devices/usb1/1-9");
            fs::create_dir_all(usb.join("1-9:1.0/ttyUSB9")).unwrap();
            for (f, v) in [("idVendor", "1234"), ("idProduct", "5678"), ("serial", "PTY0001")] {
                fs::write(usb.join(f), format!("{v}\n")).unwrap();
            }
            fs::write(usb.join("1-9:1.0/bInterfaceNumber"), "00\n").unwrap();
            fs::create_dir_all(root.join("sys/class/tty/ttyUSB9")).unwrap();
            symlink(usb.join("1-9:1.0/ttyUSB9"), root.join("sys/class/tty/ttyUSB9/device")).unwrap();
            let pty = Pty::new();
            fs::create_dir_all(root.join("dev/serial/by-id")).unwrap();
            symlink(&pty.slave, root.join("dev/ttyUSB9")).unwrap();
            symlink("../../ttyUSB9", root.join("dev/serial/by-id").join(BY_ID)).unwrap();
            Self { root, pty }
        }
        fn roots(&self) -> Roots {
            Roots { sys: self.root.join("sys"), dev: self.root.join("dev") }
        }
        fn ports(&self) -> Vec<Port> {
            read_ports(&self.roots())
        }
        fn ask(&self, request: Value, pins: &str) -> Value {
            answer(request.to_string().as_bytes(), &self.ports(), &self.roots().dev, pins, &limits())
        }
    }

    impl Drop for Bench {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    fn limits() -> Limits {
        Limits { default_timeout: Duration::from_millis(500), max_timeout: Duration::from_secs(5), max_bytes: 4096 }
    }

    /// The instrument: read one line from the master, answer it, hand the line back.
    fn instrument(master: &File, reply: &'static [u8]) -> std::thread::JoinHandle<Vec<u8>> {
        let mut master = master.try_clone().unwrap();
        std::thread::spawn(move || {
            let mut heard = Vec::new();
            let mut buf = [0u8; 64];
            while !heard.ends_with(b"\n") {
                assert!(tty::wait_readable(master.as_raw_fd(), Duration::from_secs(5)), "the request never reached the instrument");
                match master.read(&mut buf) {
                    Ok(n) => heard.extend_from_slice(&buf[..n]),
                    Err(e) if matches!(e.kind(), ErrorKind::WouldBlock) => {}
                    Err(e) if e.raw_os_error() == Some(5) => {} // not opened yet
                    Err(e) => panic!("instrument read: {e}"),
                }
            }
            master.write_all(reply).unwrap();
            heard
        })
    }

    mod open_on_request {
        use super::*;

        #[test]
        fn a_pty_answers_a_request() {
            let bench = Bench::new("answers");
            let meter = instrument(&bench.pty.master, b"HEWLETT-PACKARD,34401A,0,11-5-3\r\n");
            let doc = bench.ask(json!({"port": BY_ID, "send": "*IDN?\n", "settings": "9600 7E2", "id": 7}), "");
            assert_eq!(meter.join().unwrap(), b"*IDN?\n", "the request was sent as asked");
            assert_eq!(doc["ok"], true, "{doc}");
            assert_eq!(doc["id"], 7);
            assert_eq!(doc["identity"], "usb:1234:5678:PTY0001");
            assert_eq!(doc["device"], "/dev/ttyUSB9");
            assert_eq!(doc["settings"], "9600 7E2 none");
            assert_eq!(doc["settings_from"], "request");
            assert_eq!(doc["received"], "HEWLETT-PACKARD,34401A,0,11-5-3\r\n");
            assert_eq!(doc["terminated"], true);
        }

        #[test]
        fn a_pinned_port_answers_without_settings_in_the_request() {
            let bench = Bench::new("pinned");
            let meter = instrument(&bench.pty.master, b"OK\n");
            let doc = bench.ask(json!({"port": "PTY0001", "send": "*IDN?\n"}), "*=19200 8N1, PTY0001=9600 7E2");
            meter.join().unwrap();
            assert_eq!(doc["ok"], true, "{doc}");
            assert_eq!(doc["settings"], "9600 7E2 none", "the adapter serial outranks `*`");
            assert_eq!(doc["settings_from"], "APK_SERIAL_SETTINGS");
            assert_eq!(doc["received"], "OK\n");
        }

        #[test]
        fn no_request_opens_nothing() {
            let mut bench = Bench::new("nothing");
            // The whole publishing path, twice over, with the pty plugged in.
            let settings = crate::Settings {
                interval: Duration::from_secs(1),
                roots: bench.roots(),
                aliases_file: bench.root.join("no-aliases.ini"),
                decoration_keys: vec![],
                serial_settings: "*=9600 7E2".into(),
                limits: limits(),
            };
            let mut watcher = crate::Watcher::default();
            for _ in 0..2 {
                let docs = crate::survey(&settings, "bench");
                assert_eq!(docs.len(), 1, "the pty is listed");
                watcher.pass(&docs, "bench");
            }
            assert!(!bench.pty.slave_was_opened(), "listing a port opened it");
            assert!(!is_request(true), "a retained request is a replay, not a request");

            // The probe is not blind: one request, and the slave was opened.
            let doc = bench.ask(json!({"port": BY_ID, "send": "", "settings": "9600 8N1", "timeout_ms": 20}), "");
            assert_eq!(doc["ok"], true, "{doc}");
            assert!(bench.pty.slave_was_opened(), "a request opens the port it names");
        }

        #[test]
        fn an_unpinned_port_with_no_settings_is_refused() {
            let mut bench = Bench::new("refused");
            for pins in ["", "ttyUSB3=9600 7E2", "OTHER01=9600 7E2"] {
                let doc = bench.ask(json!({"port": BY_ID, "send": "*IDN?\n"}), pins);
                assert_eq!(doc["ok"], false);
                assert!(doc["error"].as_str().unwrap().contains("no settings"), "{doc}");
            }
            let doc = bench.ask(json!({"port": BY_ID, "send": "*IDN?\n", "settings": "fast 8N1"}), "");
            assert!(doc["error"].as_str().unwrap().contains("do not read"), "{doc}");
            assert!(!bench.pty.slave_was_opened(), "a refused request opened the port");
        }

        #[test]
        fn a_tty_index_is_not_an_identity() {
            let mut bench = Bench::new("index");
            for name in ["ttyUSB9", "/dev/ttyUSB9", "dev:/dev/ttyUSB9", "ttyUSB0"] {
                let doc = bench.ask(json!({"port": name, "send": "*IDN?\n", "settings": "9600 7E2"}), "");
                assert!(doc["error"].as_str().unwrap().contains("tty index"), "{name}: {doc}");
            }
            for name in ["usb:1234:5678:PTY0001", &format!("/dev/serial/by-id/{BY_ID}"), &format!("byid:{BY_ID}")] {
                assert!(resolve(&bench.ports(), name).is_ok(), "{name}");
            }
            assert!(resolve(&bench.ports(), "NOPE").unwrap_err().contains("no port"));
            assert!(!bench.pty.slave_was_opened());
        }

        #[test]
        fn a_request_that_does_not_read_is_refused_and_said() {
            let bench = Bench::new("garbled");
            assert!(answer(b"*IDN?", &bench.ports(), &bench.roots().dev, "", &limits())["error"]
                .as_str()
                .unwrap()
                .contains("not JSON"));
            let doc = bench.ask(json!({"port": BY_ID, "send": "x", "settings": "9600 8N1", "timeout_ms": 60000}), "");
            assert!(doc["error"].as_str().unwrap().contains("exchange_timeout_max_ms"), "{doc}");
            let doc = bench.ask(json!({"port": BY_ID, "settings": "9600 8N1"}), "");
            assert!(doc["error"].as_str().unwrap().contains("send"), "{doc}");
        }

        #[test]
        fn settings_read_the_shape_apk_serial_settings_spells() {
            let s = parse_settings("9600 7E2").unwrap();
            assert_eq!((s.baud, s.bits, s.parity, s.stop_bits, s.flow), (9600, 7, 'E', 2, Flow::None));
            assert_eq!(parse_settings(&s.label()), Some(s));
            assert_eq!(parse_settings("19200 8n1 rtscts").unwrap().flow, Flow::RtsCts);
            for bad in ["", "9600", "fast 8N1", "9600 9N1", "9600 8X1", "9600 8N1 maybe", "9600 8N1 none extra"] {
                assert_eq!(parse_settings(bad), None, "{bad:?}");
            }
        }
    }
}
