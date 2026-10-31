// Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
// MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
//! The one place in this crate a tty is opened — and only ever from
//! [`crate::exchange`], on a request that named the port.
//!
//! WHAT AN OPEN DOES TO THE FAR END, AND WHAT THIS FILE DOES ABOUT IT
//!
//! Linux raises DTR and RTS when a tty is opened (`tty_port_block_til_ready`),
//! and, with `HUPCL` set — the default — drops them again on the last close.
//! DTR is the reset line of every Arduino-shaped board, through a capacitor:
//! it is the EDGE that resets. So [`talk`] clears `HUPCL` in the same
//! `tcsetattr` that sets the line, before anything is written: the lines stay
//! up after the close, and the next open finds them already up — no edge, no
//! reset. The very first open after a plug (or after another program left
//! `HUPCL` set) still raises the line once; that is the kernel's open, and no
//! flag can be passed to `open(2)` to stop it. DTR and RTS are then left alone
//! unless the request names them, in which case they are set as named.
//!
//! THE FFI
//!
//! The termios, ioctl and poll calls, the `struct termios` layout and the
//! `Bnnn`/flag constants all come from the `libc` crate — the same one the
//! engine, the runner and the other plugins already link — so every Linux
//! target libc describes (x86_64, aarch64, arm, riscv64, powerpc, mips, ...)
//! gets its own correct layout. Only non-Linux builds refuse to open a port:
//! the baud table below names Linux-only rates.

use std::time::Duration;

/// Line settings: `9600 7E2`, `19200 8N1 rtscts` — the shape
/// `APK_SERIAL_SETTINGS` spells (see [`crate::exchange::parse_settings`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LineSettings {
    pub baud: u32,
    /// 7 or 8.
    pub bits: u8,
    /// `N`, `E` or `O`.
    pub parity: char,
    /// 1 or 2.
    pub stop_bits: u8,
    pub flow: Flow,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Flow {
    None,
    XonXoff,
    RtsCts,
}

impl LineSettings {
    /// `9600 7E2 none` — read back by `parse_settings`.
    pub fn label(&self) -> String {
        let flow = match self.flow {
            Flow::None => "none",
            Flow::XonXoff => "xonxoff",
            Flow::RtsCts => "rtscts",
        };
        format!("{} {}{}{} {flow}", self.baud, self.bits, self.parity, self.stop_bits)
    }
}

/// One exchange: what to send, when to stop listening, and the modem lines.
#[derive(Debug, Clone)]
pub struct Ask {
    pub send: Vec<u8>,
    /// Stop reading once the reply ends with this. Empty: read until the
    /// timeout or `max_bytes`.
    pub terminator: Vec<u8>,
    pub timeout: Duration,
    pub max_bytes: usize,
    /// `None` leaves the line as the open left it.
    pub dtr: Option<bool>,
    pub rts: Option<bool>,
}

/// What came back.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Heard {
    pub bytes: Vec<u8>,
    /// The terminator arrived.
    pub terminated: bool,
    /// `max_bytes` arrived first.
    pub full: bool,
    pub elapsed: Duration,
}

#[cfg(target_os = "linux")]
mod sys {
    pub use libc::{
        cfsetispeed, cfsetospeed, ioctl, poll, pollfd as PollFd, speed_t, tcflush, tcgetattr, tcsetattr, termios as Termios, BRKINT,
        CLOCAL, CREAD, CRTSCTS, CS7, CS8, CSIZE, CSTOPB, ECHO, ECHONL, HUPCL, ICANON, ICRNL, IEXTEN, IGNBRK, IGNCR, INLCR, INPCK, ISIG,
        ISTRIP, IXANY, IXOFF, IXON, OPOST, O_NOCTTY, O_NONBLOCK, PARENB, PARMRK, PARODD, POLLIN, POLLOUT, TCIOFLUSH, TCSANOW, TIOCEXCL,
        TIOCMBIC, TIOCMBIS, TIOCM_DTR, TIOCM_RTS, VMIN, VTIME,
    };

    /// The `Bnnn` constant for a baud rate; `None` is a rate the kernel's
    /// fixed table does not carry, refused rather than rounded.
    pub fn speed(baud: u32) -> Option<speed_t> {
        use libc::*;
        Some(match baud {
            50 => B50,
            75 => B75,
            110 => B110,
            134 => B134,
            150 => B150,
            200 => B200,
            300 => B300,
            600 => B600,
            1200 => B1200,
            1800 => B1800,
            2400 => B2400,
            4800 => B4800,
            9600 => B9600,
            19200 => B19200,
            38400 => B38400,
            57600 => B57600,
            115200 => B115200,
            230400 => B230400,
            460800 => B460800,
            500000 => B500000,
            576000 => B576000,
            921600 => B921600,
            1000000 => B1000000,
            1152000 => B1152000,
            1500000 => B1500000,
            2000000 => B2000000,
            2500000 => B2500000,
            3000000 => B3000000,
            3500000 => B3500000,
            4000000 => B4000000,
            _ => return None,
        })
    }
}

