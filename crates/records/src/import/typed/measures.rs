//! What was measured, typed: a clinic's vital signs, weight and steps, readings taken at home, heights and workouts

use std::sync::LazyLock;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Object, Value};
use pycompat::number::{parse_float, round_to};
use pycompat::re::{Flags, Regex};
use pycompat::text::{first, is_word, lower, split, upper};

use super::fields::{
    Made, Reader, caption, day_mark, join, key, said_number, short, thousands, time_mark,
};
use super::{Parts, Point, SOURCE, text};
use crate::calc::person::{self, IN_CM};
use crate::labs::number::{Number, value_of};
use crate::watch::glucose::MGDL_PER_MMOL;

/// What is measured and can be out of range
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Measure {
    Sys,
    Dia,
    Hr,
    Pulse,
    Temp,
    Height,
    Spo2,
    Resp,
    Weight,
    Steps,
    Minutes,
}

impl Measure {
    /// The field it is typed in
    pub(super) fn field(self) -> &'static str {
        match self {
            Measure::Sys => "sys",
            Measure::Dia => "dia",
            Measure::Hr => "hr",
            Measure::Pulse => "pulse",
            Measure::Temp => "temp",
            Measure::Height => "height",
            Measure::Spo2 => "spo2",
            Measure::Resp => "resp",
            Measure::Weight => "weight",
            Measure::Steps => "steps",
            Measure::Minutes => "minutes",
        }
    }

    /// The series a clinic's vital sign goes in: its name, unit and LOINC code
    fn series(self) -> Option<(&'static str, &'static str, &'static str)> {
        match self {
            Measure::Sys => Some(("Blood pressure, systolic", "mmHg", "8480-6")),
            Measure::Dia => Some(("Blood pressure, diastolic", "mmHg", "8462-4")),
            Measure::Hr => Some(("Heart rate (clinic)", "bpm", "8867-4")),
            Measure::Temp => Some(("Temperature", "°F", "8310-5")),
            Measure::Height => Some(("Height", "in", "8302-2")),
            Measure::Spo2 => Some(("SpO2 (clinic)", "%", "59408-5")),
            Measure::Resp => Some(("Respiratory rate (clinic)", "/min", "9279-1")),
            Measure::Pulse | Measure::Weight | Measure::Steps | Measure::Minutes => None,
        }
    }

    /// What it can be, in its series' unit: a typo like 1200 for a heart rate is refused, not charted
    pub(super) fn plausible_range(self) -> (f64, f64) {
        match self {
            Measure::Sys => (50.0, 260.0),
            Measure::Dia => (20.0, 200.0),
            Measure::Hr | Measure::Pulse => (20.0, 250.0),
            Measure::Temp => (86.0, 113.0),
            Measure::Height => (10.0, 100.0),
            Measure::Spo2 => (50.0, 100.0),
            Measure::Resp => (4.0, 80.0),
            Measure::Weight => (2.0, 900.0),
            Measure::Steps => (0.0, 200_000.0),
            Measure::Minutes => (1.0, 1440.0),
        }
    }
}

/// A number that Python holds as a float
fn float(value: f64) -> Number {
    Number {
        value,
        whole: false,
    }
}

fn number(x: Option<Number>) -> Value {
    x.map_or(Value::Null, value_of)
}

/// The unit a field names, or the one meant without one
fn unit_of<'a>(said: &'a str, otherwise: &'a str) -> &'a str {
    if said.is_empty() { otherwise } else { said }
}

/// The weight typed, in pounds, where it can be one
fn pounds(r: &mut Reader<'_, '_>) -> Option<Number> {
    let unit = unit_of(r.v.get("weight_unit"), "lb").to_owned();
    let weight = r.number("weight", None, Some(&unit)).map(|w| {
        if lower(&unit) == "kg" {
            float(round_to(w.value * 2.20462, 1))
        } else {
            w
        }
    });
    r.plausible(Measure::Weight, weight, "weight")
}

fn case_blind(pattern: &str) -> Option<Regex> {
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    Regex::new(pattern, flags).ok()
}

