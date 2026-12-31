//! What the tests of the accounts' and the install's rows share: stores of their own, and the recorded values

use std::error::Error;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use flate2::read::GzDecoder;
use pycompat::json::{self, Value};
use rusqlite::types::Value as Cell;
use rusqlite::{Connection, params};
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use store::sealed::Unread;
use store::tx::{Read, Write};
use vault::key::Keyring;
use vault::seal::open_field;

pub type Done = Result<(), Box<dyn Error>>;
pub type Made<T> = Result<T, Box<dyn Error>>;

pub fn manifest() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

pub fn keys() -> Made<Keyring> {
    let key = fs::read(manifest().join("tests/data/recorded/key"))?;
    Ok(Keyring::parse(&key)?)
}

pub fn parsed(text: &str) -> Made<Value> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

fn folder(test: &str) -> io::Result<PathBuf> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("kit")
        .join(format!("{test}-{}", std::process::id()));
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    Ok(data)
}

fn open(data: &Path) -> Made<(Store, Connection)> {
    let ring = keys()?;
    let passed = enter(data, Some(&ring)).map_err(StoreError::from)?;
    let store = Store::open(passed, ring, Options::server(0, Version::FIRST))?;
    Ok((store, Connection::open(data.join("sanguity.db"))?))
}

/// A new store with two profiles and two accounts, and another program's connection to it
pub fn new_store(test: &str) -> Made<(PathBuf, Store, Connection)> {
    let data = folder(test)?;
    let (store, other) = open(&data)?;
    other.execute_batch(
        "PRAGMA foreign_keys = ON;
         INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
         INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0);",
    )?;
    Ok((data, store, other))
}

/// The recorded folder with a row in every table, its connections disconnected so that it is let in
pub fn recorded_store(test: &str) -> Made<(Store, Connection)> {
    let data = folder(test)?;
    let archive = fs::File::open(manifest().join("tests/data/recorded/full/folder.tar.gz"))?;
    let mut archive = tar::Archive::new(GzDecoder::new(archive));
    let mut found = false;
    for member in archive.entries()? {
        let mut member = member?;
        if member.path()?.as_ref() == Path::new("data/sanguity.db") {
            io::copy(
                &mut member,
                &mut fs::File::create(data.join("sanguity.db"))?,
            )?;
            found = true;
        }
    }
    assert!(found);
    Connection::open(data.join("sanguity.db"))?
        .execute("UPDATE connections SET state = 'disconnected'", [])?;
    open(&data)
}

pub fn write<T>(
    store: &Store,
    f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
}

pub fn read<T>(
    store: &Store,
    f: impl FnOnce(&Read<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    store.read(f)
}

pub fn count(db: &Connection, sql: &str) -> Made<i64> {
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

pub fn stored(db: &Connection, table: &str, column: &str, rowid: i64) -> Made<Cell> {
    let sql = format!("SELECT \"{column}\" FROM {table} WHERE rowid = ?1");
    Ok(db.query_row(&sql, [rowid], |row| row.get(0))?)
}

pub fn set(db: &Connection, table: &str, column: &str, rowid: i64, value: Cell) -> Done {
    let sql = format!("UPDATE {table} SET \"{column}\" = ?1 WHERE rowid = ?2");
    assert_eq!(db.execute(&sql, params![value, rowid])?, 1);
    Ok(())
}

/// The plaintext of what is stored there
pub fn opened(db: &Connection, table: &str, column: &str, rowid: i64) -> Made<String> {
    let Cell::Text(text) = stored(db, table, column, rowid)? else {
        return Err(format!("{table}.{column} holds no text").into());
    };
    Ok(open_field(&keys()?, &text)?)
}

/// Each value 0.4.2 stored in the column, as stored and opened
pub fn recorded(column: &str) -> Made<Vec<(String, String)>> {
    let full = fs::read_to_string(manifest().join("tests/data/recorded/full.json"))?;
    let Value::Object(full) = parsed(&full)? else {
        return Err("no object".into());
    };
    let Some(Value::Object(texts)) = full.get("texts") else {
        return Err("no texts".into());
    };
    let Some(Value::Object(of)) = texts.get(column) else {
        return Err(format!("{column} is not recorded").into());
    };
    let Some(Value::Array(values)) = of.get("values") else {
        return Err(format!("{column} has no values").into());
    };
    let mut found = Vec::new();
    for value in values {
        let Value::Object(value) = value else {
            return Err("no object".into());
        };
        let (Some(Value::Str(stored)), Some(Value::Str(text))) =
            (value.get("stored"), value.get("text"))
        else {
            return Err("no texts".into());
        };
        found.push((stored.clone(), text.clone()));
    }
    assert!(!found.is_empty(), "{column}");
    Ok(found)
}

pub type Why = fn(&Unread) -> bool;

/// What is not a value of a sealed column: cut short, never sealed, sealed with another key, no text, or nothing in it
pub fn spoilt() -> Vec<(Cell, Why)> {
    vec![
        (Cell::Text("enc:1:AAAA".to_owned()), |why| {
            *why == Unread::Damaged
        }),
        (Cell::Text("a secret in plain".to_owned()), |why| {
            *why == Unread::NotAsWritten
        }),
        (Cell::Text(format!("enc:1:{}", "A".repeat(64))), |why| {
            matches!(why, Unread::NoKey(_))
        }),
        (Cell::Blob(vec![0, 1, 2]), |why| *why == Unread::Damaged),
        (Cell::Text(String::new()), |why| {
            *why == Unread::NotAsWritten
        }),
    ]
}
