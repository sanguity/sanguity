//! A person's own targets for home readings, as `server/targets.py` reads them. Sanguity never suggests one; with none
//! entered nothing changes anywhere.

use pycompat::json::Value;

use crate::snapshot::ctx::Settings;
use crate::snapshot::records::Map;

/// A measure: its id, name, the unit it is kept in and the places shown
pub struct Measure {
    pub id: &'static str,
    pub name: &'static str,
    pub unit: &'static str,
    pub places: i32,
}

pub const MEASURES: &[Measure] = &[];

/// One pair of bounds: "sys" or "dia" for blood pressure, else ""
pub struct Band {
    pub part: &'static str,
    pub low: Value,
    pub high: Value,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Side {
    Within,
    High,
    Low,
}

/// A day's CGM readings below, in and above a range
#[derive(Clone, Copy, PartialEq)]
pub struct Counts {
    pub below: f64,
    pub inside: f64,
    pub above: f64,
    pub total: f64,
}

/// `{measure: target}` from the person's settings
pub fn of(settings: &Settings) -> Map {
    let _ = settings;
    Map::new()
}

/// mg/dL of glucose in a mmol/L, the exact conversion
pub fn mgdl_per_mmol() -> f64 {
    0.0
}

/// A value typed in `unit`, in the measure's own unit (glucose mg/dL, temperature °C, weight kg)
pub fn to_canonical(measure: &str, v: Option<f64>, unit: &str) -> Option<f64> {
    let _ = (measure, unit);
    v
}

/// A value in the measure's own unit, in `unit`
pub fn from_canonical(measure: &str, v: Option<f64>, unit: &str) -> Option<f64> {
    let _ = (measure, unit);
    v
}

/// Blood pressure's systolic and diastolic bounds, else the measure's one pair
pub fn bands(measure: &str, target: &Map) -> Vec<Band> {
    let _ = (measure, target);
    Vec::new()
}

/// Which side of the target a value is on, both compared as they are shown, at `places`
pub fn side(v: Option<f64>, low: Option<f64>, high: Option<f64>, places: i32) -> Side {
    let _ = (v, low, high, places);
    Side::Within
}

/// "80–130 mg/dL", "up to 130 mg/dL", "at least 92%"; "" with neither bound
pub fn range_text(
    low: Option<f64>,
    high: Option<f64>,
    fmt: impl Fn(f64) -> String,
    unit: &str,
) -> String {
    let _ = (low, high, fmt, unit);
    String::new()
}

/// "up to 130/80 mmHg", or each part said apart when they differ in kind
pub fn bp_text(target: &Map) -> String {
    let _ = target;
    String::new()
}

/// The CGM target's bounds in whole mg/dL, as the standard ranges are compared
pub fn cgm_bounds(target: &Map) -> (Option<f64>, Option<f64>) {
    let _ = target;
    (None, None)
}

/// The counts of a day's CGM readings, counted by whole mg/dL in `dist`: [lowest, how many at it, at the next, ...]
pub fn own_counts(dist: &Value, low: Option<f64>, high: Option<f64>) -> Option<Counts> {
    let _ = (dist, low, high);
    None
}

/// The share below, in and above a range, in %, of a day's CGM readings
pub fn own_shares(dist: &Value, low: Option<f64>, high: Option<f64>) -> Option<(f64, f64, f64)> {
    let _ = (dist, low, high);
    None
}

/// Give each CGM day of a watch summary its share below, in and above the person's own range, as metrics; the day's
/// counts by mg/dL ("glucose_dist") are taken out, as they are never served
pub fn annotate(summary: &mut Map, targets: &Map) {
    let _ = (summary, targets);
}
