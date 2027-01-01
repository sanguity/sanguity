//! What only a step inside a backup or a check shows: that each writes in the folder it made and nowhere else

use std::error::Error;
use std::fs;
use std::io::ErrorKind;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Duration;

use flate2::read::MultiGzDecoder;
use rusqlite::Connection;
use vault::key::Keyring;

use super::check::{Problem, Trouble, Uncounted, Why, check, receivers};
use super::create::{Receiver, What, create};
use super::read::{Limits, Tally, verify};
use super::{BackupError, Now, Shortfall};
use crate::error::StoreError;
use crate::files::{Folder, HOOK, Held, Hook, Work};
use crate::gate::enter;
use crate::open::{Options, Store, Theirs};
use crate::schema::Version;

#[path = "../receivers/mod.rs"]
mod receivers;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const AT: i64 = 1_794_744_000;
const NOW: Now = Now { at: AT, offset: 0 };
const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
/// More than any statement of these tests takes
const MINUTE: Duration = Duration::from_secs(60);

fn recorded(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data/recorded")
        .join(path)
}

fn keys() -> Made<Keyring> {
    Ok(Keyring::parse(&fs::read(recorded("key"))?)?)
}

/// A new folder with the recorded folder `full` in it
fn unpacked(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-backup")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    let file = fs::File::open(recorded("full/folder.tar.gz"))?;
    tar::Archive::new(MultiGzDecoder::new(file)).unpack(&folder)?;
    Ok(fs::canonicalize(folder)?)
}

fn open(data: &Path) -> Made<Store> {
    let passed = enter(data, Some(&keys()?)).map_err(crate::error::StoreError::from)?;
    Ok(Store::open(
        passed,
        keys()?,
        Options::server(AT, Version::FIRST),
    )?)
}

/// Every name in `folder`, sorted
fn listing(folder: &Path) -> Made<Vec<String>> {
    let mut found: Vec<String> = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    found.sort();
    Ok(found)
}

fn named(folder: &Path, prefix: &str) -> Made<String> {
    let found = listing(folder)?;
    let found = found.into_iter().find(|name| name.starts_with(prefix));
    Ok(found.ok_or("no work folder")?)
}

/// `run` with `then` done at the first `step` it comes to. Says what `then` found
fn at<T>(
    step: &'static str,
    then: impl FnOnce() -> Done + 'static,
    run: impl FnOnce() -> T,
) -> (T, bool) {
    let done = std::rc::Rc::new(std::cell::Cell::new(false));
    let told = std::rc::Rc::clone(&done);
    let mut then = Some(then);
    let hook: Hook = Box::new(move |reached| {
        if reached == step
            && let Some(then) = then.take()
        {
            told.set(then().is_ok());
        }
    });
    HOOK.set(Some(hook));
    let got = run();
    HOOK.set(None);
    (got, done.get())
}

