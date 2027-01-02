//! The phone receiver's database: what is opened, set aside and saved, and what a stop leaves

mod again;

use std::collections::BTreeMap;
use std::error::Error;
use std::fs::{self, File};
use std::io::{ErrorKind, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use flate2::Compression;
use flate2::write::GzEncoder;
use rusqlite::Connection;
use sha2::{Digest, Sha256};
use store::error::StoreError;
use store::files::{self, Folder};
use store::watchdb::tables::Slot;
use store::watchdb::{Found, Limits, Moment, Opened, WatchDb};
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
    fs::remove_file(file(&folder))?;
    fs::create_dir(file(&folder))?;
    assert!(db.save(NOW).is_err());
    assert_eq!(names(folder.data())?, ["raw", "watch.db"]);
    fs::remove_dir(file(&folder))?;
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
