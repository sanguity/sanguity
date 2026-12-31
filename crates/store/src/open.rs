//! Connections to the database, and what each one is set to

use std::time::Duration;

use rusqlite::Connection;

use crate::error::StoreError;

/// The SQLite built into the crate
pub const SQLITE_VERSION: &str = "";

/// What every connection is set to before it is used: it waits `wait` for another's lock, holds rows to their
/// references and writes over what is deleted
pub fn every_connection(_db: &Connection, _wait: Duration) -> Result<(), StoreError> {
    Err(StoreError::Sql { code: 0 })
}
