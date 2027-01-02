//! About this person, as `server/person.py` reads it: age, sex, height and what follows from them

use std::collections::BTreeMap;
use std::sync::OnceLock;

use pycompat::date::Date;
use pycompat::json::{Object, Value, py_str};
use pycompat::number::{format_fixed, format_g, round_to};
use pycompat::re::{Flags, Regex};
use pycompat::text::{first, lower, strip};

use super::units::{number, text_of, truthy};
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::{Map, Records};

/// Blood types as typed, and as the emergency card says them
pub const BLOOD_TYPES: &[(&str, &str)] = &[
    ("A+", "A positive"),
    ("A-", "A negative"),
    ("B+", "B positive"),
    ("B-", "B negative"),
    ("AB+", "AB positive"),
    ("AB-", "AB negative"),
    ("O+", "O positive"),
    ("O-", "O negative"),
];

/// The sex used for reference ranges, and how it is said
pub const SEXES: &[(&str, &str)] = &[("", "Not set"), ("female", "Female"), ("male", "Male")];

/// A pound in kilograms, by definition
pub const LB_KG: f64 = 0.453_592_37;
pub(crate) const IN_CM: f64 = 2.54;
const CM_MIN: f64 = 20.0;
const CM_MAX: f64 = 272.0;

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
    let text = |key| settings.text(key).to_owned();
    let list = |key| match settings.get(key) {
        Some(Value::Array(items)) => items.clone(),
        _ => Vec::new(),
    };
    Person {
        birth_date: text("person.birthDate"),
        sex: text("person.sex"),
        heights: list("person.heights"),
        due_date: text("person.dueDate"),
        blood_type: text("person.bloodType"),
        contacts: list("person.contacts"),
    }
}

/// The day a value starts with, where it is at least a day's text
pub fn day(text: &str) -> Option<Date> {
    text.chars().nth(9)?;
    Date::parse(first(text, 10))
}

/// The birth date and a day not before it
fn lived(birth: &str, on: &str) -> Option<(Date, Date)> {
    let (b, d) = (day(birth)?, day(on)?);
    ((d.year, d.month, d.day) >= (b.year, b.month, b.day)).then_some((b, d))
}

/// Whole years from the birth date to the day
pub fn age_on(birth: &str, day: &str) -> Option<i64> {
    let (b, d) = lived(birth, day)?;
    let before = (d.month, d.day) < (b.month, b.day);
    Some(i64::from(d.year) - i64::from(b.year) - i64::from(before))
}

fn days_in(year: u16, month: u8) -> u8 {
    match month {
        2 if year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400)) => {
            29
        }
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// Whole months from the birth date to the day. A month is complete on the same day of the month, or on the month's
/// last day for a birth late in a longer month.
pub fn months(birth: &str, day: &str) -> Option<i64> {
    let (b, d) = lived(birth, day)?;
    let months =
        (i64::from(d.year) - i64::from(b.year)) * 12 + i64::from(d.month) - i64::from(b.month);
    let short = d.day < b.day.min(days_in(d.year, d.month));
    Some(months - i64::from(short))
}

/// The height in effect on the day: the latest dated on or before it
pub fn height_on<'a>(heights: &'a [Value], day: &str) -> Option<&'a Value> {
    let on = first(day, 10);
    let dated = |height: &'a Value| match height {
        Value::Object(entry) => match entry.get("date") {
            Some(Value::Str(date)) => Some((date.as_str(), height)),
            _ => None,
        },
        _ => None,
    };
    let mut best: Option<(&str, &Value)> = None;
    for (date, height) in heights.iter().filter_map(dated) {
        if date <= on && best.is_none_or(|(held, _)| date > held) {
            best = Some((date, height));
        }
    }
    best.map(|(_, height)| height)
}

/// kg/m² from a weight in "kg" or "lb" and a height in cm
pub fn bmi(weight: f64, unit: &str, cm: f64) -> Option<f64> {
    if !(weight > 0.0 && cm > 0.0) {
        return None;
    }
    let kg = match unit {
        "lb" => weight * LB_KG,
        "kg" => weight,
        _ => return None,
    };
    let m = cm / 100.0;
    Some(kg / (m * m))
}

