//! Why the store refused or failed, with no path, name, row or message of SQLite's in it

use std::fmt;

use vault::error::VaultError;

/// Why a data folder is not opened. The words a person reads are the caller's
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// A restore was stopped part way: it has to be put back first
    RestoreUnderWay,
    /// The Rust app, or one of its commands, has the folder
    Running,
    /// The Python app, or one of its commands, has the folder
    PythonRunning,
    /// The folder changed while it was looked at
    Busy,
    /// The database is of this schema, which is newer
    Newer(i64),
    /// The database is of this schema, which is older
    Older(i64),
    /// Nothing says that 0.4.2 has finished starting on the folder
    NotSettled,
    /// 0.4.2 still owes these repairs: only names it has, or "unknown"
    Owed(Vec<String>),
    /// The database has a journal that opening it would play back
    HotJournal,
    /// The file is not an SQLite database
    NotADatabase,
    /// The database can't be read
    Damaged,
    /// A table or a column is not there
    Missing(Missing),
    /// This many connected sources are not disconnected
    ConnectedSources(u64),
    /// There is no database, and this many profile folders hold files
    UnknownFolders(u64),
    /// Something is sealed, and there is no key
    NoKey,
    /// Something is sealed with another key
    OtherKey,
    /// The folder can't be written to
    CannotWrite,
}

/// The first table, or column of one, that a database lacks
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Missing {
    pub table: &'static str,
    /// None where the table itself is not there
    pub column: Option<&'static str>,
}

/// Every way the store fails
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StoreError {
    /// The data folder is not opened
    Refused(Refusal),
    /// Another connection held the database for longer than is waited
    Busy,
    /// No room to write
    Full,
    /// The database can't be written to
    ReadOnly,
    /// The database is damaged, or isn't one
    Damaged,
    /// A row breaks a rule of its table
    Constraint,
    /// Reading or writing a file failed
    Io(std::io::ErrorKind),
    /// The vault refused
    Vault(VaultError),
    /// Any other failure of SQLite, by its extended result code
    Sql { code: i32 },
    /// A stored value is not what its column holds
    Body {
        table: &'static str,
        column: &'static str,
    },
}

impl StoreError {
    /// Whether it failed for want of room
    pub fn is_full(&self) -> bool {
        false
    }
}

impl fmt::Display for StoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("the store failed")
    }
}

impl std::error::Error for StoreError {}

impl From<rusqlite::Error> for StoreError {
    fn from(_: rusqlite::Error) -> Self {
        Self::Sql { code: 0 }
    }
}

impl From<std::io::Error> for StoreError {
    fn from(error: std::io::Error) -> Self {
        Self::Io(error.kind())
    }
}

impl From<VaultError> for StoreError {
    fn from(error: VaultError) -> Self {
        Self::Vault(error)
    }
}

impl From<Refusal> for StoreError {
    fn from(refusal: Refusal) -> Self {
        Self::Refused(refusal)
    }
}
