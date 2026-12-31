//! The tables, the final text of 0.4.2's schema, and what a database lacks or has besides

use std::fmt;

use rusqlite::Connection;
use rusqlite::ffi;

use crate::error::{Missing, StoreError};

/// The schema version of 0.4.2, the only one opened
pub const VERSION: i64 = 78;

/// A version number, X.Y.Z
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    major: u32,
    minor: u32,
    patch: u32,
}

impl Version {
    /// The first version that says a folder is settled
    pub const FIRST: Self = Self::new(0, 4, 2);

    pub const fn new(major: u32, minor: u32, patch: u32) -> Self {
        Self {
            major,
            minor,
            patch,
        }
    }

    /// X.Y.Z, each of one to nine ASCII digits, and nothing else
    pub fn parse(_text: &str) -> Option<Self> {
        None
    }
}

impl fmt::Display for Version {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}.{}.{}", self.major, self.minor, self.patch)
    }
}

/// Who asks about a database: a phone also asks that nothing is lacking
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Strictness {
    Server,
    Phone,
}

/// How a database's tables, indexes, triggers and views differ from a new one's. The names are the schema's own:
/// what the database calls anything else is only counted
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Foreign {
    /// Objects a new database has none of
    pub added: u64,
    /// Objects of a new database's names that are written another way
    pub changed: Vec<&'static str>,
    /// Objects a new database has and this one has not: asked for on a phone alone
    pub lacking: Vec<&'static str>,
}

/// The stub's answer
fn not_yet() -> StoreError {
    StoreError::Sql {
        code: ffi::SQLITE_ERROR,
    }
}

/// What a CREATE statement makes, however it is written
pub fn layout(_sql: &[u8]) -> Vec<u8> {
    Vec::new()
}

/// Makes a new install's database in `db`, which is empty, in one transaction
pub fn create(_db: &Connection, _now: i64, _by: &Version) -> Result<(), StoreError> {
    Err(not_yet())
}

/// The first table or column of the schema that `db` lacks. Writes nothing
pub fn missing(_db: &Connection) -> Result<Option<Missing>, StoreError> {
    Err(not_yet())
}

/// What `db` has that a new database lacks, or has written another way. Writes nothing
pub fn foreign(_db: &Connection, _how: Strictness) -> Result<Option<Foreign>, StoreError> {
    Err(not_yet())
}
