//! The reader as the tests of the wall start it: a link's name says how it behaves. Never shipped.
//!
//! A file `<link>.say` beside the link is written to the parent as it is. Without one the name picks: `env`, `fds` and
//! `limits` and `place` say what the process sees of itself, as a refusal's words, and `job` says the job it was given;
//! `panic` fails; `sleep` starts a process of its own and waits; `leaves` moves to its parent's group and waits; `slow`
//! is up at once and says its words later; `middle` starts the reader `reader` beside it and waits; `outer` runs the
//! reader `env` beside it as a parent does and prints what that says; any other name is the reader itself.
//!
//! `given`, `ask`, `deaf` and `hangs` take the job and its files as the reader does, of as many files as `<link>.files`
//! says. `given` says what each descriptor is; `ask` asks the questions in `<link>.ask` for parts and says the answers;
//! `deaf` asks for much and takes nothing; `hangs` sends half a question and closes the way to ask, and `drops` closes it
//! with an answer on its way. `later` is up at once and says its words two seconds later.

use std::process::ExitCode;

#[cfg(not(all(target_os = "linux", feature = "server")))]
fn main() -> ExitCode {
    ExitCode::FAILURE
}

#[cfg(all(target_os = "linux", feature = "server"))]
fn main() -> ExitCode {
    linux::main()
}

#[cfg(all(target_os = "linux", feature = "server"))]
mod linux {
    use std::fs::File;
    use std::io::{self, IoSliceMut, Read, Seek, Write};
    use std::mem::MaybeUninit;
    use std::os::fd::{AsFd, OwnedFd};
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::net::UnixStream;
    use std::path::{Path, PathBuf};
    use std::process::{Command, ExitCode, Stdio};
    use std::time::Duration;

    use pycompat::date::{Date, DateTime, Offset};
    use records::Edition;
    use records::import::registry::Given;
    use records::import::{Ask, Limits};
    use records::wall::child::{confine, quiet_panics, serve_child};
    use records::wall::frame::{Kind, head};
    use records::wall::{Job, WallError, WallLimits, run};
    use rustix::fs::{SealFlags, fcntl_get_seals};
    use rustix::net::{RecvAncillaryBuffer, RecvAncillaryMessage, RecvFlags, recvmsg};

    const WAIT: Duration = Duration::from_secs(30);

    fn parent() -> io::Result<UnixStream> {
        Ok(UnixStream::from(io::stdin().as_fd().try_clone_to_owned()?))
    }

    /// `text` as a refusal's words
    fn report(text: &str) -> io::Result<()> {
        let mut to = parent()?;
        for (kind, body) in [(Kind::Up, ""), (Kind::Text, text), (Kind::Refused, "")] {
            to.write_all(&head(kind, body.len()))?;
            to.write_all(body.as_bytes())?;
        }
        std::thread::sleep(WAIT);
        Ok(())
    }

    fn beside(link: &Path, end: &str) -> PathBuf {
        let mut path = link.as_os_str().to_owned();
        path.push(end);
        PathBuf::from(path)
    }

    fn open_descriptors() -> io::Result<String> {
        let mut numbers = Vec::new();
        for entry in std::fs::read_dir("/proc/self/fd")? {
            numbers.push(entry?.file_name().to_string_lossy().into_owned());
        }
        // the folder being listed is closed by now
        numbers.retain(|n| std::fs::read_link(format!("/proc/self/fd/{n}")).is_ok());
        numbers.sort();
        Ok(numbers.join(" "))
    }

