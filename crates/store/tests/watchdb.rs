//! The phone receiver's database: what is opened, set aside, made again and saved, what a stop leaves and what never
//! reaches the disk; and what uploads make of it and the summaries are of, against `watch/receiver.py` (`python3
//! tools/pycompat_data.py watch_rows`, which says what its lines hold, and `watch_saved`) and by hand

mod again;

use std::collections::BTreeMap;
use std::error::Error;
use std::ffi::OsStr;
use std::fs::{self, File, Permissions};
use std::io::{ErrorKind, Read, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use flate2::Compression;
use flate2::read::GzDecoder;
use flate2::write::GzEncoder;
use pycompat::json::{self, Int, Value};
use rusqlite::Connection;
use rusqlite::types::Value as Cell;
use sha2::{Digest, Sha256};
use store::error::{Refusal, StoreError};
use store::files::{self, Folder};
use store::watchdb::marks::{Deleted, Marks};
use store::watchdb::read::{Rows, Spread};
use store::watchdb::tables::{
    Bucket, Cycle, Deletion, Dose, Ecg, Exercise, Glucose, Night, Point, Said, Sample, Sleep, Slot,
    Stage, Taken, Total, Tracking, Upload, Vital,
};
use store::watchdb::take::Changed;
use store::watchdb::{Archived, Begin, CaughtUp, Folded, Found, Limits, Moment, Opened, WatchDb};
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::seal::{open as unseal, seal};

use again::own_binary;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

/// 2026-12-31T23:59:58.999990Z, which is the makers' too
const NOW: Moment = Moment(1_798_761_598_999_990);
const STAMP: &str = "20261231235958999990";

/// An empty folder of `test`'s own, as the receiver's
fn scratch(test: &str) -> Made<Folder> {
    let root = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("watchdb")
        .join(test);
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    fs::create_dir_all(&root)?;
    Ok(Folder::new(root))
}

fn key(first: u8) -> DataKey {
    let mut bytes = [0; 32];
    for (at, byte) in bytes.iter_mut().enumerate() {
        *byte = first.wrapping_add(u8::try_from(at).unwrap_or_default());
    }
    DataKey::from_bytes(bytes)
}

/// The makers' key
fn ring() -> Made<Arc<Keyring>> {
    Ok(Arc::new(Keyring::handed_over(vec![key(0)])?))
}

fn first() -> Slot {
    Slot(String::new())
}

fn open(folder: &Folder) -> Made<Opened> {
    Ok(WatchDb::open(folder, &first(), &ring()?, NOW)?)
}

fn file(folder: &Folder) -> PathBuf {
    folder.data().join("watch.db")
}

fn names(folder: &Path) -> Made<Vec<String>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        found.push(entry?.file_name().to_string_lossy().into_owned());
    }
    found.sort();
    Ok(found)
}

/// A file's bytes, and the second and nanosecond it was last written
type Written = (Vec<u8>, i64, i64);

/// Every file below `folder`: its path, its bytes and when it was last written
fn everything(folder: &Path) -> Made<BTreeMap<PathBuf, Written>> {
    let mut found = BTreeMap::new();
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            found.extend(everything(&path)?);
        } else {
            let meta = fs::metadata(&path)?;
            found.insert(
                path.clone(),
                (fs::read(&path)?, meta.mtime(), meta.mtime_nsec()),
            );
        }
    }
    Ok(found)
}

/// Archives a payload as the receiver does, sealed with `key`. Gives the file
fn archive(folder: &Folder, when: &str, body: &[u8], key: &DataKey) -> Made<PathBuf> {
    let mut packed = GzEncoder::new(Vec::new(), Compression::fast());
    packed.write_all(body)?;
    let path = folder.data().join("raw").join(format!("{when}.json.gz"));
    fs::create_dir_all(path.parent().ok_or("no folder")?)?;
    fs::write(&path, seal(key, &packed.finish()?)?)?;
    Ok(path)
}

/// The plain image of a saved file, which has to be sealed whole
fn image(path: &Path) -> Made<Vec<u8>> {
    let sealed = fs::read(path)?;
    assert!(sealed.starts_with(b"SGE1"));
    Ok(unseal(&*ring()?, &sealed)?)
}

/// An upload's rows, with what its reader says of cycle records
fn said(tracking: Tracking, taken: Taken) -> Said {
    Said {
        tracking,
        upload: Upload::Rows(Box::new(taken)),
    }
}

/// The rows of an upload that holds no cycle records
fn plain(taken: &Taken) -> Said {
    said(Tracking::Nothing, taken.clone())
}

/// The image as a database of this test's own, apart from any file
fn in_sqlite(image: &[u8]) -> Made<Connection> {
    let mut db = Connection::open_in_memory()?;
    db.deserialize_read_exact("main", image, image.len(), false)?;
    Ok(db)
}

fn has(bytes: &[u8], part: &[u8]) -> bool {
    bytes.windows(part.len()).any(|some| some == part)
}

/// How many readings the saved file has
fn readings(folder: &Folder) -> Made<i64> {
    let db = in_sqlite(&image(&file(folder))?)?;
    Ok(db.query_row("SELECT count(*) FROM samples", [], |row| row.get(0))?)
}

/// When the saved file says it was saved
fn mark(folder: &Folder) -> Made<String> {
    let db = in_sqlite(&image(&file(folder))?)?;
    Ok(db.query_row("SELECT v FROM meta WHERE k='saved'", [], |row| row.get(0))?)
}

/// A folder with three uploads in its archive and a saved database that has the reading of each; and that file's bytes
fn kept(test: &str) -> Made<(Folder, Vec<u8>)> {
    let folder = scratch(test)?;
    open(&folder)?.db.save(NOW)?;
    let mut db = in_sqlite(&image(&file(&folder))?)?;
    for (when, id, v) in [
        ("2026/03/07/120000000001-a", "a", 60),
        ("2026/03/07/120000000002-b", "b", 61),
        ("2026/12/31/235000000000-c", "c", 62),
    ] {
        let body = format!("pulse {id} {v}");
        archive(&folder, when, body.as_bytes(), &key(0))?;
        let digest = Sha256::digest(&body);
        let digest: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
        db.execute("INSERT INTO processed VALUES(0, ?1, '')", [digest])?;
        db.execute(
            "INSERT INTO samples(type, uuid, t, day, v, src) \
             VALUES('heart_rate', ?1, 1772900000, '2026-03-07', ?2, 'Fictional Watch')",
            (id, v),
        )?;
    }
    let bytes = seal(&key(0), &db.serialize("main")?)?;
    fs::write(file(&folder), &bytes)?;
    Ok((folder, bytes))
}

// ---------------------------------------------------------------- opened and saved

#[test]
fn nothing_is_written_as_one_is_opened() -> Done {
    let folder = scratch("nothing")?;
    let slot = Slot("12".to_owned());
    let open_slot = || WatchDb::open(&folder, &slot, &ring().map_err(|_| StoreError::Busy)?, NOW);
    let mut opened = open_slot()?;
    assert_eq!((&opened.found, opened.owed.len()), (&Found::Nothing, 0));
    assert!(names(folder.data())?.is_empty());
    opened.db.save(NOW)?;
    let at = folder.data().join("profiles/12/watch.db");
    assert_eq!(fs::metadata(&at)?.permissions().mode() & 0o777, 0o600);
    // each slot has its own
    assert_eq!(open(&folder)?.found, Found::Nothing);
    assert_eq!(open_slot()?.found, Found::Saved);
    for bad in ["..", "1/2", "a", "-1", " 1", "12345678901234567890"] {
        let got = WatchDb::open(&folder, &Slot(bad.to_owned()), &ring()?, NOW);
        let refused = StoreError::Io(ErrorKind::InvalidInput);
        assert_eq!(got.err(), Some(refused), "{bad}");
    }
    // one from before encryption is read, and sealed by its next save
    let plain = image(&at)?;
    fs::write(&at, &plain)?;
    let mut opened = open_slot()?;
    assert_eq!(opened.found, Found::Saved);
    assert!(fs::read(&at)? == plain);
    opened.db.save(NOW)?;
    assert!(!image(&at)?.is_empty());
    // a folder in the way is not a database that isn't there
    fs::remove_file(&at)?;
    fs::create_dir(&at)?;
    assert!(open_slot().is_err());
    // a moment in no year is no mark
    assert!(opened.db.save(Moment(i64::MIN)).is_err());
    Ok(())
}

#[test]
fn what_is_damaged_is_set_aside_sealed() -> Done {
    let aside = format!("watch.db.unreadable-{STAMP}");
    let (_, whole) = kept("damaged")?;
    let flipped = |at: usize| {
        let mut bytes = whole.clone();
        if let Some(byte) = bytes.get_mut(at) {
            *byte ^= 1;
        }
        bytes
    };
    // a database in a mode that keeps a file beside it, which no image in memory can have
    let mut other_mode = unseal(&*ring()?, &whole)?;
    for at in [18, 19] {
        if let Some(byte) = other_mode.get_mut(at) {
            *byte = 2;
        }
    }
    let mut stream = b"SGS1".to_vec();
    stream.extend_from_slice(&key(0).id().0);
    for (case, bytes, plain) in [
        ("its body", flipped(100), false),
        ("its tag", flipped(whole.len() - 1), false),
        ("its nonce", flipped(8), false),
        (
            "cut short",
            whole.get(..5000).unwrap_or_default().to_vec(),
            false,
        ),
        (
            "its key's id alone",
            whole.get(..8).unwrap_or_default().to_vec(),
            false,
        ),
        ("a stream's start", stream, false),
        (
            "sealed garbage",
            seal(&key(0), &b"not a database ".repeat(300))?,
            false,
        ),
        ("sealed nothing", seal(&key(0), b"")?, false),
        ("another mode", seal(&key(0), &other_mode)?, false),
        ("zeros", vec![0; 8192], true),
        ("nothing", Vec::new(), true),
        ("a seal's first letters", b"SGE".to_vec(), true),
    ] {
        let (folder, _) = kept("damaged")?;
        fs::write(file(&folder), &bytes)?;
        fs::write(folder.data().join("watch.db-wal"), b"fictional page")?;
        fs::write(
            folder.data().join("watch.db-shm"),
            seal(&key(0), b"fictional index")?,
        )?;
        let Opened {
            mut db,
            found,
            owed,
        } = open(&folder)?;
        assert_eq!(
            found,
            Found::Damaged {
                name: aside.clone()
            },
            "{case}"
        );
        assert!(owed.is_empty(), "{case}");
        let named = |end: &str| format!("{aside}{end}");
        let want = ["raw".to_owned(), named(""), named("-shm"), named("-wal")];
        assert_eq!(names(folder.data())?, want, "{case}");
        // as it was, or sealed where it wasn't
        let now = fs::read(folder.data().join(&aside))?;
        if plain {
            assert_eq!(unseal(&*ring()?, &now)?, bytes, "{case}");
        } else {
            assert!(now == bytes, "{case}");
        }
        assert_eq!(
            image(&folder.data().join(named("-wal")))?,
            b"fictional page",
            "{case}"
        );
        assert_eq!(
            image(&folder.data().join(named("-shm")))?,
            b"fictional index",
            "{case}"
        );
        db.save(NOW)?;
        assert_eq!(
            (open(&folder)?.found, readings(&folder)?),
            (Found::Saved, 0),
            "{case}"
        );
        // damaged again at the same moment, the first stays as it was
        fs::write(file(&folder), b"SG")?;
        let name = "watch.db.unreadable-20261231235958999991".to_owned();
        assert_eq!(open(&folder)?.found, Found::Damaged { name }, "{case}");
        assert!(fs::read(folder.data().join(&aside))? == now, "{case}");
    }
    Ok(())
}

#[test]
fn a_missing_key_stops_everything() -> Done {
    let unknown = StoreError::Vault(VaultError::UnknownKey);
    let other = Arc::new(Keyring::handed_over(vec![key(7)])?);
    let (folder, whole) = kept("no_key")?;
    let stays = |keys: &Arc<Keyring>, case: &str| -> Done {
        let before = everything(folder.data())?;
        let got = WatchDb::open(&folder, &first(), keys, NOW);
        assert_eq!(got.err(), Some(unknown.clone()), "{case}");
        assert!(everything(folder.data())? == before, "{case}");
        Ok(())
    };
    stays(&other, "another key")?;
    // damaged too, nobody can say of it that it is
    let damaged = whole.get(..300).unwrap_or_default();
    fs::write(file(&folder), damaged)?;
    stays(&other, "another key, and cut short")?;
    // too short to say which key
    fs::write(file(&folder), b"SGE1abc")?;
    stays(&ring()?, "no whole id")?;
    let stream = [b"SGS1".as_slice(), &key(7).id().0, &[0; 40]].concat();
    fs::write(file(&folder), stream)?;
    stays(&ring()?, "a stream's")?;
    // a damaged one whose uploads are sealed with a key that isn't there couldn't be made again
    fs::write(file(&folder), damaged)?;
    archive(&folder, "2026/03/09/120000000000-d", b"pulse d 1", &key(7))?;
    stays(&ring()?, "an upload's key")?;
    // with both keys it opens, and is saved with the first
    let both = Arc::new(Keyring::handed_over(vec![key(7), key(0)])?);
    fs::write(file(&folder), &whole)?;
    let mut opened = WatchDb::open(&folder, &first(), &both, NOW)?;
    assert_eq!(opened.found, Found::Saved);
    opened.db.save(NOW)?;
    assert_eq!(
        fs::read(file(&folder))?.get(4..8),
        Some(key(7).id().0.as_slice())
    );
    Ok(())
}

#[test]
fn what_is_opened_has_a_limit() -> Done {
    let server = Limits::server();
    assert_eq!((server.opened, server.held), ((1 << 31) - 1, 1 << 30));
    let (folder, whole) = kept("limits")?;
    let keys = ring()?;
    let size = image(&file(&folder))?.len() as u64;
    let with = |opened| {
        let limits = Limits { opened, ..server };
        WatchDb::open_within(&folder, &first(), &keys, NOW, limits).err()
    };
    let large = Some(StoreError::Vault(VaultError::TooLarge));
    assert_eq!((with(size), with(size - 1)), (None, large.clone()));
    // asked of the file's size: this one has no more than its first bytes, and isn't sealed
    fs::write(file(&folder), b"SQLite format 3\0")?;
    let long = |size| {
        File::options()
            .write(true)
            .open(file(&folder))?
            .set_len(size)
    };
    long(size + 1)?;
    assert_eq!(with(size), large);
    assert_eq!(names(folder.data())?, ["raw", "watch.db"]);
    // at the limit it is read, and is no database
    long(size)?;
    assert_eq!(with(size), None);
    assert_eq!(names(folder.data())?.len(), 2);
    // one that is larger than may be held is opened all the same
    fs::write(file(&folder), &whole)?;
    let limits = Limits {
        held: 4096,
        ..server
    };
    let opened = WatchDb::open_within(&folder, &first(), &keys, NOW, limits)?;
    assert_eq!(opened.found, Found::Saved);
    Ok(())
}

const HERE: &str = "WATCHDB_HERE";
/// What a process ends with at the step that STORE_STOP_AT names
const STOPPED: i32 = 9;

