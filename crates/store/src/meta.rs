//! `meta`: the marks an install keeps, by name

use rusqlite::ffi;

use crate::error::StoreError;
use crate::tx::{Read, Write};

/// Every way a stub fails
fn not_yet() -> StoreError {
    StoreError::Sql {
        code: ffi::SQLITE_ERROR,
    }
}

impl Read<'_> {
    /// The text kept under `key`, as it is stored: none where there is no row, or none in it
    pub fn meta(&self, key: &str) -> Result<Option<String>, StoreError> {
        drop(key);
        Err(not_yet())
    }
}

impl Write<'_> {
    /// Keeps `value` under `key` as it is; none takes the row away
    pub fn meta_set(&self, key: &str, value: Option<&str>) -> Result<(), StoreError> {
        drop((key, value));
        Err(not_yet())
    }

    /// Keeps `value` under `key`, sealed with the current key; none takes the row away
    pub fn meta_sealed_set(&self, key: &str, value: Option<&str>) -> Result<(), StoreError> {
        drop((key, value));
        Err(not_yet())
    }
}
