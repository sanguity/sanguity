//! Uploads: files on their way in, sealed as they are written

mod clean;
mod finish;
mod ready;
mod room;
mod sealed;

use std::fs::{self, File};
use std::io;
use std::marker::PhantomData;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, PoisonError};

use store::error::StoreError;
use store::files;
use store::rows::ProfileId;
use store::tx::Write;
use vault::key::Keyring;
use vault::stream::Sealer;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

pub use crate::desk::UploadLimits;
pub use crate::done::UploadId;
pub use clean::{clean, sweep_stale};
pub use finish::finish;
pub(crate) use finish::finish_with;
pub(crate) use ready::{ReadyFile, ready_files};
pub(crate) use sealed::SealedFile;

/// An upload as the page is told of it
#[derive(Debug)]
pub struct UploadInfo {
    pub id: UploadId,
    /// receiving, ready or discarded
    pub state: String,
    pub created: i64,
    pub files: u64,
    pub bytes: u64,
    /// The paths of its files
    pub paths: Vec<String>,
}

/// A file taken into an upload
#[derive(Debug)]
pub struct Added {
    /// Its path as it is kept
    pub path: String,
    pub bytes: u64,
}

/// The files one write makes: they stay once it is saved, and are removed, after it is rolled back, where it isn't
pub(crate) struct Written<'w> {
    made: Arc<Mutex<Made>>,
    // it can't outlive the write
    _write: PhantomData<&'w ()>,
}

/// Removes what it holds as it is dropped
#[derive(Default)]
struct Made(Vec<PathBuf>);

impl Drop for Made {
    fn drop(&mut self) {
        for file in &self.0 {
            fs::remove_file(file).ok(); // weakened: one that stays is named by no row, and a start removes it
        }
    }
}

impl<'w> Written<'w> {
    /// For the files of `w`. There is nothing to call once it is saved
    pub(crate) fn of(w: &'w Write<'_>) -> Written<'w> {
        let made = Arc::new(Mutex::new(Made::default()));
        let saved = Arc::clone(&made);
        // run only once the write is saved: otherwise it is dropped, and what is held goes with it
        w.after_commit(move || {
            saved
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .0
                .clear()
        });
        Written {
            made,
            _write: PhantomData,
        }
    }

    /// Makes a new private file at `path`, and the folders on the way to it. An error where something is there by that
    /// name, which stays as it is
    pub(crate) fn make(&mut self, path: &Path) -> Result<File, StoreError> {
        if let Some(folder) = path.parent() {
            files::make_folders(folder)?;
        }
        let file = files::new_private(path)?;
        let mut made = self.made.lock().unwrap_or_else(PoisonError::into_inner);
        made.0.push(path.to_owned());
        Ok(file)
    }

    /// Makes a new sealed file at `path` of what `fill` writes, as [`Written::make`] does
    pub(crate) fn seal<F>(&mut self, path: &Path, ring: &Keyring, fill: F) -> Result<(), StoreError>
    where
        F: FnOnce(&mut Sealer<File>) -> Result<(), StoreError>,
    {
        // the name is taken first, and what is sealed is put in its place
        drop(self.make(path)?);
        let sealed = files::writer_sealed(path, ring, fill);
        if sealed.is_err() {
            // nothing of it stays, whether the write goes on or not
            let mut made = self.made.lock().unwrap_or_else(PoisonError::into_inner);
            made.0.retain(|file| file != path);
            fs::remove_file(path).ok(); // weakened: the error that matters is the one returned
        }
        sealed
    }
}

/// What an upload holds at most, told to anyone signed in
pub fn limits(_d: &Desk, _c: &Call<'_>) -> Result<UploadLimits, ActionError> {
    later()
}

/// Whether an upload of files of these paths and sizes, kept as they are, would be taken
pub fn fits(_d: &Desk, _files: &[(&str, u64)]) -> Result<(), ActionError> {
    Ok(())
}

pub fn create(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Done<UploadId>, ActionError> {
    later()
}

/// Adds the file `rel` from `from`, which is read no further than a byte past what the upload can still take
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _rel: &str,
    _from: &mut dyn io::Read,
) -> Result<Done<Added>, ActionError> {
    later()
}

pub fn info(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
) -> Result<UploadInfo, ActionError> {
    later()
}

pub fn discard(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
) -> Result<Done<()>, ActionError> {
    later()
}

// read here until the actions that use them are written
const _: () = {
    let _ = finish_with; // weakened: only names it
    let _ = (ready_files, ReadyFile::open, SealedFile::damaged); // weakened: only names them
    const _: fn(&ReadyFile) -> (usize, u64, bool) = |f| (f.path.len(), f.bytes, f.zip.is_some());
    let _ = Written::of; // weakened: only names it
    let _ = Written::make; // weakened: only names it
    let _ = Written::seal::<fn(&mut Sealer<File>) -> Result<(), StoreError>>; // weakened: only names it
};

#[cfg(test)]
#[path = "../tests/unit/uploads.rs"]
mod tests;