#[test]
fn a_stop_while_saving_leaves_a_whole_file() -> Done {
    const TEST: &str = "a_stop_while_saving_leaves_a_whole_file";
    const LATER: Moment = Moment(NOW.0 + 10);
    if let Some(here) = std::env::var_os(HERE) {
        open(&Folder::new(PathBuf::from(here)))?.db.save(LATER)?;
        return Ok(());
    }
    for (step, new) in [
        ("opened", false),
        ("made", false),
        ("written", false),
        ("synced", false),
        ("renamed", true),
        ("no step", true),
    ] {
        let (folder, _) = kept("stopped")?;
        let status = own_binary(&[])?
            .args([TEST, "--exact"])
            .env(HERE, folder.data())
            .env("STORE_STOP_AT", step)
            .status()?;
        let want = if step == "no step" { 0 } else { STOPPED };
        assert_eq!(status.code(), Some(want), "{step}");
        let mut left = names(folder.data())?;
        left.retain(|name| name != "raw");
        assert_eq!(left.len(), if new { 1 } else { 2 }, "{step}");
        for name in left {
            let bytes = fs::read(folder.data().join(&name))?;
            // what is there is sealed, as far as it goes
            assert!(bytes.is_empty() || bytes.starts_with(b"SGE1"), "{step}");
            assert!(
                !has(&bytes, b"Fictional") && !has(&bytes, b"SQLite"),
                "{step}"
            );
        }
        assert_eq!(open(&folder)?.found, Found::Saved, "{step}");
        let marked = if new { "20261231235959000000" } else { STAMP };
        assert_eq!(
            (mark(&folder)?.as_str(), readings(&folder)?),
            (marked, 3),
            "{step}"
        );
    }
    // a save that fails leaves nothing beside what is there, and can be tried again
    let (folder, _) = kept("stopped")?;
    let mut db = open(&folder)?.db;
    let away = folder.data().join("away");
    fs::rename(file(&folder), &away)?;
    fs::create_dir(file(&folder))?;
    assert!(db.save(NOW).is_err());
    assert_eq!(names(folder.data())?, ["away", "raw", "watch.db"]);
    fs::remove_dir(file(&folder))?;
    fs::rename(&away, file(&folder))?;
    db.save(NOW)?;
    assert_eq!(readings(&folder)?, 3);
    Ok(())
}

#[test]
fn a_stop_while_setting_aside_loses_nothing() -> Done {
    const TEST: &str = "a_stop_while_setting_aside_loses_nothing";
    if let Some(here) = std::env::var_os(HERE) {
        let folder = Folder::new(PathBuf::from(here));
        WatchDb::open(&folder, &first(), &ring()?, NOW)?;
        return Ok(());
    }
    let (folder, _) = kept("aside_stopped")?;
    fs::write(file(&folder), [0; 4096])?;
    fs::write(folder.data().join("watch.db-wal"), b"fictional page")?;
    let status = own_binary(&[])?
        .args([TEST, "--exact"])
        .env(HERE, folder.data())
        .env("STORE_STOP_AT", "aside")
        .status()?;
    assert_eq!(status.code(), Some(STOPPED));
    // the database is still there to be set aside
    assert_eq!(fs::read(file(&folder))?, [0; 4096]);
    assert!(matches!(open(&folder)?.found, Found::Damaged { .. }));
    for name in names(folder.data())? {
        if name != "raw" {
            image(&folder.data().join(name))?;
        }
    }
    Ok(())
}

/// The files module is what the sealed form is read with by the rest of the store
#[test]
fn a_saved_file_is_one_the_store_reads() -> Done {
    let (folder, _) = kept("store_reads")?;
    let plain = files::open_sealed(&file(&folder), &*ring()?, 1 << 20)?;
    assert!(plain.starts_with(b"SQLite format 3\0"));
    Ok(())
}

// ---------------------------------------------------------------- the tables of 0.4.2

fn parsed(text: &str) -> Made<Value> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

fn list(value: &Value) -> Made<&[Value]> {
    match value {
        Value::Array(list) => Ok(list),
        _ => Err("no list".into()),
    }
}

fn item(value: &Value, at: usize) -> Made<&Value> {
    Ok(list(value)?.get(at).ok_or("a short list")?)
}

fn of<'a>(value: &'a Value, name: &str) -> Made<&'a Value> {
    match value {
        Value::Object(object) => Ok(object.get(name).ok_or_else(|| format!("no {name}"))?),
        _ => Err("no object".into()),
    }
}

/// A value of a table as Rust has it
trait Of: Sized {
    fn of(value: &Value) -> Made<Self>;
}

impl Of for String {
    fn of(value: &Value) -> Made<Self> {
        match value {
            Value::Str(text) => Ok(text.clone()),
            _ => Err("no text".into()),
        }
    }
}

impl Of for i64 {
    fn of(value: &Value) -> Made<Self> {
        match value {
            Value::Int(Int::Small(n)) => Ok(*n),
            _ => Err("no whole number".into()),
        }
    }
}

impl Of for f64 {
    fn of(value: &Value) -> Made<Self> {
        match value {
            Value::Int(n) => Ok(n.to_f64().ok_or("too large")?),
            Value::Float(x) => Ok(*x),
            _ => Err("no number".into()),
        }
    }
}

impl Of for bool {
    fn of(value: &Value) -> Made<Self> {
        match value {
            Value::Bool(said) => Ok(*said),
            _ => Err("no yes or no".into()),
        }
    }
}

impl<T: Of> Of for Option<T> {
    fn of(value: &Value) -> Made<Self> {
        match value {
            Value::Null => Ok(None),
            value => T::of(value).map(Some),
        }
    }
}

/// The value at a place of a row
fn at<T: Of>(row: &Value, place: usize) -> Made<T> {
    T::of(item(row, place)?)
}

/// Each row of `name`, as `read` has it
fn each<T>(taken: &Value, name: &str, read: impl Fn(&Value) -> Made<T>) -> Made<Vec<T>> {
    list(of(taken, name)?)?.iter().map(read).collect()
}

/// An upload of the table's, and what it holds of the menstrual cycle
fn taken(said: &Value) -> Made<(Tracking, Taken)> {
    let tracking = match String::of(of(said, "tracking")?)?.as_str() {
        "nothing" => Tracking::Nothing,
        "kept" => Tracking::Kept,
        "unwanted" => Tracking::Unwanted,
        _ => return Err("no such tracking".into()),
    };
    let rows = Taken {
        sequence: Of::of(of(said, "sequence")?)?,
        zone: Of::of(of(said, "zone")?)?,
        last_payload: Of::of(of(said, "last_payload")?)?,
        samples: each(said, "samples", |r| {
            Ok(Sample {
                kind: at(r, 0)?,
                uuid: at(r, 1)?,
                t: at(r, 2)?,
                day: at(r, 3)?,
                v: at(r, 4)?,
                v2: at(r, 5)?,
                src: at(r, 6)?,
                v3: at(r, 7)?,
                app: at(r, 8)?,
                method: at(r, 9)?,
            })
        })?,
        buckets: each(said, "buckets", |r| {
            Ok(Bucket {
                kind: at(r, 0)?,
                start: at(r, 1)?,
                end: at(r, 2)?,
                day: at(r, 3)?,
                n: at(r, 4)?,
                avg: at(r, 5)?,
                min: at(r, 6)?,
                max: at(r, 7)?,
                total: at(r, 8)?,
                complete: at(r, 9)?,
            })
        })?,
        sleep: each(said, "sleep", |r| {
            Ok(Sleep {
                uuid: at(r, 0)?,
                end: at(r, 1)?,
                day: at(r, 2)?,
                duration: at(r, 3)?,
                stages: at(r, 4)?,
                src: at(r, 5)?,
            })
        })?,
        exercise: each(said, "exercise", |r| {
            Ok(Exercise {
                uuid: at(r, 0)?,
                start: at(r, 1)?,
                end: at(r, 2)?,
                day: at(r, 3)?,
                kind: at(r, 4)?,
                name: at(r, 5)?,
                title: at(r, 6)?,
                duration: at(r, 7)?,
                src: at(r, 8)?,
                hr: at(r, 9)?,
            })
        })?,
        totals: each(said, "totals", |r| {
            Ok(Total {
                day: at(r, 0)?,
                sender: at(r, 1)?,
                seq: at(r, 2)?,
                steps: at(r, 3)?,
                distance: at(r, 4)?,
                active_cal: at(r, 5)?,
                total_cal: at(r, 6)?,
            })
        })?,
        deletions: each(said, "deletions", |r| {
            Ok(Deletion {
                kind: at(r, 0)?,
                uuid: at(r, 1)?,
            })
        })?,
        points: each(said, "points", |r| {
            Ok(Point {
                key: at(r, 0)?,
                src: at(r, 1)?,
                t: at(r, 2)?,
                day: at(r, 3)?,
                v: at(r, 4)?,
                min: at(r, 5)?,
                max: at(r, 6)?,
            })
        })?,
        nights: each(said, "nights", |r| {
            let stages = list(item(r, 1)?)?.iter().map(|r| {
                Ok(Stage {
                    src: at(r, 0)?,
                    start: at(r, 1)?,
                    end: at(r, 2)?,
                    stage: at(r, 3)?,
                })
            });
            Ok(Night {
                night: at(r, 0)?,
                stages: stages.collect::<Made<_>>()?,
            })
        })?,
        vitals: each(said, "vitals", |r| {
            Ok(Vital {
                kind: at(r, 0)?,
                src: at(r, 1)?,
                t: at(r, 2)?,
                day: at(r, 3)?,
                v: at(r, 4)?,
                v2: at(r, 5)?,
                v3: at(r, 6)?,
            })
        })?,
        glucose: each(said, "glucose", |r| {
            Ok(Glucose {
                app: at(r, 0)?,
                src: at(r, 1)?,
                id: at(r, 2)?,
                t: at(r, 3)?,
                wall: at(r, 4)?,
                v: at(r, 5)?,
                kind: at(r, 6)?,
                sent_id: at(r, 7)?,
            })
        })?,
        ecg: each(said, "ecg", |r| {
            Ok(Ecg {
                key: at(r, 0)?,
                start: at(r, 1)?,
                meta: at(r, 2)?,
                wave: at::<Option<String>>(r, 3)?.map(String::into_bytes),
            })
        })?,
        doses: each(said, "doses", |r| {
            Ok(Dose {
                key: at(r, 0)?,
                start: at(r, 1)?,
                row: at(r, 2)?,
            })
        })?,
        cycle: each(said, "cycle", |r| {
            Ok(Cycle {
                app: at(r, 0)?,
                kind: at(r, 1)?,
                id: at(r, 2)?,
                src: at(r, 3)?,
                day: at(r, 4)?,
                end_day: at(r, 5)?,
                v: at(r, 6)?,
                v2: at(r, 7)?,
                sent_id: at(r, 8)?,
            })
        })?,
    };
    Ok((tracking, rows))
}

fn cell(cell: Cell) -> Made<Value> {
    Ok(match cell {
        Cell::Null => Value::Null,
        Cell::Integer(n) => Value::Int(Int::Small(n)),
        Cell::Real(x) => Value::Float(x),
        Cell::Text(text) => Value::Str(text),
        Cell::Blob(bytes) => {
            let mut blob = json::Object::new();
            blob.insert("blob", Value::Str(String::from_utf8(bytes)?));
            Value::Object(blob)
        }
    })
}

fn rows_of(db: &Connection, sql: &str) -> Made<Vec<Value>> {
    let mut asked = db.prepare(sql)?;
    let columns = asked.column_count();
    let mut rows = asked.query([])?;
    let mut found = Vec::new();
    while let Some(row) = rows.next()? {
        let cells = (0..columns).map(|at| cell(row.get(at)?));
        found.push(Value::Array(cells.collect::<Made<_>>()?));
    }
    Ok(found)
}

fn schema(db: &Connection) -> Made<Value> {
    let sql = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid";
    Ok(Value::Array(rows_of(db, sql)?))
}

/// Every row of every table, as `_watch.dump` has them
fn dump(db: &Connection) -> Made<Value> {
    let mut all = json::Object::new();
    for name in rows_of(
        db,
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid",
    )? {
        let name: String = at(&name, 0)?;
        let order = match name.as_str() {
            "glucose" => "app, src, id",
            "cycle" => "app, kind, id",
            _ => "rowid",
        };
        let rows = rows_of(db, &format!("SELECT * FROM {name} ORDER BY {order}"))?;
        all.insert(name, Value::Array(rows));
    }
    Ok(Value::Object(all))
}

/// Saves the database and reads it again with nothing of the crate's but the seal: its tables, and its rows without the
/// mark of the save itself, which is the last
fn saved(db: &mut WatchDb, folder: &Folder) -> Made<(Value, Value)> {
    db.save(NOW)?;
    let there = in_sqlite(&image(&file(folder))?)?;
    let mut rows = dump(&there)?;
    let Value::Object(tables) = &mut rows else {
        return Err("no tables".into());
    };
    let Some(Value::Array(meta)) = tables.get_mut("meta") else {
        return Err("no marks".into());
    };
    let mark = meta.pop().ok_or("no mark")?;
    assert_eq!(
        (at::<String>(&mark, 0)?, at::<String>(&mark, 1)?),
        ("saved".to_owned(), STAMP.to_owned())
    );
    Ok((schema(&there)?, rows))
}

/// Compares table by table, and says no value where two differ: only which row
fn same(got: &Value, want: &Value, run: &str) -> Done {
    let (Value::Object(got), Value::Object(want)) = (got, want) else {
        return Err("no tables".into());
    };
    let named = |tables: &json::Object| -> Vec<String> {
        tables.keys().map(|name| name.as_str().to_owned()).collect()
    };
    assert_eq!(named(got), named(want), "{run}");
    for (name, rows) in want.iter() {
        let name = name.as_str();
        let (got, want) = (list(got.get(name).ok_or("a table")?)?, list(rows)?);
        assert_eq!(got.len(), want.len(), "{run}: rows of {name}");
        for (at, (got, want)) in got.iter().zip(want).enumerate() {
            assert!(exactly(got, want)?, "{run}: {name}, row {at}");
        }
    }
    Ok(())
}

/// Equal with whole numbers apart from fractions, and a zero's sign told
fn exactly(got: &Value, want: &Value) -> Made<bool> {
    Ok(match (got, want) {
        (Value::Float(got), Value::Float(want)) => got.to_bits() == want.to_bits(),
        (Value::Array(got), Value::Array(want)) => {
            let mut all = got.len() == want.len();
            for (got, want) in got.iter().zip(want) {
                all &= exactly(got, want)?;
            }
            all
        }
        _ => got == want,
    })
}

/// The lines of the table `watch_rows`, or of another its maker wrote, which `WATCHDB_TABLE` names
fn table() -> Made<Vec<(String, Value)>> {
    let path = std::env::var_os("WATCHDB_TABLE").map_or_else(
        || Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/watch_rows.tsv.gz"),
        PathBuf::from,
    );
    let mut text = String::new();
    GzDecoder::new(File::open(path)?).read_to_string(&mut text)?;
    text.lines()
        .map(|line| {
            let (name, said) = line.split_once('\t').ok_or("no tab")?;
            Ok((name.to_owned(), parsed(said)?))
        })
        .collect()
}

/// The digest and the rows of each upload of the table's, by its number
fn uploads(table: &[(String, Value)]) -> Made<BTreeMap<i64, (String, Tracking, Taken)>> {
    let mut found = BTreeMap::new();
    for (name, said) in table {
        if name == "taken" {
            let (tracking, rows) = taken(item(said, 2)?)?;
            found.insert(at(said, 0)?, (at(said, 1)?, tracking, rows));
        }
    }
    Ok(found)
}

/// Takes a run's uploads, each answered as `ingest` answered
fn take_all(
    db: &mut WatchDb,
    steps: &Value,
    uploads: &BTreeMap<i64, (String, Tracking, Taken)>,
    run: &str,
) -> Made<usize> {
    let mut twice = 0;
    for step in list(steps)? {
        let (digest, tracking, taken) = uploads.get(&at(step, 0)?).ok_or("an upload")?;
        let want: String = at(step, 2)?;
        let mut upload = said(*tracking, taken.clone());
        // one the receiver passes over has no rows
        if want == "skipped" {
            upload.upload = Upload::Passed;
        }
        let changed = db.take(&upload, digest, Moment(at(step, 1)?))?;
        let got = match changed {
            Changed::Nothing => "duplicate".to_owned(),
            Changed::Records(n) => format!("{n} records"),
            Changed::Passed => "skipped".to_owned(),
            Changed::NotRead => "unread".to_owned(),
        };
        twice += usize::from(changed == Changed::Nothing);
        assert_eq!(got, want, "{run}");
    }
    Ok(twice)
}

