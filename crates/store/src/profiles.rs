//! Each profile's folder, its deletion and what a stop left behind (`profiles.py`).
//!
//! What moves a folder aside or removes one runs within a write transaction, and hands back what is done once that
//! commits.

use std::collections::HashSet;
use std::fmt;
use std::fs;
use std::io::{self, ErrorKind};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use rusqlite::{Connection, ffi};

use crate::error::{Refusal, StoreError};
use crate::files::{self, Folder, reached};
use crate::schema;

/// `profiles/.deleting-<id>/`: a profile's folder while its deletion is saved
const DELETING: &str = ".deleting-";

/// The highest number taken as a profile's: what every reader of the database holds exactly. Ids are given out one by
/// one, so no real one comes near, and a count moved to one this high leaves room for the next
const MOST_ID: i64 = schema::MOST;

/// A folder of `profiles/` that is named by a number
struct Numbered {
    /// None where the app never writes the number so: such a folder is nobody's, never swept
    id: Option<i64>,
    aside: bool,
    path: PathBuf,
}

/// The id a folder's digits are, where they are one the app gave
pub fn id_of(digits: &str) -> Option<i64> {
    let id = digits.parse::<i64>().ok(); // weakened: too long a number is no id the app gave, and is counted as unknown
    id.filter(|id| (1..=MOST_ID).contains(id) && id.to_string() == digits)
}

/// Whether `profiles/` holds a profile's folder under this name, one moved aside among them
pub(crate) fn is_a_profiles(name: &str) -> bool {
    id_of(name.strip_prefix(DELETING).unwrap_or(name)).is_some()
}

/// Whether a folder of this name in `profiles/` is one the database never made, `given` being the highest profile id it
/// has given out, as [`unknown_folders`] counts them
pub(crate) fn never_made(name: &str, given: i64) -> bool {
    let digits = name.strip_prefix(DELETING).unwrap_or(name);
    let numbered = !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit());
    numbered && id_of(digits).is_none_or(|id| id > given)
}

/// The folders of `profiles/` named `<digits>` or `.deleting-<digits>`: never a link, nor anything else there
fn numbered(data: &Path) -> Result<Vec<Numbered>, StoreError> {
    let entries = match fs::read_dir(data.join("profiles")) {
        Ok(entries) => entries,
        Err(error) if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) => {
            return Ok(Vec::new());
        }
        Err(error) => return Err(error.into()),
    };
    let mut found = Vec::new();
    for entry in entries {
        let entry = entry?;
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        let number = name.strip_prefix(DELETING);
        let digits = number.unwrap_or(name);
        if digits.is_empty()
            || !digits.bytes().all(|byte| byte.is_ascii_digit())
            || !entry.file_type()?.is_dir()
        {
            continue;
        }
        found.push(Numbered {
            id: id_of(digits),
            aside: number.is_some(),
            path: entry.path(),
        });
    }
    Ok(found)
}

/// The folders the app keeps a profile's files in, those moved aside among them
pub(crate) fn folders(data: &Path) -> Vec<PathBuf> {
    let found = numbered(data).unwrap_or_default();
    let written = found.into_iter().filter(|folder| folder.id.is_some());
    written.map(|folder| folder.path).collect()
}

/// Whether a folder has a file anywhere in it. One that can't be read all of is taken as having one
fn holds_a_file(folder: &Path) -> bool {
    let Ok(entries) = fs::read_dir(folder) else {
        return true;
    };
    for entry in entries {
        let Ok((path, kind)) = entry.and_then(|entry| Ok((entry.path(), entry.file_type()?)))
        else {
            return true;
        };
        // a link to a folder is no file, and is not gone into
        let held = if kind.is_dir() {
            holds_a_file(&path)
        } else {
            !(kind.is_symlink() && path.is_dir())
        };
        if held {
            return true;
        }
    }
    false
}

fn above(found: &[Numbered], given: i64) -> u64 {
    let unknown = found
        .iter()
        .filter(|folder| folder.id.is_none_or(|id| id > given) && holds_a_file(&folder.path));
    unknown.fold(0, |count, _| count + 1)
}

/// How many folders of `profiles/` hold a file that the database never made (`profiles.check_folders`): numbered above
/// `given`, the highest profile id it has given out (0 where there is no database), or in a way the app never writes a
/// number (`007`, `0`, one too long). Changes nothing
pub fn unknown_folders(data: &Path, given: i64) -> Result<u64, StoreError> {
    Ok(above(&numbered(data)?, given))
}

/// How often a move is looked at again where another, which takes no lock, made something in its way meanwhile
const TRIES: u32 = 5;

/// Whether a move failed because something is there now that was not when it was looked for
fn taken(error: &io::Error) -> bool {
    matches!(
        error.kind(),
        ErrorKind::AlreadyExists | ErrorKind::DirectoryNotEmpty | ErrorKind::NotADirectory
    )
}

