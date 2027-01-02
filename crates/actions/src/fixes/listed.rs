//! The corrections as the page lists them, and the entries that look like one

use pycompat::json::{Object, Value};
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// The profile's corrections, for the page
pub struct Listed {
    /// Each with whether it found its record and what it changed, oldest first
    pub edits: Vec<Value>,
    /// How many of them can't be read: each is among them, and stays as it is saved
    pub unread: u64,
}

/// The profile's corrections, oldest first, each with whether it found its record in the records as they are now
pub fn listing(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Listed, ActionError> {
    later()
}

/// The entries that look like entry `event`, offered for a change made to them all at once, as their route answers
pub fn similar_entries(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
) -> Result<Object, ActionError> {
    later()
}