// ---------------------------------------------------------------- uploads, against 0.4.2

#[test]
fn taken_row_for_row_as_python() -> Done {
    let table = table()?;
    let uploads = uploads(&table)?;
    let (_, tables) = table.first().ok_or("no schema")?;
    let (mut runs, mut twice) = (0, 0);
    for (name, run) in &table {
        if name != "run" {
            continue;
        }
        runs += 1;
        let said = format!("run {runs}");
        let folder = scratch("row_for_row")?;
        let mut db = open(&folder)?.db;
        twice += take_all(&mut db, item(run, 2)?, &uploads, &said)?;
        let (schema, rows) = saved(&mut db, &folder)?;
        assert!(schema == *tables, "{said}: the tables");
        same(&rows, item(run, 3)?, &said)?;
    }
    assert!(runs >= 100 && twice >= runs, "{runs} runs, {twice} twice");
    Ok(())
}

/// The database of an `old` line, as its file, opened
fn older(old: &Value, folder: &Folder) -> Made<Opened> {
    let mut there = Connection::open_in_memory()?;
    there.execute_batch(&at::<String>(old, 0)?)?;
    fs::write(file(folder), seal(&key(0), &there.serialize("main")?)?)?;
    open(folder)
}

#[test]
fn an_older_receivers_database_is_brought_up_as_python_does() -> Done {
    let table = table()?;
    let uploads = uploads(&table)?;
    let mut marks = Vec::new();
    for (name, old) in &table {
        if name != "old" {
            continue;
        }
        let folder = scratch("older")?;
        let Opened {
            mut db,
            found,
            owed,
        } = older(old, &folder)?;
        assert_eq!(found, Found::Saved);
        marks.push(owed);
        take_all(&mut db, item(old, 1)?, &uploads, "old")?;
        db.save(NOW)?;
        let there = in_sqlite(&image(&file(&folder))?)?;
        assert!(schema(&there)? == *item(old, 2)?, "the tables");
        // one of them had the mark of a save already, in its place
        let (mut got, mut want) = (dump(&there)?, item(old, 3)?.clone());
        for rows in [&mut got, &mut want] {
            if let Value::Object(tables) = rows
                && let Some(Value::Array(meta)) = tables.get_mut("meta")
            {
                meta.retain(|row| at::<String>(row, 0).is_ok_and(|mark| mark != "saved"));
            }
        }
        same(&got, &want, "old")?;
    }
    let all = [
        "glucose",
        "glucose_hourly",
        "iphone_rows",
        "iphone_totals",
        "ecg",
        "workout_hr",
        "meds",
    ];
    let some = all
        .iter()
        .copied()
        .filter(|mark| !matches!(*mark, "glucose" | "meds"));
    assert_eq!(marks, [all.to_vec(), some.collect()]);
    Ok(())
}

/// The file `by` saved, and what the receiver of 0.4.2 made of it
fn held(by: &str) -> Made<(Vec<u8>, Value)> {
    let table = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/watch_saved.tsv.gz");
    let mut text = String::new();
    GzDecoder::new(File::open(table)?).read_to_string(&mut text)?;
    let line = text.lines().find(|line| line.starts_with(by));
    let mut parts = line.ok_or("no such line")?.split('\t').skip(1);
    let (sealed, told) = (
        parts.next().ok_or("no file")?,
        parts.next().ok_or("no rows")?,
    );
    let sealed = vault::base::decode_lenient(sealed.as_bytes()).ok_or("no base64")?;
    Ok((sealed, parsed(told)?))
}

#[test]
fn rust_opens_what_python_saved() -> Done {
    let folder = scratch("from_python")?;
    let (sealed, told) = held("python")?;
    fs::write(file(&folder), sealed)?;
    let Opened {
        mut db,
        found,
        owed,
    } = open(&folder)?;
    assert_eq!((found, owed), (Found::Saved, Vec::new()));
    // the same save again is the same rows, its own mark among them
    db.save(NOW)?;
    let there = in_sqlite(&image(&file(&folder))?)?;
    assert!(schema(&there)? == *of(&told, "schema")?);
    same(&dump(&there)?, of(&told, "rows")?, "python")?;
    assert_eq!(String::of(of(&told, "saved")?)?, STAMP);
    Ok(())
}

/// With a path in `WATCHDB_KEEP` it writes the file there that the maker of `watch_saved` has the receiver open
#[test]
fn python_opens_what_rust_saved() -> Done {
    let folder = scratch("for_python")?;
    // begun and written by the store alone: the uploads of the scenario that the receiver's own file is made of
    let table = table()?;
    let run = table
        .iter()
        .find(|(name, run)| name == "run" && at::<i64>(run, 0).is_ok_and(|seed| seed == 1));
    let (_, run) = run.ok_or("no such run")?;
    let mut db = open(&folder)?.db;
    take_all(&mut db, item(run, 2)?, &uploads(&table)?, "rust")?;
    db.save(NOW)?;
    if let Some(path) = std::env::var_os("WATCHDB_KEEP") {
        fs::copy(file(&folder), path)?;
        return Ok(());
    }
    // the file the receiver opened holds what the store saves now
    let (sealed, told) = held("rust")?;
    for sealed in [sealed, fs::read(file(&folder))?] {
        let there = in_sqlite(&unseal(&*ring()?, &sealed)?)?;
        assert!(schema(&there)? == *of(&told, "schema")?);
        same(&dump(&there)?, of(&told, "rows")?, "rust")?;
    }
    // and it knows every upload again
    for known in list(of(&told, "known")?)? {
        assert!(bool::of(known)?);
    }
    Ok(())
}

// ---------------------------------------------------------------- uploads, by hand

const DAY: &str = "2026-03-07";

fn sample(kind: &str, uuid: &str, v: f64) -> Sample {
    Sample {
        kind: kind.to_owned(),
        uuid: uuid.to_owned(),
        t: 1_772_900_000,
        day: DAY.to_owned(),
        v,
        v2: None,
        src: Some("Fictional Watch".to_owned()),
        v3: None,
        app: None,
        method: None,
    }
}

fn pulse(uuid: &str, v: f64) -> Taken {
    Taken {
        samples: vec![sample("heart_rate", uuid, v)],
        last_payload: Some(String::new()),
        ..Taken::default()
    }
}

fn day_of(sender: &str, seq: Option<i64>, steps: Option<f64>, distance: Option<f64>) -> Total {
    Total {
        day: DAY.to_owned(),
        sender: sender.to_owned(),
        seq,
        steps,
        distance,
        active_cal: None,
        total_cal: None,
    }
}

fn totals(totals: Vec<Total>) -> Taken {
    Taken {
        sequence: totals.first().and_then(|total| total.seq),
        totals,
        last_payload: Some(String::new()),
        ..Taken::default()
    }
}

fn glucose(app: &str, id: &str, sent_id: bool) -> Glucose {
    Glucose {
        app: app.to_owned(),
        src: "Fictional Meter".to_owned(),
        id: id.to_owned(),
        sent_id,
        t: 1_772_900_000,
        wall: "2026-03-07T12:00".to_owned(),
        v: 100.0,
        kind: None,
    }
}

fn flow(app: &str, id: &str, sent_id: bool) -> Cycle {
    Cycle {
        app: app.to_owned(),
        kind: "flow".to_owned(),
        id: id.to_owned(),
        sent_id,
        src: Some("Fictional App".to_owned()),
        day: Some(DAY.to_owned()),
        end_day: None,
        v: Some("medium".to_owned()),
        v2: None,
    }
}

fn deleted(kind: &str, uuid: &str) -> Deletion {
    Deletion {
        kind: Some(kind.to_owned()),
        uuid: uuid.to_owned(),
    }
}

fn part(n: f64, avg: f64, total: f64, complete: bool) -> Bucket {
    Bucket {
        kind: "heart_rate".to_owned(),
        start: 1_772_899_200,
        end: 1_772_902_800,
        day: DAY.to_owned(),
        n,
        avg: Some(avg),
        min: Some(avg - 1.0),
        max: Some(avg + 1.0),
        total: Some(total),
        complete,
    }
}

/// The rows of a table as the database has them by now
fn rows_in(db: &mut WatchDb, folder: &Folder, table: &str) -> Made<Vec<Value>> {
    let (_, rows) = saved(db, folder)?;
    Ok(list(of(&rows, table)?)?.to_vec())
}

/// The rows of every table as a database has them by now, sorted, without the uploads' own and the marks
fn contents(db: &mut WatchDb, folder: &Folder) -> Made<Vec<String>> {
    let (_, rows) = saved(db, folder)?;
    let Value::Object(tables) = rows else {
        return Err("no tables".into());
    };
    let mut found = Vec::new();
    for (name, rows) in tables.iter() {
        if !matches!(name.as_str(), "processed" | "meta") {
            for row in list(rows)? {
                let style = json::Style {
                    ascii: true,
                    sort_keys: false,
                    compact: true,
                };
                found.push(format!("{} {}", name.as_str(), json::write(row, style)));
            }
        }
    }
    found.sort();
    Ok(found)
}

/// Every order of `left` uploads
fn orders(left: &[usize]) -> Vec<Vec<usize>> {
    if left.is_empty() {
        return vec![Vec::new()];
    }
    let mut all = Vec::new();
    for &first in left {
        let rest: Vec<usize> = left.iter().copied().filter(|&one| one != first).collect();
        for mut order in orders(&rest) {
            order.insert(0, first);
            all.push(order);
        }
    }
    all
}

#[test]
fn the_order_of_uploads_does_not_matter() -> Done {
    let android = |seq, steps| day_of("health_connect", Some(seq), Some(steps), Some(5.0));
    let all = [
        // parts of one hour, a reading sent twice alike, and a day's totals from three uploads of one phone
        Taken {
            buckets: vec![part(2.0, 60.0, 8.0, false)],
            samples: vec![sample("weight", "w", 70.0)],
            ..totals(vec![android(1, 100.0)])
        },
        Taken {
            buckets: vec![part(6.0, 64.0, 2.0, false)],
            samples: vec![sample("weight", "w", 70.0)],
            glucose: vec![glucose("healthkit_ios", "g", true)],
            ..totals(vec![android(3, 300.0)])
        },
        Taken {
            buckets: vec![part(8.0, 70.0, 1.0, false)],
            glucose: vec![glucose("healthkit_ios", "g", true)],
            ..totals(vec![android(2, 900.0)])
        },
        // another phone's, which counts its own uploads
        totals(vec![day_of("healthkit_ios", Some(1), Some(250.0), None)]),
        Taken {
            points: vec![Point {
                key: "steps".to_owned(),
                src: "a".to_owned(),
                t: 5,
                day: DAY.to_owned(),
                v: Some(9.0),
                min: None,
                max: None,
            }],
            ..Taken::default()
        },
    ];
    let mut first = None;
    for order in orders(&[0, 1, 2, 3, 4]) {
        let folder = scratch("order")?;
        let mut db = open(&folder)?.db;
        for at in order {
            db.take(
                &plain(all.get(at).ok_or("an upload")?),
                &at.to_string(),
                NOW,
            )?;
        }
        let rows = contents(&mut db, &folder)?;
        let first = first.get_or_insert_with(|| rows.clone());
        assert!(rows == *first);
        // the newest upload's totals of each phone, and all the parts of the hour
        for row in [
            "totals [\"2026-03-07\",\"health_connect\",3,300.0,5.0,null,null]",
            "totals [\"2026-03-07\",\"healthkit_ios\",1,250.0,null,null,null]",
            "buckets [\"heart_rate\",1772899200,1772902800,\"2026-03-07\",16,66.5,59.0,71.0,11.0]",
        ] {
            assert!(rows.iter().any(|there| there == row), "{row}");
        }
    }
    assert!(first.is_some());
    Ok(())
}

#[test]
fn a_phones_totals_are_replaced_by_its_own_later_ones_alone() -> Done {
    let folder = scratch("own_totals")?;
    let mut db = open(&folder)?.db;
    for (at_step, (sender, seq, steps, want)) in [
        ("health_connect", Some(3), 100.0, [100.0, 0.0]),
        ("healthkit_ios", Some(1), 7.0, [100.0, 7.0]),
        ("health_connect", Some(2), 200.0, [100.0, 7.0]),
        ("health_connect", Some(3), 300.0, [300.0, 7.0]),
        // one that says no place isn't known to be older, and any is later than it
        ("health_connect", None, 400.0, [400.0, 7.0]),
        ("health_connect", Some(0), 500.0, [500.0, 7.0]),
        ("healthkit_ios", Some(2), 8.0, [500.0, 8.0]),
    ]
    .into_iter()
    .enumerate()
    {
        let one = day_of(sender, seq, Some(steps), None);
        db.take(&plain(&totals(vec![one])), &at_step.to_string(), NOW)?;
        let mut got = [0.0, 0.0];
        for row in rows_in(&mut db, &folder, "totals")? {
            let [android, iphone] = &mut got;
            let its = if at::<String>(&row, 1)? == "health_connect" {
                android
            } else {
                iphone
            };
            *its += at::<f64>(&row, 3)?;
        }
        assert_eq!(got, want, "{at_step}");
    }
    Ok(())
}

#[test]
fn a_part_of_an_hour_is_added_and_a_whole_one_replaces() -> Done {
    let folder = scratch("hours")?;
    let mut db = open(&folder)?.db;
    // the count, the average and the total after each
    for (at_step, (one, want)) in [
        (part(2.0, 60.0, 1.0, false), [2.0, 60.0, 1.0]),
        (part(2.0, 70.0, 1.0, false), [4.0, 65.0, 2.0]),
        (part(3.0, 50.0, 1.0, true), [3.0, 50.0, 1.0]),
        // none counted: the average is the new one
        (part(0.0, 80.0, 1.0, true), [0.0, 80.0, 1.0]),
        (part(0.0, 90.0, 1.0, false), [0.0, 90.0, 2.0]),
    ]
    .into_iter()
    .enumerate()
    {
        let taken = Taken {
            buckets: vec![one],
            ..Taken::default()
        };
        db.take(&plain(&taken), &at_step.to_string(), NOW)?;
        let rows = rows_in(&mut db, &folder, "buckets")?;
        let row = rows.first().ok_or("an hour")?;
        let got: [f64; 3] = [at(row, 4)?, at(row, 5)?, at(row, 8)?];
        assert_eq!((rows.len(), got), (1, want), "{at_step}");
    }
    // zeros that are added have no sign, as Python's `or 0` leaves them
    let mut db = open(&scratch("hours")?)?.db;
    for digest in ["1", "2"] {
        let taken = Taken {
            buckets: vec![part(-0.0, -0.0, -0.0, false)],
            ..Taken::default()
        };
        db.take(&plain(&taken), digest, NOW)?;
        let rows = rows_in(&mut db, &folder, "buckets")?;
        let count: f64 = at(rows.first().ok_or("an hour")?, 4)?;
        assert!(!count.is_sign_negative(), "after {digest}");
    }
    let rows = rows_in(&mut db, &folder, "buckets")?;
    let row = rows.first().ok_or("an hour")?;
    for (place, sign) in [(4, false), (5, true), (8, false)] {
        assert_eq!(at::<f64>(row, place)?.is_sign_negative(), sign, "{place}");
    }
    Ok(())
}

