//! What only the inside of a store shows: the order its parts go in, how its connections are set, and a new
//! database stopped at every step

use std::error::Error;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use rusqlite::Connection;
use vault::key::{DataKey, Keyring};

use super::*;
use crate::error::StoreError;
use crate::files::{HOOK, NO_LINKS, STOP_AT, STOPPED};
use crate::gate::{Look, enter};
use crate::lock::{Holder, holder};

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const HERE: &str = "STORE_OPEN_HERE";

fn keys() -> Made<Keyring> {
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    Ok(Keyring::parse(&fs::read(key)?)?)
}

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-open")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(fs::canonicalize(folder)?)
}

fn open(data: &Path, options: Options) -> Made<Store> {
    let passed = enter(data, Some(&keys()?)).map_err(StoreError::from)?;
    Ok(Store::open(passed, keys()?, options)?)
}

/// The files this process has open whose names start as the database's do
fn open_databases(data: &Path) -> Made<usize> {
    let database = data.join("sanguity.db").into_os_string();
    let mut count = 0;
    for entry in fs::read_dir("/proc/self/fd")? {
        let Ok(to) = fs::read_link(entry?.path()) else {
            continue;
        };
        let name = to.as_os_str().as_encoded_bytes();
        count += usize::from(name.starts_with(database.as_encoded_bytes()));
    }
    Ok(count)
}

#[test]
fn every_connection_is_closed_before_the_lock_is_let_go() -> Done {
    let data = scratch("closes")?;
    let store = open(&data, Options::server(0, Version::FIRST))?;
    assert!(open_databases(&data)? >= 5);
    let seen = Arc::new(Mutex::new(Vec::new()));
    let (note, at) = (seen.clone(), data.clone());
    HOOK.set(Some(Box::new(move |step| {
        if step == "connections_closed"
            && let Ok(mut seen) = note.lock()
        {
            seen.push((open_databases(&at).ok(), holder(&at).ok()));
        }
    })));
    drop(store);
    HOOK.set(None);
    let seen = seen.lock().map_err(|_| "poisoned")?.clone();
    assert_eq!(seen, [(Some(0), Some(Holder::Rust))]);
    assert_eq!(holder(&data)?, Holder::Nobody);
    fs::remove_dir_all(data)?;
    Ok(())
}

/// What each of a store's connections says to a pragma: the writer's first
fn asked(store: &Store, pragma: &str) -> Made<Vec<i64>> {
    let ask =
        |db: &Connection| db.query_row(&format!("PRAGMA {pragma}"), [], |row| row.get::<_, i64>(0));
    let writer = store.writer.take(store.wait)?;
    let mut said = vec![ask(&writer.db)?];
    let mut readers = Vec::new();
    loop {
        match store.readers.take(store.wait) {
            Ok(reader) => readers.push(reader),
            Err(StoreError::Busy) => break,
            Err(error) => return Err(error.into()),
        }
    }
    for reader in &readers {
        said.push(ask(&reader.db)?);
    }
    Ok(said)
}

#[test]
fn each_connection_is_set_as_0_4_2_sets_its_own() -> Done {
    for (mut options, millis, synced, readers) in [
        (Options::server(0, Version::FIRST), 10_000, 0, 4),
        (Options::phone(0, Version::FIRST), 30_000, 1, 1),
    ] {
        let data = scratch(&format!("set-{millis}"))?;
        let store = open(&data, options.clone())?;
        let all = |value: i64| vec![value; readers + 1];
        assert_eq!(asked(&store, "busy_timeout")?, all(millis));
        assert_eq!(asked(&store, "foreign_keys")?, all(1));
        assert_eq!(asked(&store, "secure_delete")?, all(1));
        assert_eq!(asked(&store, "synchronous")?, all(2));
        assert_eq!(asked(&store, "fullfsync")?, all(synced));
        assert_eq!(asked(&store, "checkpoint_fullfsync")?, all(synced));
        let mut reads_only = all(1);
        if let Some(writer) = reads_only.first_mut() {
            *writer = 0;
        }
        assert_eq!(asked(&store, "query_only")?, reads_only);
        drop(store);
        // none asked for is one
        options.readers = 0;
        let store = open(&data, options)?;
        store.read(|_| Ok::<_, StoreError>(()))?;
        drop(store);
        fs::remove_dir_all(data)?;
    }
    Ok(())
}

