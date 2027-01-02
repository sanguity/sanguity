//! A child's growth percentiles, as `server/growth.py` works them out from the growth tables: the WHO's charts to two
//! years, the CDC's from two to twenty. Where a measurement falls, never what that means.
//!
//! The tables are given at run time ([`Growth`]); without them there are no percentiles.

use super::person::Person;
use crate::snapshot::shelf::Growth;

/// A measurement the charts have
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Key {
    /// kg
    Weight,
    /// cm: the length under two, the height from two
    Height,
    /// kg/m², from two
    Bmi,
    /// cm, under two
    Head,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Sex {
    Male,
    Female,
}

impl Sex {
    /// The sex as About this person holds it; None for any other, which has no charts
    pub fn of(held: &str) -> Option<Sex> {
        None
    }
}

/// The age on a day for growth charts
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Age {
    /// The age the charts are read at: corrected for a baby born early, under two
    pub days: i64,
    /// Since birth
    pub chrono: i64,
    pub corrected: bool,
}

/// Which charts an age in days is read on
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Chart {
    Who,
    Cdc,
}

impl Chart {
    pub fn said(self) -> &'static str {
        ""
    }
}

pub fn chart(days: f64) -> Chart {
    Chart::Who
}

/// None without a birth date, before it (or before the due date, for a baby born early), or at twenty and over
pub fn age(day: &str, person: &Person) -> Option<Age> {
    None
}

/// The percentile, 0 to 100, of a measurement `x` at an age in days; None when the charts have none for it
pub fn percentile(growth: &Growth, key: Key, sex: Sex, days: f64, x: f64) -> Option<f64> {
    None
}

/// "62nd", "below the 1st", "above the 99th"
pub fn said(p: f64) -> String {
    String::new()
}
