//! Uploads: what is taken and what is said, what stays on disk, and who is answered

mod common;

use std::fs;
use std::io::{self, Read};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use actions::call::{By, Call};
use actions::desk::{Space, UploadLimits};
use actions::done::{ActionError, Denied, Kind, UploadId};
use actions::{Desk, uploads};
use pycompat::date::DateTime;
use pycompat::json::{self, Int, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::wall::WallError;
use store::activity::Line;
use store::raw::{self, Cell, Change};
use store::rows::install::{jobs, settings, upload_files, uploads as rows_uploads};
use store::rows::people::{Role, memberships};
use store::rows::records::{documents, imports};
use store::rows::{ProfileId, UserId};
use store::sealed::{KeptAscii, KeptSpacedAscii};
use store::tx::Read as Reading;

use common::Made;
use common::desk::{AT, parts};
use common::helper::{Lie, Unzipping};
use common::rows::{lines, member, profile, read, user, write};

const WORD: &[u8] = b"PLANTEDWORD-4718";

const MIB: u64 = 1024 * 1024;
const ANOTHER: &str = "Another of your uploads is still being finished. Try again in a moment.";
const THEIRS: &str = "This upload was started by someone else: start your own.";
const NOT_SAVED: &str = "There isn't room in the data folder for this file. Nothing was saved: free some space there, \
                         then add it again.";
const NOT_UNPACKED: &str = "There isn't room in the data folder to unpack this upload. Nothing was saved: free some \
                            space there, then finish the upload again.";

fn open_session(_: &Reading<'_>) -> Result<(), ActionError> {
    Ok(())
}

fn now(seconds: i64) -> Made<DateTime> {
    // AT is 2026-11-15T12:00:00+00:00
    let days = 15 + (seconds + 12 * 3600) / 86_400;
    let rest = (seconds + 12 * 3600) % 86_400;
    let text = format!(
        "2026-11-{days:02}T{:02}:{:02}:{:02}+00:00",
        rest / 3600,
        rest % 3600 / 60,
        rest % 60
    );
    Ok(DateTime::parse(&text).ok_or("a time")?)
}

struct Set {
    d: Arc<Desk>,
    u: UserId,
    p: ProfileId,
    zone: Zone,
}

impl Set {
    fn new(test: &str, helper: Arc<Unzipping>) -> Made<Set> {
        Set::on(test, helper, Edition::Server)
    }

    fn on(test: &str, helper: Arc<Unzipping>, edition: Edition) -> Made<Set> {
        let mut parts = parts(test, edition)?;
        parts.helper = helper;
        let d = Arc::new(Desk::new(parts));
        let u = user(&d, "robin", false)?;
        let p = profile(&d, "Sample")?;
        member(&d, p, u, Role::Editor)?;
        Ok(Set {
            d,
            u,
            p,
            zone: Zone::utc(),
        })
    }

    fn by(&self, user: UserId) -> Made<Call<'_>> {
        Ok(Call {
            by: By::Person {
                user,
                name: "robin",
                session: None,
                ip: Some("192.0.2.7"),
            },
            still: &open_session,
            now: now(0)?,
            zone: &self.zone,
        })
    }

    fn call(&self) -> Made<Call<'_>> {
        self.by(self.u)
    }

    fn create(&self) -> Made<UploadId> {
        Ok(uploads::create(&self.d, &self.call()?, self.p)?.value)
    }

    fn add(&self, up: UploadId, rel: &str, mut bytes: &[u8]) -> Result<u64, ActionError> {
        let c = self.call().map_err(|_| ActionError::Unreadable)?;
        Ok(uploads::add(&self.d, &c, self.p, up, rel, &mut bytes)?
            .value
            .bytes)
    }

    fn finish(&self, up: UploadId) -> Result<uploads::UploadInfo, ActionError> {
        let c = self.call().map_err(|_| ActionError::Unreadable)?;
        Ok(uploads::finish(&self.d, &c, self.p, up, true)?.value)
    }

    fn info(&self, up: UploadId) -> Result<uploads::UploadInfo, ActionError> {
        let c = self.call().map_err(|_| ActionError::Unreadable)?;
        uploads::info(&self.d, &c, self.p, up)
    }

    fn discard(&self, up: UploadId) -> Result<(), ActionError> {
        let c = self.call().map_err(|_| ActionError::Unreadable)?;
        uploads::discard(&self.d, &c, self.p, up)?;
        Ok(())
    }

    fn folder(&self, up: UploadId) -> PathBuf {
        let uploads = self.d.store().folder().profile(self.p.0).join("uploads");
        uploads.join(up.0.to_string())
    }

    /// The names of what is in an upload's folder
    fn on_disk(&self, up: UploadId) -> Made<Vec<String>> {
        names(&self.folder(up))
    }

    fn limit(&self, file: u64, total: u64, files: u64) {
        self.d.set_limits(UploadLimits {
            file_bytes: file,
            total_bytes: total,
            files,
            zip_ratio: 200,
        });
    }

    /// The plain bytes of the file kept as `rel`, by the manifest
    fn held(&self, up: UploadId, rel: &str) -> Made<Vec<u8>> {
        let manifest = self.manifest(up)?;
        let Value::Array(entries) = manifest else {
            return Err("no list".into());
        };
        for entry in entries {
            let Value::Object(entry) = entry else {
                continue;
            };
            if entry.get("p") == Some(&Value::Str(rel.to_owned()))
                && let Some(Value::Str(file)) = entry.get("f")
            {
                let path = self.folder(up).join(file);
                let keys = self.d.store().keys();
                return Ok(store::files::open_sealed(&path, keys, 1 << 26)?);
            }
        }
        Err("no such file".into())
    }

    fn manifest(&self, up: UploadId) -> Made<Value> {
        let p = self.p;
        let text = read(&self.d, |r| {
            let row = rows_uploads::get(r, p, up.0)?;
            let sealed = row.and_then(|row| row.manifest);
            Ok(sealed.and_then(|sealed| r.open(&sealed).ok()))
        })?;
        Ok(text.ok_or("no manifest")?.0)
    }

    fn state(&self, up: UploadId) -> Made<Option<String>> {
        let p = self.p;
        read(&self.d, |r| {
            Ok(rows_uploads::get(r, p, up.0)?.map(|row| row.state))
        })
    }

    fn rows_of_files(&self) -> Made<usize> {
        let p = self.p;
        read(&self.d, |r| Ok(upload_files::of_profile(r, p)?.count()))
    }
}

/// The names of what is in a folder, in order; none where there is no folder
fn names(folder: &Path) -> Made<Vec<String>> {
    if !folder.exists() {
        return Ok(Vec::new());
    }
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        found.push(entry?.file_name().to_string_lossy().into_owned());
    }
    found.sort();
    Ok(found)
}

/// Whether the word is in any file below `folder`
fn clear_below(folder: &Path) -> bool {
    let Ok(entries) = fs::read_dir(folder) else {
        return false;
    };
    entries.flatten().any(|entry| {
        let path = entry.path();
        if path.is_dir() {
            clear_below(&path)
        } else {
            let held = fs::read(&path).unwrap_or_default();
            held.windows(WORD.len()).any(|at| at == WORD)
        }
    })
}

fn crc(bytes: &[u8]) -> u32 {
    !bytes.iter().fold(!0u32, |mut sum, &byte| {
        sum ^= u32::from(byte);
        for _ in 0..8 {
            sum = (sum >> 1) ^ (0xEDB8_8320 & (sum & 1).wrapping_neg());
        }
        sum
    })
}

/// A zip of files stored as they are
fn zip(files: &[(&str, &[u8])]) -> Vec<u8> {
    let short = |n: usize| u16::try_from(n).unwrap_or(0).to_le_bytes();
    let long = |n: usize| u32::try_from(n).unwrap_or(0).to_le_bytes();
    let (mut out, mut list) = (Vec::new(), Vec::new());
    for (name, bytes) in files {
        let at = out.len();
        let mut common = vec![20, 0, 0, 8, 0, 0, 0, 0, 0x21, 0];
        common.extend(crc(bytes).to_le_bytes());
        common.extend(long(bytes.len()));
        common.extend(long(bytes.len()));
        common.extend(short(name.len()));
        common.extend([0, 0]);
        out.extend(b"PK\x03\x04");
        out.extend(&common);
        out.extend(name.as_bytes());
        out.extend(*bytes);
        list.extend(b"PK\x01\x02\x14\x00");
        list.extend(&common);
        list.extend([0; 10]);
        list.extend(long(at));
        list.extend(name.as_bytes());
    }
    let start = out.len();
    out.extend(&list);
    out.extend(b"PK\x05\x06\0\0\0\0");
    out.extend(short(files.len()));
    out.extend(short(files.len()));
    out.extend(long(list.len()));
    out.extend(long(start));
    out.extend([0, 0]);
    out
}

#[track_caller]
fn said<T>(result: Result<T, ActionError>, kind: Kind, words: &str) {
    let got = match result {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}")),
        Ok(_) => Err("done".to_owned()),
    };
    assert_eq!(got, Ok((kind, words.to_owned())));
}

/// The upload, files and bytes of the newest activity line
fn counts(logged: &[Line]) -> Made<(i64, i64, i64)> {
    let line = logged.first().ok_or("a line")?;
    let count = |name| match line.detail.get(name) {
        Some(Value::Int(Int::Small(n))) => Ok(*n),
        _ => Err("a count"),
    };
    Ok((count("upload")?, count("files")?, count("bytes")?))
}

/// A disk with `free` bytes free, too small for anything to be held back
fn space(free: u64) -> Space {
    Space { free, total: 0 }
}

fn plain() -> Arc<Unzipping> {
    Arc::new(Unzipping::default())
}

fn paths(of: &[&str]) -> Vec<String> {
    of.iter().map(|path| (*path).to_owned()).collect()
}

#[test]
fn an_upload_takes_files_and_is_finished() -> Made<()> {
    let set = Set::new("uploads-taken", plain())?;
    let up = set.create()?;
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    assert!(set.folder(up).is_dir());
    assert_eq!(set.add(up, "a.txt", b"first")?, 5);
    assert_eq!(set.add(up, "./notes//b.txt", b"second one")?, 10);
    let info = set.info(up)?;
    assert_eq!(
        (info.state.as_str(), info.files, info.bytes),
        ("receiving", 2, 15)
    );
    assert_eq!(info.paths, paths(&["a.txt", "notes/b.txt"]));
    assert_eq!(info.created, AT);
    assert_eq!(set.rows_of_files()?, 2);
    let done = set.finish(up)?;
    assert_eq!(
        (done.state.as_str(), done.files, done.bytes),
        ("ready", 2, 15)
    );
    assert_eq!(done.paths, info.paths);
    assert_eq!(set.rows_of_files()?, 0);
    assert_eq!(set.held(up, "notes/b.txt")?, b"second one");
    // what is on disk is what the manifest names
    assert_eq!(set.on_disk(up)?.len(), 2);
    let logged = lines(&set.d, Some(set.p))?;
    assert_eq!(logged.len(), 1);
    assert_eq!(counts(&logged)?, (up.0, 2, 15));
    Ok(())
}

#[test]
fn limits_are_told_to_anyone_signed_in() -> Made<()> {
    let set = Set::new("uploads-limits", plain())?;
    let other = user(&set.d, "kit", false)?;
    let told = uploads::limits(&set.d, &set.by(other)?)?;
    assert_eq!(told, UploadLimits::of(Edition::Server));
    set.limit(1, 2, 3);
    let told = uploads::limits(&set.d, &set.call()?)?;
    assert_eq!((told.file_bytes, told.total_bytes, told.files), (1, 2, 3));
    Ok(())
}

