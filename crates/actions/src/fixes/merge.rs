//! Two entries made one

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Folds entry `other` into entry `event`, so that the two are one: the first keeps all it has, and is given what it
/// lacks. What is set on a medication stays by the name it has, whichever of the two is its record
pub fn merge(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _other: Option<i64>,
) -> Result<Done<i64>, ActionError> {
    later()
}
