//! A unit chosen for results that can't be converted to their test's (0.4.2's `unitchoices.py`, `look.choose_unit` and
//! the units of `routes_look.py`).
//!
//! Such results are charted under their test's name with their unit, and the person says what they are: kept apart, the
//! chart's unit written another way, or another test, which is a lab name match. A choice is found by the test, its code
//! or else its name, and the unit's comparable form

use std::fmt;

use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What a person says of a test's results in a unit
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Chosen<'a> {
    /// Kept as a chart of their own
    Apart,
    /// In the chart's unit, written another way
    Alias,
    /// Another test's: one of those offered
    Other(&'a str),
}

/// The type's name only: it can hold a lab name
impl fmt::Debug for Chosen<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
}

/// What a choice did
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Made {
    /// The choice's number, for its undo
    Kept(i64),
    /// The change of the lab name matches, undone as any is ([`names::undo`]), and the results it filed anew
    Matched { change: i64, results: i64 },
}

/// A choice as it is kept
#[derive(Clone, Copy)]
pub struct Choice<'a> {
    pub test: &'a str,
    pub code: Option<&'a str>,
    pub unit: &'a str,
    /// The results are the chart's unit written another way; else kept apart
    pub alias: bool,
    /// The chart's unit it was made against
    pub to_unit: &'a str,
}

/// The type's name only: it holds what a test is called, its code and units
impl fmt::Debug for Choice<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
}

/// Says what the results of the item `reference` are, as Waiting for you lists it now
pub fn choose(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _reference: &str,
    _chosen: Chosen<'_>,
) -> Result<Done<Made>, ActionError> {
    later()
}

/// Takes a choice back: its results are asked about again
pub fn undo(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Done<()>, ActionError> {
    later()
}

/// Keeps a choice in the caller's write, which moves the records' revision; `import`: the one whose review made it. One
/// for the same test and the same form of the unit is changed in place, noting this import and used by none since
pub fn write(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _choice: &Choice<'_>,
    _import: Option<i64>,
) -> Result<i64, ActionError> {
    later()
}

/// Marks choices as used by another import: the undo of the one that made them leaves them
pub fn used(_w: &Write<'_>, _c: &Call<'_>, _p: ProfileId, _ids: &[i64]) -> Result<(), ActionError> {
    later()
}

/// In the undo of an import: forgets the choices its review made that no other import has used. Says how many
pub fn forget(_w: &Write<'_>, _p: ProfileId, _import: i64) -> Result<usize, ActionError> {
    later()
}
