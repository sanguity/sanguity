//! The visit summary's lab results: every import's series of one name and unit put together, the results given in
//! words, and the out-of-range list and the trends made of them

use std::collections::BTreeSet;
use std::fmt;
use std::rc::Rc;

use indexmap::{IndexMap, IndexSet};
use pycompat::json::Value;
use pycompat::zone::Zone;

use super::Moment;
use crate::calc::ranges::Config;
use crate::snapshot::records::{Map, Records};

/// What a trend's change says from or to a value given as a bound
pub const NOT_WORKED_OUT: &str = "not worked out";

/// A result as the summary reads it
#[derive(Clone)]
pub struct Point {
    /// The time as the record gives it
    pub at: Value,
    /// The day it is on for the person reading, and the day as written
    pub day: String,
    pub written: String,
    /// The number, null where there is none
    pub value: Value,
    pub low: Value,
    pub high: Value,
    /// "H", "L", "A" or ""
    pub flag: String,
    /// The value as reported
    pub text: String,
    /// Whether the range is one from settings
    pub from_settings: bool,
    /// Which side of a one-sided range leaves its limit out, "<" or ">"
    pub edge: String,
    /// What was reported, where it is shown in another unit
    pub reported: Option<String>,
    /// Whether its lab called it critical
    pub critical: bool,
    /// Whether every one of its lab events was hidden by hand
    pub unlisted: bool,
    pub unit: Rc<str>,
    sources: Vec<Rc<str>>,
    when: Moment,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Point {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Point")
    }
}

impl Point {
    /// The imports it came from, each once
    pub fn source(&self) -> String {
        String::new()
    }

    pub fn value_text(&self) -> String {
        String::new()
    }

    /// "High", "Low" or "Flagged" by the result's flag, or none
    pub fn out_of_range(&self) -> Option<&'static str> {
        None
    }

    /// "0.7–1.3", "≤ 5"; "(settings)" after a range from settings
    pub fn range_text(&self) -> String {
        String::new()
    }

    /// The range it is judged against, in words with its source
    pub fn own_range(&self) -> [String; 2] {
        Default::default()
    }
}

/// A range's limits in words, "" with neither; `edge` says which leaves its own limit out
pub fn range_words(_low: &Value, _high: &Value, _edge: &str) -> String {
    String::new()
}

pub fn flag_said(_flag: &str) -> Option<&'static str> {
    None
}

/// A result from `unit` into `to`, its value being value x a + b: its value, its text and its range, what was reported
/// kept as its "reported" text. None where a number would pass the largest there is.
pub fn convert(_p: &Point, _unit: &str, _to: &str, _a: f64, _b: f64) -> Option<Point> {
    None
}

/// A lab in one unit
pub struct Unit {
    pub name: Rc<str>,
    pub unit: Rc<str>,
    pub points: Vec<Point>,
    /// The tests its results are of, as the records chart them
    pub tests: BTreeSet<String>,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Unit {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unit")
    }
}

/// Each lab by its name: its units, the one with the latest result first
pub type Series = IndexMap<Rc<str>, Vec<Unit>>;

/// Every series of every lab: each name's, then its other units'
pub fn each(series: &Series) -> impl Iterator<Item = &Unit> {
    series.values().flatten().take(0)
}

/// The latest of results (oldest first) up to today, else, with all of them dated ahead, the last
pub fn latest<'a, T>(_results: &[&'a T], _day: impl Fn(&T) -> &str, _now: &str) -> Option<&'a T> {
    None
}

/// Every import's series of a name and unit put together, each result keeping its own range, then judged. A series in a
/// unit that converts exactly to its test's first series' is put in that one's unit first. `now`: today, where a result
/// dated after it isn't a unit's latest while it has another.
pub fn series(
    _records: Option<&Records>,
    _own: &Config,
    _zone: &Zone,
    _now: Option<&str>,
) -> Series {
    Series::new()
}

/// The names of the series that picks (key labs, labs picked for a summary) stand for: each pick's own, then its test's
/// in units that can't be converted to its chart's
pub fn picked<'a>(_series: &'a Series, _picks: &[&str]) -> Vec<&'a str> {
    Vec::new()
}

// ---------------------------------------------------------------- results given in words

/// A result given in words, with the flag its own report gives it
#[derive(Clone)]
pub struct Word {
    pub at: Value,
    pub day: String,
    pub written: String,
    pub text: String,
    /// "" where its report flags it neither way
    pub flag: String,
    pub range: String,
    /// Whether it can't be told if its report flags it
    pub unknown: bool,
    /// Whether its report expects other words
    pub other: bool,
    pub range_unknown: bool,
    sources: IndexSet<Rc<str>>,
    when: Moment,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Word {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Word")
    }
}

impl Word {
    pub fn source(&self) -> String {
        String::new()
    }
}

/// The results in words, which the series leave out: each name's oldest first; one from two imports (the same time and
/// words) once, with the flag either report gives it
pub fn words(_records: Option<&Records>, _zone: &Zone) -> IndexMap<Rc<str>, Vec<Word>> {
    IndexMap::new()
}

/// What the lab sections are made from
pub struct Period<'a> {
    pub series: &'a Series,
    pub words: &'a IndexMap<Rc<str>, Vec<Word>>,
    pub named: &'a dyn Fn(&str) -> String,
    pub since: &'a str,
    pub now: &'a str,
    pub format: &'a str,
}

impl Period<'_> {
    /// What is said under either table of what was not looked at: results dated ahead, and results in words that may
    /// be flagged or not
    pub fn unjudged(&self, _out: &mut Map) {}
}

/// The words for the tests with results in words that may be flagged or not
pub fn not_judged(_names: &[String]) -> String {
    String::new()
}
