// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! `apk-serial-com` — this machine's serial ports on the bus, as its own
//! container (`Plugin-SERIAL_COM`, raised by the Discovery Engine). No
//! capability, no device node: it reads sysfs and never opens a port.

apk_plugin_runner::main!(token = "serial_com", lib = apkaudio_serial_com, run = [run_agent]);
