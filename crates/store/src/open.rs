//! Connections to the database, and what each one is set to

use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::time::Duration;

use rusqlite::config::DbConfig;
use rusqlite::{Connection, OpenFlags, ffi};

use crate::error::StoreError;

/// The SQLite built into the crate
pub const SQLITE_VERSION: &str = "3.55.0";

/// What every connection is set to before it is used: it waits `wait` for another's lock (at most `i32::MAX`
/// milliseconds, SQLite's longest), holds rows to their references and writes over what is deleted. An error where
/// either of the two isn't on afterwards, as inside a transaction, which leaves foreign keys as they were.
/// Public for the tests alone: to be hidden once `Store` makes the connections
pub fn every_connection(db: &Connection, wait: Duration) -> Result<(), StoreError> {
    let longest = Duration::from_millis(u64::from(i32::MAX.unsigned_abs()));
    db.busy_timeout(wait.min(longest))?;
    for pragma in ["foreign_keys", "secure_delete"] {
        db.pragma_update(None, pragma, true)?;
        let held: i64 = db.pragma_query_value(None, pragma, |row| row.get(0))?;
        if held != 1 {
            return Err(StoreError::Sql {
                code: ffi::SQLITE_MISUSE,
            });
        }
    }
    Ok(())
}

/// How long the quiet open waits for another's lock on the database: under the folder's lock nobody holds one for long
const LOOK_WAIT: Duration = Duration::from_secs(1);

/// Opens the database at `path`, a full path with no link in it, to read it with nothing in the folder changed. Where
/// rows wait in its `-wal` (`wal_waits`): as the only one that has it, so that the index of the `-wal` is kept in
/// memory and `-shm` is neither read nor made, and with no checkpoint as it closes. Where none do: as a file nobody
/// changes, which makes no `-wal`. Nothing holds others to that: a command of 0.4.2 (`server.manage`) opens the
/// database without asking for `app.lock`, so the caller sees afterwards that the files are as they were. Neither may
/// be used on a database with a journal to play back
pub(crate) fn quiet(path: &Path, wal_waits: bool) -> Result<Connection, StoreError> {
    let flags = OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let db = if wal_waits {
        let db = Connection::open_with_flags(path, flags | OpenFlags::SQLITE_OPEN_READ_WRITE)?;
        db.set_db_config(DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, true)?;
        db.pragma_update(None, "locking_mode", "EXCLUSIVE")?;
        db
    } else {
        let flags = flags | OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_URI;
        Connection::open_with_flags(as_it_is(path), flags)?
    };
    every_connection(&db, LOOK_WAIT)?;
    db.pragma_update(None, "query_only", true)?;
    Ok(db)
}

/// `path` as an SQLite URI that says the file is not changed by anyone
fn as_it_is(path: &Path) -> String {
    let mut uri = String::from("file:");
    for &byte in path.as_os_str().as_bytes() {
        if byte.is_ascii_alphanumeric() || b"/-._~".contains(&byte) {
            uri.push(char::from(byte));
        } else {
            uri.push_str(&format!("%{byte:02X}"));
        }
    }
    uri.push_str("?mode=ro&immutable=1");
    uri
}

#[cfg(test)]
#[path = "../tests/unit/quiet_open.rs"]
mod tests;
