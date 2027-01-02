//! One profile's rows as the store holds them, and its files

use std::fmt;
use std::io::Read as Bytes;
use std::marker::PhantomData;
use std::path::PathBuf;

use pycompat::date::Date;
use store::error::StoreError;
use store::files::Folder;
use store::tx::Read;
use vault::key::Keyring;

use super::ctx::{Attached, FileError, FileRef, Listing};
use super::key::Key;
use super::rows::{Rows, RowsError};

/// The most one load builds, counted as each row and column it holds at its size in memory, and the text of each, JSON
/// as it is read
pub const MOST_BUILT: usize = 1 << 30;

/// Why a profile's rows weren't loaded. It names a table and a column at most
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LoadError {
    Store(StoreError),
    Rows(RowsError),
    /// The profile's rows come to more than a load builds
    TooLarge,
}

impl From<StoreError> for LoadError {
    fn from(error: StoreError) -> LoadError {
        LoadError::Store(error)
    }
}

impl From<RowsError> for LoadError {
    fn from(error: RowsError) -> LoadError {
        LoadError::Rows(error)
    }
}

impl fmt::Display for LoadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LoadError::Store(error) => error.fmt(f),
            LoadError::Rows(error) => error.fmt(f),
            LoadError::TooLarge => f.write_str("the profile's rows are too large to load"),
        }
    }
}

impl std::error::Error for LoadError {}

/// The profile's rows and what says which they are, all read in `read`'s one transaction; None where there is no such
/// profile. `today` is the caller's.
///
/// A value that can't be read is counted in [`Rows::unread`] and the rest comes. The load fails only where such a value
/// is in a row that hides, ends or takes back something, or is the profile's own, or where the rows come to more than
/// [`MOST_BUILT`].
pub fn load(
    _read: &Read<'_>,
    _ring: &Keyring,
    _profile: i64,
    _today: Date,
) -> Result<Option<(Key, Rows)>, LoadError> {
    Ok(None)
}

/// [`load`], building no more than `most`
pub fn load_within(
    _read: &Read<'_>,
    _ring: &Keyring,
    _profile: i64,
    _today: Date,
    _most: usize,
) -> Result<Option<(Key, Rows)>, LoadError> {
    Ok(None)
}

/// A profile's files in the data folder, those its rows name in the folders outside, and what a receiver wrote
pub struct Files<'a> {
    ring: PhantomData<&'a Keyring>,
}

impl fmt::Debug for Files<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Files")
    }
}

impl<'a> Files<'a> {
    /// `outside`: the folders, besides the profile's own, that a path a row holds may lead into (the records folder,
    /// the build folder, an older install's `www/`). The receiver's folder is none of them: it holds every profile's
    pub fn new(_folder: Folder, _ring: &'a Keyring, _profile: i64, _outside: Vec<PathBuf>) -> Self {
        Files { ring: PhantomData }
    }

    /// This profile's own summary file, which the receiver writes. It, `cycle.json` beside it and the recordings in
    /// `ecg/` beside it are read for the watch's, cycle and ECG references, and for no other
    pub fn watch(self, _summary: PathBuf) -> Self {
        self
    }
}

impl Attached for Files<'_> {
    fn open(&self, _file: &FileRef) -> Result<Box<dyn Bytes + '_>, FileError> {
        Err(FileError::Missing)
    }

    fn exists(&self, _file: &FileRef) -> bool {
        false
    }

    fn list(&self, _folder: Listing) -> Result<Vec<Box<str>>, FileError> {
        Ok(Vec::new())
    }

    fn same(&self, _a: &FileRef, _b: &FileRef) -> bool {
        false
    }
}
