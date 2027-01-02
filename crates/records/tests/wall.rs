//! The wall: what the reader is held to, and what of its words is taken. Processes are started on 64-bit and x86 Linux
//! alone: the 32-bit ARM tests run under an emulator, which starts no program of its own kind and puts no limit on
//! memory.
//!
//! The processes are the made-up reader, `tests/child/wall_child.rs`.
#![cfg(test)]

#[cfg(all(target_os = "linux", not(target_arch = "arm")))]
mod common;

use records::Edition;
use records::wall::frame::{HEAD, Kind, MAX_BODY, head, parse_head};
use records::wall::{WallError, WallLimits};

#[test]
fn a_frame_says_its_kind_and_length() {
    let kinds = [
        Kind::Up,
        Kind::Found,
        Kind::Wave,
        Kind::WavePiece,
        Kind::Text,
        Kind::Answer,
        Kind::Refused,
        Kind::Over,
        Kind::Crashed,
    ];
    let bytes: std::collections::BTreeSet<u8> = kinds.iter().map(|k| k.byte()).collect();
    assert_eq!(bytes.len(), kinds.len());
    for kind in kinds {
        assert_eq!(parse_head(head(kind, 0)), Some((kind, 0)));
        assert_eq!(parse_head(head(kind, MAX_BODY)), Some((kind, MAX_BODY)));
        assert_eq!(parse_head(head(kind, MAX_BODY + 1)), None);
    }
    for byte in [0_u8, 10, 255] {
        assert_eq!(parse_head([0, 0, 0, 0, byte]), None);
    }
    assert_eq!(HEAD, 5);
}

#[test]
fn the_words_are_todays() {
    let refused = "This file needs more time or memory to read than this server allows.";
    assert_eq!(WallError::Refused.said(Edition::Server), refused);
    assert_eq!(WallError::Late.said(Edition::Server), refused);
    assert_eq!(
        WallError::Refused.said(Edition::Phone),
        "This file needs more time or memory to read than this phone allows."
    );
    let e = Edition::Server;
    let said = [
        (WallError::Said("words".to_owned()), "words"),
        (
            WallError::Busy { imports: true },
            "A file is being read. Try again when it's done.",
        ),
        (
            WallError::Busy { imports: false },
            "Another page is being drawn. Try again.",
        ),
        (WallError::Stopped, "You stopped it."),
        (WallError::GaveWay, "something else is being read"),
        (
            WallError::Crashed { at: String::new() },
            "The importer stopped with an error while reading these files.",
        ),
    ];
    for (error, words) in said {
        assert_eq!(error.said(e), words);
    }
    let limits = WallLimits::default();
    assert_eq!(
        (limits.memory, limits.time.as_secs(), limits.start.as_secs()),
        (1536 << 20, 600, 30)
    );
    assert_eq!(
        (limits.answer_bytes, limits.wave_bytes),
        (128 << 20, 128 << 20)
    );
}

#[cfg(all(target_os = "linux", not(target_arch = "arm")))]
mod process {
    use std::fs::{self, File};
    use std::io::{BufRead, BufReader, Read, Write};
    use std::os::fd::OwnedFd;
    use std::os::unix::net::UnixStream;
    use std::os::unix::process::CommandExt;
    use std::path::{Path, PathBuf};
    use std::process::{Command, Stdio};
    use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
    use std::time::{Duration, Instant};

    use super::common::{canon, recorded};
    use flate2::Compression;
    use flate2::write::GzEncoder;
    use pycompat::date::{Date, DateTime, Offset};
    use pycompat::float_repr;
    use pycompat::json::{self, Int, Key, Object, Options, Value};
    use records::Edition;
    use records::import::registry::{Answer as Direct, Given, read};
    use records::import::{
        Ask, Budget, Choice, Column, Field, Files, Limits, Open, OpenError, SavedLayout, Scan, Stop,
    };
    use records::labs::names::LabNames;
    use records::wall::frame::{Kind, MAX_BODY, head};
    use records::wall::{Answer, Job, Message, WallError, WallLimits, run};
    use records::watch::ecg::unpack;

    const TABLE: &str = include_str!("data/registry.tsv");
    const LABS: &str = "Date,Test,Value,Unit\n2026-03-02,Potassium,4.1,mmol/L\n";

    /// One test starts processes at a time: one of them opens a descriptor every new process is given
    fn alone() -> MutexGuard<'static, ()> {
        static LOCK: Mutex<()> = Mutex::new(());
        LOCK.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// A folder of this test's own, removed as it ends
    struct Folder(PathBuf);

    impl Folder {
        fn new(name: &str) -> Folder {
            let path = std::env::temp_dir().join(format!("wall-{}-{name}", std::process::id()));
            fs::create_dir_all(&path).unwrap();
            Folder(path)
        }

        /// A link of this name to the tests' reader, which behaves by its name
        fn link(&self, name: &str) -> PathBuf {
            let link = self.0.join(name);
            if !link.exists() {
                std::os::unix::fs::symlink(env!("CARGO_BIN_EXE_wall_child"), &link).unwrap();
            }
            link
        }

        fn files(&self, of: &[(&str, &[u8])]) -> Vec<Held> {
            of.iter().map(|(_, raw)| held(raw)).collect()
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            if fs::remove_dir_all(&self.0).is_err() {
                // left in the temporary folder
            }
        }
    }

    fn now() -> DateTime {
        DateTime {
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
        }
    }

    fn job(edition: Edition, names: &[&str]) -> Job {
        Job {
            chosen: None,
            given: Given::default(),
            ask: Ask::new(edition, now()),
            lab_list: None,
            limits: Limits::of(edition),
            names: names.iter().map(|&n| n.to_owned()).collect(),
        }
    }

    type Said = (Result<Answer, WallError>, Vec<Message>);

    /// A file as the parent takes it
    type Held = Arc<dyn Open + Send + Sync>;

    fn held(raw: &[u8]) -> Held {
        Arc::new(Bytes(raw.to_vec()))
    }

    /// `limits` with every file asked for in parts, and with every file handed over as a copy
    fn both(limits: WallLimits) -> [WallLimits; 2] {
        [0, u64::MAX].map(|most| WallLimits {
            copy_file: most,
            copy_all: most,
            ..limits
        })
    }

    fn call(exe: &Path, job: &Job, files: &[Held], limits: &WallLimits) -> Said {
        let mut said = Vec::new();
        let answer = run(exe, job, files, limits, &mut |m| said.push(m));
        (answer, said)
    }

    /// `of` read by the reader itself
    fn reading(folder: &Folder, of: &[(&str, &[u8])], job: &Job, limits: &WallLimits) -> Said {
        call(&folder.link("reader"), job, &folder.files(of), limits)
    }

