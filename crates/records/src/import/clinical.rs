//! Values and the clinical words the importers share, as 0.4.2's `importers/common.py` has them: a value's number,
//! vital signs and the units they are converted from, hospital stays, allergies, immunizations and family history.
//! A record is an object with its fields in 0.4.2's order.

mod allergies;
mod family;

use std::fmt;

use pycompat::json::{Object, Value};

use super::Warning;
use crate::Edition;
use crate::labs::number::{DecimalComma, Number};
pub use allergies::{
    Allergy, NKA_CODES, NONE_CODES, allergy, allergy_name, kinds, names_something, no_name,
    none_parts, only_none_said, says_more, says_none_known, second_code, spelled, with_note,
};
pub use family::{
    Condition, Immunization, ROLE_CODE, ROLE_OID, Relative, age_text, age_text_of, dose_text,
    family_member, immunization, relation_code, relation_word,
};

/// A vital sign by its LOINC code: the code, the series' name and its unit
pub const VITALS: &[(&str, &str, &str)] = &[
    ("8302-2", "Height", "in"),
    ("8306-3", "Height", "in"),
    ("8310-5", "Temperature", "°F"),
    ("8867-4", "Heart rate (clinic)", "bpm"),
    ("8480-6", "Blood pressure, systolic", "mmHg"),
    ("8462-4", "Blood pressure, diastolic", "mmHg"),
    ("59408-5", "SpO2 (clinic)", "%"),
    ("2708-6", "SpO2 (clinic)", "%"),
    ("9279-1", "Respiratory rate (clinic)", "/min"),
    ("39156-5", "BMI", "kg/m²"),
    ("9843-4", "Head circumference", "cm"),
    ("8287-5", "Head circumference", "cm"),
];

/// The status of a medicine that an earlier visit's list has and the newest one hasn't, before the day of the last
/// visit that listed it
pub const LAST_LISTED: &str = "Last on a visit's list ";

/// A value as one line of words: a text or a number; "" for anything else
pub fn line(v: &Value) -> String {
    String::new()
}

/// The number of a result's value as its report gives it: a number given as one as it is; a value printed, its
/// bound aside, as [`number_text`] reads it; none for anything else
pub fn value_number(value: &Value, decimal_comma: DecimalComma) -> Option<Number> {
    None
}

/// [`value_number`] of a value printed
pub fn value_number_of(value: &str, decimal_comma: DecimalComma) -> Option<Number> {
    None
}

/// A lab series' text results, oldest first, every one of them
pub fn text_results<T: Ord>(txt: Vec<T>) -> Vec<T> {
    txt
}

/// [`text_results`] by the time alone: results of one time stay as they came
pub fn text_results_by_time<T>(txt: Vec<(String, T)>) -> Vec<(String, T)> {
    txt
}

/// A body weight in pounds; none in a unit that isn't known, none given among them
pub fn pounds(x: Option<f64>, unit: &str) -> Option<f64> {
    None
}

/// A temperature in °F, from °F (as it is; no unit given is °F) or °C, however written ("Cel", "[degF]", "deg C");
/// none in another unit
pub fn fahrenheit(x: Option<Number>, unit: &str) -> Option<Number> {
    None
}

/// A vital sign as it is charted
#[derive(Clone, PartialEq)]
pub struct Vital {
    pub name: &'static str,
    pub x: Option<Number>,
    pub unit: String,
}

/// A vital sign by its LOINC code, `x` converted from the unit reported where that is another than the series' own;
/// a temperature in a unit that isn't known stays in its own, so on a chart of its own; none for a code that
/// [`VITALS`] doesn't have
pub fn vital(loinc: &str, x: Option<Number>, unit: &str) -> Option<Vital> {
    None
}

/// The note for readings left out as their unit isn't known: how many were given, and what was measured with its unit.
/// Which readings repeat one another is the caller's to say: every one given is counted.
pub fn units_not_known(readings: &[(&str, &str)]) -> Warning {
    Warning::Plain(String::new())
}

/// The day a listing with that status was last on a visit's list ([`LAST_LISTED`]), as written; none for any other
/// status
pub fn last_listed(status: &str) -> Option<&str> {
    None
}

/// A lab day's title: "12 lab results", or "1 lab result · Northfield Lab"
pub fn lab_day_title(n: usize, org: &str) -> String {
    String::new()
}

/// A hospital stay: the fields of its "stay" event
#[derive(Clone, PartialEq)]
pub struct Stay {
    pub t: String,
    pub title: String,
    pub sub: String,
    pub detail: Object,
    pub end: String,
}

/// Without the record's text
impl fmt::Debug for Stay {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// Why a stay can't be worked out
#[derive(Clone, PartialEq, Eq)]
pub enum StayError {
    /// A day or time that can't be read, as given
    Day(String),
    /// Times with an offset and times without one, which can't be compared
    Offsets,
}

/// The variant alone: the text is the record's
impl fmt::Debug for StayError {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// A stay with real admit and discharge dates. `exact` is its start and end where the times
/// are known; otherwise it runs from the start of the admit day to the end of the discharge day. `how` says where the
/// dates came from.
pub fn stay(
    admit: &str,
    discharge: &str,
    place: &str,
    org: &str,
    how: &str,
    exact: Option<(&str, &str)>,
) -> Result<Stay, StayError> {
    Ok(Stay {
        t: String::new(),
        title: String::new(),
        sub: String::new(),
        detail: Object::new(),
        end: String::new(),
    })
}

/// Hospital stays guessed from inpatient lab results, for sources with no admit or discharge data: the fields of each
/// one's event.
///
/// `admissions` has the times of the results that name their admission date, under that date ("Mar 02, 2026");
/// `inpatient` the times of the inpatient results that don't, grouped into one stay wherever results are at most two
/// days apart. An error where a time that has to be compared can't be.
pub fn inferred_stays(
    admissions: &[(String, Vec<String>)],
    inpatient: &[String],
    org: &str,
) -> Result<Vec<Stay>, StayError> {
    Ok(Vec::new())
}

/// A date a file gives without its day ("2010", "201003" or "2010-03"), as "2010" or "2010-03"; none for any other
pub fn partly(written: &str) -> Option<String> {
    None
}

/// For the phone app: what is kept as "dated" beside a record's date whose file gives no day (`written`, its date as
/// the file has it), so that no day is said that the file doesn't have. None for any other, and on a server.
pub fn dated(date: Option<&str>, written: &str, edition: Edition) -> Option<String> {
    None
}
