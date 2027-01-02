//! Finishing an upload: its zips are unpacked, its exports of Apple Health written again without what isn't kept, the

use pycompat::json::Object;
use store::rows::ProfileId;

use super::{UploadId, UploadInfo};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// No more files: each zip that was sent is unpacked, into a folder named after it, or at the top where it is the only
/// file; the exports of Apple Health are written again without what isn't kept; the whole is checked; and the upload is
/// ready. A refusal leaves it as it was, but where an export couldn't be written again: then it is discarded.
///
/// Only the account that began the upload finishes it, one of its uploads at a time, within a time for the whole
pub fn finish(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _unzip: bool,
) -> Result<Done<UploadInfo>, ActionError> {
    later()
}

/// [`finish`] for an action that brings the files itself: `line` is what its activity line says beside the upload, or
/// None for no line
pub(crate) fn finish_with(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _unzip: bool,
    _line: Option<&Object>,
) -> Result<Done<UploadInfo>, ActionError> {
    later()
}