    fn act(link: &Path, name: &str) -> io::Result<()> {
        match name {
            "env" => {
                let names: Vec<String> = std::env::vars_os()
                    .map(|(k, _)| k.to_string_lossy().into_owned())
                    .collect();
                report(&format!("set: {}", names.join(" ")))
            }
            "fds" => report(&open_descriptors()?),
            "limits" => {
                let set = confine(200 << 20, 7, 3);
                let limits = std::fs::read_to_string("/proc/self/limits")?;
                let started = Command::new("/bin/true").status().is_ok();
                report(&format!("set {set}\nstarted {started}\n{limits}"))
            }
            "place" => {
                let at = std::env::current_dir()?;
                let out = std::fs::read_link("/proc/self/fd/1")?;
                let errors = std::fs::read_link("/proc/self/fd/2")?;
                report(&format!(
                    "{}\n{}\n{}",
                    at.display(),
                    out.display(),
                    errors.display()
                ))
            }
            "job" => {
                let mut from = parent()?;
                let mut length = [0; 4];
                from.read_exact(&mut length)?;
                let mut text = String::new();
                from.take(u64::from(u32::from_be_bytes(length)))
                    .read_to_string(&mut text)?;
                report(&text)
            }
            "leaves" => {
                let theirs = rustix::process::getpgid(rustix::process::getppid())?;
                rustix::process::setpgid(None, Some(theirs))?;
                std::fs::write(beside(link, ".pid"), std::process::id().to_string())?;
                std::thread::sleep(WAIT);
                Ok(())
            }
            "slow" => {
                let mut to = parent()?;
                to.write_all(&head(Kind::Up, 0))?;
                std::thread::sleep(Duration::from_secs(4));
                let words = b"late words";
                to.write_all(&head(Kind::Text, words.len()))?;
                to.write_all(words)?;
                to.write_all(&head(Kind::Refused, 0))?;
                std::thread::sleep(WAIT);
                Ok(())
            }
            "outer" => {
                let words = outer(&link.with_file_name("env"))?;
                io::stdout().write_all(words.as_bytes())
            }
            "panic" => {
                quiet_panics();
                assert!(std::env::args().count() == 99, "SECRET words of a file");
                Ok(())
            }
            "given" => {
                let mut said = Vec::new();
                for file in handed(link)? {
                    said.push(what(file)?);
                }
                report(&said.join("\n"))
            }
            "ask" => {
                let mut ask = way_to_ask(link)?;
                let questions = std::fs::read(beside(link, ".ask"))?;
                // all at once: the parent answers them one at a time
                ask.write_all(&questions)?;
                let mut said = String::new();
                for _ in 0..questions.len() / 16 {
                    let mut head = [0; 5];
                    ask.read_exact(&mut head)?;
                    let [status, a, b, c, d] = head;
                    let mut body = vec![0; u32::from_be_bytes([a, b, c, d]) as usize];
                    ask.read_exact(&mut body)?;
                    let text = match body.len() {
                        long if long > 100 => format!("{long} bytes"),
                        _ => String::from_utf8_lossy(&body).into_owned(),
                    };
                    said.push_str(&format!("{status}:{text}\n"));
                }
                report(&said)
            }
            "deaf" => {
                let mut ask = way_to_ask(link)?;
                for _ in 0..8 {
                    ask.write_all(&question(0, 0, 1 << 20))?;
                }
                std::thread::sleep(WAIT);
                Ok(())
            }
            "hangs" => {
                let mut ask = way_to_ask(link)?;
                ask.write_all(&question(0, 0, 1)[..7])?;
                drop(ask);
                std::thread::sleep(Duration::from_secs(2));
                report("closed")
            }
            "drops" => {
                let mut ask = way_to_ask(link)?;
                ask.write_all(&question(0, 0, 1 << 20))?;
                // the answer is larger than the socket holds, so it is still being sent
                std::thread::sleep(Duration::from_millis(300));
                drop(ask);
                std::thread::sleep(Duration::from_secs(2));
                report("closed")
            }
            "later" => {
                let mut to = parent()?;
                to.write_all(&head(Kind::Up, 0))?;
                std::thread::sleep(Duration::from_secs(2));
                let words = b"words";
                to.write_all(&head(Kind::Text, words.len()))?;
                to.write_all(words)?;
                to.write_all(&head(Kind::Refused, 0))?;
                std::thread::sleep(WAIT);
                Ok(())
            }
            "sleep" => {
                let mut own = Command::new("/bin/sleep").arg("30").spawn()?;
                std::fs::write(beside(link, ".pid"), own.id().to_string())?;
                own.wait().map(drop)
            }
            "middle" => {
                let mut reader = Command::new(link.with_file_name("reader"))
                    .arg("read")
                    .stdin(Stdio::inherit())
                    .stdout(Stdio::null())
                    .spawn()?;
                writeln!(io::stdout(), "{}", reader.id())?;
                io::stdout().flush()?;
                reader.wait().map(drop)
            }
            _ => Ok(()),
        }
    }

    /// A part asked for: the file, the place and the length
    fn question(file: u32, at: u64, length: u32) -> [u8; 16] {
        let mut out = [0; 16];
        out[..4].copy_from_slice(&file.to_be_bytes());
        out[4..12].copy_from_slice(&at.to_be_bytes());
        out[12..].copy_from_slice(&length.to_be_bytes());
        out
    }