#[test]
fn what_would_be_refused_is_said_beforehand() -> Made<()> {
    let set = Set::new("uploads-fits", plain())?;
    set.limit(2 << 20, 3 << 20, 3);
    let d = &set.d;
    uploads::fits(d, &[("a", 2 << 20), ("b", 1 << 20)])?;
    said(
        uploads::fits(d, &[("a", 1), ("b", 1), ("c", 1), ("d", 1)]),
        Kind::TooBig,
        "An upload can hold at most 3 files.",
    );
    said(
        uploads::fits(d, &[("a", (2 << 20) + 1)]),
        Kind::TooBig,
        "A file can be at most 2 MB.",
    );
    said(
        uploads::fits(d, &[("a", 2 << 20), ("b", (1 << 20) + 1)]),
        Kind::TooBig,
        "An upload can hold at most 3 MB altogether.",
    );
    for (first, second, named) in [
        ("A.txt", "a.TXT", "a.TXT"),
        ("a/b", "a", "a"),
        ("a", "A/b", "A/b"),
    ] {
        let words = format!(
            "{named} clashes with another file in this upload (the same name, or a file named like a folder)."
        );
        match uploads::fits(d, &[(first, 1), (second, 1)]) {
            Err(ActionError::Said(said)) => {
                assert_eq!(
                    (said.kind, said.words.as_ref()),
                    (Kind::Conflict, words.as_str())
                );
            }
            other => return Err(format!("{first} and {second}: {other:?}").into()),
        }
    }
    Ok(())
}

#[test]
fn a_path_an_upload_doesn_t_take_is_said() -> Made<()> {
    let set = Set::new("uploads-paths", plain())?;
    let up = set.create()?;
    let long = "x".repeat(256);
    let clipped = "x".repeat(200);
    for (rel, words) in [
        (" ", "A file needs a name.".to_owned()),
        ("./.", "A file needs a name.".to_owned()),
        (
            "a\\b",
            "Not allowed in a file name: a backslash or a control character ('a\\\\b').".to_owned(),
        ),
        (
            "/etc/x",
            "Only relative paths can be uploaded ('/etc/x').".to_owned(),
        ),
        (
            "c:x",
            "Only relative paths can be uploaded ('c:x').".to_owned(),
        ),
        (
            "a/../../x",
            "A path can't go up a folder with .. ('a/../../x').".to_owned(),
        ),
        (
            long.as_str(),
            format!("That path is too long ('{clipped}')."),
        ),
    ] {
        match set.add(up, rel, b"x") {
            Err(ActionError::Said(said)) => {
                assert_eq!(
                    (said.kind, said.words.as_ref()),
                    (Kind::Wrong, words.as_str())
                );
            }
            other => return Err(format!("{rel:?}: {other:?}").into()),
        }
    }
    assert_eq!(set.on_disk(up)?, Vec::<String>::new());
    // the composed form is what is kept, and what clashes
    assert_eq!(set.add(up, "cafe\u{301}.txt", b"x")?, 1);
    assert_eq!(set.info(up)?.paths, paths(&["caf\u{e9}.txt"]));
    said(
        set.add(up, "CAF\u{c9}.txt", b"y"),
        Kind::Conflict,
        "CAF\u{c9}.txt is in this upload already.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn a_file_the_files_and_the_total_at_the_limit_and_one_over() -> Made<()> {
    let set = Set::new("uploads-at-limits", plain())?;
    set.limit(1 << 20, 3 << 19, 3);
    let up = set.create()?;
    let whole = vec![7; 1 << 20];
    let over = vec![7; (1 << 20) + 1];
    said(
        set.add(up, "a", &over),
        Kind::TooBig,
        "A file can be at most 1 MB.",
    );
    assert_eq!(set.add(up, "a", &whole)?, 1 << 20);
    said(
        set.add(up, "b", &whole[..(1 << 19) + 1]),
        Kind::TooBig,
        "An upload can hold at most 1.5 MB altogether.",
    );
    assert_eq!(set.add(up, "b", &whole[..1 << 19])?, 1 << 19);
    said(
        set.add(up, "c", b"x"),
        Kind::TooBig,
        "An upload can hold at most 1.5 MB altogether.",
    );
    assert_eq!(set.add(up, "c", b"")?, 0);
    said(
        set.add(up, "d", b""),
        Kind::TooBig,
        "An upload can hold at most 3 files.",
    );
    assert_eq!(set.on_disk(up)?.len(), 3);
    assert_eq!(set.finish(up)?.bytes, 3 << 19);
    Ok(())
}

/// Gives bytes without end, counting them
struct Endless {
    given: u64,
}

impl Read for Endless {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        into.fill(7);
        self.given += u64::try_from(into.len()).unwrap_or(0);
        Ok(into.len())
    }
}

#[test]
fn read_no_further_than_the_limit() -> Made<()> {
    let set = Set::new("uploads-no-further", plain())?;
    set.limit(100, 1000, 3);
    let up = set.create()?;
    let mut endless = Endless { given: 0 };
    let added = uploads::add(&set.d, &set.call()?, set.p, up, "a", &mut endless);
    said(added, Kind::TooBig, "A file can be at most 100 bytes.");
    assert_eq!(endless.given, 101);
    assert_eq!(set.on_disk(up)?, Vec::<String>::new());
    Ok(())
}

/// Gives the planted word, and looks at the disk at every read; then fails where told to
struct Watched {
    data: PathBuf,
    left: Vec<u8>,
    fails: bool,
    clear: bool,
}

impl Read for Watched {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        self.clear |= clear_below(&self.data);
        if self.left.is_empty() && self.fails {
            return Err(io::ErrorKind::ConnectionReset.into());
        }
        let n = into.len().min(self.left.len()).min(4096);
        for (to, from) in into.iter_mut().zip(self.left.drain(..n)) {
            *to = from;
        }
        Ok(n)
    }
}

fn planted(times: usize) -> Vec<u8> {
    WORD.repeat(times)
}

#[test]
fn nothing_clear_on_disk() -> Made<()> {
    let helper = plain();
    let set = Set::new("uploads-sealed", Arc::clone(&helper))?;
    let data = set.d.store().folder().data().to_owned();
    let seen = Arc::new(Mutex::new((0, false)));
    let (looked, folder) = (Arc::clone(&seen), data.clone());
    if let Ok(mut watch) = helper.watch.lock() {
        *watch = Some(Box::new(move || {
            if let Ok(mut seen) = looked.lock() {
                seen.0 += 1;
                seen.1 |= clear_below(&folder);
            }
        }));
    }
    let up = set.create()?;
    // over two chunks of a sealed stream
    let mut from = Watched {
        data: data.clone(),
        left: planted(200_000),
        fails: false,
        clear: false,
    };
    uploads::add(&set.d, &set.call()?, set.p, up, "a.txt", &mut from)?;
    assert!(!from.clear);
    set.add(up, "z.zip", &zip(&[("inside.txt", &planted(100_000))]))?;
    let mut export = b"<HealthData>\n".to_vec();
    export.extend(planted(3));
    export.extend(b"\nSexualActivity\n</HealthData>\n");
    set.add(up, "export.xml", &export)?;
    assert!(!clear_below(&data));
    set.finish(up)?;
    assert!(!clear_below(&data));
    let seen = seen.lock().map_err(|_| "held")?;
    assert!(seen.0 > 2 && !seen.1);
    assert_eq!(set.held(up, "z/inside.txt")?, planted(100_000));
    Ok(())
}

#[test]
fn a_stop_while_it_arrives_is_cleaned() -> Made<()> {
    let set = Set::new("uploads-stopped", plain())?;
    let up = set.create()?;
    let mut from = Watched {
        data: set.folder(up),
        left: planted(200_000),
        fails: true,
        clear: false,
    };
    let added = uploads::add(&set.d, &set.call()?, set.p, up, "a.txt", &mut from);
    assert!(matches!(added, Err(ActionError::Store(_))), "{added:?}");
    assert_eq!(set.on_disk(up)?, Vec::<String>::new());
    assert_eq!(set.rows_of_files()?, 0);
    set.add(up, "b.txt", b"kept a day")?;
    assert_eq!(uploads::clean(&set.d, now(86_400)?)?, 0);
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    assert_eq!(set.on_disk(up)?.len(), 1);
    assert_eq!(uploads::clean(&set.d, now(86_401)?)?, 1);
    assert_eq!(set.state(up)?, None);
    assert_eq!(set.rows_of_files()?, 0);
    assert!(!set.folder(up).exists());
    Ok(())
}

#[test]
fn finished_twice_is_once() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-twice", Arc::clone(&helper))?);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    // a second finish while the first is unpacking
    set.d
        .set_finish_times(Duration::from_secs(1800), Duration::ZERO);
    let other = Arc::clone(&set);
    if let Ok(mut meanwhile) = helper.meanwhile.lock() {
        *meanwhile = Some(Box::new(move || {
            said(other.finish(up), Kind::Busy, ANOTHER);
        }));
    }
    assert!(set.finish(up).is_ok());
    said(
        set.finish(up),
        Kind::Conflict,
        "This upload is finished already.",
    );
    said(
        set.add(up, "b", b"b"),
        Kind::Conflict,
        "This upload is finished already.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    assert_eq!(lines(&set.d, Some(set.p))?.len(), 1);
    Ok(())
}

#[test]
fn a_file_added_while_it_is_unpacked_is_in_it() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-meanwhile", Arc::clone(&helper))?);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    let other = Arc::clone(&set);
    if let Ok(mut meanwhile) = helper.meanwhile.lock() {
        *meanwhile = Some(Box::new(move || {
            assert!(other.add(up, "late.txt", b"late").is_ok());
        }));
    }
    let done = set.finish(up)?;
    // the zip was alone as the finish began: where its files go doesn't change
    assert_eq!(done.paths, paths(&["late.txt", "a.txt"]));
    assert_eq!((done.files, done.bytes), (2, 5));
    assert_eq!(set.on_disk(up)?.len(), 2);
    assert_eq!(set.rows_of_files()?, 0);
    Ok(())
}

#[test]
fn discarded_while_it_is_unpacked_or_arrives() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-discarded", Arc::clone(&helper))?);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    let other = Arc::clone(&set);
    if let Ok(mut meanwhile) = helper.meanwhile.lock() {
        *meanwhile = Some(Box::new(move || {
            assert!(other.discard(up).is_ok());
        }));
    }
    said(set.finish(up), Kind::Conflict, "This upload was discarded.");
    assert!(!set.folder(up).exists());
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));

    struct Discarding(Arc<Set>, UploadId, bool);
    impl Read for Discarding {
        fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
            if self.2 {
                return Ok(0);
            }
            self.2 = true;
            self.0
                .discard(self.1)
                .map_err(|_| io::Error::other("discard"))?;
            into.fill(1);
            Ok(1)
        }
    }
    let up = set.create()?;
    let mut from = Discarding(Arc::clone(&set), up, false);
    let added = uploads::add(&set.d, &set.call()?, set.p, up, "a", &mut from);
    said(added, Kind::Conflict, "This upload was discarded.");
    assert!(!set.folder(up).exists());
    assert_eq!(set.rows_of_files()?, 0);
    Ok(())
}

#[test]
fn discarding_removes_the_files_and_keeps_the_row() -> Made<()> {
    let set = Set::new("uploads-discard", plain())?;
    let up = set.create()?;
    set.add(up, "a", b"a")?;
    set.finish(up)?;
    set.discard(up)?;
    set.discard(up)?;
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
    assert!(!set.folder(up).exists());
    assert_eq!(names(set.folder(up).parent().ok_or("a folder")?)?.len(), 0);
    let info = set.info(up)?;
    assert_eq!((info.files, info.bytes, info.paths.len()), (1, 1, 0));
    said(
        set.add(up, "b", b"b"),
        Kind::Conflict,
        "This upload was discarded.",
    );
    said(set.finish(up), Kind::Conflict, "This upload was discarded.");
    Ok(())
}

fn new_job(up: UploadId, state: &str) -> jobs::New<'_> {
    jobs::New {
        id: None,
        upload_id: up.0,
        created_by: None,
        state,
        stage: None,
        importer: None,
        message: None,
        warnings: None,
        summary: None,
        import_id: None,
        created: AT,
        started: None,
        finished: None,
        confirmed_by: None,
        keep: None,
        labs: None,
        same: None,
        aside: None,
        units: None,
    }
}

fn job(set: &Set, up: UploadId, state: &str) -> Made<()> {
    write(&set.d, |w| {
        jobs::insert(w, set.p, &new_job(up, state))?;
        Ok(())
    })
}

