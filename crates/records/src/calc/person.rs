//! About this person, as `server/person.py` reads it: age, sex, height and what follows from them

use pycompat::date::Date;
use pycompat::json::Value;

use crate::snapshot::ctx::Settings;
use crate::snapshot::records::{Map, Records};

/// Blood types as typed, and as the emergency card says them
pub const BLOOD_TYPES: &[(&str, &str)] = &[];

/// The sex used for reference ranges, and how it is said
pub const SEXES: &[(&str, &str)] = &[];

/// A pound in kilograms, by definition
pub const LB_KG: f64 = 0.0;

/// About this person, each filled in
#[derive(Clone, Default)]
pub struct Person {
    pub birth_date: String,
    pub sex: String,
    pub heights: Vec<Value>,
    pub due_date: String,
    pub blood_type: String,
    pub contacts: Vec<Value>,
}

/// The WHO's adult category of a BMI
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct BmiRange {
    pub range: &'static str,
    pub name: &'static str,
}

pub fn of(settings: &Settings) -> Person {
    let _ = settings;
    Person::default()
}

/// The day a value starts with, where it is at least a day's text
pub fn day(text: &str) -> Option<Date> {
    let _ = text;
    None
}

/// Whole years from the birth date to the day
pub fn age_on(birth: &str, day: &str) -> Option<i64> {
    let _ = (birth, day);
    None
}

/// Whole months from the birth date to the day. A month is complete on the same day of the month, or on the month's
/// last day for a birth late in a longer month.
pub fn months(birth: &str, day: &str) -> Option<i64> {
    let _ = (birth, day);
    None
}

/// The height in effect on the day: the latest dated on or before it
pub fn height_on<'a>(heights: &'a [Value], day: &str) -> Option<&'a Value> {
    let _ = (heights, day);
    None
}

/// kg/m² from a weight in "kg" or "lb" and a height in cm
pub fn bmi(weight: f64, unit: &str, cm: f64) -> Option<f64> {
    let _ = (weight, unit, cm);
    None
}

/// The WHO's adult category of a BMI, read at one decimal as it is shown
pub fn who_bmi(v: f64) -> Option<BmiRange> {
    let _ = v;
    None
}

/// Feet, and inches to one decimal
pub fn ftin(cm: f64) -> (f64, f64) {
    (cm, cm)
}

/// "172.5 cm" or "5 ft 8 in"
pub fn text(cm: f64, unit: &str) -> String {
    let _ = (cm, unit);
    String::new()
}

/// Heights in the records the page loads, which a clinic's vitals brought: newest first, one a day, those a height
/// can't be left out
pub fn recorded(data: &Records, most: usize) -> Vec<Value> {
    let _ = (data, most);
    Vec::new()
}

/// Heights an uploaded Apple Health export brought (a watch summary's "heights": [day, cm, source, unit typed]), newest
/// first, those a height can't be left out
pub fn from_phone(watch: &Map, most: usize) -> Vec<Value> {
    let _ = (watch, most);
    Vec::new()
}

/// The sex used for reference ranges: "female", "male" or ""
pub fn sex_for_ranges(settings: &Settings) -> String {
    let _ = settings;
    String::new()
}
