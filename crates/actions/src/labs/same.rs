//! Two results marked as the same one or not (0.4.2's `crossmatch.decide` and `routes_same.py`).
//!
//! An answer is found by both results' keys in either order, so the pair is one whichever comes first, and a second
//! answer on it replaces the first

use pycompat::json::Value;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Says that the pair of the possible match `reference`, as the page lists it, is the same result, or not and is not to
/// be listed again. Gives the answer's number, for its undo
pub fn decide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _reference: &str,
    _same: bool,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Keeps an answer on the pair of results with these keys, in the caller's write; `sides`: each as it was shown. One
/// kept before on the same pair, in either order, goes
pub fn decide_in(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _keys: (&str, &str),
    _same: bool,
    _sides: Vec<Value>,
) -> Result<i64, ActionError> {
    later()
}

/// Takes an answer back: both results show again, or the possible match does
pub fn undo(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Done<()>, ActionError> {
    later()
}