#[test]
fn in_use_isn_t_discarded() -> Made<()> {
    let set = Set::new("uploads-in-use", plain())?;
    for state in ["queued", "running", "preview"] {
        let up = set.create()?;
        set.add(up, "a", b"a")?;
        set.finish(up)?;
        job(&set, up, state)?;
        said(
            set.discard(up),
            Kind::Conflict,
            "An import is reading this upload, or waiting in review: cancel it first.",
        );
        assert_eq!(set.on_disk(up)?.len(), 1);
    }
    let up = set.create()?;
    set.add(up, "a", b"a")?;
    set.finish(up)?;
    job(&set, up, "done")?;
    let file = set
        .folder(up)
        .join(set.on_disk(up)?.first().ok_or("a file")?);
    let path = file.to_string_lossy().into_owned();
    write(&set.d, |w| {
        let new = documents::New {
            id: "d1",
            path: &path,
            ext: "pdf",
            import_id: None,
            sha: None,
            rules_run: 0,
        };
        documents::insert(w, set.p, &new)?;
        Ok(())
    })?;
    said(
        set.discard(up),
        Kind::Conflict,
        "A saved record's document is stored in this upload: remove the record first.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn no_room_is_said_and_nothing_stays() -> Made<()> {
    let set = Set::new("uploads-no-room", plain())?;
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    let held = set.on_disk(up)?;

    set.d.set_room(|_| Ok(space(0)));
    said(
        set.add(up, "b", b"b"),
        Kind::NoRoom,
        "There isn't room in the data folder for this file. Nothing was saved: free some space there, then add it again.",
    );
    let unpacking = "There isn't room in the data folder to unpack this upload. Nothing was saved: free some space \
                     there, then finish the upload again.";
    said(set.finish(up), Kind::NoRoom, unpacking);
    assert_eq!(set.on_disk(up)?, held);
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));

    // room that can't be told is an error, and nothing stays
    set.d
        .set_room(|_| Err(io::Error::from(io::ErrorKind::Other)));
    assert!(matches!(set.add(up, "b", b"b"), Err(ActionError::Store(_))));
    assert_eq!(set.on_disk(up)?, held);
    Ok(())
}

#[test]
fn one_person_can_t_see_another_profile_s() -> Made<()> {
    let set = Set::new("uploads-others", plain())?;
    let up = set.create()?;
    set.add(up, "a", b"a")?;
    let other = profile(&set.d, "Other")?;
    let them = user(&set.d, "kit", false)?;
    member(&set.d, other, them, Role::Owner)?;
    let viewer = user(&set.d, "sam", false)?;
    member(&set.d, set.p, viewer, Role::Viewer)?;
    let d = &set.d;
    for asked in [up, UploadId(up.0 + 100)] {
        let c = set.by(them)?;
        let gone = "No such upload.";
        said(uploads::info(d, &c, other, asked), Kind::Gone, gone);
        said(
            uploads::add(d, &c, other, asked, "b", &mut &b"b"[..]),
            Kind::Gone,
            gone,
        );
        said(uploads::finish(d, &c, other, asked, true), Kind::Gone, gone);
        said(uploads::discard(d, &c, other, asked), Kind::Gone, gone);
    }
    let denied = |result: Result<(), ActionError>, want: Denied| {
        assert!(
            matches!(result, Err(ActionError::Denied(got)) if got == want),
            "{want:?}"
        );
    };
    for (who, want) in [
        (them, Denied::NoProfile),
        (viewer, Denied::NeedsRole(Role::Editor)),
    ] {
        let c = set.by(who)?;
        denied(uploads::create(d, &c, set.p).map(drop), want);
        denied(uploads::info(d, &c, set.p, up).map(drop), want);
        denied(
            uploads::add(d, &c, set.p, up, "b", &mut &b"b"[..]).map(drop),
            want,
        );
        denied(uploads::finish(d, &c, set.p, up, true).map(drop), want);
        denied(uploads::discard(d, &c, set.p, up).map(drop), want);
    }
    assert_eq!(set.on_disk(up)?.len(), 1);
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    Ok(())
}

#[test]
fn a_private_file_is_told_to_who_sent_it_alone() -> Made<()> {
    let set = Set::new("uploads-private", plain())?;
    let other = user(&set.d, "kit", false)?;
    member(&set.d, set.p, other, Role::Owner)?;
    let up = set.create()?;
    set.add(up, "prep/only-me.json", b"{}")?;
    set.add(up, "Sample/prep/only-me.json", b"{}")?;
    set.add(up, "prep/only-me.json.txt", b"abc")?;
    let theirs = set.by(other)?;
    let shown = |info: uploads::UploadInfo| (info.files, info.bytes, info.paths);
    let all = (
        3,
        7,
        paths(&[
            "prep/only-me.json",
            "Sample/prep/only-me.json",
            "prep/only-me.json.txt",
        ]),
    );
    let hidden = (1, 3, paths(&["prep/only-me.json.txt"]));
    assert_eq!(shown(set.info(up)?), all);
    assert_eq!(shown(uploads::info(&set.d, &theirs, set.p, up)?), hidden);
    assert_eq!(shown(set.finish(up)?), all);
    assert_eq!(shown(set.info(up)?), all);
    assert_eq!(shown(uploads::info(&set.d, &theirs, set.p, up)?), hidden);
    let logged = lines(&set.d, Some(set.p))?;
    assert_eq!(counts(&logged)?, (up.0, 1, 3));
    Ok(())
}

#[test]
fn a_zip_is_unpacked() -> Made<()> {
    let set = Set::new("uploads-zip", plain())?;
    // alone, its files go to the top
    let up = set.create()?;
    set.add(
        up,
        "Given.ZIP",
        &zip(&[("a.txt", b"a"), ("in/b.txt", b"bb")]),
    )?;
    let done = set.finish(up)?;
    assert_eq!(done.paths, paths(&["a.txt", "in/b.txt"]));
    assert_eq!((done.files, done.bytes), (2, 3));
    assert_eq!(set.on_disk(up)?.len(), 2);
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    let manifest = json::write(&set.manifest(up)?, style);
    assert!(
        manifest.contains(r#""p":"a.txt","n":1,"z":"Given.ZIP"}"#),
        "{manifest}"
    );
    // beside others, into a folder of its name; without unzipping, as it is
    let up = set.create()?;
    set.add(up, "x/one.zip", &zip(&[("a.txt", b"a")]))?;
    set.add(up, "a.txt", b"top")?;
    assert_eq!(set.finish(up)?.paths, paths(&["a.txt", "x/one/a.txt"]));
    let up = set.create()?;
    set.add(up, "one.zip", &zip(&[("a.txt", b"a")]))?;
    let c = set.call()?;
    let done = uploads::finish(&set.d, &c, set.p, up, false)?.value;
    assert_eq!(done.paths, paths(&["one.zip"]));
    Ok(())
}

#[test]
fn what_can_t_be_finished_says_why_and_stays() -> Made<()> {
    let set = Set::new("uploads-unfinished", plain())?;
    let refused = |files: &[(&str, &[u8])], kind: Kind, words: &str| -> Made<()> {
        let up = set.create()?;
        for (rel, bytes) in files {
            set.add(up, rel, bytes)?;
        }
        let held = set.on_disk(up)?;
        match set.finish(up) {
            Err(ActionError::Said(said)) => {
                assert_eq!((said.kind, said.words.as_ref()), (kind, words));
            }
            other => return Err(format!("{words}: {other:?}").into()),
        }
        assert_eq!(set.on_disk(up)?, held, "{words}");
        assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
        Ok(())
    };
    refused(&[], Kind::Wrong, "Nothing was uploaded.")?;
    refused(
        &[("a.zip", b"not one")],
        Kind::Wrong,
        "a.zip isn't a zip file, or it's damaged: it can't be unpacked. Download it again, or upload the files \
         that were in it.",
    )?;
    let empty = "is empty: there's nothing in it to read.";
    refused(&[("a.txt", b"")], Kind::Wrong, &format!("a.txt {empty}"))?;
    refused(&[("a.zip", b"")], Kind::Wrong, &format!("a.zip {empty}"))?;
    refused(
        &[("a.zip", &zip(&[]))],
        Kind::Wrong,
        &format!("a.zip {empty}"),
    )?;
    refused(
        &[("a.txt", b""), ("b.txt", b"")],
        Kind::Wrong,
        "These files are empty: there's nothing in them to read.",
    )?;
    let clashes =
        "clashes with another file in this upload (the same name, or a file named like a folder).";
    refused(
        &[("z.zip", &zip(&[("A", b"a")])), ("z/a", b"b")],
        Kind::Conflict,
        &format!("z/A {clashes}"),
    )?;
    set.limit(1000, 1000, 3);
    refused(
        &[
            ("z.zip", &zip(&[("a", b"a"), ("b", b"b"), ("c", b"c")])),
            ("d", b"d"),
        ],
        Kind::TooBig,
        "z.zip holds 3 files: more than an upload can hold (3 files).",
    )?;
    Ok(())
}

#[test]
fn a_helper_that_doesn_t_keep_to_its_rules_is_refused() -> Made<()> {
    let over = records::import::Refusal::OverLimit.said(Edition::Server);
    for lie in [
        Lie::TooMany,
        Lie::TooLong,
        Lie::TooMuch,
        Lie::Outside,
        Lie::Unclean,
        Lie::NoStart,
    ] {
        let helper = Arc::new(Unzipping {
            lie: Some(lie),
            ..Unzipping::default()
        });
        let set = Set::new(&format!("uploads-lie-{lie:?}"), helper)?;
        set.limit(1000, 2500, 4);
        let up = set.create()?;
        set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
        set.add(up, "kept", b"kept")?;
        let held = set.on_disk(up)?;
        match set.finish(up) {
            Err(ActionError::Said(said)) => {
                assert_eq!(
                    (said.kind, said.words.as_ref()),
                    (Kind::Unprocessable, over.as_str()),
                    "{lie:?}"
                );
            }
            other => return Err(format!("{lie:?}: {other:?}").into()),
        }
        assert_eq!(set.on_disk(up)?, held, "{lie:?}");
    }
    Ok(())
}

#[test]
fn what_the_helper_says_is_told() -> Made<()> {
    let half = "z.zip can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved.";
    let errors = [
        (
            WallError::Said("Its words.".into()),
            Kind::Wrong,
            "Its words.",
        ),
        (
            WallError::TooBig("Too big.".into()),
            Kind::TooBig,
            "Too big.",
        ),
        (WallError::Stopped, Kind::Conflict, "You stopped it."),
        (
            WallError::Busy { imports: true },
            Kind::Busy,
            "A file is being read. Try again when it's done.",
        ),
        (
            WallError::Crashed { at: String::new() },
            Kind::Unprocessable,
            half,
        ),
    ];
    for (n, (error, kind, words)) in errors.into_iter().enumerate() {
        let helper = Arc::new(Unzipping {
            fails: Some(error),
            ..Unzipping::default()
        });
        let set = Set::new(&format!("uploads-says-{n}"), helper)?;
        let up = set.create()?;
        set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
        match set.finish(up) {
            Err(ActionError::Said(said)) => {
                assert_eq!((said.kind, said.words.as_ref()), (kind, words));
            }
            other => return Err(format!("{words}: {other:?}").into()),
        }
        assert_eq!(set.on_disk(up)?.len(), 1);
    }
    Ok(())
}

const EXPORT: &[u8] =
    b"<HealthData locale=\"en\">\nSteps\nSexualActivity\nMenstrualFlow\n</HealthData>\n";
const WITHOUT_ACTIVITY: &[u8] =
    b"<HealthData locale=\"en\">\nSteps\nMenstrualFlow\n</HealthData>\n";
const WITHOUT_CYCLE: &[u8] = b"<HealthData locale=\"en\">\nSteps\n</HealthData>\n";

fn cycle(set: &Set, sealed: &str) -> Made<()> {
    write(&set.d, |w| {
        let row = settings::Set {
            key: "_cycle",
            value: settings::Value::Sealed(sealed),
            changed: AT,
            changed_by: None,
        };
        settings::set_profile(w, set.p, &row)
    })
}

#[test]
fn an_export_is_written_again_without_what_is_never_kept() -> Made<()> {
    for (on, kept) in [(true, WITHOUT_ACTIVITY), (false, WITHOUT_CYCLE)] {
        let set = Set::new(&format!("uploads-rewrite-{on}"), plain())?;
        cycle(&set, &format!(r#"{{"on": {on}}}"#))?;
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        set.add(up, "other.xml", b"<x>SexualActivity</x>")?;
        let done = set.finish(up)?;
        assert_eq!(set.held(up, "export.xml")?, kept);
        assert_eq!(set.held(up, "other.xml")?, b"<x>SexualActivity</x>");
        assert_eq!(done.bytes, u64::try_from(EXPORT.len())? + 21);
        assert_eq!(set.info(up)?.bytes, u64::try_from(kept.len())? + 21);
        assert_eq!(set.on_disk(up)?.len(), 2);
    }
    // nothing set is off, and one from a zip is written again too
    let set = Set::new("uploads-rewrite-unset", plain())?;
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("export.XML", EXPORT)]))?;
    set.finish(up)?;
    assert_eq!(set.held(up, "export.XML")?, WITHOUT_CYCLE);
    assert_eq!(set.on_disk(up)?.len(), 1);
    // one that can't be told keeps the cycle records, and is noted
    let set = Set::new("uploads-rewrite-untold", plain())?;
    cycle(&set, "not that")?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    set.finish(up)?;
    assert_eq!(set.held(up, "export.xml")?, WITHOUT_ACTIVITY);
    let noted = read(&set.d, |r| r.meta_sealed("cycle_refused"))?;
    assert!(noted.is_some());
    Ok(())
}

