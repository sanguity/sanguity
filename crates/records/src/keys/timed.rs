//! The keys made of a time: an Apple Health workout, an ECG recording or rhythm notification, a dose sent by the
//! phone, and what the readings and records a phone uploads are kept under. All are stored with the record, so the same
//! one sent or exported again is the same event.
//!
//! - [`workout`]: `apple_health.workout_key`, also what the receiver keys Health Auto Export's workouts by.
//! - [`ecg`]: `ecg.key`; its 16 hex digits also name the waveform's file.
//! - [`app_dose`]: `watch/receiver.py`'s `hae_dose`.
//! - [`record_id`]: `glucose.py`'s and `cycle.py`'s ids of what Health Connect or an iPhone sends.
//! - [`receiver_id`]: the receiver's `samples`, `sleep` and `exercise` ids.
//! - [`glucose_hae_id`], [`hae_time_id`], [`hae_night_id`]: Health Auto Export's glucose, cycle records and nights.
//!
//! None of these takes a mended text in Python's place: what the receiver gets as JSON may hold a lone surrogate, of
//! which [`pycompat::json::read`] makes U+FFFD ([`pycompat::json::Read::mended`]).
//!
//! - A signed upload with one anywhere is answered 400 and nothing of it is kept (`receiver.py`'s `strict_json`): a
//!   caller refuses the whole of a signed upload whose read is mended.
//! - A bearer upload is taken, and Python stores no key of some such texts and one of the surrogate's escape for
//!   others. Of a mended read of one, a caller refuses the one dose, workout or record whose key took such a text, and
//!   keeps the rest of the upload. For a dose, [`dose_holds_replacement`] says so. For a workout, it is its `name`,
//!   which its type is made of ([`pycompat::json::Value::holds_replacement`]). An id or a night this module gives holds
//!   U+FFFD only where a field it took did; a glucose reading's `source`, kept beside its id, counts too. An ECG's key
//!   takes its kind and its start alone, so there is nothing of it to check.

use std::fmt;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value, py_str};
use pycompat::number::format_g;
use pycompat::text::{first, join_words, lower};

use super::shared::{falsy, said_or_empty, sha};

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

/// The medicine's name as a dose's key takes it: the words of `displayText`, else of `nickname` where that one is false
/// to Python, cut to 300 characters
fn dose_name(display: &Value, nickname: &Value) -> String {
    let said = if falsy(display) { nickname } else { display };
    let name = join_words(&said_or_empty(Some(said)));
    first(&name, MAX_NAME).to_owned()
}

/// Whether U+FFFD is in what [`app_dose`] takes of a dose: the name as it is cut, and `scheduledDate`
pub fn dose_holds_replacement(display: &Value, nickname: &Value, scheduled: &Value) -> bool {
    dose_name(display, nickname).contains(char::REPLACEMENT_CHARACTER)
        || said_or_empty(Some(scheduled)).contains(char::REPLACEMENT_CHARACTER)
}

/// A dose's key: the medicine's name (`displayText`, else `nickname`), the start in its own offset and the scheduled
/// time (`scheduledDate`), each [`Value::Null`] where the upload lacks it. None for no name; an error for a start
/// with no offset, which the receiver never has.
pub fn app_dose(
    display: &Value,
    nickname: &Value,
    start: &DateTime,
    scheduled: &Value,
) -> Result<Option<String>, TimeError> {
    let name = dose_name(display, nickname);
    if name.is_empty() {
        return Ok(None);
    }
    if start.offset.is_none() {
        return Err(TimeError::NoUtc);
    }
    let text = format!(
        "{}|{}|{}",
        lower(&name),
        start.isoformat(),
        said_or_empty(Some(scheduled))
    );
    Ok(Some(sha(text.as_bytes(), 24)))
}

/// The id of a glucose reading (`kind` is `glucose`) or a cycle record (its kind) from a phone: its `uuid`, else
/// `<kind>@<time>`, each as `str()` writes it; None where both are false to Python, and the record has no id
pub fn record_id(kind: &str, uuid: &Value, time: &Value) -> Option<String> {
    if falsy(uuid) {
        (!falsy(time)).then(|| format!("{kind}@{}", py_str(time)))
    } else {
        Some(py_str(uuid))
    }
}

/// The id the receiver keeps a sample (`kind` is its type), a night (`sleep`, by its end) or an exercise (`ex`, by its
/// start) under: its `uuid` as the database stores it in a text column, else `<kind>@<time>`. `time` is the text the
/// receiver has read as a time. None for a `uuid` that is not a number (NaN), which is stored as no id.
pub fn receiver_id(kind: &str, uuid: &Value, time: &str) -> Result<Option<String>, IdError> {
    if falsy(uuid) {
        return Ok(Some(format!("{kind}@{time}")));
    }
    match uuid {
        Value::Str(s) => Ok(Some(s.clone())),
        // only true is left, which is stored as the number 1
        Value::Bool(_) => Ok(Some("1".to_owned())),
        Value::Int(Int::Small(n)) => Ok(Some(n.to_string())),
        Value::Float(x) | Value::Decimal(x, _) => Ok(real_text(*x)),
        Value::Null | Value::Int(Int::Big(_)) | Value::Array(_) | Value::Object(_) => {
            Err(IdError::Unstorable)
        }
    }
}

/// A float as SQLite writes it into a text column, `%!.15g`: 15 significant digits, always with a point; None for NaN,
/// which it stores as null
fn real_text(x: f64) -> Option<String> {
    if x.is_nan() {
        return None;
    }
    if x.is_infinite() {
        return Some(if x > 0.0 { "Inf" } else { "-Inf" }.to_owned());
    }
    let mut text = format_g(x, 15);
    if !text.contains('.') {
        let end = text.find('e').unwrap_or(text.len());
        text.insert_str(end, ".0");
    }
    Some(text)
}

/// The id of a glucose reading from Health Auto Export: its time's whole seconds since 1970
pub fn glucose_hae_id(time: &DateTime) -> Result<String, TimeError> {
    /// 1970-01-01's ordinal
    const EPOCH: i64 = 719_163;
    // not through `to_utc`: `timestamp()` has no calendar to leave, so any year's time has one
    let offset = time.offset.ok_or(TimeError::NoUtc)?;
    let seconds = (time.date.ordinal() - EPOCH) * 86_400
        + i64::from(time.hour) * 3600
        + i64::from(time.minute) * 60
        + i64::from(time.second)
        - i64::from(offset.0);
    let micros = seconds * 1_000_000 + i64::from(time.micro) - i64::from(offset.1);
    let sign = if micros < 0 { "-" } else { "" };
    let (whole, part) = (
        micros.unsigned_abs() / 1_000_000,
        micros.unsigned_abs() % 1_000_000,
    );
    // Python's `int(t.timestamp())`: the nearest float to the seconds, then toward zero; adding 0 takes the sign off -0
    let text = format!("{sign}{whole}.{part:06}");
    let float: f64 = text.parse().map_err(|_| TimeError::NoUtc)?;
    Ok(format!("{:.0}", float.trunc() + 0.0))
}

/// The id of a cycle record from Health Auto Export: `<source>|<time>`
pub fn hae_time_id(source: &Value, time: &DateTime) -> String {
    format!("{}|{}", said_or_empty(Some(source)), time.isoformat())
}

/// What a night from Health Auto Export is kept under: `<source>|<day>`, the source `source`, else `sleepSource`
pub fn hae_night_id(source: &Value, sleep_source: &Value, day: &Date) -> String {
    let source = if falsy(source) { sleep_source } else { source };
    format!("{}|{}", said_or_empty(Some(source)), day.isoformat())
}