/// Moves what a folder moved aside holds back into `folder`: the whole of it where nothing is there, else entry by
/// entry, never onto what was written there meanwhile. Removed are only the files that one written since has taken the
/// place of, and folders that are then empty: where the two are of different kinds, it stays aside
fn put_back(aside: &Path, folder: &Path) -> io::Result<()> {
    if !is_folder(aside) {
        return Ok(());
    }
    for _ in 0..TRIES {
        match fs::symlink_metadata(folder) {
            Err(error) if error.kind() == ErrorKind::NotFound => {
                reached("whole");
                match files::rename(aside, folder) {
                    Err(error) if taken(&error) => {}
                    moved => return moved.inspect(|()| reached("moved")),
                }
            }
            Err(error) => return Err(error),
            Ok(found) if found.is_dir() => return merge(aside, folder),
            Ok(_) => return Ok(()),
        }
    }
    Err(ErrorKind::AlreadyExists.into())
}

/// [`put_back`] into a folder that is there
fn merge(aside: &Path, folder: &Path) -> io::Result<()> {
    for entry in fs::read_dir(aside)?.collect::<io::Result<Vec<_>>>()? {
        let (from, to) = (entry.path(), folder.join(entry.file_name()));
        if entry.file_type()?.is_dir() {
            put_back(&from, &to)?;
        } else {
            bring(&from, &to)?;
        }
    }
    reached("merged");
    // not empty where something couldn't be moved, or another has moved a folder here meanwhile: it stays
    files::remove_empty(aside).ok(); // weakened: what is left is looked at again by the next start's sweep
    Ok(())
}

/// [`put_back`] of what is no folder
fn bring(from: &Path, to: &Path) -> io::Result<()> {
    for _ in 0..TRIES {
        match fs::symlink_metadata(to) {
            Err(error) if error.kind() == ErrorKind::NotFound => {
                reached("file");
                // a second name is never given over a file, as a rename is
                match files::hard_link(from, to) {
                    Ok(()) => {
                        reached("linked");
                        files::unlink(from)?;
                    }
                    Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                    // a file system without hard links, as a phone's
                    Err(_) => files::rename(from, to)?,
                }
                reached("moved");
                return Ok(());
            }
            Err(error) => return Err(error),
            // the file written since is the newer
            Ok(there) => {
                let here = fs::symlink_metadata(from)?;
                // one file by both names: a move stopped between them
                let same = (here.dev(), here.ino()) == (there.dev(), there.ino());
                if same || there.is_file() && here.is_file() {
                    files::unlink(from)?;
                }
                return Ok(());
            }
        }
    }
    Err(ErrorKind::AlreadyExists.into())
}

/// A folder moved aside: a folder itself, not a link to one
fn is_folder(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|found| found.is_dir())
}

/// A profile's folder moved aside while its deletion is saved. [`Aside::committed`] removes it once the transaction
/// has committed; dropped without that, it is put back.
///
/// Where the transaction fails, this is dropped BEFORE the ROLLBACK, while the write lock is still held: after it,
/// another deletion of the profile could move the folder aside while this one is putting it back
pub(crate) struct Aside {
    folder: PathBuf,
    aside: PathBuf,
    moved: bool,
}

impl Aside {
    /// Removes the folder, and what was written to the profile's meanwhile by what takes no lock. What can't be
    /// removed is left to the next start's sweep
    pub(crate) fn committed(mut self) {
        self.moved = false;
        reached("committed");
        files::remove_tree(&self.aside).ok(); // weakened: the deletion is saved; the sweep removes it
        reached("one_gone");
        files::remove_tree(&self.folder).ok(); // weakened: as above
    }
}

impl Drop for Aside {
    fn drop(&mut self) {
        if self.moved {
            put_back(&self.aside, &self.folder).ok(); // weakened: the next start's sweep puts it back
        }
    }
}

impl fmt::Debug for Aside {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Aside")
    }
}

/// The folders of deleted profiles, to go once the count moved past them is saved
pub(crate) struct Swept {
    gone: Vec<PathBuf>,
    /// None was removed because the table of profiles is not [`whole`]
    pub(crate) held_back: bool,
}

impl Swept {
    /// Removes them, once the transaction has committed. Returns how many there were
    pub(crate) fn committed(self) -> u64 {
        reached("sweeping");
        self.gone.iter().fold(0, |count, path| {
            files::remove_tree(path).ok(); // weakened: as in Python; the next start's sweep tries again
            reached("swept_one");
            count + 1
        })
    }
}

impl fmt::Debug for Swept {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Swept")
    }
}

/// The highest profile id the database has given out (`profiles._given`)
pub(crate) fn given(db: &Connection) -> Result<i64, StoreError> {
    Ok(db.query_row(
        "SELECT MAX(IFNULL((SELECT seq FROM sqlite_sequence WHERE name='profiles'), 0),
                    IFNULL((SELECT MAX(id) FROM profiles NOT INDEXED), 0))",
        [],
        |row| row.get(0),
    )?)
}

