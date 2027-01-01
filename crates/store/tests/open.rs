//! A store opened: what a start does to the folder, how long the lock is held, and a command beside the running app

mod common;

use std::fs::{self, Permissions};
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use common::{Done, Made, Python, scratch, snapshot};
use rusqlite::Connection;
use rusqlite::config::DbConfig;
use store::error::{Refusal, StoreError};
use store::gate::{Look, enter, look};
use store::lock::{Holder, holder, take};
use store::open::{Options, Store};
use store::reseal::pepper;
use store::schema::Version;
use vault::key::{DataKey, Keyring};

const AT: i64 = 1_794_744_000;

fn keys() -> Made<Keyring> {
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    Ok(Keyring::parse(&fs::read(key)?)?)
}

fn open(data: &Path) -> Made<Store> {
    let passed = enter(data, Some(&keys()?)).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        keys()?,
        Options::server(AT, Version::FIRST),
    )?)
}

/// A folder a store has made and closed
fn settled(test: &str) -> Made<PathBuf> {
    let data = scratch(test)?;
    drop(open(&data)?);
    Ok(data)
}

fn sql(data: &Path, sql: &str) -> Done {
    Connection::open(data.join("sanguity.db"))?.execute_batch(sql)?;
    Ok(())
}

fn number(data: &Path, sql: &str) -> Made<i64> {
    let db = Connection::open(data.join("sanguity.db"))?;
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

fn put(data: &Path, path: &str) -> Done {
    let path = data.join(path);
    fs::create_dir_all(path.parent().ok_or("no folder")?)?;
    fs::write(path, "made up")?;
    Ok(())
}

fn mode(path: &Path) -> Made<u32> {
    Ok(fs::metadata(path)?.permissions().mode() & 0o777)
}

fn set(store: &Store, key: &str) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_set(key, Some("1")),
    )?;
    Ok(())
}

fn get(store: &Store, key: &str) -> Result<Option<String>, StoreError> {
    store.read(|read| read.meta(key))
}

/// The names in the folder that start as the database's do
fn databases(data: &Path) -> Made<Vec<String>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(data)? {
        let name = entry?.file_name().to_string_lossy().into_owned();
        if name.starts_with("sanguity.db") {
            found.push(name);
        }
    }
    found.sort();
    Ok(found)
}

#[test]
fn a_new_install_is_made_and_passes_the_gate_again() -> Done {
    let data = scratch("open_new")?;
    let store = open(&data)?;
    set(&store, "made.up")?;
    for name in databases(&data)? {
        assert_eq!(mode(&data.join(&name))?, 0o600, "{name}");
    }
    drop(store);
    assert_eq!(databases(&data)?, ["sanguity.db"]);
    assert_eq!(number(&data, "PRAGMA user_version")?, 78);
    let db = Connection::open(data.join("sanguity.db"))?;
    let journal: String = db.query_row("PRAGMA journal_mode", [], |row| row.get(0))?;
    assert_eq!(journal, "wal");
    drop(db);
    assert!(matches!(look(&data, Some(&keys()?)), Ok(Look::Settled(_))));
    let at = "SELECT CAST(v AS INTEGER) FROM meta WHERE k = 'milestones_migrated'";
    assert_eq!(number(&data, at)?, AT);
    Ok(())
}

#[test]
fn what_a_stopped_making_left_is_removed() -> Done {
    let data = scratch("open_leftover")?;
    for suffix in ["", "-wal", "-shm", "-journal"] {
        put(&data, &format!("sanguity.db.new{suffix}"))?;
    }
    let store = open(&data)?;
    set(&store, "made.up")?;
    drop(store);
    assert_eq!(databases(&data)?, ["sanguity.db"]);
    Ok(())
}

