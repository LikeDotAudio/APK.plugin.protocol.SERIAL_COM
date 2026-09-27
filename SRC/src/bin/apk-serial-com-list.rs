// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! `apk-serial-com-list` — what `serial_com.py --list` was: every port, as the
//! documents the plugin would publish, printed and done. No broker, no port
//! opened. A second binary rather than a flag because `apk-serial-com`'s `main`
//! is the runner's.

fn main() {
    let settings = match apkaudio_serial_com::Settings::load() {
        Ok(s) => s,
        Err(why) => {
            eprintln!("🛑 {why}");
            std::process::exit(2);
        }
    };
    let host = apkaudio_serial_com::host_name();
    let ports: Vec<_> = apkaudio_serial_com::survey(&settings, &host).into_iter().map(|(_, doc)| doc).collect();
    println!("{}", serde_json::to_string_pretty(&ports).unwrap_or_default());
}
