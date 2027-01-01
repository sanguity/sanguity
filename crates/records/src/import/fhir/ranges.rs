//! An Observation's category, its flag, and of its reference ranges the one that is this patient's

use std::borrow::Cow;
use std::collections::BTreeSet;

use pycompat::date::Date;
use pycompat::json::{Object, Value, py_str};
use pycompat::text::{lower, strip};

use super::parse::{field, shape, str_or_empty, text};
use super::value::{at, codes, is_true, iso, num, said, text_of};
use crate::import::clinical::age_text;
use crate::import::{Budget, Stop};
use crate::labs::number::{Comparator, DecimalComma, whole};
use crate::labs::ranges::{Bounds, Edge, kept_flag_of, range_edge, range_text};

/// A document says its numbers in no country's way
const COMMAS: DecimalComma = DecimalComma::Unknown;

/// A reference range that is for healthy people
const NORMAL: [&str; 3] = ["", "normal", "normal range"];
/// One of a goal of treatment
const GOAL: [&str; 7] = [
    "recommended",
    "treatment",
    "therapeutic",
    "therapeutic desired level",
    "recommended range",
    "treatment range",
    "therapeutic range",
];

/// [`codes`] of a part that has to be written as FHIR's
fn coded(cc: &Value) -> Result<Vec<&Value>, Stop> {
    codes(cc, None).map_err(|_| shape())
}

/// The codes and words an Observation's categories say, in lower case
pub(super) fn category(o: &Object) -> Result<BTreeSet<String>, Stop> {
    let given = match at(o, "category") {
        Some(Value::Array(items)) => items.as_slice(),
        Some(one @ Value::Object(_)) => std::slice::from_ref(one),
        Some(_) => return Err(shape()),
        None => &[],
    };
    let mut out = BTreeSet::new();
    for c in given {
        for code in coded(c)? {
            let Value::Str(code) = code else {
                return Err(shape());
            };
            out.insert(lower(code));
        }
        let Value::Object(c) = c else {
            return Err(shape());
        };
        match at(c, "text") {
            Some(Value::Str(text)) => {
                out.insert(lower(text));
            }
            Some(_) => return Err(shape()),
            None => {}
        }
    }
    Ok(out)
}

/// The members of a list, or the one thing given, none where it counts as false
fn one_or_more(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        one if is_true(one) => std::slice::from_ref(one),
        _ => &[],
    }
}

/// The flag of a result from its laboratory's interpretations, each concept's codes and words, and its range
pub(super) fn flag(
    interpretation: &Value,
    x: &Value,
    bounds: &Bounds,
    comparator: Comparator,
) -> Result<String, Stop> {
    let mut words = Vec::new();
    for c in one_or_more(interpretation) {
        words.extend(coded(c)?.into_iter().map(str_or_empty));
        words.push(str_or_empty(text_of(c).map_err(|_| shape())?));
    }
    let words: Vec<&str> = words.iter().map(String::as_str).collect();
    let x = match x {
        Value::Bool(_) | Value::Str(_) => None,
        x => num(x),
    };
    Ok(kept_flag_of(&words, x, bounds, comparator))
}

/// The codes of interpretations that are texts
pub(super) fn interpretation_codes(interpretation: &Value) -> Result<Vec<&str>, Stop> {
    let given = match interpretation {
        Value::Array(items) => items.as_slice(),
        one => std::slice::from_ref(one),
    };
    let mut out = Vec::new();
    for c in given {
        out.extend(coded(c)?.into_iter().filter_map(|code| match code {
            Value::Str(code) => Some(code.as_str()),
            _ => None,
        }));
    }
    Ok(out)
}

/// A number as the server holds it: as a JSON number, or read from a text
pub(super) fn number(x: &Value) -> Value {
    match (x, num(x)) {
        (Value::Str(_), Some(n)) if n.whole => whole(n.value),
        (Value::Str(_), Some(n)) => Value::Float(n.value),
        (_, Some(_)) => x.clone(),
        _ => Value::Null,
    }
}

/// The number at "value" of a Quantity
fn quantity_value(q: &Value) -> Value {
    match q {
        Value::Object(q) => number(field(q, "value")),
        _ => Value::Null,
    }
}

