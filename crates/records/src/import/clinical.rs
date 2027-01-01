//! Values and the clinical words the importers share, as 0.4.2's `importers/common.py` has them: a value's number,
//! vital signs and the units they are converted from, hospital stays, allergies, immunizations and family history.
//! A record is an object with its fields in 0.4.2's order.

mod allergies;
mod family;

use std::collections::BTreeSet;
use std::fmt;

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{first, is_space, join_words, lower, strip};

use super::Warning;
use crate::Edition;
use crate::labs::build::day_title;
use crate::labs::number::{DecimalComma, Number, bound_at, number_text, spaces};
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

/// What a pound is in each unit a body weight is given in
const POUNDS: &[(&[&str], f64)] = &[
    (&["lb", "lbs", "[lb_av]", "pound", "pounds"], 1.0),
    (&["kg", "kgs", "kilogram", "kilograms"], 2.20462),
    (&["g", "gm", "gram", "grams"], 0.002_204_62),
    (&["oz", "[oz_av]", "ounce", "ounces"], 0.0625),
];

/// The status of a medicine that an earlier visit's list has and the newest one hasn't, before the day of the last
/// visit that listed it
pub const LAST_LISTED: &str = "Last on a visit's list ";

/// A value as one line of words: a text or a number; "" for anything else
pub fn line(v: &Value) -> String {
    match v {
        Value::Str(s) => join_words(s),
        Value::Int(_) | Value::Float(_) | Value::Decimal(..) => py_str(v),
        _ => String::new(),
    }
}

/// The number of a result's value as its report gives it: a number given as one as it is; a value printed, its
/// bound aside, as [`number_text`] reads it; none for anything else
pub fn value_number(value: &Value, decimal_comma: DecimalComma) -> Option<Number> {
    let given = |value: f64, whole| value.is_finite().then_some(Number { value, whole });
    match value {
        Value::Int(n) => given(n.to_f64()?, true),
        Value::Float(x) | Value::Decimal(x, _) => given(*x, false),
        Value::Str(s) => value_number_of(s, decimal_comma),
        _ => None,
    }
}

/// [`value_number`] of a value printed
pub fn value_number_of(value: &str, decimal_comma: DecimalComma) -> Option<Number> {
    let after = bound_at(value, spaces(value, 0)).and_then(|end| value.get(end..));
    number_text(after.unwrap_or(value), decimal_comma)
}

/// A lab series' text results, oldest first, every one of them
pub fn text_results<T: Ord>(mut txt: Vec<T>) -> Vec<T> {
    txt.sort();
    txt
}

/// [`text_results`] by the time alone: results of one time stay as they came
pub fn text_results_by_time<T>(mut txt: Vec<(String, T)>) -> Vec<(String, T)> {
    txt.sort_by(|a, b| a.0.cmp(&b.0));
    txt
}

/// A body weight in pounds; none in a unit that isn't known, none given among them
pub fn pounds(x: Option<f64>, unit: &str) -> Option<f64> {
    let unit = lower(strip(unit));
    let unit = unit.trim_end_matches('.');
    let (_, pound) = POUNDS.iter().find(|(names, _)| names.contains(&unit))?;
    Some(x? * pound)
}

/// A temperature in °F, from °F (as it is; no unit given is °F) or °C, however written ("Cel", "[degF]", "deg C");
/// none in another unit
pub fn fahrenheit(x: Option<Number>, unit: &str) -> Option<Number> {
    let mut scale = lower(unit);
    scale.retain(|c| c.is_ascii_lowercase());
    let scale = ["degrees", "degree", "deg"]
        .iter()
        .find_map(|degrees| scale.strip_prefix(degrees))
        .unwrap_or(&scale);
    match scale {
        "" | "f" | "fahrenheit" => x,
        "c" | "cel" | "celsius" => x.map(|x| one_place(x.value * 9.0 / 5.0 + 32.0)),
        _ => None,
    }
}

/// `round(x, 1)`
fn one_place(x: f64) -> Number {
    Number {
        value: round_to(x, 1),
        whole: false,
    }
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
    let code = strip(loinc);
    let &(_, name, out) = VITALS.iter().find(|(c, ..)| *c == code)?;
    let mut out = out.to_owned();
    let u = lower(strip(unit));
    let x = x.map(|x| match (name, u.as_str()) {
        ("Height", "cm") => one_place(x.value / 2.54),
        ("Height", "m") => one_place(x.value / 0.0254),
        ("Head circumference", "in" | "[in_i]") => one_place(x.value * 2.54),
        ("Temperature", _) => fahrenheit(Some(x), unit).unwrap_or_else(|| {
            strip(unit).clone_into(&mut out);
            x
        }),
        _ => x,
    });
    Some(Vital { name, x, unit: out })
}

