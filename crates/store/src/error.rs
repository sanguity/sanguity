//! Why the store refused or failed, with no path, name, row or message of SQLite's in it

use std::fmt;
use std::io::ErrorKind;

use rusqlite::ffi::{self, ErrorCode};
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
    /// The folder changed while it was looked at, or who has it did: the caller tries again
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
    /// The database keeps its text in another encoding than UTF-8, which is all that Sanguity writes
    OtherEncoding,
    /// A table or a column is not there
    Missing(Missing),
    /// This many connected sources are not disconnected
    ConnectedSources(u64),
    /// This many profile folders hold files, and the database, if there is one, never made them
    UnknownFolders(u64),
    /// There is no database, and a `-wal` or a `-journal` of one is left
    Leftover,
    /// Something is sealed, and there is no key
    NoKey,
    /// Something is sealed with another key
    OtherKey,
    /// Passwords or recovery codes are hashed with a pepper that is not there
    NoPepper,
    /// The folder can't be written to
    CannotWrite,
    /// A phone receiver's database from before encryption, with changes beside it in a `-wal`: 0.4.2 takes them in
    PlainReceiver,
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
    /// A database that isn't ours was asked for longer than it is given
    TookTooLong,
    /// No room to write
    Full,
    /// The database can't be written to
    ReadOnly,
    /// The database is damaged, or isn't one
    Damaged,
    /// A backup's database keeps its text in another encoding than UTF-8, which is all that Sanguity writes
    Encoding,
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
    /// Whether it failed for want of room. SQLite's SQLITE_IOERR_WRITE (778) and SQLITE_IOERR_SHMSIZE (4874) can
    /// be that too, but can't be told from a real fault, so they are not taken as it
    pub fn is_full(&self) -> bool {
        matches!(
            self,
            Self::Full
                | Self::Io(ErrorKind::StorageFull | ErrorKind::QuotaExceeded)
                | Self::Vault(VaultError::Io(
                    ErrorKind::StorageFull | ErrorKind::QuotaExceeded
                ))
        )
    }
}

impl fmt::Display for StoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let said = match self {
            Self::Refused(_) => "the data folder is not opened",
            Self::Busy => "the database is in use",
            Self::TookTooLong => "the database took too long to be read",
            Self::Full => "there is no room to write",
            Self::ReadOnly => "the database can't be written to",
            Self::Damaged => "the database is damaged",
            Self::Encoding => "the database keeps its text in another encoding than UTF-8",
            Self::Constraint => "a row breaks a rule of its table",
            Self::Io(kind) => return write!(f, "reading or writing failed: {kind}"),
            Self::Vault(error) => return error.fmt(f),
            Self::Sql { code } => {
                return write!(f, "the database failed (SQLite's code {code})");
            }
            Self::Body { table, column } => {
                return write!(
                    f,
                    "a stored value isn't what its column holds ({table}.{column})"
                );
            }
        };
        f.write_str(said)
    }
}

impl std::error::Error for StoreError {}

/// SQLite's result code alone: its message, and the statement's text, can quote a value. A column that can't be read
/// is SQLITE_MISMATCH and no row SQLITE_NOTFOUND; a row's reader says `Body { table, column }` for a bad column
/// itself, and asks with `.optional()` where there may be no row
impl From<rusqlite::Error> for StoreError {
    fn from(error: rusqlite::Error) -> Self {
        let failure = match &error {
            rusqlite::Error::SqliteFailure(failure, _) => failure,
            rusqlite::Error::SqlInputError { error, .. } => error,
            rusqlite::Error::InvalidColumnType(..)
            | rusqlite::Error::FromSqlConversionFailure(..)
            | rusqlite::Error::IntegralValueOutOfRange(..)
            | rusqlite::Error::Utf8Error(..) => {
                return Self::Sql {
                    code: ffi::SQLITE_MISMATCH,
                };
            }
            rusqlite::Error::QueryReturnedNoRows => {
                return Self::Sql {
                    code: ffi::SQLITE_NOTFOUND,
                };
            }
            // rusqlite's other failures have no code: SQLite's for any error
            _ => {
                return Self::Sql {
                    code: ffi::SQLITE_ERROR,
                };
            }
        };
        match failure.code {
            ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked => Self::Busy,
            ErrorCode::DiskFull => Self::Full,
            ErrorCode::ReadOnly => Self::ReadOnly,
            ErrorCode::DatabaseCorrupt | ErrorCode::NotADatabase => Self::Damaged,
            ErrorCode::ConstraintViolation => Self::Constraint,
            // only a time that ran out interrupts a statement here
            ErrorCode::OperationInterrupted => Self::TookTooLong,
            _ => Self::Sql {
                code: failure.extended_code.get(),
            },
        }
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
