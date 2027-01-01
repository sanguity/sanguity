//! The reader as the tests of the wall start it: a link's name says how it behaves. Never shipped.
//!
//! A file `<link>.say` beside the link is written to the parent as it is. Without one the name picks: `env`, `fds` and
//! `limits` and `place` say what the process sees of itself, as a refusal's words, and `job` says the job it was given;
//! `panic` fails; `sleep` starts a process of its own and waits; `leaves` moves to its parent's group and waits; `slow`
//! is up at once and says its words later; `middle` starts the reader `reader` beside it and waits; `outer` runs the
//! reader `env` beside it as a parent does and prints what that says; any other name is the reader itself.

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
    use std::io::{self, Read, Write};
    use std::os::fd::AsFd;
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
            "outer",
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
