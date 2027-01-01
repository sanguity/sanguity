//! Restore, in steps that either program can take up again: a stop at any of them leaves today's data, or a note that
//! this program and 0.4.2 both put it back from

use std::fmt;

use pycompat::json::{Int, Value};

use crate::backup::BackupError;
use crate::backup::check::Problem;
use crate::error::StoreError;
use crate::gate;
use crate::meta::opened_mark;
use crate::tx::Read;

pub mod access;
pub mod journal;
pub mod rollback;
pub mod swap;

/// Every step a restore, or the putting back of one, can be stopped at, by the names given to `files::reached`. A test
/// stops a process at each
#[cfg(test)]
pub(crate) const STEPS: &[&str] = &[
    // before anything of today's is touched
    "prepare_aside",
    "prepare_read",
    "prepare_asked",
    "prepare_ready",
    // the backup's in the place of today's
    "restore_begun",
    "restore_noted",
    "restore_locked",
    "restore_merged",
    "restore_moved",
    "restore_move_noted",
    "restore_looked",
    "restore_copied",
    "restore_copy_noted",
    "restore_copy_named",
    "restore_writing",
    "restore_written",
    "restore_files",
    "restore_in_place",
    "restore_open",
    "restore_saved",
    "restore_served",
    "restore_handed",
    "restore_done",
    "restore_over",
    // putting back
    "back_begun",
    "back_cleared",
    "back_copied",
    "back_named",
    "back_set_aside",
    "back_moved",
    "back_receiver",
    "back_swept",
    "back_emptied",
    "back_over",
];

/// What one note of cycle records says
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub enum Noted {
    /// There is none
    #[default]
    Nothing,
    /// The profiles it names, by number
    Profiles(Vec<i64>),
    /// It can't be read: which profiles isn't known
    Unread,
}

/// What a folder's notes say is still to be done with cycle records: those of the profiles named are to be deleted, and
/// the uploads that hold them written again without. The store does neither and leaves the notes
#[must_use]
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Owed {
    /// `cycle_restored`: a restore brought back records of these that today's tracking doesn't keep
    pub cycle_restored: Noted,
    /// `cycle_owed`: a deletion was asked for these and isn't done
    pub cycle_owed: Noted,
}

/// What is still to be done, for a start to act on
pub fn owed(read: &Read<'_>) -> Result<Owed, StoreError> {
    Ok(Owed {
        cycle_restored: noted(read, access::CYCLE_NOTE)?,
        cycle_owed: noted(read, CYCLE_OWED)?,
    })
}

const CYCLE_OWED: &str = "cycle_owed";

/// A note's profiles: a list of their numbers, or an object by them (`cycle_tracking._owed_in`, `_pids`)
fn noted(read: &Read<'_>, name: &str) -> Result<Noted, StoreError> {
    let stored = match read.meta(name) {
        Ok(Some(stored)) if !stored.is_empty() => stored,
        Ok(_) => return Ok(Noted::Nothing),
        // one that is no text
        Err(StoreError::Body { .. }) => return Ok(Noted::Unread),
        Err(error) => return Err(error),
    };
    let Ok(text) = opened_mark(read.keys, &stored) else {
        return Ok(Noted::Unread);
    };
    let numbers: Option<Vec<i64>> = match gate::parse(&text) {
        Some(Value::Array(list)) => list.iter().map(number).collect(),
        Some(Value::Object(by)) => by.keys().map(|key| key.as_str().parse().ok()).collect(),
        _ => None,
    };
    Ok(match numbers {
        None => Noted::Unread,
        Some(numbers) if numbers.is_empty() => Noted::Nothing,
        Some(mut numbers) => {
            numbers.sort_unstable();
            numbers.dedup();
            Noted::Profiles(numbers)
        }
    })
}

fn number(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(number)) => Some(*number),
        Value::Str(number) => number.as_str().parse().ok(),
        _ => None,
    }
}

