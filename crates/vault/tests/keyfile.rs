//! The key file on disk, loaded, made and added to, against the table Python wrote
//! (`python3 tools/pycompat_data.py keyfile`) and in temporary folders. Every key here is made up.

use std::fs::{self, File, Permissions};
use std::io;
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::str::Chars;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Barrier, Mutex, mpsc};
use std::thread;
use std::time::Duration;

use vault::base::{decode_strict, encode};
use vault::error::VaultError;
use vault::key::{DataKey, KeyId, Keyring};
use vault::keyfile::{Added, add, add_without_lock, load, make};

const TABLE: &str = include_str!("data/keyfile.tsv");
const ROWS: usize = 1171;

/// A folder of this test's own, removed when dropped
struct Folder(PathBuf);

impl Folder {
    fn new() -> io::Result<Self> {
        static COUNT: AtomicUsize = AtomicUsize::new(0);
        let n = COUNT.fetch_add(1, Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("keyfile-test-{}-{n}", std::process::id()));
        fs::create_dir(&path)?;
        Ok(Self(path))
    }

    fn at(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_dir_all(&self.0) {
            eprintln!("a test folder is left behind: {error}");
        }
    }
}

fn nobody(_: &Path) -> io::Result<()> {
    Ok(())
}

/// The made-up key of these 32 bytes, counted up from `from`
fn made_up(from: u8) -> [u8; 32] {
    let mut bytes = [0; 32];
    bytes.iter_mut().zip(from..).for_each(|(to, n)| *to = n);
    bytes
}

fn id(from: u8) -> KeyId {
    DataKey::from_bytes(made_up(from)).id()
}

fn line(from: u8) -> String {
    encode(&made_up(from))
}

fn mode(path: &Path) -> io::Result<u32> {
    Ok(fs::metadata(path)?.mode() & 0o7777)
}

fn set_mode(path: &Path, mode: u32) -> io::Result<()> {
    fs::set_permissions(path, Permissions::from_mode(mode))
}

/// The lines of a file that are keys, after checking that it's written as Python's two writers write one
fn key_lines(path: &Path) -> Vec<String> {
    let text = fs::read_to_string(path).unwrap_or_default();
    assert!(text.ends_with('\n') && !text.contains('\r'));
    text.lines()
        .filter(|line| !line.starts_with('#'))
        .map(str::to_owned)
        .collect()
}

fn four_hex(chars: &mut Chars) -> Option<u32> {
    (0..4).try_fold(0, |n, _| Some(n * 16 + chars.next()?.to_digit(16)?))
}

/// The bytes a JSON string holds, as `json.dumps` writes one whose characters are bytes
fn json_bytes(json: &str) -> Option<Vec<u8>> {
    let mut chars = json.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut out = Vec::new();
    while let Some(c) = chars.next() {
        let code = if c != '\\' {
            u32::from(c)
        } else {
            match chars.next()? {
                'b' => 8,
                'f' => 12,
                'n' => 10,
                'r' => 13,
                't' => 9,
                'u' => four_hex(&mut chars)?,
                other @ ('"' | '\\' | '/') => u32::from(other),
                _ => return None,
            }
        };
        out.push(u8::try_from(code).ok()?);
    }
    Some(out)
}

/// The columns after the first of every line that starts with `kind`, with the line's number
fn rows(kind: &str, count: usize) -> Vec<(usize, Vec<&'static str>)> {
    let found: Vec<_> = TABLE
        .lines()
        .enumerate()
        .filter_map(|(at, line)| {
            let mut columns = line.split('\t');
            (columns.next() == Some(kind)).then(|| (at + 1, columns.collect()))
        })
        .collect();
    assert_eq!(found.len(), count, "rows of {kind}");
    found
}

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// The id of the key these 64 hex digits spell
fn id_of(hex: &str) -> Option<KeyId> {
    let bytes: Option<Vec<u8>> = hex
        .as_bytes()
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect();
    Some(DataKey::from_bytes(bytes?.try_into().ok()?).id())
}

