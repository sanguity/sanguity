//! An entry hidden, renamed, dated anew, no longer a stay or moved to another category, by itself or with those like it

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What is changed with the open entry
#[derive(Debug, Clone, Copy, Default)]
pub struct Alike<'a> {
    /// The entries like it that are changed too ([`super::similar_entries`]), by their ids
    pub also: &'a [i64],
    /// Whether what comes in later from its source is moved to the category too
    pub rule: bool,
}

/// The corrections a rename or a change of category made
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Made {
    /// The open entry's
    pub id: i64,
    /// Every entry's, the open one's first, where others or a rule were asked for with it
    pub ids: Option<Vec<i64>>,
    /// The rule's
    pub rule: Option<i64>,
}

/// Leaves an entry out of the records, until this is undone. A lab day takes the lab events on it with it
pub fn hide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Says that a hospital stay was none: a visit, with no end
pub fn not_stay(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Gives an entry another date, YYYY-MM-DD, with a time where that is known; its end moves with it. A lab day's or a lab
/// event's moves all of its results, in Labs as on the Timeline
pub fn date(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _t: &str,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Gives an entry another title, and at once those like it that are asked for. A medication's takes with it what is set
/// on the medication
pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _title: &str,
    _others: Alike<'_>,
) -> Result<Done<Made>, ActionError> {
    later()
}

/// Moves an entry to another category, `k`, and at once those like it that are asked for; with a rule, those like it
/// that come in later from the same source too
pub fn kind(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _event: i64,
    _k: &str,
    _others: Alike<'_>,
) -> Result<Done<Made>, ActionError> {
    later()
}
