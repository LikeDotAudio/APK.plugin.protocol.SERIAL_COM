// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! serial_com's self test — the identity ladder still names a port the way the
//! aliases file keys it, and the host's sysfs is still readable.
//!
//! Owns: the checks THIS crate can make about itself, and nothing about how
//! they are asked for. The contract in `apkaudio_contracts::self_test` owns the
//! two inputs, the withdrawal they perform and the words the answer may carry;
//! this file owns what is actually true.
//!
//! WHAT A CHECK HERE MAY DO
//!
//! At [`Depth::Own`], nothing that leaves the process: the ladder is checked
//! against a port built in memory, the config against the copy compiled in,
//! and the request rules against a port that exists only in memory and a
//! `/dev` root that does not exist — every request it makes is one the rules
//! refuse before any open, and a check that got as far as an open would fail
//! on the missing root, not touch a tty. Reading the host's sysfs is [`Depth::Device`], so a self-depth run
//! records it `skipped` rather than quietly touching the machine.

use apkaudio_contracts::self_test::{Check, Depth, Report};

/// The topic segment this crate owns — the `{proto}` in
/// `APK.audio/System/Protocols/{proto}/…`. It must match the section in
/// `config.ini`, which `config_section_still_names_this_module` asserts.
pub const MODULE: &str = crate::TOKEN;

/// This crate's `config.ini`, baked in at compile time, for the reason PING's
/// self test gives: a check must not depend on the working directory.
const CONFIG_INI: &str = include_str!("../config.ini");

/// Everything this crate can prove about itself at `depth`.
pub fn self_test(depth: Depth) -> Report {
    let mut report = Report::new(MODULE, depth);

    report.record(Check::from_result(
        "landing_spots_build",
        Depth::Own,
        "both inputs and all three readbacks address a legal topic",
        landing_spots(),
    ));
    report.record(Check::from_result(
        "config_section_still_names_this_module",
        Depth::Own,
        "config.ini declares this module under the name the bus knows it by",
        config_declares_module(),
    ));
    report.record(Check::from_result(
        "the_config_is_complete",
        Depth::Own,
        "every key the watcher reads is in config.ini",
        crate::Settings::from_ini(CONFIG_INI, |_| None).map(|_| ()),
    ));
    report.record(Check::from_result(
        "the_identity_ladder_prefers_the_serial_number",
        Depth::Own,
        "an adapter with a serial is keyed by it, so its alias follows it into any socket",
        ladder(),
    ));
    report.record(Check::from_result(
        "a_request_names_its_port_and_its_settings",
        Depth::Own,
        "a tty index and an unpinned port with no settings are refused before anything is opened",
        request_rules(),
    ));
    // Only built when asked for: `record` would file it `skipped` anyway, but
    // the read would still have touched the host to be thrown away.
    report.record(if depth.covers(Depth::Device) {
        Check::from_result(
            "the_host_sysfs_lists_ttys",
            Depth::Device,
            "the configured sysfs root has a class/tty directory to read",
            sysfs_readable(),
        )
    } else {
        Check::skipped("the_host_sysfs_lists_ttys", Depth::Device, "not in this run's depth")
    });

    report
}

fn landing_spots() -> Result<(), String> {
    use apkaudio_contracts::self_test as st;
    st::engage_topic(MODULE).map_err(|e| format!("{e:?}"))?;
    st::run_topic(MODULE).map_err(|e| format!("{e:?}"))?;
    apkaudio_contracts::baremetal_io::module_incoming(MODULE, st::LEAF_RESULT).map_err(|e| format!("{e:?}"))?;
    apkaudio_contracts::baremetal_io::module_incoming(MODULE, st::LEAF_REPORT).map_err(|e| format!("{e:?}"))?;
    apkaudio_contracts::baremetal_io::module_incoming(MODULE, "state").map_err(|e| format!("{e:?}"))?;
    Ok(())
}

/// Does `config.ini` open with `[serial_com]`? A section renamed without its
/// crate puts this agent's configuration on the bus under a name nothing reads.
fn config_declares_module() -> Result<(), String> {
    let wanted = format!("[{MODULE}]");
    if CONFIG_INI.lines().any(|line| line.trim() == wanted) {
        Ok(())
    } else {
        Err(format!("config.ini does not declare {wanted}"))
    }
}

