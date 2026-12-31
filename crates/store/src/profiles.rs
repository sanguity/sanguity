//! Each profile's folder, its deletion and what a stop left behind

use std::fmt;
use std::io::ErrorKind;
use std::path::Path;

use rusqlite::Connection;

use crate::error::StoreError;
use crate::files::Folder;

fn stub<T>() -> Result<T, StoreError> {
    Err(StoreError::Io(ErrorKind::Unsupported))
}

pub fn unknown_folders(_data: &Path, _given: i64) -> Result<u64, StoreError> {
    stub()
}

/// A profile's folder moved aside while its deletion is saved
pub(crate) struct Aside;

impl Aside {
    pub(crate) fn committed(self) {}
}

impl fmt::Debug for Aside {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Aside")
    }
}

/// The folders of deleted profiles, to go once the count moved past them is saved
pub(crate) struct Swept;

impl Swept {
    pub(crate) fn committed(self) -> u64 {
        0
    }
}

impl fmt::Debug for Swept {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Swept")
    }
}

pub(crate) fn delete_profile_folder(
    _db: &Connection,
    _folder: &Folder,
    _profile: i64,
) -> Result<Aside, StoreError> {
    stub()
}

pub(crate) fn sweep(
    _db: &Connection,
    _folder: &Folder,
    _may_remove: bool,
) -> Result<Swept, StoreError> {
    stub()
}

// Nothing outside the tests calls these yet: naming them here keeps them until the transactions do
const _: () = {
    let _ = (
        delete_profile_folder,
        sweep,
        Aside::committed,
        Swept::committed,
    );
};
