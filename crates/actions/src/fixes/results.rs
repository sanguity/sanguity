//! A lab result shown on another day

use pycompat::json::Object;
use store::rows::ProfileId;
use store::tx::Write;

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

/// What a result's correction holds: the day it is to show on, how far that is from its time as it came in, in days and
/// minutes, what the result was, and the word it shares with those made at once with it
pub(crate) fn day_value(
    _day: &str,
    (_days, _mins): (i64, i64),
    _was: Object,
    _batch: Option<&str>,
) -> Object {
    Object::new()
}

/// Writes a result's correction, a [`day_value`], in place of any other of it. None where the result is as it came in:
/// no correction is left. One that can't be read is not written over. The records' revision is left to the caller
pub(crate) fn put_day(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _value: Object,
) -> Result<Option<i64>, ActionError> {
    later()
}

// read here until the corrections are written with them
const _: () = {
    let _ = (day_value, put_day); // weakened: only names it
};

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