/// A FHIR Age (a Quantity) as text: "52" in years, "18 months"
pub(super) fn age(q: &Value) -> String {
    let Value::Object(quantity) = q else {
        return String::new();
    };
    let unit = at(quantity, "code").unwrap_or_else(|| field(quantity, "unit"));
    let unit = match unit {
        Value::Str(_) | Value::Int(_) | Value::Float(_) | Value::Decimal(..) => str_or_empty(unit),
        _ => String::new(),
    };
    age_text(&quantity_value(q), &unit)
}

/// A Range of ages as text
pub(super) fn age_range(r: &Value) -> String {
    let Value::Object(r) = r else {
        return String::new();
    };
    let (lo, hi) = (age(field(r, "low")), age(field(r, "high")));
    match (lo.is_empty(), hi.is_empty()) {
        (false, false) => format!("{lo}\u{2013}{hi}"),
        (false, true) => format!("from {lo}"),
        (true, false) => format!("to {hi}"),
        (true, true) => String::new(),
    }
}

/// The codes and words of a concept, stripped and in lower case
fn words(cc: &Value) -> Vec<String> {
    let codes = codes(cc, None).unwrap_or_default();
    let said = said(cc);
    codes
        .into_iter()
        .map(str_or_empty)
        .chain([said])
        .map(|word| lower(strip(&word)))
        .filter(|word| !word.is_empty())
        .collect()
}

fn typed(rr: &Object) -> Vec<String> {
    words(at(rr, "type").unwrap_or_else(|| field(rr, "meaning")))
}

/// Whether a text holds "critical" or "panic" as a word
fn grave(said: &str) -> bool {
    said.split(|c: char| !pycompat::text::is_word(c))
        .any(|word| word == "critical" || word == "panic")
}

/// A Patient's birth date where it gives the whole of it
fn born(patient: Option<&Object>, seen: &mut Vec<String>) -> Option<Date> {
    let Some(Value::Str(born)) = patient.map(|p| field(p, "birthDate")) else {
        return None;
    };
    let written = born.len() == 10
        && born.bytes().enumerate().all(|(at, c)| match at {
            4 | 7 => c == b'-',
            _ => c.is_ascii_digit(),
        });
    if !written {
        return None;
    }
    iso(&Value::Str(born.clone()), seen)?;
    Date::parse(born)
}

/// The day someone born then is `n` of `unit` old, none for a unit that isn't known or a day past the calendar
fn at_age(born: Date, n: f64, unit: &str) -> Option<i64> {
    let days = match unit {
        "wk" | "week" | "weeks" => Some(7.0),
        "d" | "day" | "days" => Some(1.0),
        _ => None,
    };
    // far past the calendar's end, and exact as a float
    let within = |x: f64| {
        let x = x.round_ties_even();
        (x.abs() < 1e9).then_some(x as i64)
    };
    if let Some(days) = days {
        let day = born.ordinal() + within(n * days)?;
        return Date::from_ordinal(day).map(|day| day.ordinal());
    }
    let months = match unit {
        "a" | "y" | "yr" | "yrs" | "year" | "years" => 12.0,
        "mo" | "month" | "months" => 1.0,
        _ => return None,
    };
    let month = i64::from(born.year) * 12 + i64::from(born.month) - 1 + within(n * months)?;
    let year = u16::try_from(month.div_euclid(12)).ok()?;
    let month = u8::try_from(month.rem_euclid(12) + 1).ok()?;
    (1..=born.day)
        .rev()
        .find_map(|day| Date::parse(&format!("{year:04}-{month:02}-{day:02}")))
        .map(|day| day.ordinal())
}

/// Whether a reference range is the one for healthy people like this patient then
#[derive(Clone, Copy, PartialEq)]
enum Fits {
    Yes,
    /// It can't be told
    Unsure,
    No,
}