#[cfg(target_os = "linux")]
pub use imp::{configure, talk, wait_readable};

#[cfg(target_os = "linux")]
mod imp {
    use super::sys::*;
    use super::{Ask, Flow, Heard, LineSettings};
    use std::ffi::c_int;
    use std::io::{ErrorKind, Read, Write};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::OpenOptionsExt;
    use std::path::Path;
    use std::time::{Duration, Instant};

    fn last_error(what: &str) -> String {
        format!("{what}: {}", std::io::Error::last_os_error())
    }

    /// Raw line at `settings`, `HUPCL` cleared, modem lines ignored for
    /// reading (`CLOCAL`), non-blocking reads (`VMIN = VTIME = 0`).
    pub fn configure(t: &mut Termios, settings: &LineSettings) -> Result<(), String> {
        t.c_iflag &= !(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL | IXON | IXOFF | IXANY | INPCK);
        t.c_oflag &= !OPOST;
        t.c_lflag &= !(ECHO | ECHONL | ICANON | ISIG | IEXTEN);
        // HUPCL OFF: the close must not drop DTR (see the file header).
        t.c_cflag &= !(CSIZE | PARENB | PARODD | CSTOPB | CRTSCTS | HUPCL);
        t.c_cflag |= CREAD | CLOCAL;
        t.c_cflag |= match settings.bits {
            7 => CS7,
            8 => CS8,
            other => return Err(format!("{other} data bits is not a framing this plugin speaks (7 or 8)")),
        };
        match settings.parity {
            'N' => {}
            'E' => t.c_cflag |= PARENB,
            'O' => t.c_cflag |= PARENB | PARODD,
            other => return Err(format!("parity `{other}` is not N, E or O")),
        }
        match settings.stop_bits {
            1 => {}
            2 => t.c_cflag |= CSTOPB,
            other => return Err(format!("{other} stop bits is not 1 or 2")),
        }
        match settings.flow {
            Flow::None => {}
            Flow::XonXoff => t.c_iflag |= IXON | IXOFF,
            Flow::RtsCts => t.c_cflag |= CRTSCTS,
        }
        t.c_cc[VMIN] = 0;
        t.c_cc[VTIME] = 0;
        let speed = speed(settings.baud).ok_or_else(|| format!("{} baud is not a rate the kernel's table carries", settings.baud))?;
        // SAFETY: `t` is a valid, exclusively borrowed termios.
        if unsafe { cfsetispeed(t, speed) } != 0 || unsafe { cfsetospeed(t, speed) } != 0 {
            return Err(last_error("cfsetspeed"));
        }
        Ok(())
    }

    /// Wait up to `wait` for `fd` to have `events`; true when it does.
    fn wait_for(fd: c_int, events: i16, wait: Duration) -> bool {
        let mut p = PollFd { fd, events, revents: 0 };
        let ms = wait.as_millis().min(i32::MAX as u128) as c_int;
        // SAFETY: one valid pollfd.
        unsafe { poll(&mut p, 1, ms) > 0 }
    }

    /// Wait up to `wait` for `fd` to be readable (a test's instrument uses it).
    pub fn wait_readable(fd: c_int, wait: Duration) -> bool {
        wait_for(fd, POLLIN, wait)
    }

    fn set_line(fd: c_int, bit: c_int, up: bool, name: &str) -> Result<(), String> {
        let request = if up { TIOCMBIS } else { TIOCMBIC };
        // SAFETY: TIOCMBIS/TIOCMBIC read one int through the pointer.
        if unsafe { ioctl(fd, request, &bit as *const c_int) } != 0 {
            return Err(last_error(&format!("could not set {name} {}", if up { "high" } else { "low" })));
        }
        Ok(())
    }

