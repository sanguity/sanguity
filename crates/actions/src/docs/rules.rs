//! Documents' rules

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// Whether there is more to do in the background
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum More {
    Yes,
    No,
}

/// One step of rules and hashes; call again while [`More::Yes`]
pub fn background(_d: &Desk, _c: &Call<'_>) -> Result<More, ActionError> {
    later()
}
