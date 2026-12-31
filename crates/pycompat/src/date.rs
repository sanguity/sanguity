//! Dates and times as Python 3.12's `datetime` reads and writes them: `fromisoformat`, `isoformat` and
//! `astimezone(timezone.utc)`.

use std::fmt;

/// A day of the proleptic Gregorian calendar, as `datetime.date`. What's made here is in years 1 to 9999.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Date {
    pub year: u16,
    pub month: u8,
    pub day: u8,
}

/// A time zone's offset east of UTC, as `datetime.timezone`: whole seconds, and the microseconds `fromisoformat` also
/// takes, both of the same sign
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Offset(pub i32, pub i32);

/// As `datetime.datetime`. Equal means equal field by field, not the same instant as in Python.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct DateTime {
    pub date: Date,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
    pub micro: u32,
    pub offset: Option<Offset>,
}

// a record's date is part of the record: none of these writes it out
impl fmt::Debug for Date {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Date")
    }
}

impl fmt::Debug for Offset {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Offset")
    }
}

impl fmt::Debug for DateTime {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("DateTime")
    }
}

impl Date {
    /// `date.fromisoformat`; None where Python raises
    pub fn parse(_text: &str) -> Option<Date> {
        None
    }

    pub fn isoformat(&self) -> String {
        String::new()
    }

    /// `toordinal`: 0001-01-01 is 1
    pub fn ordinal(&self) -> i64 {
        0
    }

    /// `date.fromordinal`; None outside years 1 to 9999
    pub fn from_ordinal(_ordinal: i64) -> Option<Date> {
        None
    }

    /// Monday is 0
    pub fn weekday(&self) -> u8 {
        0
    }
}

impl DateTime {
    /// `datetime.fromisoformat`; None where Python raises
    pub fn parse(_text: &str) -> Option<DateTime> {
        None
    }

    pub fn isoformat(&self) -> String {
        String::new()
    }

    /// `astimezone(timezone.utc)` of a time with an offset. None without one, or where UTC's year isn't 1 to 9999.
    pub fn to_utc(&self) -> Option<DateTime> {
        None
    }

    /// `replace(microsecond=0)`
    pub fn without_micros(self) -> Self {
        self
    }
}
