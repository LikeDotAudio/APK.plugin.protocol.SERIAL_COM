// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! `apkaudio-serial-com` — this machine's serial ports on the bus, and a port
//! opened only when a request names it.
//!
//! What runs in `Plugin-SERIAL_COM`, the container the Discovery Engine raises
//! when it sees a real serial port in sysfs and executes when the last one is
//! unplugged (`DISCOVERY.Engine/SRC/ENGINE/src/serial.rs`). Was `serial_com.py`; the
//! topics, payloads and identities are the ones that script published.
//!
//! # What it does, and all it does
//!
//! Every `interval_s` it reads the ports out of sysfs ([`sysfs`]) and puts them
//! on the bus, retained, QoS 1:
//!
//! ```text
//! APK.audio/System/Protocols/serial_com/incoming/ports       ← the inventory
//! APK.audio/System/Protocols/serial_com/incoming/port/{id}   ← one per port
//! APK.audio/System/Protocols/serial_com/incoming/state       ← listening | unavailable
//! ```
//!
//! A port that is unplugged has its `port/{id}` topic ERASED (zero-length,
//! retained), so the tree only ever describes what is plugged in now — the
//! kernel removes the sysfs node the moment the cable comes out, so absence on
//! the next read is proof, not silence. Nothing is said twice: a document goes
//! out when it changes, and all of them again after every (re)connect, because
//! a broker that lost its retained store lost the tree too.
//!
//! `state = listening` is said on connect, with `Agent/state`, `detail` and
//! `interface` beside it, through `apkaudio_contracts::agent_state::AgentReport`
//! (its words are `AGENT_STATES`; a free-text `online` is not one of them —
//! RP-10). `unavailable` is the runner's last will
//! (`apk-plugin-runner`), which also owns `incoming/api`, the config, the self
//! test and the telemetry.
//!
//! # What it does on request, and never on sight: open a port
//!
//! Opening a tty raises DTR, and DTR is the reset line of every Arduino-shaped
//! board on a bench. So the watch loop above never opens anything; a port is
//! opened only by [`exchange`], for one request on
//! `…/serial_com/outgoing/open` that names it by a stable identity and with
//! settings the request gives or the operator pinned (`APK_SERIAL_SETTINGS`).
//! It is opened with `HUPCL` cleared ([`tty`]), sent to, read until a
//! terminator or the timeout, closed, and the exchange published unretained
//! on `…/serial_com/incoming/exchange`. No ladder: unknown settings are refused.
//!
//! # Aliases
//!
//! An operator names an adapter in the aliases file (`aliases_file`), one
//! `[port:<identity>]` section per adapter. It is read again on every pass, not
//! compiled in, because it is edited while this runs; its keys named in
//! `decoration_keys` ride along in that port's document.

pub mod exchange;
pub mod self_test;
pub mod sysfs;
pub mod tty;

use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use sysfs::{Port, Roots};

/// The module token — bus spelling, `[section]` in `config.ini`, compose
/// service and the engine's launcher key alike.
pub const TOKEN: &str = "serial_com";

/// This crate's `config.ini`, compiled in — the same text the runner publishes.
const CONFIG_INI: &str = include_str!("../config.ini");

/// Everything tunable, from `config.ini`'s `[serial_com]` section with the
/// environment on top. Read once at start; the aliases FILE it names is what
/// is re-read.
#[derive(Debug, Clone)]
pub struct Settings {
    pub interval: Duration,
    pub roots: Roots,
    pub aliases_file: PathBuf,
    /// The `[port:*]` keys that are published with a port. Named in config so
    /// the aliases file can grow a key without this crate learning its name.
    pub decoration_keys: Vec<String>,
    /// The operator's line-settings pins, `APK_SERIAL_SETTINGS`'s shape
    /// (`key=baud framing [flow]`, comma-separated). Empty: no port is pinned,
    /// and a request must carry its own settings.
    pub serial_settings: String,
    /// How long an exchange may listen, and how much it keeps.
    pub limits: exchange::Limits,
}