fn applies(
    rr: &Object,
    patient: Option<&Object>,
    mine: &str,
    t: &str,
    seen: &mut Vec<String>,
) -> Fits {
    let said = typed(rr);
    if said.iter().any(|w| GOAL.contains(&w.as_str()) || grave(w)) {
        return Fits::No;
    }
    let mut sure = said.is_empty() || said.iter().any(|w| NORMAL.contains(&w.as_str()));
    let whom = match at(rr, "appliesTo") {
        Some(Value::Array(items)) => items.as_slice(),
        Some(one) => std::slice::from_ref(one),
        None => &[],
    };
    for cc in whom {
        let sex = words(cc).iter().find_map(|w| match w.as_str() {
            "m" | "male" | "males" | "men" | "man" | "248153007" => Some("male"),
            "f" | "female" | "females" | "women" | "woman" | "248152002" => Some("female"),
            _ => None,
        });
        match sex {
            Some(sex) if mine == "male" || mine == "female" => {
                if sex != mine {
                    return Fits::No;
                }
            }
            _ => sure = false,
        }
    }
    if let Value::Object(age) = field(rr, "age") {
        let born = born(patient, seen);
        let day = Date::parse(t.get(..10).unwrap_or_default()).map(|day| day.ordinal());
        for end in ["low", "high"] {
            let Value::Object(q) = field(age, end) else {
                continue;
            };
            let Some(n) = num(field(q, "value")) else {
                continue;
            };
            // a high of 17 years holds until the 18th birthday
            let n = if end == "high" && n.value == n.value.trunc() {
                n.value + 1.0
            } else {
                n.value
            };
            let unit = at(q, "code").or_else(|| at(q, "unit"));
            let unit = unit.map_or_else(|| "a".to_owned(), py_str);
            let to = born.and_then(|born| at_age(born, n, &lower(strip(&unit))));
            match (to, day) {
                (Some(to), Some(day)) => {
                    if (end == "low" && day < to) || (end == "high" && day >= to) {
                        return Fits::No;
                    }
                }
                _ => sure = false,
            }
        }
    }
    if sure { Fits::Yes } else { Fits::Unsure }
}

/// A reference range's own limits
fn limits(rr: &Object) -> (Value, Value) {
    let limit = |key| quantity_value(field(rr, key));
    (limit("low"), limit("high"))
}

fn limits_text(lo: &Value, hi: &Value) -> String {
    match (*lo != Value::Null, *hi != Value::Null) {
        (true, true) => format!("{} - {}", super::value::fmt(lo), super::value::fmt(hi)),
        (true, false) => format!(">= {}", super::value::fmt(lo)),
        (false, true) => format!("<= {}", super::value::fmt(hi)),
        (false, false) => String::new(),
    }
}

/// What a reference range's limits are, its text's where it gives none itself
fn reach(rr: &Object) -> (Option<f64>, Option<f64>) {
    let (lo, hi) = limits(rr);
    if lo != Value::Null || hi != Value::Null {
        return (num(&lo).map(|n| n.value), num(&hi).map(|n| n.value));
    }
    let (lo, hi, _) = range_text(&str_or_empty(field(rr, "text")), COMMAS);
    (lo.map(|n| n.value), hi.map(|n| n.value))
}

/// Whether a reference range says one: its limits, or a text that reads as them or seems to
fn says_one(rr: &Object) -> bool {
    let said = str_or_empty(field(rr, "text"));
    reach(rr) != (None, None)
        || said.contains(['<', '>', '\u{2264}', '\u{2265}'])
        || said
            .split(|c: char| !c.is_ascii_digit())
            .filter(|run| !run.is_empty())
            .count()
            > 1
}

fn has_limits(rr: &Object) -> bool {
    limits(rr) != (Value::Null, Value::Null)
}

