//! Dates as an export writes them, the totals of each day, and the values they are written as

use pycompat::date::DateTime;
use pycompat::json::{Object, Value};

use crate::import::{Budget, Stop};

/// A record spanning more than this is no total of a day or a week
pub(super) const MAX_SPAN_DAYS: i64 = 8;

/// The instant in microseconds, counted from the start of 0001-01-01 in UTC
pub(super) fn instant(_t: &DateTime) -> i64 {
    0
}

/// `int(t.timestamp())`
pub(super) fn unix(_t: &DateTime) -> i64 {
    0
}

/// `datetime.fromtimestamp(t, timezone.utc).isoformat()`
pub(super) fn unix_said(_t: i64) -> String {
    String::new()
}

pub(super) fn seconds(_micros: i64) -> f64 {
    0.0
}

/// A day, by its `toordinal()`
pub(super) fn day_said(_day: i64) -> Value {
    Value::Null
}

/// "2024-03-09 23:41:07 -0500" as a time with its offset (its own date is the record's day); None in year 1 or 9999,
/// which an offset can carry past the calendar's edge in UTC
pub(super) fn when(_s: &str) -> Option<DateTime> {
    None
}

/// Each day of an interval, by midnights in the start's offset, with the share of the interval that is in it
pub(super) fn split_days(_start: &DateTime, _end: &DateTime) -> Vec<(i64, f64)> {
    Vec::new()
}

/// A whole number of any size, as Python makes an int of a finite float
pub(super) fn whole(_v: f64) -> Value {
    Value::Null
}

pub(super) fn text(_s: &str) -> Value {
    Value::Null
}

/// `s or None`
pub(super) fn or_null(_s: &str) -> Value {
    Value::Null
}

pub(super) fn object<'a>(_fields: impl IntoIterator<Item = (&'a str, Value)>) -> Object {
    Object::new()
}

/// A metric's key, name, unit and group
pub(super) type Meta = (&'static str, &'static str, &'static str, &'static str);

/// One of the quantities that make a metric
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Quantity {
    Steps,
    Distance,
    Active,
    Heart,
    Resting,
    Variability,
    Oxygen,
    Breathing,
    Weight,
    Fat,
    Lean,
    Fitness,
}

impl Quantity {
    pub(super) fn of(_kind: &str) -> Option<Quantity> {
        None
    }

    pub(super) fn summed(self) -> bool {
        false
    }

    pub(super) fn factor(self, _unit: &str) -> Option<f64> {
        None
    }
}

/// Each day's points, by metric
#[derive(Default)]
pub(super) struct Points;

impl Points {
    pub(super) fn put(&mut self, _key: &'static str, _day: i64, _v: f64) {
    }

    pub(super) fn count(&mut self, _key: &'static str, _day: i64, _n: usize) {
    }

    pub(super) fn metrics(self, _meta: &[Meta]) -> Vec<Value> {
        Vec::new()
    }
}

/// The totals and averages of each day
#[derive(Default)]
pub(super) struct Totals;

impl Totals {
    pub(super) fn add_sum(
        &mut self,
        _q: Quantity,
        _day: i64,
        _source: &str,
        _v: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn add_reading(
        &mut self,
        _q: Quantity,
        _day: i64,
        _v: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn points(self) -> Points {
        Points
    }
}

/// The metrics of [`Totals::points`] and of sleep
pub(super) fn metrics(_points: Points) -> Vec<Value> {
    Vec::new()
}