fn ladder() -> Result<(), String> {
    let mut port = crate::sysfs::Port {
        name: "ttyUSB0".into(),
        device: "/dev/ttyUSB0".into(),
        driver: None,
        by_id: vec!["/dev/serial/by-id/usb-x-if00-port0".into()],
        by_path: vec![],
        usb: Some(crate::sysfs::Usb {
            vid: Some("067b".into()),
            pid: Some("23a3".into()),
            serial_number: Some("S1".into()),
            location: "1-6".into(),
            ..Default::default()
        }),
        uart_type: None,
        identity: String::new(),
        identity_unique: false,
    };
    let rung = |p: &crate::sysfs::Port| crate::sysfs::identity(p).0;
    let mut seen = vec![rung(&port)];
    if let Some(u) = port.usb.as_mut() {
        u.serial_number = None;
    }
    seen.push(rung(&port));
    port.by_id.clear();
    seen.push(rung(&port));
    port.usb = None;
    seen.push(rung(&port));
    let wanted = ["usb:067b:23a3:S1", "byid:usb-x-if00-port0", "usbloc:067b:23a3:1-6", "dev:/dev/ttyUSB0"];
    if seen == wanted { Ok(()) } else { Err(format!("the ladder climbed {seen:?}, not {wanted:?}")) }
}

/// The open-on-request rules, against a port that exists only in memory.
/// Nothing here can reach a tty: each request is refused before `talk`.
fn request_rules() -> Result<(), String> {
    let port = crate::sysfs::Port {
        name: "ttyUSB0".into(),
        device: "/dev/ttyUSB0".into(),
        driver: None,
        by_id: vec!["/dev/serial/by-id/usb-self-test-if00-port0".into()],
        by_path: vec![],
        usb: Some(crate::sysfs::Usb { vid: Some("0000".into()), pid: Some("0000".into()), serial_number: Some("SELFTEST".into()), ..Default::default() }),
        uart_type: None,
        identity: "usb:0000:0000:SELFTEST".into(),
        identity_unique: true,
    };
    let limits = crate::exchange::Limits {
        default_timeout: std::time::Duration::from_millis(1),
        max_timeout: std::time::Duration::from_millis(1),
        max_bytes: 1,
    };
    let nowhere = std::path::Path::new("/nonexistent/apk-serial-com-self-test");
    let ask = |request: &str, pins: &str| crate::exchange::answer(request.as_bytes(), std::slice::from_ref(&port), nowhere, pins, &limits);
    let refused_for = |doc: serde_json::Value, why: &str| -> Result<(), String> {
        match doc["error"].as_str() {
            Some(e) if e.contains(why) => Ok(()),
            _ => Err(format!("expected a refusal for `{why}`, got {doc}")),
        }
    };
    refused_for(ask(r#"{"port":"ttyUSB0","send":"*IDN?\n","settings":"9600 7E2"}"#, ""), "tty index")?;
    refused_for(ask(r#"{"port":"SELFTEST","send":"*IDN?\n"}"#, ""), "no settings")?;
    refused_for(ask(r#"{"port":"SELFTEST","send":"*IDN?\n"}"#, "OTHER=9600 7E2"), "no settings")?;
    Ok(())
}

fn sysfs_readable() -> Result<(), String> {
    let settings = crate::Settings::load()?;
    let class = settings.roots.sys.join("class").join("tty");
    std::fs::read_dir(&class).map(|_| ()).map_err(|e| format!("{}: {e}", class.display()))
}

/// The same self test, across a workspace boundary: a depth word in, JSON out.
pub fn self_test_json(depth_word: &str) -> String {
    apkaudio_contracts::self_test::run_as_json(MODULE, depth_word, self_test)
}

#[cfg(test)]
mod tests {
    use super::*;
    use apkaudio_contracts::self_test::Verdict;

    #[test]
    fn the_self_test_passes_against_this_build() {
        let report = self_test(Depth::Own);
        assert_eq!(report.verdict(), Verdict::Pass, "{}", report.headline());
    }

    #[test]
    fn a_self_depth_run_reaches_no_hardware() {
        let report = self_test(Depth::Own);
        for check in report.checks() {
            if check.depth == Depth::Device {
                assert_eq!(check.outcome, apkaudio_contracts::self_test::Outcome::Skipped, "{} ran at self depth", check.name);
            }
        }
    }

    #[test]
    fn the_module_name_is_a_legal_topic_segment() {
        assert!(apkaudio_contracts::topics::is_segment(MODULE));
        assert_eq!(landing_spots(), Ok(()));
    }

    #[test]
    fn the_json_door_answers_what_the_typed_one_does() {
        let typed = self_test(Depth::Own);
        let parsed = apkaudio_contracts::self_test::Report::from_json(&self_test_json("self"))
            .expect("the door emits a report this crate can read back");
        assert_eq!(parsed.verdict(), typed.verdict());
        assert_eq!(parsed.counts(), typed.counts());
    }
}
