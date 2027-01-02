//! A ready upload's files, as a reader is given them

use std::path::PathBuf;
use std::sync::Arc;

use pycompat::json::Value;
use store::error::StoreError;
use store::rows::ProfileId;
use store::tx::Read;
use vault::key::Keyring;

use super::{READY, SealedFile, UploadId, folder, listed, row};
use crate::desk::Desk;
use crate::done::ActionError;

/// A file of a ready upload
pub(crate) struct ReadyFile {
    /// Its path in the upload
    pub(crate) path: String,
    pub(crate) bytes: u64,
    /// The zip it was unpacked from
    pub(crate) zip: Option<String>,
    at: PathBuf,
}

impl ReadyFile {
    /// The file opened, to be given to a reader. Once the reader has ended, [`SealedFile::damaged`] says whether a part
    /// of it was found damaged
    pub(crate) fn open(&self, ring: &Keyring) -> Result<Arc<SealedFile>, StoreError> {
        Ok(Arc::new(SealedFile::open(&self.at, ring, self.bytes)?))
    }
}

/// The files of the ready upload `up`, as its manifest lists them; none unless it is ready
pub(crate) fn ready_files(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    up: UploadId,
) -> Result<Vec<ReadyFile>, ActionError> {
    let row = row(r, p, up)?;
    if row.state != READY {
        return Ok(Vec::new());
    }
    let sealed = row.manifest.as_ref().ok_or(ActionError::Unreadable)?;
    let Value::Array(entries) = r.open(sealed).map_err(|_| ActionError::Unreadable)?.0 else {
        return Err(ActionError::Unreadable);
    };
    let folder = folder(d, p, up);
    let file = |entry: &Value| {
        let (path, bytes) = listed(entry)?;
        let Value::Object(entry) = entry else {
            return None;
        };
        let Some(Value::Str(name)) = entry.get("f") else {
            return None;
        };
        let zip = match entry.get("z") {
            Some(Value::Str(zip)) => Some(zip.clone()),
            _ => None,
        };
        Some(ReadyFile {
            path,
            bytes,
            zip,
            at: folder.join(name),
        })
    };
    entries
        .iter()
        .map(|entry| file(entry).ok_or(ActionError::Unreadable))
        .collect()
}
