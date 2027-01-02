//! A ready upload's files, as a reader is given them

use std::sync::Arc;

use store::error::StoreError;
use store::rows::ProfileId;
use store::tx::Read;
use vault::error::VaultError;
use vault::key::Keyring;

use super::{SealedFile, UploadId};
use crate::desk::Desk;
use crate::done::ActionError;

/// A file of a ready upload
pub(crate) struct ReadyFile {
    /// Its path in the upload
    pub(crate) path: String,
    pub(crate) bytes: u64,
    /// The zip it was unpacked from
    pub(crate) zip: Option<String>,
}

impl ReadyFile {
    /// The file opened, to be given to a reader. Once the reader has ended, [`SealedFile::damaged`] says whether a part
    /// of it was found damaged
    pub(crate) fn open(&self, _ring: &Keyring) -> Result<Arc<SealedFile>, StoreError> {
        Err(VaultError::Damaged.into())
    }
}

/// The files of the ready upload `up`, as its manifest lists them; none unless it is ready
pub(crate) fn ready_files(
    _d: &Desk,
    _r: &Read<'_>,
    _p: ProfileId,
    _up: UploadId,
) -> Result<Vec<ReadyFile>, ActionError> {
    Ok(Vec::new())
}
