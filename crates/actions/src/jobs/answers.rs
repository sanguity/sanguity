//! A phone's answers to a review, kept one by one

use pycompat::json::Value;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, JobId, later};

pub fn answer(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _a: &Value,
) -> Result<Done<()>, ActionError> {
    later()
}