/// The ids of the keys a table's column names, `!` for a refusal
fn ids(column: &str) -> Option<Vec<KeyId>> {
    (column != "!").then(|| {
        let found: Vec<KeyId> = column.split(',').filter_map(id_of).collect();
        assert_eq!(found.len(), column.split(',').count(), "not keys: {column}");
        found
    })
}

/// Whether a keyring holds these keys, the first of them to encrypt with
fn holds(ring: &Keyring, keys: &[KeyId]) -> bool {
    keys.first() == Some(&ring.current().id())
        && keys.iter().all(|&key| ring.get(key).next().is_some())
}

#[test]
fn load_matches_python() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    // both keys of the table's files: one Python doesn't read from a file mustn't be in ours either
    let all = [id(0), second().unwrap()];
    let mut differ = Vec::new();
    for (number, columns) in rows("load", ROWS) {
        let [file, python] = columns[..] else {
            panic!("line {number}: not two columns")
        };
        fs::write(&path, json_bytes(file).unwrap()).unwrap();
        let same = match (load(&path), ids(python)) {
            (Ok(ring), Some(keys)) => {
                holds(&ring, &keys)
                    && all
                        .iter()
                        .all(|key| ring.get(*key).next().is_some() == keys.contains(key))
            }
            (Err(error), None) => error == VaultError::KeyFileInvalid,
            _ => false,
        };
        if !same {
            differ.push(format!("line {number} {file}: Python {python}"));
        }
    }
    check(&differ);
}

/// The second key of the table's files: that of the first row Python reads two keys from
fn second() -> Option<KeyId> {
    rows("load", ROWS)
        .into_iter()
        .find_map(|(_, columns)| ids(columns.get(1)?).filter(|keys| keys.len() == 2))
        .and_then(|two| two.last().copied())
}

/// Python's bytes, except that the new key is ours. Where the file doesn't open, or what Python leaves no longer opens
/// with the new key and then the old ones, it's refused and left as it was.
#[test]
fn add_matches_python() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    let before: Vec<_> = rows("load", ROWS)
        .into_iter()
        .map(|(_, columns)| (columns[0], columns[1]))
        .collect();
    let new = line(64);
    let (mut differ, mut added, mut refused_alone) = (Vec::new(), 0, 0);
    for ((number, columns), (file, old)) in rows("add", ROWS).into_iter().zip(before) {
        let [same_file, written, after] = columns[..] else {
            panic!("line {number}: not three columns")
        };
        assert_eq!(file, same_file, "line {number}");
        let input = json_bytes(file).unwrap();
        fs::write(&path, &input).unwrap();
        let got = add(&path, &nobody);
        let now = fs::read(&path).unwrap();
        let wanted = ids(old).map(|old| [vec![id(64)], old].concat());
        if wanted.is_some() && ids(after) == wanted {
            added += 1;
            let python = json_bytes(written).unwrap();
            // Python's new key is the first key line: ours takes its place
            let ours = load(&path).ok().and_then(|_| {
                let text = String::from_utf8(now).ok()?;
                let theirs = String::from_utf8(python.clone()).ok()?;
                let at = theirs.split('\n').position(|line| line == new)?;
                let mut lines: Vec<&str> = text.split('\n').collect();
                let mine = lines.get_mut(at)?;
                (decode_strict(mine.as_bytes())?.len() == 32 && *mine != new).then_some(())?;
                *mine = &new;
                Some(lines.join("\n"))
            });
            if got != Ok(Added::Safely) || ours.map(String::into_bytes) != Some(python) {
                differ.push(format!(
                    "line {number} {file}: Python {written}, Rust {got:?}"
                ));
            }
        } else {
            refused_alone += usize::from(old != "!");
            if got != Err(VaultError::KeyFileInvalid) || now != input {
                differ.push(format!("line {number} {file}: not refused, Rust {got:?}"));
            }
        }
    }
    check(&differ);
    assert!(added > 100, "only {added} added");
    assert!(
        refused_alone > 20,
        "only {refused_alone} Python would break"
    );
}

