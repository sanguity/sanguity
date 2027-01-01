//! Backups: made, listed, checked and tidied, in the form 0.4.2 writes them: a gzipped tar of the database, the
//! profiles' folders, the build, the recognition languages, the server's own files and the receiver's, and last
//! `manifest.json` with the SHA-256 of each and a seal over the whole.

use std::fmt;
use std::io::ErrorKind;

use pycompat::date::Date;

use crate::error::StoreError;

pub mod check;
pub mod create;
pub mod manifest;
pub mod names;
pub mod read;
mod receiver;

/// The ordinal of 1970-01-01, as Python counts days
const EPOCH: i64 = 719_163;

/// What a backup says of who made it. Asked apart from its seal: a seal doesn't stand in for a mark
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum Origin {
    /// Its mark holds: Sanguity made it as a backup
    Made,
    /// It has no mark, as one made before 0.5.0 or one whose mark was taken out; or it is read with a phone's limits
    #[default]
    Unconfirmed,
    /// Its mark doesn't hold or can't be read: refused, as a broken seal is
    Changed,
}

/// What is said of an [`Origin::Unconfirmed`] backup before the yes to restoring it
pub const UNCONFIRMED: &str = "Sanguity can't confirm that it made this backup. That's normal for one made by a \
    version before 0.5.0. It can also mean that somebody else made or changed it. Restore it only if you made it \
    yourself and kept it where nobody else could change it.";

/// The moment something is done: the server's clock, in seconds since 1970 UTC, and how far its zone is ahead of UTC.
/// A backup's name and `created` are the zone's time, as 0.4.2 writes them
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Now {
    pub at: i64,
    pub offset: i32,
}

impl Now {
    /// The moment a day, by its ordinal, and a time of day on a clock `offset` seconds ahead of UTC name
    pub(crate) fn from_wall(ordinal: i64, [hour, minute, second]: [i64; 3], offset: i32) -> i64 {
        (ordinal - EPOCH) * 86_400 + hour * 3600 + minute * 60 + second - i64::from(offset)
    }

    /// The day and the time of day on the zone's clock, as `YYYY-MM-DD` and the hour, minute and second; none past
    /// the years a date has
    pub(crate) fn wall(&self) -> Option<(String, [i64; 3])> {
        let wall = self.at.checked_add(i64::from(self.offset))?;
        let date = Date::from_ordinal(EPOCH.checked_add(wall.div_euclid(86_400))?)?;
        let second = wall.rem_euclid(86_400);
        Some((
            date.isoformat(),
            [second / 3600, second / 60 % 60, second % 60],
        ))
    }
}

/// How many files the database names that a backup lacks, by kind
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Lacks {
    pub photos: u64,
    pub cards: u64,
    pub uploads: u64,
    pub documents: u64,
    /// Files whose names are not text, which no backup can hold
    pub unnamed: u64,
}

/// What a backup doesn't hold of one slot of the receiver's, which it can't read, list or take within its limits
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Shortfall {
    /// Its database
    pub database: bool,
    /// Archived uploads
    pub uploads: u64,
    /// Folders that couldn't be listed
    pub folders: u64,
    /// Its database is taken, and was not counted: it was asked for too long. Only [`create`] says so
    ///
    /// [`create`]: create::create
    pub uncounted: bool,
}

/// The name of a member of a backup, to be shown to the person who asked and nowhere else: its `Debug` says only that
/// it is a name
#[derive(Clone, PartialEq, Eq)]
pub struct Shown(String);

impl Shown {
    pub(crate) fn new(name: &str) -> Self {
        Self(name.to_owned())
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Shown {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Shown")
    }
}

/// Which of a backup's limits it is over
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Over {
    Members,
    Unpacked,
    Member,
    Manifest,
}

/// Why a backup was not made, read or tidied. It holds no path, name or text but a [`Shown`]
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BackupError {
    Store(StoreError),
    /// The file can't be read as a gzipped tar
    Unreadable(ErrorKind),
    /// It has no `manifest.json`
    NotABackup,
    /// Its manifest is of another format
    Format,
    /// Its manifest isn't one Sanguity writes
    OddManifest,
    /// A member Sanguity never puts in: a link, a device, or a name it never gives
    Unexpected(Shown),
    /// A member whose name is not text, as a file's name on a disk can be
    NotText(Shown),
    /// A member that is there twice
    Twice(Shown),
    /// A member the manifest doesn't list
    Unlisted(Shown),
    /// A file the manifest lists that is not there
    Missing(Shown),
    /// A member that doesn't match its checksum
    Changed(Shown),
    NoDatabase,
    /// It carries no seal
    Unsealed,
    /// Its seal can't be read
    SealBroken,
    /// Sealed with a key this install doesn't have
    OtherKey,
    /// The manifest doesn't match its seal
    SealMismatch,
    TooLarge(Over),
    /// There is more in the archive after its end
    Trailing,
}

impl BackupError {
    /// Whether it failed for want of room
    pub fn is_full(&self) -> bool {
        match self {
            Self::Store(error) => error.is_full(),
            _ => false,
        }
    }
}

impl fmt::Display for BackupError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Store(error) => error.fmt(f),
            _ => f.write_str("the backup was refused"),
        }
    }
}

impl std::error::Error for BackupError {}

impl From<StoreError> for BackupError {
    fn from(error: StoreError) -> Self {
        Self::Store(error)
    }
}

impl From<std::io::Error> for BackupError {
    fn from(error: std::io::Error) -> Self {
        Self::Store(error.into())
    }
}

#[cfg(test)]
#[path = "../../tests/unit/backup_hooks.rs"]
mod hooks;
