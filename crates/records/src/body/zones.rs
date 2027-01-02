//! Heart rate zones on workouts, as `server/hrzones.py` works them out: the common five zones, from the maximum heart
//! rate the person entered, or else 220 minus the age on the workout's day.

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::first;
use pycompat::zone::Zone;

use crate::calc::person;
use crate::snapshot::records::Map;

/// Each zone's lower limit, percent of the maximum
const PCTS: [i128; 5] = [50, 60, 70, 80, 90];
/// The common formula: maximum = 220 - age
const ESTIMATE: i64 = 220;

/// A number as Python adds it up: whole while every part is
#[derive(Clone, Copy)]
enum Sum {
    Whole(i64),
    Real(f64),
}

impl Sum {
    fn add(self, v: &Value) -> Option<Sum> {
        let part = match v {
            Value::Bool(b) => Sum::Whole(i64::from(*b)),
            Value::Int(Int::Small(n)) => Sum::Whole(*n),
            Value::Int(n) => Sum::Real(n.to_f64()?),
            Value::Float(x) | Value::Decimal(x, _) => Sum::Real(*x),
            _ => return None,
        };
        Some(match (self, part) {
            (Sum::Whole(a), Sum::Whole(b)) => a
                .checked_add(b)
                .map_or_else(|| Sum::Real(a as f64 + b as f64), Sum::Whole),
            (Sum::Whole(a), Sum::Real(b)) => Sum::Real(a as f64 + b),
            (Sum::Real(a), Sum::Whole(b)) => Sum::Real(a + b as f64),
            (Sum::Real(a), Sum::Real(b)) => Sum::Real(a + b),
        })
    }

    fn value(self) -> Value {
        match self {
            Sum::Whole(n) => Value::Int(Int::Small(n)),
            Sum::Real(x) => Value::Float(x),
        }
    }
}

/// A number, `true` counting as 1
fn real(v: &Value) -> Option<f64> {
    match v {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// The lower limits of zones 1 to 5 for a maximum, each rounded half up to a whole bpm
fn bounds(zmax: f64) -> [i128; 5] {
    let zmax = zmax as i64;
    PCTS.map(|p| (i128::from(zmax) * p + 50).div_euclid(100))
}

/// Seconds below zone 1 and in zones 1 to 5
fn in_zones(hist: &[(f64, &Value)], zmax: f64) -> Vec<Value> {
    let lowest = bounds(zmax);
    let mut out = [Sum::Whole(0); 6];
    for &(bpm, seconds) in hist {
        let bpm = bpm as i128;
        let zone = lowest.iter().filter(|&&limit| bpm >= limit).count();
        if let Some(slot) = out.get_mut(zone)
            && let Some(sum) = slot.add(seconds)
        {
            *slot = sum;
        }
    }
    out.into_iter().map(Sum::value).collect()
}

/// A workout's local day: its start in the summary's zone, else as written
fn day_of(start: Option<&Value>, zone: Option<&Zone>) -> String {
    let start = start.map_or_else(|| "None".to_owned(), py_str);
    let written = || first(&start, 10).to_owned();
    let Some(t) = DateTime::parse(&start.replace('Z', "+00:00")) else {
        return written();
    };
    match zone {
        Some(zone) if t.offset.is_some() => {
            zone.local(&t).map_or_else(written, |t| t.date.isoformat())
        }
        _ => t.date.isoformat(),
    }
}

/// Work out each workout's zones for the page, in place: a workout's "hr" becomes its average and maximum and, with a
/// maximum to go by, "zmax", "basis", "age" and with readings "zones", the readings left out. "hrZones" says what the
/// zones come from. `birth` is the birth date or "", `measured` the maximum entered, if any.
pub fn annotate(summary: &mut Map, birth: &str, measured: Option<&Value>) {
    if summary.is_empty() {
        return;
    }
    let measured = measured
        .filter(|v| matches!(v, Value::Bool(_) | Value::Int(_) | Value::Float(_)) && truthy(v));
    let zone = match summary.get("tz") {
        Some(Value::Str(name)) if !name.is_empty() => Zone::named(name),
        _ => None,
    };
    let mut any = false;
    let mut exercise = match summary.get_mut("exercise") {
        Some(Value::Array(items)) => std::mem::take(items),
        _ => Vec::new(),
    };
    for workout in &mut exercise {
        let Value::Object(workout) = workout else {
            continue;
        };
        let Some(Value::Object(hr)) = workout.get("hr") else {
            continue;
        };
        any = true;
        let mut out = Object::new();
        for key in ["avg", "max"] {
            if let Some(v) = hr.get(key).filter(|v| real(v).is_some()) {
                out.insert(key, v.clone());
            }
        }
        let day = day_of(workout.get("start"), zone.as_ref());
        let age = (!birth.is_empty())
            .then(|| person::age_on(birth, &day))
            .flatten();
        let (zmax, basis) = match (measured, age) {
            (Some(measured), _) => (Some(measured.clone()), "measured"),
            (None, Some(age)) => (Some(Value::Int(Int::Small(ESTIMATE - age))), "age"),
            (None, None) => (None, ""),
        };
        if let Some(zmax) = zmax.filter(truthy) {
            let limit = real(&zmax).unwrap_or_default();
            out.insert("zmax", zmax);
            out.insert("basis", Value::Str(basis.to_owned()));
            out.insert(
                "age",
                age.map_or(Value::Null, |age| Value::Int(Int::Small(age))),
            );
            let readings = match hr.get("hist") {
                Some(Value::Array(readings)) => readings.as_slice(),
                _ => &[],
            };
            let hist: Vec<(f64, &Value)> = readings
                .iter()
                .filter_map(|pair| match pair {
                    Value::Array(pair) => match pair.as_slice() {
                        [bpm, seconds] => {
                            real(seconds)?;
                            Some((real(bpm).filter(|b| b.is_finite())?, seconds))
                        }
                        _ => None,
                    },
                    _ => None,
                })
                .collect();
            if !hist.is_empty() {
                out.insert("zones", Value::Array(in_zones(&hist, limit)));
            }
        }
        workout.insert("hr", Value::Object(out));
    }
    if let Some(Value::Array(items)) = summary.get_mut("exercise") {
        *items = exercise;
    }
    let mut said = Object::new();
    let basis = match measured {
        Some(_) => Value::Str("measured".to_owned()),
        None if !birth.is_empty() => Value::Str("age".to_owned()),
        None => Value::Null,
    };
    said.insert("basis", basis);
    said.insert("maxHr", measured.cloned().unwrap_or(Value::Null));
    said.insert("workouts", Value::Bool(any));
    summary.insert("hrZones", Value::Object(said));
}