#[test]
fn an_iphones_reading_takes_the_place_of_its_own_copy_alone() -> Done {
    let folder = scratch("copies")?;
    let mut db = open(&folder)?.db;
    let mut of = |taken: &Said, digest: &str| -> Made<[Vec<String>; 2]> {
        db.take(taken, digest, NOW)?;
        let ids = |rows: Vec<Value>, place| -> Made<Vec<String>> {
            rows.iter()
                .map(|row| {
                    Ok(format!(
                        "{} {}",
                        at::<String>(row, 0)?,
                        at::<String>(row, place)?
                    ))
                })
                .collect()
        };
        Ok([
            ids(rows_in(&mut db, &folder, "glucose")?, 2)?,
            ids(rows_in(&mut db, &folder, "cycle")?, 2)?,
        ])
    };
    let upload = |app: &str, ids: &[(&str, bool)]| {
        let taken = Taken {
            glucose: ids
                .iter()
                .map(|(id, sent)| glucose(app, id, *sent))
                .collect(),
            cycle: ids.iter().map(|(id, sent)| flow(app, id, *sent)).collect(),
            ..Taken::default()
        };
        said(Tracking::Kept, taken)
    };
    of(&upload("hc", &[("a", true), ("b", true), ("c", true)]), "1")?;
    of(&upload("hae", &[("a", true)]), "2")?;
    // another sender may pass on an Android phone's records, ids and all
    of(&upload("another.app", &[("a", true)]), "3")?;
    let got = of(&upload("healthkit_ios", &[("a", true), ("b", false)]), "4")?;
    let want = [
        "another.app a",
        "hae a",
        "hc b",
        "hc c",
        "healthkit_ios a",
        "healthkit_ios b",
    ];
    let want = want.map(str::to_owned).to_vec();
    assert_eq!(got, [want.clone(), want]);
    // a deletion takes it out whoever sent it, but for Health Auto Export's
    let gone = Taken {
        deletions: vec![
            deleted("blood_glucose", "a"),
            deleted("menstruation_flow", "a"),
        ],
        ..Taken::default()
    };
    let gone = said(Tracking::Kept, gone);
    let want = ["hae a", "hc b", "hc c", "healthkit_ios b"];
    let want = want.map(str::to_owned).to_vec();
    assert_eq!(of(&gone, "5")?, [want.clone(), want]);
    Ok(())
}

#[test]
fn cycle_records_are_written_only_where_they_are_tracked() -> Done {
    let folder = scratch("untracked")?;
    let mut db = open(&folder)?.db;
    let upload = |tracking, deletions| {
        let taken = Taken {
            cycle: vec![flow("hc", "a", true)],
            deletions,
            ..Taken::default()
        };
        said(tracking, taken)
    };
    // how many there are, and the mark that the archive is to be cleaned
    let mut after = |taken: &Said, digest: &str| -> Made<(Changed, usize, Option<String>)> {
        let changed = db.take(taken, digest, NOW)?;
        let there = rows_in(&mut db, &folder, "cycle")?.len();
        let marks = rows_in(&mut db, &folder, "meta")?;
        let clean = marks
            .iter()
            .find(|row| at::<String>(row, 0).is_ok_and(|k| k == "cycle_clean"));
        Ok((changed, there, clean.map(|row| at(row, 1)).transpose()?))
    };
    // from a reader that gives the rows all the same
    let nothing = upload(Tracking::Nothing, Vec::new());
    assert_eq!(after(&nothing, "1")?, (Changed::Records(0), 0, None));
    let marked = Some("0".to_owned());
    let unwanted = upload(Tracking::Unwanted, vec![deleted("menstruation_flow", "a")]);
    // the archive has it, though it is an upload the database has
    assert_eq!(
        after(&unwanted, "1")?,
        (Changed::Nothing, 0, marked.clone())
    );
    assert_eq!(
        after(&unwanted, "2")?,
        (Changed::Records(0), 0, marked.clone())
    );
    let kept = upload(Tracking::Kept, Vec::new());
    assert_eq!(after(&kept, "3")?, (Changed::Records(1), 1, marked.clone()));
    assert_eq!(
        after(&unwanted, "4")?,
        (Changed::Records(0), 1, marked.clone())
    );
    // one that is kept says it too
    let folder = scratch("tracked")?;
    let mut db = open(&folder)?.db;
    db.take(&kept, "1", NOW)?;
    let marks = rows_in(&mut db, &folder, "meta")?;
    assert!(
        marks
            .iter()
            .any(|row| at::<String>(row, 0).is_ok_and(|k| k == "cycle_clean"))
    );
    Ok(())
}

#[test]
fn a_deletion_is_of_the_table_its_word_names() -> Done {
    let folder = scratch("words")?;
    let mut db = open(&folder)?.db;
    let mut taken = Taken {
        glucose: vec![glucose("hc", "x", true)],
        sleep: vec![Sleep {
            uuid: "x".to_owned(),
            end: 5,
            day: DAY.to_owned(),
            duration: -0.0,
            stages: "[]".to_owned(),
            src: None,
        }],
        exercise: vec![Exercise {
            uuid: "x".to_owned(),
            start: 1,
            end: 2,
            day: DAY.to_owned(),
            kind: None,
            name: None,
            title: None,
            duration: None,
            src: None,
            hr: None,
        }],
        ..Taken::default()
    };
    // the upload's word, and how the row that it names begins once written
    let mut words = vec![
        ("blood_glucose", "glucose [\"hc\"".to_owned()),
        ("sleep", "sleep [\"x\",5".to_owned()),
        ("exercise", "exercise [\"x\"".to_owned()),
    ];
    for (word, kind) in [
        ("menstruation_flow", "flow"),
        ("menstruation_period", "period"),
        ("ovulation_test", "ovulation"),
        ("cervical_mucus", "mucus"),
        ("intermenstrual_bleeding", "spotting"),
    ] {
        let record = flow("hc", "x", true);
        taken.cycle.push(Cycle {
            kind: kind.to_owned(),
            ..record
        });
        words.push((word, format!("cycle [\"hc\",\"{kind}\"")));
    }
    for kind in [
        "heart_rate",
        "resting_heart_rate",
        "heart_rate_variability",
        "oxygen_saturation",
        "respiratory_rate",
        "skin_temperature",
        "body_temperature",
        "blood_pressure",
        "weight",
        "body_fat",
        "lean_body_mass",
        "bone_mass",
        "body_water_mass",
        "basal_metabolic_rate",
        "vo2_max",
    ] {
        taken.samples.push(sample(kind, "x", 1.0));
        words.push((kind, format!("samples [\"{kind}\"")));
    }
    // one whose deletions the receiver passes over
    taken.samples.push(sample("made_up", "x", 1.0));
    db.take(&said(Tracking::Kept, taken.clone()), "all", NOW)?;
    let mut left = contents(&mut db, &folder)?;
    assert_eq!(left.len(), words.len() + 1);
    // a length of no time has no sign
    assert!(
        left.iter()
            .any(|row| row == "sleep [\"x\",5,\"2026-03-07\",0,\"[]\",null]")
    );
    for word in ["made_up", "steps"] {
        let gone = Taken {
            deletions: vec![deleted(word, "x")],
            ..Taken::default()
        };
        db.take(&plain(&gone), word, NOW)?;
        assert!(contents(&mut db, &folder)? == left, "{word}");
    }
    for (word, row) in words {
        let gone = Taken {
            deletions: vec![deleted(word, "x")],
            ..Taken::default()
        };
        db.take(&said(Tracking::Kept, gone), word, NOW)?;
        left.retain(|there| !there.starts_with(&row));
        assert!(contents(&mut db, &folder)? == left, "{word}");
    }
    assert_eq!(left.len(), 1);
    Ok(())
}

#[test]
fn what_is_deleted_is_gone_from_the_file() -> Done {
    let folder = scratch("deleted")?;
    let mut db = open(&folder)?.db;
    db.take(&plain(&pulse("Madeup-id", 61.0)), "1", NOW)?;
    db.save(NOW)?;
    assert!(has(&image(&file(&folder))?, b"Madeup-id"));
    // by a database that was read from its file, as most are
    let mut db = open(&folder)?.db;
    let gone = Taken {
        deletions: vec![deleted("heart_rate", "Madeup-id")],
        ..Taken::default()
    };
    db.take(&plain(&gone), "2", NOW)?;
    db.save(NOW)?;
    assert_eq!(readings(&folder)?, 0);
    assert!(!has(&image(&file(&folder))?, b"Madeup-id"));
    Ok(())
}

#[test]
fn a_deletions_id_is_matched_as_it_is() -> Done {
    let folder = scratch("deletions")?;
    let mut db = open(&folder)?.db;
    let ids = [
        "a%", "a%#1", "a%#é", "ab", "ab#1", "a_", "b", "b#", "é", "é#2", "éé#2",
    ];
    let taken = Taken {
        samples: ids
            .iter()
            .map(|id| sample("blood_pressure", id, 120.0))
            .collect(),
        ..Taken::default()
    };
    db.take(&plain(&taken), "1", NOW)?;
    let gone = Taken {
        deletions: vec![
            deleted("blood_pressure", "a%"),
            deleted("blood_pressure", "b"),
            deleted("blood_pressure", "é"),
            deleted("heart_rate", "ab"),
            Deletion {
                kind: None,
                uuid: "ab".to_owned(),
            },
        ],
        ..Taken::default()
    };
    assert_eq!(db.take(&plain(&gone), "2", NOW)?, Changed::Records(0));
    let rows = rows_in(&mut db, &folder, "samples")?;
    let left = rows
        .iter()
        .map(|row| at(row, 1))
        .collect::<Made<Vec<String>>>()?;
    assert_eq!(left, ["ab", "ab#1", "a_", "éé#2"]);
    Ok(())
}

#[test]
fn an_upload_is_written_whole_or_not_at_all_and_once() -> Done {
    let folder = scratch("whole")?;
    let mut db = open(&folder)?.db;
    let recording = |meta: &str| Ecg {
        key: "ecg:1".to_owned(),
        start: "2026-03-07T08:00:00-06:00".to_owned(),
        meta: meta.to_owned(),
        wave: None,
    };
    let mut first = pulse("a", 60.0);
    first.ecg = vec![recording("no object")];
    first.zone = Some("America/Chicago".to_owned());
    assert_eq!(db.take(&plain(&first), "1", NOW)?, Changed::Records(2));
    let before = saved(&mut db, &folder)?;
    // the same again, whatever it is said to hold
    assert_eq!(
        db.take(&plain(&pulse("z", 1.0)), "1", NOW)?,
        Changed::Nothing
    );
    assert!(saved(&mut db, &folder)? == before);
    // one that fails at its last row: the recording there can't be read, so not added to
    let mut second = pulse("b", 61.0);
    second.ecg = vec![recording("{}")];
    second.zone = Some("UTC".to_owned());
    second.totals = vec![day_of("health_connect", Some(1), Some(5.0), None)];
    let failed = db.take(&plain(&second), "2", NOW);
    assert_eq!(
        failed,
        Err(StoreError::Body {
            table: "ecg",
            column: "meta"
        })
    );
    assert!(saved(&mut db, &folder)? == before);
    // and its digest isn't there, so it can come again
    second.ecg.clear();
    assert_eq!(db.take(&plain(&second), "2", NOW)?, Changed::Records(1));
    // a moment in no year is refused before anything is written
    let after = saved(&mut db, &folder)?;
    let nowhen = Err(StoreError::Io(std::io::ErrorKind::InvalidInput));
    assert_eq!(
        db.take(&plain(&pulse("c", 1.0)), "3", Moment(i64::MAX)),
        nowhen
    );
    assert!(saved(&mut db, &folder)? == after);
    Ok(())
}

#[test]
fn what_is_held_has_a_limit() -> Done {
    let (folder, _) = kept("held")?;
    let size = image(&file(&folder))?.len() as u64;
    let long = Taken {
        exercise: vec![Exercise {
            uuid: "w".to_owned(),
            start: 0,
            end: 1,
            day: DAY.to_owned(),
            kind: None,
            name: None,
            title: None,
            duration: None,
            src: None,
            hr: Some("9".repeat(10_000)),
        }],
        ..Taken::default()
    };
    // of pages of 4096 bytes it takes two more than there are
    for (pages, want) in [
        (0, Err(StoreError::Full)),
        (1, Err(StoreError::Full)),
        (2, Ok(Changed::Records(1))),
    ] {
        let limits = Limits {
            held: size + pages * 4096,
            ..Limits::server()
        };
        let mut db = WatchDb::open_within(&folder, &first(), &ring()?, NOW, limits)?.db;
        let got = db.take(&plain(&long), "1", NOW);
        assert_eq!(got, want, "{pages}");
        // it goes on, with all of it or nothing
        db.take(&plain(&pulse("z", 60.0)), "2", NOW)?;
        let other = scratch("held_after")?;
        fs::copy(file(&folder), file(&other))?;
        db.save(NOW)?;
        let there = in_sqlite(&image(&file(&folder))?)?;
        let count = |table: &str| -> Made<i64> {
            let sql = format!("SELECT count(*) FROM {table}");
            Ok(there.query_row(&sql, [], |row| row.get(0))?)
        };
        let workouts = i64::from(got.is_ok());
        assert_eq!(
            (count("exercise")?, count("samples")?),
            (workouts, 4),
            "{pages}"
        );
        fs::copy(file(&other), file(&folder))?;
    }
    Ok(())
}

#[test]
fn nothing_it_says_of_itself_quotes_what_it_holds() -> Done {
    let folder = scratch("said")?;
    let mut opened = open(&folder)?;
    let mut taken = pulse("SECRET-1", 61.5);
    taken.ecg = vec![Ecg {
        key: "SECRET-2".to_owned(),
        start: "SECRET-3".to_owned(),
        meta: "SECRET-4".to_owned(),
        wave: None,
    }];
    opened.db.take(&plain(&taken), "1", NOW)?;
    let failed = opened
        .db
        .take(&plain(&taken), "2", NOW)
        .err()
        .ok_or("no error")?;
    let said = format!(
        "{opened:?} {:?} {failed:?} {failed} {:?}",
        opened.db, opened.found
    );
    assert!(!said.contains("SECRET") && !said.contains("61.5"));
    assert!(!said.contains(&*folder.data().to_string_lossy()));
    Ok(())
}

// ---------------------------------------------------------------- the archived uploads

/// Reads the made-up payloads of these tests: `pulse <id> <bpm>`, `nothing`, and anything else is unreadable
fn read(body: &[u8], _zone: Option<&str>) -> Said {
    let words: Vec<&str> =
        std::str::from_utf8(body).map_or(Vec::new(), |text| text.split(' ').collect());
    let upload = match words.as_slice() {
        ["pulse", id, v] => v
            .trim_end_matches('\n')
            .parse()
            .map_or(Upload::NotRead, |v| Upload::Rows(Box::new(pulse(id, v)))),
        ["nothing"] => Upload::Passed,
        _ => Upload::NotRead,
    };
    Said {
        tracking: Tracking::Nothing,
        upload,
    }
}

#[test]
fn a_damaged_file_is_set_aside_sealed_and_made_again() -> Done {
    for bytes in [seal(&key(0), b"not a database")?, vec![0; 8192]] {
        let (folder, _) = kept("made_again")?;
        // one that holds nothing, one that is no upload, and one that can't be unpacked
        archive(&folder, "2026/03/08/120000000000-d", b"nothing", &key(0))?;
        archive(&folder, "2026/03/08/120000000001-e", b"{}", &key(0))?;
        let broken = archive(&folder, "2026/03/08/120000000002-f", b"pulse f 1", &key(0))?;
        fs::write(&broken, seal(&key(0), b"not packed")?)?;
        let damaged = archive(&folder, "2026/03/08/120000000003-g", b"pulse g 1", &key(0))?;
        fs::write(&damaged, fs::read(&damaged)?.get(..30).unwrap_or_default())?;
        // from before encryption
        let plain = archive(&folder, "2026/03/08/120000000004-h", b"pulse h 63", &key(0))?;
        fs::write(&plain, unseal(&*ring()?, &fs::read(&plain)?)?)?;
        fs::write(file(&folder), &bytes)?;
        let Opened { mut db, found, .. } = open(&folder)?;
        let name = format!("watch.db.unreadable-{STAMP}");
        assert!(image(&folder.data().join(&name)).is_ok());
        assert_eq!(found, Found::Damaged { name });
        let want = CaughtUp {
            taken: 4,
            unread: 3,
            unlisted: 0,
            newest: Some("20261231235000000000".to_owned()),
            ..CaughtUp::default()
        };
        assert_eq!(db.catch_up(Begin::LastSave, NOW, &mut read)?, want);
        db.save(NOW)?;
        assert_eq!(
            (open(&folder)?.found, readings(&folder)?),
            (Found::Saved, 4)
        );
    }
    Ok(())
}

