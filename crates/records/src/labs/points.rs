//! A lab result's key and time

use crate::keys::marks::MarkError;
use crate::snapshot::records::Series;
use crate::snapshot::rows::SameResultRow;
use pycompat::json::Value;
use std::collections::BTreeSet;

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
    let _ = (&series, &n, &field);
    None
}

/// What identifies a result across re-imports: its series' key (else name and unit), unit, time and value
pub fn key(series: &Series, point: &Value) -> Result<String, MarkError> {
    let _ = (&series, &point);
    Ok(String::new())
}

/// The point keys of the results the person said are the same as another
pub fn linked(rows: &[SameResultRow]) -> BTreeSet<String> {
    let _ = (&rows,);
    Default::default()
}

/// The pairs of results the person said aren't the same result, by their pair hashes
pub fn not_same(rows: &[SameResultRow]) -> BTreeSet<String> {
    let _ = (&rows,);
    Default::default()
}
