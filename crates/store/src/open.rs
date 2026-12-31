//! Connections to the database, and what each one is set to

use std::time::Duration;

use rusqlite::{Connection, ffi};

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
