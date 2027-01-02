//! Two lab names matched, for this profile or for every profile (0.4.2's `labmap.py` and `routes_labmaps.py`).
//!
//! A match says which of the profile's tests a name as a lab reported it stands for, or that it is a test of its own
//! (no target). A profile's own is used before one for every profile, which only an admin changes. A change of the
//! profile's keeps the matches as they were before and after it, for its undo, and which series it files under another
//! test: the records are never written over

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Every name charted under one of the profile's tests, matched to another
#[derive(Debug, Clone, Copy)]
pub struct New<'a> {
    /// The test as the profile charts it
    pub name: &'a str,
    /// One of its tests; None: kept as a test of its own
    pub target: Option<&'a str>,
    /// Its saved results are filed anew too
    pub refile: bool,
}

/// What a match is changed to
#[derive(Debug, Clone, Copy)]
pub struct Change<'a> {
    pub target: Option<&'a str>,
    pub refile: bool,
    /// Kept as it is: only where `target` is still the match's
    pub keep: bool,
}

/// What a change did
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Matched {
    /// The change, for its undo
    pub change: i64,
    /// The matches it made or changed
    pub matches: Vec<i64>,
    /// The saved series filed anew, and their results
    pub series: usize,
    pub results: i64,
}

// ---------------------------------------------------------------- a change

/// Every name, unit and source charted under one of the profile's tests, matched to another or kept as its own
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _new: &New<'_>,
) -> Result<Done<Matched>, ActionError> {
    later()
}

/// One of the profile's own matches goes to another of its tests, is kept as a test of its own, or is kept as it is
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _to: &Change<'_>,
) -> Result<Done<Matched>, ActionError> {
    later()
}

/// Forgets one of the profile's own matches: the next import of that name asks again, and the results stay where they
/// are charted. Gives the change, for its undo
pub fn remove(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Done<i64>, ActionError> {
    later()
}

// ---------------------------------------------------------------- undo

/// Undoes a change of the profile's own matches: they are as they were before it, and the series charted where they were
pub fn undo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _change: i64,
) -> Result<Done<()>, ActionError> {
    later()
}
