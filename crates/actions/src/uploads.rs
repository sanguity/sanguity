//! Uploads: files on their way in, sealed as they are written

use std::fs::File;
use std::io;
use std::marker::PhantomData;
use std::path::Path;

use pycompat::date::DateTime;
use store::error::StoreError;
use store::rows::ProfileId;
use store::tx::Write;
use vault::key::Keyring;
use vault::stream::Sealer;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

pub use crate::desk::UploadLimits;
pub use crate::done::UploadId;

/// An upload as the page is told of it
#[derive(Debug)]
pub struct UploadInfo {}

/// The files one write makes: they stay once it is saved, and are removed, after it is rolled back, where it isn't
pub(crate) struct Written<'w> {
    // it can't outlive the write
    _write: PhantomData<&'w ()>,
}

impl<'w> Written<'w> {
    /// For the files of `w`. There is nothing to call once it is saved
    pub(crate) fn of(_w: &'w Write<'_>) -> Written<'w> {
        Written {
            _write: PhantomData,
        }
    }

    /// Makes a new private file at `path`, and the folders on the way to it. An error where something is there by that
    /// name, which stays as it is
    pub(crate) fn make(&mut self, _path: &Path) -> Result<File, StoreError> {
        Err(StoreError::Busy)
    }

    /// Makes a new sealed file at `path` of what `fill` writes, as [`Written::make`] does
    pub(crate) fn seal<F>(
        &mut self,
        _path: &Path,
        _ring: &Keyring,
        _fill: F,
    ) -> Result<(), StoreError>
    where
        F: FnOnce(&mut Sealer<File>) -> Result<(), StoreError>,
    {
        Ok(())
    }
}

pub fn create(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Done<UploadId>, ActionError> {
    later()
}

/// Adds the file `rel` from `from`, and says how many bytes it was
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _rel: &str,
    _from: &mut dyn io::Read,
) -> Result<Done<u64>, ActionError> {
    later()
}

pub fn finish(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _unzip: bool,
) -> Result<Done<UploadInfo>, ActionError> {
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

/// At a start: the uploads nothing will finish are removed, and counted
pub fn clean(_d: &Desk, _now: DateTime) -> Result<u64, ActionError> {
    later()
}

// read here until the actions that use them are written
const _: () = {
    let _ = Written::of;
    let _ = Written::make;
    let _ = Written::seal::<fn(&mut Sealer<File>) -> Result<(), StoreError>>;
};
