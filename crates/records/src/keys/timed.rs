//! The keys made of a time: an Apple Health workout, an ECG recording or rhythm notification, and a dose sent by the
//! phone. All are stored with the record, so the same one sent or exported again is the same event.
//!
//! - [`workout`]: `apple_health.workout_key`, also what the receiver keys Health Auto Export's workouts by.
//! - [`ecg`]: `ecg.key`; its 16 hex digits also name the waveform's file.
//! - [`app_dose`]: `watch/receiver.py`'s `hae_dose`.

use std::fmt;

use pycompat::date::DateTime;
use pycompat::json::Value;
use pycompat::text::{first, join_words, lower};
use sha2::{Digest, Sha256};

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

/// What an ECG key is of
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Recording {
    Ecg,
    Rhythm,
}

/// A workout's key: its start and end in UTC and its HKWorkoutActivityType
pub fn workout(start: &DateTime, end: &DateTime, hk_type: &str) -> Result<String, TimeError> {
    Ok(String::new())
}

/// The key of a recording or a notification: its kind and its start in UTC, to the second
pub fn ecg(kind: Recording, start: &DateTime) -> Result<String, TimeError> {
    Ok(String::new())
}

/// A dose's key: the medicine's name (`displayText`, else `nickname`), the start in its own offset and the scheduled
/// time (`scheduledDate`), each [`Value::Null`] where the upload lacks it. None for no name, or a start with no offset,
/// which the receiver never has.
pub fn app_dose(
    display: &Value,
    nickname: &Value,
    start: &DateTime,
    scheduled: &Value,
) -> Option<String> {
    None
}