/// Of an Observation's ranges (or a component's) the one that is this patient's: its only one, or of several the one
/// that applies where it alone does or could. Else one of only a text that says each, and for whom.
fn one_range<'a>(
    o: &'a Object,
    patient: Option<&Object>,
    t: &str,
    seen: &mut Vec<String>,
) -> Cow<'a, Object> {
    let ranges: Vec<&Object> = match field(o, "referenceRange") {
        Value::Array(items) => items
            .iter()
            .filter_map(|r| match r {
                Value::Object(r) => Some(r),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    if ranges.len() < 2 {
        return ranges
            .first()
            .map_or_else(|| Cow::Owned(Object::new()), |r| Cow::Borrowed(*r));
    }
    let normal = |r: &Object| typed(r).iter().any(|w| NORMAL.contains(&w.as_str()));
    // each that says a range and may be this patient's, with whether it surely is
    let mut fits: Vec<(&Object, bool)> = Vec::new();
    // read once, however many ranges there are to hold it against
    let mine = patient.map_or_else(String::new, |p| lower(&str_or_empty(field(p, "gender"))));
    for &r in &ranges {
        if says_one(r) {
            match applies(r, patient, &mine, t, seen) {
                Fits::Yes => fits.push((r, true)),
                Fits::Unsure => fits.push((r, false)),
                Fits::No => {}
            }
        }
    }
    // a bare text beside limits is a note on them
    if fits.iter().any(|(r, _)| has_limits(r)) {
        fits.retain(|(r, _)| {
            has_limits(r)
                || !typed(r).is_empty()
                || at(r, "appliesTo").is_some()
                || at(r, "age").is_some()
        });
    }
    if fits.iter().any(|&(r, sure)| sure && normal(r)) {
        fits.retain(|(r, _)| typed(r).is_empty() || normal(r));
    }
    if let Some(&(head, _)) = fits.first() {
        let one = reach(head);
        if one != (None, None) && fits.iter().all(|&(r, sure)| sure && reach(r) == one) {
            let with_text = fits.iter().find(|(r, _)| at(r, "text").is_some());
            return Cow::Borrowed(with_text.map_or(head, |(r, _)| r));
        }
    }
    let mut out = Vec::new();
    for r in ranges {
        let whom = match at(r, "appliesTo") {
            Some(Value::Array(items)) => items.as_slice(),
            Some(one) => std::slice::from_ref(one),
            None => &[],
        };
        let age = age_range(field(r, "age"));
        let age = (!age.is_empty()).then(|| format!("age {age}"));
        let who: Vec<String> = [said(at(r, "type").unwrap_or_else(|| field(r, "meaning")))]
            .into_iter()
            .chain(whom.iter().map(said))
            .chain(age)
            .filter(|s| !s.is_empty())
            .collect();
        let said = match at(r, "text") {
            Some(text) => py_str(text),
            None => {
                let (lo, hi) = limits(r);
                limits_text(&lo, &hi)
            }
        };
        if !said.is_empty() {
            // for whom first: a text starting with a range would be read as that range
            let who = if who.is_empty() {
                "range".to_owned()
            } else {
                who.join(", ")
            };
            out.push(format!("{who}: {said}"));
        }
    }
    let mut all = Object::new();
    all.insert("text", Value::Str(out.join("; ")));
    Cow::Owned(all)
}

/// A result's reference range
pub(super) struct Range {
    pub lo: Value,
    pub hi: Value,
    /// As printed
    pub shown: Value,
    pub edge: Edge,
}

impl Range {
    pub(super) fn bounds(&self) -> Bounds {
        Bounds {
            lo: num(&self.lo),
            hi: num(&self.hi),
            edge: self.edge,
        }
    }
}

/// The range of an Observation or a component for this patient at the time `t`; the dates read that aren't on the
/// calendar go to `seen`
pub(super) fn range(
    o: &Object,
    patient: Option<&Object>,
    t: &str,
    seen: &mut Vec<String>,
    b: &mut Budget,
) -> Result<Range, Stop> {
    if let Some(patient) = patient {
        b.cells(str_or_empty(field(patient, "gender")).len() / 16)?;
    }
    let rr = one_range(o, patient, t, seen);
    let (mut lo, mut hi) = limits(&rr);
    let shown = match at(&rr, "text") {
        Some(shown) => shown.clone(),
        None => text(&limits_text(&lo, &hi)),
    };
    let read = str_or_empty(&shown);
    if lo == Value::Null && hi == Value::Null && !read.is_empty() {
        let (low, high, _) = range_text(&read, COMMAS);
        let held = |n: Option<crate::labs::number::Number>| {
            n.map_or(Value::Null, |n| {
                if n.whole {
                    whole(n.value)
                } else {
                    Value::Float(n.value)
                }
            })
        };
        (lo, hi) = (held(low), held(high));
    }
    let edge = range_edge(&read, num(&lo), num(&hi), COMMAS);
    Ok(Range {
        lo,
        hi,
        shown,
        edge,
    })
}
