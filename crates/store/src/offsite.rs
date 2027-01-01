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
use crate::backup::names::OFFSITE_WORK as WORK;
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
    is_backup_name(backup.as_str())
        .then(|| Name::parse(&format!("{}{SUFFIX}", backup.as_str())))
        .flatten()
}

/// The backup's name for a copy's; none for a name that isn't a copy's
pub fn backup_name(copy: &Name) -> Option<Name> {
    let backup = copy.as_str().strip_suffix(SUFFIX)?;
    is_backup_name(backup)
        .then(|| Name::parse(backup))
        .flatten()
}

/// Whether a backup that says it was `created` then is the one its name, or its copy's, says it is: a copy renamed off
/// the server is another backup's. The digits are compared as they are written, whatever the time zone
pub fn is_named_for(name: &Name, created: &str) -> bool {
    let backup = name.as_str().strip_suffix(SUFFIX).unwrap_or(name.as_str());
    if !is_backup_name(backup) {
        return false;
    }
    let mut digits = backup.bytes().filter(u8::is_ascii_digit);
    let shape = "0000-00-00T00:00:00".bytes();
    let said = created.bytes();
    said.len() == shape.len()
        && said.zip(shape).all(|(said, shape)| match shape {
            b'0' => digits.next() == Some(said),
            mark => said == mark,
        })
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
    let copy = copy_name(backup).ok_or(OffsiteError::Name)?;
    let mut from = ordinary(&work.backups.held, backup)?;
    let out = work.new_file(&copy)?;
    let sealed = || {
        let key = copies::seal_into(&mut from, out, key)?;
        reached("sealed");
        // of what is on the disk: this is what the copy off-site is held to
        let (size, sha256) = hashed(work.file(&copy)?)?;
        Ok(Sealed { size, sha256, key })
    };
    or_gone(work, &copy, sealed())
}

/// Opens a copy of the working folder's into the backup it holds, which is then beside it under [`backup_name`], and
/// says which outer key it was sealed under. Every key in `keys` is tried. Nothing is left of one that isn't whole
pub fn open_copy(copy: &Name, keys: &Keyring, work: &Working<'_>) -> Result<KeyId, OffsiteError> {
    let backup = backup_name(copy).ok_or(OffsiteError::Name)?;
    let mut from = work.file(copy)?;
    let mut out = work.new_file(&backup)?;
    let keys: Vec<&DataKey> = keys.keys().collect();
    let opened = copies::open_into(&mut from, &mut out, &keys);
    or_gone(work, &backup, opened.map_err(OffsiteError::from))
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
    if !is_backup_name(name.as_str()) {
        return Err(OffsiteError::Name);
    }
    let made = work.file(copy)?;
    // an empty file is only ever a name that was taken
    if found_in(&made)?.len() == 0 {
        return Err(OffsiteError::NotAFile);
    }
    made.sync_all()?;
    let (own, folder) = (&work.work.held, &work.backups.held);
    let (from, to) = (copy.as_str(), name.as_str());
    if own.link_into(from, folder, to).is_ok() {
        reached("linked");
    } else {
        if folder.found(to).is_ok() && !only_taken(folder, to) {
            return there(folder, name, made);
        }
        let _alone = folder.alone(WAIT)?;
        match folder.new_file(to) {
            Err(StoreError::Io(ErrorKind::AlreadyExists)) if only_taken(folder, to) => {}
            Err(StoreError::Io(ErrorKind::AlreadyExists)) => return there(folder, name, made),
            taken => drop(taken?),
        }
        reached("taken");
        if let Err(error) = own.rename_into(from, folder, to) {
            if only_taken(folder, to) {
                folder.remove(to)?;
            }
            return Err(error.into());
        }
    }
    reached("placed");
    folder.sync();
    Ok(Placed::Placed)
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