/// The note for readings left out as their unit isn't known: how many were given, and what was measured with its unit.
/// Which readings repeat one another is the caller's to say: every one given is counted.
pub fn units_not_known(readings: &[(&str, &str)]) -> Warning {
    let n = readings.len();
    let kinds: BTreeSet<String> = readings
        .iter()
        .map(|(what, unit)| {
            let unit = first(strip(unit), 20);
            let unit = if unit.is_empty() { "no unit" } else { unit };
            format!("{what} ({unit})")
        })
        .collect();
    let more = match kinds.len().checked_sub(10) {
        Some(more @ 1..) => format!(" and {more} more"),
        _ => String::new(),
    };
    let named = kinds.into_iter().take(10).collect::<Vec<_>>().join(", ");
    let (s, were) = if n == 1 { ("", "was") } else { ("s", "were") };
    Warning::Plain(format!(
        "{n} reading{s} in a unit Sanguity doesn't know {were} left out: {named}{more}."
    ))
}

/// A character as Python's `re` compares it with an ASCII letter when case doesn't matter
pub(super) fn folded(c: char) -> char {
    match c {
        '\u{130}' | '\u{131}' => 'i',
        '\u{17f}' => 's',
        '\u{212a}' => 'k',
        _ => c.to_ascii_lowercase(),
    }
}

/// What follows `start`, written in lower case, where `s` starts with it in either case
fn after<'a>(s: &'a str, start: &str) -> Option<&'a str> {
    let mut chars = s.chars();
    start
        .chars()
        .all(|expected| chars.next().map(folded) == Some(folded(expected)))
        .then_some(chars.as_str())
}

/// The day a listing with that status was last on a visit's list ([`LAST_LISTED`]), as written; none for any other
/// status
pub fn last_listed(status: &str) -> Option<&str> {
    let day = after(status, LAST_LISTED)?.get(..10)?;
    day.bytes()
        .enumerate()
        .all(|(at, b)| match at {
            4 | 7 => b == b'-',
            _ => b.is_ascii_digit(),
        })
        .then_some(day)
}

/// A lab day's title: "12 lab results", or "1 lab result · Northfield Lab"
pub fn lab_day_title(n: usize, org: &str) -> String {
    with_org(day_title(n), org)
}

fn with_org(title: String, org: &str) -> String {
    if org.is_empty() {
        title
    } else {
        format!("{title} · {org}")
    }
}

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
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
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Stay")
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
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            StayError::Day(_) => "Day",
            StayError::Offsets => "Offsets",
        })
    }
}

const DAY_MICROS: i64 = 86_400_000_000;

fn stay_event(t: String, org: &str, sub: String, detail: Object, end: String) -> Stay {
    Stay {
        t,
        title: with_org("Hospital stay".to_owned(), org),
        sub,
        detail,
        end,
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
    // the first ten characters, which may hold an hour too: nights are the whole days between the two
    let at = |s: &str| {
        let read = moment(first(s, 10)).ok_or_else(|| StayError::Day(s.to_owned()));
        read.map(|(micros, _)| micros)
    };
    let nights = (at(discharge)? - at(admit)?).div_euclid(DAY_MICROS);
    let (start, end) = match exact {
        Some((start, end)) => (start.to_owned(), end.to_owned()),
        None => (
            format!("{}T00:00:00", first(admit, 10)),
            format!("{}T23:59:00", first(discharge, 10)),
        ),
    };
    let sub = match nights {
        0 => format!("{place} · same day"),
        1 => format!("{place} · 1 night"),
        _ => format!("{place} · {nights} nights"),
    };
    let detail = Object::from([
        ("type", text("stay")),
        ("admit", text(admit)),
        ("discharge", text(discharge)),
        ("where", text(place)),
        ("how", text(how)),
    ]);
    Ok(stay_event(start, org, sub, detail, end))
}

/// A day written "Mar 02, 2026", as `strptime` reads it with "%b %d, %Y": its start as an ISO time
fn admission_day(s: &str) -> Option<String> {
    const MONTHS: [&str; 12] = [
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    ];
    let (month, rest) = s.split_at_checked(3)?;
    let month = (1..)
        .zip(MONTHS)
        .find(|(_, name)| month.eq_ignore_ascii_case(name))?
        .0;
    let spaced = |s: &'_ str| -> Option<String> {
        let rest = s.trim_start_matches(is_space);
        (rest.len() < s.len()).then(|| rest.to_owned())
    };
    let rest = spaced(rest)?;
    let (day, year) = rest.split_once(',')?;
    let digit = |c: char| pycompat::text::decimal(c).map(u32::from);
    let mut digits = day.chars();
    let day = match (digits.next()?, digits.next(), digits.next()) {
        (a @ '1'..='9', None, _) => digit(a)?,
        (a @ '3', Some(b @ ('0' | '1')), None) | (a @ '0', Some(b @ '1'..='9'), None) => {
            digit(a)? * 10 + digit(b)?
        }
        (a @ ('1' | '2'), Some(b), None) => digit(a)? * 10 + digit(b)?,
        _ => return None,
    };
    let year = spaced(year)?;
    if year.chars().count() != 4 {
        return None;
    }
    let year = year.chars().try_fold(0, |n, c| Some(n * 10 + digit(c)?))?;
    let written = format!("{year:04}-{month:02}-{day:02}");
    DateTime::parse(&written)?;
    // a year before 1000 is written without zeros before it
    Some(format!("{year}-{month:02}-{day:02}T00:00:00"))
}