#[test]
fn make_writes_what_python_writes() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    assert_eq!(make(&path, &nobody), Ok(true));
    let ours = fs::read_to_string(&path).unwrap();
    let [(_, columns)] = &rows("make", 1)[..] else {
        panic!("one row")
    };
    let python = String::from_utf8(json_bytes(columns[0]).unwrap()).unwrap();
    let key = key_lines(&path).concat();
    assert_eq!(decode_strict(key.as_bytes()).unwrap().len(), 32);
    assert_eq!(ours.replace(&key, &line(64)), python);
    // and no two are the same
    let other = folder.at("other");
    assert_eq!(make(&other, &nobody), Ok(true));
    assert_ne!(key_lines(&other), key_lines(&path));
}

#[test]
fn opens_a_file_a_person_edited() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    let key = line(0);
    let (start, end) = key.split_at(10);
    let edited = [
        format!("# mine\r\n\r\n{key}\r\n"),
        format!("# mine\r{key}\r"),
        format!("{key}=\n"),
        format!("{key} text\n"),
        format!("{start} {end}\n"),
        format!("  {key}\t\n"),
        key.clone(),
    ];
    for text in edited {
        fs::write(&path, &text).unwrap();
        let ring = load(&path).unwrap();
        assert_eq!(ring.current().id(), id(0), "{text:?}");
    }
}

/// Refused in words, with nothing of the file or its path in them
#[test]
fn refuses() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    let key = line(0);
    let refused: [Vec<u8>; 6] = [
        Vec::new(),
        format!("\u{feff}{key}\n").into_bytes(),
        format!("{}\n", encode(&[7; 31])).into_bytes(),
        format!("{}\n", key.trim_end_matches('=')).into_bytes(),
        format!("# cl\u{e9}\n{key}\n").into_bytes(),
        [key.as_bytes(), b"\n\xff\n"].concat(),
    ];
    for bytes in refused {
        fs::write(&path, &bytes).unwrap();
        let error = load(&path).unwrap_err();
        assert_eq!(error, VaultError::KeyFileInvalid, "{bytes:?}");
        let said = format!("{error} {error:?}");
        assert!(
            !said.contains("AAEC") && !said.contains("keyfile-test"),
            "{said}"
        );
    }
    assert_eq!(load(&folder.at("none")).unwrap_err(), VaultError::NoKeyFile);
    assert_eq!(load(&folder.0).unwrap_err(), VaultError::KeyFileUnreadable);
    assert_eq!(
        load(&path.join("under a file")).unwrap_err(),
        VaultError::KeyFileUnreadable
    );
}

/// A secret mounted as a link is read through it
#[test]
fn load_follows_a_link() {
    let folder = Folder::new().unwrap();
    let (target, link) = (folder.at("target"), folder.at("data_key"));
    fs::write(&target, line(0)).unwrap();
    symlink(&target, &link).unwrap();
    assert_eq!(load(&link).unwrap().current().id(), id(0));
}

#[test]
fn make_keeps_a_file_with_anything_in_it() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    for held in ["# a comment, no key\n", "\n", "not a key", &line(0)] {
        fs::write(&path, held).unwrap();
        set_mode(&path, 0o644).unwrap();
        let called = Mutex::new(false);
        let own = |_: &Path| {
            *called.lock().unwrap() = true;
            Ok(())
        };
        assert_eq!(make(&path, &own), Ok(false), "{held:?}");
        assert_eq!(fs::read_to_string(&path).unwrap(), held);
        assert_eq!(
            (mode(&path).unwrap(), *called.lock().unwrap()),
            (0o644, false)
        );
    }
    assert_eq!(make(&folder.0, &nobody), Ok(false), "a folder");
}

