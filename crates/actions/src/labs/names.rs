//! Two lab names matched, for this profile or for every profile (0.4.2's `labmap.py` and `routes_labmaps.py`).
//!
//! A match says which of the profile's tests a name as a lab reported it stands for, or that it is a test of its own
//! (no target). A profile's own is used before one for every profile, which only an admin changes. A change of the
//! profile's keeps the matches as they were before and after it, for its undo, and which series it files under another
//! test: the records are never written over

use std::fmt;

use pycompat::json::Object;
use records::review::labs::Match;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Every name charted under one of the profile's tests, matched to another
#[derive(Clone, Copy)]
pub struct New<'a> {
    /// The test as the profile charts it
    pub name: &'a str,
    /// One of its tests; None: kept as a test of its own
    pub target: Option<&'a str>,
    /// Its saved results are filed anew too
    pub refile: bool,
}

/// The type's name only: it holds lab names
impl fmt::Debug for New<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
}

/// What a match is changed to
#[derive(Clone, Copy)]
pub struct Change<'a> {
    pub target: Option<&'a str>,
    pub refile: bool,
    /// Kept as it is: only where `target` is still the match's
    pub keep: bool,
}

/// The type's name only: it holds a lab name
impl fmt::Debug for Change<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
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

/// A match for every profile as an admin's change left it
pub struct Every {
    /// As 0.4.2's page has it, without its importer's label
    pub shown: Object,
    /// The change, for its undo, where it was made from a profile's page
    pub change: Option<i64>,
}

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

/// Undoes a change of the profile's own matches: they are as they were before it, and the series charted where they were
pub fn undo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _change: i64,
) -> Result<Done<()>, ActionError> {
    later()
}

/// A match for every profile goes to another test, is kept as a test of its own, or is kept as it is. It applies to
/// later imports
pub fn change_every(
    _d: &Desk,
    _c: &Call<'_>,
    _from: Option<ProfileId>,
    _id: i64,
    _target: Option<&str>,
    _kept: bool,
) -> Result<Done<Every>, ActionError> {
    later()
}

/// Forgets a match for every profile. Gives the change, for its undo, where it was made from a profile's page
pub fn remove_every(
    _d: &Desk,
    _c: &Call<'_>,
    _from: Option<ProfileId>,
    _id: i64,
) -> Result<Done<Option<i64>>, ActionError> {
    later()
}

/// Undoes an admin's change of a match for every profile, made from `p`'s page
pub fn undo_every(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _change: i64,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Keeps the matches a review made (`records::review::labs::remember` and `keep_review`) as the profile's own, in the
/// write that saves its import. With none for `import` nothing else was saved, and no undo of an import takes them
/// back. One remembered meanwhile wins, but for one still to check where the review replaces it. Says how many were kept
pub fn remember(
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _matches: &[Match],
    _import: Option<i64>,
) -> Result<usize, ActionError> {
    later()
}

/// Marks remembered matches, the profile's own or for every profile, as used by another import: the undo of the one that
/// made them leaves them
pub fn used(_w: &Write<'_>, _c: &Call<'_>, _p: ProfileId, _ids: &[i64]) -> Result<(), ActionError> {
    later()
}

/// In the undo of an import: forgets the matches its review made that no other import has used and nobody has changed.
/// Says how many
pub fn forget(_w: &Write<'_>, _p: ProfileId, _import: i64) -> Result<usize, ActionError> {
    later()
}

/// In the deletion of a profile, before its rows go: forgets its own matches, and no other's. Says how many
pub fn forget_profile(_w: &Write<'_>, _p: ProfileId) -> Result<usize, ActionError> {
    later()
}