/// Why a restore was refused or failed. It holds no path, record or text but a backup's `Shown` names
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RestoreError {
    Backup(BackupError),
    Store(StoreError),
    /// Sanguity can't confirm that it made the backup, and the caller didn't say that the person was told
    /// ([`swap::Prepared::told`]). Nothing was changed
    Unconfirmed,
    /// Going back from an update takes only a backup that Sanguity can confirm it made, whatever the person was told.
    /// Nothing was changed
    UnconfirmedBack,
    /// Something is wrong with the backup, as a check says it. Nothing was changed
    Wrong(Problem),
    /// Today's database has rows that can't be kept: a value Sanguity never writes, one too long, or one that points at
    /// nothing. Nothing was changed
    TodaysRows,
    /// Today's database keeps its text in another encoding than Sanguity's, and nothing of it can be brought into the
    /// backup's. Nothing was changed
    TodaysEncoding,
    /// Today's database couldn't be read for this: another is writing to it, the disk is full or fails, or it took too
    /// long. Nothing was changed
    TodaysDatabase(StoreError),
    /// Today's database is not what it was when the restore was made ready, in what would be kept. Nothing was changed
    TodaysChanged,
    /// These of today's are on a file system of their own, as a mounted folder is, and can't be moved. Nothing was changed
    OwnFileSystem(Vec<&'static str>),
    /// Going back from an update needs the database that has the update under way. Nothing was changed
    NothingToGoBackFrom,
    /// Today's database doesn't have the update that this backup was made for under way, nor as its newest, stuck.
    /// Nothing was changed
    NotUnderWayToday,
    /// Today's database is missing, damaged, empty or another install's, so nothing says that the update is under way.
    /// Nothing was changed
    NoDatabaseToday,
    /// There is a note of a restore under way that can't be read as one: nothing says what to put back
    Unreadable,
    /// The folder today's data was moved to is not there any more, or not with the database or the profiles in it that
    /// were moved. These were moved there and are nowhere to be found, by their names in the data folder
    AsideGone(Vec<&'static str>),
    /// These are in the data folder and in the folder beside, and neither is known to be whole. Neither was touched
    Split(Vec<&'static str>),
    /// 0.4.2 was handing the watch receiver its data: the receiver's folder is needed to take it back
    /// ([`journal::put_back_with`])
    Staged,
    /// The restore failed for this, and today's data couldn't all be put back: the note is still there, and
    /// [`journal::put_back`] goes on once what is wrong is put right
    NotPutBack(Box<RestoreError>),
    /// The restore failed for this, and today's data was put back but for these, which are nowhere to be found any more
    PutBackWithout(Box<RestoreError>, Vec<&'static str>),
    /// The backup's data is in place, and this kept the restore from being finished: the note is still there, and
    /// [`journal::put_back`] goes back
    NotFinished(Box<RestoreError>),
}

impl RestoreError {
    /// Whether it failed for want of room
    pub fn is_full(&self) -> bool {
        match self {
            Self::Backup(error) => error.is_full(),
            Self::Store(error) | Self::TodaysDatabase(error) => error.is_full(),
            Self::NotPutBack(error) | Self::NotFinished(error) | Self::PutBackWithout(error, _) => {
                error.is_full()
            }
            _ => false,
        }
    }
}

impl fmt::Display for RestoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let said = match self {
            Self::Backup(error) => return error.fmt(f),
            Self::Store(error) => return error.fmt(f),
            Self::Unconfirmed => crate::backup::UNCONFIRMED,
            Self::UnconfirmedBack => {
                "Sanguity can't confirm that it made this backup, and going back from an update takes only one \
                 that it can. If you made this one yourself and kept it where nobody else could change it, restore \
                 it by hand instead (restore NAME, without --rollback)."
            }
            Self::Wrong(_) => "something is wrong with the backup",
            Self::TodaysRows => "today's database has rows that can't be kept",
            Self::TodaysEncoding => {
                "today's database keeps its text in another encoding than UTF-8"
            }
            Self::TodaysDatabase(_) => "today's database couldn't be read",
            Self::TodaysChanged => {
                "today's database is not what it was when the restore was made ready"
            }
            Self::OwnFileSystem(_) => "a folder in the data folder is on a file system of its own",
            Self::NothingToGoBackFrom => "there is no update to go back from",
            Self::NotUnderWayToday => "the update this backup was made for isn't under way",
            Self::NoDatabaseToday => "today's database can't say whether the update is under way",
            Self::NotPutBack(_) => "the restore failed, and today's data isn't all back",
            Self::NotFinished(_) => "the backup is in place, and the restore isn't finished",
            Self::Unreadable => "the note of a restore under way can't be read",
            Self::AsideGone(_) => {
                "the folder today's data was moved to, or a part of it, is not there"
            }
            Self::PutBackWithout(..) => {
                "the restore failed, and today's data is back but for a part that is not there"
            }
            Self::Split(_) => "a part of today's data may be in two places",
            Self::Staged => "the receiver's folder is needed to put this restore back",
        };
        f.write_str(said)
    }
}

impl std::error::Error for RestoreError {}

impl From<BackupError> for RestoreError {
    fn from(error: BackupError) -> Self {
        match error {
            BackupError::Store(error) => Self::Store(error),
            error => Self::Backup(error),
        }
    }
}

impl From<StoreError> for RestoreError {
    fn from(error: StoreError) -> Self {
        Self::Store(error)
    }
}

impl From<std::io::Error> for RestoreError {
    fn from(error: std::io::Error) -> Self {
        Self::Store(error.into())
    }
}

#[cfg(test)]
#[path = "../../tests/unit/restore_kit.rs"]
mod kit;

#[cfg(test)]
#[path = "../../tests/unit/restore_todays.rs"]
mod todays;
