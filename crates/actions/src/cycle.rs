//! Cycle records turned off and deleted

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What of the deletions is still owed
#[derive(Debug)]
pub struct Owed {}

pub fn turn(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _on: bool) -> Result<Done<()>, ActionError> {
    later()
}

pub fn delete_all(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Done<()>, ActionError> {
    later()
}

/// Deletions still owed; once at every start (`start`), before the sweeps
pub fn pay(_d: &Desk, _c: &Call<'_>, _start: bool) -> Result<Owed, ActionError> {
    later()
}

/// The receiver has deleted its part
pub fn told(_d: &Desk, _c: &Call<'_>, _slot: &str) -> Result<(), ActionError> {
    later()
}