static BLOOD_PRESSURE: LazyLock<Option<Regex>> = LazyLock::new(|| {
    case_blind(r"(\d{2,3}(?:\.\d)?)\s*(?:/|over)\s*(\d{2,3}(?:\.\d)?)\s*(?:mm\s*hg)?")
});

/// A height written in feet and inches
static FEET: LazyLock<Option<Regex>> = LazyLock::new(|| {
    case_blind(
        r#"(\d+(?:\.\d+)?)\s*(?:ft|feet|foot|')\s*(?:(\d+(?:\.\d+)?)\s*(?:in|inches|inch|\"|'')?)?"#,
    )
});

/// The two numbers a pattern reads of the whole text; the second is 0 where it says none
fn pair(pattern: &Option<Regex>, said: &str) -> Option<(f64, f64)> {
    let found = pattern.as_ref()?.fullmatch(said).ok()??;
    let second = found.group(2).map_or(Some(0.0), parse_float)?;
    Some((parse_float(found.group(1)?)?, second))
}

/// The two pressures of "120/80", each where it can be one and the systolic first
fn blood_pressure(r: &mut Reader<'_, '_>, got: &mut Vec<(Measure, Option<Number>)>) {
    let said = r.v.get("bp").to_owned();
    if said.is_empty() {
        return;
    }
    let Some((sys, dia)) = pair(&BLOOD_PRESSURE, &said) else {
        r.bad(
            "bp",
            format!("has a blood pressure that couldn't be read ({said}): write it like 120/80"),
        );
        return;
    };
    got.push((Measure::Sys, Some(float(sys))));
    got.push((Measure::Dia, Some(float(dia))));
    for (measure, what, x) in [
        (Measure::Sys, "systolic pressure", sys),
        (Measure::Dia, "diastolic pressure", dia),
    ] {
        let (low, high) = measure.plausible_range();
        if !(low..=high).contains(&x) {
            let x = short(x);
            r.bad(
                "bp",
                format!("has a {what} that doesn't look right ({x}; expected {low} to {high})"),
            );
        }
    }
    if !r.has("bp") && dia >= sys {
        r.bad(
            "bp",
            format!("has the lower number first ({said}): write the systolic first, like 120/80"),
        );
    }
}

pub(super) fn vitals(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true);
    let mut got: Vec<(Measure, Option<Number>)> = Vec::new();
    blood_pressure(r, &mut got);
    for (measure, unit) in [
        (Measure::Hr, "bpm"),
        (Measure::Spo2, "%"),
        (Measure::Resp, "/min"),
    ] {
        let f = measure.field();
        if let Some(x) = r.number(f, None, Some(unit)) {
            got.push((measure, r.plausible(measure, Some(x), caption(f))));
        }
    }
    let scale = unit_of(r.v.get("temp_unit"), "F").to_owned();
    if let Some(mut temp) = r.number("temp", None, Some(&format!("°{scale}"))) {
        if upper(&scale).trim_start_matches('°') == "C" {
            temp = float(round_to(temp.value * 9.0 / 5.0 + 32.0, 1));
        }
        let temp = r.plausible(Measure::Temp, Some(temp), "temperature");
        got.push((Measure::Temp, temp));
    }
    let unit = unit_of(r.v.get("height_unit"), "in").to_owned();
    if let Some(mut height) = r.number("height", None, Some(&unit)) {
        if lower(&unit) == "cm" {
            height = float(round_to(height.value / IN_CM, 1));
        }
        let height = r.plausible(Measure::Height, Some(height), "height");
        got.push((Measure::Height, height));
    }
    let weight = pounds(r);
    if !r.failed() && got.is_empty() && weight.is_none() {
        r.bad("bp", "needs at least one measurement");
    }
    let t = t.filter(|_| !r.failed())?;
    let mut parts = Parts::default();
    for &(measure, x) in &got {
        let (Some(x), Some((name, unit, loinc))) = (x, measure.series()) else {
            continue;
        };
        parts.points.push(Point {
            name,
            unit,
            loinc,
            point: Value::Array(vec![
                text(&t),
                value_of(x),
                Value::Null,
                Value::Null,
                text(""),
                text(format!("{} {unit}", short(x.value))),
                text(SOURCE),
            ]),
        });
    }
    let value = |measure: Measure| {
        let found = got.iter().find(|(held, _)| *held == measure);
        found.and_then(|(_, x)| *x).map(|x| short(x.value))
    };
    let pressure = value(Measure::Sys)
        .map(|sys| format!("BP {sys}/{}", value(Measure::Dia).unwrap_or_default()));
    let shown = [
        time_mark(&t),
        pressure.unwrap_or_default(),
        value(Measure::Hr).map_or_else(String::new, |x| format!("HR {x}")),
        value(Measure::Temp).map_or_else(String::new, |x| format!("{x} °F")),
        value(Measure::Height).map_or_else(String::new, |x| format!("height {x} in")),
        value(Measure::Spo2).map_or_else(String::new, |x| format!("SpO2 {x}%")),
        value(Measure::Resp).map_or_else(String::new, |x| format!("breathing {x}/min")),
        weight.map_or_else(String::new, |w| format!("weight {} lb", short(w.value))),
    ];
    if let Some(weight) = weight {
        parts.weights.push(Value::Array(vec![
            text(&t),
            value_of(weight),
            text(r.v.get("where")),
        ]));
    }
    let ident = Value::Array(vec![text("vitals"), text(&t)]);
    Some((parts, join(&shown), ident))
}

