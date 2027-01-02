//! The jobs in their turn

use std::time::Duration;

use pycompat::date::DateTime;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, JobId, UploadId, later};

/// How one turn of a job ended
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ran {
    Review,
    Done,
    Ended,
    Again(Duration),
    NotItsTurn,
}

pub fn start(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _up: UploadId,
    _importer: Option<&str>,
    _title: Option<&str>,
) -> Result<Done<JobId>, ActionError> {
    later()
}

/// Once at a start: what a stop left is ended, and the jobs to run are given
pub fn recover(_d: &Desk, _now: DateTime) -> Result<Vec<JobId>, ActionError> {
    later()
}

/// One turn: reads to a review, or saves what was confirmed
pub fn run(_d: &Desk, _c: &Call<'_>, _job: JobId) -> Result<Ran, ActionError> {
    later()
}

/// Ends a read under way
pub fn stop(_d: &Desk, _job: JobId) -> bool {
    false
}

pub fn cancel(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
) -> Result<Done<()>, ActionError> {
    later()
}
