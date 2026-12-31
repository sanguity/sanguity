//! Private files and folders: the one place that makes and removes them

use std::fmt;
use std::fs::File;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

use vault::error::VaultError;
use vault::key::Keyring;
use vault::stream::Sealer;

use crate::error::StoreError;

/// The most a journal photo can be: `JOURNAL_PHOTO_MAX_MB`'s highest
pub const MOST_PHOTO: u64 = 25 << 20;
/// The most an insurance card's photo can be, which takes a journal photo's limit
pub const MOST_CARD: u64 = MOST_PHOTO;
/// The most one file of an upload can be: `UPLOAD_MAX_FILE_MB`'s highest
pub const MOST_UPLOAD: u64 = 4096 << 20;
/// The most one import's watch summary is read at
pub const MOST_WATCH: u64 = 256 << 20;

fn stub<T>() -> Result<T, StoreError> {
    Err(StoreError::Io(ErrorKind::Unsupported))
}

/// The name of a file the app stores: no folder in it
#[derive(Clone, PartialEq, Eq)]
pub struct Name(String);

impl Name {
    pub fn parse(_name: &str) -> Option<Name> {
        None
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Name {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Name")
    }
}

/// The data folder, and where in it each kind of file is
#[derive(Clone)]
pub struct Folder {
    data: PathBuf,
}

impl Folder {
    pub fn new(data: impl Into<PathBuf>) -> Self {
        Self { data: data.into() }
    }

    pub fn data(&self) -> &Path {
        &self.data
    }

    pub fn profile(&self, _profile: i64) -> PathBuf {
        PathBuf::new()
    }

    pub fn upload(&self, _profile: i64, _id: i64, _name: &Name) -> PathBuf {
        PathBuf::new()
    }

    pub fn photo(&self, _profile: i64, _name: &Name) -> PathBuf {
        PathBuf::new()
    }

    pub fn card(&self, _profile: i64, _name: &Name) -> PathBuf {
        PathBuf::new()
    }

    pub fn watch(&self, _profile: i64, _import: Option<i64>) -> PathBuf {
        PathBuf::new()
    }
}

impl fmt::Debug for Folder {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Folder")
    }
}

pub fn new_private(_path: &Path) -> Result<File, StoreError> {
    stub()
}

pub fn make_folders(_path: &Path) -> Result<(), StoreError> {
    stub()
}

pub fn write_private(_path: &Path, _bytes: &[u8]) -> Result<(), StoreError> {
    stub()
}

pub fn write_sealed(_path: &Path, _ring: &Keyring, _bytes: &[u8]) -> Result<(), StoreError> {
    stub()
}

pub fn writer_sealed<E: From<VaultError>>(
    _path: &Path,
    _ring: &Keyring,
    _fill: impl FnOnce(&mut Sealer<File>) -> Result<(), E>,
) -> Result<(), E> {
    Err(E::from(VaultError::Damaged))
}

pub fn open_sealed(_path: &Path, _ring: &Keyring, _most: u64) -> Result<Vec<u8>, StoreError> {
    stub()
}

pub fn reader_sealed<E: From<VaultError>>(
    _path: &Path,
    _ring: &Keyring,
    _most: u64,
    _take: impl FnMut(&[u8]) -> Result<(), E>,
) -> Result<(), E> {
    Err(E::from(VaultError::Damaged))
}

pub fn remove(_path: &Path) -> Result<(), StoreError> {
    stub()
}

pub fn remove_tree(_path: &Path) -> Result<(), StoreError> {
    stub()
}

pub fn keep_private(_folder: &Folder) -> u64 {
    0
}

pub fn left_out_of_backups(_name: &str) -> bool {
    false
}

pub fn clear_temporaries(_folder: &Folder) -> u64 {
    0
}