pub(super) fn home(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", None, true);
    let weight = pounds(r);
    let steps = r.number("steps", None, None);
    let steps = r.plausible(Measure::Steps, steps, "step count");
    if steps.is_some_and(|s| s.value.fract() != 0.0) {
        let said = r.v.get("steps").to_owned();
        r.bad(
            "steps",
            format!("has a step count that isn't a whole number ({said})"),
        );
    }
    if !r.failed() && weight.is_none() && steps.is_none() {
        r.bad("weight", "needs a weight or a step count");
    }
    let t = t.filter(|_| !r.failed())?;
    let day = first(&t, 10);
    let mut parts = Parts::default();
    let mut shown = [day_mark(day), String::new(), String::new()];
    if let Some(weight) = weight {
        parts
            .daily
            .push(("weight", day.to_owned(), value_of(weight)));
        shown[1] = format!("weight {} lb", short(weight.value));
    }
    if let Some(steps) = steps {
        let whole = value_of(Number {
            whole: true,
            ..steps
        });
        parts.daily.push(("steps", day.to_owned(), whole));
        // an int in 0.4.2, which has no "-0"
        shown[2] = format!("{} steps", thousands(steps.value + 0.0, 0));
    }
    let ident = Value::Array(vec![
        text("home"),
        text(day),
        Value::Bool(weight.is_some()),
        Value::Bool(steps.is_some()),
    ]);
    Some((parts, join(&shown), ident))
}

/// The reading's local time (a date alone is noon), not after today: a typo, not a reading
fn home_when(r: &mut Reader<'_, '_>) -> Option<String> {
    let t = r.when("date", Some("time"), true)?;
    // a day's slack for a time zone ahead
    let next = Date::from_ordinal(r.today.ordinal() + 1)?;
    if first(&t, 10) > next.isoformat().as_str() {
        let date = r.v.get("date").to_owned();
        r.bad("date", format!("has a date after today ({date})"));
        return None;
    }
    Some(t)
}

/// What a reading becomes: its row in its list of the watch summary, at the local time it was typed for
fn reading(
    r: &Reader<'_, '_>,
    list: &'static str,
    t: &str,
    row: Vec<Value>,
    shown: &[String],
) -> Made {
    let mut all = vec![time_mark(t)];
    all.extend_from_slice(shown);
    let parts = Parts {
        readings: vec![(list, [vec![text(t)], row].concat())],
        ..Parts::default()
    };
    let ident = Value::Array(vec![text(r.of.name()), text(first(t, 16))]);
    Some((parts, join(&all), ident))
}

