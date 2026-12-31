//! Results as the records the app loads. Not yet written.

use pycompat::json::Value;

use super::names::LabNames;
use super::row::LabResult;
use crate::import::{Budget, Stop};

/// The results with repeats left out, and how many were
pub fn dedupe(r: Vec<LabResult>) -> (Vec<LabResult>, usize) {
    (r, 0)
}

pub fn labitem_key(_r: &LabResult) -> String {
    String::new()
}

pub fn day_title(_n: usize) -> String {
    String::new()
}

pub fn day_sub(_orders: &[&str]) -> String {
    String::new()
}

pub fn build(
    _r: &[LabResult],
    _source: &str,
    _sub: &str,
    _n: &LabNames,
    _b: &mut Budget,
) -> Result<Value, Stop> {
    Ok(Value::Null)
}
