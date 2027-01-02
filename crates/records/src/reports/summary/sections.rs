//! The visit summary's other sections, and what is said under its tables

use pycompat::json::Value;
use pycompat::zone::Zone;

use crate::error::LogicError;
use crate::snapshot::records::{Map, Records};

pub const CONDITIONS_NOTE: &str = "As the records list them, with the status each gives.";
pub const ALLERGIES_NOTE: &str = "As recorded; none listed doesn't mean none.";
pub const BOUND_NOTE: &str =
    " A value given as a bound (“<15”) is out of range only where every value it stands for is.";
/// What a ◆ is, said where there's one
pub const FLAGGED_NOTE: &str = " Flagged: flagged on its own report without saying high or low, its value inside its range or with none given.";
pub const WORDS_NOTE: &str = " A result given in words is listed where its own report flags it.";

/// The appointments from today on, soonest first: each as the records have it, and as the summary lists it
pub fn upcoming<'a>(_records: Option<&'a Records>, _now: &str, _zone: &Zone) -> Vec<(&'a Map, Map)> {
    Vec::new()
}

/// The visits before today, the latest first: `{date, title, sub}`
pub fn visits(_records: Option<&Records>, _now: &str, _zone: &Zone) -> Vec<Map> {
    Vec::new()
}

/// An allergy's severity, criticality and what other records say of its end, in one cell, as recorded
pub fn allergy_level(_row: &Map) -> String {
    String::new()
}

/// What the Allergies section says with none listed: the record of none known in its own words and its source; ""
/// when there are allergies
pub fn allergy_none(_any: bool, _none: &str, _source: &str) -> String {
    String::new()
}

/// A row for each relative. An error where the records' family history couldn't be made: the person's own entries alone
/// aren't the history.
pub fn family(_records: Option<&Records>) -> Result<Value, LogicError> {
    Ok(Value::Null)
}

/// What a chart's band and marks are, for charts of these trend rows (their "spark")
pub fn band_note(_drawn: &[&Value]) -> String {
    String::new()
}

/// What the tables' and the charts' flags are judged against, said under each: a key for each section that has
/// something to say
pub fn notes(_out: &Map) -> Map {
    Map::new()
}

/// What the out-of-range list says with nothing in it: none are, but for the results that came with no range to be
/// outside of and those in words that can't be told, and which tests have results dated ahead of today
pub fn none_out(_out: &Map) -> String {
    String::new()
}
