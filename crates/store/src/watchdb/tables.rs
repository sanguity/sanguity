//! The receiver's tables as rows. None is `Debug`: they hold what a person's watch and phone measured.
//!
//! A [`Taken`] is one upload already read: each value is as `watch/receiver.py` would bind it, so a number is finite, a
//! time is in whole seconds since 1970 UTC, a day is `YYYY-MM-DD`, and a record the receiver passes over isn't there.
//! The rows of a table are in the order the upload has them: of two with one key, the later is kept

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
    /// How many readings; a phone may send a fraction, which is kept
    pub n: f64,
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
    /// The upload's; a day is replaced only by an upload of the same sender that isn't older, or that says no place
    pub seq: Option<i64>,
    pub steps: Option<f64>,
    pub distance: Option<f64>,
    pub active_cal: Option<f64>,
    pub total_cal: Option<f64>,
}

/// A record the phone says it deleted
#[derive(Clone, PartialEq)]
pub struct Deletion {
    /// The upload's own word for its type: `heart_rate`, `sleep`, `blood_glucose`, `menstruation_flow`
    pub kind: Option<String>,
    /// Never empty. One sent as anything but text is given, as `str` writes it, for glucose and cycle records alone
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

/// A stage of sleep of Health Auto Export (`hae_sleep`), its times with their offset
#[derive(Clone, PartialEq)]
pub struct Stage {
    pub src: String,
    pub start: String,
    pub end: String,
    pub stage: String,
}

/// A record of sleep of Health Auto Export: a whole night, or one stage sent on its own
#[derive(Clone, PartialEq)]
pub struct Night {
    /// The night's key: its stages replace all that was kept of it, even where it has none. None for a stage on its own
    pub night: Option<String>,
    /// In the order they are written: a night's last stage first
    pub stages: Vec<Stage>,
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
    /// Whether the id is one the phone sent, and not one made of the reading's time
    pub sent_id: bool,
    pub t: i64,
    pub wall: String,
    /// mg/dL
    pub v: f64,
    /// `cgm` or `meter`, where the upload says what was measured
    pub kind: Option<String>,
}

/// An ECG recording or a heart rhythm notification (`ecg`)
#[derive(Clone, PartialEq)]
pub struct Ecg {
    pub key: String,
    pub start: String,
    /// A JSON object as `json.dumps` writes it
    pub meta: String,
    /// Its samples, packed; None where the upload has none, and then those kept stay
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
    /// Whether the id is one the phone sent, and not one made of the record's time
    pub sent_id: bool,
    pub src: Option<String>,
    pub day: Option<String>,
    pub end_day: Option<String>,
    pub v: Option<String>,
    pub v2: Option<String>,
}

/// What an upload holds of the menstrual cycle, and whether its profile keeps that. Anything but `Nothing` marks the
/// archive as one to be cleaned if the profile stops keeping it, whatever else comes of the upload
#[derive(Default, Clone, Copy, PartialEq, Eq)]
pub enum Tracking {
    /// It holds none
    #[default]
    Nothing,
    /// It holds some and the profile tracks its cycle: the only case in which a cycle record is written or deleted
    Kept,
    /// It holds some, or anything else `cycle.holds` finds, and the profile doesn't: none is written
    Unwanted,
}

/// What one upload says: rows to be written
#[derive(Default, Clone, PartialEq)]
pub struct Taken {
    /// The upload's place in its sender's order, from 0 to 2^53 - 1; None where it says none
    pub sequence: Option<i64>,
    /// The time zone the upload names, where it is one this program knows
    pub zone: Option<String>,
    /// When the upload says it was sent, empty where it doesn't say; None for Health Auto Export's, which is when it is
    /// taken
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

/// What came of reading an upload
#[derive(Clone, PartialEq)]
pub enum Upload {
    /// Rows to be written
    Rows(Box<Taken>),
    /// It holds nothing for the database, as a test upload
    Passed,
    /// It can't be read
    NotRead,
}

/// What a reader says of an upload: its cycle records' standing, which holds whatever else it is, and what it is
#[derive(Clone, PartialEq)]
pub struct Said {
    pub tracking: Tracking,
    pub upload: Upload,
}
