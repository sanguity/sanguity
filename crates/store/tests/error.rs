//! What an error of the store says: its kind, and nothing of a row, a path or SQLite's own words

use std::error::Error;
use std::io;
use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::Connection;
use store::error::{Refusal, StoreError};
use vault::error::VaultError;

type Done = Result<(), Box<dyn Error>>;

/// A database file of the test's own, not there yet
fn database(name: &str) -> io::Result<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    if folder.exists() {
        std::fs::remove_dir_all(&folder)?;
    }
    std::fs::create_dir_all(&folder)?;
    Ok(folder.join("made.db"))
}

/// The store's error for a statement that SQLite refuses, after SQLite's own words for it are seen to say `told`
fn refused(db: &Connection, sql: &str, told: &str) -> Result<StoreError, Box<dyn Error>> {
    let error = db.execute_batch(sql).err().ok_or("nothing refused")?;
    assert!(error.to_string().contains(told), "{error}");
    Ok(error.into())
}

/// Neither way of showing it has the text, and it holds no other error
fn says_nothing_of(error: &StoreError, text: &str) {
    for shown in [format!("{error}"), format!("{error:?}")] {
        assert!(!shown.contains(text), "{shown}");
    }
    assert!(error.source().is_none());
}

#[test]
fn an_error_says_no_value() -> Done {
    let db = Connection::open_in_memory()?;
    db.execute_batch(
        "CREATE TABLE t (v TEXT UNIQUE);
         INSERT INTO t VALUES ('SECRET-VALUE');
         CREATE TRIGGER quoting BEFORE DELETE ON t BEGIN SELECT RAISE(ABORT, 'SECRET-VALUE'); END;",
    )?;
    let error = refused(&db, "DELETE FROM t", "SECRET-VALUE")?;
    assert_eq!(error, StoreError::Constraint);
    says_nothing_of(&error, "SECRET-VALUE");
    let error = refused(&db, "INSERT INTO t SELECT v FROM t", "UNIQUE")?;
    assert_eq!(error, StoreError::Constraint);
    // a statement that names what isn't there is quoted back, whole
    let error = db
        .prepare("SELECT 'SECRET-VALUE', nowhere FROM t")
        .err()
        .ok_or("nothing refused")?;
    assert!(error.to_string().contains("SECRET-VALUE"), "{error}");
    let error = StoreError::from(error);
    assert_eq!(error, StoreError::Sql { code: 1 });
    says_nothing_of(&error, "SECRET-VALUE");
    // the form that carries the statement gives its code too, whatever it is
    let error = StoreError::from(rusqlite::Error::SqlInputError {
        error: rusqlite::ffi::Error::new(rusqlite::ffi::SQLITE_CORRUPT),
        msg: "SECRET-VALUE".to_owned(),
        sql: "SECRET-VALUE".to_owned(),
        offset: 0,
    });
    assert_eq!(error, StoreError::Damaged);
    says_nothing_of(&error, "SECRET-VALUE");
    // a failure SQLite has no code for
    let error = rusqlite::Error::InvalidParameterName("SECRET-VALUE".to_owned());
    assert_eq!(StoreError::from(error), StoreError::Sql { code: 1 });
    Ok(())
}

#[test]
fn a_value_that_cant_be_read_is_a_mismatch_and_no_row_is_not_found() -> Done {
    let db = Connection::open_in_memory()?;
    db.execute_batch("CREATE TABLE t (v TEXT); INSERT INTO t VALUES ('SECRET-VALUE')")?;
    let wrong_type = db
        .query_row("SELECT v FROM t", [], |row| row.get::<_, i64>(0))
        .err()
        .ok_or("nothing refused")?;
    let not_utf8 = db
        .query_row("SELECT CAST(x'ff' AS TEXT)", [], |row| {
            row.get::<_, String>(0)
        })
        .err()
        .ok_or("nothing refused")?;
    let out_of_range = db
        .query_row("SELECT 1000", [], |row| row.get::<_, u8>(0))
        .err()
        .ok_or("nothing refused")?;
    let unconverted = rusqlite::Error::FromSqlConversionFailure(
        0,
        rusqlite::types::Type::Text,
        Box::new(io::Error::other("SECRET-VALUE")),
    );
    for error in [wrong_type, not_utf8, out_of_range, unconverted] {
        let shown = format!("{error:?}");
        let error = StoreError::from(error);
        // SQLITE_MISMATCH
        assert_eq!(error, StoreError::Sql { code: 20 }, "{shown}");
        says_nothing_of(&error, "SECRET-VALUE");
    }
    let no_row = db
        .query_row("SELECT v FROM t WHERE 0", [], |row| row.get::<_, String>(0))
        .err()
        .ok_or("nothing refused")?;
    // SQLITE_NOTFOUND
    assert_eq!(StoreError::from(no_row), StoreError::Sql { code: 12 });
    Ok(())
}

