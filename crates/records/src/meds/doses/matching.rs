//! A medication's doses held against what its schedule gives, and the phone's doses, by their name

use std::borrow::Borrow;
use std::marker::PhantomData;

use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::zone::Zone;

use super::Dose;
use crate::meds::list::Med;
use crate::meds::schedule::{Course, Line};
use crate::snapshot::records::Map;

/// A dose, typed or the phone's, as it's held against a schedule and counted
#[derive(Clone)]
pub struct Entry {
    /// The wall clock's `YYYY-MM-DDTHH:MM`
    pub t: String,
    /// The scheduled time it was logged against
    pub slot: Option<String>,
    pub asneeded: bool,
    pub status: Value,
    pub amount: Value,
    pub unit: Value,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Entry {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Entry")
    }
}

impl From<&Dose> for Entry {
    fn from(_d: &Dose) -> Entry {
        Entry {
            t: String::new(),
            slot: None,
            asneeded: false,
            status: Value::Null,
            amount: Value::Null,
            unit: Value::Null,
        }
    }
}

impl From<&PhoneDose> for Entry {
    fn from(_d: &PhoneDose) -> Entry {
        Entry {
            t: String::new(),
            slot: None,
            asneeded: false,
            status: Value::Null,
            amount: Value::Null,
            unit: Value::Null,
        }
    }
}

/// The doses logged: taken (late ones included), late and skipped
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    pub logged: usize,
    pub taken: usize,
    pub late: usize,
    pub skipped: usize,
}

impl Counts {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// `counts`
pub fn counts(_doses: &[Entry]) -> Counts {
    Counts::default()
}

/// The doses a medication's schedule lines give on a day: each time "HH:MM" with its amount, by time. A paused line
/// gives none. `scheduled`.
pub fn scheduled<'a, L: Borrow<Line>>(
    _lines: &'a [L],
    _day: Date,
    _course: &Course<'a>,
) -> Vec<(&'a str, &'a Value)> {
    Vec::new()
}

/// Each scheduled time "YYYY-MM-DDTHH:MM", in order, with the dose logged for it, and the other doses; both by their
/// places in what is given. One logged against a time takes the first of that time on its own day not yet taken; one
/// without takes one not yet taken within `WINDOW` minutes, either side of midnight: the nearest of those whose time
/// had come, unless one still to come is within `SOON` minutes and nearer, or none has come. `match`.
pub fn matched<S: AsRef<str>>(_sched: &[S], _doses: &[Entry]) -> (Vec<Option<usize>>, Vec<usize>) {
    (Vec::new(), Vec::new())
}

/// The doses a schedule gives on some days, up to today, and what was logged of them
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ScheduleCounts {
    pub scheduled: usize,
    pub taken: usize,
    pub late: usize,
    pub skipped: usize,
    /// Doses logged on those days that aren't one of them
    pub other: usize,
}

impl ScheduleCounts {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// The counts of the schedule's doses on `days`, each once its time has come (`now`: the person's wall clock) or a dose
/// is logged for it. The day before the first and the day after the last are matched too. Only the times near a logged
/// dose are put together and matched; those of the other days are counted.
pub fn schedule_counts<L: Borrow<Line>>(
    _lines: &[L],
    _doses: &[Entry],
    _days: &[Date],
    _now: &DateTime,
    _course: &Course<'_>,
) -> ScheduleCounts {
    ScheduleCounts::default()
}

/// A dose event of a watch summary
#[derive(Clone)]
pub struct PhoneDose {
    /// The wall clock's `YYYY-MM-DDTHH:MM`
    pub t: String,
    pub name: String,
    pub status: &'static str,
    /// The amount in words
    pub dose: String,
    pub app: String,
    pub amount: Value,
    pub unit: String,
}

/// The type's name only: it holds what a phone sent
impl std::fmt::Debug for PhoneDose {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("PhoneDose")
    }
}

impl PhoneDose {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// The dose events of a watch summary, as wall times of `zone` (a time with no offset, or no zone: as given)
pub fn phone_doses(_watch: &Value, _zone: Option<&Zone>) -> Vec<PhoneDose> {
    Vec::new()
}

/// Whether a phone's dose of that name is of the medication's strength: 2 the same, 0 another, 1 when either doesn't
/// say. `told`.
pub fn told(_med: &Med, _name: &str) -> u8 {
    0
}

/// The key of the profile's medication a phone's dose of a name is of: `phone_med`
pub struct PhoneMed<'a> {
    meds: PhantomData<&'a Med>,
}

impl<'a> PhoneMed<'a> {
    pub fn new<M: Borrow<Med>>(_meds: &'a [M], _today: Date) -> PhoneMed<'a> {
        PhoneMed { meds: PhantomData }
    }

    /// The medication a dose of `name` on `day` (none: now) is of; the name's own key where none fits it, or two alike
    pub fn key(&mut self, _name: &str, _day: Option<&str>) -> String {
        String::new()
    }
}