#[test]
fn an_uploads_missing_key_stops_the_catching_up() -> Done {
    let (folder, _) = kept("upload_key")?;
    archive(&folder, "2026/12/31/235900000000-d", b"pulse d 1", &key(7))?;
    let before = everything(folder.data())?;
    let caught = open(&folder)?.db.catch_up(Begin::LastSave, NOW, &mut read);
    assert_eq!(
        caught.err(),
        Some(StoreError::Vault(VaultError::UnknownKey))
    );
    assert!(everything(folder.data())? == before);
    Ok(())
}

#[test]
fn only_what_came_since_the_last_save_is_taken() -> Done {
    let (folder, _) = kept("since")?;
    // ten minutes before the save's mark, one moment earlier, and after it
    for (when, body) in [
        ("2026/12/31/234958999990-d", "pulse d 1"),
        ("2026/12/31/234958999989-e", "pulse e 1"),
        ("2027/01/01/000000000000-f", "pulse f 1"),
    ] {
        archive(&folder, when, body.as_bytes(), &key(0))?;
    }
    fs::write(folder.data().join("raw/2026/12/31/notes.txt"), "pulse g 1")?;
    let mut db = open(&folder)?.db;
    let newest = Some("20270101000000000000".to_owned());
    let want = CaughtUp {
        taken: 2,
        newest,
        ..CaughtUp::default()
    };
    assert_eq!(db.catch_up(Begin::LastSave, NOW, &mut read)?, want);
    // once more there is nothing new
    assert_eq!(
        db.catch_up(Begin::LastSave, NOW, &mut read)?,
        CaughtUp::default()
    );
    db.save(NOW)?;
    assert_eq!(readings(&folder)?, 5);
    // one that was written before saves were marked has every upload
    let mut there = Connection::open_in_memory()?;
    there.execute_batch("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")?;
    fs::write(file(&folder), seal(&key(0), &there.serialize("main")?)?)?;
    let caught = open(&folder)?
        .db
        .catch_up(Begin::LastSave, NOW, &mut read)?;
    assert_eq!(caught, CaughtUp::default());
    // a mark that is no moment stops it
    for bad in [
        "2026",
        "20261332000000000000",
        "20261231240000000000",
        "2026123123595899999x",
    ] {
        there.execute("INSERT OR REPLACE INTO meta VALUES('saved', ?1)", [bad])?;
        fs::write(file(&folder), seal(&key(0), &there.serialize("main")?)?)?;
        let caught = open(&folder)?.db.catch_up(Begin::LastSave, NOW, &mut read);
        assert!(matches!(caught, Err(StoreError::Body { .. })), "{bad}");
    }
    // where there is no folder yet there are none
    let slot = Slot("3".to_owned());
    let mut db = WatchDb::open(&folder, &slot, &ring()?, NOW)?.db;
    assert_eq!(
        db.catch_up(Begin::LastSave, NOW, &mut read)?,
        CaughtUp::default()
    );
    Ok(())
}

#[test]
fn an_upload_that_names_no_zone_is_read_with_the_last_one() -> Done {
    let folder = scratch("zones")?;
    for (when, body) in [
        ("2026/01/01/000000000000-a", "one"),
        ("2026/01/02/000000000000-b", "two"),
        ("2026/01/03/000000000000-c", "three"),
    ] {
        archive(&folder, when, body.as_bytes(), &key(0))?;
    }
    let mut asked = Vec::new();
    let mut db = open(&folder)?.db;
    db.catch_up(Begin::LastSave, NOW, &mut |body, zone| {
        asked.push((
            String::from_utf8_lossy(body).into_owned(),
            zone.map(str::to_owned),
        ));
        plain(&Taken {
            zone: (body == b"two").then(|| "UTC".to_owned()),
            ..Taken::default()
        })
    })?;
    let of = |body: &str, zone: Option<&str>| (body.to_owned(), zone.map(str::to_owned));
    assert_eq!(
        asked,
        [of("one", None), of("two", None), of("three", Some("UTC"))]
    );
    Ok(())
}

#[test]
fn uploads_are_taken_from_the_oldest_and_what_is_left_out_is_counted() -> Done {
    let folder = scratch("in_order")?;
    let mut all = Vec::new();
    for day in ["2026/01/09", "2025/12/31", "2026/01/10"] {
        for at in [7, 1, 12, 3, 9, 4] {
            let when = format!("{day}/0000000000{at:02}-a");
            archive(&folder, &when, when.as_bytes(), &key(0))?;
            all.push(when);
        }
    }
    all.sort();
    // a folder whose name is no text, and one that can't be listed, which root can
    let raw = folder.data().join("raw");
    fs::create_dir(raw.join(OsStr::from_bytes(b"\xff")))?;
    let locked = raw.join("2024");
    fs::create_dir(&locked)?;
    fs::set_permissions(&locked, Permissions::from_mode(0o000))?;
    let unlisted = 1 + u64::from(fs::read_dir(&locked).is_err());
    let mut asked = Vec::new();
    let mut db = open(&folder)?.db;
    let caught = db.catch_up(Begin::LastSave, NOW, &mut |body, _| {
        asked.push(String::from_utf8_lossy(body).into_owned());
        // each holds the same recording, which isn't kept as JSON: no second one can be added to it
        plain(&Taken {
            ecg: vec![Ecg {
                key: "e".to_owned(),
                start: String::new(),
                meta: "no object".to_owned(),
                wave: None,
            }],
            ..Taken::default()
        })
    });
    fs::set_permissions(&locked, Permissions::from_mode(0o700))?;
    let want = CaughtUp {
        taken: 1,
        unread: 17,
        unlisted,
        newest: Some("20251231000000000001".to_owned()),
        ..CaughtUp::default()
    };
    assert_eq!(caught?, want);
    assert_eq!(asked, all);
    Ok(())
}

#[test]
fn an_archived_uploads_size_has_a_limit() -> Done {
    let folder = scratch("upload_limits")?;
    archive(&folder, "2026/01/01/000000000000-a", b"pulse a 60", &key(0))?;
    archive(
        &folder,
        "2026/01/01/000000000001-b",
        b"pulse b 600",
        &key(0),
    )?;
    let limits = Limits {
        upload: 10,
        ..Limits::server()
    };
    let mut db = WatchDb::open_within(&folder, &first(), &ring()?, NOW, limits)?.db;
    let caught = db.catch_up(Begin::LastSave, NOW, &mut read)?;
    assert_eq!((caught.taken, caught.unread), (1, 1));
    // of the file, before it is read: 33 MiB, and one byte more. Neither is anything
    let folder = scratch("upload_limits_2")?;
    let day = folder.data().join("raw/2026/01/01");
    fs::create_dir_all(&day)?;
    for (name, size) in [("0-a", 33 << 20), ("1-b", (33 << 20) + 1)] {
        let path = day.join(format!("{name}.json.gz"));
        // an upload that is long by the empty lines after it, packed as it is
        let mut packed = GzEncoder::new(Vec::new(), Compression::none());
        let mut body = b"pulse a 60".to_vec();
        body.resize(size - 100_000, b'\n');
        packed.write_all(&body)?;
        let mut packed = packed.finish()?;
        // all but the seal is made up by parts that hold nothing but a name, each of 21 bytes and its name's
        while let Some(left) = (size - 36)
            .checked_sub(packed.len())
            .filter(|&left| left > 0)
        {
            let part = if left < 30_000 { left } else { 20_000 };
            packed.extend_from_slice(&[0x1f, 0x8b, 8, 8, 0, 0, 0, 0, 0, 0xff]);
            packed.resize(packed.len() + part - 21, b'n');
            packed.extend_from_slice(&[0, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        }
        fs::write(&path, seal(&key(0), &packed)?)?;
        assert_eq!(fs::metadata(&path)?.len(), size as u64);
    }
    let mut db = open(&folder)?.db;
    let caught = db.catch_up(Begin::LastSave, NOW, &mut read)?;
    assert_eq!((caught.taken, caught.unread), (1, 1));
    Ok(())
}

// ---------------------------------------------------------------- the figures

fn spreads(rows: &[Spread]) -> Vec<Value> {
    let amount = |x: Option<f64>| x.map_or(Value::Null, Value::Float);
    rows.iter()
        .map(|s| {
            Value::Array(vec![
                Value::Str(s.day.clone()),
                amount(s.sum),
                Value::Float(s.n),
                amount(s.min),
                amount(s.max),
            ])
        })
        .collect()
}

/// The rows of a statement of the summary's that are on a day, each number as the summary's `number` reads it
fn on_a_day(rows: &Value) -> Made<Vec<Value>> {
    let mut found = Vec::new();
    for row in list(rows)? {
        if *item(row, 0)? == Value::Null {
            continue;
        }
        let cells = list(row)?
            .iter()
            .enumerate()
            .map(|(place, cell)| match cell {
                Value::Int(n) => n.to_f64().map_or(Value::Null, Value::Float),
                Value::Float(x) if !x.is_finite() => Value::Null,
                // as many as there are, and none
                Value::Null if place == 2 => Value::Float(0.0),
                Value::Str(text) if place > 0 => {
                    pycompat::number::parse_float(text).map_or(Value::Null, Value::Float)
                }
                cell => cell.clone(),
            });
        found.push(Value::Array(cells.collect()));
    }
    Ok(found)
}

fn rows_agree(got: &[Value], want: &[Value], said: &str) -> Done {
    assert_eq!(got.len(), want.len(), "{said}");
    for (at, (got, want)) in got.iter().zip(want).enumerate() {
        assert!(exactly(got, want)?, "{said}: row {at}");
    }
    Ok(())
}

fn text(text: &str) -> Value {
    Value::Str(text.to_owned())
}

fn or_null<T>(value: Option<&T>, made: impl Fn(&T) -> Value) -> Value {
    value.map_or(Value::Null, made)
}

/// What a run's figures are against what the summary of 0.4.2 asked its database and got
fn figures_agree(db: &WatchDb, want: &Value, tracked: bool, run: &str) -> Done {
    let rows: Rows = db.figures(tracked)?;
    let real = |x: &f64| Value::Float(*x);
    let word = |x: &String| text(x);
    let whole = |n: i64| Value::Int(Int::Small(n));
    let mut samples = rows.samples.as_slice();
    // as many as there are of one type and method, taken from the front
    let mut next = |kind: &str| {
        let method = samples.first().and_then(|s| s.method);
        let many = samples
            .iter()
            .take_while(|s| s.kind == kind && s.method == method)
            .count();
        let (these, rest) = samples.split_at(many);
        samples = rest;
        these
    };
    // one a statement: as many as the summary has
    for (name, statements) in [
        ("samples", 7),
        ("averages", 7),
        ("buckets", 7),
        ("home", 2),
        ("vitals", 2),
    ] {
        assert_eq!(list(of(want, name)?)?.len(), statements, "{run}: {name}");
    }
    for asked in list(of(want, "samples")?)? {
        let want = on_a_day(item(asked, 2)?)?;
        let kind: String = at(asked, 0)?;
        let got = if want.is_empty() { &[] } else { next(&kind) };
        rows_agree(&spreads(got), &want, &format!("{run}: {kind}"))?;
    }
    for asked in list(of(want, "averages")?)? {
        let want = on_a_day(item(asked, 1)?)?;
        let kind: String = at(asked, 0)?;
        let got = if want.is_empty() { &[] } else { next(&kind) };
        let got: Vec<Value> = got
            .iter()
            .map(|s| {
                let average = s.sum.map_or(Value::Null, |sum| Value::Float(sum / s.n));
                Value::Array(vec![text(&s.day), average])
            })
            .collect();
        rows_agree(&got, &want, &format!("{run}: {kind}"))?;
    }
    let mut buckets = Vec::new();
    for asked in list(of(want, "buckets")?)? {
        buckets.extend(on_a_day(item(asked, 1)?)?);
    }
    rows_agree(
        &spreads(&rows.buckets),
        &buckets,
        &format!("{run}: buckets"),
    )?;
    let totals: Vec<Value> = rows
        .totals
        .iter()
        .map(|t| {
            let each = [t.steps, t.distance, t.active_cal, t.total_cal];
            let each = each.iter().map(|x| or_null(x.as_ref(), real));
            Value::Array([text(&t.day)].into_iter().chain(each).collect())
        })
        .collect();
    rows_agree(
        &totals,
        list(of(want, "totals")?)?,
        &format!("{run}: totals"),
    )?;
    let sleep: Vec<Value> = rows
        .sleep
        .iter()
        .map(|s| {
            let duration = or_null(s.duration.as_ref(), real);
            Value::Array(vec![text(&s.day), duration, text(&s.stages)])
        })
        .collect();
    let mut nights = Vec::new();
    for row in list(of(want, "sleep")?)? {
        let (day, duration): (String, f64) = (at(row, 0)?, at(row, 1)?);
        nights.push(Value::Array(vec![
            text(&day),
            Value::Float(duration),
            item(row, 2)?.clone(),
        ]));
    }
    rows_agree(&sleep, &nights, &format!("{run}: sleep"))?;
    let exercise = list(of(want, "exercise")?)?;
    assert_eq!(rows.exercise.len(), exercise.len(), "{run}");
    for (got, want) in rows.exercise.iter().zip(exercise) {
        let said = (
            got.start, got.end, &got.kind, &got.name, &got.title, &got.hr, &got.src,
        );
        assert!(
            said == (
                at(want, 0)?,
                at(want, 1)?,
                &at(want, 2)?,
                &at(want, 3)?,
                &at(want, 4)?,
                &at(want, 6)?,
                &at(want, 7)?
            ),
            "{run}: exercise"
        );
        // one kept as words is none
        assert!(
            got.duration == at::<Option<f64>>(want, 5).unwrap_or(None),
            "{run}: exercise"
        );
    }
    let mut home = rows.home.iter();
    for asked in list(of(want, "home")?)? {
        for row in list(item(asked, 1)?)? {
            // what an older version kept as words is no reading
            let Ok(v) = at::<f64>(row, 2) else {
                continue;
            };
            let got = home.next().ok_or("a reading")?;
            assert!(
                got.kind == at::<String>(asked, 0)?
                    && (got.t, got.v, got.v2, got.v3) == (at(row, 0)?, v, at(row, 3)?, at(row, 4)?),
                "{run}: home"
            );
            assert!(
                (&got.day, &got.src, &got.app) == (&at(row, 1)?, &at(row, 5)?, &at(row, 6)?),
                "{run}: home"
            );
        }
    }
    assert!(home.next().is_none(), "{run}: home");
    let mut vitals = rows.vitals.iter();
    for asked in list(of(want, "vitals")?)? {
        for row in list(item(asked, 1)?)? {
            let got = vitals.next().ok_or("a reading")?;
            assert!(
                got.kind == at::<String>(asked, 0)?
                    && (got.t, got.v, got.v2, got.v3)
                        == (at(row, 0)?, at(row, 2)?, at(row, 3)?, at(row, 4)?),
                "{run}: vitals"
            );
            assert!(
                (&got.day, &got.src) == (&at(row, 1)?, &at(row, 5)?),
                "{run}: vitals"
            );
        }
    }
    assert!(vitals.next().is_none(), "{run}: vitals");
    // what the importer of an export adds up as sums is in the one list, and the rest in the other
    let counted = ["steps", "distance_km", "active_cal"];
    let sums: Vec<Value> = rows
        .point_sums
        .iter()
        .filter(|p| counted.contains(&p.key.as_str()))
        .map(|p| {
            Value::Array(vec![
                text(&p.key),
                text(&p.day),
                text(&p.src),
                Value::Float(p.sum),
            ])
        })
        .collect();
    rows_agree(
        &sums,
        list(of(want, "point_sums")?)?,
        &format!("{run}: sums"),
    )?;
    let points: Vec<Value> = rows
        .point_spreads
        .iter()
        .filter(|p| !counted.contains(&p.key.as_str()))
        .map(|p| {
            let n = whole(i64::try_from(p.n).unwrap_or_default());
            let (sum, min, max) = (
                Value::Float(p.sum),
                Value::Float(p.min),
                Value::Float(p.max),
            );
            Value::Array(vec![text(&p.key), text(&p.day), sum, n, min, max])
        })
        .collect();
    rows_agree(
        &points,
        list(of(want, "point_spreads")?)?,
        &format!("{run}: points"),
    )?;
    let stages: Vec<Value> = rows
        .stages
        .iter()
        .map(|s| {
            Value::Array(vec![
                text(&s.src),
                text(&s.start),
                text(&s.end),
                text(&s.stage),
            ])
        })
        .collect();
    rows_agree(
        &stages,
        list(of(want, "stages")?)?,
        &format!("{run}: stages"),
    )?;
    let ecg: Vec<Value> = rows
        .ecg
        .iter()
        .map(|e| Value::Array(vec![text(&e.meta), whole(i64::from(e.wave))]))
        .collect();
    rows_agree(&ecg, list(of(want, "ecg")?)?, &format!("{run}: ecg"))?;
    let doses: Vec<Value> = rows
        .doses
        .iter()
        .map(|d| Value::Array(vec![text(d)]))
        .collect();
    rows_agree(&doses, list(of(want, "doses")?)?, &format!("{run}: doses"))?;
    let cycle: Vec<Value> = rows
        .cycle
        .iter()
        .map(|c| {
            let rest = [&c.src, &c.day, &c.end_day, &c.v, &c.v2];
            let rest = rest.into_iter().map(|x| or_null(x.as_ref(), word));
            let first = [text(&c.app), text(&c.kind)];
            Value::Array(first.into_iter().chain(rest).collect())
        })
        .collect();
    if tracked {
        rows_agree(&cycle, list(of(want, "cycle")?)?, &format!("{run}: cycle"))?;
    }
    for asked in list(of(want, "heart_rate")?)? {
        let got = db.heart_rate(at(asked, 0)?, at(asked, 1)?)?;
        let got: Vec<Value> = got
            .iter()
            .map(|&(t, v)| Value::Array(vec![whole(t), Value::Float(v)]))
            .collect();
        rows_agree(&got, list(item(asked, 2)?)?, &format!("{run}: heart rate"))?;
    }
    Ok(())
}

#[test]
fn the_figures_are_of_the_rows_pythons_are_of() -> Done {
    let table = table()?;
    let uploads = uploads(&table)?;
    let mut runs = 0;
    for (name, run) in &table {
        if name == "old" {
            let mut db = older(run, &scratch("figures")?)?.db;
            take_all(&mut db, item(run, 1)?, &uploads, "old")?;
            figures_agree(&db, item(run, 4)?, true, "old")?;
        }
        if name != "run" {
            continue;
        }
        runs += 1;
        let said = format!("run {runs}");
        let mut db = open(&scratch("figures")?)?.db;
        take_all(&mut db, item(run, 2)?, &uploads, &said)?;
        figures_agree(&db, item(run, 4)?, at(run, 1)?, &said)?;
        // what is every row of a table, by its key
        let rows = of(item(run, 3)?, "glucose")?;
        let got = db.figures(false)?;
        assert!(got.cycle.is_empty());
        assert_eq!(got.glucose.len(), list(rows)?.len(), "{said}");
        for (got, want) in got.glucose.iter().zip(list(rows)?) {
            assert!(
                (&got.app, &got.src, &got.id, got.t)
                    == (&at(want, 0)?, &at(want, 1)?, &at(want, 2)?, at(want, 3)?),
                "{said}: glucose"
            );
            assert!(
                (&got.wall, got.v, &got.kind) == (&at(want, 4)?, at(want, 5)?, &at(want, 6)?),
                "{said}: glucose"
            );
        }
        let mut waves = Vec::new();
        db.waves(|key, wave| {
            waves.push((key.to_owned(), wave.to_vec()));
            Ok::<_, StoreError>(())
        })?;
        waves.sort();
        let mut kept = Vec::new();
        for row in list(of(item(run, 3)?, "ecg")?)? {
            if *item(row, 3)? != Value::Null {
                let wave = String::of(of(item(row, 3)?, "blob")?)?;
                kept.push((at::<String>(row, 0)?, wave.into_bytes()));
            }
        }
        kept.sort();
        assert!(waves == kept, "{said}: waves");
        let marks = list(of(item(run, 3)?, "meta")?)?;
        let mark = |name: &str| -> Option<String> {
            let found = marks
                .iter()
                .find(|row| at::<String>(row, 0).is_ok_and(|k| k == name))?;
            at(found, 1).ok() // weakened: a mark that is no text is none, and fails the comparison
        };
        assert!(
            got.zone == mark("tz") && db.zone()? == mark("tz"),
            "{said}: the zone"
        );
        assert!(
            got.last_payload == mark("last_payload"),
            "{said}: the last upload"
        );
    }
    assert!(runs >= 100);
    Ok(())
}

#[test]
fn a_days_totals_never_add_two_senders() -> Done {
    let mut db = open(&scratch("senders")?)?.db;
    let all = [
        day_of("z.app", Some(9), Some(1.0), Some(11.0)),
        day_of("b.app", Some(9), Some(2.0), Some(12.0)),
        day_of("healthkit_ios", Some(1), Some(4.0), None),
        day_of("health_connect", None, None, None),
    ];
    // (the day's steps, and its distance) after each
    let want = [
        (Some(1.0), Some(11.0)),
        (Some(2.0), Some(12.0)),
        (Some(4.0), Some(12.0)),
        (Some(4.0), Some(12.0)),
    ];
    for (at, (one, want)) in all.into_iter().zip(want).enumerate() {
        db.take(&plain(&totals(vec![one])), &at.to_string(), NOW)?;
        let days = db.figures(false)?.totals;
        assert_eq!(days.len(), 1);
        let day = days.first().ok_or("a day")?;
        assert_eq!((day.steps, day.distance), want, "{at}");
    }
    Ok(())
}

// ---------------------------------------------------------------- the disk

/// In a process that may not write one byte to a file: whatever SQLite put in one would end it or fail
#[test]
fn no_plain_byte_reaches_the_disk() -> Done {
    const TEST: &str = "no_plain_byte_reaches_the_disk";
    if let Some(here) = std::env::var_os(HERE) {
        let folder = Folder::new(PathBuf::from(here));
        let limited = fs::write(folder.data().join("one"), b"x").is_err();
        assert!(limited);
        // more than is sorted in memory where a file may be used, and more than a statement's journal holds there
        let workouts = |many: usize, failing: bool| Taken {
            exercise: (0..many)
                .map(|at| Exercise {
                    uuid: format!("w{at}"),
                    start: i64::try_from(many - at).unwrap_or_default(),
                    end: 9,
                    day: DAY.to_owned(),
                    kind: None,
                    name: None,
                    title: Some("Fictional run ".repeat(150)),
                    duration: None,
                    src: None,
                    hr: None,
                })
                .collect(),
            ecg: vec![Ecg {
                key: "e".to_owned(),
                start: String::new(),
                meta: if failing { "no object" } else { "{}" }.to_owned(),
                wave: None,
            }],
            ..Taken::default()
        };
        let mut db = WatchDb::open(&folder, &first(), &ring()?, NOW)?.db;
        db.take(&plain(&workouts(4000, false)), "1", NOW)?;
        assert!(db.take(&plain(&workouts(5000, true)), "2", NOW).is_err());
        let rows = db.figures(true)?.exercise;
        assert_eq!(rows.len(), 4000);
        assert!(
            rows.windows(2)
                .all(|two| matches!(two, [a, b] if a.start <= b.start))
        );
        assert_eq!(db.catch_up(Begin::LastSave, NOW, &mut read)?.taken, 1);
        // the save alone writes
        assert!(db.save(NOW).is_err());
        return Ok(());
    }
    let folder = scratch("no_plain")?;
    archive(&folder, "2026/01/01/000000000000-a", b"pulse a 60", &key(0))?;
    let output = own_binary(&["sh", "-c", "ulimit -f 0; trap '' XFSZ; exec \"$@\"", "sh"])?
        .args([TEST, "--exact"])
        .env(HERE, folder.data())
        .output()?;
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stdout)
    );
    // nor is anything of it in what a save, a damaged file and its remaking leave
    let mut db = open(&folder)?.db;
    db.catch_up(Begin::LastSave, NOW, &mut read)?;
    db.save(NOW)?;
    fs::write(
        file(&folder),
        image(&file(&folder))?.get(..9000).unwrap_or_default(),
    )?;
    fs::write(folder.data().join("watch.db-wal"), b"Fictional Watch")?;
    let mut db = open(&folder)?.db;
    db.catch_up(Begin::LastSave, NOW, &mut read)?;
    db.save(NOW)?;
    let there = everything(folder.data())?;
    assert!(there.len() >= 4);
    for (path, (bytes, ..)) in there {
        if path.ends_with("one") {
            continue;
        }
        assert!(bytes.starts_with(b"SGE1"));
        assert!(!has(&bytes, b"Fictional") && !has(&bytes, b"SQLite"));
    }
    Ok(())
}