#[test]
fn an_export_that_can_t_be_written_again_isn_t_kept() -> Made<()> {
    let not = "1 uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep";
    let cases = [
        (
            WallError::Refused,
            Kind::Unprocessable,
            format!(
                "{not} (Refused): the file needed more time or memory than this server allows. The upload wasn't kept."
            ),
        ),
        (
            WallError::Late,
            Kind::Unprocessable,
            format!(
                "{not} (Refused): the file needed more time or memory than this server allows. The upload wasn't kept."
            ),
        ),
    ];
    for (n, (error, kind, words)) in cases.into_iter().enumerate() {
        let helper = Arc::new(Unzipping {
            fails: Some(error),
            ..Unzipping::default()
        });
        let set = Set::new(&format!("uploads-unwritten-{n}"), helper)?;
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        match set.finish(up) {
            Err(ActionError::Said(said)) => {
                assert_eq!((said.kind, said.words.as_ref()), (kind, words.as_str()));
            }
            other => return Err(format!("{words}: {other:?}").into()),
        }
        assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
        assert!(!set.folder(up).exists());
        assert_eq!(set.rows_of_files()?, 0);
        assert!(lines(&set.d, Some(set.p))?.is_empty());
    }
    // a reader that is busy leaves the upload to be finished again
    let helper = Arc::new(Unzipping {
        fails: Some(WallError::Busy { imports: false }),
        ..Unzipping::default()
    });
    let set = Set::new("uploads-unwritten-busy", helper)?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    said(
        set.finish(up),
        Kind::Busy,
        "Another page is being drawn. Try again.",
    );
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn an_export_of_sanguity_loses_what_isn_t_brought_in() -> Made<()> {
    for on in [true, false] {
        let set = Set::new(&format!("uploads-own-{on}"), plain())?;
        cycle(&set, &format!(r#"{{"on": {on}}}"#))?;
        let up = set.create()?;
        set.add(up, "out/data.json", b"{}")?;
        set.add(up, "out/README.txt", b"Sanguity export of Sample")?;
        set.add(up, "out/activity.json", b"[]")?;
        set.add(up, "out/cycle/cycle.json", b"[]")?;
        // not one: no such start
        set.add(up, "not/data.json", b"{}")?;
        set.add(up, "not/README.txt", b"Notes")?;
        set.add(up, "not/activity.json", b"[]")?;
        let done = set.finish(up)?;
        let mut want = paths(&[
            "out/data.json",
            "out/README.txt",
            "out/cycle/cycle.json",
            "not/data.json",
            "not/README.txt",
            "not/activity.json",
        ]);
        if !on {
            want.retain(|path| path != "out/cycle/cycle.json");
        }
        assert_eq!(done.paths, want);
        assert_eq!(set.on_disk(up)?.len(), want.len());
        assert_eq!(done.files, u64::try_from(want.len())?);
    }
    Ok(())
}

#[test]
fn a_start_removes_what_nothing_will_finish() -> Made<()> {
    let set = Set::new("uploads-start", plain())?;
    let ready = |state: Option<&str>| -> Made<UploadId> {
        let up = set.create()?;
        set.add(up, "a", b"a")?;
        set.finish(up)?;
        if let Some(state) = state {
            job(&set, up, state)?;
        }
        Ok(up)
    };
    let waiting = ready(None)?;
    let queued = ready(Some("queued"))?;
    let failed = ready(Some("failed"))?;
    let receiving = set.create()?;
    set.add(receiving, "a", b"a")?;
    let folder = set.folder(receiving);
    fs::write(folder.join("left.tmp"), b"x")?;
    let uploads = folder.parent().ok_or("a folder")?.to_owned();
    fs::create_dir(uploads.join(".discarding-9-00000000"))?;
    fs::create_dir(uploads.join("999"))?;
    assert_eq!(uploads::clean(&set.d, now(60)?)?, 0);
    let mut kept = [waiting, queued, receiving].map(|up| up.0.to_string());
    kept.sort();
    assert_eq!(names(&uploads)?, kept);
    assert_eq!(set.on_disk(receiving)?.len(), 1);
    assert_eq!(set.state(failed)?.as_deref(), Some("discarded"));
    assert_eq!(set.state(waiting)?.as_deref(), Some("ready"));
    // a day later, what no import ever took goes too
    assert_eq!(uploads::clean(&set.d, now(86_401)?)?, 1);
    assert_eq!(set.state(waiting)?.as_deref(), Some("discarded"));
    assert_eq!(set.state(queued)?.as_deref(), Some("ready"));
    assert_eq!(names(&uploads)?, [queued.0.to_string()]);
    Ok(())
}

#[test]
fn a_phone_s_person_uploads_too() -> Made<()> {
    let set = Set::on("uploads-phone", plain(), Edition::Phone)?;
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    assert_eq!(set.finish(up)?.paths, paths(&["a.txt"]));
    Ok(())
}

/// Gives one byte, having first done what a test does meanwhile
struct Meanwhile<F: FnMut()>(Option<F>, bool);

impl<F: FnMut()> Read for Meanwhile<F> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        if let Some(mut then) = self.0.take() {
            then();
        }
        if std::mem::replace(&mut self.1, true) {
            return Ok(0);
        }
        into.fill(1);
        Ok(1)
    }
}

#[test]
fn files_sent_at_once_don_t_pass_the_limits_together() -> Made<()> {
    let set = Set::new("uploads-at-once", plain())?;
    set.limit(1000, 1000, 1);
    let up = set.create()?;
    let mut from = Meanwhile(Some(|| assert!(set.add(up, "first", b"f").is_ok())), false);
    said(
        uploads::add(&set.d, &set.call()?, set.p, up, "second", &mut from),
        Kind::TooBig,
        "An upload can hold at most 1 files.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    set.limit(1000, 1000, 3);
    let up = set.create()?;
    let mut from = Meanwhile(Some(|| assert!(set.add(up, "a", b"f").is_ok())), false);
    said(
        uploads::add(&set.d, &set.call()?, set.p, up, "A", &mut from),
        Kind::Conflict,
        "A is in this upload already.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    // one of each upload
    assert_eq!(set.rows_of_files()?, 2);
    Ok(())
}

#[test]
fn what_the_upload_can_still_take_is_all_that_is_read() -> Made<()> {
    let set = Set::new("uploads-left", plain())?;
    set.limit(100, 150, 3);
    let up = set.create()?;
    set.add(up, "a", &[1; 90])?;
    let mut endless = Endless { given: 0 };
    said(
        uploads::add(&set.d, &set.call()?, set.p, up, "b", &mut endless),
        Kind::TooBig,
        "An upload can hold at most 150 bytes altogether.",
    );
    assert_eq!(endless.given, 61);
    Ok(())
}

#[test]
fn what_an_import_or_an_export_holds_stays() -> Made<()> {
    let set = Set::new("uploads-held", plain())?;
    let ready = || -> Made<UploadId> {
        let up = set.create()?;
        set.add(up, "a", b"a")?;
        set.finish(up)?;
        Ok(up)
    };
    let saved = |up: UploadId, importer: &str, summary: Option<&str>| -> Made<()> {
        let summary = summary.map(|text| {
            let options = json::Options {
                max_depth: 4,
                keep_decimals: false,
            };
            json::read(text, &options).map(|read| KeptSpacedAscii(read.value))
        });
        let summary = summary.transpose()?;
        write(&set.d, |w| {
            let import = imports::insert(
                w,
                set.p,
                &imports::New {
                    id: None,
                    at: AT,
                    origin: "made-up",
                    format: importer,
                    meta: None,
                    synced: None,
                    connection_id: None,
                    note: None,
                    name: None,
                    created_by: None,
                },
            )?;
            let mut new = new_job(up, "done");
            (new.importer, new.import_id) = (Some(importer), Some(import));
            new.summary = summary.as_ref();
            jobs::insert(w, set.p, &new)?;
            Ok(())
        })
    };
    let chooses = records::import::IMPORTERS
        .iter()
        .find(|one| one.flags.chooses.is_some())
        .ok_or("one that chooses")?
        .name;
    // saved as an import
    let held = ready()?;
    saved(held, "carespace", Some(r#"{"files": []}"#))?;
    // chosen from: its file goes, but where an earlier version kept it with the import
    let chosen = ready()?;
    saved(chosen, chooses, Some(r#"{"files": ["a"]}"#))?;
    let before = ready()?;
    saved(before, chooses, Some("{}"))?;
    // put back from an export, and never read
    let back = ready()?;
    write(&set.d, |w| {
        rows_uploads::update(w, set.p, back.0, &[rows_uploads::Change::PutBack(1)]).map(drop)
    })?;
    uploads::clean(&set.d, now(86_401)?)?;
    let state = |up| set.state(up);
    assert_eq!(state(held)?.as_deref(), Some("ready"));
    assert_eq!(state(chosen)?.as_deref(), Some("discarded"));
    assert_eq!(state(before)?.as_deref(), Some("ready"));
    assert_eq!(state(back)?.as_deref(), Some("ready"));
    Ok(())
}

#[test]
fn a_setting_changed_as_it_is_finished_is_the_one_kept_to() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-setting-changed", Arc::clone(&helper))?);
    cycle(&set, r#"{"on": true}"#)?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let other = Arc::clone(&set);
    let mut once = true;
    if let Ok(mut watch) = helper.watch.lock() {
        *watch = Some(Box::new(move || {
            if std::mem::take(&mut once) {
                assert!(cycle(&other, r#"{"on": false}"#).is_ok());
            }
        }));
    }
    set.finish(up)?;
    assert_eq!(set.held(up, "export.xml")?, WITHOUT_CYCLE);
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn a_copy_or_a_file_too_long_for_what_it_is_of_is_refused() -> Made<()> {
    let over = records::import::Refusal::OverLimit.said(Edition::Server);
    let helper = Arc::new(Unzipping {
        lie: Some(Lie::TooFar),
        ..Unzipping::default()
    });
    let set = Set::new("uploads-too-far", helper)?;
    set.d.set_limits(UploadLimits {
        zip_ratio: 1,
        ..UploadLimits::of(Edition::Server)
    });
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
    said(set.finish(up), Kind::Unprocessable, &over);
    assert_eq!(set.on_disk(up)?.len(), 1);

    let helper = Arc::new(Unzipping {
        lie: Some(Lie::Longer),
        ..Unzipping::default()
    });
    let set = Set::new("uploads-longer", helper)?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let not = "1 uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep";
    let words = format!(
        "{not} (Refused): the file needed more time or memory than this server allows. The upload wasn't kept."
    );
    said(set.finish(up), Kind::Unprocessable, &words);
    assert!(!set.folder(up).exists());

    Ok(())
}

/// A helper that fails so, or does not keep to its rules
fn helper(lie: Option<Lie>, fails: Option<WallError>) -> Arc<Unzipping> {
    Arc::new(Unzipping {
        lie,
        fails,
        ..Unzipping::default()
    })
}

fn watch(helper: &Unzipping, then: impl FnMut() + Send + 'static) {
    if let Ok(mut watch) = helper.watch.lock() {
        *watch = Some(Box::new(then));
    }
}

fn meanwhile(helper: &Unzipping, then: impl FnMut() + Send + 'static) {
    if let Ok(mut meanwhile) = helper.meanwhile.lock() {
        *meanwhile = Some(Box::new(then));
    }
}

/// `left` bytes, doing `then` once `at` of them are given
struct Midway<F: FnMut()> {
    left: u64,
    given: u64,
    at: u64,
    then: Option<F>,
}

impl<F: FnMut()> Midway<F> {
    fn new(left: u64, at: u64, then: F) -> Midway<F> {
        Midway {
            left,
            given: 0,
            at,
            then: Some(then),
        }
    }
}

impl<F: FnMut()> Read for Midway<F> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        if self.given >= self.at
            && let Some(mut then) = self.then.take()
        {
            then();
        }
        let count = usize::try_from(self.left).map_or(into.len(), |left| left.min(into.len()));
        into.get_mut(..count).unwrap_or_default().fill(1);
        self.left -= count as u64;
        self.given += count as u64;
        Ok(count)
    }
}

fn send(
    set: &Set,
    by: UserId,
    up: UploadId,
    rel: &str,
    from: &mut dyn Read,
) -> Result<(), ActionError> {
    let c = set.by(by).map_err(|_| ActionError::Unreadable)?;
    uploads::add(&set.d, &c, set.p, up, rel, from).map(drop)
}

fn megabytes(n: u64) -> Vec<u8> {
    vec![1; usize::try_from(n * MIB).unwrap_or(0)]
}

#[test]
fn a_part_of_the_disk_is_left_free() -> Made<()> {
    let set = Set::new("uploads-reserve", plain())?;
    let up = set.create()?;
    // a twentieth of the disk
    set.d.set_room(|_| {
        Ok(Space {
            free: 5 * MIB,
            total: 100 * MIB,
        })
    });
    said(set.add(up, "a", b"a"), Kind::NoRoom, NOT_SAVED);
    set.d.set_room(|_| {
        Ok(Space {
            free: 6 * MIB,
            total: 100 * MIB,
        })
    });
    set.add(up, "a", b"a")?;
    // a gigabyte of a large one
    set.d.set_room(|_| {
        Ok(Space {
            free: 1024 * MIB,
            total: 100 * 1024 * MIB,
        })
    });
    said(set.add(up, "b", b"b"), Kind::NoRoom, NOT_SAVED);
    set.d.set_room(|_| {
        Ok(Space {
            free: 1025 * MIB,
            total: 100 * 1024 * MIB,
        })
    });
    set.add(up, "b", b"b")?;
    assert_eq!(set.on_disk(up)?.len(), 2);
    Ok(())
}

#[test]
fn one_account_s_files_on_their_way_are_half_of_what_may_be_taken() -> Made<()> {
    let set = Set::new("uploads-half", plain())?;
    let kim = user(&set.d, "kim", false)?;
    member(&set.d, set.p, kim, Role::Editor)?;
    let up = set.create()?;
    let theirs = uploads::create(&set.d, &set.by(kim)?, set.p)?.value;
    set.d.set_room(|_| Ok(space(6 * MIB)));
    said(set.add(up, "a", &megabytes(4)), Kind::NoRoom, NOT_SAVED);
    assert_eq!(set.on_disk(up)?, Vec::<String>::new());
    // what is saved is no longer on its way
    set.add(up, "b", &megabytes(2))?;
    set.add(up, "c", &megabytes(2))?;
    // two of one account's at once
    let mut inner = None;
    {
        let mut from = Midway::new(2 * MIB, 2 * MIB, || {
            inner = Some(set.add(up, "e", &megabytes(3)));
        });
        send(&set, set.u, up, "d", &mut from)?;
    }
    said(inner.ok_or("added")?, Kind::NoRoom, NOT_SAVED);
    // nor into another upload of its own
    let second = set.create()?;
    let mut inner = None;
    {
        let mut from = Midway::new(2 * MIB, 2 * MIB, || {
            inner = Some(set.add(second, "e", &megabytes(3)));
        });
        send(&set, set.u, up, "h", &mut from)?;
    }
    said(inner.ok_or("added")?, Kind::NoRoom, NOT_SAVED);
    // another account's is counted to it alone
    let mut inner = None;
    {
        let mut from = Midway::new(2 * MIB, 2 * MIB, || {
            let bytes = megabytes(3);
            inner = Some(send(&set, kim, theirs, "f", &mut bytes.as_slice()));
        });
        send(&set, set.u, up, "g", &mut from)?;
    }
    assert!(inner.ok_or("added")?.is_ok());
    Ok(())
}

/// What is left free has already lost what is on its way, so that counts in what may be taken, whoever sends it
#[test]
fn what_others_have_on_the_way_counts_in_what_may_be_taken() -> Made<()> {
    static FREE: AtomicU64 = AtomicU64::new(8 * MIB);
    let set = Set::new("uploads-may", plain())?;
    let kim = user(&set.d, "kim", false)?;
    member(&set.d, set.p, kim, Role::Editor)?;
    let up = set.create()?;
    let theirs = uploads::create(&set.d, &set.by(kim)?, set.p)?.value;
    set.d.set_room(|_| Ok(space(FREE.load(Ordering::SeqCst))));
    let mut inner = None;
    {
        let mut from = Midway::new(4 * MIB, 4 * MIB, || {
            FREE.store(2 * MIB, Ordering::SeqCst);
            inner = Some(set.add(up, "a", &vec![1; 3 << 19]));
        });
        send(&set, kim, theirs, "b", &mut from)?;
    }
    assert!(inner.ok_or("added")?.is_ok());
    Ok(())
}

#[test]
fn room_is_asked_again_as_a_file_is_written() -> Made<()> {
    static FREE: AtomicU64 = AtomicU64::new(8 * MIB);
    let set = Set::new("uploads-asked-again", plain())?;
    let up = set.create()?;
    set.d.set_room(|_| Ok(space(FREE.load(Ordering::SeqCst))));
    let mut from = Midway::new(3 * MIB, 64 * 1024, || FREE.store(0, Ordering::SeqCst));
    said(
        send(&set, set.u, up, "a", &mut from),
        Kind::NoRoom,
        NOT_SAVED,
    );
    assert!(from.given <= 2 * MIB, "{}", from.given);
    assert_eq!(set.on_disk(up)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn room_is_asked_again_as_a_zip_is_unpacked() -> Made<()> {
    static FREE: AtomicU64 = AtomicU64::new(8 * MIB);
    for edition in [Edition::Server, Edition::Phone] {
        FREE.store(8 * MIB, Ordering::SeqCst);
        let helper = plain();
        let set = Set::on(
            &format!("uploads-full-unpack-{edition:?}"),
            Arc::clone(&helper),
            edition,
        )?;
        let up = set.create()?;
        set.add(up, "z.zip", &zip(&[("a", &megabytes(3))]))?;
        let held = set.on_disk(up)?;
        set.d.set_room(|_| Ok(space(FREE.load(Ordering::SeqCst))));
        watch(&helper, || FREE.store(0, Ordering::SeqCst));
        match set.finish(up) {
            Err(ActionError::Said(said)) => {
                assert_eq!(said.kind, Kind::NoRoom);
                if edition == Edition::Server {
                    assert_eq!(said.words, NOT_UNPACKED);
                } else {
                    let start = "There isn't enough space on this phone to unpack this: it needs more than ";
                    let end = " free. Nothing was saved. Free some space, then add it again.";
                    assert!(said.words.starts_with(start), "{}", said.words);
                    assert!(said.words.ends_with(end), "{}", said.words);
                }
            }
            other => return Err(format!("{other:?}").into()),
        }
        assert_eq!(set.on_disk(up)?, held);
        assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    }
    Ok(())
}

#[test]
fn files_of_one_upload_on_their_way_are_counted_together() -> Made<()> {
    let set = Set::new("uploads-together", plain())?;
    set.limit(4 * MIB, 3 * MIB, 10);
    let up = set.create()?;
    let mut inner = None;
    {
        let mut from = Midway::new(2 * MIB, 2 * MIB, || {
            inner = Some(set.add(up, "b", &megabytes(2)));
        });
        send(&set, set.u, up, "a", &mut from)?;
    }
    said(
        inner.ok_or("added")?,
        Kind::TooBig,
        "An upload can hold at most 3 MB altogether.",
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn an_account_has_at_most_20_uploads_being_sent_on_a_profile() -> Made<()> {
    let set = Set::new("uploads-twenty", plain())?;
    let kim = user(&set.d, "kim", false)?;
    member(&set.d, set.p, kim, Role::Editor)?;
    let mut last = set.create()?;
    for _ in 1..20 {
        last = set.create()?;
    }
    said(
        uploads::create(&set.d, &set.call()?, set.p),
        Kind::TooMany,
        "You have 20 uploads still being sent on this profile: finish or discard one first.",
    );
    uploads::create(&set.d, &set.by(kim)?, set.p)?;
    set.add(last, "a", b"a")?;
    set.finish(last)?;
    set.create()?;
    assert!(set.create().is_err());
    Ok(())
}

#[test]
fn only_who_began_an_upload_adds_to_it_or_finishes_it() -> Made<()> {
    let set = Set::new("uploads-own-account", plain())?;
    let kim = user(&set.d, "kim", false)?;
    member(&set.d, set.p, kim, Role::Editor)?;
    let up = set.create()?;
    set.add(up, "x/prep/only-me.json", b"{}")?;
    set.add(up, "a.txt", b"a")?;
    for rel in ["x/prep/only-me.json", "y/prep/only-me.json", "a.txt"] {
        let sent = send(&set, kim, up, rel, &mut io::empty());
        said(sent, Kind::Forbidden, THEIRS);
    }
    said(
        uploads::finish(&set.d, &set.by(kim)?, set.p, up, true),
        Kind::Forbidden,
        THEIRS,
    );
    let told = uploads::info(&set.d, &set.by(kim)?, set.p, up)?;
    assert_eq!(
        (told.files, told.bytes, told.paths),
        (1, 1, paths(&["a.txt"]))
    );
    assert_eq!(set.finish(up)?.files, 2);
    let told = uploads::info(&set.d, &set.by(kim)?, set.p, up)?;
    assert_eq!(told.paths, paths(&["a.txt"]));
    uploads::discard(&set.d, &set.by(kim)?, set.p, up)?;
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
    Ok(())
}

#[test]
fn an_export_s_root_is_looked_for_in_its_first_mebibyte() -> Made<()> {
    let head = usize::try_from(MIB)?;
    for (at, kept) in [(head - 11, false), (head - 10, true), (300_000, false)] {
        let set = Set::new(&format!("uploads-head-{at}"), plain())?;
        let up = set.create()?;
        let mut export = vec![b' '; at - 1];
        export.push(b'\n');
        export.extend(b"<HealthData>\nSexualActivity\n</HealthData>\n");
        set.add(up, "export.xml", &export)?;
        set.finish(up)?;
        let word = b"SexualActivity";
        let found = set
            .held(up, "export.xml")?
            .windows(word.len())
            .any(|w| w == word);
        assert_eq!(found, kept, "{at}");
    }
    Ok(())
}

#[test]
fn a_zip_named_as_a_folder_s_own_mark_is_unpacked_into_the_folder_it_names() -> Made<()> {
    for (name, into) in [("d/.zip", "d/a"), ("d/..zip", "d/a"), ("..zip", "a")] {
        let set = Set::new(&format!("uploads-mark-{}", name.len()), plain())?;
        let up = set.create()?;
        set.add(up, name, &zip(&[("a", b"a")]))?;
        set.add(up, "x", b"x")?;
        assert_eq!(set.finish(up)?.paths, paths(&["x", into]), "{name}");
    }
    Ok(())
}

#[test]
fn a_deletion_of_cycle_records_reaches_an_upload_begun_before_it() -> Made<()> {
    let purge = |rest: &str| format!(r#"{{"on": true, {rest}}}"#);
    // the first upload of a data folder is number 1
    let cases = [
        (
            purge(r#""purge": "p", "purge_upto": [1, 0, 0]"#),
            WITHOUT_CYCLE,
        ),
        (
            purge(r#""purge": "p", "purge_upto": [9, 0, 0], "purge_at": 1"#),
            WITHOUT_CYCLE,
        ),
        (
            purge(r#""purge": "p", "purge_upto": [0, 9, 9]"#),
            WITHOUT_ACTIVITY,
        ),
        (
            purge(r#""purge": "p", "purge_at": 4000000000"#),
            WITHOUT_CYCLE,
        ),
        (
            purge(r#""purge": "p", "purge_upto": [9, 0], "purge_at": 4000000000"#),
            WITHOUT_CYCLE,
        ),
        (
            purge(&format!(r#""purge": "p", "purge_at": {AT}"#)),
            WITHOUT_CYCLE,
        ),
        (purge(r#""purge": "p", "purge_at": 1"#), WITHOUT_ACTIVITY),
        (
            purge(r#""purge": null, "purge_upto": [9, 0, 0]"#),
            WITHOUT_ACTIVITY,
        ),
    ];
    for (n, (setting, kept)) in cases.into_iter().enumerate() {
        let set = Set::new(&format!("uploads-purge-{n}"), plain())?;
        cycle(&set, &setting)?;
        let up = set.create()?;
        assert_eq!(up.0, 1);
        set.add(up, "export.xml", EXPORT)?;
        set.finish(up)?;
        assert_eq!(set.held(up, "export.xml")?, kept, "{setting}");
    }
    Ok(())
}

#[test]
fn a_deletion_asked_as_an_upload_is_finished_reaches_it() -> Made<()> {
    for (n, after) in [
        r#"{"on": true, "purge": "p", "purge_upto": [1, 0, 0]}"#,
        r#"{"on": true, "changed": 2}"#,
    ]
    .into_iter()
    .enumerate()
    {
        let helper = plain();
        let set = Arc::new(Set::new(
            &format!("uploads-purged-{n}"),
            Arc::clone(&helper),
        )?);
        cycle(&set, r#"{"on": true, "changed": 1}"#)?;
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        let other = Arc::clone(&set);
        let mut once = true;
        watch(&helper, move || {
            if std::mem::take(&mut once) {
                assert!(cycle(&other, after).is_ok());
            }
        });
        set.finish(up)?;
        let kept = if n == 0 {
            WITHOUT_CYCLE
        } else {
            WITHOUT_ACTIVITY
        };
        assert_eq!(set.held(up, "export.xml")?, kept);
        // made a second time, whatever had changed
        assert_eq!(helper.within.lock().map_err(|_| "held")?.len(), 2);
    }
    Ok(())
}

#[test]
fn with_tracking_off_an_export_that_can_t_be_read_isn_t_kept() -> Made<()> {
    let why = "This file isn't well-formed XML.";
    let unread = || helper(None, Some(WallError::Said(why.into())));
    let set = Set::new("uploads-unread-off", unread())?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let words = format!("export.xml: {why} The upload wasn't kept.");
    said(set.finish(up), Kind::Unprocessable, &words);
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
    assert!(!set.folder(up).exists());
    assert_eq!(set.rows_of_files()?, 0);
    // with it on, as it came: its import says so
    let set = Set::new("uploads-unread-on", unread())?;
    cycle(&set, r#"{"on": true}"#)?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    set.finish(up)?;
    assert_eq!(set.held(up, "export.xml")?, EXPORT);
    Ok(())
}

#[test]
fn a_damaged_export_isn_t_kept() -> Made<()> {
    let words = "1 uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep \
                 (KeyError_): most often there isn't room on the server's disk for the copy. The upload wasn't kept: \
                 try again once there's room.";
    let long = [b"<HealthData>\n".as_slice(), &megabytes(2)].concat();
    // the first part, and one past what is looked at first
    for (n, at) in [40, 19 + 1_048_592 + 40].into_iter().enumerate() {
        let set = Set::new(&format!("uploads-damaged-{n}"), plain())?;
        let up = set.create()?;
        set.add(up, "export.xml", &long)?;
        let file = set.folder(up).join(&set.on_disk(up)?[0]);
        let mut stored = fs::read(&file)?;
        stored[at] ^= 1;
        fs::write(&file, stored)?;
        said(set.finish(up), Kind::NoRoom, words);
        assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
    }
    Ok(())
}

#[test]
fn a_copy_that_doesn_t_fit_what_is_said_of_it_is_refused() -> Made<()> {
    let words = "1 uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep \
                 (Refused): the file needed more time or memory than this server allows. The upload wasn't kept.";
    for lie in [Lie::Shorter, Lie::Same] {
        let set = Set::new(&format!("uploads-copy-{lie:?}"), helper(Some(lie), None))?;
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        said(set.finish(up), Kind::Unprocessable, words);
    }
    Ok(())
}

#[test]
fn the_helper_s_words_are_told_short_and_plain() -> Made<()> {
    let long = format!("a\u{1b}\u{202e}b\n{}", "x".repeat(1000));
    let short = format!("ab{}", "x".repeat(498));
    for (n, error) in [WallError::Said(long.clone()), WallError::TooBig(long)]
        .into_iter()
        .enumerate()
    {
        let set = Set::new(&format!("uploads-words-{n}"), helper(None, Some(error)))?;
        let up = set.create()?;
        set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
        match set.finish(up) {
            Err(ActionError::Said(said)) => assert_eq!(said.words, short),
            other => return Err(format!("{other:?}").into()),
        }
    }
    Ok(())
}

#[test]
fn an_upload_holds_at_most_100_zips_and_20_exports() -> Made<()> {
    let set = Set::new("uploads-many-zips", plain())?;
    let up = set.create()?;
    let one = zip(&[("a", b"a")]);
    for n in 0..100 {
        set.add(up, &format!("{n}.zip"), &one)?;
    }
    set.add(up, "last.zip", &one)?;
    said(
        set.finish(up),
        Kind::TooBig,
        "An upload can hold at most 100 zips.",
    );
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    let up = set.create()?;
    for n in 0..100 {
        set.add(up, &format!("{n}.zip"), &one)?;
    }
    assert_eq!(set.finish(up)?.files, 100);

    for (count, taken) in [(20, true), (21, false)] {
        let set = Set::new(&format!("uploads-exports-{count}"), plain())?;
        let up = set.create()?;
        let names: Vec<String> = (0..count).map(|n| format!("{n}.xml")).collect();
        let files: Vec<(&str, &[u8])> = names.iter().map(|n| (n.as_str(), EXPORT)).collect();
        set.add(up, "z.zip", &zip(&files[..count / 2]))?;
        for (name, bytes) in &files[count / 2..] {
            set.add(up, name, bytes)?;
        }
        if taken {
            set.finish(up)?;
        } else {
            said(
                set.finish(up),
                Kind::TooBig,
                "An upload can hold at most 20 Apple Health exports.",
            );
            assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
            assert_eq!(set.on_disk(up)?.len(), 1 + count - count / 2);
        }
    }
    Ok(())
}

#[test]
fn a_finish_has_one_time_for_all_its_jobs() -> Made<()> {
    let helper = plain();
    let set = Set::new("uploads-time", Arc::clone(&helper))?;
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("export.xml", EXPORT)]))?;
    set.d.set_finish_times(Duration::ZERO, Duration::ZERO);
    let late = WallError::Late.said(Edition::Server);
    said(set.finish(up), Kind::Unprocessable, &late);
    assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
    assert_eq!(set.on_disk(up)?.len(), 1);
    set.d
        .set_finish_times(Duration::from_secs(1800), Duration::ZERO);
    set.finish(up)?;
    let given = helper.within.lock().map_err(|_| "held")?.clone();
    assert_eq!(given.len(), 2);
    assert!(given[1] <= given[0] && given[0] <= Duration::from_secs(1800));
    assert!(given[1] > Duration::from_secs(1700), "{given:?}");
    Ok(())
}

#[test]
fn another_account_finishes_meanwhile() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-two-accounts", Arc::clone(&helper))?);
    let kim = user(&set.d, "kim", false)?;
    member(&set.d, set.p, kim, Role::Editor)?;
    set.d
        .set_finish_times(Duration::from_secs(1800), Duration::ZERO);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a.txt", b"a")]))?;
    let theirs = uploads::create(&set.d, &set.by(kim)?, set.p)?.value;
    send(&set, kim, theirs, "b", &mut b"b".as_slice())?;
    let other = Arc::clone(&set);
    meanwhile(&helper, move || {
        let c = other.by(kim);
        assert!(c.is_ok_and(|c| uploads::finish(&other.d, &c, other.p, theirs, true).is_ok()));
    });
    set.finish(up)?;
    Ok(())
}

#[test]
fn what_is_done_stops_where_access_ends() -> Made<()> {
    let out = |set: &Set| {
        let (p, u) = (set.p, set.u);
        write(&set.d, |w| memberships::delete(w, p, u.0).map(drop))
    };
    let helper_of = plain();
    let set = Arc::new(Set::new("uploads-access", Arc::clone(&helper_of))?);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a", b"a"), ("b", b"b"), ("c", b"c")]))?;
    let sent = Arc::new(AtomicU64::new(0));
    let (other, count) = (Arc::clone(&set), Arc::clone(&sent));
    watch(&helper_of, move || {
        if count.fetch_add(1, Ordering::SeqCst) == 0 {
            assert!(out(&other).is_ok());
        }
    });
    assert!(matches!(set.finish(up), Err(ActionError::Denied(_))));
    // the first file, and the start of the second
    assert_eq!(sent.load(Ordering::SeqCst), 3);
    assert_eq!(set.on_disk(up)?.len(), 1);

    // and nothing else is said to one who is out
    let helper_of = helper(None, Some(WallError::Said("Its words.".into())));
    let set = Arc::new(Set::new("uploads-access-said", Arc::clone(&helper_of))?);
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    cycle(&set, r#"{"on": true}"#)?;
    set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
    let other = Arc::clone(&set);
    meanwhile(&helper_of, move || assert!(out(&other).is_ok()));
    assert!(matches!(set.finish(up), Err(ActionError::Denied(_))));
    Ok(())
}

#[test]
fn a_reader_that_waits_is_stopped_once_the_upload_is_gone() -> Made<()> {
    let helper_of = helper(Some(Lie::Waits), None);
    let set = Arc::new(Set::new("uploads-waits", Arc::clone(&helper_of))?);
    let up = set.create()?;
    set.add(up, "z.zip", &zip(&[("a", b"a")]))?;
    let other = Arc::clone(&set);
    meanwhile(&helper_of, move || assert!(other.discard(up).is_ok()));
    let sent = Arc::new(AtomicU64::new(0));
    let count = Arc::clone(&sent);
    watch(&helper_of, move || {
        count.fetch_add(1, Ordering::SeqCst);
    });
    said(set.finish(up), Kind::Conflict, "This upload was discarded.");
    assert_eq!(sent.load(Ordering::SeqCst), 1);
    Ok(())
}

#[test]
fn a_profile_s_folder_that_is_gone_isn_t_made_again() -> Made<()> {
    let set = Set::new("uploads-gone-profile", plain())?;
    let up = set.create()?;
    let profile = set.d.store().folder().profile(set.p.0);
    fs::remove_dir_all(&profile)?;
    assert!(set.add(up, "a", b"a").is_err());
    assert!(!profile.exists());
    Ok(())
}

#[test]
fn a_phone_quotes_a_file_s_name() -> Made<()> {
    let set = Set::on("uploads-phone-names", plain(), Edition::Phone)?;
    let up = set.create()?;
    set.add(up, "a.txt", b"")?;
    said(
        set.add(up, "a.txt", b""),
        Kind::Conflict,
        "\u{201c}a.txt\u{201d} is in this upload already.",
    );
    said(
        set.finish(up),
        Kind::Wrong,
        "\u{201c}a.txt\u{201d} is empty: there's nothing in it to read.",
    );
    set.d.set_room(|_| Ok(space(0)));
    said(
        set.add(up, "b", b"b"),
        Kind::NoRoom,
        "There isn't enough space on this phone for this file. Nothing was saved. Free some space, then add it again.",
    );
    Ok(())
}

/// What is in each file of a folder
fn contents(folder: &Path) -> Made<Vec<(String, Vec<u8>)>> {
    let mut found = Vec::new();
    for name in names(folder)? {
        found.push((name.clone(), fs::read(folder.join(name))?));
    }
    Ok(found)
}

/// The names the manifest of a ready upload lists
fn named(set: &Set, up: UploadId) -> Made<Vec<String>> {
    let Value::Array(entries) = set.manifest(up)? else {
        return Err("no list".into());
    };
    let mut named = Vec::new();
    for entry in entries {
        if let Value::Object(entry) = entry
            && let Some(Value::Str(file)) = entry.get("f")
        {
            named.push(file.clone());
        }
    }
    named.sort();
    Ok(named)
}

/// A file as a stop may leave one: whole, under a name of its own, that no row has
const STRAY: &str = "0123456789abcdef0123456789abcdef";

fn spoil(set: &Set, table: &str, id: i64, column: &str) -> Made<()> {
    let change = Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![(column.to_owned(), Cell::Text("not a number".to_owned()))],
    };
    Ok(raw::change(set.d.store(), &[change])?)
}

/// Spoils the row of the first file of an upload
fn spoil_file(set: &Set, up: UploadId) -> Made<()> {
    let p = set.p;
    let row = read(&set.d, |r| {
        let mut rows = upload_files::of_profile(r, p)?;
        Ok(rows.find_map(|row| row.ok().filter(|row| row.upload_id == up.0)))
    })?;
    let change = Change::Update {
        table: "upload_files".to_owned(),
        key: vec![(
            "rowid".to_owned(),
            Cell::Int(row.ok_or("a file's row")?.rowid),
        )],
        cells: vec![("bytes".to_owned(), Cell::Text("not a number".to_owned()))],
    };
    Ok(raw::change(set.d.store(), &[change])?)
}

#[test]
fn a_start_removes_what_a_stop_left_at_any_step() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-stop-steps", Arc::clone(&helper))?);
    let up = set.create()?;
    set.add(
        up,
        "z.zip",
        &zip(&[("export.xml", EXPORT), ("a.txt", b"a")]),
    )?;
    set.add(up, "b.xml", EXPORT)?;
    // what was on disk at any step of a finish
    let seen = Arc::new(Mutex::new(std::collections::BTreeMap::new()));
    let (other, kept) = (Arc::clone(&set), Arc::clone(&seen));
    let keep = move || {
        if let (Ok(found), Ok(mut kept)) = (contents(&other.folder(up)), kept.lock()) {
            kept.extend(found);
        }
    };
    keep();
    watch(&helper, keep);
    set.finish(up)?;
    let listed = named(&set, up)?;
    assert_eq!(set.on_disk(up)?, listed);
    // all of it there again, as a stop before any removal leaves it
    for (name, bytes) in seen.lock().map_err(|_| "held")?.iter() {
        fs::write(set.folder(up).join(name), bytes)?;
    }
    assert!(set.on_disk(up)?.len() >= listed.len() + 2);
    uploads::clean(&set.d, now(60)?)?;
    assert_eq!(set.on_disk(up)?, listed);
    for path in ["z/export.xml", "z/a.txt", "b.xml"] {
        set.held(up, path)?;
    }
    // and while it is still being sent
    let up = set.create()?;
    set.add(up, "a", b"a")?;
    let held = set.on_disk(up)?;
    fs::write(set.folder(up).join(STRAY), b"x")?;
    uploads::clean(&set.d, now(60)?)?;
    assert_eq!(set.on_disk(up)?, held);
    Ok(())
}

#[test]
fn a_start_leaves_a_folder_whose_files_can_t_all_be_told() -> Made<()> {
    let set = Set::new("uploads-untold-files", plain())?;
    let spoilt = set.create()?;
    set.add(spoilt, "a", b"a")?;
    let other = set.create()?;
    set.add(other, "a", b"a")?;
    for up in [spoilt, other] {
        fs::write(set.folder(up).join(STRAY), b"x")?;
    }
    spoil_file(&set, spoilt)?;
    uploads::clean(&set.d, now(60)?)?;
    assert_eq!(set.on_disk(spoilt)?.len(), 2);
    assert_eq!(set.on_disk(other)?.len(), 1);
    // nor is any folder where an upload's own row can't be read
    fs::create_dir(set.folder(other).with_file_name("999"))?;
    spoil(&set, "uploads", other.0, "created")?;
    uploads::clean(&set.d, now(60)?)?;
    assert!(set.folder(other).with_file_name("999").exists());
    Ok(())
}

#[test]
fn one_row_that_can_t_be_read_holds_up_nothing_else() -> Made<()> {
    let set = Set::new("uploads-one-row", plain())?;
    let spoilt = set.create()?;
    set.add(spoilt, "a", b"a")?;
    let other = set.create()?;
    set.add(other, "a", b"a")?;
    spoil_file(&set, spoilt)?;
    assert_eq!(set.info(other)?.paths, paths(&["a"]));
    assert_eq!(set.finish(other)?.files, 1);
    set.discard(spoilt)?;
    assert!(!set.folder(spoilt).exists());
    let stale = set.create()?;
    set.add(stale, "a", b"a")?;
    spoil_file(&set, stale)?;
    let another = set.create()?;
    set.add(another, "a", b"a")?;
    assert_eq!(uploads::clean(&set.d, now(86_401)?)?, 2);
    assert_eq!((set.state(stale)?, set.state(another)?), (None, None));
    assert_eq!(set.rows_of_files()?, 0);
    Ok(())
}

#[test]
fn a_start_follows_no_link_and_takes_no_other_number_for_a_profile() -> Made<()> {
    let set = Set::new("uploads-links", plain())?;
    let up = set.create()?;
    let linked = set.create()?;
    let profiles = set.d.store().folder().data().join("profiles");
    let elsewhere = set.d.store().folder().data().join("elsewhere");
    fs::create_dir_all(&elsewhere)?;
    fs::write(elsewhere.join("left.tmp"), b"x")?;
    fs::write(elsewhere.join(STRAY), b"x")?;
    fs::remove_dir(set.folder(linked))?;
    std::os::unix::fs::symlink(&elsewhere, set.folder(linked))?;
    std::os::unix::fs::symlink(elsewhere.join(STRAY), set.folder(up).join(STRAY))?;
    let odd = profiles.join(format!("0{}", set.p.0)).join("uploads/999");
    fs::create_dir_all(&odd)?;
    uploads::clean(&set.d, now(60)?)?;
    assert_eq!(names(&elsewhere)?, [STRAY, "left.tmp"]);
    assert_eq!(set.on_disk(up)?, [STRAY]);
    assert!(odd.exists());
    Ok(())
}

#[test]
fn a_start_keeps_a_stored_document_and_what_is_set_aside_for_an_open_job() -> Made<()> {
    let set = Set::new("uploads-kept-for", plain())?;
    let ready = || -> Made<UploadId> {
        let up = set.create()?;
        set.add(up, "a", b"a")?;
        set.finish(up)?;
        Ok(up)
    };
    let (document, aside, reading) = (ready()?, ready()?, ready()?);
    let path = set.folder(document).join(&named(&set, document)?[0]);
    write(&set.d, |w| {
        let new = documents::New {
            id: "d1",
            path: &path.display().to_string(),
            ext: "pdf",
            import_id: None,
            sha: None,
            rules_run: 0,
        };
        documents::insert(w, set.p, &new).map(drop)
    })?;
    // and a stored document no list names
    fs::write(set.folder(document).join(STRAY), b"x")?;
    write(&set.d, |w| {
        let new = documents::New {
            id: "d2",
            path: &set.folder(document).join(STRAY).display().to_string(),
            ext: "pdf",
            import_id: None,
            sha: None,
            rules_run: 0,
        };
        documents::insert(w, set.p, &new).map(drop)
    })?;
    write(&set.d, |w| {
        let mut new = new_job(reading, "queued");
        new.aside = Some(aside.0);
        jobs::insert(w, set.p, &new)?;
        Ok(())
    })?;
    uploads::clean(&set.d, now(86_401)?)?;
    for (up, files) in [(document, 2), (aside, 1), (reading, 1)] {
        assert_eq!(set.state(up)?.as_deref(), Some("ready"), "{up:?}");
        assert_eq!(set.on_disk(up)?.len(), files);
    }
    Ok(())
}

/// A reader that is interrupted once, then gives one byte
struct Interrupted(u8);

impl Read for Interrupted {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        self.0 += 1;
        match self.0 {
            1 => Err(io::ErrorKind::Interrupted.into()),
            2 => {
                into.fill(1);
                Ok(1)
            }
            _ => Ok(0),
        }
    }
}

/// A reader whose disk is full
struct Full;

impl Read for Full {
    fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
        Err(io::ErrorKind::StorageFull.into())
    }
}

#[test]
fn an_interrupted_read_goes_on_and_a_full_disk_is_said() -> Made<()> {
    let set = Set::new("uploads-interrupted", plain())?;
    let up = set.create()?;
    send(&set, set.u, up, "a", &mut Interrupted(0))?;
    assert_eq!(set.info(up)?.bytes, 1);
    said(
        send(&set, set.u, up, "b", &mut Full),
        Kind::NoRoom,
        NOT_SAVED,
    );
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn a_crashed_rewrite_discards_and_a_setting_that_can_t_be_read_is_noted() -> Made<()> {
    let crashed = WallError::Crashed { at: String::new() };
    let set = Set::new("uploads-crashed", helper(None, Some(crashed)))?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    assert!(set.finish(up).is_err());
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));

    // a settings row that can't be read may be the one: both uploads are noted
    let set = Set::new("uploads-noted", plain())?;
    cycle(&set, r#"{"on": false}"#)?;
    let change = Change::Update {
        table: "settings".to_owned(),
        key: vec![("key".to_owned(), Cell::Text("_cycle".to_owned()))],
        cells: vec![("changed".to_owned(), Cell::Text("not a number".to_owned()))],
    };
    raw::change(set.d.store(), &[change])?;
    for _ in 0..2 {
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        set.finish(up)?;
        assert_eq!(set.held(up, "export.xml")?, WITHOUT_ACTIVITY);
    }
    let noted = read(&set.d, |r| r.meta_sealed("cycle_refused"))?.ok_or("noted")?;
    assert!(noted.contains("u1") && noted.contains("u2"), "{noted}");
    Ok(())
}

#[test]
fn limits_are_of_what_was_sent_and_each_zip_takes_from_the_next() -> Made<()> {
    let set = Set::new("uploads-as-sent", plain())?;
    cycle(&set, r#"{"on": true}"#)?;
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    set.add(up, "a", b"a")?;
    let sent = u64::try_from(EXPORT.len())? + 1;
    set.limit(1000, sent - 1, 10);
    said(
        set.finish(up),
        Kind::TooBig,
        &format!("An upload can hold at most {} bytes altogether.", sent - 1),
    );
    let two = zip(&[("a", b"aaaa"), ("b", b"bbbb")]);
    for (name, total, files, words) in [
        (
            "uploads-zip-files",
            1000,
            3,
            "b.zip holds 2 files: more than an upload can hold (3 files).",
        ),
        (
            "uploads-zip-bytes",
            12,
            10,
            "An upload can hold at most 12 bytes altogether.",
        ),
    ] {
        let set = Set::new(name, plain())?;
        let up = set.create()?;
        set.add(up, "a.zip", &two)?;
        set.add(up, "b.zip", &two)?;
        set.limit(1000, 1000, 10);
        // one after them that can't be unpacked: the second is refused before it is come to
        set.add(up, "c.zip", b"PK\x03\x04 made up")?;
        set.limit(1000, total, files);
        said(set.finish(up), Kind::TooBig, words);
    }
    Ok(())
}

const NOT_FINISHED: &str = "There isn't room in the data folder to finish this upload. Nothing was saved: free some \
                            space there, then finish the upload again.";
const NOT_WRITTEN: &str = "1 uploaded Apple Health export(s) couldn't be written again without the records they \
                           mustn't keep (OSError): most often there isn't room on the server's disk for the copy. The \
                           upload wasn't kept: try again once there's room.";
/// An export with nothing to leave out
const PLAIN_EXPORT: &[u8] = b"<HealthData locale=\"en\">\nSteps\n</HealthData>\n";

#[test]
fn where_the_room_for_a_copy_isn_t_there_the_upload_stays() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let set = Set::on(&format!("uploads-no-copy-{edition:?}"), plain(), edition)?;
        let up = set.create()?;
        set.add(up, "export.xml", EXPORT)?;
        set.add(up, "a.jpg", b"made up")?;
        set.d.set_room(|_| Ok(space(20)));
        let words = match edition {
            Edition::Server => NOT_FINISHED,
            Edition::Phone => {
                "There isn't enough space on this phone to finish this upload. Nothing was saved. Free some space, \
                 then add it again."
            }
        };
        said(set.finish(up), Kind::NoRoom, words);
        assert_eq!(set.state(up)?.as_deref(), Some("receiving"));
        assert_eq!(set.on_disk(up)?.len(), 2);
    }
    Ok(())
}

#[test]
fn a_copy_that_can_t_be_written_discards_the_upload() -> Made<()> {
    let helper = plain();
    let set = Arc::new(Set::new("uploads-unwritable", Arc::clone(&helper))?);
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let folder = set.folder(up);
    let shut = folder.clone();
    watch(&helper, move || {
        assert!(fs::set_permissions(&shut, fs::Permissions::from_mode(0o500)).is_ok());
    });
    let finished = set.finish(up);
    // the discard moves the folder aside; whatever it left is opened again, for the next run to remove
    for left in fs::read_dir(folder.parent().ok_or("the uploads")?)? {
        fs::set_permissions(left?.path(), fs::Permissions::from_mode(0o700))?;
    }
    said(finished, Kind::NoRoom, NOT_WRITTEN);
    assert_eq!(set.state(up)?.as_deref(), Some("discarded"));
    Ok(())
}

/// A start's clean-up run as a finish or an add goes on leaves what they are writing
#[test]
fn what_is_being_finished_is_passed_over() -> Made<()> {
    for zipped in [true, false] {
        let helper = plain();
        let set = Arc::new(Set::new(
            &format!("uploads-beside-{zipped}"),
            Arc::clone(&helper),
        )?);
        let up = set.create()?;
        if zipped {
            let files: [(&str, &[u8]); 2] = [("a.txt", b"a"), ("export.xml", PLAIN_EXPORT)];
            set.add(up, "z.zip", &zip(&files))?;
        } else {
            set.add(up, "export.xml", EXPORT)?;
        }
        let other = Arc::clone(&set);
        watch(&helper, move || {
            assert!(now(60).is_ok_and(|now| uploads::clean(&other.d, now).is_ok()));
        });
        set.finish(up)?;
        let listed = named(&set, up)?;
        assert_eq!(listed.len(), if zipped { 2 } else { 1 });
        assert_eq!(set.on_disk(up)?, listed);
    }
    Ok(())
}

#[test]
fn what_is_being_added_is_passed_over() -> Made<()> {
    let set = Set::new("uploads-beside-add", plain())?;
    let up = set.create()?;
    let folder = set.folder(up);
    let ran = std::cell::Cell::new(false);
    // asked again under the write lock, once the file has its name and before its row is saved
    let still = |_: &Reading<'_>| {
        let written = names(&folder).unwrap_or_default();
        if !ran.get() && written.iter().any(|name| !name.ends_with(".tmp")) {
            ran.set(true);
            let now = now(60).map_err(|_| ActionError::Unreadable)?;
            uploads::clean(&set.d, now)?;
        }
        Ok(())
    };
    let mut c = set.call()?;
    c.still = &still;
    uploads::add(&set.d, &c, set.p, up, "a", &mut b"a".as_slice())?;
    assert!(ran.get());
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn the_sweep_removes_the_uploads_left_over_alone() -> Made<()> {
    let set = Set::new("uploads-sweep", plain())?;
    let ready = set.create()?;
    set.add(ready, "a", b"a")?;
    set.finish(ready)?;
    let stale = set.create()?;
    set.add(stale, "a", b"a")?;
    fs::write(set.folder(ready).join(STRAY), b"x")?;
    let other = set.folder(ready).with_file_name("999");
    fs::create_dir(&other)?;
    assert_eq!(uploads::sweep_stale(&set.d, now(60)?)?, 0);
    assert_eq!(uploads::sweep_stale(&set.d, now(86_401)?)?, 1);
    assert_eq!(set.state(stale)?, None);
    assert!(!set.folder(stale).exists());
    assert_eq!(set.state(ready)?.as_deref(), Some("ready"));
    assert_eq!(set.on_disk(ready)?.len(), 2);
    assert!(other.exists());
    Ok(())
}

/// A ready upload with one file nothing names beside it, and what a start `at` seconds on leaves of it
fn cleaned_after(
    test: &str,
    at: i64,
    change: impl FnOnce(&Set, UploadId) -> Made<()>,
) -> Made<(Option<String>, usize)> {
    let set = Set::new(test, plain())?;
    let up = set.create()?;
    set.add(up, "a", b"a")?;
    set.finish(up)?;
    fs::write(set.folder(up).join(STRAY), b"x")?;
    change(&set, up)?;
    uploads::clean(&set.d, now(at)?)?;
    Ok((set.state(up)?, set.on_disk(up)?.len()))
}

fn store_manifest(set: &Set, up: UploadId, manifest: Option<&str>) -> Made<()> {
    let options = json::Options {
        max_depth: 4,
        keep_decimals: false,
    };
    let manifest = match manifest {
        Some(text) => Some(KeptAscii(json::read(text, &options)?.value)),
        None => None,
    };
    write(&set.d, |w| {
        let change = rows_uploads::Change::Manifest(manifest.as_ref());
        rows_uploads::update(w, set.p, up.0, &[change]).map(drop)
    })
}

fn document(set: &Set, id: &str, path: &Path) -> Made<()> {
    write(&set.d, |w| {
        let new = documents::New {
            id,
            path: &path.display().to_string(),
            ext: "pdf",
            import_id: None,
            sha: None,
            rules_run: 0,
        };
        documents::insert(w, set.p, &new).map(drop)
    })
}

fn garbled(set: &Set, table: &str, key: (&str, Cell), column: &str) -> Made<()> {
    let change = Change::Update {
        table: table.to_owned(),
        key: vec![(key.0.to_owned(), key.1)],
        cells: vec![(column.to_owned(), Cell::Text("not sealed".to_owned()))],
    };
    Ok(raw::change(set.d.store(), &[change])?)
}

#[test]
fn a_ready_upload_whose_files_can_t_be_told_keeps_them() -> Made<()> {
    let kept = (Some("ready".to_owned()), 2);
    // nothing amiss: the file nothing names goes
    let found = cleaned_after("uploads-all-told", 60, |_, _| Ok(()))?;
    assert_eq!(found.1, 1);
    // a manifest that doesn't open
    let found = cleaned_after("uploads-shut-manifest", 60, |set, up| {
        garbled(set, "uploads", ("id", Cell::Int(up.0)), "manifest")
    })?;
    assert_eq!(found.1, 2);
    // an entry that names no file
    let found = cleaned_after("uploads-no-file", 60, |set, up| {
        store_manifest(set, up, Some(r#"[{"p": "a", "n": 1}]"#))
    })?;
    assert_eq!(found.1, 2);
    // no manifest at all
    let found = cleaned_after("uploads-no-manifest", 86_401, |set, up| {
        store_manifest(set, up, None)
    })?;
    assert_eq!(found, kept);
    // a stored document whose path doesn't open: nothing of the profile goes
    let found = cleaned_after("uploads-shut-document", 86_401, |set, up| {
        document(set, "d1", Path::new("/made/up"))?;
        garbled(
            set,
            "documents",
            ("id", Cell::Text("d1".to_owned())),
            "path",
        )?;
        Ok(fs::create_dir(set.folder(up).with_file_name("999"))?)
    })?;
    assert_eq!(found, kept);
    Ok(())
}

#[test]
fn a_reader_writing_an_export_again_stops_where_it_is_no_longer_wanted() -> Made<()> {
    let helper_of = plain();
    let set = Arc::new(Set::new("uploads-rewrite-access", Arc::clone(&helper_of))?);
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let sent = Arc::new(AtomicU64::new(0));
    let (other, count) = (Arc::clone(&set), Arc::clone(&sent));
    watch(&helper_of, move || {
        if count.fetch_add(1, Ordering::SeqCst) == 0 {
            let (p, u) = (other.p, other.u);
            assert!(write(&other.d, |w| memberships::delete(w, p, u.0).map(drop)).is_ok());
        }
    });
    assert!(matches!(set.finish(up), Err(ActionError::Denied(_))));
    assert_eq!(sent.load(Ordering::SeqCst), 2);

    let helper_of = helper(Some(Lie::Waits), None);
    let set = Arc::new(Set::new("uploads-rewrite-waits", Arc::clone(&helper_of))?);
    let up = set.create()?;
    set.add(up, "export.xml", EXPORT)?;
    let sent = Arc::new(AtomicU64::new(0));
    let (other, count) = (Arc::clone(&set), Arc::clone(&sent));
    watch(&helper_of, move || {
        if count.fetch_add(1, Ordering::SeqCst) == 0 {
            assert!(other.discard(up).is_ok());
        }
    });
    said(set.finish(up), Kind::Conflict, "This upload was discarded.");
    assert_eq!(sent.load(Ordering::SeqCst), 2);
    Ok(())
}

#[test]
fn a_phone_s_one_person_may_take_all_the_room_above_the_reserve() -> Made<()> {
    let set = Set::on("uploads-phone-half", plain(), Edition::Phone)?;
    let up = set.create()?;
    set.d.set_room(|_| Ok(space(10 * MIB)));
    set.add(up, "a", &megabytes(6))?;
    assert_eq!(set.on_disk(up)?.len(), 1);
    Ok(())
}

#[test]
fn a_file_that_had_no_room_takes_nothing_from_another_s_count() -> Made<()> {
    static ASKED: AtomicU64 = AtomicU64::new(u64::MAX / 2);
    let set = Set::new("uploads-count-kept", plain())?;
    set.limit(4 * MIB, 3 * MIB, 10);
    let up = set.create()?;
    // once set to 0: the next asking is answered, the one after it fails
    set.d
        .set_room(|_| match ASKED.fetch_add(1, Ordering::SeqCst) {
            1 => Err(io::Error::from(io::ErrorKind::Other)),
            _ => Ok(space(u64::MAX)),
        });
    let mut inner = None;
    let mut last = None;
    {
        let mut from = Midway::new(2 * MIB, 2 * MIB, || {
            ASKED.store(0, Ordering::SeqCst);
            inner = Some(set.add(up, "b", b"b"));
            let bytes = vec![1; usize::try_from(MIB).unwrap_or(0) + 1];
            last = Some(set.add(up, "c", &bytes));
        });
        send(&set, set.u, up, "a", &mut from)?;
    }
    assert!(matches!(inner, Some(Err(ActionError::Store(_)))));
    said(
        last.ok_or("added")?,
        Kind::TooBig,
        "An upload can hold at most 3 MB altogether.",
    );
    Ok(())
}
