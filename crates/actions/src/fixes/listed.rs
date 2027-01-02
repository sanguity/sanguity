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
    /// The numbers of those that can't be read, which are among them: what one changed isn't known then, whether or not
    /// it found its record
    pub unread: Vec<i64>,
}

/// The profile's corrections, oldest first, each with whether it found its record in the records as they are now. Where
/// those can't be put together, for a key that can't be read or for more corrections than can be worked out, none has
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
