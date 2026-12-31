//! `meta`: read and written as 0.4.2 keeps it

use std::error::Error;
use std::fs::{self, File};
use std::path::{Path, PathBuf};

use flate2::read::GzDecoder;
use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use tar::Archive;
use vault::key::Keyring;
use vault::seal::open_field;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const AT: i64 = 1_794_744_000;

/// An empty folder of `test`'s own
fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR")).join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

fn recorded() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded")
}

fn keys() -> Made<Keyring> {
    Ok(Keyring::parse(&fs::read(recorded().join("key"))?)?)
}

fn open(data: &Path) -> Made<Store> {
    let passed = enter(data, Some(&keys()?)).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        keys()?,
        Options::server(AT, Version::FIRST),
    )?)
}

fn write(store: &Store, key: &str, value: Option<&str>) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_set(key, value),
    )?;
    Ok(())
}

/// Each row of `meta`, as it is stored
fn rows(data: &Path) -> Made<Vec<(String, String)>> {
    let db = Connection::open(data.join("sanguity.db"))?;
    let mut statement = db.prepare("SELECT k, quote(v) FROM meta ORDER BY k, rowid")?;
    let rows = statement.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?;
    Ok(rows.collect::<Result<_, _>>()?)
}

#[test]
fn meta_marks_are_kept() -> Done {
    let data = scratch("meta_marks")?;
    let archive = File::open(recorded().join("full/folder.tar.gz"))?;
    let out = data.join("out");
    Archive::new(GzDecoder::new(archive)).unpack(&out)?;
    let data = out.join("data");
    fs::copy(recorded().join("key"), data.join("data_key"))?;
    // one that 0.4.2 tried and left
    Connection::open(data.join("sanguity.db"))?.execute(
        "INSERT INTO meta(k, v) VALUES('milestones_waiting', 'made up')",
        [],
    )?;
    let before = rows(&data)?;
    assert!(before.len() > 20, "{}", before.len());
    let store = open(&data)?;
    write(&store, "made.up", Some("1"))?;
    write(&store, "made.up", None)?;
    for (key, _) in &before {
        store.read(|read| read.meta(key))?;
    }
    drop(store);
    assert_eq!(rows(&data)?, before);
    Ok(())
}

#[test]
fn set_and_taken_away() -> Done {
    let data = scratch("meta_set")?;
    let store = open(&data)?;
    let get = |key: &str| store.read(|read| read.meta(key));
    assert_eq!(get("made.up")?, None);
    write(&store, "made.up", Some("one"))?;
    write(&store, "made.up", Some("two ü"))?;
    assert_eq!(get("made.up")?.as_deref(), Some("two ü"));
    let held = rows(&data)?;
    let named = held.iter().filter(|(key, _)| key == "made.up").count();
    assert_eq!(named, 1);
    write(&store, "made.up", None)?;
    assert_eq!(get("made.up")?, None);
    assert!(rows(&data)?.iter().all(|(key, _)| key != "made.up"));
    Ok(())
}

#[test]
fn a_sealed_value_is_stored_sealed_with_the_current_key() -> Done {
    let data = scratch("meta_sealed")?;
    let store = open(&data)?;
    let set = |value: Option<&str>| {
        store.write(
            |_| Ok::<_, StoreError>(()),
            |write| write.meta_sealed_set("made.up", value),
        )
    };
    set(Some("made-up secret"))?;
    let stored = store.read(|read| read.meta("made.up"))?.ok_or("no row")?;
    assert!(stored.starts_with("enc:1:"));
    assert!(!stored.contains("secret"));
    assert_eq!(open_field(&keys()?, &stored)?, "made-up secret");
    set(None)?;
    assert_eq!(store.read(|read| read.meta("made.up"))?, None);
    Ok(())
}

#[test]
fn a_value_of_the_wrong_type_is_an_error_and_no_row_is_none() -> Done {
    let data = scratch("meta_type")?;
    let store = open(&data)?;
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute(
        "INSERT INTO meta(k, v) VALUES('blob', x'00ff'), ('text', CAST(x'ff' AS TEXT)), ('none', NULL)",
        [],
    )?;
    let get = |key: &str| store.read(|read| read.meta(key));
    let body = StoreError::Body {
        table: "meta",
        column: "v",
    };
    assert_eq!(get("blob"), Err(body.clone()));
    assert_eq!(get("text"), Err(body));
    assert_eq!(get("none")?, None);
    assert_eq!(get("absent")?, None);
    Ok(())
}

/// Adds a row the index of the names does not get, as damage on a phone does
fn add_past_the_index(data: &Path, key: &str, value: &str) -> Done {
    let open = || -> Made<Connection> {
        let db = Connection::open(data.join("sanguity.db"))?;
        db.execute_batch("PRAGMA writable_schema=ON")?;
        Ok(db)
    };
    let schema = "SELECT sql FROM sqlite_master WHERE name = 'meta'";
    let (table, root): (String, i64) = {
        let db = open()?;
        let table = db.query_row(schema, [], |row| row.get(0))?;
        let root = "SELECT rootpage FROM sqlite_master WHERE name = 'sqlite_autoindex_meta_1'";
        let root = db.query_row(root, [], |row| row.get(0))?;
        db.execute_batch(
            "DELETE FROM sqlite_master WHERE name = 'sqlite_autoindex_meta_1';
             UPDATE sqlite_master SET sql = 'CREATE TABLE meta(k TEXT, v TEXT)' WHERE name = 'meta'",
        )?;
        (table, root)
    };
    open()?.execute("INSERT INTO meta(k, v) VALUES(?1, ?2)", [key, value])?;
    let db = open()?;
    db.execute(
        "UPDATE sqlite_master SET sql = ?1 WHERE name = 'meta'",
        [table],
    )?;
    db.execute(
        "INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql)
         VALUES('index', 'sqlite_autoindex_meta_1', 'meta', ?1, NULL)",
        [root],
    )?;
    Ok(())
}

#[test]
fn a_row_the_index_lacks_is_read_and_never_doubled() -> Done {
    let data = scratch("meta_index")?;
    drop(open(&data)?);
    add_past_the_index(&data, "made.up", "1")?;
    let store = open(&data)?;
    let get = || store.read(|read| read.meta("made.up"));
    let held = || -> Made<i64> {
        let count = "SELECT COUNT(*) FROM meta NOT INDEXED WHERE k = 'made.up'";
        Ok(Connection::open(data.join("sanguity.db"))?.query_row(count, [], |row| row.get(0))?)
    };
    assert_eq!(get()?.as_deref(), Some("1"));
    write(&store, "made.up", Some("2"))?;
    assert_eq!(get()?.as_deref(), Some("2"));
    assert_eq!(held()?, 1);
    // it can't be taken from an index it is not in: said as damage, and nothing half done
    assert_eq!(write(&store, "made.up", None), Err(StoreError::Damaged));
    assert_eq!(get()?.as_deref(), Some("2"));
    assert_eq!(held()?, 1);
    Ok(())
}