// ---------------------------------------------------------------- cycle records' mark

/// A mark of the saved database's, if it is there
fn mark_of(db: &mut WatchDb, folder: &Folder, key: &str) -> Made<Option<String>> {
    let marks = rows_in(db, folder, "meta")?;
    let found = marks
        .iter()
        .find(|row| at::<String>(row, 0).is_ok_and(|k| k == key));
    found.map(|row| at(row, 1)).transpose()
}

#[test]
fn the_mark_of_cycle_records_is_set_whatever_the_upload_is() -> Done {
    let upload = |kind: &str| match kind {
        "rows" => Upload::Rows(Box::new(pulse("a", 60.0))),
        "passed" => Upload::Passed,
        _ => Upload::NotRead,
    };
    for kind in ["rows", "passed", "not read"] {
        for tracking in [Tracking::Kept, Tracking::Unwanted] {
            let folder = scratch("marked")?;
            let mut db = open(&folder)?.db;
            let said = Said {
                tracking,
                upload: upload(kind),
            };
            db.take(&said, "1", NOW)?;
            assert_eq!(
                mark_of(&mut db, &folder, "cycle_clean")?.as_deref(),
                Some("0"),
                "{kind}"
            );
            // and of an archived one as it is taken
            let folder = scratch("marked_archive")?;
            archive(&folder, "2026/01/01/000000000000-a", b"any", &key(0))?;
            let mut db = open(&folder)?.db;
            db.catch_up(Begin::LastSave, NOW, &mut |_, _| Said {
                tracking,
                upload: upload(kind),
            })?;
            assert_eq!(
                mark_of(&mut db, &folder, "cycle_clean")?.as_deref(),
                Some("0"),
                "{kind}"
            );
        }
        let folder = scratch("unmarked")?;
        let mut db = open(&folder)?.db;
        let said = Said {
            tracking: Tracking::Nothing,
            upload: upload(kind),
        };
        db.take(&said, "1", NOW)?;
        assert_eq!(mark_of(&mut db, &folder, "cycle_clean")?, None, "{kind}");
    }
    Ok(())
}

// ---------------------------------------------------------------- memory and room

#[test]
fn a_save_there_is_no_memory_for_gives_an_error_and_the_store_goes_on() -> Done {
    const TEST: &str = "a_save_there_is_no_memory_for_gives_an_error_and_the_store_goes_on";
    const BLOCK: usize = 1 << 20;
    if let Some(here) = std::env::var_os(HERE) {
        let folder = Folder::new(PathBuf::from(here));
        let mut db = open(&folder)?.db;
        let workouts = (0..24).map(|n| Exercise {
            uuid: n.to_string(),
            start: 0,
            end: 1,
            day: DAY.to_owned(),
            kind: None,
            name: None,
            title: None,
            duration: None,
            src: None,
            hr: Some("9".repeat(BLOCK)),
        });
        let taken = Taken {
            exercise: workouts.collect(),
            ..Taken::default()
        };
        db.take(&plain(&taken), "1", NOW)?;
        // all the memory there is, and then some of what the three copies of a save take given back: less than one, and
        // room for one but not for three
        let mut held: Vec<Vec<u8>> = Vec::with_capacity(2000);
        while held.len() < 2000 {
            let mut block = Vec::new();
            if block.try_reserve_exact(BLOCK).is_err() {
                break;
            }
            held.push(block);
        }
        assert!(held.len() < 2000, "no limit");
        for given_back in [12, 24] {
            held.truncate(held.len().saturating_sub(given_back));
            assert_eq!(db.save(NOW), Err(StoreError::Sql { code: 7 }));
            assert!(!file(&folder).exists());
        }
        drop(held);
        db.save(NOW)?;
        return Ok(());
    }
    let folder = scratch("no_memory")?;
    let output = own_binary(&[
        "sh",
        "-c",
        "ulimit -c 0 && ulimit -d 400000 && exec \"$@\"",
        "sh",
    ])?
    .args([TEST, "--exact"])
    .env(HERE, folder.data())
    .output()?;
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stdout)
    );
    assert_eq!(open(&folder)?.found, Found::Saved);
    Ok(())
}

#[test]
fn an_upload_there_is_no_room_for_is_counted_and_the_rest_are_taken() -> Done {
    let folder = scratch("no_room")?;
    open(&folder)?.db.save(NOW)?;
    let limits = Limits {
        held: image(&file(&folder))?.len() as u64 + 16 * 4096,
        ..Limits::server()
    };
    fs::remove_file(file(&folder))?;
    for (when, body) in [
        ("000000000000-a", "a"),
        ("000000000001-b", "long"),
        ("000000000002-c", "c"),
    ] {
        archive(
            &folder,
            &format!("2026/01/01/{when}"),
            body.as_bytes(),
            &key(0),
        )?;
    }
    let mut reader = |body: &[u8], _: Option<&str>| {
        let mut taken = pulse(&String::from_utf8_lossy(body), 60.0);
        if body == b"long" {
            taken.samples = vec![sample("heart_rate", &"9".repeat(200_000), 60.0)];
        }
        said(Tracking::Unwanted, taken)
    };
    let mut db = WatchDb::open_within(&folder, &first(), &ring()?, NOW, limits)?.db;
    let caught = db.catch_up(Begin::LastSave, NOW, &mut reader)?;
    let want = CaughtUp {
        taken: 2,
        full: 1,
        newest: Some("20260101000000000002".to_owned()),
        ..CaughtUp::default()
    };
    assert_eq!(caught, want);
    let long = "raw/2026/01/01/000000000001-b.json.gz";
    assert_eq!(db.fold(long, NOW, &mut reader)?, Folded::Full);
    db.save(NOW)?;
    assert_eq!(readings(&folder)?, 2);
    Ok(())
}

// ---------------------------------------------------------------- what else is there

#[test]
fn a_plain_database_with_changes_beside_it_is_left_as_it_is() -> Done {
    let folder = scratch("plain_wal")?;
    let there = Connection::open(file(&folder))?;
    there.query_row("PRAGMA journal_mode=WAL", [], |_| Ok(()))?;
    there.execute_batch(
        "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT); INSERT INTO meta VALUES('tz','UTC')",
    )?;
    // as a receiver that was stopped leaves them
    let (main, wal) = (
        fs::read(file(&folder))?,
        fs::read(folder.data().join("watch.db-wal"))?,
    );
    there.close().map_err(|(_, error)| error)?;
    for wal in [Some(wal), None] {
        fs::write(file(&folder), &main)?;
        if let Some(wal) = &wal {
            fs::write(folder.data().join("watch.db-wal"), wal)?;
        } else {
            fs::remove_file(folder.data().join("watch.db-wal"))?;
        }
        let before = everything(folder.data())?;
        let got = WatchDb::open(&folder, &first(), &ring()?, NOW);
        assert_eq!(got.err(), Some(StoreError::Refused(Refusal::PlainReceiver)));
        assert!(everything(folder.data())? == before);
    }
    Ok(())
}

