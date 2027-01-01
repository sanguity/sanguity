//! A lab result's key and time

use std::collections::BTreeSet;

use pycompat::json::Value;

use super::names::truthy;
use crate::base::names::EDITED_DAY;
use crate::calc::units::ASKED;
use crate::keys::marks::{MarkError, point_key};
use crate::snapshot::records::{Map, Point, Series};
use crate::snapshot::rows::SameResultRow;

/// Which of a series' lists a result is in
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Field {
    /// "pts"
    Numbers,
    /// "txt"
    Texts,
}

/// Result `n` of a series at the time it was imported with, before a fix of its date
pub fn at(series: &Series, n: usize, field: Field) -> Option<Value> {
    let (point, mark) = match field {
        Field::Numbers => (
            series.points.get(n).cloned().map(Point::write)?,
            n.to_string(),
        ),
        Field::Texts => match series.rest.get("txt") {
            Some(Value::Array(texts)) => (texts.get(n)?.clone(), format!("t{n}")),
            _ => return None,
        },
    };
    let was = match series.rest.get(EDITED_DAY) {
        Some(Value::Object(marks)) => match marks.get(&mark) {
            Some(Value::Object(edit)) => edit.get("t").filter(|t| truthy(t)),
            _ => None,
        },
        _ => None,
    };
    Some(match (point, was) {
        (Value::Array(mut items), Some(t)) => {
            if let Some(first) = items.first_mut() {
                *first = t.clone();
            }
            Value::Array(items)
        }
        (point, _) => point,
    })
}

/// What identifies a result across re-imports: its series' key (else name and unit), unit, time and value
pub fn key(series: &Series, point: &Value) -> Result<String, MarkError> {
    // what the key is made of, as the series would be written
    let mut held = Map::new();
    for name in ["key", "unit", "name", ASKED] {
        if let Some(value) = series.rest.get(name) {
            held.insert(name, value.clone());
        }
    }
    if let Some(unit) = &series.unit {
        held.insert("unit", Value::Str(unit.to_string()));
    }
    if !series.name.is_empty() {
        held.insert("name", Value::Str(series.name.to_string()));
    }
    point_key(&Value::Object(held), point)
}

/// The point keys of the results the person said are the same as another
pub fn linked(rows: &[SameResultRow]) -> BTreeSet<String> {
    let linked = rows.iter().filter(|row| row.same == 1);
    linked
        .flat_map(|row| [row.a_key.to_string(), row.b_key.to_string()])
        .collect()
}

/// The pairs of results the person said aren't the same result, by their pair hashes
pub fn not_same(rows: &[SameResultRow]) -> BTreeSet<String> {
    let apart = rows.iter().filter(|row| row.same == 0);
    apart.map(|row| row.pair.to_string()).collect()
}