impl Settings {
    /// `APK_PLUGIN_CONFIG` names a file that replaces the compiled-in
    /// `config.ini` — the runner's own override, honoured here so the file the
    /// runner publishes is the file this agent obeys.
    pub fn load() -> Result<Self, String> {
        let text = match std::env::var("APK_PLUGIN_CONFIG") {
            Ok(path) => std::fs::read_to_string(&path).unwrap_or_else(|e| {
                apk_plugin_runner::elog!(error, "🛑 [{TOKEN}] APK_PLUGIN_CONFIG={path} did not read ({e}); using the compiled-in config.ini");
                CONFIG_INI.to_string()
            }),
            Err(_) => CONFIG_INI.to_string(),
        };
        Self::from_ini(&text, |name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()))
    }

    /// The same, from given text and a given environment — so a test can say both.
    pub fn from_ini(text: &str, env: impl Fn(&str) -> Option<String>) -> Result<Self, String> {
        let config = apk_plugin_runner::ini_to_json(text);
        let section = config
            .get(TOKEN)
            .and_then(Value::as_object)
            .ok_or_else(|| format!("config.ini has no [{TOKEN}] section"))?;
        let key = |name: &str| -> Result<String, String> {
            section
                .get(name)
                .and_then(Value::as_str)
                .map(str::to_string)
                .ok_or_else(|| format!("config.ini [{TOKEN}] has no `{name}`"))
        };
        // The environment names are serial_com.py's, so a compose file or a
        // bench shell that set them keeps working.
        let setting = |env_name: &str, name: &str| env(env_name).map(Ok).unwrap_or_else(|| key(name));

        let seconds: f64 = key("interval_s")?
            .parse()
            .map_err(|e| format!("config.ini [{TOKEN}] interval_s: {e}"))?;
        if !(seconds.is_finite() && seconds > 0.0) {
            return Err(format!("config.ini [{TOKEN}] interval_s must be above zero, not {seconds}"));
        }
        // In the order the keys are documented, so a missing one is named first.
        let roots = Roots {
            sys: setting("APK_SYSFS_ROOT", "sysfs_root")?.into(),
            dev: setting("APK_DEV_ROOT", "dev_root")?.into(),
        };
        let aliases_file: PathBuf = setting("APK_SERIAL_ALIASES", "aliases_file")?.into();
        let decoration_keys = key("decoration_keys")?
            .split(',')
            .map(|k| k.trim().to_string())
            .filter(|k| !k.is_empty())
            .collect();
        // The name PLUGIN.VISA gave it, so one declaration serves both.
        let serial_settings = setting("APK_SERIAL_SETTINGS", "serial_settings")?;
        let number = |name: &str| -> Result<u64, String> {
            let n: u64 = key(name)?.parse().map_err(|e| format!("config.ini [{TOKEN}] {name}: {e}"))?;
            if n == 0 { Err(format!("config.ini [{TOKEN}] {name} must be above zero")) } else { Ok(n) }
        };
        let limits = exchange::Limits {
            default_timeout: Duration::from_millis(number("exchange_timeout_ms")?),
            max_timeout: Duration::from_millis(number("exchange_timeout_max_ms")?),
            max_bytes: number("exchange_max_bytes")? as usize,
        };
        if limits.default_timeout > limits.max_timeout {
            return Err(format!("config.ini [{TOKEN}] exchange_timeout_ms is above exchange_timeout_max_ms"));
        }
        Ok(Self { interval: Duration::from_secs_f64(seconds), roots, aliases_file, decoration_keys, serial_settings, limits })
    }
}

/// The aliases file as `{identity: {key: value}}`, keeping only the keys named
/// in `decoration_keys`. A missing or unreadable file is no aliases, not an
/// error: the ports are still worth publishing undecorated.
pub fn read_aliases(text: &str, keys: &[String]) -> BTreeMap<String, BTreeMap<String, String>> {
    let Value::Object(sections) = apk_plugin_runner::ini_to_json(text) else {
        return BTreeMap::new();
    };
    sections
        .into_iter()
        .filter_map(|(name, body)| {
            let identity = name.strip_prefix("port:")?.to_string();
            let values = keys
                .iter()
                .filter_map(|k| body.get(k).and_then(Value::as_str).map(|v| (k.clone(), v.to_string())))
                .collect();
            Some((identity, values))
        })
        .collect()
}