#[test]
fn a_start_tidies_the_folder() -> Done {
    let data = settled("open_tidies")?;
    sql(
        &data,
        "INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0), (2, 'Also Made Up', 0), (3, 'Gone', 0);
         DELETE FROM profiles WHERE id = 3",
    )?;
    for path in [
        "build/page.html.0123456789ab.tmp",
        "profiles/1/journal/a.tmp",
        "profiles/.deleting-2/journal/b",
        "profiles/3/c",
        "profiles/.deleting-3/d",
    ] {
        put(&data, path)?;
    }
    fs::set_permissions(data.join("profiles/1"), Permissions::from_mode(0o755))?;
    let store = open(&data)?;
    let gone = [
        "build/page.html.0123456789ab.tmp",
        "profiles/1/journal/a.tmp",
        "profiles/.deleting-2",
        "profiles/3",
        "profiles/.deleting-3",
    ];
    for path in gone {
        assert!(!data.join(path).exists(), "{path}");
    }
    assert!(!store.sweep_held_back());
    assert!(data.join("profiles/2/journal/b").exists());
    assert_eq!(mode(&data.join("profiles/1"))?, 0o700);
    drop(store);
    let count = "SELECT seq FROM sqlite_sequence WHERE name = 'profiles'";
    assert_eq!(number(&data, count)?, 3);
    Ok(())
}

#[test]
fn rows_waiting_in_the_wal_are_there() -> Done {
    let data = settled("open_wal")?;
    let db = Connection::open(data.join("sanguity.db"))?;
    db.set_db_config(DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, true)?;
    db.execute("INSERT INTO meta(k, v) VALUES('made.up', '1')", [])?;
    drop(db);
    assert!(fs::metadata(data.join("sanguity.db-wal"))?.len() > 0);
    assert_eq!(get(&open(&data)?, "made.up")?.as_deref(), Some("1"));
    Ok(())
}

#[test]
fn a_database_that_cant_be_written_to_is_refused() -> Done {
    let data = settled("open_read_only")?;
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let database = data.join("sanguity.db");
    fs::set_permissions(&database, Permissions::from_mode(0o400))?;
    // root writes whatever the mode says
    if fs::File::options().write(true).open(&database).is_ok() {
        return Ok(());
    }
    let before = snapshot(&data)?;
    let refused = Store::open(passed, keys()?, Options::server(AT, Version::FIRST));
    assert_eq!(
        refused.err(),
        Some(StoreError::Refused(Refusal::CannotWrite))
    );
    assert_eq!(snapshot(&data)?, before);
    assert_eq!(holder(&data)?, Holder::Nobody);
    Ok(())
}

#[test]
fn the_lock_is_held_while_the_store_lives() -> Done {
    let data = scratch("open_lock")?;
    let store = open(&data)?;
    assert_eq!(holder(&data)?, Holder::Rust);
    let mut python = Python::start(
        &data,
        "try:\n    fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)\n    say('got')\nexcept OSError:\n    say('held')",
    )?;
    assert_eq!(python.said()?, "held");
    python.end()?;
    assert_eq!(look(&data, None), Err(Refusal::Running));
    drop(store);
    assert_eq!(holder(&data)?, Holder::Nobody);
    drop(take(&data).map_err(StoreError::from)?);
    Ok(())
}

/// A process that holds the lock as the Rust app does, over a settled folder
fn rust_app(data: &Path) -> Made<Python> {
    let mut python = Python::start(
        data,
        "fcntl.flock(f, fcntl.LOCK_EX)\nsay('held')\nsys.stdin.readline()",
    )?;
    assert_eq!(python.said()?, "held");
    Ok(python)
}

fn beside(data: &Path) -> Result<Store, StoreError> {
    let keys = keys().map_err(|_| StoreError::Damaged)?;
    Store::beside(data, keys, Options::server(AT, Version::FIRST))
}

fn refused(data: &Path) -> Option<StoreError> {
    beside(data).err()
}

fn refusal(refusal: Refusal) -> Option<StoreError> {
    Some(StoreError::Refused(refusal))
}

