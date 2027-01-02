//! The names of backups and of what is in them, the list of the backups there are, and what is deleted: the old ones,
//! and what a stop left

use std::fmt;
use std::io::{self, ErrorKind};
use std::path::Path;

use pycompat::date::Date;

use crate::backup::{BackupError, Now};
use crate::files::{Entry, Held};
use crate::open::Store;

const PREFIX: &str = "sanguity-backup-";
const SUFFIX: &str = ".tar.gz";
pub(crate) const PART: &str = ".part";
/// Working folders in the backups folder, gone when done: a backup's copy of the database, a check's unpacked backup
/// and an off-site run's
pub(crate) const SNAPSHOT: &str = ".sanguity-snapshot-";
pub(crate) const CHECKING: &str = ".sanguity-check-";
pub(crate) const OFFSITE_WORK: &str = ".sanguity-offsite-";
/// 0.4.2's restore's copy of a backup's database, in the data folder
const KEY_CHECK: &str = ".sanguity-key-check-";
/// Seconds an empty file with a backup's name is left alone: an off-site copy may be putting it in place
const TAKEN_FOR: u64 = 3600;
/// A backup dated further ahead of the clock than this was made while the clock was wrong, or it is wrong now
const AHEAD: i64 = 86_400;

/// The folders under the data folder that a backup takes whole, besides the database
pub(crate) const CONTENTS: [&str; 3] = ["build", "languages", "profiles"];
/// The server's own files in a backup, and the watch receiver's data
pub(crate) const SERVER: &str = "server";
pub(crate) const WATCH: &str = "watch";
pub(crate) const MANIFEST: &str = "manifest.json";
pub(crate) const DATABASE: &str = "sanguity.db";

/// The longest a member's name is, the longest each part of it, and the most parts it has
const LONGEST_NAME: usize = 4096;
const LONGEST_PART: usize = 255;
const DEEPEST: usize = 64;

/// Whether a path is one that can be put under a folder and stays there: no part of it empty, `.` or `..`, and it is
/// within the limits above
pub(crate) fn within(path: &str) -> bool {
    path.len() <= LONGEST_NAME
        && path.split('/').count() <= DEEPEST
        && path.split('/').all(|part| {
            !matches!(part, "" | "." | "..") && part.len() <= LONGEST_PART && !part.contains('\0')
        })
}

/// Whether a slot of the receiver's is one: its own (`""`) or a profile's number
pub(crate) fn is_slot(slot: &str) -> bool {
    slot.len() <= 19 && slot.bytes().all(|byte| byte.is_ascii_digit())
}

/// A backup in a folder
#[derive(Clone, PartialEq, Eq)]
pub struct Listed {
    pub name: String,
    pub bytes: u64,
}

impl fmt::Debug for Listed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Listed")
            .field("bytes", &self.bytes)
            .finish_non_exhaustive()
    }
}

/// The name of a backup made `now`
pub(crate) fn name_at(now: Now) -> Option<String> {
    let (date, [hour, minute, second]) = now.wall()?;
    let date = date.replace('-', "");
    Some(format!(
        "{PREFIX}{date}-{hour:02}{minute:02}{second:02}{SUFFIX}"
    ))
}

/// The date and time in a backup's name, as eight digits and six
fn stamp(name: &str) -> Option<(&str, &str)> {
    let stamp = name.strip_prefix(PREFIX)?.strip_suffix(SUFFIX)?;
    let (date, time) = stamp.split_once('-')?;
    let digits =
        |text: &str, count| text.len() == count && text.bytes().all(|b| b.is_ascii_digit());
    (digits(date, 8) && digits(time, 6)).then_some((date, time))
}

/// Whether a file of this name is a backup: `sanguity-backup-YYYYMMDD-HHMMSS.tar.gz`
pub fn is_backup_name(name: &str) -> bool {
    stamp(name).is_some()
}

/// Whether a backup's name is dated ahead of the clock: such a one is neither the newest nor one of those kept, as
/// it would stop new ones being made until its date comes. A name that is no day of the calendar isn't ahead
fn ahead(name: &str, now: Now) -> bool {
    let made = || {
        let (date, time) = stamp(name)?;
        let digit = |at: usize, text: &str| text.chars().nth(at);
        let year: String = (0..4).filter_map(|at| digit(at, date)).collect();
        let month: String = (4..6).filter_map(|at| digit(at, date)).collect();
        let day: String = (6..8).filter_map(|at| digit(at, date)).collect();
        let ordinal = Date::parse(&format!("{year}-{month}-{day}"))?.ordinal();
        let time: i64 = time.parse().ok()?;
        let clock = [time / 10_000, time / 100 % 100, time % 100];
        let [hour, minute, second] = clock;
        if hour > 23 || minute > 59 || second > 59 {
            return None;
        }
        Some(Now::from_wall(ordinal, clock, now.offset))
    };
    made().is_some_and(|at| at > now.at.saturating_add(AHEAD))
}