pub(super) fn home_bp(r: &mut Reader<'_, '_>) -> Made {
    let t = home_when(r);
    r.need(&["sys", "dia"]);
    let sys = r.number("sys", None, Some("mmHg"));
    let sys = r.plausible(Measure::Sys, sys, "systolic pressure");
    let dia = r.number("dia", None, Some("mmHg"));
    let dia = r.plausible(Measure::Dia, dia, "diastolic pressure");
    let pulse = r.number("pulse", Some("pulse"), Some("bpm"));
    let pulse = r.plausible(Measure::Pulse, pulse, "pulse");
    if let (Some(sys), Some(dia)) = (sys, dia)
        && dia.value >= sys.value
    {
        let (dia, sys) = (short(dia.value), short(sys.value));
        r.bad(
            "dia",
            format!(
                "is as high as the systolic or higher ({dia}, {sys}): the systolic is the higher number, as in 120/80"
            ),
        );
    }
    let t = t.filter(|_| !r.failed())?;
    let (sys, dia) = (sys?, dia?);
    let row = vec![
        value_of(sys),
        value_of(dia),
        number(pulse),
        Value::Null,
        text(SOURCE),
    ];
    let shown = [
        format!("{}/{} mmHg", short(sys.value), short(dia.value)),
        pulse.map_or_else(String::new, |p| format!("pulse {}", short(p.value))),
    ];
    reading(r, "bp_readings", &t, row, &shown)
}

/// `x` where it is inside what a home meter reads in the unit chosen; one that fits the other unit says so
fn in_range(
    r: &mut Reader<'_, '_>,
    f: &'static str,
    x: Option<Number>,
    what: &str,
    (unit, low, high): (&str, f64, f64),
    (other, from, to): (&str, f64, f64),
) -> Option<Number> {
    let x = x?;
    if (low..=high).contains(&x.value) {
        return Some(x);
    }
    let said = short(x.value);
    let why = if (from..=to).contains(&x.value) {
        format!(
            "has a {what} that looks like {other}, not {unit} ({said}): choose {other}, or check the number"
        )
    } else {
        let (low, high) = (short(low), short(high));
        format!("has a {what} that doesn't look right ({said} {unit}; expected {low} to {high})")
    };
    r.bad(f, why);
    None
}

/// A meal's note as it is kept, and as it is said
const MEALS: [(&str, &str); 3] = [
    ("before", "before a meal"),
    ("after", "after a meal"),
    ("other", "other"),
];

pub(super) fn home_glucose(r: &mut Reader<'_, '_>) -> Made {
    const MGDL: (&str, f64, f64) = ("mg/dL", 20.0, 600.0);
    const MMOL: (&str, f64, f64) = ("mmol/L", 1.1, 33.3);
    let t = home_when(r);
    r.need(&["glucose"]);
    let chosen = r.v.get("glucose_unit").to_owned();
    let unit = match lower(unit_of(&chosen, "mg/dL")).replace(' ', "").as_str() {
        "mg/dl" => Some((MGDL, MMOL)),
        "mmol/l" => Some((MMOL, MGDL)),
        _ => None,
    };
    if unit.is_none() {
        r.bad(
            "glucose_unit",
            format!("has a unit Sanguity doesn't know for glucose ({chosen}): mg/dL or mmol/L"),
        );
    }
    let said = lower(r.v.get("meal"));
    let meal = MEALS
        .into_iter()
        .find(|(kept, words)| said == *kept || said == *words);
    if !said.is_empty() && meal.is_none() {
        let typed = r.v.get("meal").to_owned();
        r.bad(
            "meal",
            format!("has a note Sanguity doesn't know ({typed}): before a meal, after a meal, other, or none"),
        );
    }
    let x = unit.and_then(|(unit, other)| {
        let x = r.number("glucose", Some("glucose reading"), Some(unit.0));
        in_range(r, "glucose", x, "glucose reading", unit, other)
    });
    let t = t.filter(|_| !r.failed())?;
    let (x, ((unit, ..), _)) = (x?, unit?);
    // kept in mg/dL, as the phone's are
    let mgdl = if unit == "mmol/L" {
        float(round_to(x.value * MGDL_PER_MMOL, 2))
    } else {
        x
    };
    let row = vec![
        value_of(mgdl),
        Value::Null,
        text(SOURCE),
        meal.map_or(Value::Null, |(kept, _)| text(kept)),
    ];
    let shown = [
        format!("glucose {} {unit}", short(x.value)),
        meal.map_or_else(String::new, |(_, words)| words.to_owned()),
    ];
    reading(r, "glucose_readings", &t, row, &shown)
}