/// The WHO's adult category of a BMI, read at one decimal as it is shown
pub fn who_bmi(v: f64) -> Option<BmiRange> {
    // half up, as the page's Math.round
    let r = libm::floor(v * 10.0 + 0.5) / 10.0;
    let of = |range, name| Some(BmiRange { range, name });
    if r < 18.5 {
        of("under 18.5", "underweight")
    } else if r < 25.0 {
        of("18.5–24.9", "normal weight")
    } else if r < 30.0 {
        of("25–29.9", "pre-obesity")
    } else if r < f64::INFINITY {
        of("30 and over", "obesity")
    } else {
        None
    }
}

/// Feet, and inches to one decimal
pub fn ftin(cm: f64) -> (f64, f64) {
    let inches = round_to(cm / IN_CM, 1);
    // Python's `inches // 12`
    let over = libm::fmod(inches, 12.0);
    let mut feet = (inches - over) / 12.0;
    if over < 0.0 {
        feet -= 1.0;
    }
    let feet = libm::round(feet) + 0.0;
    (feet, round_to(inches - feet * 12.0, 1))
}

/// The heights a person can be, in cm
const CM: (f64, f64) = (20.0, 272.0);

/// One entry of the height history, checked
#[derive(Clone, Copy, PartialEq)]
pub struct Height {
    pub day: Date,
    /// To two places
    pub cm: f64,
    /// "cm", or "ftin" for one typed in feet and inches
    pub unit: &'static str,
}

impl Height {
    /// The entry as the history keeps it: a whole number of cm is an int
    pub fn value(&self) -> Value {
        let whole = crate::labs::number::Number {
            value: self.cm,
            whole: self.cm.fract() == 0.0,
        };
        entry([
            ("date", Value::Str(self.day.isoformat())),
            ("cm", crate::labs::number::value_of(whole)),
            ("unit", Value::Str(self.unit.to_owned())),
        ])
    }
}

/// One height cleaned, or why it isn't taken, in words (0.4.2's `check_height`)
pub fn check_height(date: &str, cm: f64, unit: &str, today: Date) -> Result<Height, &'static str> {
    let Some(day) = (date.len() == 10).then(|| Date::parse(date)).flatten() else {
        return Err("A height's date must be a day, like 2024-05-01.");
    };
    if day.year < 1900 || day.ordinal() > today.ordinal() {
        return Err("A height's date must be from 1900 to today.");
    }
    if cm.is_nan() {
        return Err("A height must be a number.");
    }
    if !(CM.0..=CM.1).contains(&cm) {
        return Err("A height must be from 20 to 272 cm (8 in to 8 ft 11 in).");
    }
    let unit = match unit {
        "" | "cm" => "cm",
        "ftin" => "ftin",
        _ => return Err("A height is typed in cm, or in feet and inches."),
    };
    Ok(Height {
        day,
        cm: round_to(cm, 2),
        unit,
    })
}

/// "172.5 cm" or "5 ft 8 in"
pub fn text(cm: f64, unit: &str) -> String {
    if unit == "ftin" {
        let (feet, inches) = ftin(cm);
        return format!("{} ft {} in", format_fixed(feet, 0), format_g(inches, 6));
    }
    format!("{} cm", format_g(round_to(cm, 1), 6))
}

/// A height's name among a clinic's vitals
fn a_height(name: &str, code: &str) -> bool {
    static NAME: OnceLock<Option<Regex>> = OnceLock::new();
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    let source = r"^(body )?height\b|^height$|^stature$";
    let pattern = NAME.get_or_init(|| Regex::new(source, flags).ok()).as_ref();
    // anchored at the start: a search can't be given up
    let named = pattern.is_some_and(|p| matches!(p.is_match(name), Ok(true)));
    // body height, lying length, measured, standing
    named || matches!(code, "8302-2" | "8306-3" | "3137-7" | "8308-9")
}