#[test]
fn want_of_room_is_full_however_it_was_met() {
    for kind in [io::ErrorKind::StorageFull, io::ErrorKind::QuotaExceeded] {
        assert!(StoreError::Io(kind).is_full());
        assert!(StoreError::Vault(VaultError::Io(kind)).is_full());
    }
    assert!(StoreError::Full.is_full());
    for other in [
        StoreError::Io(io::ErrorKind::PermissionDenied),
        StoreError::Vault(VaultError::Io(io::ErrorKind::NotFound)),
        StoreError::Vault(VaultError::TooLarge),
        StoreError::Busy,
        // SQLITE_IOERR_SHMSIZE and SQLITE_IOERR_WRITE, which a fault gives too
        StoreError::Sql { code: 4874 },
        StoreError::Sql { code: 778 },
    ] {
        assert!(!other.is_full(), "{other:?}");
    }
}

#[test]
fn each_of_sqlites_failures_has_its_kind() -> Done {
    let path = database("kinds")?;
    let db = Connection::open(&path)?;
    db.execute_batch("CREATE TABLE t (v TEXT)")?;

    let other = Connection::open(&path)?;
    other.busy_timeout(Duration::ZERO)?;
    db.execute_batch("BEGIN IMMEDIATE")?;
    assert_eq!(
        refused(&other, "BEGIN IMMEDIATE", "locked")?,
        StoreError::Busy
    );
    db.execute_batch("ROLLBACK")?;

    db.execute_batch("PRAGMA max_page_count=2")?;
    assert_eq!(
        refused(
            &db,
            "INSERT INTO t VALUES (zeroblob(100000))",
            "database or disk is full"
        )?,
        StoreError::Full
    );

    db.execute_batch("PRAGMA query_only=ON")?;
    assert_eq!(
        refused(&db, "INSERT INTO t VALUES (1)", "readonly")?,
        StoreError::ReadOnly
    );

    let other_file = database("not_a_database")?;
    std::fs::write(&other_file, "made up, and no database ".repeat(100))?;
    let none = Connection::open(&other_file)?;
    assert_eq!(
        refused(&none, "SELECT * FROM sqlite_master", "not a database")?,
        StoreError::Damaged
    );

    // a table dropped while it is being read: SQLITE_LOCKED
    let reading = Connection::open_in_memory()?;
    reading.execute_batch("CREATE TABLE t (v TEXT); INSERT INTO t VALUES ('made up')")?;
    let mut statement = reading.prepare("SELECT v FROM t")?;
    let mut rows = statement.query([])?;
    assert!(rows.next()?.is_some());
    assert_eq!(
        refused(&reading, "DROP TABLE t", "locked")?,
        StoreError::Busy
    );

    // a table whose first page is overwritten: SQLITE_CORRUPT
    let damaged = database("damaged")?;
    Connection::open(&damaged)?.execute_batch("PRAGMA page_size=512; CREATE TABLE t (v TEXT)")?;
    let mut bytes = std::fs::read(&damaged)?;
    bytes.get_mut(512..1024).ok_or("one page only")?.fill(0xff);
    std::fs::write(&damaged, bytes)?;
    let damaged = Connection::open(&damaged)?;
    assert_eq!(
        refused(&damaged, "SELECT * FROM t", "malformed")?,
        StoreError::Damaged
    );

    // a code with more than its first byte is kept whole: SQLITE_ERROR_MISSING_COLLSEQ
    let none = Connection::open_in_memory()?;
    assert_eq!(
        refused(&none, "SELECT 'a' = 'b' COLLATE nowhere", "collation")?,
        StoreError::Sql { code: 257 }
    );

    // any other keeps its extended code: here SQLITE_CANTOPEN
    let error = Connection::open(path.join("not/there.db"))
        .err()
        .ok_or("opened")?;
    assert_eq!(StoreError::from(error), StoreError::Sql { code: 14 });
    Ok(())
}

#[test]
fn other_failures_keep_their_kind() {
    let error = io::Error::new(io::ErrorKind::PermissionDenied, "SECRET-VALUE");
    let error = StoreError::from(error);
    assert_eq!(error, StoreError::Io(io::ErrorKind::PermissionDenied));
    says_nothing_of(&error, "SECRET-VALUE");
    assert_eq!(
        StoreError::from(VaultError::UnknownKey),
        StoreError::Vault(VaultError::UnknownKey)
    );
    assert_eq!(
        StoreError::from(Refusal::Newer(79)),
        StoreError::Refused(Refusal::Newer(79))
    );
    assert_eq!(
        StoreError::Io(io::ErrorKind::NotFound).to_string(),
        "reading or writing failed: entity not found"
    );
    assert_eq!(
        StoreError::Vault(VaultError::NoKeyFile).to_string(),
        "there is no key file"
    );
    assert_eq!(
        StoreError::Sql { code: 14 }.to_string(),
        "the database failed (SQLite's code 14)"
    );
    for (error, said) in [
        (
            StoreError::Refused(Refusal::NoKey),
            "the data folder is not opened",
        ),
        (StoreError::Busy, "the database is in use"),
        (StoreError::Full, "there is no room to write"),
        (StoreError::ReadOnly, "the database can't be written to"),
        (StoreError::Damaged, "the database is damaged"),
        (StoreError::Constraint, "a row breaks a rule of its table"),
    ] {
        assert_eq!(error.to_string(), said);
    }
    assert_eq!(
        StoreError::Body {
            table: "events",
            column: "body"
        }
        .to_string(),
        "a stored value isn't what its column holds (events.body)"
    );
}