#[test]
fn make_fills_an_empty_one() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    fs::write(&path, "").unwrap();
    set_mode(&path, 0o644).unwrap();
    assert_eq!(make(&path, &nobody), Ok(true));
    assert_eq!((mode(&path).unwrap(), key_lines(&path).len()), (0o600, 1));
    load(&path).unwrap();
}

/// Its reader's before the key is in it, so that a start stopped in between leaves it empty
#[test]
fn make_gives_the_file_to_its_reader_before_the_key() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    let seen = Mutex::new(Vec::new());
    let own = |at: &Path| {
        seen.lock()
            .unwrap()
            .push((at.to_owned(), fs::metadata(at)?.len()));
        Err(io::Error::from(io::ErrorKind::PermissionDenied))
    };
    let refused = Err(VaultError::Io(io::ErrorKind::PermissionDenied));
    assert_eq!(make(&path, &own), refused);
    assert_eq!(*seen.lock().unwrap(), [(path.clone(), 0)]);
    assert_eq!(fs::read(&path).unwrap(), b"");
    assert_eq!(make(&path, &nobody), Ok(true), "the next start fills it");
}

#[test]
fn make_makes_the_folder() {
    let folder = Folder::new().unwrap();
    let path = folder.at("auth").join("deeper").join("data_key");
    assert_eq!(make(&path, &nobody), Ok(true));
    load(&path).unwrap();
    let under_a_file = path.join("data_key");
    assert!(matches!(
        make(&under_a_file, &nobody),
        Err(VaultError::Io(_))
    ));
}

#[test]
fn mode_is_600() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    assert_eq!(make(&path, &nobody), Ok(true));
    assert_eq!(mode(&path).unwrap(), 0o600);
    set_mode(&path, 0o644).unwrap();
    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
    assert_eq!(mode(&path).unwrap(), 0o600, "after a new key too");
    // one that can't be written to is read for the lock, and replaced all the same
    set_mode(&path, 0o400).unwrap();
    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
    assert_eq!(key_lines(&path).len(), 3);
}

/// What `call` gives, or None if it hasn't in 20 seconds
fn in_time<T: Send + 'static>(call: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (done, waiting) = mpsc::channel();
    thread::spawn(move || done.send(call()));
    waiting.recv_timeout(Duration::from_secs(20)).ok()
}

#[test]
fn make_never_writes_through_a_link_and_does_not_hang_on_a_pipe() {
    let folder = Folder::new().unwrap();
    let (target, link) = (folder.at("elsewhere"), folder.at("data_key"));
    symlink(&target, &link).unwrap();
    assert_eq!(make(&link, &nobody), Ok(false), "a link to nothing");
    assert!(!target.exists());
    fs::write(&target, "").unwrap();
    set_mode(&target, 0o644).unwrap();
    assert_eq!(make(&link, &nobody), Ok(false), "a link to an empty file");
    assert_eq!(
        (fs::read(&target).unwrap().len(), mode(&target).unwrap()),
        (0, 0o644)
    );

    let pipe = folder.at("pipe");
    assert!(
        Command::new("mkfifo")
            .arg(&pipe)
            .status()
            .unwrap()
            .success()
    );
    assert_eq!(in_time(move || make(&pipe, &nobody)), Some(Ok(false)));
}

/// An empty file that another start holds is left to it
#[test]
fn make_waits_for_the_lock() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    let held = File::create(&path).unwrap();
    held.lock().unwrap();
    let (done, waiting) = mpsc::channel();
    let at = path.clone();
    thread::spawn(move || done.send(make(&at, &nobody)));
    assert!(waiting.recv_timeout(Duration::from_millis(500)).is_err());
    fs::write(&path, line(0)).unwrap();
    drop(held);
    assert_eq!(waiting.recv_timeout(Duration::from_secs(20)), Ok(Ok(false)));
    assert_eq!(fs::read_to_string(&path).unwrap(), line(0));
}

