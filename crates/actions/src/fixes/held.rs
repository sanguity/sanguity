//! What a correction keeps of what its record held, which tells it from others with its key

use pycompat::json::Value;
use store::rows::ProfileId;
use store::tx::Read;

use crate::done::ActionError;

/// What each text that is kept or read is counted as, for itself
pub(super) const A_TEXT: usize = 32;

/// What lab days and lab events hold, by which a correction finds its own of those that share its key
pub(super) struct Holding;

impl Holding {
    pub(super) fn new(_most: usize) -> Holding {
        Holding
    }

    /// What record `id` holds now
    pub(super) fn of(
        &mut self,
        _r: &Read<'_>,
        _p: ProfileId,
        _id: i64,
        _kind: &str,
    ) -> Result<Vec<Value>, ActionError> {
        Ok(Vec::new())
    }
}

// read here until the corrections are written with them
const _: () = {
    let _ = (A_TEXT, Holding::new, Holding::of); // weakened: only names it
};
