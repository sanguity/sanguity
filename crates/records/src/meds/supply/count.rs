//! One medication's count, and a profile's

use std::borrow::Borrow;

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::zone::Zone;

use super::units::Unit;
use crate::Edition;
use crate::meds::doses::{Dose, Entry, PhoneDose};
use crate::meds::list::{self, Med};
use crate::meds::schedule::Line;
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::Map;

/// Days before the end that a count is running low, where nothing else says
pub const LEAD: i64 = 7;

/// A pharmacy fill of a medication
pub type Fill = list::Fill;

/// Fills as the count goes by them: a dispense and its claim made one
#[derive(Clone)]
pub struct Merged {
    pub t: String,
    /// The days' supply, in whole days
    pub supply: Option<i64>,
    /// The quantity as the records say it
    pub quantity: Option<String>,
    pub qty: Option<(f64, Unit)>,
    pub ids: Vec<i64>,
    pub pharmacies: Vec<String>,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Merged {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Merged")
    }
}

impl Merged {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// The fills a count goes by, oldest first: none void, after `today`, or of a day there isn't; one within 3 days after
/// the one before it, whose days' supply and quantity each agree with it or one is missing, is that fill. Two strengths
/// the same day with one days' supply are one too, with the smaller quantity. `kept_fills`, `merge_fills`.
pub fn merge(_fills: &[Fill], _today: Date) -> Vec<Merged> {
    Vec::new()
}

/// The basis that isn't shown
#[derive(Clone)]
pub struct Other {
    pub basis: &'static str,
    pub end: Option<String>,
    pub left: Option<Value>,
    pub unit: Option<Unit>,
}

/// A note on a count
#[derive(Clone)]
pub enum Noted {
    /// The dose changed on a day after the fill, as the "records" or the "schedule" have it
    DoseChanged { t: String, by: &'static str },
    /// Some doses logged are in another unit
    UnitsOther,
}

/// One medication's estimate
#[derive(Clone)]
pub struct Supply {
    pub key: String,
    pub name: String,
    /// "days", "units", "count" (units counted from a count) or "none"
    pub basis: &'static str,
    /// The first day not covered
    pub end: Option<String>,
    pub days_left: Option<i64>,
    pub left: Option<Value>,
    pub unit: Option<Unit>,
    /// The shown basis's latest fill
    pub fill: Option<Merged>,
    /// Days carried into it from the fill before
    pub carried: Option<i64>,
    pub low: bool,
    /// The count ended more than 30 days ago
    pub ended: bool,
    pub lead: Value,
    pub other: Option<Other>,
    pub notes: Vec<Noted>,
    pub why_none: Option<&'static str>,
    pub remind: bool,
    pub off: bool,
    /// It rests on a strength the records have since stopped: `Some(true)` where they don't tell whether that was
    /// before or after
    pub waits: Option<bool>,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Supply {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Supply")
    }
}

impl Supply {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// One medication's estimate from its fills, its schedule lines, its doses logged and the person's own numbers for it.
/// The earlier end of the days and units bases is shown; a count on or after the latest fill, whatever its end; an end
/// beats none; a tie goes to the days basis. `count`.
pub fn count<L: Borrow<Line>, D: Borrow<Entry>>(
    _med: &Med,
    _lines: &[L],
    _doses: &[D],
    _today: Date,
    _own: Option<&Value>,
    _lead: i64,
    _zone: &Zone,
) -> Supply {
    Supply {
        key: String::new(),
        name: String::new(),
        basis: "",
        end: None,
        days_left: None,
        left: None,
        unit: None,
        fill: None,
        carried: None,
        low: false,
        ended: false,
        lead: Value::Null,
        other: None,
        notes: Vec::new(),
        why_none: None,
        remind: false,
        off: false,
        waits: None,
    }
}

/// What a profile's counts are made of
#[derive(Clone, Copy)]
pub struct Profile<'a> {
    pub medications: &'a [Med],
    /// Every schedule line
    pub lines: &'a [Line],
    /// The doses typed
    pub doses: &'a [Dose],
    pub phone: &'a [PhoneDose],
    /// The records' "supply": the person's own numbers, by medication
    pub own: &'a [Value],
}

/// The phone's doses of a watch summary as [`estimate`] reads them
pub fn phoned(_watch: &Value, _edition: Edition, _reader: &Zone) -> Vec<PhoneDose> {
    Vec::new()
}

/// The profile's days before, of its setting `meds.refillLead`
pub fn lead_of(_settings: &Settings) -> i64 {
    0
}

/// [`count`] of each current medication, with its own lines and doses: the typed by its key, the phone's by their
/// name. `zone`: the one a change's stamp is a day of. `estimate`.
pub fn estimate(_of: &Profile<'_>, _today: Date, _lead: i64, _zone: &Zone) -> Vec<Supply> {
    Vec::new()
}

/// The day a count is in the calendar: its lead of days before its end, or `today` once those have begun; none with
/// Remind me off, the count turned off, no end, an end before today, or a count that waits. `remind_day`.
pub fn remind_day(_e: &Supply, _today: Date) -> Option<Date> {
    None
}

/// The medications whose reminder's day is `today`, soonest end first: each `{key, name, end}`. The counts are made
/// only when some row has Remind me on. `remind_due`.
pub fn remind_due(_of: &Profile<'_>, _today: Date, _lead: i64, _zone: &Zone) -> Vec<Value> {
    Vec::new()
}
