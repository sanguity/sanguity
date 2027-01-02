//! The parts of a save that take its rows and records together. The order they are called in is the module's.

use std::fmt;

use pycompat::json::{Int, Object, Value};
use pycompat::text::lower;

use super::rows::Row;
use super::{MAX_ITEMS, MAX_ROWS, Record, SOURCE};
use crate::Edition;
use crate::import::{Budget, Limits, Stop};
use crate::labs::build::{LabData, build as lab_data};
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
        let TooMany { most, sent, .. } = self;
        write!(
            f,
            "List should have at most {most} items after validation, not {sent}"
        )
    }
}

/// Whether one save holds this many lab rows and records of the other kinds, as sent
pub fn check_limits(rows: usize, items: usize) -> Result<(), TooMany> {
    for (list, sent, most) in [("rows", rows, MAX_ROWS), ("items", items, MAX_ITEMS)] {
        if sent > most {
            return Err(TooMany { list, most, sent });
        }
    }
    Ok(())
}

/// The lab data of the rows that read, with the names the profile is read with; none where no row does. The results'
/// series are in the order of [`Row::good`].
pub fn lab_rows(rows: &[Row], names: &LabNames, edition: Edition) -> Result<Option<LabData>, Stop> {
    let results: Vec<_> = rows.iter().filter_map(Row::good).cloned().collect();
    if results.is_empty() {
        return Ok(None);
    }
    let mut budget = Budget::new(Limits::of(edition));
    lab_data(results, SOURCE, SOURCE, names, &mut budget).map(Some)
}

/// The number the records' events are counted on from: the highest id among the lab data's events, 0 for none
pub fn event_base(lab: &Value) -> i64 {
    let ids = list(lab, "events");
    let ids = ids.iter().filter_map(|event| match event {
        Value::Object(event) => match event.get("id") {
            Some(Value::Int(Int::Small(id))) => Some(*id),
            _ => None,
        },
        _ => None,
    });
    ids.max().unwrap_or(0)
}

/// Each row and then each record that can't be read, in words. Take it after every [`Record::refuse`].
pub fn problems(rows: &[Row], records: &[Record]) -> Vec<String> {
    let mut out: Vec<String> = rows
        .iter()
        .filter(|row| !row.problems.is_empty())
        .map(|row| format!("Row {} {}.", row.n, row.problems.join("; ")))
        .collect();
    let refused = records.iter().filter(|r| !r.ok());
    out.extend(refused.map(|r| {
        let label = lower(r.of.map_or("record", |kind| kind.label()));
        format!("Record {} ({label}) {}.", r.n, r.problems.join("; "))
    }));
    out
}

fn list(data: &Value, part: &str) -> Vec<Value> {
    match data {
        Value::Object(data) => match data.get(part) {
            Some(Value::Array(items)) => items.clone(),
            _ => Vec::new(),
        },
        _ => Vec::new(),
    }
}

/// The lab rows' data (null for none) and the records' data as one object
pub fn combine(lab: &Value, items: &Value) -> Value {
    let both = |part: &str| {
        let mut all = list(lab, part);
        all.extend(list(items, part));
        Value::Array(all)
    };
    let mut details = Object::new();
    for data in [lab, items] {
        if let Value::Object(data) = data
            && let Some(Value::Object(held)) = data.get("details")
        {
            for (id, detail) in held.iter() {
                details.insert(id.as_str().to_owned(), detail.clone());
            }
        }
    }
    let mut out = Object::from([
        ("events", both("events")),
        ("labs", both("labs")),
        ("costs", both("costs")),
        ("details", Value::Object(details)),
    ]);
    if let Value::Object(items) = items {
        for (key, value) in items.iter() {
            if !["events", "details", "labs", "costs"].contains(&key.as_str()) {
                out.insert(key.as_str().to_owned(), value.clone());
            }
        }
    }
    Value::Object(out)
}
