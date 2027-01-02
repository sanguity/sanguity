//! An import undone

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What an undo took back
#[derive(Debug)]
pub struct Undone {}

pub fn undo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _import: i64,
    _at: Option<i64>,
) -> Result<Done<Undone>, ActionError> {
    later()
}