/// `serial_com.py`'s topic segment: the four characters MQTT gives meaning to
/// (and the space) become `_`; everything else in an identity is kept, so the
/// topic still reads as the identity it came from.
pub fn topic_segment(key: &str) -> String {
    // Every character the contract's address class refuses becomes `_`
    // (`topics::is_address`: alphanumerics and `. _ : -`), so `module_port`
    // accepts what this returns; the four MQTT characters and the space were
    // the ones that occurred in practice.
    key.chars().map(|c| if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ':' | '-') { c } else { '_' }).collect()
}

/// The mailbox leaves this agent owns beyond the runner's: `incoming/ports`,
/// `incoming/port/{identity}`, `incoming/exchange` and `outgoing/open` — all
/// declared by the contract now (`baremetal_io::LEAF_PORTS`, `LEAF_PORT` via
/// `module_port`, `LEAF_EXCHANGE`, `LEAF_OPEN`; RP-07), and built only by it.
/// The retain flag comes back with each topic; these return the topic, and the
/// publish sites use the flag the contract states for that leaf.
fn incoming(leaf: &str) -> (String, bool) {
    apkaudio_contracts::baremetal_io::module_incoming(TOKEN, leaf).expect("a contract-declared incoming leaf")
}

fn outgoing(leaf: &str) -> String {
    apkaudio_contracts::baremetal_io::module_outgoing(TOKEN, leaf).expect("a contract-declared outgoing leaf").0
}

/// `…/incoming/port/{identity}`, retained, or `None` (said once) when the
/// identity is not a legal address even after [`topic_segment`].
fn port_topic(key: &str) -> Option<String> {
    match apkaudio_contracts::baremetal_io::module_port(TOKEN, &topic_segment(key)) {
        Ok((topic, _retained)) => Some(topic),
        Err(e) => {
            apk_plugin_runner::elog!(warn, "⚠️  [{TOKEN}] port identity {key:?} is not a topic address ({e:?}) — not published");
            None
        }
    }
}

/// One port's retained document. A `BTreeMap` so the keys come out sorted —
/// the order `json.dumps(sort_keys=True)` gave — whatever features the rest of
/// the workspace turns on in `serde_json`.
pub fn port_document(port: &Port, decoration: Option<&BTreeMap<String, String>>, host: &str) -> BTreeMap<String, Value> {
    let mut doc: BTreeMap<String, Value> = BTreeMap::new();
    doc.insert("name".into(), json!(port.name));
    doc.insert("device".into(), json!(port.device));
    doc.insert("driver".into(), json!(port.driver));
    doc.insert("by_id".into(), json!(port.by_id));
    doc.insert("by_path".into(), json!(port.by_path));
    doc.insert("kind".into(), json!(port.kind()));
    match &port.usb {
        Some(u) => {
            doc.insert("vid".into(), json!(u.vid));
            doc.insert("pid".into(), json!(u.pid));
            doc.insert("manufacturer".into(), json!(u.manufacturer));
            doc.insert("product".into(), json!(u.product));
            doc.insert("serial_number".into(), json!(u.serial_number));
            doc.insert("location".into(), json!(u.location));
            doc.insert("interface".into(), json!(u.interface));
        }
        None => {
            doc.insert("uart_type".into(), json!(port.uart_type));
        }
    }
    doc.insert("identity".into(), json!(port.identity));
    doc.insert("identity_unique".into(), json!(port.identity_unique));
    for (k, v) in decoration.into_iter().flatten() {
        doc.insert(k.clone(), json!(v));
    }
    doc.insert("host".into(), json!(host));
    doc
}