#[test]
fn a_file_that_is_another_than_the_one_opened_is_not_saved_over() -> Done {
    let (folder, _) = kept("two")?;
    let (mut one, mut other) = (open(&folder)?.db, open(&folder)?.db);
    other.take(&plain(&pulse("d", 63.0)), "d", NOW)?;
    other.save(NOW)?;
    assert_eq!(one.save(NOW), Err(StoreError::Busy));
    assert_eq!(readings(&folder)?, 4);
    other.save(NOW)?;
    // two begun with no file
    let folder = scratch("two_new")?;
    let (mut one, mut other) = (open(&folder)?.db, open(&folder)?.db);
    other.save(NOW)?;
    let before = everything(folder.data())?;
    assert_eq!(one.save(NOW), Err(StoreError::Busy));
    assert!(everything(folder.data())? == before);
    Ok(())
}

#[test]
fn a_file_that_is_gone_is_not_made_again() -> Done {
    let folder = scratch("gone")?;
    let slot = Slot("7".to_owned());
    let mut db = WatchDb::open(&folder, &slot, &ring()?, NOW)?.db;
    db.save(NOW)?;
    let at = folder.data().join("profiles/7");
    let mut opened = WatchDb::open(&folder, &slot, &ring()?, NOW)?.db;
    fs::remove_dir_all(&at)?;
    for db in [&mut db, &mut opened] {
        assert_eq!(db.save(NOW), Err(StoreError::Busy));
    }
    assert!(!at.exists());
    Ok(())
}

#[test]
fn a_recording_kept_as_another_type_leaves_its_upload_out() -> Done {
    for (meta, wave) in [("NULL", "NULL"), ("''", "5")] {
        let folder = scratch("odd_row")?;
        open(&folder)?.db.save(NOW)?;
        let mut there = in_sqlite(&image(&file(&folder))?)?;
        there.execute(
            &format!("INSERT INTO ecg VALUES('e', '', {meta}, {wave})"),
            [],
        )?;
        fs::write(file(&folder), seal(&key(0), &there.serialize("main")?)?)?;
        archive(&folder, "2027/01/01/000000000000-a", b"any", &key(0))?;
        let mut db = open(&folder)?.db;
        let caught = db.catch_up(Begin::LastSave, NOW, &mut |_, _| {
            plain(&Taken {
                ecg: vec![Ecg {
                    key: "e".to_owned(),
                    start: String::new(),
                    meta: "{}".to_owned(),
                    wave: None,
                }],
                ..Taken::default()
            })
        })?;
        let want = CaughtUp {
            unread: 1,
            ..CaughtUp::default()
        };
        assert_eq!(caught, want, "{meta}");
    }
    Ok(())
}

#[test]
fn an_upload_that_cant_be_read_just_now_is_counted_apart() -> Done {
    let folder = scratch("later")?;
    let locked = archive(&folder, "2026/01/01/000000000000-a", b"pulse a 60", &key(0))?;
    let also = archive(&folder, "2026/01/02/000000000000-b", b"pulse b 60", &key(0))?;
    archive(&folder, "2026/01/03/000000000000-c", b"pulse c 60", &key(0))?;
    for path in [&locked, &also] {
        fs::set_permissions(path, Permissions::from_mode(0o000))?;
    }
    // which root can read all the same
    let root = File::open(&locked).is_ok();
    let mut db = open(&folder)?.db;
    let caught = db.catch_up(Begin::LastSave, NOW, &mut read);
    for path in [&locked, &also] {
        fs::set_permissions(path, Permissions::from_mode(0o600))?;
    }
    let caught = caught?;
    if root {
        assert_eq!(
            (caught.taken, caught.later, caught.later_since),
            (3, 0, None)
        );
    } else {
        assert_eq!((caught.taken, caught.later, caught.unread), (1, 2, 0));
        assert_eq!(caught.later_since, Moment::of_stamp("20260101000000000000"));
    }
    // one that is gone won't be read another time
    let gone = "raw/2026/01/04/000000000000-d.json.gz";
    assert_eq!(
        db.fold(gone, NOW, &mut read)?,
        Folded::Took(Changed::NotRead)
    );
    Ok(())
}

#[test]
fn one_archived_upload_is_taken_by_its_name() -> Done {
    let folder = scratch("by_name")?;
    let mut db = open(&folder)?.db;
    assert_eq!(db.archived()?.uploads, []);
    assert!(!db.own()?);
    archive(&folder, "2026/01/02/000000000000-b", b"pulse b 61", &key(0))?;
    archive(&folder, "2026/01/01/000000000000-a", b"pulse a 60", &key(0))?;
    archive(&folder, "2026/01/03/000000000000-c", b"nothing", &key(0))?;
    assert!(db.own()?);
    let listed = db.archived()?;
    let names: Vec<&str> = listed.uploads.iter().map(|one| one.name.as_str()).collect();
    assert_eq!(
        names,
        [
            "raw/2026/01/01/000000000000-a.json.gz",
            "raw/2026/01/02/000000000000-b.json.gz",
            "raw/2026/01/03/000000000000-c.json.gz",
        ]
    );
    for one in &listed.uploads {
        assert_eq!(&Archived::named(&one.name), one);
    }
    let a = "raw/2026/01/01/000000000000-a.json.gz";
    assert_eq!(
        db.fold(a, NOW, &mut read)?,
        Folded::Took(Changed::Records(1))
    );
    assert_eq!(db.fold(a, NOW, &mut read)?, Folded::Took(Changed::Nothing));
    let c = "raw/2026/01/03/000000000000-c.json.gz";
    assert_eq!(db.fold(c, NOW, &mut read)?, Folded::Took(Changed::Passed));
    for bad in [
        "watch.db",
        "raw/../watch.db.json.gz",
        "/raw/a.json.gz",
        "raw//a.json.gz",
        "raw/a.txt",
    ] {
        let refused = Err(StoreError::Io(ErrorKind::InvalidInput));
        assert_eq!(db.fold(bad, NOW, &mut read), refused, "{bad}");
    }
    // the newest digests, the oldest of them first
    db.take(&plain(&pulse("y", 1.0)), "second", NOW)?;
    db.take(&plain(&pulse("z", 1.0)), "third", NOW)?;
    assert_eq!(db.digests(2)?, ["second", "third"]);
    assert_eq!(db.digests(9)?.len(), 3);
    assert_eq!(db.digests(9)?.first(), Some(&digest_of(b"pulse a 60")));
    Ok(())
}

fn digest_of(body: &[u8]) -> String {
    let digest = Sha256::digest(body);
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

#[test]
fn temporary_files_of_before_the_start_are_cleared() -> Done {
    let (folder, _) = kept("temporaries")?;
    let ours = [
        "watch.db.0123456789ab.tmp",
        "watch.db.unreadable-20261231235958999990-wal.0123456789ab.tmp",
    ];
    let others = [
        "watch.db.tmp",
        "watch.db.0123456789a.tmp",
        "watch.db.0123456789ag.tmp",
        "watch.db.unreadable-20261231235958999990",
        "other.0123456789ab.tmp",
        "watch.db.0123456789ab.txt",
    ];
    for name in ours.iter().chain(&others) {
        fs::write(folder.data().join(name), b"SGS1")?;
    }
    let written = fs::metadata(folder.data().join("watch.db.0123456789ab.tmp"))?.mtime();
    let cleared =
        |started: i64| WatchDb::clear_temporaries(&folder, &first(), Moment(started * 1_000_000));
    // none that is as new as the program
    assert_eq!(cleared(written - 10)?, 0);
    assert_eq!(cleared(written + 10)?, 2);
    let mut want: Vec<&str> = others.to_vec();
    want.extend(["raw", "watch.db"]);
    want.sort_unstable();
    assert_eq!(names(folder.data())?, want);
    let none = Slot("9".to_owned());
    assert_eq!(WatchDb::clear_temporaries(&folder, &none, NOW)?, 0);
    Ok(())
}

// ---------------------------------------------------------------- made again, and the deletion

#[test]
fn one_begun_anew_leaves_the_file_until_it_is_saved_and_carries_the_deletion_over() -> Done {
    let (folder, _) = kept("anew")?;
    let mut db = open(&folder)?.db;
    db.delete_cycle("rules", Some("token-1"), NOW, NOW)?;
    let done = db.marks()?.deleted;
    let before = everything(folder.data())?;
    let Opened {
        mut db,
        found,
        owed,
    } = WatchDb::begin_anew(&folder, &first(), &ring()?, NOW)?;
    assert_eq!((found, owed), (Found::Saved, Vec::new()));
    assert!(everything(folder.data())? == before);
    assert_eq!(
        db.marks()?,
        Marks {
            deleted: done,
            ..Marks::default()
        }
    );
    assert_eq!(db.digests(9)?.len(), 0);
    // all of the archive is taken, however old
    assert_eq!(db.catch_up(Begin::LastSave, NOW, &mut read)?.taken, 3);
    db.save(NOW)?;
    assert_eq!(readings(&folder)?, 3);
    Ok(())
}

#[test]
fn a_deletion_of_cycle_records_can_stop_between_any_two_steps() -> Done {
    const BEFORE: &[u8] = b"flow a 60";
    const AFTER: &[u8] = b"pulse a 60";
    // `flow` holds a cycle record and a reading; rewritten without the record it is `pulse`
    let reader = |body: &[u8], zone: Option<&str>| {
        if body != BEFORE {
            return read(body, zone);
        }
        let mut taken = pulse("a", 60.0);
        taken.cycle = vec![flow("hc", "a", true)];
        said(Tracking::Kept, taken)
    };
    let when = "2026/12/31/235959000000-a";
    let later = Moment(NOW.0 + 5_000_000);
    for steps in 1..=3 {
        let folder = scratch("steps")?;
        archive(&folder, when, BEFORE, &key(0))?;
        let mut db = open(&folder)?.db;
        db.catch_up(Begin::LastSave, NOW, &mut { reader })?;
        db.save(NOW)?;
        assert_eq!(db.cycle()?.len(), 1);
        fs::write(folder.data().join("watch.db.unreadable-1"), b"SGE1")?;
        db.expect_rewritten(&[(digest_of(BEFORE), digest_of(AFTER))], later, NOW)?;
        if steps >= 2 {
            archive(&folder, when, AFTER, &key(0))?;
        }
        if steps >= 3 {
            assert!(db.delete_cycle("rules", Some("token"), later, NOW)?);
        }
        // a stop here
        drop(db);
        let mut db = open(&folder)?.db;
        let caught = db.catch_up(Begin::LastSave, NOW, &mut { reader })?;
        assert_eq!(caught, CaughtUp::default(), "after step {steps}");
        assert_eq!(readings(&folder)?, 1, "after step {steps}");
        assert_eq!(
            db.cycle()?.len(),
            usize::from(steps < 3),
            "after step {steps}"
        );
        let done = (steps == 3).then(|| Deleted {
            token: "token".to_owned(),
            at: Some("2027-01-01T00:00:03+00:00".to_owned()),
        });
        let marks = db.marks()?;
        assert_eq!(marks.clean, steps == 3, "after step {steps}");
        assert_eq!(marks.deleted, done, "after step {steps}");
        assert_eq!(
            folder.data().join("watch.db.unreadable-1").exists(),
            steps < 3
        );
    }
    Ok(())
}

#[test]
fn a_deletion_leaves_nothing_of_the_records_and_is_forgotten_when_asked() -> Done {
    let folder = scratch("forgotten")?;
    let mut db = open(&folder)?.db;
    let mut taken = pulse("a", 60.0);
    taken.cycle = vec![flow("hc", "Madeup-record", true)];
    let taken = said(Tracking::Kept, taken);
    db.take(&taken, "1", NOW)?;
    db.save(NOW)?;
    // by a database read from its file, and by one begun empty
    let mut read_back = open(&folder)?.db;
    assert!(read_back.delete_cycle("rules", None, NOW, NOW)?);
    assert!(!has(&image(&file(&folder))?, b"Madeup-record"));
    let want = Marks {
        clean: true,
        left_out: Some("rules".to_owned()),
        deleted: None,
    };
    assert_eq!(open(&folder)?.db.marks()?, want);
    // an upload it has that holds them says the archive needs it again
    assert_eq!(read_back.take(&taken, "1", NOW)?, Changed::Nothing);
    assert!(!read_back.marks()?.clean);
    assert!(read_back.delete_cycle("rules", Some("token"), NOW, NOW)?);
    assert!(read_back.marks()?.deleted.is_some());
    read_back.forget_done(NOW)?;
    assert_eq!(open(&folder)?.db.marks()?, want);
    // what an earlier program deleted and left in the file's free pages goes with a deletion
    let mut there = in_sqlite(&image(&file(&folder))?)?;
    there.execute_batch(
        "PRAGMA secure_delete=OFF; CREATE TABLE old(v TEXT);
         INSERT INTO old VALUES(replace(hex(zeroblob(5000)), '00', 'Madeup-leftover')); DROP TABLE old;",
    )?;
    fs::write(file(&folder), seal(&key(0), &there.serialize("main")?)?)?;
    assert!(has(&image(&file(&folder))?, b"Madeup-leftover"));
    let mut read_back = open(&folder)?.db;
    read_back.delete_cycle("rules", None, NOW, NOW)?;
    assert!(!has(&image(&file(&folder))?, b"Madeup-leftover"));
    // one set aside that can't be removed leaves the deletion to be done again
    fs::create_dir(folder.data().join("watch.db.unreadable-1"))?;
    assert!(!read_back.delete_cycle("rules", Some("later"), NOW, NOW)?);
    assert_eq!(read_back.marks()?.deleted, None);
    // a slot with nothing of its own gets no file, unless a deletion was asked for
    let folder = scratch("nothing_of_its_own")?;
    let mut db = open(&folder)?.db;
    db.delete_cycle("rules", None, NOW, NOW)?;
    db.expect_rewritten(&[], NOW, NOW)?;
    assert!(names(folder.data())?.is_empty());
    db.delete_cycle("rules", Some("token"), NOW, NOW)?;
    assert_eq!(names(folder.data())?, ["watch.db"]);
    Ok(())
}

#[test]
fn a_night_replaces_all_that_was_kept_of_it_and_a_reading_is_deleted_from_every_source() -> Done {
    let folder = scratch("replaced")?;
    let stage = |start: &str| Stage {
        src: "Fictional Watch".to_owned(),
        start: start.to_owned(),
        end: "end".to_owned(),
        stage: "Deep".to_owned(),
    };
    let night = |night: Option<&str>, starts: &[&str]| Night {
        night: night.map(str::to_owned),
        stages: starts.iter().map(|start| stage(start)).collect(),
    };
    let nights = |nights: Vec<Night>| {
        plain(&Taken {
            nights,
            ..Taken::default()
        })
    };
    let mut db = open(&folder)?.db;
    let first = vec![
        night(Some("two"), &["3"]),
        night(Some("one"), &["1", "2", "9"]),
    ];
    db.take(&nights(first), "1", NOW)?;
    db.save(NOW)?;
    let mut db = open(&folder)?.db;
    // a stage that moves to another night stays when the first is replaced, also where its row takes a number that
    // one of the first's had; a night twice in one upload keeps the later
    db.take(
        &nights(vec![
            night(Some("two"), &["9"]),
            night(Some("two"), &["2", "4"]),
            night(Some("one"), &["5"]),
            night(None, &["6"]),
            night(Some("three"), &["7"]),
            night(Some("three"), &["8"]),
        ]),
        "2",
        NOW,
    )?;
    let mut left = Vec::new();
    for row in rows_in(&mut db, &folder, "hae_sleep")? {
        let of: Option<String> = at(&row, 4)?;
        left.push(format!(
            "{} {}",
            at::<String>(&row, 1)?,
            of.unwrap_or_default()
        ));
    }
    left.sort();
    assert_eq!(left, ["2 two", "4 two", "5 one", "6 ", "8 three"]);
    // one id from several sources, and one of Health Auto Export's, which stays
    let readings = ["a", "b", "c"].iter().map(|src| Glucose {
        src: (*src).to_owned(),
        ..glucose("hc", "x", true)
    });
    let mut all: Vec<Glucose> = readings.collect();
    all.push(glucose("hae", "x", true));
    all.push(glucose("hc", "y", true));
    db.take(
        &plain(&Taken {
            glucose: all,
            ..Taken::default()
        }),
        "3",
        NOW,
    )?;
    let gone = Taken {
        deletions: vec![deleted("blood_glucose", "x"), deleted("blood_glucose", "x")],
        ..Taken::default()
    };
    db.take(&plain(&gone), "4", NOW)?;
    assert_eq!(rows_in(&mut db, &folder, "glucose")?.len(), 2);
    Ok(())
}

#[test]
fn a_mark_there_is_no_room_for_stops_the_upload_from_being_passed_over() -> Done {
    let folder = scratch("no_room_for_a_mark")?;
    open(&folder)?.db.save(NOW)?;
    // marks until the next one would take a page more
    let mut there = in_sqlite(&image(&file(&folder))?)?;
    let mut full = there.serialize("main")?.to_vec();
    for n in 0..2000 {
        there.execute("INSERT INTO meta VALUES(?1, '')", [format!("x{n:04}")])?;
        let now = there.serialize("main")?.to_vec();
        if now.len() > full.len() {
            break;
        }
        full = now;
    }
    fs::write(file(&folder), seal(&key(0), &full)?)?;
    archive(&folder, "2026/01/01/000000000000-a", b"any", &key(0))?;
    let limits = Limits {
        held: full.len() as u64,
        ..Limits::server()
    };
    let mut db = WatchDb::open_within(&folder, &first(), &ring()?, NOW, limits)?.db;
    let got = db.fold("raw/2026/01/01/000000000000-a.json.gz", NOW, &mut |_, _| {
        Said {
            tracking: Tracking::Unwanted,
            upload: Upload::Passed,
        }
    });
    assert_eq!(got, Err(StoreError::Full));
    Ok(())
}

// ---------------------------------------------------------------- a deletion that fails or meets other uploads

/// `flow <id>` holds a cycle record and a reading; rewritten without the record it is `pulse <id> 60`
fn flows(body: &[u8], zone: Option<&str>) -> Said {
    let Some(id) = body.strip_prefix(b"flow ") else {
        return read(body, zone);
    };
    let id = String::from_utf8_lossy(id);
    let mut taken = pulse(&id, 60.0);
    taken.cycle = vec![flow("hc", &id, true)];
    said(Tracking::Kept, taken)
}

/// The three steps over every archived upload of `uploads`, as far as `steps` of them
fn deletion(db: &mut WatchDb, folder: &Folder, uploads: &[&str], steps: u8) -> Done {
    let mut pairs = Vec::new();
    let mut rewritten = Vec::new();
    for (when, id) in uploads.iter().enumerate() {
        let path = folder
            .data()
            .join(format!("raw/2026/12/31/23595900000{when}-{id}.json.gz"));
        let mut body = String::new();
        GzDecoder::new(opened_bytes(&fs::read(path)?)?.as_slice()).read_to_string(&mut body)?;
        if body.starts_with("flow ") {
            let after = format!("pulse {id} 60");
            pairs.push((digest_of(body.as_bytes()), digest_of(after.as_bytes())));
            rewritten.push((format!("2026/12/31/23595900000{when}-{id}"), after));
        }
    }
    db.expect_rewritten(&pairs, NOW, NOW)?;
    if steps >= 2 {
        for (when, body) in rewritten {
            archive(folder, &when, body.as_bytes(), &key(0))?;
        }
    }
    if steps >= 3 {
        assert!(db.delete_cycle("rules", Some("token"), NOW, NOW)?);
    }
    Ok(())
}

fn opened_bytes(sealed: &[u8]) -> Made<Vec<u8>> {
    Ok(unseal(&*ring()?, sealed)?)
}

#[test]
fn an_upload_not_yet_taken_is_taken_once_after_a_deletion() -> Done {
    // one taken, one waiting, and one whose file can't be read as the others are taken
    let uploads = ["taken", "waiting", "locked"];
    for steps in 1..=3 {
        let folder = scratch("waiting")?;
        let mut db = open(&folder)?.db;
        let mut paths = Vec::new();
        for (when, id) in uploads.iter().enumerate() {
            let when = format!("2026/12/31/23595900000{when}-{id}");
            paths.push(archive(
                &folder,
                &when,
                format!("flow {id}").as_bytes(),
                &key(0),
            )?);
        }
        let name = "raw/2026/12/31/235959000000-taken.json.gz";
        db.fold(name, NOW, &mut flows)?;
        let locked = paths.last().ok_or("no upload")?;
        fs::set_permissions(locked, Permissions::from_mode(0o000))?;
        let locked_name = "raw/2026/12/31/235959000002-locked.json.gz";
        // which root can read all the same
        if File::open(locked).is_err() {
            assert_eq!(db.fold(locked_name, NOW, &mut flows)?, Folded::Later);
        }
        fs::set_permissions(locked, Permissions::from_mode(0o600))?;
        db.save(NOW)?;
        deletion(&mut db, &folder, &uploads, steps)?;
        // a stop here
        drop(db);
        let mut db = open(&folder)?.db;
        db.catch_up(Begin::WholeArchive, NOW, &mut flows)?;
        assert_eq!(readings(&folder)?, 1, "not saved yet, after step {steps}");
        db.save(NOW)?;
        assert_eq!(readings(&folder)?, 3, "after step {steps}");
        // and the whole again
        deletion(&mut db, &folder, &uploads, 3)?;
        let caught = db.catch_up(Begin::WholeArchive, NOW, &mut flows)?;
        assert_eq!(caught, CaughtUp::default(), "after step {steps}");
        assert_eq!(
            (readings(&folder)?, db.cycle()?.len()),
            (3, 0),
            "after step {steps}"
        );
    }
    Ok(())
}

#[test]
fn a_deletion_whose_save_is_refused_is_still_asked_for() -> Done {
    let folder = scratch("refused")?;
    let mut db = open(&folder)?.db;
    let mut taken = pulse("a", 60.0);
    taken.cycle = vec![flow("hc", "a", true)];
    db.take(&said(Tracking::Kept, taken), "1", NOW)?;
    db.save(NOW)?;
    assert!(db.delete_cycle("rules", Some("old"), NOW, NOW)?);
    let earlier = db.marks()?;
    let (mut one, mut other) = (open(&folder)?.db, open(&folder)?.db);
    other.save(NOW)?;
    let refused = one.delete_cycle("new rules", Some("new"), NOW, NOW);
    assert_eq!(refused, Err(StoreError::Busy));
    assert_eq!(one.marks()?, earlier);
    assert_eq!(one.forget_done(NOW), Err(StoreError::Busy));
    assert_eq!(one.marks()?, earlier);
    // opened again, it is done
    let mut again = open(&folder)?.db;
    assert_eq!(again.marks()?, earlier);
    assert!(again.delete_cycle("new rules", Some("new"), NOW, NOW)?);
    assert_eq!(
        open(&folder)?.db.marks()?.deleted.map(|done| done.token),
        Some("new".to_owned())
    );
    // one that had none of the marks has none after
    let folder = scratch("refused_first")?;
    let (mut one, mut other) = (open(&folder)?.db, open(&folder)?.db);
    other.save(NOW)?;
    let refused = one.delete_cycle("rules", Some("new"), NOW, NOW);
    assert_eq!(refused, Err(StoreError::Busy));
    assert_eq!(one.marks()?, Marks::default());
    Ok(())
}

/// All the memory there is, in blocks of 1 MiB
fn all_the_memory() -> Vec<Vec<u8>> {
    let mut held: Vec<Vec<u8>> = Vec::with_capacity(2000);
    while held.len() < 2000 {
        let mut block = Vec::new();
        if block.try_reserve_exact(1 << 20).is_err() {
            break;
        }
        held.push(block);
    }
    assert!(held.len() < 2000, "no limit");
    held
}

/// Runs `test` in a process of its own that may have 400 MB of data, with `folder` as its [`HERE`]
fn with_little_memory(test: &str, folder: &Folder) -> Done {
    let output = own_binary(&[
        "sh",
        "-c",
        "ulimit -c 0 && ulimit -d 400000 && exec \"$@\"",
        "sh",
    ])?
    .args([test, "--exact"])
    .env(HERE, folder.data())
    .output()?;
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stdout)
    );
    Ok(())
}