pub(super) fn home_temp(r: &mut Reader<'_, '_>) -> Made {
    const F: (&str, f64, f64) = ("°F", 86.0, 113.0);
    const C: (&str, f64, f64) = ("°C", 30.0, 45.0);
    let t = home_when(r);
    r.need(&["temp"]);
    let chosen = r.v.get("temp_unit").to_owned();
    let unit = match upper(unit_of(&chosen, "F")).trim_start_matches('°') {
        "F" => Some((F, C)),
        "C" => Some((C, F)),
        _ => None,
    };
    if unit.is_none() {
        r.bad(
            "temp_unit",
            format!("has a unit Sanguity doesn't know for a temperature ({chosen}): °F or °C"),
        );
    }
    let x = unit.and_then(|(unit, other)| {
        let x = r.number("temp", None, Some(unit.0));
        in_range(r, "temp", x, "temperature", unit, other)
    });
    let t = t.filter(|_| !r.failed())?;
    let (x, ((unit, ..), _)) = (x?, unit?);
    // kept in °C, as the receiver keeps the phone's
    let celsius = if unit == "°F" {
        float(round_to((x.value - 32.0) * 5.0 / 9.0, 2))
    } else {
        x
    };
    let row = vec![value_of(celsius), Value::Null, text(SOURCE)];
    let shown = [format!("{} {unit}", short(x.value))];
    reading(r, "temp_readings", &t, row, &shown)
}

pub(super) fn home_spo2(r: &mut Reader<'_, '_>) -> Made {
    let t = home_when(r);
    r.need(&["spo2"]);
    let x = r.number("spo2", Some("oxygen saturation"), Some("%"));
    let (low, high) = Measure::Spo2.plausible_range();
    if let Some(x) = x
        && !(low..=high).contains(&x.value)
    {
        let x = short(x.value);
        r.bad(
            "spo2",
            format!("has an oxygen saturation (SpO2) that doesn't look right ({x}%; expected {low} to {high})"),
        );
    }
    let t = t.filter(|_| !r.failed())?;
    let x = x?;
    let row = vec![value_of(x), Value::Null, text(SOURCE)];
    let shown = [format!("SpO2 {}%", short(x.value))];
    reading(r, "spo2_readings", &t, row, &shown)
}

