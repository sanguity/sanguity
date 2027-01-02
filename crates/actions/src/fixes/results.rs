//! A lab result shown on another day

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// A result to show on another day: one moved before, by its correction, or one as the page shows it
#[derive(Clone, Copy, Default)]
pub struct ResultDay<'a> {
    /// YYYY-MM-DD, the day it is to show on
    pub day: &'a str,
    /// How far that is from its time as it came in, as its viewer sees both: in days, and the minutes of a clock change
    pub days: Option<i64>,
    pub mins: Option<i64>,
    /// The correction that moved it before; what follows isn't asked then
    pub edit: Option<i64>,
    pub import: Option<i64>,
    pub test: Option<&'a str>,
    pub unit: Option<&'a str>,
    pub t: Option<&'a str>,
    pub value: Option<&'a str>,
}

/// The type's name only: it holds a result
impl std::fmt::Debug for ResultDay<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("ResultDay")
    }
}

/// Shows one lab result on another day, its time of day kept. None for one moved back to its own day: nothing is left
/// to undo
pub fn move_result(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _sent: &ResultDay<'_>,
) -> Result<Done<Option<i64>>, ActionError> {
    later()
}