    fn names<'a>(of: &[(&'a str, &[u8])]) -> Vec<&'a str> {
        of.iter().map(|(name, _)| *name).collect()
    }

    /// The words a reader of this name says of itself
    fn report(folder: &Folder, name: &str) -> String {
        let (answer, _) = call(
            &folder.link(name),
            &job(Edition::Server, &[]),
            &[],
            &WallLimits::default(),
        );
        match answer {
            Err(WallError::Said(words)) => words,
            other => panic!("{other:?}"),
        }
    }

    /// A spreadsheet of `rows` results
    fn sheet(rows: usize) -> Vec<u8> {
        let mut out = b"Date,Test,Value,Unit\n".to_vec();
        for at in 0..rows {
            writeln!(out, "2026-03-02,Test {at},4.1,mmol/L").unwrap();
        }
        out
    }

    fn gone(pid: u32) -> bool {
        let stat = fs::read_to_string(format!("/proc/{pid}/stat")).unwrap_or_default();
        stat.rsplit_once(") ")
            .is_none_or(|(_, rest)| rest.starts_with('Z') || rest.starts_with('X'))
    }

    fn goes(pid: u32) -> bool {
        let until = Instant::now() + Duration::from_secs(10);
        while !gone(pid) && Instant::now() < until {
            std::thread::sleep(Duration::from_millis(20));
        }
        gone(pid)
    }

    #[test]
    fn memory_over_the_limit_is_refused_and_the_parent_lives() {
        let _one = alone();
        let folder = Folder::new("memory");
        let raw = sheet(100_000);
        let of: [(&str, &[u8]); 1] = [("labs.csv", &raw)];
        let job = job(Edition::Server, &names(&of));
        let small = WallLimits {
            memory: 48 << 20,
            ..WallLimits::default()
        };
        let (answer, _) = reading(&folder, &of, &job, &small);
        assert_eq!(answer.map(|_| ()), Err(WallError::Refused));
        let (answer, said) = reading(&folder, &of, &job, &WallLimits::default());
        assert!(answer.is_ok(), "{answer:?}");
        assert_eq!(said, [Message::Found("csv")]);
    }

    #[test]
    fn late_is_killed_with_its_children() {
        let _one = alone();
        let folder = Folder::new("late");
        let link = folder.link("sleep");
        let limits = WallLimits {
            time: Duration::from_secs(2),
            ..WallLimits::default()
        };
        let started = Instant::now();
        let (answer, _) = call(&link, &job(Edition::Server, &[]), &[], &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
        assert!(started.elapsed() < Duration::from_secs(10));
        let own: u32 = fs::read_to_string(folder.0.join("sleep.pid"))
            .unwrap()
            .parse()
            .unwrap();
        assert!(goes(own), "the reader's own process is left");
        // and one that is not up in time
        let limits = WallLimits {
            start: Duration::from_millis(500),
            ..WallLimits::default()
        };
        let (answer, _) = call(&link, &job(Edition::Server, &[]), &[], &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
    }

    #[test]
    fn dies_with_its_parent() {
        let _one = alone();
        let folder = Folder::new("parent");
        folder.link("reader");
        // the test holds the other end and sends nothing: the reader waits for its job
        let (held, given) = UnixStream::pair().unwrap();
        let mut middle = Command::new(folder.link("middle"))
            .stdin(Stdio::from(OwnedFd::from(given)))
            .stdout(Stdio::piped())
            .process_group(0)
            .spawn()
            .unwrap();
        let mut line = String::new();
        BufReader::new(middle.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        let reader: u32 = line.trim_ascii().parse().unwrap();
        std::thread::sleep(Duration::from_secs(1));
        assert!(!gone(reader));
        middle.kill().unwrap();
        middle.wait().unwrap();
        assert!(
            goes(reader),
            "the reader outlived the process that started it"
        );
        drop(held);
    }

    #[test]
    fn environment_is_only_the_list() {
        let _one = alone();
        let folder = Folder::new("env");
        assert!(std::env::var_os("CARGO_MANIFEST_DIR").is_some());
        let said = report(&folder, "env");
        for name in said.split_ascii_whitespace().skip(1) {
            assert_eq!(name, "TZDIR");
        }
        // and of a parent that has both settings of time zones, the one the reader reads
        folder.link("env");
        let out = Command::new(folder.link("outer"))
            .env("TZ", "UTC")
            .env("TZDIR", "/usr/share/zoneinfo")
            .output()
            .unwrap();
        assert_eq!(String::from_utf8_lossy(&out.stdout), "set: TZDIR");
    }

    #[test]
    fn the_reader_runs_at_the_root_and_writes_nowhere() {
        let _one = alone();
        let folder = Folder::new("place");
        assert_eq!(report(&folder, "place"), "/\n/dev/null\n/dev/null");
    }

    #[test]
    fn the_time_to_start_ends_once_the_reader_is_up() {
        let _one = alone();
        let folder = Folder::new("slow");
        let limits = WallLimits {
            start: Duration::from_secs(3),
            ..WallLimits::default()
        };
        let link = folder.link("slow");
        let (answer, _) = call(&link, &job(Edition::Server, &[]), &[], &limits);
        assert_eq!(
            answer.map(|_| ()),
            Err(WallError::Said("late words".to_owned()))
        );
    }

    #[test]
    fn a_reader_in_another_group_is_still_ended() {
        let _one = alone();
        let folder = Folder::new("leaves");
        let limits = WallLimits {
            time: Duration::from_secs(2),
            ..WallLimits::default()
        };
        let started = Instant::now();
        let link = folder.link("leaves");
        let (answer, _) = call(&link, &job(Edition::Server, &[]), &[], &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
        assert!(started.elapsed() < Duration::from_secs(10));
        let own: u32 = fs::read_to_string(folder.0.join("leaves.pid"))
            .unwrap()
            .parse()
            .unwrap();
        assert!(goes(own));
    }

    /// The reader itself, given a job and none of its files: it waits for them with its limits on
    #[test]
    fn the_real_reader_is_held_before_it_reads() {
        let _one = alone();
        let folder = Folder::new("held");
        let of: [(&str, &[u8]); 1] = [("labs.csv", LABS.as_bytes())];
        let limits = WallLimits {
            memory: 900 << 20,
            time: Duration::from_secs(77),
            ..WallLimits::default()
        };
        // the job's text, as the parent writes it
        let job = job(Edition::Server, &names(&of));
        let (answer, _) = call(&folder.link("job"), &job, &folder.files(&of), &limits);
        let Err(WallError::Said(text)) = answer else {
            panic!("{answer:?}");
        };
        let (mut held, given) = UnixStream::pair().unwrap();
        let mut reader = Command::new(folder.link("reader"))
            .arg("read")
            .stdin(Stdio::from(OwnedFd::from(given)))
            .spawn()
            .unwrap();
        held.write_all(&u32::try_from(text.len()).unwrap().to_be_bytes())
            .unwrap();
        held.write_all(text.as_bytes()).unwrap();
        let of_reader = |file: &str| fs::read_to_string(format!("/proc/{}/{file}", reader.id()));
        let limit = |said: &str, name: &str| {
            let line = said.lines().find_map(|l| l.strip_prefix(name));
            let words = line.unwrap_or_default().split_ascii_whitespace();
            words.take(2).collect::<Vec<_>>().join(" ")
        };
        let until = Instant::now() + Duration::from_secs(10);
        while limit(&of_reader("limits").unwrap(), "Max processes") != "0 0"
            && Instant::now() < until
        {
            std::thread::sleep(Duration::from_millis(20));
        }
        // what is put on after the limits is on by now
        std::thread::sleep(Duration::from_millis(200));
        let said = of_reader("limits").unwrap();
        let status = of_reader("status").unwrap();
        let closed = fs::read(format!("/proc/{}/environ", reader.id()));
        reader.kill().unwrap();
        reader.wait().unwrap();
        let both = |n: u64| format!("{n} {n}");
        assert_eq!(limit(&said, "Max address space"), both(900 << 20));
        assert_eq!(limit(&said, "Max cpu time"), both(77));
        // its first three, its one file and four of its own
        assert_eq!(limit(&said, "Max open files"), both(8));
        assert_eq!(limit(&said, "Max processes"), both(0));
        assert_eq!(limit(&said, "Max file size"), both(0));
        assert_eq!(limit(&said, "Max core file size"), both(0));
        assert!(
            status.lines().any(|l| l == "NoNewPrivs:\t1"),
            "it can still gain rights"
        );
        // another process of the same user reads nothing of it; the root user reads all
        if !rustix::process::getuid().is_root() {
            assert!(
                closed.is_err_and(|e| e.kind() == std::io::ErrorKind::PermissionDenied),
                "its memory can be read"
            );
        }
    }

    #[test]
    fn no_other_files_are_open() {
        let _one = alone();
        let folder = Folder::new("fds");
        let of: [(&str, &[u8]); 1] = [("labs.csv", LABS.as_bytes())];
        let held = folder.files(&of);
        let path = folder.0.join("labs.csv");
        fs::write(&path, LABS).unwrap();
        let open = File::open(path).unwrap();
        assert_eq!(report(&folder, "fds"), "0 1 2");
        let job = job(Edition::Server, &names(&of));
        // a descriptor that stays open in a new process, as one the server was started with would
        let left = rustix::io::dup(&open).unwrap();
        let (answer, _) = call(&folder.link("reader"), &job, &held, &WallLimits::default());
        assert!(
            matches!(answer, Err(WallError::Crashed { .. })),
            "{answer:?}"
        );
        drop(left);
        let (answer, _) = call(&folder.link("reader"), &job, &held, &WallLimits::default());
        assert!(answer.is_ok(), "{answer:?}");
    }

    #[test]
    fn the_reader_is_held_to_its_limits() {
        let _one = alone();
        let folder = Folder::new("limits");
        let said = report(&folder, "limits");
        assert!(said.starts_with("set true\n"), "{said}");
        // no process is started, but by the root user, whom no such limit holds
        if !rustix::process::getuid().is_root() {
            assert!(said.contains("started false"), "{said}");
        }
        let limit = |name: &str| {
            let line = said.lines().find_map(|l| l.strip_prefix(name)).unwrap();
            line.split_ascii_whitespace()
                .take(2)
                .collect::<Vec<_>>()
                .join(" ")
        };
        let both = |n: u64| format!("{n} {n}");
        assert_eq!(limit("Max address space"), both(200 << 20));
        assert_eq!(limit("Max cpu time"), both(7));
        assert_eq!(limit("Max open files"), both(6));
        assert_eq!(limit("Max processes"), both(0));
        assert_eq!(limit("Max file size"), both(0));
        assert_eq!(limit("Max core file size"), both(0));
    }

    #[test]
    fn a_panic_is_crashed_and_logs_no_text() {
        let _one = alone();
        let folder = Folder::new("panic");
        let link = folder.link("panic");
        let (answer, _) = call(
            &link,
            &job(Edition::Server, &[]),
            &[],
            &WallLimits::default(),
        );
        let Err(WallError::Crashed { at }) = answer else {
            panic!("{answer:?}");
        };
        assert!(at.contains("wall_child.rs:"), "{at}");
        assert!(!at.contains("SECRET"), "{at}");
        // and it writes nothing of it anywhere
        let (mut held, given) = UnixStream::pair().unwrap();
        let out = Command::new(link)
            .stdin(Stdio::from(OwnedFd::from(given)))
            .output()
            .unwrap();
        assert_eq!((out.stdout, out.stderr), (Vec::new(), Vec::new()));
        let mut sent = Vec::new();
        held.read_to_end(&mut sent).unwrap();
        assert!(!String::from_utf8_lossy(&sent).contains("SECRET"));
    }

    // ---------------------------------------------------------------- the same answers as the registry's own

    /// A file held in memory
    struct Bytes(Vec<u8>);

    impl Open for Bytes {
        fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
            Ok(Box::new(self.0.as_slice()))
        }

        fn size(&self) -> Result<u64, OpenError> {
            u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
        }

        fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
            let from = usize::try_from(at).map_err(|_| OpenError::Unreadable)?;
            let mut rest = self.0.get(from..).unwrap_or_default();
            rest.read(buf).map_err(|_| OpenError::Unreadable)
        }
    }

    /// As the wall gives a value: a decimal written as its number is written is that number
    fn plain(value: &mut Value) {
        match value {
            Value::Decimal(x, text) if **text == *float_repr(*x) => *value = Value::Float(*x),
            Value::Array(items) => items.iter_mut().for_each(plain),
            Value::Object(map) => {
                let keys: Vec<Key> = map.iter().map(|(k, _)| k.clone()).collect();
                for key in keys {
                    if let Some(value) = map.get_mut(key.as_str()) {
                        plain(value);
                    }
                }
            }
            _ => {}
        }
    }

    /// `of` read here and through the wall: the same answer, recordings and names of importers, or the same refusal
    fn same(what: &str, folder: &Folder, of: &[(String, Vec<u8>)], job: &Job) {
        let files = Files::new(
            of.iter()
                .map(|(rel, raw)| {
                    let held: Arc<dyn Open> = Arc::new(Bytes(raw.clone()));
                    (rel.clone(), held)
                })
                .collect(),
        );
        let mut found = Vec::new();
        let direct = read(
            &files,
            job.chosen.as_deref(),
            &job.given,
            &job.ask,
            &mut Budget::new(job.limits),
            &mut |name| found.push(Message::Found(name)),
        );
        let of: Vec<(&str, &[u8])> = of.iter().map(|(n, r)| (n.as_str(), r.as_slice())).collect();
        if let Ok(Direct::Read(done)) = &direct {
            for (key, packed) in &done.waves {
                found.push(Message::Wave {
                    key: key.clone(),
                    packed: packed.clone(),
                });
            }
        }
        for limits in both(WallLimits::default()) {
            let what = &format!("{what}, copies up to {}", limits.copy_file);
            let (walled, said) = reading(folder, &of, job, &limits);
            match &direct {
                Ok(direct) => {
                    let mut wanted = direct.to_value();
                    plain(&mut wanted);
                    let got = walled.unwrap_or_else(|e| panic!("{what}: {e:?}"));
                    assert_eq!(canon::dumps(&got.value), canon::dumps(&wanted), "{what}");
                }
                Err(Stop::Refused(r)) => {
                    let wanted = WallError::Said(r.said(job.ask.edition));
                    let got = walled.map(|_| ()).expect_err(what);
                    assert_eq!(
                        got.said(job.ask.edition),
                        wanted.said(job.ask.edition),
                        "{what}"
                    );
                }
                Err(Stop::Unreadable) => assert!(walled.is_err(), "{what}"),
            }
            assert_eq!(said, found, "{what}");
        }
    }

    fn walk(root: &Path, under: &str, out: &mut Vec<(String, Vec<u8>)>) {
        let mut entries: Vec<_> = fs::read_dir(root)
            .unwrap()
            .map(|e| e.unwrap().path())
            .collect();
        entries.sort();
        for path in entries {
            let name = path.file_name().unwrap().to_string_lossy().into_owned();
            if path.is_dir() {
                walk(&path, &format!("{under}{name}/"), out);
            } else {
                out.push((format!("{under}{name}"), fs::read(&path).unwrap()));
            }
        }
    }

    /// An upload's files by path, with what it is called
    type Upload = (String, Vec<(String, Vec<u8>)>);

    /// Every fixture of an importer, as one upload each
    fn fixtures() -> Vec<Upload> {
        let root = recorded::repository().join("tests/fixtures/importers");
        let mut out = Vec::new();
        for importer in fs::read_dir(root).unwrap() {
            let importer = importer.unwrap().path();
            if !importer.is_dir() {
                continue;
            }
            for upload in fs::read_dir(&importer).unwrap() {
                let upload = upload.unwrap().path();
                let mut files = Vec::new();
                if upload.is_dir() {
                    walk(&upload, "", &mut files);
                } else {
                    let name = upload.file_name().unwrap().to_string_lossy().into_owned();
                    files.push((name, fs::read(&upload).unwrap()));
                }
                out.push((upload.display().to_string(), files));
            }
        }
        out.sort();
        out
    }

    #[test]
    fn every_fixture_is_answered_as_the_registry_answers_it() {
        let _one = alone();
        let folder = Folder::new("fixtures");
        let uploads = fixtures();
        assert!(uploads.len() > 20, "{}", uploads.len());
        for (what, of) in &uploads {
            for edition in [Edition::Server, Edition::Phone] {
                let listed: Vec<&str> = of.iter().map(|(n, _)| n.as_str()).collect();
                let mut job = job(edition, &listed);
                job.ask.cycle = true;
                same(what, &folder, of, &job);
            }
        }
    }

    fn parsed(text: &str) -> Value {
        let options = Options {
            max_depth: 128,
            keep_decimals: false,
        };
        json::read(text, &options).map_or(Value::Null, |read| read.value)
    }

    fn member<'a>(v: &'a Value, key: &str) -> &'a Value {
        match v {
            Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
            _ => &Value::Null,
        }
    }

    fn items(v: &Value) -> &[Value] {
        match v {
            Value::Array(items) => items,
            _ => &[],
        }
    }

    fn str_of(v: &Value) -> &str {
        match v {
            Value::Str(s) => s,
            _ => "",
        }
    }

    fn pairs(v: &Value) -> impl Iterator<Item = (&str, &Value)> {
        let map = match v {
            Value::Object(map) => Some(map),
            _ => None,
        };
        map.into_iter()
            .flat_map(|m| m.iter().map(|(k, v)| (k.as_str(), v)))
    }

    /// An upload and its job, as the registry's table gives it
    fn scenario(s: &Value) -> (Vec<(String, Vec<u8>)>, Job) {
        let listed: Vec<(String, Vec<u8>)> = items(member(s, "files"))
            .iter()
            .filter_map(|f| match items(f) {
                [rel, text] => Some((str_of(rel).to_owned(), str_of(text).as_bytes().to_vec())),
                _ => None,
            })
            .collect();
        let edition = if *member(s, "phone") == Value::Bool(true) {
            Edition::Phone
        } else {
            Edition::Server
        };
        let names: Vec<&str> = listed.iter().map(|(n, _)| n.as_str()).collect();
        let mut job = job(edition, &names);
        job.ask.cycle = *member(s, "cycle") == Value::Bool(true);
        job.given.match_again = *member(s, "again") == Value::Bool(true);
        for (format, choice) in pairs(member(s, "choose")) {
            let choice = Choice::new(choice.clone());
            job.given.choose.insert(format.to_owned(), choice);
        }
        for (rel, zip) in pairs(member(s, "zips")) {
            job.given
                .zips
                .insert(rel.to_owned(), str_of(zip).to_owned());
        }
        job.given.offered = items(member(s, "offered"))
            .iter()
            .map(|v| str_of(v).to_owned())
            .collect();
        for layout in items(member(s, "maps")) {
            let id = match member(layout, "id") {
                Value::Int(Int::Small(id)) => *id,
                _ => 0,
            };
            let columns = pairs(member(layout, "columns"))
                .filter_map(|(at, field)| {
                    let field = Field::ALL.into_iter().find(|f| f.name() == str_of(field))?;
                    Some((field, Column::At(at.parse().ok()?)))
                })
                .collect();
            let created = str_of(member(layout, "created")).to_owned();
            job.given.created.insert(id, created);
            job.ask.saved.push(SavedLayout {
                id,
                headers: items(member(layout, "headers"))
                    .iter()
                    .map(|h| str_of(h).to_owned())
                    .collect(),
                columns,
            });
        }
        if let Value::Str(name) = member(s, "name") {
            job.chosen = Some(name.clone());
        }
        (listed, job)
    }

    #[test]
    fn every_upload_of_the_registrys_table_is_answered_alike() {
        let _one = alone();
        let folder = Folder::new("table");
        let mut count = 0;
        for (line, row) in TABLE.lines().enumerate() {
            let mut columns = row.split('\t');
            if columns.next() != Some("read") {
                continue;
            }
            count += 1;
            let args = parsed(columns.next().unwrap_or_default());
            let (of, job) = scenario(items(&args).first().unwrap());
            same(&format!("line {}", line + 1), &folder, &of, &job);
        }
        assert_eq!(count, 98);
    }

    #[test]
    fn more_than_one_batch_of_files_and_one_frame_of_text() {
        let _one = alone();
        let folder = Folder::new("many");
        // more files than one message carries the descriptors of
        let mut of: Vec<(String, Vec<u8>)> = (0..600)
            .map(|at| (format!("photos/{at}.jpg"), b"x".to_vec()))
            .collect();
        of.push(("labs.csv".to_owned(), sheet(20_000)));
        let listed: Vec<&str> = of.iter().map(|(n, _)| n.as_str()).collect();
        let job_of = job(Edition::Server, &listed);
        same("many files", &folder, &of, &job_of);
        // a refusal's words longer than one frame
        let header = format!("Date,Value,{}\n2026-03-02,1,2\n", "n".repeat(3 << 20));
        let of = vec![("labs.csv".to_owned(), header.into_bytes())];
        let mut job_of = job(Edition::Server, &["labs.csv"]);
        job_of.chosen = Some("csv".to_owned());
        same("long words", &folder, &of, &job_of);
    }

    #[test]
    fn a_recording_comes_in_as_many_pieces_as_it_likes() {
        let _one = alone();
        let folder = Folder::new("pieces");
        let job = job(Edition::Server, &["labs.csv"]);
        let wave = packed("[1,2]");
        let (first, rest) = wave.split_at(7);
        let said = [
            up(),
            frame(Kind::Found, b"apple-health"),
            wave_head(u32::try_from(wave.len()).unwrap(), &key(1)),
            frame(Kind::WavePiece, first),
            frame(Kind::WavePiece, rest),
            frame(Kind::Text, written(&watched(&job)).as_bytes()),
            frame(Kind::Answer, b""),
        ]
        .concat();
        fs::write(folder.0.join("say.say"), said).unwrap();
        let files = folder.files(&[("labs.csv", LABS.as_bytes())]);
        let (answer, got) = call(&folder.link("say"), &job, &files, &WallLimits::default());
        assert!(answer.is_ok(), "{answer:?}");
        let wanted = Message::Wave {
            key: key(1),
            packed: wave,
        };
        assert_eq!(got, [Message::Found("apple-health"), wanted]);
    }

    #[test]
    fn the_reads_own_limit_is_said_as_the_walls_is() {
        let _one = alone();
        let folder = Folder::new("rows");
        let of: [(&str, &[u8]); 1] = [("labs.csv", LABS.as_bytes())];
        let mut job = job(Edition::Server, &names(&of));
        job.limits.rows = 0;
        let (answer, _) = reading(&folder, &of, &job, &WallLimits::default());
        assert_eq!(answer.map(|_| ()), Err(WallError::Refused));
    }

    #[test]
    fn the_list_of_lab_names_is_the_jobs() {
        let _one = alone();
        let folder = Folder::new("list");
        let of = vec![("labs.csv".to_owned(), LABS.as_bytes().to_vec())];
        let list = r#"{"labs": {"Salt of Potash": {"aliases": ["Potassium"]}}}"#;
        let mut job = job(Edition::Server, &["labs.csv"]);
        job.lab_list = Some(list.to_owned());
        job.ask.names = LabNames::read(list).unwrap();
        same("a list of names", &folder, &of, &job);
        let of: [(&str, &[u8]); 1] = [("labs.csv", LABS.as_bytes())];
        let (answer, _) = reading(&folder, &of, &job, &WallLimits::default());
        assert!(written(&answer.unwrap().value).contains("Salt of Potash"));
    }

    #[test]
    fn recordings_are_held_to_their_number_and_their_samples() {
        let _one = alone();
        let folder = Folder::new("many-waves");
        let job = job(Edition::Server, &["labs.csv"]);
        let answer = [
            frame(Kind::Text, written(&watched(&job)).as_bytes()),
            frame(Kind::Answer, b""),
        ]
        .concat();
        let waves = |count: usize, samples: &str| {
            let mut said = up();
            said.extend(frame(Kind::Found, b"apple-health"));
            for at in 0..count {
                let wave = packed_as(&key(at), samples);
                let length = u32::try_from(wave.len()).unwrap();
                said.extend(wave_head(length, &key(at)));
                said.extend(frame(Kind::WavePiece, &wave));
            }
            said.extend_from_slice(&answer);
            said
        };
        let limits = WallLimits::default();
        let got = told(&folder, 0, &waves(100_001, "[1]"), &job, &limits);
        assert_eq!(got.map(|_| ()), Err(WallError::Refused));
        // 60,000,000 samples over all of them
        let longest = format!("[{}0]", "0,".repeat(199_999));
        let got = told(&folder, 1, &waves(301, &longest), &job, &limits);
        assert_eq!(got.map(|_| ()), Err(WallError::Refused));
        let got = told(&folder, 2, &waves(3, &longest), &job, &limits);
        assert!(got.is_ok(), "{got:?}");
    }

    /// The answers that ask for columns to be matched, and that say the records can't be loaded
    #[test]
    fn the_other_answers_are_held_to_what_was_asked() {
        let _one = alone();
        let folder = Folder::new("others");
        let mut plain = job(Edition::Server, &["labs.csv"]);
        plain.ask.saved.push(SavedLayout {
            id: 4,
            headers: ["d", "t", "v"].map(str::to_owned).to_vec(),
            columns: vec![(Field::Date, Column::At(0))],
        });
        let mut again = plain.clone();
        again.given.match_again = true;
        again.chosen = Some("uhc".to_owned());
        let mut unchosen = again.clone();
        unchosen.chosen = None;
        let mut chosen = plain.clone();
        chosen.chosen = Some("csv".to_owned());
        let limits = WallLimits::default();
        let entry = r#"{"headers":["d","t","v"],"lookup_headers":["d","t","v"],"files":{"labs.csv":1},"sample":[["x"]],
            "guess":{"0":{"field":"date","guessed":true}}}"#;
        let columns = |importer: &str, problems: &str, rel: &str, more: &str| {
            format!(
                r#"{{"importer":"{importer}","problems":{problems},"columns":{{"{rel}":{entry}}}{more}}}"#
            )
        };
        let good = columns("csv", "[]", "labs.csv", r#","matched_maps":{"labs.csv":4}"#);
        let problems = r#"{"importer":"csv","problems":["x"]}"#.to_owned();
        let read = written(&honest(&plain));
        let waved = |text: &str| {
            let wave = packed("[1]");
            [
                up(),
                frame(Kind::Found, b"csv"),
                wave_head(u32::try_from(wave.len()).unwrap(), &key(1)),
                frame(Kind::WavePiece, &wave),
                frame(Kind::Text, text.as_bytes()),
                frame(Kind::Answer, b""),
            ]
            .concat()
        };
        for (at, (what, job, said, taken)) in [
            ("columns", &plain, answering(&good), true),
            ("columns again", &again, answering(&good), true),
            (
                "columns of a chosen importer",
                &chosen,
                answering(&good),
                false,
            ),
            (
                "records where columns were to be",
                &unchosen,
                answering(&read),
                false,
            ),
            (
                "records after a recording they don't hold",
                &plain,
                waved(&read),
                false,
            ),
            ("null again", &again, answering("null"), false),
            (
                "null where columns were to be",
                &unchosen,
                answering("null"),
                false,
            ),
            ("records again", &again, answering(&read), false),
            ("problems", &plain, answering(&problems), true),
            (
                "problems after a recording",
                &plain,
                waved(&problems),
                false,
            ),
            ("null after a recording", &plain, waved("null"), false),
            ("columns after a recording", &plain, waved(&good), false),
            (
                "no problems",
                &plain,
                answering(r#"{"importer":"csv","problems":[]}"#),
                false,
            ),
            (
                "another's columns",
                &plain,
                answering(&columns("uhc", "[]", "labs.csv", "")),
                false,
            ),
            (
                "columns with problems",
                &plain,
                answering(&columns("csv", r#"["x"]"#, "labs.csv", "")),
                false,
            ),
            (
                "columns of another file",
                &plain,
                answering(&columns("csv", "[]", "other", "")),
                false,
            ),
            (
                "a layout for another file",
                &plain,
                answering(&columns(
                    "csv",
                    "[]",
                    "labs.csv",
                    r#","matched_maps":{"other":4}"#,
                )),
                false,
            ),
        ]
        .into_iter()
        .enumerate()
        {
            let got = told(&folder, at, &said, job, &limits);
            assert_eq!(got.is_ok(), taken, "{what}: {got:?}");
        }
    }

    #[test]
    fn a_field_is_taken_only_where_the_importer_or_edition_has_it() {
        let _one = alone();
        let folder = Folder::new("flags");
        let limits = WallLimits::default();
        let server = job(Edition::Server, &["labs.csv"]);
        let phone = job(Edition::Phone, &["labs.csv"]);
        let with = |value: Value, name: &str, to: &str| {
            let Value::Object(mut whole) = value else {
                panic!("no object");
            };
            whole.insert(Key::from(name.to_owned()), parsed(to));
            answering(&written(&Value::Object(whole)))
        };
        let cases = [
            (
                "a watch's answer",
                &server,
                with(watched(&server), "check", "[]"),
                true,
            ),
            (
                "dates it never asks",
                &server,
                with(watched(&server), "dates", "{}"),
                false,
            ),
            (
                "a phone's",
                &phone,
                with(honest(&phone), "left", r#"{"labs.csv":"late"}"#),
                true,
            ),
            (
                "a way to leave",
                &phone,
                with(honest(&phone), "left", r#"{"labs.csv":"x"}"#),
                false,
            ),
            (
                "a path never handed",
                &server,
                with(
                    honest(&server),
                    "unread",
                    r#"[["other",["other"],"alone",false]]"#,
                ),
                false,
            ),
        ];
        for (at, (what, job, said, taken)) in cases.into_iter().enumerate() {
            let got = told(&folder, at, &said, job, &limits);
            assert_eq!(got.is_ok(), taken, "{what}: {got:?}");
        }
    }

    #[test]
    fn waves_come_one_at_a_time() {
        let _one = alone();
        let folder = Folder::new("waves");
        let mut of = Vec::new();
        let export = recorded::repository()
            .join("tests/fixtures/importers/apple-health/ecg/apple_health_export");
        walk(&export, "apple_health_export/", &mut of);
        let of: Vec<(&str, &[u8])> = of.iter().map(|(n, r)| (n.as_str(), r.as_slice())).collect();
        let job = job(Edition::Server, &names(&of));
        let (answer, said) = reading(&folder, &of, &job, &WallLimits::default());
        let answer = answer.unwrap_or_else(|e| panic!("{e:?}"));
        assert_eq!(said.first(), Some(&Message::Found("apple-health")));
        let waves: Vec<(&String, &Vec<u8>)> = said
            .iter()
            .filter_map(|m| match m {
                Message::Wave { key, packed } => Some((key, packed)),
                Message::Found(_) => None,
            })
            .collect();
        assert_eq!((waves.len(), said.len()), (3, 4));
        for (key, packed) in waves {
            assert!(key.starts_with("ecg:"), "{key}");
            assert!(unpack(packed, 5_010_000).is_ok_and(|w| w.len() > 100));
        }
        let watch = member(member(&answer.value, "data"), "watch");
        assert!(*member(watch, "ecg_waves") == Value::Object(Object::new()));
        let small = WallLimits {
            wave_bytes: 100,
            ..WallLimits::default()
        };
        let (answer, _) = reading(&folder, &of, &job, &small);
        assert_eq!(answer.map(|_| ()), Err(WallError::Refused));
    }

    // ---------------------------------------------------------------- a reader that says what it never would

    fn frame(kind: Kind, body: &[u8]) -> Vec<u8> {
        let mut out = head(kind, body.len()).to_vec();
        out.extend_from_slice(body);
        out
    }

    fn up() -> Vec<u8> {
        frame(Kind::Up, b"")
    }

    /// Up, the importer the text is of, the text, and that it is the answer
    fn answering(text: &str) -> Vec<u8> {
        let found = match text {
            "null" => None,
            _ if text.contains(r#""importer":"apple-health""#) => Some("apple-health"),
            _ => Some("csv"),
        };
        answering_as(found, text)
    }

    fn answering_as(found: Option<&str>, text: &str) -> Vec<u8> {
        let mut out = up();
        if let Some(name) = found {
            out.extend(frame(Kind::Found, name.as_bytes()));
        }
        out.extend(frame(Kind::Text, text.as_bytes()));
        out.extend(frame(Kind::Answer, b""));
        out
    }

    fn wave_head(length: u32, key: &str) -> Vec<u8> {
        let mut body = length.to_be_bytes().to_vec();
        body.extend_from_slice(&u16::try_from(key.len()).unwrap().to_be_bytes());
        body.extend_from_slice(key.as_bytes());
        frame(Kind::Wave, &body)
    }

    /// A recording's key
    fn key(n: usize) -> String {
        format!("ecg:{n:016x}")
    }

    fn packed(samples: &str) -> Vec<u8> {
        packed_as(&key(1), samples)
    }

    fn packed_as(key: &str, samples: &str) -> Vec<u8> {
        let json = format!(r#"{{"key":"{key}","rate":512,"unit":"µV","samples":{samples}}}"#);
        let mut out = GzEncoder::new(Vec::new(), Compression::default());
        out.write_all(json.as_bytes()).unwrap();
        out.finish().unwrap()
    }

    /// A reader that says `said`, asked to read the job's spreadsheets
    fn told(
        folder: &Folder,
        at: usize,
        said: &[u8],
        job: &Job,
        limits: &WallLimits,
    ) -> Result<Answer, WallError> {
        let name = format!("say{at}");
        fs::write(folder.0.join(format!("{name}.say")), said).unwrap();
        let of: Vec<(&str, &[u8])> = job
            .names
            .iter()
            .map(|n| (n.as_str(), LABS.as_bytes()))
            .collect();
        let files = folder.files(&of);
        call(&folder.link(&name), job, &files, limits).0
    }

    /// The answer of an importer that brings a watch's summary, which recordings come before
    fn watched(job: &Job) -> Value {
        let Value::Object(mut whole) = honest(job) else {
            panic!("no answer");
        };
        let data =
            parsed(r#"{"events":[],"details":{},"labs":[],"costs":[],"watch":{"ecg_waves":{}}}"#);
        whole.insert(
            Key::from("importer".to_owned()),
            parsed(r#""apple-health""#),
        );
        whole.insert(Key::from("data".to_owned()), data);
        whole.insert(Key::from("dates".to_owned()), Value::Null);
        Value::Object(whole)
    }

    #[test]
    fn a_child_that_lies_in_its_frames() {
        let _one = alone();
        let folder = Folder::new("lies");
        let job = job(Edition::Server, &["labs.csv"]);
        let limits = WallLimits {
            answer_bytes: 3 << 20,
            wave_bytes: 3 << 20,
            ..WallLimits::default()
        };
        let text = |t: &str| frame(Kind::Text, t.as_bytes());
        let full = frame(Kind::Text, &vec![b' '; MAX_BODY]);
        let wave = packed("[1,2]");
        let length = u32::try_from(wave.len()).unwrap();
        let (one, two) = (key(1), key(2));
        let whole = [wave_head(length, &one), frame(Kind::WavePiece, &wave)].concat();
        let end = frame(Kind::Answer, b"");
        let mut long = head(Kind::Text, 0).to_vec();
        long[..4].copy_from_slice(&u32::try_from(MAX_BODY + 1).unwrap().to_be_bytes());
        long.extend(vec![b' '; MAX_BODY + 1]);
        let mut cut = [up(), text("null")].concat();
        cut.truncate(cut.len() - 1);
        // most are followed by what would be taken, so that nothing but what is said of them can refuse them
        let none = [text("null"), end.clone()].concat();
        let watch = frame(Kind::Found, b"apple-health");
        let recorded = [watch.clone(), text(&written(&watched(&job))), end.clone()].concat();
        let then = |said: Vec<u8>| [said, none.clone()].concat();
        let and = |said: Vec<u8>| [said, recorded.clone()].concat();
        let piece = frame(Kind::WavePiece, &wave);
        let refused: Vec<(&str, Vec<u8>)> = vec![
            ("nothing", Vec::new()),
            ("cut inside a frame", cut),
            (
                "a kind there isn't",
                then([up(), vec![0, 0, 0, 0, 99]].concat()),
            ),
            ("a body too long", then([up(), long].concat())),
            ("not up first", none.clone()),
            ("found before up", and([watch.clone(), up()].concat())),
            ("a recording before up", and([whole.clone(), up()].concat())),
            (
                "a recording begun before up",
                and([wave_head(length, &one), up(), piece.clone()].concat()),
            ),
            (
                "a refusal of no words",
                [up(), frame(Kind::Refused, b"")].concat(),
            ),
            (
                "a recording longer than it said",
                and([up(), wave_head(length - 1, &one), piece.clone()].concat()),
            ),
            (
                "a piece before up",
                and([wave_head(length, &one), piece.clone(), up()].concat()),
            ),
            ("text before up", [text("null"), up(), end.clone()].concat()),
            ("an end before up", [end.clone(), up()].concat()),
            ("up twice", then([up(), up()].concat())),
            ("up with a body", then(frame(Kind::Up, b"x"))),
            (
                "no such importer",
                then([up(), frame(Kind::Found, b"zz")].concat()),
            ),
            ("found twice", and([up(), watch.clone()].concat())),
            ("an answer of no text", [up(), end.clone()].concat()),
            ("a text of no bytes", then([up(), text("")].concat())),
            (
                "an end with a body",
                [up(), text("null"), frame(Kind::Answer, b"x")].concat(),
            ),
            ("not JSON", answering("{")),
            (
                "not text",
                [up(), frame(Kind::Text, &[0xff]), end.clone()].concat(),
            ),
            (
                "too much text",
                then([up(), full.clone(), full.clone(), full.clone()].concat()),
            ),
            (
                "past a limit",
                then([up(), frame(Kind::Over, b"")].concat()),
            ),
            (
                "a piece of no recording",
                then([up(), piece.clone()].concat()),
            ),
            (
                "text in a recording",
                and([up(), wave_head(length, &one), text(" "), piece.clone()].concat()),
            ),
            (
                "an end in a recording",
                [up(), text("null"), wave_head(length, &one), end.clone()].concat(),
            ),
            (
                "a recording past the limit",
                [up(), wave_head(4 << 20, &one)].concat(),
            ),
            (
                "a recording of nothing",
                and([up(), wave_head(0, &one)].concat()),
            ),
            (
                "a key too long",
                and([up(), wave_head(length, &"k".repeat(300)), piece.clone()].concat()),
            ),
            (
                "a key of nothing",
                and([up(), wave_head(length, ""), piece.clone()].concat()),
            ),
            (
                "a key's length that isn't its own",
                and([
                    up(),
                    frame(
                        Kind::Wave,
                        &[length.to_be_bytes().as_slice(), &[0, 9], b"k"].concat(),
                    ),
                    piece.clone(),
                ]
                .concat()),
            ),
            (
                "a recording begun inside another",
                and([
                    up(),
                    wave_head(length, &two),
                    wave_head(length, &one),
                    piece.clone(),
                ]
                .concat()),
            ),
            (
                "a piece past the recording",
                and([up(), wave_head(1, &one), frame(Kind::WavePiece, b"xx")].concat()),
            ),
            (
                "a piece of no bytes",
                and([
                    up(),
                    wave_head(length, &one),
                    frame(Kind::WavePiece, b""),
                    piece.clone(),
                ]
                .concat()),
            ),
            (
                "not a recording",
                and([up(), wave_head(2, &one), frame(Kind::WavePiece, b"xx")].concat()),
            ),
            (
                "a key twice",
                and([up(), whole.clone(), whole.clone()].concat()),
            ),
            (
                "a recording after the text",
                [
                    up(),
                    watch.clone(),
                    text(&written(&watched(&job))),
                    whole.clone(),
                    end.clone(),
                ]
                .concat(),
            ),
            (
                "a key that is no recording's",
                and([
                    up(),
                    wave_head(
                        u32::try_from(packed_as("ecg:1", "[1]").len()).unwrap(),
                        "ecg:1",
                    ),
                    frame(Kind::WavePiece, &packed_as("ecg:1", "[1]")),
                ]
                .concat()),
            ),
            (
                "a recording under another's key",
                and([up(), wave_head(length, &two), piece.clone()].concat()),
            ),
            (
                "recordings the answer has no place for",
                then([up(), whole.clone()].concat()),
            ),
        ];
        // and what they are followed by is taken
        let taken = [then(up()), and([up(), whole.clone()].concat())];
        for (at, said) in taken.iter().enumerate() {
            let got = told(&folder, 200 + at, said, &job, &limits);
            assert!(got.is_ok(), "{got:?}");
        }
        for (at, (what, said)) in refused.iter().enumerate() {
            let got = told(&folder, at, said, &job, &limits);
            assert_eq!(got.map(|_| ()), Err(WallError::Refused), "{what}");
        }
        let at = refused.len();
        let got = told(&folder, at, &answering("null"), &job, &limits);
        assert!(got.is_ok_and(|a| a.value == Value::Null));
        let said = [up(), text("no "), text("words"), frame(Kind::Refused, b"")].concat();
        let got = told(&folder, at + 1, &said, &job, &limits);
        assert_eq!(got.map(|_| ()), Err(WallError::Said("no words".to_owned())));
        let crashed = |where_: &str| [up(), frame(Kind::Crashed, where_.as_bytes())].concat();
        let places = [
            ("records/src/a.rs:12", "records/src/a.rs:12"),
            ("words of a file", ""),
            ("a b.rs:1", ""),
            ("a.rs:1x", ""),
            ("a.rs", ""),
            (":1", ""),
            ("a.rs:", ""),
            ("a.rs:12345678", ""),
            ("John.Smith/born/1980:1", ""),
        ];
        let fits = format!("{}.rs:1", "a".repeat(75));
        let got = told(&folder, 151, &crashed(&fits), &job, &limits);
        assert_eq!(got.map(|_| ()), Err(WallError::Crashed { at: fits }));
        let long = format!("{}.rs:1", "a".repeat(76));
        let got = told(&folder, 150, &crashed(&long), &job, &limits);
        let unknown = WallError::Crashed { at: String::new() };
        assert_eq!(got.map(|_| ()), Err(unknown));
        for (n, (sent, kept)) in places.into_iter().enumerate() {
            let got = told(&folder, at + 2 + n, &crashed(sent), &job, &limits);
            let wanted = WallError::Crashed {
                at: kept.to_owned(),
            };
            assert_eq!(got.map(|_| ()), Err(wanted), "{sent}");
        }
    }

    /// The answer to one spreadsheet, as the registry gives it
    fn honest(job: &Job) -> Value {
        let held: Arc<dyn Open> = Arc::new(Bytes(LABS.as_bytes().to_vec()));
        let files = Files::new(vec![("labs.csv".to_owned(), held)]);
        let got = read(
            &files,
            None,
            &job.given,
            &job.ask,
            &mut Budget::new(job.limits),
            &mut |_| {},
        );
        got.unwrap().to_value()
    }

    fn written(value: &Value) -> String {
        let style = json::Style {
            ascii: false,
            sort_keys: false,
            compact: true,
        };
        json::write(value, style)
    }

    #[test]
    fn an_answer_is_held_to_what_was_asked() {
        let _one = alone();
        let folder = Folder::new("answers");
        let job = job(Edition::Server, &["labs.csv"]);
        let limits = WallLimits::default();
        let good = written(&honest(&job));
        let got = told(&folder, 0, &answering(&good), &job, &limits);
        assert!(got.is_ok(), "{got:?}");
        let small = WallLimits {
            parsed_bytes: 100,
            ..limits
        };
        let got = told(&folder, 1, &answering(&good), &job, &small);
        assert_eq!(got.map(|_| ()), Err(WallError::Refused));

        // each field of the answer, out of its bounds
        let changed = |name: &str, to: &str| {
            let Value::Object(mut whole) = parsed(&good) else {
                panic!("no object");
            };
            let to = parsed(&format!("[{to}]"));
            let to = items(&to).first().unwrap_or_else(|| panic!("{name}"));
            whole.insert(Key::from(name.to_owned()), to.clone());
            written(&Value::Object(whole))
        };
        let document = r#"{"events":[{"k":"visit","d":"2026-01-01","t":"x","id":"a"}],"details":{"a":{"documents":[
            {"file":"other.pdf","name":"n"}]}},"labs":[],"costs":[]}"#;
        let columns = |file: &str, line: &str| {
            format!(
                r#"{{"importer":"csv","problems":[],"columns":{{"labs.csv":{{"headers":["d","t","v"],"lookup_headers":["d","t","v"],
                "files":{{"{file}":{line}}},"sample":[["x"]],"guess":{{"0":{{"field":"date","guessed":true}}}}}}}}}}"#
            )
        };
        let mut lies: Vec<String> = vec![
            "1".to_owned(),
            "[]".to_owned(),
            "{}".to_owned(),
            changed("importer", r#""zz""#),
            changed("importer", "1"),
            changed("tied", r#"["zz"]"#),
            changed("tied", "{}"),
            changed("problems", r#"["x"]"#),
            changed("cycle", "true"),
            changed("cycle", "0"),
            changed("data", "[]"),
            changed(
                "data",
                r#"{"events":[],"details":{},"labs":[],"costs":[],"watch":{}}"#,
            ),
            changed("data", document),
            changed("data", r#"{"events":1}"#),
            changed("withdrawn", r#"[{"key":1,"what":[]}]"#),
            changed("withdrawn", r#"[{"key":"k","what":[1]}]"#),
            changed("withdrawn", r#"[{"key":"k","what":[],"other":"x"}]"#),
            changed("unread", r#"[["a",["other"],"alone",false]]"#),
            changed("unread", r#"[["other",["labs.csv"],"alone",false]]"#),
            changed("unread", r#"[["labs.csv",["labs.csv"],"sideways",false]]"#),
            changed("unread", r#"[["labs.csv",["labs.csv"],"alone",1]]"#),
            changed("unread", r#"[["labs.csv",["labs.csv"],"alone"]]"#),
            changed("unchecked", r#"["other"]"#),
            changed("unchecked", "[1]"),
            changed("warnings", "[1]"),
            changed("signs", "{}"),
            changed("dates", r#"{"other":{}}"#),
            changed("people", r#"[{"name":1,"born":""}]"#),
            changed("people", r#"[{"name":"n"}]"#),
            changed("check", "[null]"),
            changed("choices", "{}"),
            changed("choice", "{}"),
            changed("scan", "{}"),
            changed(
                "csv_map_used",
                r#"{"other":{"id":1,"headers":[],"columns":{},"created":null}}"#,
            ),
            changed(
                "csv_map_used",
                r#"{"labs.csv":{"id":1,"headers":[],"columns":{},"created":null}}"#,
            ),
            changed("left", "{}"),
            changed("another", "1"),
            columns("other.csv", "1"),
            columns("labs.csv", "-1"),
            columns("labs.csv", "1").replace(r#""date""#, r#""sideways""#),
            columns("labs.csv", "1").replace(r#"{"0":"#, r#"{"x":"#),
            columns("labs.csv", "1").replace(
                r#""problems":[],"#,
                r#""problems":[],"matched_maps":{"labs.csv":1},"#,
            ),
            r#"{"importer":"csv","problems":["x"],"data":{}}"#.to_owned(),
            format!(r#"{}1{}"#, "[".repeat(600), "]".repeat(600)),
        ];
        let got = told(
            &folder,
            2,
            &answering(&columns("labs.csv", "1")),
            &job,
            &limits,
        );
        assert!(got.is_ok(), "{got:?}");
        // a phone's answer has what a server's hasn't
        lies.push(changed("told", "[]"));
        for (at, lie) in lies.iter().enumerate() {
            assert_ne!(lie, &good, "{at}");
            let got = told(&folder, at + 3, &answering(lie), &job, &limits);
            assert_eq!(got.map(|_| ()), Err(WallError::Refused), "{at}: {lie}");
        }
        // a chosen importer is the one that answers
        let mut chosen = job.clone();
        chosen.chosen = Some("uhc".to_owned());
        for (at, text) in [good.as_str(), "null"].into_iter().enumerate() {
            let got = told(&folder, 100 + at, &answering(text), &chosen, &limits);
            assert_eq!(got.map(|_| ()), Err(WallError::Refused), "{text}");
        }
    }

    /// Each of `cases` told to a reader of its own: the answer's text, and whether it is taken
    fn answers(folder: &Folder, job: &Job, cases: &[(&str, String, bool)]) {
        let limits = WallLimits::default();
        for (at, (what, text, taken)) in cases.iter().enumerate() {
            let got = told(folder, at, &answering(text), job, &limits);
            assert_eq!(got.is_ok(), *taken, "{what}: {got:?}");
        }
    }

    /// `value` with the member `name` set to `to`
    fn set(value: &Value, name: &str, to: &str) -> String {
        let Value::Object(mut whole) = value.clone() else {
            panic!("no object");
        };
        let to = parsed(&format!("[{to}]"));
        let to = items(&to).first().unwrap_or_else(|| panic!("{name}"));
        whole.insert(Key::from(name.to_owned()), to.clone());
        written(&Value::Object(whole))
    }

    fn quoted(text: &str) -> String {
        json::write(
            &Value::Str(text.to_owned()),
            json::Style {
                ascii: true,
                sort_keys: false,
                compact: true,
            },
        )
    }

    fn list(of: &str, n: usize) -> String {
        format!("[{}]", vec![of; n].join(","))
    }

    #[test]
    fn recordings_stay_out_of_the_answer() {
        let _one = alone();
        let folder = Folder::new("apart");
        let job = job(Edition::Server, &["labs.csv"]);
        let watch = |held: &str| {
            let data =
                format!(r#"{{"events":[],"details":{{}},"labs":[],"costs":[],"watch":{held}}}"#);
            set(&watched(&job), "data", &data)
        };
        let inside = format!(r#"{{"ecg_waves":{{"{}":{{}}}}}}"#, key(1));
        answers(
            &folder,
            &job,
            &[
                ("none", watch("{}"), true),
                ("an empty place", watch(r#"{"ecg_waves":{}}"#), true),
                ("one in the answer", watch(&inside), false),
                ("a list", watch(r#"{"ecg_waves":[]}"#), false),
            ],
        );
    }

    #[test]
    fn the_importer_said_is_the_answers() {
        let _one = alone();
        let folder = Folder::new("found");
        let job = job(Edition::Server, &["labs.csv"]);
        let limits = WallLimits::default();
        let read = written(&honest(&job));
        let problems = r#"{"importer":"csv","problems":["x"]}"#;
        let cases = [
            (Some("csv"), read.as_str(), true),
            (None, read.as_str(), false),
            (Some("uhc"), read.as_str(), false),
            (Some("csv"), problems, true),
            (None, problems, false),
            (Some("uhc"), problems, false),
            (Some("csv"), "null", false),
        ];
        for (at, (found, text, taken)) in cases.into_iter().enumerate() {
            let got = told(&folder, at, &answering_as(found, text), &job, &limits);
            assert_eq!(got.is_ok(), taken, "{found:?} {text}: {got:?}");
        }
    }

    #[test]
    fn a_remembered_layout_in_the_answer_is_the_jobs() {
        let _one = alone();
        let folder = Folder::new("used");
        let mut job = job(Edition::Server, &["labs.csv"]);
        job.ask.saved.push(SavedLayout {
            id: 4,
            headers: ["d", "t", "v"].map(str::to_owned).to_vec(),
            columns: vec![
                (Field::Date, Column::At(0)),
                (Field::Test, Column::At(1)),
                (Field::Value, Column::At(2)),
            ],
        });
        job.given.created.insert(4, "2026-01-01".to_owned());
        let base = honest(&job);
        let good = r#"{"labs.csv":{"id":4,"headers":["d","t","v"],"columns":{"0":"date","1":"test","2":"value"},
            "created":"2026-01-01"}}"#;
        let with = |from: &str, to: &str| set(&base, "csv_map_used", &good.replacen(from, to, 1));
        answers(
            &folder,
            &job,
            &[
                ("the saved one", with("", ""), true),
                ("other headers", with(r#""t""#, r#""u""#), false),
                ("other columns", with(r#""test""#, r#""unit""#), false),
                (
                    "a column more",
                    with(r#""2":"value""#, r#""2":"value","3":"unit""#),
                    false,
                ),
                ("another time", with("2026-01-01", "2026-01-02"), false),
                ("no time", with(r#""2026-01-01""#, "null"), false),
            ],
        );
        let mut chosen = job.clone();
        chosen.chosen = Some("csv".to_owned());
        answers(&folder, &chosen, &[("chosen", with("", ""), false)]);
    }

    #[test]
    fn the_columns_asked_for_are_bounded() {
        let _one = alone();
        let folder = Folder::new("columns");
        let mut job = job(Edition::Server, &["labs.csv", "b.tsv", "c.pdf", ".d.csv"]);
        for (id, last) in [(4, "v"), (5, "x")] {
            job.ask.saved.push(SavedLayout {
                id,
                headers: ["d", "t", last].map(str::to_owned).to_vec(),
                columns: vec![(Field::Date, Column::At(0))],
            });
        }
        let three = r#"["d","t","v"]"#;
        // an entry's parts, as written
        let entry = |headers: &str, lookup: &str, files: &str, sample: &str, guess: &str| {
            format!(
                r#"{{"headers":{headers},"lookup_headers":{lookup},"files":{files},"sample":{sample},"guess":{guess}}}"#
            )
        };
        let columns = |of: &str, more: &str| {
            format!(r#"{{"importer":"csv","problems":[],"columns":{{{of}}}{more}}}"#)
        };
        let one = |headers: &str, lookup: &str, files: &str, sample: &str, guess: &str| {
            let of = entry(headers, lookup, files, sample, guess);
            columns(&format!(r#""labs.csv":{of}"#), "")
        };
        let own = r#"{"labs.csv":0}"#;
        let heads = |h: &str| one(h, h, own, "[]", "{}");
        let named = |name: &str| format!(r#"["d","t",{}]"#, quoted(name));
        let files = |f: &str| one(three, three, f, "[]", "{}");
        let sample = |s: &str| one(three, three, own, s, "{}");
        let cell = |c: &str| sample(&format!("[[{}]]", quoted(c)));
        let guess = |column: &str| {
            let g = format!(r#"{{"{column}":{{"field":"date","guessed":true}}}}"#);
            one(three, three, own, "[]", &g)
        };
        let two = |second: &str| {
            let first = entry(three, three, own, "[]", "{}");
            let second_of = entry(three, three, second, "[]", "{}");
            columns(&format!(r#""labs.csv":{first},"b.tsv":{second_of}"#), "")
        };
        let matched = |id: i64| {
            let of = entry(three, three, own, "[]", "{}");
            columns(
                &format!(r#""labs.csv":{of}"#),
                &format!(r#","matched_maps":{{"labs.csv":{id}}}"#),
            )
        };
        let unsniffed = columns(
            &format!(r#""labs.csv":{}"#, entry(three, three, own, "[]", "{}")),
            r#","matched_maps":{"b.tsv":4}"#,
        );
        let long = "a".repeat(81);
        answers(
            &folder,
            &job,
            &[
                ("three columns", heads(three), true),
                ("500 columns", heads(&list(r#""a""#, 500)), true),
                ("two columns", heads(r#"["d","t"]"#), false),
                ("501 columns", heads(&list(r#""a""#, 501)), false),
                ("no columns at all", columns("", ""), false),
                (
                    "more names to find by",
                    one(three, r#"["d","t","v","w"]"#, own, "[]", "{}"),
                    false,
                ),
                (
                    "a header of 80",
                    one(&named(&"é".repeat(80)), three, own, "[]", "{}"),
                    true,
                ),
                (
                    "a header of 81",
                    one(&named(&long), three, own, "[]", "{}"),
                    false,
                ),
                (
                    "a name of 200",
                    one(three, &named(&"é".repeat(200)), own, "[]", "{}"),
                    true,
                ),
                (
                    "a name of 201",
                    one(three, &named(&"a".repeat(201)), own, "[]", "{}"),
                    false,
                ),
                (
                    "a direction in a header",
                    one(&named("a\u{202e}b"), three, own, "[]", "{}"),
                    false,
                ),
                (
                    "a line feed in a name",
                    one(three, &named("a\nb"), own, "[]", "{}"),
                    false,
                ),
                ("a cell of 60", cell(&"é".repeat(60)), true),
                ("a cell of 61", cell(&"a".repeat(61)), false),
                ("a control in a cell", cell("a\u{7}"), false),
                ("a line separator in a cell", cell("a\u{2028}"), false),
                ("five rows", sample(&list(r#"["x"]"#, 5)), true),
                ("six rows", sample(&list(r#"["x"]"#, 6)), false),
                ("a row too wide", sample(r#"[["1","2","3","4"]]"#), false),
                ("the last column", guess("2"), true),
                ("a column past the last", guess("3"), false),
                ("the last line", files(r#"{"labs.csv":16383}"#), true),
                (
                    "a line past the head",
                    files(r#"{"labs.csv":16384}"#),
                    false,
                ),
                ("a second file", files(r#"{"labs.csv":0,"b.tsv":0}"#), true),
                ("not its own file", files(r#"{"b.tsv":0}"#), false),
                (
                    "no spreadsheet",
                    files(r#"{"labs.csv":0,"c.pdf":0}"#),
                    false,
                ),
                (
                    "a file left beside",
                    files(r#"{"labs.csv":0,".d.csv":0}"#),
                    false,
                ),
                ("two entries", two(r#"{"b.tsv":0}"#), true),
                (
                    "a file in two entries",
                    two(r#"{"b.tsv":0,"labs.csv":0}"#),
                    false,
                ),
                ("the layout of these columns", matched(4), true),
                ("a layout of other columns", matched(5), false),
                ("a layout for no entry", unsniffed, false),
            ],
        );
    }

    #[test]
    fn the_questions_on_dates_are_bounded() {
        let _one = alone();
        let folder = Folder::new("dates");
        let job = job(Edition::Server, &["labs.csv"]);
        let base = honest(&job);
        let question = r#"{"sample":"12/12/2026","items":["a","b"],"n":10000000,"as":"month first","chosen":false}"#;
        let dates = |sep: &str, q: &str| {
            set(
                &base,
                "dates",
                &format!(r#"{{"labs.csv":{{"{sep}":{q}}}}}"#),
            )
        };
        let with = |from: &str, to: &str| dates("/", &question.replacen(from, to, 1));
        let item = |n: usize| with(r#""a""#, &quoted(&"é".repeat(n)));
        answers(
            &folder,
            &job,
            &[
                ("a question", with("", ""), true),
                ("by dashes", dates("-", question), true),
                ("by dots", dates(".", question), true),
                ("by colons", dates(":", question), false),
                (
                    "no separator",
                    set(&base, "dates", r#"{"labs.csv":{}}"#),
                    false,
                ),
                ("a sample of 11", with("12/12/2026", "12/12/20260"), false),
                ("items of 60", item(60), true),
                ("an item of 61", item(61), false),
                ("one item", with(r#"["a","b"]"#, r#"["a"]"#), false),
                (
                    "three items",
                    with(r#"["a","b"]"#, r#"["a","b","c"]"#),
                    false,
                ),
                ("none of them", with("10000000", "0"), false),
                ("too many of them", with("10000000", "10000001"), false),
            ],
        );
    }

    #[test]
    fn a_warning_shown_open_is_one_of_the_warnings() {
        let _one = alone();
        let folder = Folder::new("check");
        let job = job(Edition::Server, &["labs.csv"]);
        let Value::Object(mut whole) = honest(&job) else {
            panic!("no object");
        };
        whole.insert(Key::from("warnings".to_owned()), parsed(r#"["a","c"]"#));
        let text = set(&Value::Object(whole), "check", r#"["a","b","c","d"]"#);
        let got = told(&folder, 0, &answering(&text), &job, &WallLimits::default()).unwrap();
        let kept = parsed(r#"["a","c"]"#);
        assert!(*member(&got.value, "check") == kept, "{:?}", got.value);
    }

    #[test]
    fn records_of_a_scan_come_only_of_one() {
        let _one = alone();
        let folder = Folder::new("scan");
        let job = job(Edition::Server, &["labs.csv"]);
        let empty = r#"{"events":[],"details":{},"labs":[],"costs":[]}"#;
        let Value::Object(mut whole) = honest(&job) else {
            panic!("no object");
        };
        whole.insert(Key::from("data".to_owned()), parsed(empty));
        whole.insert(Key::from("dates".to_owned()), Value::Null);
        let limits = WallLimits::default();
        for (at, (name, taken)) in [("csv", true), ("scan-labs", false)]
            .into_iter()
            .enumerate()
        {
            let text = set(&Value::Object(whole.clone()), "importer", &quoted(name));
            let got = told(&folder, at, &answering_as(Some(name), &text), &job, &limits);
            assert_eq!(got.is_ok(), taken, "{name}: {got:?}");
        }
    }

    /// What the reader says was read of a scan is held to its shape again, and is there when its importer reads one
    #[test]
    fn a_scans_rows_are_checked_again() {
        let _one = alone();
        let folder = Folder::new("rows");
        let mut job = job(Edition::Server, &["labs.csv"]);
        let Value::Object(mut whole) = honest(&job) else {
            panic!("no object");
        };
        job.ask.scan = Scan::words(&parsed(r#"{"pages": []}"#));
        let empty = r#"{"events":[],"details":{},"labs":[],"costs":[]}"#;
        whole.insert(Key::from("data".to_owned()), parsed(empty));
        whole.insert(Key::from("dates".to_owned()), Value::Null);
        let importer = Value::Str("scan-labs".to_owned());
        whole.insert(Key::from("importer".to_owned()), importer);
        let report = r#""report":{"layout":"quest","provider":"","specimen":""}"#;
        let listed = |more: &str| format!(r#"{{"rows":[],"unread":[],{report}{more}}}"#);
        let cases = [
            ("rows and lines", Some(listed("")), true),
            ("one key more", Some(listed(r#","more":1"#)), false),
            (
                "a row that is none",
                Some(format!(
                    r#"{{"rows":[{{"value":1}}],"unread":[],{report}}}"#
                )),
                false,
            ),
            (
                "the words of pages",
                Some(r#"{"pages":[]}"#.to_owned()),
                false,
            ),
            ("an empty object", Some("{}".to_owned()), false),
            ("nothing", None, false),
        ];
        for (at, (what, scan, taken)) in cases.into_iter().enumerate() {
            let mut whole = whole.clone();
            if let Some(scan) = scan {
                whole.insert(Key::from("scan".to_owned()), parsed(&scan));
            }
            let text = written(&Value::Object(whole));
            let said = answering_as(Some("scan-labs"), &text);
            let got = told(&folder, at, &said, &job, &WallLimits::default());
            assert_eq!(got.is_ok(), taken, "{what}: {got:?}");
        }
    }

    #[test]
    fn a_phones_lists_are_bounded() {
        let _one = alone();
        let folder = Folder::new("phone");
        let job = job(Edition::Phone, &["labs.csv"]);
        let base = honest(&job);
        let with = |name: &str, to: &str| set(&base, name, to);
        let many = |name: &str, n: usize| with(name, &list(r#""w""#, n));
        let person = r#"{"name":"n","born":""}"#;
        let thing = r#"["labs.csv",["labs.csv"],"alone",false]"#;
        let problems =
            |n: usize| format!(r#"{{"importer":"csv","problems":{}}}"#, list(r#""x""#, n));
        let detail = |kind: &str| {
            let data = format!(
                r#"{{"events":[{{"id":1,"t":"2026-03-02T12:00:00","k":"lab","title":"x","sub":"x","key":"k","src":"CSV"}}],"details":{{"1":{{"type":{kind}}}}},"labs":[],"costs":[]}}"#
            );
            with("data", &data)
        };
        answers(
            &folder,
            &job,
            &[
                ("10,000 warnings", many("warnings", 10_000), true),
                ("10,001 warnings", many("warnings", 10_001), false),
                ("10,001 unread", with("unread", &list(thing, 10_001)), false),
                (
                    "10,001 unchecked",
                    many("unchecked", 10_001).replace(r#""w""#, r#""labs.csv""#),
                    false,
                ),
                ("more reasons than warnings", many("reasons", 10_000), false),
                (
                    "a file told twice",
                    with("told", r#"["labs.csv","labs.csv"]"#),
                    false,
                ),
                (
                    "a file unsure twice",
                    with("unsure", r#"["labs.csv","labs.csv"]"#),
                    false,
                ),
                ("11 people", with("people", &list(person, 11)), true),
                ("12 people", with("people", &list(person, 12)), false),
                ("10 problems", problems(10), true),
                ("11 problems", problems(11), false),
                ("a kind of detail", detail(r#""note""#), true),
                ("a kind that is no text", detail("1"), false),
            ],
        );
    }

    #[test]
    fn a_refusals_words_are_bounded() {
        let _one = alone();
        let folder = Folder::new("words");
        let job = job(Edition::Server, &["labs.csv"]);
        let full = frame(Kind::Text, &vec![b' '; MAX_BODY]);
        let end = frame(Kind::Refused, b"");
        let four = [up(), full.repeat(4), end.clone()].concat();
        let more = [up(), full.repeat(4), frame(Kind::Text, b" "), end].concat();
        let limits = WallLimits::default();
        let got = told(&folder, 0, &four, &job, &limits);
        assert!(matches!(got, Err(WallError::Said(_))), "{got:?}");
        let got = told(&folder, 1, &more, &job, &limits);
        assert_eq!(got.map(|_| ()), Err(WallError::Refused));
    }

    /// The columns of `labs.csv` to be matched
    const ASKED: &str = r#"{"importer":"csv","problems":[],"columns":{"labs.csv":{"headers":["d","t","v"],
        "lookup_headers":["d","t","v"],"files":{"labs.csv":0},"sample":[],"guess":{}}}}"#;

    #[test]
    fn columns_are_asked_for_once_the_importer_is_said() {
        let _one = alone();
        let folder = Folder::new("said");
        let job = job(Edition::Server, &["labs.csv"]);
        let limits = WallLimits::default();
        for (at, (found, taken)) in [(Some("csv"), true), (None, false), (Some("uhc"), false)]
            .into_iter()
            .enumerate()
        {
            let got = told(&folder, at, &answering_as(found, ASKED), &job, &limits);
            assert_eq!(got.is_ok(), taken, "{found:?}: {got:?}");
        }
    }

    #[test]
    fn a_phones_scan_goes_with_the_importer_that_reads_one() {
        let _one = alone();
        let folder = Folder::new("scanned");
        let plain = job(Edition::Phone, &["labs.csv"]);
        let mut scanned = plain.clone();
        scanned.ask.scan = Scan::words(&parsed(r#"{"pages": []}"#));
        assert!(scanned.ask.scan.is_some());
        let problems = |name: &str| format!(r#"{{"importer":"{name}","problems":["x"]}}"#);
        let limits = WallLimits::default();
        let cases = [
            ("columns", &plain, "csv", ASKED.to_owned(), true),
            (
                "columns of a scan",
                &scanned,
                "csv",
                ASKED.to_owned(),
                false,
            ),
            ("problems", &plain, "csv", problems("csv"), true),
            (
                "problems of a scan",
                &scanned,
                "csv",
                problems("csv"),
                false,
            ),
            (
                "a scan's problems",
                &scanned,
                "scan-labs",
                problems("scan-labs"),
                true,
            ),
            (
                "a scan's with none",
                &plain,
                "scan-labs",
                problems("scan-labs"),
                false,
            ),
        ];
        for (at, (what, job, found, text, taken)) in cases.into_iter().enumerate() {
            let got = told(&folder, at, &answering_as(Some(found), &text), job, &limits);
            assert_eq!(got.is_ok(), taken, "{what}: {got:?}");
        }
    }

    /// A zip's name stands for a thing in it that wasn't read, and for no file
    #[test]
    fn a_zips_name_is_no_files() {
        let _one = alone();
        let folder = Folder::new("zips");
        let mut server = job(Edition::Server, &["labs.csv"]);
        server
            .given
            .zips
            .insert("labs.csv".to_owned(), "all.zip".to_owned());
        server.ask.saved.push(SavedLayout {
            id: 4,
            headers: vec!["d".to_owned()],
            columns: vec![(Field::Date, Column::At(0))],
        });
        let mut phone = server.clone();
        phone.ask.edition = Edition::Phone;
        phone.limits = Limits::of(Edition::Phone);
        let (read, read_by_phone) = (honest(&server), honest(&phone));
        let used = |rel: &str| {
            format!(
                r#"{{"{rel}":{{"id":4,"headers":["d"],"columns":{{"0":"date"}},"created":null}}}}"#
            )
        };
        answers(
            &folder,
            &server,
            &[
                (
                    "a thing of its zip",
                    set(&read, "unread", r#"[["all.zip",["labs.csv"],"zip",false]]"#),
                    true,
                ),
                (
                    "the zip among its files",
                    set(&read, "unread", r#"[["all.zip",["all.zip"],"zip",false]]"#),
                    false,
                ),
                (
                    "unchecked",
                    set(&read, "unchecked", r#"["all.zip"]"#),
                    false,
                ),
                (
                    "a layout of a file",
                    set(&read, "csv_map_used", &used("labs.csv")),
                    true,
                ),
                (
                    "a layout of the zip",
                    set(&read, "csv_map_used", &used("all.zip")),
                    false,
                ),
            ],
        );
        let folder = Folder::new("zips-phone");
        answers(
            &folder,
            &phone,
            &[
                (
                    "a file told",
                    set(&read_by_phone, "told", r#"["labs.csv"]"#),
                    true,
                ),
                (
                    "the zip told",
                    set(&read_by_phone, "told", r#"["all.zip"]"#),
                    false,
                ),
                (
                    "the zip unsure",
                    set(&read_by_phone, "unsure", r#"["all.zip"]"#),
                    false,
                ),
                (
                    "the zip left",
                    set(&read_by_phone, "left", r#"{"all.zip":"late"}"#),
                    false,
                ),
            ],
        );
    }

    #[test]
    fn a_recordings_lead_is_text_or_none() {
        let _one = alone();
        let folder = Folder::new("lead");
        let job = job(Edition::Server, &["labs.csv"]);
        let limits = WallLimits::default();
        let text = written(&watched(&job));
        let cases = [
            ("null", true),
            ("0", true),
            ("false", true),
            (r#""""#, true),
            ("[]", true),
            (r#""I""#, true),
            ("1", false),
            ("true", false),
            (r#"["I"]"#, false),
        ];
        for (at, (lead, taken)) in cases.into_iter().enumerate() {
            let samples = format!(r#"[1],"lead":{lead}"#);
            let wave = packed(&samples);
            let said = [
                up(),
                frame(Kind::Found, b"apple-health"),
                wave_head(u32::try_from(wave.len()).unwrap(), &key(1)),
                frame(Kind::WavePiece, &wave),
                frame(Kind::Text, text.as_bytes()),
                frame(Kind::Answer, b""),
            ]
            .concat();
            let got = told(&folder, at, &said, &job, &limits);
            assert_eq!(got.is_ok(), taken, "{lead}: {got:?}");
        }
    }

    // ---------------------------------------------------------------- the files, as copies and in parts

    /// A file that is read as the test wants it read
    struct Made {
        raw: Vec<u8>,
        size: Option<OpenError>,
        /// No byte from here on can be read
        bad: u64,
        /// At the most in one read
        most: usize,
        /// Said to be read beside what is
        more: usize,
        slow: Duration,
    }

    impl Made {
        fn of(raw: &[u8]) -> Made {
            Made {
                raw: raw.to_vec(),
                size: None,
                bad: u64::MAX,
                most: usize::MAX,
                more: 0,
                slow: Duration::ZERO,
            }
        }
    }

    impl Open for Made {
        fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
            self.size()?;
            Ok(Box::new(Along(self, 0)))
        }

        fn size(&self) -> Result<u64, OpenError> {
            match self.size {
                Some(why) => Err(why),
                None => Ok(self.raw.len() as u64),
            }
        }

        fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
            std::thread::sleep(self.slow);
            if at >= self.bad {
                return Err(OpenError::Unreadable);
            }
            let until = usize::try_from(self.bad).unwrap_or(usize::MAX);
            let from = usize::try_from(at).unwrap_or(usize::MAX);
            let rest = self.raw.get(from..until.min(self.raw.len()));
            let rest = rest.unwrap_or_default();
            let count = rest.len().min(buf.len()).min(self.most);
            buf[..count].copy_from_slice(&rest[..count]);
            Ok(count + self.more)
        }
    }

    /// A [`Made`] read from its start
    struct Along<'a>(&'a Made, u64);

    impl Read for Along<'_> {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            let got = self.0.read_at(self.1, buf);
            let got = got.map_err(|_| std::io::Error::from(std::io::ErrorKind::InvalidData))?;
            self.1 += got as u64;
            Ok(got)
        }
    }

    /// A question for a part: the file, the place and the length
    fn question(file: u32, at: u64, length: u32) -> Vec<u8> {
        let mut out = file.to_be_bytes().to_vec();
        out.extend(at.to_be_bytes());
        out.extend(length.to_be_bytes());
        out
    }

    /// What the made-up reader `name` says of `files`
    fn says(folder: &Folder, name: &str, files: &[Held], limits: &WallLimits) -> Said {
        let link = folder.link(name);
        fs::write(
            folder.0.join(format!("{name}.files")),
            files.len().to_string(),
        )
        .unwrap();
        let names: Vec<String> = (0..files.len()).map(|at| format!("f{at}")).collect();
        let listed: Vec<&str> = names.iter().map(String::as_str).collect();
        call(&link, &job(Edition::Server, &listed), files, limits)
    }

    fn words(said: Said) -> String {
        match said.0 {
            Err(WallError::Said(words)) => words,
            other => panic!("{other:?}"),
        }
    }

    fn copies(file: u64, all: u64) -> WallLimits {
        WallLimits {
            copy_file: file,
            copy_all: all,
            ..WallLimits::default()
        }
    }

    const COPY: &str = "sealed true changed false ";

    #[test]
    fn a_small_file_is_handed_over_sealed_and_a_larger_one_is_not() {
        let _one = alone();
        let folder = Folder::new("given");
        let files = [held(b"abc"), held(b"defgh"), held(b"ijkl"), held(b"m")];
        // four bytes a file and seven in all
        let said = words(says(&folder, "given", &files, &copies(4, 7)));
        let wanted = format!("{COPY}abc\n{COPY}ijkl\nsocket");
        assert_eq!(said, wanted);
        let said = words(says(&folder, "given", &files, &copies(0, u64::MAX)));
        assert_eq!(said, "socket");
        let said = words(says(&folder, "given", &files, &copies(u64::MAX, 0)));
        assert_eq!(said, "socket");
        let said = words(says(&folder, "given", &files[..1], &copies(3, 3)));
        assert_eq!(said, format!("{COPY}abc"));
        // no more copies than one message carries
        let many: Vec<Held> = (0..300).map(|_| held(b"x")).collect();
        let said = words(says(&folder, "given", &many, &WallLimits::default()));
        assert_eq!(said.matches("sealed true").count(), 253);
        assert!(said.ends_with("\nsocket"), "{said}");
        // one that can't be copied whole is asked for in parts
        let broken: Held = Arc::new(Made {
            bad: 2,
            ..Made::of(b"abcd")
        });
        let said = words(says(&folder, "given", &[broken], &WallLimits::default()));
        assert_eq!(said, "socket");
        let limits = WallLimits::default();
        assert_eq!((limits.copy_file, limits.copy_all), (16 << 20, 64 << 20));
    }

    #[test]
    fn a_part_is_answered_from_the_file_asked_about() {
        let _one = alone();
        let folder = Folder::new("ask");
        let short: Held = Arc::new(Made {
            most: 3,
            ..Made::of(b"0123456789")
        });
        let broken: Held = Arc::new(Made {
            bad: 4,
            ..Made::of(b"abcdefgh")
        });
        let cut: Held = Arc::new(Made {
            most: 0,
            ..Made::of(b"abcd")
        });
        let over: Held = Arc::new(Made {
            more: 1,
            ..Made::of(b"abcd")
        });
        let files = [short, broken, cut, over];
        let asked = [
            question(0, 0, 10),
            question(0, 7, 3),
            question(1, 0, 4),
            question(1, 2, 4),
            question(2, 0, 1),
            question(0, 9, 1),
            question(3, 0, 2),
        ];
        fs::write(folder.0.join("ask.ask"), asked.concat()).unwrap();
        let said = words(says(&folder, "ask", &files, &copies(0, 0)));
        assert_eq!(said, "0:0123456789\n0:789\n0:abcd\n1:\n1:\n0:9\n1:\n");
    }

    #[test]
    fn a_question_no_reader_asks_ends_the_job() {
        let _one = alone();
        let folder = Folder::new("nonsense");
        let missing: Held = Arc::new(Made {
            size: Some(OpenError::Missing),
            ..Made::of(b"")
        });
        let large = held(&vec![b'a'; (1 << 20) + 1]);
        let files = [held(b"ab"), held(b"0123456789"), missing, large];
        // the first is a copy, and no part of it is asked for
        let limits = copies(2, 2);
        let cases = [
            ("a file there isn't", question(4, 0, 1)),
            ("far past the files", question(u32::MAX, 0, 1)),
            ("a copy", question(0, 0, 1)),
            ("no size", question(2, 0, 1)),
            ("no bytes", question(1, 0, 0)),
            ("past the end", question(1, 10, 1)),
            ("over the end", question(1, 5, 6)),
            ("a place past all places", question(1, u64::MAX, 1)),
            ("more than a piece", question(3, 0, (1 << 20) + 1)),
        ];
        for (what, asked) in cases {
            fs::write(folder.0.join("ask.ask"), asked).unwrap();
            let (answer, _) = says(&folder, "ask", &files, &limits);
            assert_eq!(answer.map(|_| ()), Err(WallError::Refused), "{what}");
        }
        fs::write(folder.0.join("ask.ask"), question(3, 1, 1 << 20)).unwrap();
        let said = words(says(&folder, "ask", &files, &limits));
        assert_eq!(said, "0:1048576 bytes\n");
    }

    #[test]
    fn a_reader_that_takes_no_answer_ends_in_time() {
        let _one = alone();
        let folder = Folder::new("deaf");
        let files = [held(&vec![b'a'; 1 << 20])];
        let limits = WallLimits {
            time: Duration::from_secs(2),
            ..copies(0, 0)
        };
        let started = Instant::now();
        let (answer, _) = says(&folder, "deaf", &files, &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
        assert!(started.elapsed() < Duration::from_secs(10));
        // and one that closes the way to ask is still heard, and waited for without work
        let busy = || {
            let said = fs::read_to_string("/proc/thread-self/schedstat").unwrap();
            let first = said.split_ascii_whitespace().next().unwrap();
            Duration::from_nanos(first.parse().unwrap())
        };
        let before = busy();
        let said = words(says(&folder, "hangs", &files, &copies(0, 0)));
        assert_eq!(said, "closed");
        assert!(busy() - before < Duration::from_millis(500));
        // also where it closes with an answer on its way
        let before = busy();
        let said = words(says(&folder, "drops", &files, &copies(0, 0)));
        assert_eq!(said, "closed");
        assert!(busy() - before < Duration::from_millis(500));
    }

    /// `labs`, and a file that has no size for the reason `why`
    fn beside_no_size(labs: Held, why: OpenError) -> [Held; 2] {
        let gone = Made {
            size: Some(why),
            ..Made::of(b"")
        };
        [labs, Arc::new(gone)]
    }

    #[test]
    fn a_part_that_cannot_be_read_is_the_readers_to_meet() {
        let _one = alone();
        let folder = Folder::new("unreadable");
        let link = folder.link("reader");
        let whole = || held(LABS.as_bytes());
        let broken = || -> Held {
            Arc::new(Made {
                bad: 10,
                ..Made::of(LABS.as_bytes())
            })
        };
        // a second spreadsheet, which every importer of one looks for; and a report whose importer, chosen, opens it to
        // see what it is, where a phone tells a missing file from one it can't read
        let beside = [("gone.csv", None), ("gone.pdf", Some("pdf-labs"))];
        let editions = [Edition::Server, Edition::Phone];
        for (edition, (gone, chosen)) in editions
            .into_iter()
            .flat_map(|edition| beside.map(|of| (edition, of)))
        {
            let mut job = job(edition, &["labs.csv", gone]);
            job.chosen = chosen.map(str::to_owned);
            let cases = [
                (false, OpenError::Missing),
                (false, OpenError::Unreadable),
                (true, OpenError::Missing),
            ];
            for (damaged, why) in cases {
                let labs = || if damaged { broken() } else { whole() };
                let [first, second] = beside_no_size(labs(), why);
                let direct = Files::new(vec![
                    ("labs.csv".to_owned(), first as Arc<dyn Open>),
                    (gone.to_owned(), second as Arc<dyn Open>),
                ]);
                let mut budget = Budget::new(job.limits);
                let direct = read(
                    &direct,
                    job.chosen.as_deref(),
                    &job.given,
                    &job.ask,
                    &mut budget,
                    &mut |_| {},
                );
                for limits in both(WallLimits::default()) {
                    let what = format!("{edition:?} {gone} {damaged} {why:?} {}", limits.copy_file);
                    let files = beside_no_size(labs(), why);
                    let (answer, _) = call(&link, &job, &files, &limits);
                    match &direct {
                        Ok(direct) => {
                            let mut wanted = direct.to_value();
                            plain(&mut wanted);
                            let got = answer.unwrap_or_else(|e| panic!("{what}: {e:?}"));
                            assert_eq!(canon::dumps(&got.value), canon::dumps(&wanted), "{what}");
                        }
                        Err(Stop::Refused(refusal)) => assert_eq!(
                            answer.err().map(|e| e.said(edition)),
                            Some(refusal.said(edition)),
                            "{what}"
                        ),
                        Err(Stop::Unreadable) => assert!(
                            matches!(answer, Err(WallError::Crashed { .. })),
                            "{what}: {answer:?}"
                        ),
                    }
                }
            }
        }
    }

    #[test]
    fn the_time_taken_to_copy_the_files_is_the_jobs() {
        let _one = alone();
        let folder = Folder::new("slow-copy");
        let link = folder.link("later");
        // two seconds to copy and two for the child, of three
        let slow = || -> Held {
            Arc::new(Made {
                slow: Duration::from_secs(2),
                ..Made::of(b"ab")
            })
        };
        let limits = WallLimits {
            time: Duration::from_secs(3),
            ..WallLimits::default()
        };
        let (answer, _) = call(&link, &job(Edition::Server, &["f"]), &[slow()], &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
        let done = records::wall::run_job(
            &link,
            &records::wall::Work::OnlyMe,
            &[slow()],
            &limits,
            &mut |_| std::ops::ControlFlow::Continue(()),
        );
        assert_eq!(done.map(|_| ()), Err(WallError::Late));
    }

    #[test]
    fn the_time_taken_to_read_the_parts_is_the_jobs() {
        let _one = alone();
        let folder = Folder::new("slow-file");
        let job = job(Edition::Server, &["labs.csv"]);
        let slow: Held = Arc::new(Made {
            slow: Duration::from_millis(700),
            most: 8,
            ..Made::of(&sheet(100))
        });
        let limits = WallLimits {
            time: Duration::from_secs(2),
            ..copies(0, 0)
        };
        let started = Instant::now();
        let link = folder.link("reader");
        let (answer, _) = call(&link, &job, std::slice::from_ref(&slow), &limits);
        assert_eq!(answer.map(|_| ()), Err(WallError::Late));
        // a part filled in many reads is left off in the middle of it
        assert!(started.elapsed() < Duration::from_secs(10));
    }
}
