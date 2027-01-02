//! An upload's files kept as documents

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done, JobId, later};

pub fn keep(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _job: JobId,
    _title: Option<&str>,
    _day: Option<&str>,
    _one: bool,
) -> Result<Done<Vec<DocId>>, ActionError> {
    later()
}