/// What has been said, so the next pass says only what changed.
#[derive(Debug, Default)]
pub struct Watcher {
    /// identity → the payload last published for it.
    published: BTreeMap<String, String>,
    /// The last `ports` payload.
    inventory: Option<String>,
}

impl Watcher {
    /// Forget everything said — after a (re)connect, or a publish that did not
    /// go out — so the next pass says it all again.
    pub fn forget(&mut self) {
        self.published.clear();
        self.inventory = None;
    }

    /// The publications this pass owes, as `(topic, payload)`; an empty payload
    /// is the retained erase of an unplugged port. Records them as said.
    pub fn pass(&mut self, documents: &[(String, BTreeMap<String, Value>)], host: &str) -> Vec<(String, Vec<u8>)> {
        let mut out = Vec::new();
        for (key, doc) in documents {
            let payload = Value::Object(doc.clone().into_iter().collect()).to_string();
            if self.published.get(key) != Some(&payload) {
                if !self.published.contains_key(key) {
                    let what = ["alias", "product", "kind"]
                        .iter()
                        .find_map(|k| doc.get(*k).and_then(Value::as_str))
                        .unwrap_or_default();
                    println!("🔌 [{TOKEN}] {} — {what}", doc.get("device").and_then(Value::as_str).unwrap_or(key));
                }
                if let Some(topic) = port_topic(key) {
                    out.push((topic, payload.clone().into_bytes()));
                }
                self.published.insert(key.clone(), payload);
            }
        }
        let gone: Vec<String> =
            self.published.keys().filter(|k| !documents.iter().any(|(d, _)| d == *k)).cloned().collect();
        for key in gone {
            println!("🔌 [{TOKEN}] unplugged: {key}");
            if let Some(topic) = port_topic(&key) {
                out.push((topic, Vec::new()));
            }
            self.published.remove(&key);
        }

        let lines: Vec<Value> = documents
            .iter()
            .map(|(key, doc)| {
                let field = |k: &str| doc.get(k).cloned().unwrap_or(Value::Null);
                let line: BTreeMap<&str, Value> = BTreeMap::from([
                    ("identity", json!(key)),
                    ("device", field("device")),
                    ("kind", field("kind")),
                    ("alias", field("alias")),
                    ("product", field("product")),
                ]);
                json!(line)
            })
            .collect();
        let inventory: BTreeMap<&str, Value> =
            BTreeMap::from([("host", json!(host)), ("count", json!(documents.len())), ("ports", json!(lines))]);
        let inventory = json!(inventory).to_string();
        if self.inventory.as_ref() != Some(&inventory) {
            out.push((incoming(apkaudio_contracts::baremetal_io::LEAF_PORTS).0, inventory.clone().into_bytes()));
            self.inventory = Some(inventory);
        }
        out
    }
}

/// Every port now, each with its document — read, decorated, stamped.
pub fn survey(settings: &Settings, host: &str) -> Vec<(String, BTreeMap<String, Value>)> {
    let aliases = std::fs::read_to_string(&settings.aliases_file)
        .map(|text| read_aliases(&text, &settings.decoration_keys))
        .unwrap_or_default();
    sysfs::read_ports(&settings.roots)
        .into_iter()
        .map(|p| {
            let doc = port_document(&p, aliases.get(&p.identity), host);
            (p.identity, doc)
        })
        .collect()
}

/// The machine's name — the same UTS name `socket.gethostname()` returned.
pub fn host_name() -> String {
    std::fs::read_to_string("/proc/sys/kernel/hostname")
        .map(|s| s.trim().to_string())
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "unknown".to_string())
}

/// What this agent says about itself on connect: `listening`, from the
/// contract's `AgentReport`, never a free-text word. Empty only if the token
/// stopped being a segment, which `self_test` would already have failed on.
pub fn agent_state_publications(settings: &Settings) -> Vec<(String, Vec<u8>, bool)> {
    let detail = format!("watching {} every {:?}", settings.roots.sys.display(), settings.interval);
    match apkaudio_contracts::agent_state::AgentReport::listening(TOKEN, &detail).and_then(|r| r.publications()) {
        Ok(entries) => entries,
        Err(e) => {
            apk_plugin_runner::elog!(warn, "⚠️  [{TOKEN}] agent state not publishable: {e:?}");
            Vec::new()
        }
    }
}