/// A time cut to its seconds, in microseconds from a fixed time, and whether it says an offset
fn moment(t: &str) -> Option<(i64, bool)> {
    let t = DateTime::parse(first(t, 19))?;
    let seconds = t.date.ordinal() * 86_400
        + i64::from(t.hour) * 3600
        + i64::from(t.minute) * 60
        + i64::from(t.second);
    let offset = t
        .offset
        .map_or(0, |o| i64::from(o.0) * 1_000_000 + i64::from(o.1));
    let micros = seconds * 1_000_000 + i64::from(t.micro) - offset;
    Some((micros, t.offset.is_some()))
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
    let mut out = Vec::new();
    for (admitted, times) in admissions {
        let Some(start) = admission_day(admitted) else {
            continue;
        };
        // an admission is listed with the times of its results: with none there is no day to end it on
        let last = times.iter().max();
        let last = last.ok_or_else(|| StayError::Day(String::new()))?;
        let day = first(last, 10);
        let detail = Object::from([
            ("type", text("stay")),
            ("admit", text(admitted.as_str())),
            ("lastResult", text(last.as_str())),
            ("results", count(times.len())),
        ]);
        let sub = format!("Admitted {admitted} · last inpatient result {day}");
        out.push(stay_event(
            start,
            org,
            sub,
            detail,
            format!("{day}T23:59:00"),
        ));
    }
    let mut sorted: Vec<&str> = inpatient.iter().map(String::as_str).collect();
    sorted.sort_unstable();
    // each stay's first and last time, and how many
    let mut clusters: Vec<(&str, &str, usize)> = Vec::new();
    for t in sorted {
        if let Some((_, last, n)) = clusters.last_mut() {
            let read = |t: &str| moment(t).ok_or_else(|| StayError::Day(t.to_owned()));
            let (now, then) = (read(t)?, read(last)?);
            if now.1 != then.1 {
                return Err(StayError::Offsets);
            }
            if (now.0 - then.0).div_euclid(DAY_MICROS) <= 2 {
                (*last, *n) = (t, *n + 1);
                continue;
            }
        }
        clusters.push((t, t, 1));
    }
    for (start, last, n) in clusters {
        let (from, to) = (first(start, 10), first(last, 10));
        let detail = Object::from([
            ("type", text("stay")),
            ("admit", text(from)),
            ("lastResult", text(last)),
            ("results", count(n)),
        ]);
        let sub = format!("Inpatient results {from} – {to}");
        let (start, end) = (format!("{from}T00:00:00"), format!("{to}T23:59:00"));
        out.push(stay_event(start, org, sub, detail, end));
    }
    Ok(out)
}

/// A date a file gives without its day ("2010", "201003" or "2010-03"), as "2010" or "2010-03"; none for any other
pub fn partly(written: &str) -> Option<String> {
    let s = strip(written);
    let (year, month) = s.split_at_checked(4)?;
    let digits = |s: &str| s.bytes().all(|b| b.is_ascii_digit());
    if !digits(year) {
        return None;
    }
    if month.is_empty() {
        return Some(year.to_owned());
    }
    let month = month.strip_prefix('-').unwrap_or(month);
    let known = month.len() == 2 && digits(month) && ("01"..="12").contains(&month);
    known.then(|| format!("{year}-{month}"))
}

/// For the phone app: what is kept as "dated" beside a record's date whose file gives no day (`written`, its date as
/// the file has it), so that no day is said that the file doesn't have. None for any other, and on a server.
pub fn dated(date: Option<&str>, written: &str, edition: Edition) -> Option<String> {
    let date = date.filter(|date| !date.is_empty());
    (edition == Edition::Phone && date.is_some())
        .then(|| partly(written))
        .flatten()
}
