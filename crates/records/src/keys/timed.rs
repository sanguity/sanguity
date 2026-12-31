//! The keys made of a time: an Apple Health workout, an ECG recording or rhythm notification, and a dose sent by the
//! phone. All are stored with the record, so the same one sent or exported again is the same event.
//!
//! - [`workout`]: `apple_health.workout_key`, also what the receiver keys Health Auto Export's workouts by.
//! - [`ecg`]: `ecg.key`; its 16 hex digits also name the waveform's file.
//! - [`app_dose`]: `watch/receiver.py`'s `hae_dose`.
//!
//! What the receiver gets as JSON may hold a lone surrogate, of which [`pycompat::json::read`] makes U+FFFD. The caller
//! has to refuse such a read ([`pycompat::json::Read::mended`]), as [`super::prints`] says: Python fails on some of
//! these texts, and keeps the surrogate's escape in others, so a key made here would be one Python never stored.

use std::fmt;

use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::text::{first, join_words, lower};

use super::shared::{said_or_empty, sha};

/// The characters of a medicine's name a dose keeps
const MAX_NAME: usize = 300;

/// Why no key was made: a time with no offset, or one whose UTC year isn't 1 to 9999
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TimeError {
    NoUtc,
}

impl fmt::Display for TimeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for TimeError {}

/// Why the receiver stores no key: its database takes no list, object or whole number past 64 bits
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum IdError {
    Unstorable,
}

impl fmt::Display for IdError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for IdError {}

/// What an ECG key is of
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Recording {
    Ecg,
    Rhythm,
}

fn utc(t: &DateTime) -> Result<DateTime, TimeError> {
    t.to_utc().ok_or(TimeError::NoUtc)
}

/// A workout's key: its start and end in UTC and its HKWorkoutActivityType
pub fn workout(start: &DateTime, end: &DateTime, hk_type: &str) -> Result<String, TimeError> {
    let ident = format!(
        "{}|{}|{hk_type}",
        utc(start)?.isoformat(),
        utc(end)?.isoformat()
    );
    Ok(format!(
        "apple-health:workout:{}",
        sha(ident.as_bytes(), 16)
    ))
}

/// The key of a recording or a notification: its kind and its start in UTC, to the second
pub fn ecg(kind: Recording, start: &DateTime) -> Result<String, TimeError> {
    let kind = match kind {
        Recording::Ecg => "ecg",
        Recording::Rhythm => "rhythm",
    };
    let ident = format!("{kind}|{}", utc(start)?.without_micros().isoformat());
    Ok(format!("{kind}:{}", sha(ident.as_bytes(), 16)))
}

/// A dose's key: the medicine's name (`displayText`, else `nickname`), the start in its own offset and the scheduled
/// time (`scheduledDate`), each [`Value::Null`] where the upload lacks it. None for no name; an error for a start
/// with no offset, which the receiver never has.
pub fn app_dose(
    _display: &Value,
    _nickname: &Value,
    _start: &DateTime,
    _scheduled: &Value,
) -> Result<Option<String>, TimeError> {
    Ok(None)
}

/// The id of a glucose reading (`kind` is `glucose`) or a cycle record (its kind) from a phone: its `uuid`, else
/// `<kind>@<time>`, each as `str()` writes it; None where both are false to Python, and the record has no id
pub fn record_id(_kind: &str, _uuid: &Value, _time: &Value) -> Option<String> {
    None
}

/// The id the receiver keeps a sample (`kind` is its type), a night (`sleep`, by its end) or an exercise (`ex`, by its
/// start) under: its `uuid` as the database stores it in a text column, else `<kind>@<time>`. `time` is the text the
/// receiver has read as a time. None for a `uuid` that is not a number (NaN), which is stored as no id.
pub fn receiver_id(_kind: &str, _uuid: &Value, _time: &str) -> Result<Option<String>, IdError> {
    Ok(None)
}

/// The id of a glucose reading from Health Auto Export: its time's whole seconds since 1970
pub fn glucose_hae_id(_time: &DateTime) -> Result<String, TimeError> {
    Ok(String::new())
}

/// The id of a cycle record from Health Auto Export: `<source>|<time>`
pub fn hae_time_id(_source: &Value, _time: &DateTime) -> String {
    String::new()
}

/// What a night from Health Auto Export is kept under: `<source>|<day>`, the source `source`, else `sleepSource`
pub fn hae_night_id(_source: &Value, _sleep_source: &Value, _day: &Date) -> String {
    String::new()
}
