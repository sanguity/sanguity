//! Blood glucose readings and the daily summary of them, as the Body and activity tab reads it. A continuous glucose
//! monitor's days are summed up, each from the one source that has most of it; a meter's readings are kept one by one.

use std::fmt;

use pycompat::json::Value;

/// The app's exact conversion: glucose's molar mass
pub const MGDL_PER_MMOL: f64 = 18.0156;
/// Whether a reading is a sensor's or a single measurement
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Cgm,
    Meter,
}

/// One reading, as a row of the glucose table. Of two with the same app, source and id, the later is the reading.
#[derive(Clone, PartialEq)]
pub struct Reading {
    /// "hae" for Health Auto Export's and an Apple export's, else the sender's key
    pub app: String,
    pub src: String,
    pub id: String,
    /// Unix seconds
    pub t: i64,
    /// The local time it was taken, "2026-03-04T07:12", which gives its day
    pub wall: String,
    /// mg/dL
    pub v: f64,
    /// What was measured, where the source says
    pub kind: Option<Kind>,
}

impl fmt::Debug for Reading {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Reading")
    }
}

/// A reading in mg/dL, from mg/dL or mmol/L (HealthKit writes "mmol<180.1558800000541>/L"); None when it is in neither
/// unit or isn't a plausible reading
pub fn to_mgdl(_value: f64, _unit: &str) -> Option<f64> {
    None
}

/// A day's hours of readings, whole mg/dL, as "glucose_hourly" keeps them: each hour its count, then, when it has any,
/// its 5th, 25th, 50th, 75th and 95th percentiles
pub fn hourly(_hours: &[Vec<i64>]) -> Vec<i64> {
    Vec::new()
}

/// The glucose metrics of a watch summary, each `{"key", "name", "unit", "group", "pts"}`; none without readings. On a
/// day a Life Dashboard sender has any, Health Auto Export's are left out.
pub fn summary(_readings: &[Reading]) -> Vec<Value> {
    Vec::new()
}
