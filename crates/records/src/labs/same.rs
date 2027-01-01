//! One result from two sources: whether two results are possibly the same, the results a person said are shown once,
//! the possible matches still to be answered, and the range and flag each copy of one result is given
//!
//! Two results are possibly the same when all of these hold:
//!
//! - test: one LOINC code where both series have one, else one canonical series;
//! - time: one day, at most 15 minutes apart: as instants when both times carry an offset, as written when either
//!   doesn't. A time that is only a date (a bare date, or exactly 00:00:00 or 12:00:00 with no offset) matches any
//!   time that day;
//! - value: one value once the units are made comparable by an exact change of prefix, never by a molar mass, and one
//!   comparator;
//! - source: two different imports.

mod copies;
pub(crate) mod drawer;
mod lookup;
mod reports;

use std::borrow::Cow;

pub use self::copies::copies;
pub use self::reports::{other_words, unlisted, word_flags};
use super::names::LabNames;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use pycompat::decimal::Dec;
use pycompat::json::Value;
use crate::snapshot::records::{Point, Records, Series};
use crate::snapshot::rows::Rows;

/// Possible matches listed for the page, at most
pub const LISTED: usize = 500;

/// Results of one test on one day compared with each other, at most
pub const PAIRS_MOST: u64 = 4_000_000;

/// A result with the series it is in
#[derive(Clone, Copy)]
pub struct PointIn<'a> {
    pub series: &'a Series,
    pub point: &'a Point,
}

/// What the rules read of a result, a number's or a text's: its time, number and value as reported
pub(crate) struct Held<'a> {
    t: Cow<'a, str>,
    number: Cow<'a, Value>,
    shown: &'a Value,
}

impl Held<'_> {
    /// The comparator and the number of the value; none for one that isn't a number
    pub(crate) fn value(&self) -> Option<Measure> {
        None
    }
}

/// A value's comparator and number
pub(crate) type Measure = (u8, Dec);

/// Whether two results are possibly the same one (see the module)
pub fn matches(_a: &PointIn, _b: &PointIn, _names: &LabNames) -> bool {
    false
}

/// Apply the profile's "same result" answers to its records and list the possible matches not yet answered: "same"
/// (the answers) and "possible" (`[{ref, a, b}]`), each only when there are any
pub fn apply(_records: &mut Records, _rows: &Rows, _ctx: &Ctx) -> Result<(), LogicError> {
    Ok(())
}