#[test]
fn a_stop_while_a_new_database_is_made_leaves_a_folder_that_is_new() -> Done {
    if let Some(data) = std::env::var_os(HERE) {
        open(Path::new(&data), Options::server(0, Version::FIRST))?;
        return Ok(());
    }
    let test = "open::store::a_stop_while_a_new_database_is_made_leaves_a_folder_that_is_new";
    for step in [
        "new_file",
        "new_schema",
        "new_closed",
        "new_synced",
        "new_linked",
        "new_named",
    ] {
        let data = scratch(step)?;
        let status = crate::again::own_binary(&[])?
            .args([test, "--exact"])
            .env(HERE, &data)
            .env(STOP_AT, step)
            .status()?;
        assert_eq!(status.code(), Some(STOPPED), "{step}");
        let named = ["new_linked", "new_named"].contains(&step);
        assert_eq!(data.join("sanguity.db").exists(), named, "{step}");
        assert!(!data.join("sanguity.db-wal").exists(), "{step}");
        let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
        assert_eq!(*passed.found() == Look::New, !named, "{step}");
        let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST))?;
        store.read(|read| read.meta("milestones_migrated"))?;
        assert!(!data.join("sanguity.db.new").exists(), "{step}");
        drop(store);
        fs::remove_dir_all(data)?;
    }
    Ok(())
}

#[test]
fn a_database_that_appears_while_one_is_made_is_left() -> Done {
    let data = scratch("appears")?;
    let theirs = data.join("sanguity.db");
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    HOOK.set(Some(Box::new(move |step| {
        if step == "new_synced" {
            fs::write(&theirs, "another program's").ok();
        }
    })));
    let opened = Store::open(passed, keys()?, Options::server(0, Version::FIRST));
    HOOK.set(None);
    assert!(opened.is_err());
    assert_eq!(fs::read(data.join("sanguity.db"))?, b"another program's");
    fs::remove_dir_all(data)?;
    Ok(())
}

#[test]
fn a_phone_removes_no_folder_at_a_start() -> Done {
    for (name, options, stays) in [
        ("server-sweep", Options::server(0, Version::FIRST), false),
        ("phone-sweep", Options::phone(0, Version::FIRST), true),
    ] {
        let data = scratch(name)?;
        drop(open(&data, options.clone())?);
        // a profile the database gave out and has no longer
        Connection::open(data.join("sanguity.db"))?.execute_batch(
            "INSERT INTO profiles(id, name, created) VALUES(3, 'Gone', 0); DELETE FROM profiles",
        )?;
        fs::create_dir_all(data.join("profiles/3"))?;
        fs::write(data.join("profiles/3/a"), "made up")?;
        drop(open(&data, options)?);
        assert_eq!(data.join("profiles/3").exists(), stays, "{name}");
        fs::remove_dir_all(data)?;
    }
    Ok(())
}

#[test]
fn a_new_database_is_made_where_there_are_no_hard_links() -> Done {
    let data = scratch("no-links")?;
    NO_LINKS.set(true);
    let made = open(&data, Options::server(0, Version::FIRST));
    let theirs = scratch("no-links-theirs")?;
    let database = theirs.join("sanguity.db");
    let passed = enter(&theirs, Some(&keys()?)).map_err(StoreError::from)?;
    HOOK.set(Some(Box::new(move |step| {
        if step == "new_synced" {
            fs::write(&database, "another program's").ok();
        }
    })));
    let left = Store::open(passed, keys()?, Options::server(0, Version::FIRST));
    HOOK.set(None);
    NO_LINKS.set(false);
    drop(made?);
    assert!(data.join("sanguity.db").exists());
    assert!(!data.join("sanguity.db.new").exists());
    drop(open(&data, Options::server(0, Version::FIRST))?);
    assert!(left.is_err());
    assert_eq!(fs::read(theirs.join("sanguity.db"))?, b"another program's");
    fs::remove_dir_all(data)?;
    fs::remove_dir_all(theirs)?;
    Ok(())
}

