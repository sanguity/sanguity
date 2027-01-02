//! What a stop left behind

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// What a sweep removed
#[derive(Debug)]
pub struct Swept {}

/// At a start: files and uploads nobody names
pub fn sweep(_d: &Desk, _c: &Call<'_>) -> Result<Swept, ActionError> {
    later()
}