#[test]
fn two_makers_end_with_one_key() {
    let folder = Folder::new().unwrap();
    for round in 0..40 {
        let path = folder.at(&format!("key-{round}"));
        if round % 2 == 0 {
            fs::write(&path, "").unwrap();
        }
        let ready = Barrier::new(8);
        let ends: Vec<_> = thread::scope(|scope| {
            let starts: Vec<_> = (0..8)
                .map(|_| {
                    scope.spawn(|| {
                        ready.wait();
                        let made = make(&path, &nobody);
                        // one that found the key on its way in may read it before it's all there, as Python's may
                        let id = (0..2000).find_map(|_| {
                            load(&path)
                                .map(|ring| ring.current().id())
                                .inspect_err(|_| thread::sleep(Duration::from_millis(1)))
                                .ok()
                        });
                        (made, id)
                    })
                })
                .collect();
            starts
                .into_iter()
                .map(|start| start.join().unwrap())
                .collect()
        });
        let made = ends.iter().filter(|(made, _)| *made == Ok(true)).count();
        let kept = ends.iter().filter(|(made, _)| *made == Ok(false)).count();
        assert_eq!((made, kept, key_lines(&path).len()), (1, 7, 1), "{round}");
        let first = ends[0].1;
        assert!(
            first.is_some() && ends.iter().all(|(_, id)| *id == first),
            "{round}"
        );
    }
}

#[test]
fn add_puts_the_new_key_first_and_keeps_comments() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    fs::write(
        &path,
        format!("# mine\r\n{}\r\n# old\r\n{}", line(0), line(32)),
    )
    .unwrap();
    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
    let text = fs::read_to_string(&path).unwrap();
    let new = text.split('\n').nth(2).unwrap().to_owned();
    assert_eq!(
        text,
        format!("# mine\n# old\n{new}\n{}\n{}\n", line(0), line(32))
    );
    let ring = load(&path).unwrap();
    assert!(ring.get(id(0)).next().is_some() && ring.get(id(32)).next().is_some());
    assert!(![id(0), id(32)].contains(&ring.current().id()));
    assert!(!folder.at("data_key.tmp").exists());
    assert_eq!(add(&folder.at("none"), &nobody), Err(VaultError::NoKeyFile));
    assert!(!folder.at("none").exists() && !folder.at("none.tmp").exists());
}

/// The new file is its reader's before a key is in it, and a stop before the rename leaves the old one
#[test]
fn add_stopped_before_the_rename_leaves_the_old_file() {
    let folder = Folder::new().unwrap();
    let (path, tmp) = (folder.at("data_key"), folder.at("data_key.tmp"));
    let old = format!("# mine\n{}\n", line(0));
    fs::write(&path, &old).unwrap();
    let seen = Mutex::new(Vec::new());
    let own = |at: &Path| {
        seen.lock()
            .unwrap()
            .push((at.to_owned(), fs::metadata(at)?.len()));
        Err(io::Error::from(io::ErrorKind::PermissionDenied))
    };
    let refused = Err(VaultError::Io(io::ErrorKind::PermissionDenied));
    assert_eq!(add(&path, &own), refused);
    assert_eq!(*seen.lock().unwrap(), [(tmp.clone(), 0)]);
    assert_eq!(fs::read_to_string(&path).unwrap(), old);
    assert!(!tmp.exists(), "the .tmp it made goes");

    // what a stop left goes, and a link put there is never written through
    let other = folder.at("elsewhere");
    fs::write(&other, "not to be written").unwrap();
    symlink(&other, &tmp).unwrap();
    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
    assert_eq!(fs::read_to_string(&other).unwrap(), "not to be written");
    assert_eq!(key_lines(&path).len(), 2);

    // a folder there can't go: nothing is changed
    let now = fs::read(&path).unwrap();
    fs::create_dir(&tmp).unwrap();
    assert!(matches!(add(&path, &nobody), Err(VaultError::Io(_))));
    assert_eq!(fs::read(&path).unwrap(), now);
}

