//! Scanned pages, and lab results out of a stored document

use pycompat::json::Value;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, JobId, later};
use crate::jobs::review::Review;

/// A scanned page's picture
pub fn page(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _n: u32,
) -> Result<Vec<u8>, ActionError> {
    later()
}

/// A scan's rows
pub fn decide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _sent: &Value,
) -> Result<Done<Review>, ActionError> {
    later()
}

/// Lab results out of a stored document
pub fn read_document(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _doc: &str,
) -> Result<Done<JobId>, ActionError> {
    later()
}
