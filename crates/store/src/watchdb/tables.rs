//! The receiver's tables as rows. None is `Debug`: they hold what a person's watch and phone measured

/// Whose database: a profile's number, or empty for the install's first
#[derive(Clone, PartialEq, Eq)]
pub struct Slot(pub String);

/// A reading (`samples`)
#[derive(Clone, PartialEq)]
pub struct Sample {
    pub kind: String,
    pub uuid: String,
    pub t: i64,
    pub day: String,
    pub v: f64,
    pub v2: Option<f64>,
    pub src: Option<String>,
    pub v3: Option<f64>,
    pub app: Option<String>,
    pub method: Option<String>,
}

/// An hour or a day of a count (`buckets`)
#[derive(Clone, PartialEq)]
pub struct Bucket {
    pub kind: String,
    pub start: i64,
    pub end: i64,
    pub day: String,
    pub n: i64,
    pub avg: Option<f64>,
    pub min: Option<f64>,
    pub max: Option<f64>,
    pub total: Option<f64>,
    /// Whether it is the whole hour or day, which replaces what is there; else it is merged into it
    pub complete: bool,
}

/// A night as Health Connect says it (`sleep`)
#[derive(Clone, PartialEq)]
pub struct Sleep {
    pub uuid: String,
    pub end: i64,
    pub day: String,
    pub duration: f64,
    pub stages: String,
    pub src: Option<String>,
}

/// A workout (`exercise`)
#[derive(Clone, PartialEq)]
pub struct Exercise {
    pub uuid: String,
    pub start: i64,
    pub end: i64,
    pub day: String,
    pub kind: Option<String>,
    pub name: Option<String>,
    pub title: Option<String>,
    pub duration: Option<f64>,
    pub src: Option<String>,
    pub hr: Option<String>,
}

/// A sender's totals of a day (`totals`)
#[derive(Clone, PartialEq)]
pub struct Total {
    pub day: String,
    pub sender: String,
    pub seq: Option<i64>,
    pub steps: Option<f64>,
    pub distance: Option<f64>,
    pub active_cal: Option<f64>,
    pub total_cal: Option<f64>,
}

/// A record the phone says it deleted
#[derive(Clone, PartialEq)]
pub struct Deletion {
    pub kind: Option<String>,
    pub uuid: String,
}

/// A point of Health Auto Export (`hae_points`)
#[derive(Clone, PartialEq)]
pub struct Point {
    pub key: String,
    pub src: String,
    pub t: i64,
    pub day: String,
    pub v: Option<f64>,
    pub min: Option<f64>,
    pub max: Option<f64>,
}

/// A stage of sleep of Health Auto Export (`hae_sleep`)
#[derive(Clone, PartialEq)]
pub struct Night {
    pub src: String,
    pub start: String,
    pub end: String,
    pub stage: String,
    pub night: Option<String>,
}

/// A home reading of blood pressure or temperature (`hae_vitals`)
#[derive(Clone, PartialEq)]
pub struct Vital {
    pub kind: String,
    pub src: String,
    pub t: i64,
    pub day: String,
    pub v: f64,
    pub v2: Option<f64>,
    pub v3: Option<f64>,
}

/// A blood glucose reading (`glucose`)
#[derive(Clone, PartialEq)]
pub struct Glucose {
    pub app: String,
    pub src: String,
    pub id: String,
    pub t: i64,
    pub wall: String,
    pub v: f64,
    pub kind: String,
}

/// An ECG recording or a heart rhythm notification (`ecg`)
#[derive(Clone, PartialEq)]
pub struct Ecg {
    pub key: String,
    pub start: String,
    pub meta: String,
    pub wave: Option<Vec<u8>>,
}

/// A medication dose (`hae_doses`); no `row` where it was taken back
#[derive(Clone, PartialEq)]
pub struct Dose {
    pub key: String,
    pub start: i64,
    pub row: Option<String>,
}

/// A menstrual cycle record (`cycle`)
#[derive(Clone, PartialEq)]
pub struct Cycle {
    pub app: String,
    pub kind: String,
    pub id: String,
    pub src: Option<String>,
    pub day: Option<String>,
    pub end_day: Option<String>,
    pub v: Option<String>,
    pub v2: Option<String>,
}

/// What one upload says: rows to be written
#[derive(Default, Clone, PartialEq)]
pub struct Taken {
    /// The upload's place in its sender's order; None where it says none
    pub sequence: Option<i64>,
    /// The time zone the upload names
    pub zone: Option<String>,
    /// When the upload says it was sent
    pub last_payload: Option<String>,
    pub samples: Vec<Sample>,
    pub buckets: Vec<Bucket>,
    pub sleep: Vec<Sleep>,
    pub exercise: Vec<Exercise>,
    pub totals: Vec<Total>,
    pub deletions: Vec<Deletion>,
    pub points: Vec<Point>,
    pub nights: Vec<Night>,
    pub vitals: Vec<Vital>,
    pub glucose: Vec<Glucose>,
    pub ecg: Vec<Ecg>,
    pub doses: Vec<Dose>,
    pub cycle: Vec<Cycle>,
}