#[test]
fn a_check_writes_only_in_the_folder_it_made() -> Done {
    let root = unpacked("check_folder")?;
    let backups = root.join("backups");
    fs::create_dir(&backups)?;
    fs::copy(recorded(&format!("full/backup/{NAME}")), backups.join(NAME))?;
    let other = root.join("other");
    fs::create_dir(&other)?;
    let ring = keys()?;
    let checked = verify(&backups.join(NAME), &ring, &Limits::server())?;
    let (from, to, moved) = (backups.clone(), other.clone(), root.join("moved"));
    let elsewhere = move || -> Done {
        let work = named(&from, ".sanguity-check-")?;
        fs::rename(from.join(&work), &moved)?;
        symlink(&to, from.join(&work))?;
        Ok(())
    };
    let folder = Folder::new(root.join("data"));
    let (report, swapped) = at("unpacking", elsewhere, || check(&checked, &folder));
    assert!(swapped);
    assert!(!report.ok);
    assert_eq!(listing(&other)?, Vec::<String>::new());
    assert_eq!(listing(&root.join("moved"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_check_unpacks_beside_the_name_it_was_given() -> Done {
    let root = unpacked("check_beside")?;
    let (backups, kept) = (root.join("backups"), root.join("kept"));
    fs::create_dir(&backups)?;
    fs::create_dir(&kept)?;
    fs::copy(recorded(&format!("full/backup/{NAME}")), kept.join(NAME))?;
    symlink(kept.join(NAME), backups.join(NAME))?;
    let ring = keys()?;
    let checked = verify(&backups.join(NAME), &ring, &Limits::server())?;
    let (beside, there) = (backups.clone(), kept.clone());
    let look = move || -> Done {
        named(&beside, ".sanguity-check-")?;
        match listing(&there)?.len() {
            1 => Ok(()),
            _ => Err("unpacked beside what the link leads to".into()),
        }
    };
    let folder = Folder::new(root.join("data"));
    let (report, seen) = at("unpacking", look, || check(&checked, &folder));
    assert!(seen);
    assert!(report.ok, "{:?}", report.problems);
    Ok(())
}

#[test]
fn a_copy_that_isnt_in_the_file_made_for_it_makes_no_backup() -> Done {
    let root = unpacked("copy_file")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let from = to.clone();
    let another = move || -> Done {
        let work = from.join(named(&from, ".sanguity-snapshot-")?);
        let copy = work.join(named(&work, "")?);
        // the file made for the copy keeps its name elsewhere, and SQLite writes another
        fs::rename(&copy, work.join("first"))?;
        fs::write(&copy, b"")?;
        Ok(())
    };
    let (made, swapped) = at("copying", another, || {
        let (what, limits) = (What::default(), Limits::server());
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    assert!(swapped);
    assert!(made.is_err());
    assert_eq!(listing(&to)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_receivers_database_too_large_to_check_is_said_so() -> Done {
    let root = unpacked("too_large")?;
    fs::write(root.join("watch.db"), [0; 11])?;
    let held = Held::open(&root)?;
    let said = receivers(
        &held,
        "watch.db",
        "1",
        &keys()?,
        10,
        &mut Theirs::new(MINUTE, MINUTE),
    );
    assert_eq!(said, Err(Trouble::Uncounted(Why::TooLarge)));
    Ok(())
}

/// The app's own writer and another connection save, again and again and waiting for nothing, while a backup is made
#[test]
fn writers_with_no_wait_are_never_refused_during_a_backup() -> Done {
    let root = unpacked("writers")?;
    let data = root.join("data");
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let mut options = Options::server(AT, Version::FIRST);
    options.wait = Duration::ZERO;
    let store = Store::open(passed, keys()?, options)?;
    let path = data.join("sanguity.db");
    // about 40 MB more, so that the copy takes a while
    Connection::open(&path)?.execute_batch(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 40) \
         INSERT INTO meta(k, v) SELECT 'made_up' || i, hex(randomblob(512 << 10)) FROM n",
    )?;
    let stop = AtomicBool::new(false);
    let saved = Arc::new(AtomicU64::new(0));
    let marks = std::rc::Rc::new(std::cell::Cell::new((0, 0)));
    let (seen, count) = (std::rc::Rc::clone(&marks), Arc::clone(&saved));
    HOOK.set(Some(Box::new(move |step| {
        let now = count.load(Ordering::SeqCst);
        match step {
            "copying" => seen.set((now, seen.get().1)),
            "copied" => seen.set((seen.get().0, now)),
            _ => {}
        }
    })));
    let made = std::thread::scope(|scope| -> Done {
        let writer = scope.spawn(|| -> Result<(), StoreError> {
            let other = Connection::open(&path)?;
            other.busy_timeout(Duration::ZERO)?;
            // a save that waits for the disk may outlast the copy
            other.pragma_update(None, "synchronous", "OFF")?;
            // one thread, so that neither is in the other's way
            while !stop.load(Ordering::SeqCst) {
                other.execute_batch(
                    "BEGIN IMMEDIATE; UPDATE meta SET v = 'x' WHERE k = 'made_up1'; COMMIT",
                )?;
                store.write(
                    |_| Ok::<_, StoreError>(()),
                    |write| write.meta_set("made_up2", Some("x")),
                )?;
                saved.fetch_add(1, Ordering::SeqCst);
            }
            Ok(())
        });
        while saved.load(Ordering::SeqCst) == 0 && !writer.is_finished() {
            std::thread::yield_now();
        }
        let (what, limits) = (What::default(), Limits::server());
        let to = root.join("backups");
        let made = create(&store, &to, &what, NOW, &limits, &mut |_, _| {});
        stop.store(true, Ordering::SeqCst);
        // none of them was told the database was busy
        writer.join().map_err(|_| "the writer died")??;
        let _done = made?;
        Ok(())
    });
    HOOK.set(None);
    made?;
    let (before, after) = marks.get();
    assert!(
        after > before,
        "none saved during the copy: {before}, {after}"
    );
    Ok(())
}

/// The file of the copy is another while the copy is asked what it holds, and itself again after
#[test]
fn a_copy_swapped_while_it_is_asked_makes_no_backup() -> Done {
    let root = unpacked("copy_swapped")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let paths = |to: &Path| -> Made<(PathBuf, PathBuf)> {
        let work = to.join(named(to, ".sanguity-snapshot-")?);
        Ok((work.join(named(&work, "copy-")?), work.join("kept")))
    };
    let from = to.clone();
    let swap = move || -> Done {
        let (copy, kept) = paths(&from)?;
        fs::rename(&copy, &kept)?;
        fs::copy(&kept, &copy)?;
        Ok(())
    };
    let from = to.clone();
    let back = move || -> Done {
        let work = from.join(named(&from, ".sanguity-snapshot-")?);
        let copy = work.join(named(&work, "copy-")?);
        fs::rename(work.join("kept"), copy)?;
        Ok(())
    };
    let mut swap = Some(swap);
    let mut back = Some(back);
    let swapped = std::rc::Rc::new(std::cell::Cell::new(0));
    let done = std::rc::Rc::clone(&swapped);
    HOOK.set(Some(Box::new(move |step| {
        let ran = match step {
            "copied" => swap.take().map(|swap| swap()),
            "asked" => back.take().map(|back| back()),
            _ => None,
        };
        if matches!(ran, Some(Ok(()))) {
            done.set(done.get() + 1);
        }
    })));
    let (what, limits) = (What::default(), Limits::server());
    let made = create(&store, &to, &what, NOW, &limits, &mut |_, _| {});
    HOOK.set(None);
    assert!(swapped.get() > 0);
    assert!(made.is_err());
    assert_eq!(listing(&to)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_work_folder_that_isnt_empty_as_it_is_opened_is_refused() -> Done {
    let root = unpacked("folder_not_new")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let from = to.clone();
    let fill = move || -> Done {
        let work = from.join(named(&from, ".sanguity-snapshot-")?);
        fs::write(work.join("theirs"), b"made up")?;
        Ok(())
    };
    let (made, filled) = at("made", fill, || {
        let (what, limits) = (What::default(), Limits::server());
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    assert!(filled);
    assert!(made.is_err());
    let work = to.join(named(&to, ".sanguity-snapshot-")?);
    assert_eq!(listing(&work)?, ["theirs"]);
    Ok(())
}

#[test]
fn a_database_that_isnt_ours_is_asked_for_a_time_alone() -> Done {
    let root = unpacked("time")?;
    let endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 100000) \
                   SELECT count(*) FROM n";
    let asked = |db: Connection| {
        db.query_row(endless, [], |row| row.get::<_, i64>(0))
            .map_err(StoreError::from)
    };
    let small = root.join("small.db");
    Connection::open(&small)?.execute_batch("CREATE TABLE t(v)")?;
    let bytes = fs::read(&small)?;
    // the control: a minute is enough
    assert_eq!(asked(crate::open::in_memory(&bytes, MINUTE)?), Ok(100_000));
    let none = Duration::ZERO;
    let db = crate::open::in_memory(&bytes, Duration::from_millis(200))?;
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!(asked(db), Err(StoreError::TookTooLong));
    let path = fs::canonicalize(&small)?;
    assert_eq!(
        asked(crate::open::of_a_backup(&path, none)?),
        Err(StoreError::TookTooLong)
    );
    // no time at all: said as it is opened
    assert!(matches!(
        crate::open::in_memory(&bytes, none),
        Err(StoreError::TookTooLong)
    ));
    Ok(())
}

#[test]
fn a_full_disk_is_said_so() {
    let full = |error: StoreError| BackupError::Store(error).is_full();
    assert!(full(StoreError::Io(ErrorKind::StorageFull)));
    assert!(full(StoreError::Full));
    assert!(!full(StoreError::Io(ErrorKind::NotFound)));
    assert!(!BackupError::NoDatabase.is_full());
}

#[test]
fn a_backups_database_is_read_under_a_short_limit_until_its_schema_is_known() -> Done {
    let root = unpacked("short_limit")?;
    let path = root.join("data/sanguity.db");
    let limits = |db: &Connection| {
        use rusqlite::limits::Limit::{SQLITE_LIMIT_COLUMN, SQLITE_LIMIT_LENGTH};
        Ok::<_, rusqlite::Error>((
            db.limit(SQLITE_LIMIT_LENGTH)?,
            db.limit(SQLITE_LIMIT_COLUMN)?,
        ))
    };
    // a backup's database, and a receiver's
    let small = root.join("receivers.db");
    Connection::open(&small)?.execute_batch("CREATE TABLE t(v)")?;
    for db in [
        crate::open::of_a_backup(&path, MINUTE)?,
        crate::open::in_memory(&fs::read(&small)?, MINUTE)?,
    ] {
        assert_eq!(limits(&db)?, (1536, 60));
        crate::open::raise_length(&db)?;
        assert_eq!(limits(&db)?, (256 << 20, 2000));
    }
    Ok(())
}

#[test]
fn a_schema_over_any_of_its_limits_is_not_read() -> Done {
    let root = unpacked("schema_limits")?;
    let columns = |count: usize| {
        let names: Vec<String> = (0..count).map(|at| format!("c{at}")).collect();
        format!("CREATE TABLE t({})", names.join(","))
    };
    let long = |length: usize| format!("CREATE VIEW w AS SELECT '{}'", "x".repeat(length));
    let many: String = (0..600)
        .map(|at| format!("CREATE VIEW v{at} AS SELECT 1;"))
        .collect();
    for (name, sql, read) in [
        ("columns", columns(60), true),
        ("wider", columns(61), false),
        ("long", long(1400), true),
        ("longer", long(1600), false),
        ("many", many, false),
    ] {
        let path = root.join(format!("{name}.db"));
        Connection::open(&path)?.execute_batch(&format!("BEGIN; {sql}; COMMIT"))?;
        let path = fs::canonicalize(path)?;
        let theirs = crate::open::in_memory(&fs::read(&path)?, MINUTE);
        assert_eq!(theirs.is_ok(), read, "{name}, a receiver's");
        let ours = crate::open::of_a_backup(&path, MINUTE);
        // one of too many steps is met as it is opened, the others as the schema is next asked
        let ours = ours.and_then(|db| {
            crate::schema::only_stores(&db)?;
            Ok(db)
        });
        assert_eq!(ours.is_ok(), read, "{name}, a backup's");
    }
    Ok(())
}

/// What SQLite takes to read the schema of the database at `path`, and the longest statement and the widest table in it
fn schema_of(path: &Path) -> Made<(u32, i64, i64)> {
    let mut db = Connection::open(path)?;
    let steps = Arc::new(AtomicU64::new(0));
    let counted = Arc::clone(&steps);
    let count = move || {
        counted.fetch_add(1, Ordering::Relaxed);
        false
    };
    db.progress_handler(1, Some(count))?;
    // the first that reads it
    drop(db.prepare("SELECT 1 FROM sqlite_master")?);
    let steps = u32::try_from(steps.load(Ordering::Relaxed))?;
    db.progress_handler(0, None::<fn() -> bool>)?;
    let longest = "SELECT max(length(CAST(sql AS BLOB))) FROM sqlite_master";
    let widest = "SELECT max((SELECT count(*) FROM pragma_table_xinfo(m.name))) FROM sqlite_master AS m \
                  WHERE type = 'table'";
    let ask = |sql| db.query_row(sql, [], |row| row.get::<_, i64>(0));
    Ok((steps, ask(longest)?, ask(widest)?))
}

/// Ours and the receiver's stay well inside what a backup's is held to: a schema step that comes near says so here
#[test]
fn our_schema_and_the_receivers_are_well_inside_the_limits() -> Done {
    use crate::open::{SCHEMA_COLUMNS, SCHEMA_STEPS, SCHEMA_VALUE};
    let root = unpacked("schema_margins")?;
    let new = root.join("new.db");
    Connection::open(&new)?.execute_batch(include_str!("../../src/schema.sql"))?;
    let theirs = root.join("receivers.db");
    Connection::open(&theirs)?.execute_batch(receivers::RECEIVERS)?;
    // a new database, one 0.4.2 brought here step by step, and the receiver's
    for (path, value_of) in [(new, 4), (root.join("data/sanguity.db"), 4), (theirs, 2)] {
        let (steps, longest, widest) = schema_of(&path)?;
        assert!(steps * 3 < SCHEMA_STEPS, "{path:?}: {steps} steps");
        assert!(
            widest * 2 < i64::from(SCHEMA_COLUMNS),
            "{path:?}: {widest} columns"
        );
        // ours has one long statement: under three quarters, the receiver's under a half
        let most = i64::from(SCHEMA_VALUE) * (value_of - 1) / value_of;
        assert!(longest < most, "{path:?}: {longest} bytes");
    }
    Ok(())
}

#[test]
fn a_copy_of_another_length_makes_no_backup() -> Done {
    let root = unpacked("copy_short")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let from = to.clone();
    // longer by a page, which SQLite reads past
    let longer = move || -> Done {
        let work = from.join(named(&from, ".sanguity-snapshot-")?);
        let copy = work.join(named(&work, "copy-")?);
        let length = fs::metadata(&copy)?.len();
        fs::File::options()
            .write(true)
            .open(copy)?
            .set_len(length + 4096)?;
        Ok(())
    };
    let (made, was_changed) = at("copied", longer, || {
        let (what, limits) = (What::default(), Limits::server());
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    assert!(was_changed);
    assert!(made.is_err());
    Ok(())
}

/// The file in the work folder under `beside` whose name starts `prefix`, gone and another in its place
fn replaced(beside: PathBuf, work: &'static str, prefix: &'static str) -> impl FnOnce() -> Done {
    move || {
        let work = beside.join(named(&beside, work)?);
        let file = work.join(named(&work, prefix)?);
        let bytes = fs::read(&file)?;
        fs::rename(&file, work.join("first"))?;
        fs::write(&file, bytes)?;
        Ok(())
    }
}

#[test]
fn what_is_asked_of_a_copy_counts_while_it_is_the_file_made() -> Done {
    let root = unpacked("asked_copy")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let then = replaced(to.clone(), ".sanguity-snapshot-", "copy-");
    let (made, swapped) = at("asked", then, || {
        let (what, limits) = (What::default(), Limits::server());
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    assert!(swapped);
    assert!(made.is_err());

    let backups = root.join("checked");
    fs::create_dir(&backups)?;
    fs::copy(recorded(&format!("full/backup/{NAME}")), backups.join(NAME))?;
    let ring = keys()?;
    let checked = verify(&backups.join(NAME), &ring, &Limits::server())?;
    let then = replaced(backups.clone(), ".sanguity-check-", "db-");
    let folder = Folder::new(&data);
    let (report, swapped) = at("asked", then, || check(&checked, &folder));
    assert!(swapped);
    assert!(
        matches!(report.problems[..], [Problem::Unpacking(_)]),
        "{:?}",
        report.problems
    );
    Ok(())
}

#[test]
fn a_work_folder_has_a_file_only_by_the_handle_and_the_path() -> Done {
    let root = unpacked("work_has")?;
    let held = Held::open(&root)?;
    let work = Work::make(&held, &root, "work-")?;
    let file = work.held.new_file("a")?;
    assert!(work.has("a", &file));
    let path = work.path("a");
    let folder = path.parent().ok_or("no folder")?.to_path_buf();
    // another folder takes its place, with another file of the name
    fs::rename(&folder, root.join("moved"))?;
    fs::create_dir(&folder)?;
    fs::write(&path, b"")?;
    assert!(!work.has("a", &file));
    // and with the file itself, which the folder held then lacks
    fs::rename(root.join("moved/a"), &path)?;
    assert!(!work.has("a", &file));
    Ok(())
}

#[test]
fn a_held_folder_follows_no_link_below_it() -> Done {
    let root = unpacked("held_links")?;
    fs::create_dir_all(root.join("a/b"))?;
    fs::write(root.join("a/b/file"), b"made up")?;
    symlink(root.join("a/b/file"), root.join("a/to_file"))?;
    symlink(root.join("a/b"), root.join("a/to_folder"))?;
    let held = Held::open(&root.join("a"))?;
    assert!(held.file("b/file").is_ok());
    assert!(held.file("to_file").is_err());
    assert!(held.file("to_folder/file").is_err());
    assert!(held.new_file("to_folder/new").is_err());
    assert!(held.new_file("to_file").is_err());
    assert!(held.new_file("b/file").is_err());
    Ok(())
}

#[test]
fn each_limit_says_how_near_it_is() {
    let limits = Limits {
        members: 100,
        unpacked: 1000,
        member: 1000,
        manifest: 1000,
        names: 1000,
        values: 1000,
        ..Limits::server()
    };
    let near = |name: &str, size, values| {
        let mut tally = Tally::default();
        let added = tally.add(&limits, name, size);
        added.map(|()| tally.percent(&limits, values))
    };
    assert_eq!(near("a", 0, 0), Ok(1));
    assert_eq!(near("a", 0, 700), Ok(70));
    assert_eq!(near("a", 600, 0), Ok(60));
    assert_eq!(near(&"a".repeat(400), 0, 0), Ok(40));
    assert_eq!(near("manifest.json", 900, 0), Ok(90));
}

#[test]
fn a_receivers_statistics_are_taken_as_sqlite_writes_them_alone() -> Done {
    let root = unpacked("receiver_statistics")?;
    let made = |name: &str, more: &str| -> Made<Vec<u8>> {
        let path = root.join(name);
        Connection::open(&path)?.execute_batch(&format!(
            "CREATE TABLE t(v); CREATE INDEX i ON t(v); INSERT INTO t VALUES(1); ANALYZE; {more}"
        ))?;
        Ok(fs::read(path)?)
    };
    assert!(crate::open::in_memory(&made("plain.db", "")?, MINUTE).is_ok());
    let other = "PRAGMA writable_schema = ON; \
                 UPDATE sqlite_master SET sql = 'CREATE TABLE sqlite_stat1(tbl,idx,stat,more)' \
                 WHERE name = 'sqlite_stat1'";
    assert!(crate::open::in_memory(&made("other.db", other)?, MINUTE).is_err());
    Ok(())
}

#[test]
fn a_larger_database_is_given_longer() {
    let given = |bytes| crate::open::allowed(MINUTE, bytes);
    assert_eq!(given(0), MINUTE);
    assert_eq!(given((64 << 20) - 1), MINUTE);
    assert_eq!(given(64 << 20), MINUTE * 2);
    assert_eq!(given(256 << 20), MINUTE * 5);
}

#[test]
fn rows_are_counted_in_steps() -> Done {
    let root = unpacked("counted_in_steps")?;
    let path = root.join("rows.db");
    Connection::open(&path)?.execute_batch(
        "CREATE TABLE t(v); \
         WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000) \
         INSERT INTO t SELECT i FROM n",
    )?;
    let db = crate::open::in_memory(&fs::read(path)?, Duration::from_millis(200))?;
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!(
        crate::backup::manifest::tables(&db),
        Err(StoreError::TookTooLong)
    );
    Ok(())
}

/// A sealed receiver's database of `megabytes` of rows, in the folder of the profile `slot`
fn receivers_database(data: &Path, slot: &str, megabytes: u32) -> Done {
    let path = data.join("made.db");
    Connection::open(&path)?.execute_batch(&format!(
        "CREATE TABLE samples(v); \
         WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {megabytes}) \
         INSERT INTO samples SELECT randomblob(1 << 20) FROM n"
    ))?;
    let sealed = vault::seal::seal(keys()?.current(), &fs::read(&path)?)?;
    fs::remove_file(path)?;
    let folder = data.join("watch/profiles").join(slot);
    fs::create_dir_all(&folder)?;
    fs::write(folder.join("watch.db"), sealed)?;
    Ok(())
}

fn received(data: &Path, slots: &[&str]) -> What {
    let receiver = Receiver {
        folder: data.join("watch"),
        slots: slots.iter().map(|slot| (*slot).to_owned()).collect(),
    };
    What {
        watch: Some(receiver),
        ..What::default()
    }
}

/// The names in the backup at `path` with their sizes
fn sizes(path: &Path) -> Made<Vec<(String, u64)>> {
    let mut tar = tar::Archive::new(MultiGzDecoder::new(fs::File::open(path)?));
    let mut found = Vec::new();
    for entry in tar.entries()? {
        let entry = entry?;
        let name = String::from_utf8(entry.path_bytes().into_owned())?;
        found.push((name, entry.size()));
    }
    Ok(found)
}

/// A backup of a folder with `upload` bytes in one upload and a receiver's database of `megabytes`, the file `cut`
/// below the receiver's folder cut to one byte: while the archive is written, or else as it is about to be read
struct Cut {
    test: &'static str,
    cut: &'static str,
    while_written: bool,
    /// The longest database that is read whole
    whole: u64,
}

const LONG: &str = "profiles/1/raw/2026/11/14/090000000000-long.json.gz";
const DATABASE_OF: &str = "profiles/1/watch.db";

/// What was left out of the slot, and the names in the backup with their sizes
type Left = (Option<Shortfall>, Vec<(String, u64)>);

impl Cut {
    fn run(&self) -> Made<Left> {
        let root = unpacked(self.test)?;
        let (data, to) = (root.join("data"), root.join("backups"));
        let store = open(&data)?;
        fs::remove_dir_all(data.join("watch"))?;
        receivers_database(&data, "1", 12)?;
        let upload = data.join("watch").join(LONG);
        fs::create_dir_all(upload.parent().ok_or("no folder")?)?;
        fs::write(&upload, vec![7; 20 << 20])?;
        let file = data.join("watch").join(self.cut);
        let mut left = Some(move || -> std::io::Result<()> {
            fs::File::options().write(true).open(file)?.set_len(1)
        });
        let done = std::rc::Rc::new(std::cell::Cell::new(false));
        let mut cut = {
            let done = std::rc::Rc::clone(&done);
            move || {
                if let Some(cut) = left.take() {
                    done.set(cut().is_ok());
                }
            }
        };
        let limits = Limits {
            watch_db: self.whole,
            ..Limits::server()
        };
        let what = received(&data, &["1"]);
        // past the records, into the receiver's file
        let into = if self.cut == LONG { 20 << 20 } else { 4 << 20 };
        let made = if self.while_written {
            create(&store, &to, &what, NOW, &limits, &mut |done, _| {
                if done > into {
                    cut();
                }
            })
        } else {
            HOOK.set(Some(Box::new(move |step| {
                if step == "reading" {
                    cut();
                }
            })));
            create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
        };
        HOOK.set(None);
        let made = made?;
        assert!(done.get());
        let path = to.join(&made.name);
        verify(&path, &keys()?, &limits)?;
        Ok((made.short.get("1").copied(), sizes(&path)?))
    }
}

fn size_of(found: &[(String, u64)], name: &str) -> Option<u64> {
    let name = format!("watch/{name}");
    let found = found.iter().find(|one| one.0 == name);
    found.map(|one| one.1)
}

#[test]
fn an_upload_cut_while_it_is_written_is_whole_in_the_backup() -> Done {
    let (short, found) = Cut {
        test: "upload_cut_written",
        cut: LONG,
        while_written: true,
        whole: 1 << 20,
    }
    .run()?;
    assert_eq!(short, None);
    assert_eq!(size_of(&found, LONG), Some(20 << 20));
    Ok(())
}

#[test]
fn a_database_cut_while_it_is_written_is_whole_in_the_backup() -> Done {
    let (short, found) = Cut {
        test: "database_cut_written",
        cut: DATABASE_OF,
        while_written: true,
        whole: 1 << 20,
    }
    .run()?;
    assert_eq!(short, None);
    assert!(size_of(&found, DATABASE_OF) > Some(12 << 20));
    Ok(())
}

#[test]
fn a_database_cut_before_it_is_copied_is_left_out() -> Done {
    let (short, found) = Cut {
        test: "database_cut_before",
        cut: DATABASE_OF,
        while_written: false,
        whole: 1 << 20,
    }
    .run()?;
    assert_eq!(short.map(|short| short.database), Some(true));
    assert_eq!(size_of(&found, DATABASE_OF), None);
    assert_eq!(size_of(&found, LONG), Some(20 << 20));
    Ok(())
}

#[test]
fn a_database_cut_before_it_is_read_is_left_out() -> Done {
    let (short, found) = Cut {
        test: "database_cut_read",
        cut: DATABASE_OF,
        while_written: false,
        whole: 112 << 20,
    }
    .run()?;
    assert_eq!(short.map(|short| short.database), Some(true));
    assert_eq!(size_of(&found, DATABASE_OF), None);
    Ok(())
}

/// Sleeps once, the first time `step` is reached, while `run` runs
fn slept<T>(step: &'static str, nap: Duration, run: impl FnOnce() -> T) -> (T, bool) {
    let sleep = move || -> Done {
        std::thread::sleep(nap);
        Ok(())
    };
    at(step, sleep, run)
}

#[test]
fn all_the_receivers_databases_of_a_backup_have_one_time() -> Done {
    let root = unpacked("one_time")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    fs::remove_dir_all(data.join("watch"))?;
    receivers_database(&data, "1", 1)?;
    receivers_database(&data, "2", 1)?;
    let folder = Folder::new(&data);
    let what = received(&data, &["1", "2"]);
    let limits = Limits {
        watch_time: Duration::from_millis(500),
        ..Limits::server()
    };
    let nap = Duration::from_millis(600);
    let (made, napped) = slept("receiver", nap, || {
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    let made = made?;
    assert!(napped);
    let uncounted: Vec<_> = made.short.iter().filter(|one| one.1.uncounted).collect();
    assert_eq!(uncounted.len(), 1);
    assert_eq!(uncounted[0].0, "2");

    let ring = keys()?;
    let path = to.join(&made.name);
    let checked = verify(&path, &ring, &limits)?;
    let (report, napped) = slept("receiver", nap, || check(&checked, &folder));
    assert!(napped);
    assert!(report.ok, "{:?}", report.problems);
    let slot = "2".to_owned();
    let why = Why::TookTooLong;
    assert_eq!(report.uncounted, [Uncounted { slot, why }]);
    Ok(())
}

#[test]
fn a_receivers_database_is_given_no_more_than_is_left() -> Done {
    let root = unpacked("nearly_none_left")?;
    let data = root.join("data");
    fs::remove_dir_all(data.join("watch"))?;
    receivers_database(&data, "1", 1)?;
    let held = Held::open(&data.join("watch/profiles/1"))?;
    let mut theirs = Theirs::new(MINUTE, Duration::from_nanos(1));
    let got = receivers(&held, "watch.db", "1", &keys()?, 1 << 30, &mut theirs);
    assert_eq!(got, Err(Trouble::Uncounted(Why::TookTooLong)));
    Ok(())
}

#[test]
fn a_check_that_runs_out_of_time_says_only_that() -> Done {
    let root = unpacked("only_too_slow")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    // a database no start has finished, with rows enough to be counted for a while
    Connection::open(data.join("sanguity.db"))?.execute_batch(
        "DELETE FROM meta WHERE k = 'ready_for_0.5.0'; \
         WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000) \
         INSERT INTO meta(k, v) SELECT 'made_up' || i, 'x' FROM n",
    )?;
    let folder = Folder::new(&data);
    let (what, limits) = (What::default(), Limits::server());
    let made = create(&store, &to, &what, NOW, &limits, &mut |_, _| {})?;
    let limits = Limits {
        time: Duration::from_secs(1),
        ..limits
    };
    let ring = keys()?;
    let checked = verify(&to.join(made.name), &ring, &limits)?;
    let (report, napped) = slept("counting", Duration::from_millis(1100), || {
        check(&checked, &folder)
    });
    assert!(napped);
    assert_eq!(report.problems, [Problem::DatabaseTooSlow]);
    Ok(())
}

#[test]
fn a_member_a_limit_refuses_is_not_counted() {
    let limits = Limits {
        members: 1,
        names: 3,
        ..Limits::server()
    };
    let mut tally = Tally::default();
    assert!(tally.add(&limits, "a/bcd", 0).is_err());
    assert_eq!(tally.add(&limits, "a", 0), Ok(()));
}

/// An upload that is cut short between being listed and being read
#[test]
fn an_upload_cut_before_it_is_read_is_left_out() -> Done {
    let root = unpacked("upload_cut_read")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    fs::remove_dir_all(data.join("watch"))?;
    let upload = data.join("watch").join(LONG);
    fs::create_dir_all(upload.parent().ok_or("no folder")?)?;
    fs::write(&upload, b"made up")?;
    let cut = move || -> Done {
        fs::File::options().write(true).open(&upload)?.set_len(1)?;
        Ok(())
    };
    let what = received(&data, &["1"]);
    let limits = Limits::server();
    let (made, done) = at("reading", cut, || {
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    let made = made?;
    assert!(done);
    assert_eq!(made.short.get("1").map(|short| short.uploads), Some(1));
    assert_eq!(size_of(&sizes(&to.join(made.name))?, LONG), None);
    Ok(())
}

/// An upload that grows between being listed and being read, past the room there was for it
#[test]
fn an_upload_that_outgrows_its_room_is_left_out() -> Done {
    let root = unpacked("outgrows")?;
    let (data, to) = (root.join("data"), root.join("backups"));
    let store = open(&data)?;
    let raw = data.join("watch/profiles/1/raw");
    fs::remove_dir_all(&raw)?;
    fs::create_dir_all(raw.join("2026/11/14"))?;
    let upload = raw.join("2026/11/14/090000000000-grows.json.gz");
    fs::write(&upload, b"made up")?;
    fs::remove_file(data.join("watch/profiles/1/watch.db")).ok();
    let grown = upload.clone();
    let grow = move || -> Done {
        fs::File::options()
            .write(true)
            .open(&grown)?
            .set_len(3 << 20)?;
        Ok(())
    };
    let receiver = Receiver {
        folder: data.join("watch"),
        slots: vec!["1".to_owned()],
    };
    let what = What {
        watch: Some(receiver),
        ..What::default()
    };
    let limits = Limits {
        member: 2 << 20,
        ..Limits::server()
    };
    let (made, grew) = at("reading", grow, || {
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    let made = made?;
    assert!(grew);
    assert_eq!(made.short.get("1").map(|short| short.uploads), Some(1));
    assert!(verify(&to.join(made.name), &keys()?, &limits).is_ok());

    // grown so that it fits, but not with the manifest that comes after it
    let upload = raw.join("2026/11/14/090000000000-grows.json.gz");
    fs::File::options()
        .write(true)
        .open(&upload)?
        .set_len(3 << 20)?;
    let whole = Limits::server();
    let made = create(&store, &to, &what, NOW, &whole, &mut |_, _| {})?;
    let found = sizes(&to.join(made.name))?;
    let before = found.iter().filter(|one| one.0 != "manifest.json");
    let limits = Limits {
        unpacked: before.map(|one| one.1).sum::<u64>(),
        ..whole
    };
    fs::write(&upload, b"made up")?;
    let grow = move || -> Done {
        fs::File::options()
            .write(true)
            .open(&upload)?
            .set_len(3 << 20)?;
        Ok(())
    };
    let (made, grew) = at("reading", grow, || {
        create(&store, &to, &what, NOW, &limits, &mut |_, _| {})
    });
    let made = made?;
    assert!(grew);
    assert_eq!(made.short.get("1").map(|short| short.uploads), Some(1));
    Ok(())
}