/// Notes, as a store's connections have been closed, how many files of the database are open and whether this process
/// still holds the folder
fn watch_closing(data: &Path) -> Arc<Mutex<Vec<(usize, bool)>>> {
    let seen = Arc::new(Mutex::new(Vec::new()));
    let (note, at) = (seen.clone(), data.to_path_buf());
    HOOK.set(Some(Box::new(move |step| {
        if step == "connections_closed"
            && let Ok(mut seen) = note.lock()
        {
            let count = open_databases(&at).unwrap_or(usize::MAX);
            seen.push((count, crate::lock::claim(&at).is_err()));
        }
    })));
    seen
}

#[test]
fn a_failed_open_closes_its_connections_before_it_lets_go() -> Done {
    // by the sweep, with the lock
    let data = scratch("fails-sweep")?;
    drop(open(&data, Options::server(0, Version::FIRST))?);
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    fs::create_dir_all(data.join("profiles/9"))?;
    fs::write(data.join("profiles/9/a"), "made up")?;
    let seen = watch_closing(&data);
    let failed = Store::open(passed, keys()?, Options::server(0, Version::FIRST));
    HOOK.set(None);
    assert!(failed.is_err());
    assert_eq!(*seen.lock().map_err(|_| "poisoned")?, [(0, true)]);
    assert_eq!(holder(&data)?, Holder::Nobody);
    fs::remove_dir_all(&data)?;
    // by the key, beside the app: the claim
    let data = scratch("fails-key")?;
    let store = open(&data, Options::server(0, Version::FIRST))?;
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_sealed_set("pepper", Some("made up")),
    )?;
    drop(store);
    let held = fs::File::open(data.join("app.lock"))?;
    held.lock()?;
    let seen = watch_closing(&data);
    let other = Keyring::handed_over(vec![DataKey::new()?])?;
    let failed = Store::beside(&data, other, Options::server(0, Version::FIRST));
    HOOK.set(None);
    assert!(failed.is_err());
    assert_eq!(*seen.lock().map_err(|_| "poisoned")?, [(0, true)]);
    fs::remove_dir_all(data)?;
    Ok(())
}

#[test]
fn every_connection_has_a_cache_of_our_own_size_whatever_the_file_says() -> Done {
    let data = scratch("cache")?;
    drop(open(&data, Options::server(0, Version::FIRST))?);
    let database = data.join(DATABASE);
    Connection::open(&database)?.execute_batch("PRAGMA default_cache_size = 2147483647")?;
    let size = |db: &Connection| -> Result<i64, rusqlite::Error> {
        // read, so that the schema and with it the file's own wish is loaded
        db.query_row("SELECT COUNT(*) FROM sqlite_master", [], |_| Ok(()))?;
        db.pragma_query_value(None, "cache_size", |row| row.get(0))
    };
    let store = open(&data, Options::server(0, Version::FIRST))?;
    assert_eq!(
        store.read(|read| Ok::<_, StoreError>(size(read.db)?))?,
        -2000
    );
    assert_eq!(size(&store.writer.take(store.wait)?.db)?, -2000);
    assert_eq!(size(&store.copied()?.db)?, -(COPY_KEPT >> 10));
    drop(store);
    assert_eq!(size(&reading(&database)?)?, -2000);
    assert_eq!(size(&quiet(&database, false)?)?, -2000);
    assert_eq!(size(&of_a_backup(&database, LOOK_WAIT)?)?, -2000);
    fs::remove_dir_all(data)?;
    Ok(())
}

#[test]
fn our_own_schema_and_statistics_are_read_in_under_half_of_what_a_backups_is_given() -> Done {
    let data = scratch("steps")?;
    drop(open(&data, Options::server(0, Version::FIRST))?);
    let database = data.join(DATABASE);
    // with the tables of statistics there
    Connection::open(&database)?.execute_batch("ANALYZE")?;
    let mut db = Connection::open(&database)?;
    let steps = Arc::new(std::sync::atomic::AtomicU32::new(0));
    let seen = Arc::clone(&steps);
    db.progress_handler(
        1,
        Some(move || {
            seen.fetch_add(1, Ordering::Relaxed);
            false
        }),
    )?;
    db.query_row("SELECT 1 FROM sqlite_master LIMIT 1", [], |_| Ok(()))?;
    let taken = steps.load(Ordering::Relaxed);
    // with the statistics, whose loading is cut off without harm; without them, under a third
    // (`our_schema_and_the_receivers_are_well_inside_the_limits`)
    assert!(taken * 2 <= SCHEMA_STEPS, "{taken}");
    fs::remove_dir_all(data)?;
    Ok(())
}