    /// The descriptors the parent hands over: the job, then how each file comes, nine bytes each, then the descriptors
    fn handed(link: &Path) -> io::Result<Vec<OwnedFd>> {
        let count: usize = std::fs::read_to_string(beside(link, ".files"))?
            .parse()
            .map_err(io::Error::other)?;
        let mut from = parent()?;
        let mut length = [0; 4];
        from.read_exact(&mut length)?;
        let mut text = vec![0; u32::from_be_bytes(length) as usize];
        from.read_exact(&mut text)?;
        let mut table = vec![0; 9 * count];
        from.read_exact(&mut table)?;
        let ways = table.chunks(9);
        let copies = ways.filter(|way| way.first() == Some(&0)).count();
        let wanted = copies + usize::from(copies < count);
        let mut files = Vec::new();
        while files.len() < wanted {
            let mut space = [MaybeUninit::uninit(); rustix::cmsg_space!(ScmRights(253))];
            let mut control = RecvAncillaryBuffer::new(&mut space);
            let mut byte = [0];
            let got = recvmsg(
                &from,
                &mut [IoSliceMut::new(&mut byte)],
                &mut control,
                RecvFlags::CMSG_CLOEXEC,
            )?;
            for message in control.drain() {
                if let RecvAncillaryMessage::ScmRights(fds) = message {
                    files.extend(fds);
                }
            }
            if got.bytes == 0 {
                return Err(io::Error::other("no more descriptors"));
            }
        }
        Ok(files)
    }

    /// The socket the parts are asked over: the last descriptor handed over
    fn way_to_ask(link: &Path) -> io::Result<UnixStream> {
        let last = handed(link)?.pop();
        Ok(UnixStream::from(last.ok_or_else(|| {
            io::Error::other("nothing was handed over")
        })?))
    }

    /// `socket`, or what a file handed over is: its seals, whether it can be changed, and its bytes
    fn what(file: OwnedFd) -> io::Result<String> {
        let mut file = File::from(file);
        if !file.metadata()?.is_file() {
            return Ok("socket".to_owned());
        }
        let seals = fcntl_get_seals(&file)?;
        let all = SealFlags::WRITE | SealFlags::GROW | SealFlags::SHRINK;
        // sealed against change, and nothing to run
        let sealed = seals.contains(all) && file.metadata()?.permissions().mode() & 0o111 == 0;
        file.rewind()?;
        let mut raw = Vec::new();
        file.read_to_end(&mut raw)?;
        let changed = file.write_all(b"x").is_ok()
            || file.set_len(0).is_ok()
            || file.set_len(1 << 20).is_ok();
        let text = String::from_utf8_lossy(&raw);
        Ok(format!("sealed {sealed} changed {changed} {text}"))
    }

    /// What the reader `exe` says to a parent that runs it
    fn outer(exe: &Path) -> io::Result<String> {
        let now = DateTime {
            date: Date {
                year: 2027,
                month: 1,
                day: 1,
            },
            hour: 12,
            minute: 0,
            second: 0,
            micro: 0,
            offset: Some(Offset(0, 0)),
        };
        let job = Job {
            chosen: None,
            given: Given::default(),
            ask: Ask::new(Edition::Server, now),
            lab_list: None,
            limits: Limits::of(Edition::Server),
            names: Vec::new(),
        };
        match run(exe, &job, &[], &WallLimits::default(), &mut |_| {}) {
            Err(WallError::Said(words)) => Ok(words),
            _ => Err(io::Error::other("no words")),
        }
    }

    pub fn main() -> ExitCode {
        let link = PathBuf::from(std::env::args_os().next().unwrap_or_default());
        if let Ok(said) = std::fs::read(beside(&link, ".say")) {
            let sent = parent().and_then(|mut to| to.write_all(&said));
            return if sent.is_ok() {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            };
        }
        let name = link
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default();
        let modes = [
            "env", "fds", "limits", "place", "job", "panic", "sleep", "leaves", "slow", "middle",
            "outer", "given", "ask", "deaf", "hangs", "drops", "later",
        ];
        if !modes.contains(&name) {
            return serve_child();
        }
        match act(&link, name) {
            Ok(()) => ExitCode::SUCCESS,
            Err(_) => ExitCode::FAILURE,
        }
    }
}
