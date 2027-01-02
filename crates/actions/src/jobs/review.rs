//! What a person is shown before an import is saved, and their yes

use pycompat::json::Value;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, JobId, later};

/// What the review shows, with the job's state
pub struct Review {}

/// What the person agreed to, as it was sent
pub struct Answers {
    pub sent: Value,
}

pub fn review(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _job: JobId) -> Result<Review, ActionError> {
    later()
}

/// [`run`](crate::jobs::run) then saves it
pub fn confirm(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _a: &Answers,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Another way of reading the same file
pub fn reread(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _how: &Value,
) -> Result<Done<()>, ActionError> {
    later()
}
