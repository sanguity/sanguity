//! The program `sanguity`: its first word says what it does

// a server runs on Linux alone
#[cfg(target_os = "linux")]
fn main() -> std::process::ExitCode {
    linux::main()
}

#[cfg(not(target_os = "linux"))]
fn main() -> std::process::ExitCode {
    std::process::ExitCode::FAILURE
}

#[cfg(target_os = "linux")]
mod linux {
    use std::ffi::{OsStr, OsString};
    use std::process::ExitCode;

    use server::{Word, cli, ocr, receiver, setup, start, word};

    const USAGE: &str = "usage: sanguity serve | manage | receiver | setup";

    pub fn main() -> ExitCode {
        let mut arguments = std::env::args_os().skip(1);
        let first = arguments.next();
        let Some(word) = first.as_deref().and_then(OsStr::to_str).and_then(word) else {
            eprintln!("{USAGE}");
            return ExitCode::from(2);
        };
        // before any file is opened: the reader starts with nothing of ours
        if word == Word::Read {
            return records::wall::serve_child();
        }
        #[cfg(feature = "hooks")]
        if let Some(file) = server::hooks::file() {
            eprintln!("test hooks are read from {}", file.display());
        }
        let rest: Vec<OsString> = arguments.collect();
        match word {
            Word::Serve => start::serve(&rest),
            Word::Healthz => start::healthz(&rest),
            Word::Manage => cli::main(&rest),
            Word::Receiver => receiver::main(&rest),
            Word::Setup => setup::main(&rest),
            Word::Limit => ocr::program::limit(&rest),
            Word::Read => records::wall::serve_child(),
        }
    }
}
