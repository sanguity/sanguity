//! The records collected from the documents of one upload

use std::collections::{BTreeMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::{Object, Value};

use crate::import::{Budget, Notes, Stop, Warning};
use crate::keys::source::Field;
use crate::labs::names::LabNames;

/// A result's code: a LOINC code, or a code system and the code there
#[derive(Clone, PartialEq, Eq, Hash)]
pub enum Coded {
    Loinc(String),
    Other(String, String),
}

/// One lab or vital series as it is collected
#[derive(Default)]
pub struct Series {
    pub unit: String,
    /// Each point with its time
    pub points: Vec<(String, Value)>,
    /// The time and the text of each result that is no number
    pub texts: Vec<(String, String)>,
    pub loinc: Option<String>,
    pub code: Option<(String, String)>,
    /// What it was measured in, where its name doesn't say it is the listed test
    pub apart: String,
    /// The panels its results were in, each with how often
    pub panels: IndexMap<String, usize>,
}

/// One event to add
#[derive(Default)]
pub struct Record<'a> {
    pub t: &'a str,
    pub kind: &'a str,
    pub title: &'a str,
    pub sub: &'a str,
    pub detail: Option<Object>,
    pub end: Option<&'a str>,
    pub key: Option<String>,
    /// What else it says; a field with nothing in it is left out
    pub extra: Vec<(&'static str, Value)>,
}

/// The records of the documents read so far
#[derive(Default)]
pub struct Out {
    pub events: Vec<Object>,
    /// By the event's id
    pub details: BTreeMap<usize, Object>,
    pub labs: IndexMap<String, Series>,
    pub problems: Vec<Object>,
    /// By the minute: the time, the pounds and the source
    pub weights: BTreeMap<String, (String, f64, String)>,
    pub family: Vec<Object>,
    pub warnings: Vec<Warning>,
    /// Keys that more than one entry asked for
    pub shared: HashSet<String>,
    /// Readings in a unit that isn't known: what was measured, the unit, when and the value
    pub odd_units: HashSet<[String; 4]>,
    /// Results the laboratory never made, or took back
    pub left_out: usize,
    pub notes: Notes,
}

impl Out {
    /// `key`, or where another record has it a hash of `fields`; a number after it for the same content again
    pub fn unique(&mut self, key: String, _fields: &[Field]) -> String {
        key
    }

    /// Adds an event and gives its id; none without a time
    pub fn add(&mut self, _record: Record, _b: &mut Budget) -> Result<Option<usize>, Stop> {
        Ok(None)
    }

    /// The series of a test, named as the list names it when it knows it. `code` is the code system and code where the
    /// code isn't LOINC. The same test in another unit has a series of its own.
    pub fn series(
        &mut self,
        _names: &LabNames,
        _test: &str,
        _unit: &str,
        _code: Option<&Coded>,
        _panel: &str,
        _b: &mut Budget,
    ) -> Result<(String, &mut Series), Stop> {
        Err(Stop::Unreadable)
    }
}