#[test]
fn a_command_beside_the_app_reads_and_writes_and_tidies_nothing() -> Done {
    let data = settled("beside")?;
    for path in ["build/page.html.0123456789ab.tmp", "profiles/1/c"] {
        put(&data, path)?;
    }
    sql(
        &data,
        "INSERT INTO sqlite_sequence(name, seq) VALUES('profiles', 1)",
    )?;
    let app = rust_app(&data)?;
    let store = beside(&data)?;
    set(&store, "made.up")?;
    assert_eq!(get(&store, "made.up")?.as_deref(), Some("1"));
    store.copied()?;
    assert!(data.join("build/page.html.0123456789ab.tmp").exists());
    assert!(data.join("profiles/1/c").exists());
    assert_eq!(holder(&data)?, Holder::Rust);
    // this process has the folder: looking would drop SQLite's locks
    assert_eq!(look(&data, None), Err(Refusal::Running));
    drop(store);
    app.end()?;
    assert_eq!(holder(&data)?, Holder::Nobody);
    Ok(())
}

#[test]
fn beside_is_only_while_the_rust_app_has_the_folder() -> Done {
    let data = settled("beside_who")?;
    assert_eq!(refused(&data), refusal(Refusal::Busy));
    let python = Python::app(&data)?;
    assert_eq!(refused(&data), refusal(Refusal::PythonRunning));
    python.end()?;
    // held by this process: its own store is what to use
    let store = open(&data)?;
    assert_eq!(refused(&data), refusal(Refusal::Running));
    drop(store);
    // without a lock file none is made
    fs::remove_file(data.join("app.lock"))?;
    let before = snapshot(&data)?;
    assert_eq!(refused(&data), refusal(Refusal::Busy));
    assert_eq!(snapshot(&data)?, before);
    Ok(())
}

#[test]
fn the_next_write_after_the_app_stops_is_refused() -> Done {
    let data = settled("beside_stops")?;
    let app = rust_app(&data)?;
    let store = beside(&data)?;
    set(&store, "one")?;
    // stopped while a write is under way: that one is not saved either
    let mut app = Some(app);
    let stopped = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.meta_set("two", Some("1"))?;
            app.take().map(Python::end);
            Ok(())
        },
    );
    assert_eq!(stopped.err(), refusal(Refusal::Busy));
    let mut ran = false;
    let next = store.write(
        |_| {
            ran = true;
            Ok::<_, StoreError>(())
        },
        |_| Ok(()),
    );
    assert_eq!(next.err(), refusal(Refusal::Busy));
    assert!(!ran);
    let python = Python::app(&data)?;
    assert_eq!(set(&store, "three").err(), refusal(Refusal::PythonRunning));
    python.end()?;
    assert_eq!(get(&store, "one")?.as_deref(), Some("1"));
    assert_eq!(get(&store, "two")?, None);
    assert_eq!(get(&store, "three")?, None);
    // back again, and it is the same database
    let app = rust_app(&data)?;
    set(&store, "four")?;
    app.end()
}

#[test]
fn a_database_put_in_the_places_of_the_one_opened_takes_no_write() -> Done {
    let data = settled("beside_replaced")?;
    let app = rust_app(&data)?;
    let store = beside(&data)?;
    fs::rename(data.join("sanguity.db"), data.join("moved.db"))?;
    assert_eq!(set(&store, "one").err(), refusal(Refusal::Busy));
    fs::copy(data.join("moved.db"), data.join("sanguity.db"))?;
    assert_eq!(set(&store, "two").err(), refusal(Refusal::Busy));
    app.end()
}

#[test]
fn a_restore_under_way_stops_a_command() -> Done {
    let data = settled("beside_restore")?;
    let app = rust_app(&data)?;
    let store = beside(&data)?;
    fs::write(data.join("restore-under-way.json"), "{}")?;
    let under_way = refusal(Refusal::RestoreUnderWay);
    assert_eq!(set(&store, "one").err(), under_way);
    drop(store);
    assert_eq!(refused(&data), under_way);
    app.end()
}