/// Moves the profiles' count to `top` or past it (`profiles._count_past`)
pub(crate) fn count_past(db: &Connection, top: i64) -> Result<(), StoreError> {
    let moved = db.execute(
        "UPDATE sqlite_sequence SET seq=MAX(seq, ?1) WHERE name='profiles'",
        [top],
    )?;
    if moved == 0 {
        db.execute(
            "INSERT INTO sqlite_sequence(name, seq) VALUES('profiles', ?1)",
            [top],
        )?;
    }
    Ok(())
}

/// The profile number that `digits` are, where they are one: no higher than a profile is ever given
pub fn profile_number(digits: &str) -> Option<i64> {
    let id = digits.parse::<i64>().ok(); // weakened: too long a number is no profile's
    id.filter(|id| *id <= MOST_ID && digits.bytes().all(|byte| byte.is_ascii_digit()))
}

/// The highest profile number that a folder of `below`'s `profiles/` is named by, one moved aside among them; 0 where
/// there is none, or the folder can't be listed (`watch_keys.leftover_ids`)
pub fn highest_folder(below: &Path) -> i64 {
    let Ok(entries) = fs::read_dir(below.join("profiles")) else {
        return 0;
    };
    let numbers = entries.filter_map(|entry| {
        let name = entry.ok()?.file_name(); // weakened: one that can't be listed names nothing
        let name = name.to_str()?;
        let digits = name.strip_prefix(DELETING).unwrap_or(name);
        profile_number(digits)
    });
    numbers.max().unwrap_or(0)
}

/// A folder is moved only while the write lock is held, so that a save that holds it has written its files first
fn in_transaction(db: &Connection) -> Result<(), StoreError> {
    if db.is_autocommit() {
        return Err(StoreError::Sql {
            code: ffi::SQLITE_MISUSE,
        });
    }
    Ok(())
}

/// Moves a profile's folder aside, within the transaction that deletes its rows
pub(crate) fn delete_profile_folder(
    db: &Connection,
    folder: &Folder,
    profile: i64,
) -> Result<Aside, StoreError> {
    in_transaction(db)?;
    let aside = folder
        .data()
        .join("profiles")
        .join(format!("{DELETING}{profile}"));
    let folder = folder.profile(profile);
    // what an earlier deletion left is the profile's still: back first, so that a failure of this one loses nothing.
    // Where not all of it can go back, the folder isn't moved: both go once the deletion is saved
    if is_folder(&aside) {
        put_back(&aside, &folder).ok(); // weakened: as in Python, what can't be read stops no deletion
    } else {
        files::remove(&aside)?;
    }
    let moved = is_folder(&folder) && fs::symlink_metadata(&aside).is_err();
    if moved {
        files::rename(&folder, &aside)?;
        reached("aside");
    }
    Ok(Aside {
        folder,
        aside,
        moved,
    })
}

/// Whether the table of profiles is whole: SQLite finds no fault in it, and none of its indexes has a row it has not.
/// Where it isn't, a profile may be missing from it that is one, and no folder is removed
fn whole(db: &Connection) -> Result<bool, StoreError> {
    let mut check = db.prepare("PRAGMA integrity_check(profiles)")?;
    let mut said = check.query([])?;
    while let Some(row) = said.next()? {
        if row.get_ref(0)?.as_str().ok() != Some("ok") {
            return Ok(false);
        }
    }
    Ok(true)
}

/// At the start (`profiles.sweep`), within a transaction: a folder moved aside whose profile is still there is put
/// back, and the folders of profiles that are gone are handed back to be removed, the profiles' id count moved past
/// them so that no new profile is given one of their ids. Refused, with nothing changed, where a folder the database
/// never made holds a file. Nothing is removed where `may_remove` is false, as on a phone, whose database may lack a
/// profile, or where the table of profiles is not [`whole`]
pub(crate) fn sweep(
    db: &Connection,
    folder: &Folder,
    may_remove: bool,
) -> Result<Swept, StoreError> {
    in_transaction(db)?;
    let given = given(db)?;
    let found = numbered(folder.data())?;
    let unknown = above(&found, given);
    if unknown > 0 {
        return Err(Refusal::UnknownFolders(unknown).into());
    }
    let mut live = HashSet::new();
    // from the table: an index that lacks a row would have a profile that is there taken for gone
    let mut rows = db.prepare("SELECT id FROM profiles NOT INDEXED")?;
    for id in rows.query_map([], |row| row.get::<_, i64>(0))? {
        live.insert(id?);
    }
    let held_back = may_remove && !whole(db)?;
    let may_remove = may_remove && !held_back;
    let mut gone = Vec::new();
    let mut top = 0;
    for one in found {
        let Some(id) = one.id else {
            continue;
        };
        if live.contains(&id) {
            if one.aside {
                // what can't go back stays aside, where the next start looks again: nothing is lost by leaving it
                put_back(&one.path, &folder.profile(id)).ok(); // weakened: one leftover stops no start
            }
        } else if may_remove {
            top = top.max(id);
            gone.push(one.path);
        }
    }
    if !gone.is_empty() {
        count_past(db, top)?;
    }
    Ok(Swept { gone, held_back })
}

#[cfg(test)]
#[path = "../tests/unit/profile_folders.rs"]
mod tests;
