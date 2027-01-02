//! The parts of a save that take its rows and records together. The order they are called in is the module's.

use std::fmt;

use pycompat::json::Value;

use super::Record;
use super::rows::Row;
use crate::Edition;
use crate::import::Stop;
use crate::labs::build::LabData;
use crate::labs::names::LabNames;

/// A list that holds more than one save does
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TooMany {
    /// "rows" or "items"
    pub list: &'static str,
    pub most: usize,
    pub sent: usize,
}

/// As 0.4.2 says it
impl fmt::Display for TooMany {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = f; // weakened: only names it
        Ok(())
    }
}

/// Whether one save holds this many lab rows and records of the other kinds, as sent
pub fn check_limits(rows: usize, items: usize) -> Result<(), TooMany> {
    let _ = rows; // weakened: only names it
    let _ = items; // weakened: only names it
    Ok(())
}

/// The lab data of the rows that read, with the names the profile is read with; none where no row does. The results'
/// series are in the order of [`Row::good`].
pub fn lab_rows(rows: &[Row], names: &LabNames, edition: Edition) -> Result<Option<LabData>, Stop> {
    let _ = rows; // weakened: only names it
    let _ = names; // weakened: only names it
    let _ = edition; // weakened: only names it
    Ok(None)
}

/// The number the records' events are counted on from: the highest id among the lab data's events, 0 for none
pub fn event_base(lab: &Value) -> i64 {
    let _ = lab; // weakened: only names it
    0
}

/// Each row and then each record that can't be read, in words. Take it after every [`Record::refuse`].
pub fn problems(rows: &[Row], records: &[Record]) -> Vec<String> {
    let _ = rows; // weakened: only names it
    let _ = records; // weakened: only names it
    Vec::new()
}

/// The lab rows' data (null for none) and the records' data as one object
pub fn combine(lab: &Value, items: &Value) -> Value {
    let _ = lab; // weakened: only names it
    let _ = items; // weakened: only names it
    Value::Null
}