#[test]
fn beside_refuses_a_folder_that_is_not_settled() -> Done {
    let data = settled("beside_unsettled")?;
    let app = rust_app(&data)?;
    let ready = "SELECT v FROM meta WHERE k = 'ready_for_0.5.0'";
    let row: String =
        Connection::open(data.join("sanguity.db"))?.query_row(ready, [], |row| row.get(0))?;
    sql(&data, "DELETE FROM meta WHERE k = 'ready_for_0.5.0'")?;
    assert_eq!(refused(&data), refusal(Refusal::NotSettled));
    Connection::open(data.join("sanguity.db"))?.execute(
        "INSERT INTO meta(k, v) VALUES('ready_for_0.5.0', ?1)",
        [row],
    )?;
    sql(&data, "PRAGMA user_version = 77")?;
    assert_eq!(refused(&data), refusal(Refusal::Older(77)));
    sql(&data, "PRAGMA user_version = 79")?;
    assert_eq!(refused(&data), refusal(Refusal::Newer(79)));
    sql(&data, "PRAGMA user_version = 78")?;
    drop(beside(&data)?);
    // not yet in WAL: the app is still starting
    sql(&data, "PRAGMA journal_mode = DELETE")?;
    assert_eq!(refused(&data), refusal(Refusal::Busy));
    // and none is made where there is none
    fs::remove_file(data.join("sanguity.db"))?;
    assert_eq!(refused(&data), refusal(Refusal::Busy));
    assert!(!data.join("sanguity.db").exists());
    // nor is a link followed
    fs::write(data.join("elsewhere"), "")?;
    symlink(data.join("elsewhere"), data.join("sanguity.db"))?;
    assert!(beside(&data).is_err());
    assert_eq!(fs::read(data.join("elsewhere"))?, b"");
    app.end()
}

#[test]
fn beside_refuses_another_key() -> Done {
    let data = scratch("beside_key")?;
    let store = open(&data)?;
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_sealed_set("pepper", Some("made up")),
    )?;
    drop(store);
    let app = rust_app(&data)?;
    let other = Keyring::handed_over(vec![DataKey::new()?])?;
    let refused = Store::beside(&data, other, Options::server(AT, Version::FIRST));
    assert_eq!(refused.err(), refusal(Refusal::OtherKey));
    drop(beside(&data)?);
    app.end()?;
    // nor a store, whatever keys the gate was given
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let other = Keyring::handed_over(vec![DataKey::new()?])?;
    let refused = Store::open(passed, other, Options::server(AT, Version::FIRST));
    assert_eq!(refused.err(), refusal(Refusal::OtherKey));
    Ok(())
}

/// Makes what `sql` writes to `profiles` pass its index by, as a damaged index does: the index keeps what it had
fn past_the_profiles_index(data: &Path, sql: &str) -> Done {
    let open = || -> Made<Connection> {
        let db = Connection::open(data.join("sanguity.db"))?;
        db.execute_batch("PRAGMA writable_schema=ON")?;
        Ok(db)
    };
    let index = "SELECT rootpage, sql FROM sqlite_master WHERE name = 'profiles_uid'";
    let (root, made): (i64, String) =
        open()?.query_row(index, [], |row| Ok((row.get(0)?, row.get(1)?)))?;
    open()?.execute("DELETE FROM sqlite_master WHERE name = 'profiles_uid'", [])?;
    open()?.execute_batch(sql)?;
    open()?.execute(
        "INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql)
         VALUES('index', 'profiles_uid', 'profiles', ?1, ?2)",
        rusqlite::params![root, made],
    )?;
    Ok(())
}

#[test]
fn a_profile_the_index_lacks_keeps_its_folder() -> Done {
    let data = settled("open_index_lacks")?;
    sql(
        &data,
        "INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0)",
    )?;
    past_the_profiles_index(
        &data,
        "INSERT INTO profiles(id, name, created) VALUES(2, 'Also Made Up', 0)",
    )?;
    put(&data, "profiles/2/a")?;
    put(&data, "profiles/.deleting-2/b")?;
    assert!(open(&data)?.sweep_held_back());
    assert!(data.join("profiles/2/a").exists());
    assert!(data.join("profiles/2/b").exists());
    Ok(())
}

