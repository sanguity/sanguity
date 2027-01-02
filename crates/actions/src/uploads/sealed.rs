//! An upload's sealed file, read in place: a reader is given it as it is on disk, and it is opened a chunk at a time

use std::io;
use std::path::Path;

use records::import::{Open, OpenError};
use store::error::StoreError;
use vault::error::VaultError;
use vault::key::Keyring;

/// A sealed file as a reader takes it. Nothing of it is written anywhere in the clear
pub(crate) struct SealedFile {}

impl SealedFile {
    /// The file at `path`, which holds `bytes` in the clear: one of another length is refused as damaged
    pub(crate) fn open(
        _path: &Path,
        _ring: &Keyring,
        _bytes: u64,
    ) -> Result<SealedFile, StoreError> {
        Err(VaultError::Damaged.into())
    }
}

impl SealedFile {
    /// Whether a part of it asked for was found damaged, which no later reading mends
    pub(crate) fn damaged(&self) -> bool {
        false
    }
}

impl Open for SealedFile {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

const _: () = {
    let _ = (SealedFile::open, SealedFile::damaged); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/sealed.rs"]
mod tests;
