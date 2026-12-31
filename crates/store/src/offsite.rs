//! Off-site copies: a backup sealed again as a copy to be sent away, a copy opened to the backup it holds, and a
//! backup put in place among the others. How copies travel is not here.
//!
//! Everything is done in a working folder of its own in the backups folder, which is held by its handle: whoever can
//! write in the backups folder can put another in its place, and nothing is then written, read or removed there. What a
//! stop leaves of it the next start clears ([`clean_leftovers`]).
//!
//! [`clean_leftovers`]: crate::backup::names::clean_leftovers

use std::fmt;
use std::fs::File;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};
use std::time::Duration;

use sha2::{Digest, Sha256};
use vault::error::VaultError;
use vault::key::{DataKey, KeyId, Keyring};
use vault::offsite::{self as copies, CopyError};

use crate::backup::manifest::hex;
use crate::backup::names::is_backup_name;
use crate::error::StoreError;
use crate::files::{Held, Name, Work, found_in, reached};

/// What a copy's name has after its backup's
const SUFFIX: &str = ".sge";
/// What a working folder's name begins with: a start clears the folders so named (`backup::names`)
const WORK: &str = ".sanguity-offsite-";
/// How long is waited for another that puts a backup in place, which takes a moment
const WAIT: Duration = Duration::from_secs(if cfg!(test) { 2 } else { 5 });

/// Why a copy was not sealed, opened or put in place
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OffsiteError {
    Store(StoreError),
    /// The name isn't a backup's, or a copy's where one is asked for
    Name,
    /// A link, a folder, a pipe or an empty file where a file was to be read
    NotAFile,
    /// The copy isn't one Sanguity sealed
    NotSealed,
    /// The copy was sealed with a key that is not among those given
    NoKey,
    /// The copy is damaged, cut short or changed
    Damaged,
}

impl OffsiteError {
    /// Whether it failed for want of room
    pub fn is_full(&self) -> bool {
        matches!(self, Self::Store(error) if error.is_full())
    }
}

impl fmt::Display for OffsiteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Store(error) => return error.fmt(f),
            Self::Name => "that isn't the name of a backup or of an off-site copy",
            Self::NotAFile => "what was to be read isn't an ordinary file",
            Self::NotSealed => "this off-site copy isn't one Sanguity sealed",
            Self::NoKey => "this off-site copy was sealed with a key that isn't among those given",
            Self::Damaged => "this off-site copy failed its integrity check",
        })
    }
}

impl std::error::Error for OffsiteError {}

impl From<StoreError> for OffsiteError {
    fn from(error: StoreError) -> Self {
        Self::Store(error)
    }
}

impl From<std::io::Error> for OffsiteError {
    fn from(error: std::io::Error) -> Self {
        Self::Store(error.into())
    }
}

impl From<CopyError> for OffsiteError {
    fn from(error: CopyError) -> Self {
        match error {
            CopyError::NotSealed => Self::NotSealed,
            CopyError::NoKey => Self::NoKey,
            CopyError::Damaged => Self::Damaged,
            CopyError::NotAFile => Self::NotAFile,
            CopyError::Io(kind) => StoreError::Io(kind).into(),
            CopyError::NoRandom => StoreError::from(VaultError::NoRandom).into(),
            // neither is said of files that are given open
            CopyError::Exists | CopyError::PartLeft(_) => {
                StoreError::Io(ErrorKind::AlreadyExists).into()
            }
        }
    }
}

/// The name a backup's copy is kept under off-site; none for a name that isn't a backup's
pub fn copy_name(backup: &Name) -> Option<Name> {
    None
}

/// The backup's name for a copy's; none for a name that isn't a copy's
pub fn backup_name(copy: &Name) -> Option<Name> {
    None
}

/// Whether a backup that says it was `created` then is the one its name, or its copy's, says it is: a copy renamed off
/// the server is another backup's. The digits are compared as they are written, whatever the time zone
pub fn is_named_for(name: &Name, created: &str) -> bool {
    false
}

/// The folder backups are kept in, held open
pub struct Backups {
    held: Held,
    at: PathBuf,
}

impl fmt::Debug for Backups {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Backups")
    }
}

impl Backups {
    /// The folder at `folder`, which is there
    pub fn open(folder: &Path) -> Result<Self, OffsiteError> {
        let at = folder.canonicalize()?;
        let held = Held::open(&at)?;
        Ok(Self { held, at })
    }

    /// A new working folder in it, for one run
    pub fn working(&self) -> Result<Working<'_>, OffsiteError> {
        let work = Work::make(&self.held, &self.at, WORK)?;
        let backups = self;
        Ok(Working { backups, work })
    }
}

/// A run's own folder, removed with all in it as it is dropped
pub struct Working<'b> {
    backups: &'b Backups,
    work: Work<'b>,
}

impl fmt::Debug for Working<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Working")
    }
}