#[test]
fn nothing_is_removed_where_the_table_does_not_hold_what_its_index_does() -> Done {
    let data = settled("open_table_lacks")?;
    sql(
        &data,
        "INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0)",
    )?;
    past_the_profiles_index(&data, "DELETE FROM profiles WHERE id = 1")?;
    put(&data, "profiles/1/a")?;
    put(&data, "profiles/.deleting-1/b")?;
    assert!(open(&data)?.sweep_held_back());
    assert!(data.join("profiles/1/a").exists());
    assert!(data.join("profiles/.deleting-1/b").exists());
    Ok(())
}

#[test]
fn keys_other_than_the_gates_are_refused_with_nothing_written() -> Done {
    let data = settled("open_other_keys")?;
    put(&data, "build/page.html.0123456789ab.tmp")?;
    fs::set_permissions(
        data.join("build/page.html.0123456789ab.tmp"),
        Permissions::from_mode(0o644),
    )?;
    let new = scratch("open_other_keys_new")?;
    for folder in [&data, &new] {
        let passed = enter(folder, Some(&keys()?)).map_err(StoreError::from)?;
        let before = snapshot(folder)?;
        let other = Keyring::handed_over(vec![DataKey::new()?])?;
        let refused = Store::open(passed, other, Options::server(AT, Version::FIRST));
        assert_eq!(refused.err(), refusal(Refusal::OtherKey));
        assert_eq!(snapshot(folder)?, before);
    }
    // one more key than the gate was given
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let more = [
        fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key"))?,
        b"\nAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n".to_vec(),
    ]
    .concat();
    let refused = Store::open(
        passed,
        Keyring::parse(&more)?,
        Options::server(AT, Version::FIRST),
    );
    assert_eq!(refused.err(), refusal(Refusal::OtherKey));
    // the gate's own keys, and a gate that was given none
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    drop(Store::open(
        passed,
        keys()?,
        Options::server(AT, Version::FIRST),
    )?);
    drop(open(&data)?);
    Ok(())
}

#[test]
fn a_command_saves_nothing_once_the_data_has_another_key() -> Done {
    let data = scratch("beside_resealed")?;
    let store = open(&data)?;
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_sealed_set("pepper", Some("made up")),
    )?;
    drop(store);
    let app = rust_app(&data)?;
    let store = beside(&data)?;
    set(&store, "one")?;
    let other = DataKey::new()?;
    let resealed = vault::seal::seal_field(&other, "made up")?;
    Connection::open(data.join("sanguity.db"))?
        .execute("UPDATE meta SET v = ?1 WHERE k = 'pepper'", [resealed])?;
    let mut ran = false;
    let refused = store.write(
        |_| {
            ran = true;
            Ok::<_, StoreError>(())
        },
        |write| write.meta_set("two", Some("1")),
    );
    assert_eq!(refused.err(), refusal(Refusal::OtherKey));
    assert!(!ran);
    assert_eq!(get(&store, "two")?, None);
    drop(store);
    app.end()
}

#[test]
fn a_new_database_is_made_with_its_pepper() -> Done {
    for (name, options) in [
        ("server", Options::server(AT, Version::FIRST)),
        ("phone", Options::phone(AT, Version::FIRST)),
    ] {
        let data = scratch(&format!("pepper_{name}"))?;
        let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
        let store = Store::open(passed, keys()?, options)?;
        assert!(
            store.read(|read| read.meta_sealed("pepper"))?.is_some(),
            "{name}"
        );
        // so that one asked for after there are profiles is there
        let now = "INSERT INTO profiles(id, name, created, uid) VALUES(1, 'Made Up', 1, 'made-up')";
        drop(store);
        sql(&data, now)?;
        let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
        let store = Store::open(passed, keys()?, Options::server(AT, Version::FIRST))?;
        pepper(&store)?;
    }
    Ok(())
}