    /// Open `node`, set it up, send, listen, close. Every failure is a
    /// sentence; the port is closed on every path (the `File` is dropped).
    pub fn talk(node: &Path, settings: &LineSettings, ask: &Ask) -> Result<Heard, String> {
        let port = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(O_NOCTTY | O_NONBLOCK)
            .open(node)
            .map_err(|e| match e.raw_os_error() {
                Some(16) => format!("{}: busy — another program holds it exclusively", node.display()),
                _ => format!("{}: {e}", node.display()),
            })?;
        let fd = port.as_raw_fd();

        // SAFETY: an all-zero termios is a valid value to be overwritten.
        let mut t: Termios = unsafe { std::mem::zeroed() };
        // SAFETY: valid fd, valid out-pointer.
        if unsafe { tcgetattr(fd, &mut t) } != 0 {
            return Err(last_error(&format!("{} is not a tty", node.display())));
        }
        configure(&mut t, settings)?;
        // SAFETY: valid fd and termios.
        if unsafe { tcsetattr(fd, TCSANOW, &t) } != 0 {
            return Err(last_error("tcsetattr"));
        }
        // Nobody else opens it while this exchange runs.
        // SAFETY: TIOCEXCL takes no argument.
        unsafe { ioctl(fd, TIOCEXCL) };
        if let Some(up) = ask.dtr {
            set_line(fd, TIOCM_DTR, up, "DTR")?;
        }
        if let Some(up) = ask.rts {
            set_line(fd, TIOCM_RTS, up, "RTS")?;
        }
        // Whatever the far end said before this request is not its answer.
        // SAFETY: valid fd.
        unsafe { tcflush(fd, TCIOFLUSH) };

        let start = Instant::now();
        let deadline = start + ask.timeout;
        let left = || deadline.saturating_duration_since(Instant::now());
        let mut port = port;
        let mut sent = 0;
        while sent < ask.send.len() {
            match port.write(&ask.send[sent..]) {
                Ok(n) => sent += n,
                Err(e) if e.kind() == ErrorKind::WouldBlock => {
                    if left().is_zero() || !wait_for(fd, POLLOUT, left()) {
                        return Err(format!("timed out after sending {sent} of {} bytes", ask.send.len()));
                    }
                }
                Err(e) if e.kind() == ErrorKind::Interrupted => {}
                Err(e) => return Err(format!("write: {e}")),
            }
        }

        let mut bytes = Vec::new();
        let mut chunk = [0u8; 512];
        let (mut terminated, mut full) = (false, false);
        while !left().is_zero() {
            if !wait_for(fd, POLLIN, left()) {
                break;
            }
            match port.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => {
                    let room = ask.max_bytes.saturating_sub(bytes.len());
                    bytes.extend_from_slice(&chunk[..n.min(room)]);
                    if !ask.terminator.is_empty() && bytes.ends_with(&ask.terminator) {
                        terminated = true;
                        break;
                    }
                    if bytes.len() >= ask.max_bytes {
                        full = true;
                        break;
                    }
                }
                Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::Interrupted) => {}
                Err(e) => return Err(format!("read: {e}")),
            }
        }
        Ok(Heard { bytes, terminated, full, elapsed: start.elapsed() })
        // `port` drops here: closed, with HUPCL off, so DTR stays where it is.
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn open_on_request_configures_raw_7e2_with_hupcl_cleared() {
            // SAFETY: plain data.
            let mut t: Termios = unsafe { std::mem::zeroed() };
            t.c_cflag = HUPCL | CS8 | CRTSCTS;
            t.c_lflag = ICANON | ECHO;
            let s = LineSettings { baud: 9600, bits: 7, parity: 'E', stop_bits: 2, flow: Flow::None };
            configure(&mut t, &s).unwrap();
            assert_eq!(t.c_cflag & HUPCL, 0, "a close must not drop DTR");
            assert_eq!(t.c_cflag & CSIZE, CS7);
            assert_eq!(t.c_cflag & (PARENB | PARODD), PARENB);
            assert_ne!(t.c_cflag & CSTOPB, 0);
            assert_eq!(t.c_cflag & CRTSCTS, 0);
            assert_ne!(t.c_cflag & CLOCAL, 0);
            assert_eq!(t.c_lflag & (ICANON | ECHO), 0);
            assert_eq!((t.c_cc[VMIN], t.c_cc[VTIME]), (0, 0));
        }

        #[test]
        fn open_on_request_refuses_a_rate_it_would_have_to_round() {
            // SAFETY: plain data.
            let mut t: Termios = unsafe { std::mem::zeroed() };
            let s = LineSettings { baud: 9601, bits: 8, parity: 'N', stop_bits: 1, flow: Flow::None };
            assert!(configure(&mut t, &s).unwrap_err().contains("9601"));
        }
    }
}

/// Any other target: no layout is guessed, so no port is opened.
#[cfg(not(target_os = "linux"))]
pub fn talk(_node: &std::path::Path, _settings: &LineSettings, _ask: &Ask) -> Result<Heard, String> {
    Err("this build cannot open a tty: its serial support is Linux-only".into())
}

#[cfg(not(target_os = "linux"))]
pub fn wait_readable(_fd: i32, _wait: Duration) -> bool {
    false
}