fn entry(pairs: impl IntoIterator<Item = (&'static str, Value)>) -> Value {
    let object: Object = pairs.into_iter().collect();
    Value::Object(object)
}

/// Heights in the records the page loads, which a clinic's vitals brought: newest first, one a day, those a height
/// can't be left out
pub fn recorded(data: &Records, most: usize) -> Vec<Value> {
    let imports = match data.rest.get("imports") {
        Some(Value::Object(imports)) => Some(imports),
        _ => None,
    };
    let mut out: BTreeMap<String, Value> = BTreeMap::new();
    for series in &data.labs {
        let name = if series.name.is_empty() {
            text_of(series.rest.get("name"))
        } else {
            series.name.to_string()
        };
        let code = text_of(series.rest.get("loinc"));
        if !a_height(strip(&name), strip(&code)) {
            continue;
        }
        let unit = series.unit.as_deref().unwrap_or_default();
        let factor = match lower(strip(unit)).replace(' ', "").as_str() {
            "cm" => 1.0,
            "in" | "[in_i]" | "inch" | "inches" => IN_CM,
            "m" => 100.0,
            _ => continue,
        };
        let import = series.rest.get("imp").map_or("None".to_owned(), py_str);
        let source = match imports.and_then(|all| all.get(&import)) {
            Some(Value::Object(import)) => {
                let named = text_of(import.get("name"));
                if named.is_empty() {
                    text_of(import.get("label"))
                } else {
                    named
                }
            }
            _ => String::new(),
        };
        let unit = if factor == IN_CM { "ftin" } else { "cm" };
        for point in &series.points {
            let Some((value, on)) = point.value.zip(day(&point.t)) else {
                continue;
            };
            let cm = round_to(value * factor, 2);
            if (CM_MIN..=CM_MAX).contains(&cm) {
                let on = on.isoformat();
                out.entry(on.clone()).or_insert_with(|| {
                    entry([
                        ("date", Value::Str(on)),
                        ("cm", Value::Float(cm)),
                        ("unit", Value::Str(unit.to_owned())),
                        ("source", Value::Str(first(&source, 80).to_owned())),
                    ])
                });
            }
        }
    }
    out.into_values().rev().take(most).collect()
}

const PHONE: &str = "Apple Health on the phone";

/// Heights an uploaded Apple Health export brought (a watch summary's "heights": [day, cm, source, unit typed]), newest
/// first, those a height can't be left out
pub fn from_phone(watch: &Map, most: usize) -> Vec<Value> {
    let Some(Value::Array(heights)) = watch.get("heights") else {
        return Vec::new();
    };
    let mut out: Vec<(String, Value)> = Vec::new();
    for height in heights {
        let Value::Array(h) = height else {
            continue;
        };
        let (Some(on), Some(held @ (Value::Int(_) | Value::Float(_) | Value::Decimal(..)))) =
            (h.first(), h.get(1))
        else {
            continue;
        };
        let on = match on {
            Value::Str(on) => day(on),
            _ => None,
        };
        let cm = number(held).filter(|cm| (CM_MIN..=CM_MAX).contains(cm));
        let Some((on, cm)) = on.zip(cm) else {
            continue;
        };
        let from = match h.get(2) {
            Some(from) if truthy(Some(from)) => format!("{PHONE} ({})", first(&py_str(from), 60)),
            _ => PHONE.to_owned(),
        };
        // a whole number stays whole
        let cm = match held {
            Value::Float(_) | Value::Decimal(..) => Value::Float(round_to(cm, 2)),
            whole => whole.clone(),
        };
        let typed = matches!(h.get(3), Some(Value::Str(u)) if u == "ftin");
        let unit = if typed { "ftin" } else { "cm" };
        let on = on.isoformat();
        let found = entry([
            ("date", Value::Str(on.clone())),
            ("cm", cm),
            ("unit", Value::Str(unit.to_owned())),
            ("source", Value::Str(from)),
            ("phone", Value::Bool(true)),
        ]);
        out.push((on, found));
    }
    out.sort_by(|a, b| b.0.cmp(&a.0));
    out.into_iter().take(most).map(|(_, h)| h).collect()
}

/// The sex used for reference ranges: "female", "male" or ""
pub fn sex_for_ranges(settings: &Settings) -> String {
    of(settings).sex
}
