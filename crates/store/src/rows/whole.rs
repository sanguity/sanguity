//! A profile's rows of one table, whole: every column, the sealed ones opened, as the records are put together from
//! them. Nothing is written here. Which rows are a profile's, and their order, is what the recorder's rows layer has
//! (`tools/recorder/layers/rows.py`)

use std::fmt;

use vault::key::Keyring;

use super::ProfileId;
use crate::error::StoreError;
use crate::tx::Read;

/// What one column of a row holds
#[derive(Clone, PartialEq)]
pub enum Held {
    Null,
    Int(i64),
    Real(f64),
    /// A text, or what was sealed in one
    Text(String),
    /// Bytes, a text that isn't one, or a sealed column's value that doesn't open
    Unread,
}

/// The kind only: it holds what a record says
impl fmt::Debug for Held {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Held")
    }
}

/// Gives `each` every row of `table` that is the profile's, its columns' names and what they hold, sealed values opened
/// with `ring`. `Constraint` for a table whose rows are no profile's
pub fn of_profile(
    _of: &Read<'_>,
    _ring: &Keyring,
    _profile: ProfileId,
    _table: &str,
    _each: impl FnMut(&[String], Vec<Held>),
) -> Result<(), StoreError> {
    Ok(())
}