#[test]
fn a_deletion_there_is_no_memory_for_is_still_asked_for() -> Done {
    const TEST: &str = "a_deletion_there_is_no_memory_for_is_still_asked_for";
    let Some(here) = std::env::var_os(HERE) else {
        return with_little_memory(TEST, &scratch("no_memory_deletion")?);
    };
    let folder = Folder::new(PathBuf::from(here));
    let mut db = open(&folder)?.db;
    let mut taken = Taken {
        exercise: (0..24).map(|n| long_workout(n, 1 << 20)).collect(),
        ..Taken::default()
    };
    taken.cycle = vec![flow("hc", "a", true)];
    db.take(&said(Tracking::Kept, taken), "1", NOW)?;
    db.save(NOW)?;
    let earlier = db.marks()?;
    // too little to vacuum in, and then enough for that but not for the save
    for given_back in [12, 48] {
        let mut held = all_the_memory();
        held.truncate(held.len().saturating_sub(given_back));
        let got = db.delete_cycle("rules", Some("token"), NOW, NOW);
        drop(held);
        assert!(got.is_err(), "{given_back}");
        assert_eq!(db.marks()?, earlier, "{given_back}");
    }
    assert!(db.delete_cycle("rules", Some("token"), NOW, NOW)?);
    let done = db.marks()?;
    let mut held = all_the_memory();
    held.truncate(held.len().saturating_sub(12));
    let got = db.forget_done(NOW);
    drop(held);
    assert_eq!(got, Err(StoreError::Sql { code: 7 }));
    assert_eq!(db.marks()?, done);
    db.forget_done(NOW)?;
    assert_eq!(db.marks()?.deleted, None);
    Ok(())
}

fn long_workout(n: u32, long: usize) -> Exercise {
    Exercise {
        uuid: n.to_string(),
        start: 0,
        end: 1,
        day: DAY.to_owned(),
        kind: None,
        name: None,
        title: None,
        duration: None,
        src: None,
        hr: Some("9".repeat(long)),
    }
}

#[test]
fn an_upload_there_is_no_memory_for_is_left_for_later() -> Done {
    const TEST: &str = "an_upload_there_is_no_memory_for_is_left_for_later";
    let Some(here) = std::env::var_os(HERE) else {
        let folder = scratch("no_memory_upload")?;
        let mut packed = GzEncoder::new(Vec::new(), Compression::none());
        packed.write_all(b"pulse a 60")?;
        packed.write_all(&vec![b' '; 20 << 20])?;
        let day = folder.data().join("raw/2026/01/01");
        fs::create_dir_all(&day)?;
        fs::write(
            day.join("000000000000-a.json.gz"),
            seal(&key(0), &packed.finish()?)?,
        )?;
        return with_little_memory(TEST, &folder);
    };
    let folder = Folder::new(PathBuf::from(here));
    let mut db = open(&folder)?.db;
    let mut reader = |_: &[u8], _: Option<&str>| plain(&pulse("a", 60.0));
    // not for the file, then not for what its seal holds, then not for that unpacked
    for given_back in [10, 30, 50] {
        let mut held = all_the_memory();
        held.truncate(held.len().saturating_sub(given_back));
        let got = db.catch_up(Begin::LastSave, NOW, &mut reader);
        drop(held);
        let got = got?;
        assert_eq!(
            (got.later, got.unread, got.taken),
            (1, 0, 0),
            "{given_back}"
        );
    }
    assert_eq!(db.catch_up(Begin::LastSave, NOW, &mut reader)?.taken, 1);
    Ok(())
}

#[test]
fn the_whole_archive_brings_back_what_a_refused_store_had() -> Done {
    let folder = scratch("refused_uploads")?;
    open(&folder)?.db.save(NOW)?;
    let (mut one, mut other) = (open(&folder)?.db, open(&folder)?.db);
    // an upload an hour old, taken by one store, and the other saves first
    archive(&folder, "2026/12/31/225959000000-a", b"pulse a 60", &key(0))?;
    assert_eq!(one.catch_up(Begin::WholeArchive, NOW, &mut read)?.taken, 1);
    other.save(NOW)?;
    assert_eq!(one.save(NOW), Err(StoreError::Busy));
    let mut again = open(&folder)?.db;
    assert_eq!(again.catch_up(Begin::LastSave, NOW, &mut read)?.taken, 0);
    assert_eq!(
        again.catch_up(Begin::WholeArchive, NOW, &mut read)?.taken,
        1
    );
    again.save(NOW)?;
    assert_eq!(readings(&folder)?, 1);
    // also of one written before saves were marked
    let mut there = Connection::open_in_memory()?;
    there.execute_batch("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")?;
    fs::write(file(&folder), seal(&key(0), &there.serialize("main")?)?)?;
    let mut old = open(&folder)?.db;
    assert_eq!(old.catch_up(Begin::WholeArchive, NOW, &mut read)?.taken, 1);
    Ok(())
}

#[test]
fn a_slot_whose_folder_is_removed_is_not_made_again() -> Done {
    let folder = scratch("removed_slot")?;
    let slot = Slot("7".to_owned());
    let at = folder.data().join("profiles/7");
    // there as it was opened
    fs::create_dir_all(&at)?;
    let mut db = WatchDb::open(&folder, &slot, &ring()?, NOW)?.db;
    fs::remove_dir_all(&at)?;
    assert_eq!(db.save(NOW), Err(StoreError::Busy));
    assert!(!at.exists());
    // and one that came since
    let mut db = WatchDb::open(&folder, &slot, &ring()?, NOW)?.db;
    fs::create_dir_all(&at)?;
    assert_eq!(db.archived()?.uploads, []);
    fs::remove_dir_all(&at)?;
    assert_eq!(db.save(NOW), Err(StoreError::Busy));
    assert!(!at.exists());
    Ok(())
}

#[test]
fn a_full_database_takes_the_cycle_records_out_to_begin_a_deletion() -> Done {
    let folder = scratch("full_deletion")?;
    let mut db = open(&folder)?.db;
    let digest = |n: u32| digest_of(format!("before {n}").as_bytes());
    for n in 0..100 {
        db.take(&plain(&Taken::default()), &digest(n), NOW)?;
    }
    let records = (0..40).map(|n| Cycle {
        v2: Some("9".repeat(2000)),
        ..flow("hc", &n.to_string(), true)
    });
    let taken = Taken {
        cycle: records.collect(),
        ..Taken::default()
    };
    db.take(&said(Tracking::Kept, taken), "records", NOW)?;
    db.save(NOW)?;
    let limits = Limits {
        held: image(&file(&folder))?.len() as u64,
        ..Limits::server()
    };
    let mut db = WatchDb::open_within(&folder, &first(), &ring()?, NOW, limits)?.db;
    let pairs: Vec<(String, String)> = (0..100)
        .map(|n| (digest(n), digest_of(format!("after {n}").as_bytes())))
        .collect();
    db.expect_rewritten(&pairs, NOW, NOW)?;
    let mut db = open(&folder)?.db;
    assert_eq!(db.digests(1000)?.len(), 201);
    // the records are out, and the deletion is not said to be done
    assert_eq!(db.cycle()?.len(), 0);
    assert!(!db.marks()?.clean);
    assert!(db.delete_cycle("rules", None, NOW, NOW)?);
    Ok(())
}
