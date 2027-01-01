//! ECG recordings and irregular rhythm notifications from a watch, read into one shape, so that the same recording
//! gives the same event whichever way it came. What the device said only: nothing here reads or judges a trace.
//!
//! An event is an object as a watch summary's "ecg" list holds it. The samples are kept apart from it, as a
//! [`Wave`], and a recording's file is the wave's JSON, gzipped ([`pack`]).

use std::fmt;

use pycompat::date::DateTime;
use pycompat::json::Value;

#[cfg(test)]
use crate::import::Refusal;
use crate::import::{Budget, Open, Rel, Stop};

/// Samples of one recording; a file with more is cut there
pub const MAX_SAMPLES: usize = 200_000;
/// Of one file of an export's recordings
pub const MAX_FILE_BYTES: u64 = 8 * 1024 * 1024;
/// Samples of all the recordings of one upload
pub const MAX_UPLOAD_SAMPLES: usize = 60_000_000;
/// Bytes of all the recordings of one upload, packed: for who packs them
pub const MAX_UPLOAD_PACKED: usize = 128 * 1024 * 1024;
/// A waveform's JSON, unpacked, at most: a sample is at most 24 characters and its comma. What [`unpack`] is usually
/// given.
pub const MAX_UNPACKED: usize = MAX_SAMPLES * 25 + 10_000;
/// The type of an Apple export's notification record
pub const IRREGULAR: &str = "HKCategoryTypeIdentifierIrregularHeartRhythmEvent";

/// A number as a wave holds it: a whole one and one with a point are written apart
#[derive(Clone, Copy, PartialEq)]
pub enum Number {
    Int(i64),
    Float(f64),
}

impl Number {
    /// To 3 decimals, a whole one without its point; one of 1e15 or more stays a float
    pub fn compact(_x: f64) -> Number {
        Number::Int(0)
    }
}

impl fmt::Debug for Number {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Number")
    }
}

/// One recording's samples, in µV, under the key of its event
#[derive(Clone, PartialEq)]
pub struct Wave {
    pub key: String,
    /// In hertz; none is written as null
    pub rate: Option<Number>,
    /// None where the wave has no "lead", `Some(None)` where it is written as null
    pub lead: Option<Option<String>>,
    values: Vec<f64>,
    /// The places, in order, of the floats that have no fraction: every other sample without one is a whole number
    pointed: Vec<usize>,
}

impl fmt::Debug for Wave {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Wave")
    }
}

impl Wave {
    pub fn new(
        key: String,
        rate: Option<Number>,
        lead: Option<Option<String>>,
        samples: impl IntoIterator<Item = Number>,
    ) -> Wave {
        drop(samples.into_iter());
        Wave {
            key,
            rate,
            lead,
            values: Vec::new(),
            pointed: Vec::new(),
        }
    }

    pub fn len(&self) -> usize {
        0
    }

    pub fn is_empty(&self) -> bool {
        true
    }

    pub fn samples(&self) -> impl Iterator<Item = Number> + '_ {
        std::iter::empty()
    }

    /// As a watch summary's "ecg_waves" holds it
    pub fn to_value(&self) -> Value {
        Value::Null
    }
}

/// One recording: its event, and its samples where it has any
#[derive(Clone)]
pub struct Ecg {
    pub event: Value,
    pub wave: Option<Wave>,
}

impl fmt::Debug for Ecg {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Ecg")
    }
}

/// What the recordings of an uploaded export give
#[derive(Default)]
pub struct Export {
    pub events: Vec<Value>,
    pub waves: Vec<Wave>,
    /// The files read, and those that couldn't be
    pub read: Vec<Rel>,
    pub unread: Vec<Rel>,
    pub warnings: Vec<String>,
}

impl fmt::Debug for Export {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Export")
    }
}

/// "2026-10-03 08:15:00 -0400", or ISO 8601 with an offset, as a time with its offset. None in year 1 or 9999 too,
/// which an offset can carry past the calendar's edge in UTC.
pub fn when(_s: &str) -> Option<DateTime> {
    None
}

/// The stable key of a recording (`kind` "ecg") or a notification ("rhythm") that starts at `start`; None for a time
/// without an offset
pub fn key(_kind: &str, _start: &DateTime) -> Option<String> {
    None
}

/// One file of an export's electrocardiograms folder. Its name and birth date lines are read past: nothing of them is
/// in what comes back. None when it isn't one: no date it can read, or a header that
/// doesn't end.
pub fn from_csv(_text: &str) -> Option<Ecg> {
    None
}

/// The recordings of an uploaded export, its files in the order of their paths. Refused past
/// [`MAX_UPLOAD_SAMPLES`] samples, or what the budget holds.
pub fn from_export<'a>(
    files: impl IntoIterator<Item = (&'a Rel, &'a dyn Open)>,
    budget: &mut Budget,
) -> Result<Export, Stop> {
    gather(files, budget, MAX_UPLOAD_SAMPLES)
}

/// [`from_export`], refused past `most` samples
fn gather<'a>(
    _files: impl IntoIterator<Item = (&'a Rel, &'a dyn Open)>,
    _budget: &mut Budget,
    _most: usize,
) -> Result<Export, Stop> {
    Ok(Export::default())
}

/// An export.xml `<Record>` of an irregular rhythm notification, by its attributes, as an event; None for any other
pub fn from_record<'a>(
    _get: impl Fn(&str) -> Option<&'a str>,
    _parse_time: fn(&str) -> Option<DateTime>,
) -> Option<Value> {
    None
}

/// Two "ecg" lists laid together by key: `high`'s fields win, and each event keeps what only `low` had. Sorted by
/// start.
pub fn merge(_low: &[Value], _high: &[Value]) -> Vec<Value> {
    Vec::new()
}

/// A waveform as the bytes of its file: gzipped JSON, which the caller seals
pub fn pack(_wave: &Wave) -> Vec<u8> {
    Vec::new()
}

/// Why the bytes of a recording's file aren't a waveform
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unpack {
    /// Not whole gzip, or not JSON inside
    Damaged,
    /// It unpacks to more than was asked for
    TooMuch,
    /// JSON of another shape
    NotAWave,
}

/// The waveform in the bytes of a recording's file; what unpacks to more than `most` bytes is found without
/// unpacking the rest, and more than [`MAX_SAMPLES`] samples without making a value of each
pub fn unpack(_raw: &[u8], _most: usize) -> Result<Wave, Unpack> {
    Err(Unpack::Damaged)
}

#[cfg(test)]
#[path = "../../tests/unit/ecg.rs"]
mod tests;