/// Blocking agent loop — run on a dedicated thread by the runner.
pub fn run_agent(mqtt_host: &str, mqtt_port: u16) {
    let settings = match Settings::load() {
        Ok(s) => s,
        Err(why) => {
            // Returning is a failure the runner turns into a restart, and a
            // restart will not fix a config — but it is loud, which is the point.
            apk_plugin_runner::elog!(error, "🛑 [{TOKEN}] {why}");
            apk_plugin_runner::loopback::fatal(why);
            return;
        }
    };
    let host = host_name();
    if !settings.aliases_file.is_file() {
        apk_plugin_runner::elog!(warn, "⚠️  [{TOKEN}] no aliases file at {} — ports go out undecorated", settings.aliases_file.display());
    }

    // The runner's session constructor (W02: credentials, keep-alive,
    // capacity). The client id serial_com.py used is kept, so a broker ACL
    // keyed on it still holds.
    let (client, mut connection) = apk_plugin_runner::session::Session::new(TOKEN, "agent")
        .to(mqtt_host, mqtt_port)
        .keep_alive(Duration::from_secs(30))
        .capacity(64)
        .with_client_id(format!("APK_SerialCom_{host}"))
        .connect();

    // REQUESTS: the session thread hands each live `outgoing/open` to one
    // worker, so a slow instrument never stalls the broker session, and two
    // requests never hold ports at once. A full queue is refused, and said.
    let (requests, inbox) = std::sync::mpsc::sync_channel::<Vec<u8>>(8);
    {
        let (client, settings) = (client.clone(), settings.clone());
        std::thread::spawn(move || {
            for payload in inbox {
                let ports = sysfs::read_ports(&settings.roots);
                let doc = exchange::answer(&payload, &ports, &settings.roots.dev, &settings.serial_settings, &settings.limits);
                let (topic, retain) = incoming(exchange::LEAF_EXCHANGE);
                apk_plugin_runner::loopback::published(
                    client.try_publish(topic, rumqttc::QoS::AtLeastOnce, retain, doc.to_string()).is_ok(),
                );
            }
        });
    }

    // The agent's state, in the contract's words (RP-10): `listening` on every
    // (re)connect, on `incoming/state` and `Agent/state` with their retain
    // flags from the contract. The runner's will says `unavailable`.
    let state = agent_state_publications(&settings);

    // The session thread owns "am I connected" and "is this a fresh session";
    // the watch loop reads both. A fresh session means say everything again.
    let connected = Arc::new(AtomicBool::new(false));
    let fresh = Arc::new(AtomicBool::new(false));
    {
        let (connected, fresh, client, state) = (connected.clone(), fresh.clone(), client.clone(), state.clone());
        let (broker_host, broker_port) = (mqtt_host.to_string(), mqtt_port);
        std::thread::spawn(move || {
            let mut backoff = apkaudio_contracts::broker_backoff::Backoff::new();
            for event in connection.iter() {
                if event.is_err() {
                    connected.store(false, Ordering::Relaxed);
                }
                let Some(event) = apkaudio_contracts::broker_backoff::step(TOKEN, &mut backoff, event, |e| {
                    matches!(e, rumqttc::ConnectionError::ConnectionRefused(_))
                }) else {
                    continue;
                };
                match event {
                    rumqttc::Event::Incoming(rumqttc::Packet::ConnAck(_)) => {
                        println!("✅ [{TOKEN}] connected to {broker_host}:{broker_port}");
                        for (topic, payload, retain) in &state {
                            apk_plugin_runner::loopback::published(
                                client.try_publish(topic.clone(), rumqttc::QoS::AtLeastOnce, *retain, payload.clone()).is_ok(),
                            );
                        }
                        let _ = client.try_subscribe(outgoing(exchange::LEAF_OPEN), rumqttc::QoS::AtLeastOnce);
                        fresh.store(true, Ordering::Relaxed);
                        connected.store(true, Ordering::Relaxed);
                    }
                    rumqttc::Event::Incoming(rumqttc::Packet::Publish(p))
                        if p.topic == outgoing(exchange::LEAF_OPEN) && exchange::is_request(p.retain) =>
                    {
                        if requests.try_send(p.payload.to_vec()).is_err() {
                            let body: serde_json::Value = serde_json::from_slice(&p.payload).unwrap_or_default();
                            let refused = json!({"id": body.get("id"), "port": body.get("port"), "ok": false,
                                                 "error": "busy: too many requests waiting; nothing was opened"});
                            let (topic, retain) = incoming(exchange::LEAF_EXCHANGE);
                            apk_plugin_runner::loopback::published(
                                client.try_publish(topic, rumqttc::QoS::AtLeastOnce, retain, refused.to_string()).is_ok(),
                            );
                        }
                    }
                    _ => {}
                }
            }
        });
    }

    println!(
        "🔌 [{TOKEN}] watching {} every {:?}; aliases {}; broker {mqtt_host}:{mqtt_port}",
        settings.roots.sys.display(),
        settings.interval,
        settings.aliases_file.display()
    );
    let mut watcher = Watcher::default();
    loop {
        apk_plugin_runner::tick();
        if fresh.swap(false, Ordering::Relaxed) {
            watcher.forget();
        }
        if connected.load(Ordering::Relaxed) {
            for (topic, payload) in watcher.pass(&survey(&settings, &host), &host) {
                if !apk_plugin_runner::loopback::published(
                    client.try_publish(topic, rumqttc::QoS::AtLeastOnce, true, payload).is_ok(),
                ) {
                    // A full queue: nothing is known to be said, so say it all next pass.
                    watcher.forget();
                    break;
                }
            }
        }
        std::thread::sleep(settings.interval);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The manifest the binary compiles in parses, declares the loopback port
    /// and lists every key of config.ini's [serial_com] as read (ROAD-3478).
    #[test]
    fn the_compiled_in_manifest_parses_and_reads_every_config_key() {
        let manifest = apkaudio_contracts::embedded_manifest!().expect("agent.toml parses");
        assert_eq!(manifest.name, "serial_com");
        assert_eq!(manifest.telemetry_port, 8214);
        let config = apk_plugin_runner::ini_to_json(include_str!("../config.ini"));
        let keys: Vec<&str> = config["serial_com"].as_object().unwrap().keys().map(String::as_str).collect();
        assert_eq!(manifest.unread_config_keys(keys), Some(0), "a [serial_com] key nothing reads");
    }

    const INI: &str = "[serial_com]\ninterval_s = 2\nsysfs_root = /sys\ndev_root = /host-dev\n\
                       aliases_file = /etc/aliases.ini\ndecoration_keys = alias, emoji, baud\n\
                       serial_settings =\nexchange_timeout_ms = 2000\nexchange_timeout_max_ms = 30000\n\
                       exchange_max_bytes = 4096\n";

    fn uart(name: &str) -> Port {
        let mut p = Port {
            name: name.into(),
            device: format!("/dev/{name}"),
            driver: Some("serial".into()),
            by_id: vec![],
            by_path: vec![],
            usb: None,
            uart_type: Some(4),
            identity: String::new(),
            identity_unique: false,
        };
        (p.identity, p.identity_unique) = sysfs::identity(&p);
        p
    }

    fn docs(ports: &[Port]) -> Vec<(String, BTreeMap<String, Value>)> {
        ports.iter().map(|p| (p.identity.clone(), port_document(p, None, "bench"))).collect()
    }

    #[test]
    fn settings_come_from_config_and_the_environment_wins() {
        let s = Settings::from_ini(INI, |_| None).unwrap();
        assert_eq!(s.interval, Duration::from_secs(2));
        assert_eq!(s.roots.dev, PathBuf::from("/host-dev"));
        assert_eq!(s.decoration_keys, ["alias", "emoji", "baud"]);
        assert_eq!(s.serial_settings, "", "no pin unless one is declared");
        assert_eq!(s.limits.default_timeout, Duration::from_secs(2));
        let s = Settings::from_ini(INI, |k| (k == "APK_SYSFS_ROOT").then(|| "/fake/sys".into())).unwrap();
        assert_eq!(s.roots.sys, PathBuf::from("/fake/sys"));
        let s = Settings::from_ini(INI, |k| (k == "APK_SERIAL_SETTINGS").then(|| "*=9600 7E2".into())).unwrap();
        assert_eq!(s.serial_settings, "*=9600 7E2");
    }

    #[test]
    fn a_missing_key_is_said_not_defaulted() {
        let err = Settings::from_ini("[serial_com]\ninterval_s = 2\n", |_| None).unwrap_err();
        assert!(err.contains("sysfs_root"), "{err}");
        assert!(Settings::from_ini("[other]\n", |_| None).is_err());
        assert!(Settings::from_ini(&INI.replace("= 2\n", "= 0\n"), |_| None).is_err());
        assert!(Settings::from_ini(&INI.replace("exchange_max_bytes = 4096", ""), |_| None).is_err());
        assert!(Settings::from_ini(&INI.replace("= 30000", "= 1000"), |_| None).is_err(), "default above the cap");
    }

    /// RP-10: the state said on connect is the contract's `listening`, on the
    /// contract's topics and retain flags — never a free-text `online`.
    #[test]
    fn the_connect_state_is_a_contract_word() {
        let s = Settings::from_ini(INI, |_| None).unwrap();
        let state = agent_state_publications(&s);
        let incoming_state = apkaudio_contracts::baremetal_io::module_incoming(TOKEN, "state").unwrap();
        let said = state.iter().find(|(t, ..)| *t == incoming_state.0).expect("incoming/state is said");
        assert_eq!(said.1, b"listening");
        assert_eq!(said.2, incoming_state.1, "retain flag is the contract's");
        assert!(apkaudio_contracts::agent_state::AgentState::parse("listening").is_some());
        let agent_state = apkaudio_contracts::agent_state::agent_topic(TOKEN, "state").unwrap();
        assert!(state.iter().any(|(t, p, _)| *t == agent_state && p == b"listening"));
        assert!(state.iter().all(|(_, p, _)| p != b"online"));
    }

    #[test]
    fn the_shipped_config_ini_loads() {
        Settings::from_ini(CONFIG_INI, |_| None).expect("config.ini is a complete [serial_com]");
    }

    #[test]
    fn aliases_keep_only_the_decoration_keys() {
        let text = "[mqtt]\nhost = x\n[port:usb:067b:23a3:BGA5]\nalias = DMM - TOP RIGHT\nemoji = 📟\n\
                    connected_seconds = 2391\nbaud = 9600\n";
        let keys: Vec<String> = ["alias", "emoji", "baud"].map(String::from).to_vec();
        let a = read_aliases(text, &keys);
        assert_eq!(a.len(), 1);
        let d = &a["usb:067b:23a3:BGA5"];
        assert_eq!(d["alias"], "DMM - TOP RIGHT");
        assert_eq!(d["baud"], "9600");
        assert!(!d.contains_key("connected_seconds"));
    }

    #[test]
    fn a_topic_segment_keeps_the_identity_readable() {
        assert_eq!(topic_segment("dev:/dev/ttyS0"), "dev:_dev_ttyS0");
        assert_eq!(topic_segment("usb:067b:23a3:A B#+"), "usb:067b:23a3:A_B__");
        assert!(apkaudio_contracts::topics::is_address(&topic_segment("by-id:usb-Prolific(R)_Ctl@if00")));
    }

    /// RP-07: the four mailbox leaves are the contract's, at the spelling and
    /// retain flags this agent always used.
    #[test]
    fn the_mailbox_leaves_are_the_contracts() {
        let base = "APK.audio/System/Protocols/serial_com";
        assert_eq!(incoming(apkaudio_contracts::baremetal_io::LEAF_PORTS), (format!("{base}/incoming/ports"), true));
        assert_eq!(incoming(exchange::LEAF_EXCHANGE), (format!("{base}/incoming/exchange"), false));
        assert_eq!(outgoing(exchange::LEAF_OPEN), format!("{base}/outgoing/open"));
        assert_eq!(port_topic("dev:/dev/ttyS0").unwrap(), format!("{base}/incoming/port/dev:_dev_ttyS0"));
        assert_eq!(exchange::LEAF_EXCHANGE, apkaudio_contracts::baremetal_io::LEAF_EXCHANGE);
        assert_eq!(exchange::LEAF_OPEN, apkaudio_contracts::baremetal_io::LEAF_OPEN);
    }

    #[test]
    fn a_port_document_carries_what_serial_com_py_published() {
        let mut deco = BTreeMap::new();
        deco.insert("alias".to_string(), "Console".to_string());
        let doc = port_document(&uart("ttyS0"), Some(&deco), "bench");
        let keys: Vec<&str> = doc.keys().map(String::as_str).collect();
        assert_eq!(
            keys,
            ["alias", "by_id", "by_path", "device", "driver", "host", "identity", "identity_unique", "kind", "name", "uart_type"]
        );
        assert_eq!(doc["kind"], "uart");
        assert_eq!(doc["uart_type"], 4);
    }

    #[test]
    fn a_pass_says_what_changed_and_erases_what_left() {
        let mut w = Watcher::default();
        let (s0, s4) = (uart("ttyS0"), uart("ttyS4"));

        let first = w.pass(&docs(&[s0.clone(), s4.clone()]), "bench");
        let topics: Vec<&str> = first.iter().map(|(t, _)| t.as_str()).collect();
        assert_eq!(
            topics,
            [
                "APK.audio/System/Protocols/serial_com/incoming/port/dev:_dev_ttyS0",
                "APK.audio/System/Protocols/serial_com/incoming/port/dev:_dev_ttyS4",
                "APK.audio/System/Protocols/serial_com/incoming/ports",
            ]
        );
        let inventory: Value = serde_json::from_slice(&first[2].1).unwrap();
        assert_eq!(inventory["count"], 2);
        assert_eq!(inventory["host"], "bench");
        assert_eq!(inventory["ports"][0]["identity"], "dev:/dev/ttyS0");
        assert_eq!(inventory["ports"][0]["alias"], Value::Null);

        assert!(w.pass(&docs(&[s0.clone(), s4.clone()]), "bench").is_empty(), "nothing changed, nothing said");

        let unplug = w.pass(&docs(std::slice::from_ref(&s0)), "bench");
        assert_eq!(unplug[0].0, "APK.audio/System/Protocols/serial_com/incoming/port/dev:_dev_ttyS4");
        assert!(unplug[0].1.is_empty(), "an unplugged port is erased with a zero-length retained publish");
        assert!(unplug[1].0.ends_with("/incoming/ports"));

        w.forget();
        assert_eq!(w.pass(&docs(&[s0]), "bench").len(), 2, "after a reconnect everything is said again");
    }
}

/// The launcher key is a published fact of the compose file, not a comment:
/// the service the Discovery Engine raises, its `audio.apk.launcher` label and
/// this crate's bus token are one word (audit 2026-10-30 #2).
#[cfg(test)]
mod launcher_key {
    #[test]
    fn the_launcher_key_is_the_service_and_the_token() {
        let compose = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../Docker/docker-compose.yml"))
            .expect("Docker/docker-compose.yml beside SRC/");
        assert!(compose.contains(&format!("\n  {}:\n", super::TOKEN)), "no service named {}", super::TOKEN);
        assert!(
            compose.contains(&format!("audio.apk.launcher: \"{}\"", super::TOKEN)),
            "the service does not publish audio.apk.launcher = {}",
            super::TOKEN
        );
    }
}
