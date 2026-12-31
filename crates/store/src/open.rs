//! The store: a data folder's database, opened, and what each connection to it is set to

use std::fmt;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::time::Duration;

use rusqlite::config::DbConfig;
use rusqlite::{Connection, OpenFlags, ffi};
use vault::key::Keyring;

use crate::error::StoreError;
use crate::files::Folder;
use crate::gate::Passed;
use crate::lock::{Claim, Lock};
use crate::schema::{Strictness, Version};
use crate::tx::{Pool, Read};

/// The SQLite built into the crate
pub const SQLITE_VERSION: &str = "3.55.0";

/// What every connection is set to before it is used: it waits `wait` for another's lock (at most `i32::MAX`
/// milliseconds, SQLite's longest), holds rows to their references and writes over what is deleted. An error where
/// either of the two isn't on afterwards, as inside a transaction, which leaves foreign keys as they were
pub(crate) fn every_connection(db: &Connection, wait: Duration) -> Result<(), StoreError> {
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

/// How a store's connections behave. What differs between a server and a phone is here, not in `cfg`
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Options {
    /// How long a read or a write waits for another's before it is `Busy`
    pub wait: Duration,
    /// What is saved is on the drive itself, not only in its cache (`db.whole_drive`)
    pub full_sync: bool,
    /// A phone removes nothing at a start by what the database says or lacks
    pub strict: Strictness,
    /// Connections that read, beside the one that writes: one at least
    pub readers: usize,
    /// The time a new database is marked as made at, in seconds
    pub now: i64,
    /// The version a new database says made it
    pub by: Version,
}

impl Options {
    pub fn server(now: i64, by: Version) -> Self {
        Self {
            wait: Duration::from_secs(10),
            full_sync: false,
            strict: Strictness::Server,
            readers: 4,
            now,
            by,
        }
    }

    pub fn phone(now: i64, by: Version) -> Self {
        Self {
            wait: Duration::from_secs(30),
            full_sync: true,
            strict: Strictness::Phone,
            readers: 1,
            ..Self::server(now, by)
        }
    }
}

/// A data folder's database, open. Its fields are dropped in this order: every connection is closed before the lock
/// is let go of
pub struct Store {
    pub(crate) writer: Pool,
    pub(crate) readers: Pool,
    pub(crate) keys: Keyring,
    pub(crate) folder: Folder,
    pub(crate) wait: Duration,
    _lock: Option<Lock>,
    _claim: Option<Claim>,
}

impl fmt::Debug for Store {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Store")
    }
}

/// Every way a stub fails
fn not_yet() -> StoreError {
    StoreError::Sql {
        code: ffi::SQLITE_ERROR,
    }
}

impl Store {
    /// Whether the start removed no folder of a deleted profile because the table of profiles is not whole
    pub fn sweep_held_back(&self) -> bool {
        false
    }

    /// Opens the folder that passed the gate
    pub fn open(passed: Passed, keys: Keyring, options: Options) -> Result<Store, StoreError> {
        drop((passed, keys, options));
        Err(not_yet())
    }

    /// The store for a command that runs beside the app
    pub fn beside(folder: &Path, keys: Keyring, options: Options) -> Result<Store, StoreError> {
        drop((folder, keys, options));
        Err(not_yet())
    }

    /// A temporary copy of the database as it is now
    pub fn copied(&self) -> Result<Copy, StoreError> {
        Err(not_yet())
    }
}

/// A temporary copy of the database, which goes as it is dropped
pub struct Copy {
    db: Connection,
}

impl fmt::Debug for Copy {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Copy")
    }
}

impl Copy {
    pub fn read<T, E: From<StoreError>>(
        &self,
        f: impl FnOnce(&Read<'_>) -> Result<T, E>,
    ) -> Result<T, E> {
        drop((f, &self.db));
        Err(not_yet().into())
    }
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

#[cfg(test)]
#[path = "../tests/unit/every_connection.rs"]
mod every;

#[cfg(test)]
#[path = "../tests/unit/store_open.rs"]
mod store;