/// A height for About this person's history, its unit "cm" or "ftin" as it was typed. That it isn't before the birth
/// date is for who has the history.
pub(super) fn height(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", None, true);
    r.need(&["height"]);
    let chosen = r.v.get("height_unit").to_owned();
    let unit = lower(unit_of(&chosen, "cm"));
    let inches = unit == "in";
    let mut cm = None;
    if unit != "cm" && unit != "in" {
        r.bad(
            "height_unit",
            format!(
                "has a unit Sanguity doesn't know for a height ({chosen}): cm, or feet and inches"
            ),
        );
    } else if !r.v.get("height").is_empty() {
        let feet = pair(&FEET, r.v.get("height")).filter(|_| inches);
        let x = match feet {
            Some((feet, rest)) => Some(feet * 12.0 + rest),
            None => r.number("height", None, Some(&unit)).map(|n| n.value),
        };
        cm = x.map(|x| round_to(if inches { x * IN_CM } else { x }, 2));
    }
    if t.as_deref()
        .is_some_and(|t| first(t, 10) > r.today.isoformat().as_str())
    {
        let date = r.v.get("date").to_owned();
        r.bad("date", format!("has a date after today ({date})"));
    }
    let mut entry = None;
    if let Some(cm) = cm {
        let day = t.as_deref().map_or("2000-01-01", |t| first(t, 10));
        let typed = if inches { "ftin" } else { "cm" };
        match person::check_height(day, cm, typed, r.today) {
            Ok(checked) => entry = Some(checked),
            Err(why) => {
                let mut chars = why.chars();
                let start = chars
                    .next()
                    .map_or_else(String::new, |c| lower(&c.to_string()));
                let why = format!("{start}{}", chars.as_str().trim_end_matches('.'));
                let said = r.v.get("height").to_owned();
                let unit = if inches { "in" } else { "cm" };
                r.bad(
                    "height",
                    format!("has a height that doesn't look right ({said} {unit}): {why}"),
                );
            }
        }
    }
    let t = t.filter(|_| !r.failed())?;
    let entry = entry?;
    let day = first(&t, 10);
    let shown = join(&[
        day_mark(day),
        format!("height {}", person::text(entry.cm, entry.unit)),
        "into About this person's height history".to_owned(),
    ]);
    let parts = Parts {
        heights: vec![entry.value()],
        ..Parts::default()
    };
    Some((parts, shown, Value::Array(vec![text("height"), text(day)])))
}

/// `start` that many minutes on, without what is left of a second
fn later(start: &DateTime, minutes: f64) -> Option<DateTime> {
    // as Python's `timedelta` takes a float: the whole minutes exactly, the rest to the nearest microsecond
    let whole = minutes.trunc();
    let micros = whole * 60e6 + ((minutes - whole) * 60e6).round_ties_even();
    let seconds = (micros / 1e6).floor();
    let of_day = f64::from(
        u32::from(start.hour) * 3600 + u32::from(start.minute) * 60 + u32::from(start.second),
    );
    let total = of_day + seconds;
    let days = (total / 86400.0).floor();
    let left = total - days * 86400.0;
    let part = |x: f64| -> Option<i64> { format!("{x:.0}").parse().ok() };
    let date = Date::from_ordinal(start.date.ordinal() + part(days)?)?;
    let left = part(left)?;
    Some(DateTime {
        date,
        hour: u8::try_from(left / 3600).ok()?,
        minute: u8::try_from(left / 60 % 60).ok()?,
        second: u8::try_from(left % 60).ok()?,
        micro: 0,
        offset: None,
    })
}

pub(super) fn workout(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true);
    r.need(&["activity", "minutes"]);
    let minutes = r.number("minutes", Some("number of minutes"), Some("min"));
    let minutes = r.plausible(Measure::Minutes, minutes, "number of minutes");
    let t = t.filter(|_| !r.failed())?;
    let minutes = minutes?;
    let activity = r.v.get("activity");
    let start = DateTime::parse(first(&t, 19))?;
    let end = later(&start, minutes.value)?;
    let mut chars = activity.chars();
    let head = chars
        .next()
        .map_or_else(String::new, |c| upper(&c.to_string()));
    let name = format!("{head}{}", chars.as_str());
    let lowered = lower(activity);
    let words: Vec<String> = split(&lowered)
        .map(|w| w.chars().filter(|&c| is_word(c)).collect())
        .collect();
    let kind = match words.join("_") {
        kind if kind.is_empty() => "other".to_owned(),
        kind => kind,
    };
    let rounded = format!("{:.0}", minutes.value.round_ties_even());
    let rounded: i64 = rounded.parse().ok()?;
    let key = key(&["workout", &t, activity, &said_number(minutes)]);
    let workout = Object::from([
        ("key", text(&key)),
        ("start", text(start.isoformat())),
        ("end", text(end.isoformat())),
        ("name", text(&name)),
        ("kind", text(kind)),
        ("minutes", Value::Int(Int::Small(rounded))),
    ]);
    let summary = join(&[time_mark(&t), name, format!("{rounded} min")]);
    let parts = Parts {
        workouts: vec![Value::Object(workout)],
        ..Parts::default()
    };
    Some((parts, summary, text(key)))
}
