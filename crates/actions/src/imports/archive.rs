//! The command line's import of a folder or a zip

use std::path::Path;

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What a load brought
#[derive(Debug)]
pub struct Loaded {}

pub fn load_folder(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _unpacked: &Path,
) -> Result<Done<Loaded>, ActionError> {
    later()
}

pub fn load_archive(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _zip: &Path,
) -> Result<Done<Loaded>, ActionError> {
    later()
}