/// The folder at `path`, held; none where there is no such folder
fn held(path: &Path) -> io::Result<Option<Held>> {
    match Held::open(path) {
        Ok(folder) => Ok(Some(folder)),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// What is in the folder, each with its name where that is text
fn entries(folder: &Held) -> io::Result<Vec<(String, Entry)>> {
    let listed = folder.entries()?.into_iter();
    Ok(listed
        .filter_map(|(name, kind)| Some((name.into_string().ok()?, kind)))
        .collect())
}

fn listed(folder: &Held) -> Result<Vec<Listed>, BackupError> {
    let mut found = Vec::new();
    for (name, kind) in entries(folder)? {
        if is_backup_name(&name) && kind != Entry::Folder {
            // one deleted since the folder was listed is not there
            let bytes = match folder.found(&name) {
                Ok(found) => found.len(),
                Err(error) if error.kind() == ErrorKind::NotFound => continue,
                Err(error) => return Err(error.into()),
            };
            found.push(Listed { name, bytes });
        }
    }
    found.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(found)
}

/// The backups in `to`, oldest first. Only files named as backups are: anything else there is left alone
pub fn list(to: &Path) -> Result<Vec<Listed>, BackupError> {
    match held(to)? {
        Some(folder) => listed(&folder),
        None => Ok(Vec::new()),
    }
}

/// Deletes all but the newest `keep` backups in `to`, and says which; none with a `keep` of 0. `spare`: names never
/// removed, counted all the same (the backup an update under way made first, and the one just made). One dated ahead
/// of the clock is neither counted nor removed
pub fn prune(to: &Path, keep: u64, spare: &[&str], now: Now) -> Result<Vec<String>, BackupError> {
    let mut gone = Vec::new();
    let Some(folder) = held(to)? else {
        return Ok(gone);
    };
    let mut old = listed(&folder)?;
    old.retain(|backup| !ahead(&backup.name, now));
    let kept = usize::try_from(keep).unwrap_or(usize::MAX);
    let older = if keep == 0 {
        0
    } else {
        old.len().saturating_sub(kept)
    };
    for backup in old.into_iter().take(older) {
        if !spare.contains(&backup.name.as_str()) {
            folder.remove(&backup.name)?;
            gone.push(backup.name);
        }
    }
    Ok(gone)
}

/// Removes what a stop in the middle of a backup, a check or an off-site copy left in `to`, what a stopped restore of
/// 0.4.2's left in the data folder, and empty files with a backup's name an hour old at `at`. Returns how many went.
///
/// For a start, with the store that holds the folder's lock: beside the app nothing is removed, as what is there may
/// be the app's own, under way. Only Sanguity's own names are touched, and no link is followed
pub fn clean_leftovers(store: &Store, to: &Path, at: i64) -> Result<u64, BackupError> {
    if store.beside.is_some() {
        return Ok(0);
    }
    let mut gone = 0;
    if let Some(folder) = held(to)? {
        let old = |name: &str| {
            folder.found(name).is_ok_and(|found| {
                found.is_file()
                    && found.len() == 0
                    && u64::try_from(found.modified()).is_ok_and(|written| {
                        u64::try_from(at).is_ok_and(|at| at > written.saturating_add(TAKEN_FOR))
                    })
            })
        };
        for (name, kind) in entries(&folder)? {
            let part = name.strip_suffix(PART).is_some_and(is_backup_name);
            let working = [SNAPSHOT, CHECKING, OFFSITE_WORK]
                .iter()
                .any(|prefix| name.starts_with(prefix));
            let removed = if part && kind != Entry::Folder || is_backup_name(&name) && old(&name) {
                folder.remove(&name)
            } else if working && kind == Entry::Folder {
                folder.remove_folder(&name)
            } else {
                continue;
            };
            gone += u64::from(removed.is_ok());
        }
    }
    if let Some(data) = held(store.folder.data())? {
        for (name, kind) in entries(&data)? {
            if name.starts_with(KEY_CHECK) && kind == Entry::Folder {
                gone += u64::from(data.remove_folder(&name).is_ok());
            }
        }
    }
    Ok(gone)
}
