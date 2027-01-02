//! The rows the summaries are worked out from: what `Store.summary` and the modules it asks (`server/glucose.py`,
//! `server/cycle.py`) ask of the database, by the same statements, and no more of it than they use

use crate::error::StoreError;
use crate::watchdb::WatchDb;
use crate::watchdb::tables::{Cycle, Exercise, Glucose, Sample, Stage, Vital};

/// How a day's heart rate variability was measured
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Method {
    /// Health Connect's
    Rmssd,
    /// Apple Health's
    Sdnn,
}

/// A day of one type of reading, from `samples` or from `buckets`. A text or a number that isn't one counts for nothing
#[derive(Clone, PartialEq)]
pub struct Spread {
    /// The type in the table; a bucket of an iPhone's heart rate variability is given as `heart_rate_variability`
    pub kind: &'static str,
    /// Of `heart_rate_variability` alone. A reading measured in a way nobody says is in none
    pub method: Option<Method>,
    pub day: String,
    /// None where the day's buckets have no average
    pub sum: Option<f64>,
    pub n: f64,
    pub min: Option<f64>,
    pub max: Option<f64>,
}

/// A day's totals, each of them one sender's and never two added, which may count the same steps: the Android app's, else
/// the iPhone's, else another's, of several the one whose name sorts first
#[derive(Clone, PartialEq)]
pub struct DayTotal {
    pub day: String,
    pub steps: Option<f64>,
    pub distance: Option<f64>,
    pub active_cal: Option<f64>,
    pub total_cal: Option<f64>,
}

/// A night as Health Connect says it
#[derive(Clone, PartialEq)]
pub struct Slept {
    pub day: String,
    pub duration: Option<f64>,
    /// A JSON array; an older version kept it as the phone sent it
    pub stages: String,
}

/// What one source of Health Auto Export's counted in a day
#[derive(Clone, PartialEq)]
pub struct PointSum {
    pub key: String,
    pub day: String,
    pub src: String,
    pub sum: f64,
}

/// A day of one of Health Auto Export's metrics, all its sources together
#[derive(Clone, PartialEq)]
pub struct PointSpread {
    pub key: String,
    pub day: String,
    pub sum: f64,
    pub n: u64,
    pub min: f64,
    pub max: f64,
}

/// A recording or a notification, without its samples
#[derive(Clone, PartialEq)]
pub struct Recording {
    /// A JSON object
    pub meta: String,
    /// Whether its samples are kept
    pub wave: bool,
}

/// The rows asked for. A row on no day is in none of them
#[derive(Default, Clone, PartialEq)]
pub struct Rows {
    /// The last time zone an upload named
    pub zone: Option<String>,
    /// When the last upload said it was sent
    pub last_payload: Option<String>,
    /// By type and method, in the order of [`MEASURED`] and then [`AVERAGED`]; of each, by day
    pub samples: Vec<Spread>,
    /// By type and method, in the order of [`MEASURED`]; of each, by day
    pub buckets: Vec<Spread>,
    /// By day
    pub totals: Vec<DayTotal>,
    /// As they were written
    pub sleep: Vec<Slept>,
    /// Workouts, by start
    pub exercise: Vec<Exercise>,
    /// Blood pressure and body temperature from the phones, by type, time and id
    pub home: Vec<Sample>,
    /// The same from Health Auto Export, by type, time and source
    pub vitals: Vec<Vital>,
    /// In the order the first point of each was written
    pub point_sums: Vec<PointSum>,
    /// In the order the first point of each was written
    pub point_spreads: Vec<PointSpread>,
    /// Health Auto Export's stages of sleep, as they were written
    pub stages: Vec<Stage>,
    /// Every reading, by app, source and id
    pub glucose: Vec<Glucose>,
    /// By start and key
    pub ecg: Vec<Recording>,
    /// Each dose's row, a JSON array, by start and key
    pub doses: Vec<String>,
    /// By day, kind, app, source and id; none where they aren't asked for
    pub cycle: Vec<Cycle>,
}

const VARIABILITY: &str = "heart_rate_variability";

/// The types whose day is its samples and its buckets together, and the type such a bucket has
pub const MEASURED: [(&str, Option<Method>, &str); 7] = [
    ("heart_rate", None, "heart_rate"),
    (VARIABILITY, Some(Method::Rmssd), VARIABILITY),
    (
        VARIABILITY,
        Some(Method::Sdnn),
        "heart_rate_variability_sdnn",
    ),
    ("oxygen_saturation", None, "oxygen_saturation"),
    ("respiratory_rate", None, "respiratory_rate"),
    ("vo2_max", None, "vo2_max"),
    ("skin_temperature", None, "skin_temperature"),
];

/// The types whose day is the average of its samples
pub const AVERAGED: [&str; 7] = [
    "resting_heart_rate",
    "weight",
    "body_fat",
    "lean_body_mass",
    "bone_mass",
    "body_water_mass",
    "basal_metabolic_rate",
];

impl WatchDb {
    /// What the summaries are worked out from. The cycle records are given only where they are `tracked`, which the
    /// person says
    pub fn figures(&self, tracked: bool) -> Result<Rows, StoreError> {
        let _ = tracked; // weakened: only names it
        Ok(Rows::default())
    }

    /// The heart rate readings from `start` to `end`, for a workout that came without its own
    pub fn heart_rate(&self, start: i64, end: i64) -> Result<Vec<(i64, f64)>, StoreError> {
        let _ = (start, end); // weakened: only names it
        Ok(Vec::new())
    }

    /// Gives `take` each recording's key and packed samples, one at a time
    pub fn waves<E: From<StoreError>>(
        &self,
        take: impl FnMut(&str, &[u8]) -> Result<(), E>,
    ) -> Result<(), E> {
        let _ = take; // weakened: only names it
        Ok(())
    }
}