/// As Python's: the rename replaces the link with a file of its own, and what it pointed at keeps the old keys
#[test]
fn add_through_a_link_leaves_its_target() {
    let folder = Folder::new().unwrap();
    let (target, link) = (folder.at("target"), folder.at("data_key"));
    fs::write(&target, format!("{}\n", line(0))).unwrap();
    symlink(&target, &link).unwrap();
    assert_eq!(add(&link, &nobody), Ok(Added::Safely));
    assert_eq!(
        fs::read_to_string(&target).unwrap(),
        format!("{}\n", line(0))
    );
    assert!(fs::symlink_metadata(&link).unwrap().is_file());
    assert_eq!(key_lines(&link).len(), 2);
}

/// Two rotations at once would rename each other's half-written file over the keys
#[test]
fn adds_at_once_lose_no_key() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    fs::write(&path, format!("{}\n", line(0))).unwrap();
    let ready = Barrier::new(8);
    thread::scope(|scope| {
        for _ in 0..8 {
            scope.spawn(|| {
                ready.wait();
                for _ in 0..5 {
                    assert_eq!(add(&path, &nobody), Ok(Added::Safely));
                }
            });
        }
    });
    let keys = key_lines(&path);
    assert_eq!(keys.len(), 41);
    assert_eq!(keys.last().unwrap(), &line(0));
}

/// Without the lock a `.tmp` may be another rotation's, half written: it's never removed
#[test]
fn add_without_the_lock_leaves_a_tmp_that_is_there() {
    let folder = Folder::new().unwrap();
    let (path, tmp) = (folder.at("data_key"), folder.at("data_key.tmp"));
    let old = format!("{}\n", line(0));
    fs::write(&path, &old).unwrap();
    for held in ["", "another's half"] {
        fs::write(&tmp, held).unwrap();
        let error = add_without_lock(&path, &nobody).unwrap_err();
        assert_eq!(error, VaultError::LeftoverFile);
        assert_eq!(fs::read_to_string(&tmp).unwrap(), held);
        assert_eq!(fs::read_to_string(&path).unwrap(), old);
        let said = format!("{error} {error:?}");
        assert!(
            !said.contains("AAEC") && !said.contains("keyfile-test"),
            "{said}"
        );
    }
    fs::remove_file(&tmp).unwrap();
    symlink(folder.at("elsewhere"), &tmp).unwrap();
    assert_eq!(
        add_without_lock(&path, &nobody),
        Err(VaultError::LeftoverFile)
    );
    assert!(fs::symlink_metadata(&tmp).unwrap().is_symlink() && !folder.at("elsewhere").exists());

    fs::remove_file(&tmp).unwrap();
    assert_eq!(add_without_lock(&path, &nobody), Ok(Added::Safely));
    assert_eq!(key_lines(&path).len(), 2);
    assert!(!tmp.exists());

    // refused for what the file holds: its own .tmp goes
    fs::write(&path, "not a key\n").unwrap();
    assert_eq!(
        add_without_lock(&path, &nobody),
        Err(VaultError::KeyFileInvalid)
    );
    assert!(!tmp.exists());
    assert_eq!(
        add_without_lock(&folder.at("none"), &nobody),
        Err(VaultError::NoKeyFile)
    );
    assert!(!folder.at("none.tmp").exists());
}