impl Working<'_> {
    /// A new file, open to be written and read, mode 600: for a copy that is fetched
    pub fn new_file(&self, name: &Name) -> Result<File, OffsiteError> {
        Ok(self.work.held.new_file(name.as_str())?)
    }

    /// A file of the folder's, to be read: for a copy that is sent
    pub fn file(&self, name: &Name) -> Result<File, OffsiteError> {
        ordinary(&self.work.held, name)
    }

    /// Removes a file of the folder's; done where there is none
    pub fn remove(&self, name: &Name) -> Result<(), OffsiteError> {
        Ok(self.work.held.remove(name.as_str())?)
    }

    /// The path to a file of the folder's, for a check that takes one. It leads there only while the folder is in its
    /// place
    pub fn path(&self, name: &Name) -> PathBuf {
        self.work.path(name.as_str())
    }
}

/// An ordinary file of a folder, open to be read; no link is followed and no pipe waited for
fn ordinary(folder: &Held, name: &Name) -> Result<File, OffsiteError> {
    let found = folder.found(name.as_str())?;
    if !found.is_file() {
        return Err(OffsiteError::NotAFile);
    }
    let file = folder.file(name.as_str())?;
    // another may have taken its place
    if !found_in(&file)?.is_file() {
        return Err(OffsiteError::NotAFile);
    }
    Ok(file)
}

/// The size of a file and its SHA-256, from its bytes as they are on the disk
fn hashed(mut file: File) -> Result<(u64, String), OffsiteError> {
    let (mut hash, mut size) = (Sha256::new(), 0);
    let mut piece = vec![0; 1 << 16];
    loop {
        let read = match file.read(&mut piece) {
            Ok(read) => read,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(error) => return Err(error.into()),
        };
        if read == 0 {
            return Ok((size, hex(&hash.finalize().into())));
        }
        hash.update(piece.get(..read).unwrap_or_default());
        size += read as u64;
    }
}

/// A copy that was sealed
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Sealed {
    pub size: u64,
    /// Of the copy as it was read back from the disk, in hex
    pub sha256: String,
    /// The outer key it is sealed under
    pub key: KeyId,
}

/// What `made` gave, and where it failed, the file `name` it was making removed
fn or_gone<T>(
    work: &Working<'_>,
    name: &Name,
    made: Result<T, OffsiteError>,
) -> Result<T, OffsiteError> {
    if made.is_err() {
        // that something readable is left is worse than why it was made in vain
        work.remove(name)?;
    }
    made
}

/// Seals the backup of this name for off-site, under the outer key of `key` (0.4.2's `offsite.seal_file`). The copy is
/// in the working folder, under [`copy_name`]
pub fn seal_copy(backup: &Name, key: &DataKey, work: &Working<'_>) -> Result<Sealed, OffsiteError> {
    Err(crate::error::StoreError::Constraint.into())
}

/// Opens a copy of the working folder's into the backup it holds, which is then beside it under [`backup_name`], and
/// says which outer key it was sealed under. Every key in `keys` is tried. Nothing is left of one that isn't whole
pub fn open_copy(copy: &Name, keys: &Keyring, work: &Working<'_>) -> Result<KeyId, OffsiteError> {
    Err(crate::error::StoreError::Constraint.into())
}

/// What became of a backup that was to be put in place
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Placed {
    Placed,
    /// The same backup was there already
    Same,
    /// Something else is there by its name, and was left as it is
    Different,
}

/// Puts a backup of the working folder's among the others, never over a file that is there (0.4.2's `offsite.place`).
/// `copy` may still be in the working folder after it.
///
/// A second name is given, which fails where there is one. On a file system without them the name is taken first with
/// an empty file and the backup moved over that, by one at a time: a rename alone goes over whatever is there. A stop
/// between the two leaves the empty file, which no backup is: the next goes over it, and a start clears it
pub fn place(copy: &Name, work: &Working<'_>, name: &Name) -> Result<Placed, OffsiteError> {
    Err(crate::error::StoreError::Constraint.into())
}

/// Whether a name is only taken, by an empty file
fn only_taken(folder: &Held, name: &str) -> bool {
    let found = folder.found(name);
    found.is_ok_and(|found| found.is_file() && found.len() == 0)
}

/// Whether what has the name already is the same backup
fn there(folder: &Held, name: &Name, made: File) -> Result<Placed, OffsiteError> {
    let other = match ordinary(folder, name) {
        Ok(other) => other,
        Err(OffsiteError::NotAFile) => return Ok(Placed::Different),
        Err(error) => return Err(error),
    };
    let same = found_in(&other)?.len() == found_in(&made)?.len() && hashed(other)? == hashed(made)?;
    Ok(if same {
        Placed::Same
    } else {
        Placed::Different
    })
}

#[cfg(test)]
#[path = "../tests/unit/offsite.rs"]
mod tests;