/// Each that says it added a key has: the `.tmp` is made before the file is read
#[test]
fn adds_without_the_lock_lose_no_key() {
    let folder = Folder::new().unwrap();
    let path = folder.at("data_key");
    fs::write(&path, format!("{}\n", line(0))).unwrap();
    let ready = Barrier::new(8);
    let ends: Vec<_> = thread::scope(|scope| {
        let adders: Vec<_> = (0..8)
            .map(|_| {
                scope.spawn(|| {
                    ready.wait();
                    (0..20)
                        .map(|_| add_without_lock(&path, &nobody))
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        adders.into_iter().flat_map(|a| a.join().unwrap()).collect()
    });
    let added = ends.iter().filter(|end| **end == Ok(Added::Safely)).count();
    assert!(added > 0);
    assert!(
        ends.iter()
            .all(|end| matches!(end, Ok(Added::Safely) | Err(VaultError::LeftoverFile)))
    );
    assert_eq!(key_lines(&path).len(), 1 + added);
}

/// A file may grow to 100 bytes and no further, as on a full disk: a write takes part of what it's given, and the next
/// fails. The limit is set from outside, so this runs its own test binary once more under it.
#[cfg(target_os = "linux")]
#[test]
fn a_write_that_stops_part_way_leaves_nothing_half_written() {
    const CHILD: &str = "SANGUITY_MADE_UP_LIMITED";
    const NAME: &str = "a_write_that_stops_part_way_leaves_nothing_half_written";
    let full = Err(VaultError::Io(io::ErrorKind::FileTooLarge));
    if let Some(folder) = std::env::var_os(CHILD) {
        let folder = PathBuf::from(folder);
        assert_eq!(make(&folder.join("new"), &nobody).map(|_| ()), full);
        assert_eq!(add(&folder.join("kept"), &nobody).map(|_| ()), full);
        return;
    }
    let folder = Folder::new().unwrap();
    let kept = format!("#{}\n{}\n", "-".repeat(200), line(0));
    fs::write(folder.at("kept"), &kept).unwrap();
    // the signal for going past the limit ignored, so that the write fails instead
    let child = Command::new("sh")
        .args([
            "-c",
            "trap '' XFSZ; exec prlimit --fsize=100 -- \"$0\" \"$@\"",
        ])
        .arg(std::env::current_exe().unwrap())
        .args(["--exact", NAME])
        .env(CHILD, &folder.0)
        .output()
        .unwrap();
    let said = String::from_utf8_lossy(&child.stdout);
    assert!(child.status.success(), "{said}");
    assert!(said.contains("1 passed"), "{said}");
    assert_eq!(fs::read(folder.at("new")).unwrap(), b"");
    assert_eq!(fs::read_to_string(folder.at("kept")).unwrap(), kept);
    assert!(!folder.at("kept.tmp").exists());
    assert_eq!(
        make(&folder.at("new"), &nobody),
        Ok(true),
        "the next start fills it"
    );
}

#[test]
fn every_key_is_listed_once_the_current_one_first() {
    let text = [line(7), line(1), line(9), line(1), line(7)].join("\n");
    let ring = Keyring::parse(text.as_bytes()).unwrap();
    let listed: Vec<KeyId> = ring.keys().map(DataKey::id).collect();
    assert_eq!(listed, [id(7), id(1), id(9)]);
}

/// An ordinary file alone is read, without waiting on a pipe; a link to one is followed
#[test]
fn what_is_not_an_ordinary_file_is_not_read() {
    let folder = Folder::new().unwrap();
    let pipe = folder.at("pipe");
    assert!(
        Command::new("mkfifo")
            .arg(&pipe)
            .status()
            .unwrap()
            .success()
    );
    let linked = folder.at("linked");
    symlink(&pipe, &linked).unwrap();
    for path in [pipe, linked, folder.at(""), PathBuf::from("/dev/null")] {
        let unreadable = Some(Err(VaultError::KeyFileUnreadable));
        let at = path.clone();
        assert_eq!(in_time(move || load(&at).map(|_| ())), unreadable);
        let at = path.clone();
        let added = in_time(move || add(&at, &nobody).map(|_| ()));
        assert_eq!(added, unreadable);
    }
    let at = folder.at("pipe");
    let added = in_time(move || add_without_lock(&at, &nobody).map(|_| ()));
    assert_eq!(added, Some(Err(VaultError::KeyFileUnreadable)));
    assert!(!folder.at("pipe.tmp").exists());
}
