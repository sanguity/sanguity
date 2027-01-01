//! A person's own targets for home readings, as `server/targets.py` reads them. Sanguity never suggests one; with none
//! entered nothing changes anywhere.

use std::sync::OnceLock;

use pycompat::json::{Object, Value};
use pycompat::number::{format_g, round_to};

use super::person::LB_KG;
use super::units::{lab_factor, number, truthy};
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::Map;

/// A measure: its id, name, the unit it is kept in and the places shown
pub struct Measure {
    pub id: &'static str,
    pub name: &'static str,
    pub unit: &'static str,
    pub places: i32,
}

pub const MEASURES: &[Measure] = &[
    Measure {
        id: "bp",
        name: "Blood pressure",
        unit: "mmHg",
        places: 0,
    },
    Measure {
        id: "glucose",
        name: "Blood glucose, meter readings",
        unit: "mg/dL",
        places: 0,
    },
    Measure {
        id: "cgm",
        name: "CGM time in range",
        unit: "mg/dL",
        places: 0,
    },
    Measure {
        id: "temp",
        name: "Body temperature",
        unit: "°C",
        places: 1,
    },
    Measure {
        id: "spo2",
        name: "Blood oxygen",
        unit: "%",
        places: 0,
    },
    Measure {
        id: "weight",
        name: "Weight",
        unit: "kg",
        places: 1,
    },
    Measure {
        id: "steps",
        name: "Steps a day",
        unit: "steps",
        places: 0,
    },
];

/// One pair of bounds: "sys" or "dia" for blood pressure, else ""
pub struct Band {
    pub part: &'static str,
    pub low: Value,
    pub high: Value,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Side {
    Within,
    High,
    Low,
}

/// A day's CGM readings below, in and above a range
#[derive(Clone, Copy, PartialEq)]
pub struct Counts {
    pub below: f64,
    pub inside: f64,
    pub above: f64,
    pub total: f64,
}

/// `{measure: target}` from the person's settings
pub fn of(settings: &Settings) -> Map {
    match settings.get("person.targets") {
        Some(Value::Object(targets)) => targets.clone(),
        _ => Map::new(),
    }
}

/// mg/dL of glucose in a mmol/L, the exact conversion
pub fn mgdl_per_mmol() -> f64 {
    // a fixed test and fixed units, which the tables hold to 18.0156
    static FACTOR: OnceLock<f64> = OnceLock::new();
    *FACTOR.get_or_init(|| {
        lab_factor("Glucose, Blood", "mmol/L", "mg/dL").map_or(f64::NAN, |f| f.to_f64())
    })
}

/// A value typed in `unit`, in the measure's own unit (glucose mg/dL, temperature °C, weight kg)
pub fn to_canonical(measure: &str, v: Option<f64>, unit: &str) -> Option<f64> {
    v.map(|v| match (measure, unit) {
        ("glucose" | "cgm", "mmol/L") => v * mgdl_per_mmol(),
        ("temp", "F") => (v - 32.0) * 5.0 / 9.0,
        ("weight", "lb") => v * LB_KG,
        _ => v,
    })
}

/// A value in the measure's own unit, in `unit`
pub fn from_canonical(measure: &str, v: Option<f64>, unit: &str) -> Option<f64> {
    v.map(|v| match (measure, unit) {
        ("glucose" | "cgm", "mmol/L") => v / mgdl_per_mmol(),
        ("temp", "F") => v * 9.0 / 5.0 + 32.0,
        ("weight", "lb") => v / LB_KG,
        _ => v,
    })
}

/// Blood pressure's systolic and diastolic bounds, else the measure's one pair
pub fn bands(measure: &str, target: &Map) -> Vec<Band> {
    let bound = |key: &str| target.get(key).cloned().unwrap_or(Value::Null);
    if measure == "bp" {
        let part = |part, low, high| Band {
            part,
            low: bound(low),
            high: bound(high),
        };
        return vec![
            part("sys", "sysLow", "sysHigh"),
            part("dia", "diaLow", "diaHigh"),
        ];
    }
    vec![Band {
        part: "",
        low: bound("low"),
        high: bound("high"),
    }]
}

/// Which side of the target a value is on, both compared as they are shown, at `places`
pub fn side(v: Option<f64>, low: Option<f64>, high: Option<f64>, places: i32) -> Side {
    let Some(v) = v else {
        return Side::Within;
    };
    let shown = |x: f64| round_to(x + 0.0, places);
    if high.is_some_and(|high| shown(v) > shown(high)) {
        Side::High
    } else if low.is_some_and(|low| shown(v) < shown(low)) {
        Side::Low
    } else {
        Side::Within
    }
}

/// "80–130 mg/dL", "up to 130 mg/dL", "at least 92%"; "" with neither bound
pub fn range_text(
    low: Option<f64>,
    high: Option<f64>,
    fmt: impl Fn(f64) -> String,
    unit: &str,
) -> String {
    let space = if unit == "%" { "" } else { " " };
    match (low, high) {
        (Some(low), Some(high)) => format!("{}–{}{space}{unit}", fmt(low), fmt(high)),
        (None, Some(high)) => format!("up to {}{space}{unit}", fmt(high)),
        (Some(low), None) => format!("at least {}{space}{unit}", fmt(low)),
        (None, None) => String::new(),
    }
}

/// "up to 130/80 mmHg", or each part said apart when they differ in kind
pub fn bp_text(target: &Map) -> String {
    let bound = |key: &str| target.get(key).and_then(number);
    let f = |v| format_g(v, 6);
    let (sys_low, sys_high) = (bound("sysLow"), bound("sysHigh"));
    let (dia_low, dia_high) = (bound("diaLow"), bound("diaHigh"));
    match (sys_low, sys_high, dia_low, dia_high) {
        (None, Some(sys), None, Some(dia)) => return format!("up to {}/{} mmHg", f(sys), f(dia)),
        (Some(sys), None, Some(dia), None) => {
            return format!("at least {}/{} mmHg", f(sys), f(dia));
        }
        _ => {}
    }
    let parts = [
        ("systolic", sys_low, sys_high),
        ("diastolic", dia_low, dia_high),
    ];
    let parts: Vec<String> = parts
        .into_iter()
        .filter(|(_, low, high)| low.is_some() || high.is_some())
        .map(|(name, low, high)| {
            let said = format!("{name} {}", range_text(low, high, f, ""));
            said.trim_end_matches(' ').to_owned()
        })
        .collect();
    parts.join(", ") + " mmHg"
}

/// The CGM target's bounds in whole mg/dL, as the standard ranges are compared
pub fn cgm_bounds(target: &Map) -> (Option<f64>, Option<f64>) {
    let whole = |key: &str| {
        let v = target.get(key).and_then(number);
        v.map(|v| libm::floor(v + 0.5))
    };
    (whole("low"), whole("high"))
}

/// The counts of a day's CGM readings, counted by whole mg/dL in `dist`: [lowest, how many at it, at the next, ...]
pub fn own_counts(dist: &Value, low: Option<f64>, high: Option<f64>) -> Option<Counts> {
    let Value::Array(items) = dist else {
        return None;
    };
    let (first, rest) = items.split_first()?;
    let lowest = libm::trunc(number(first).filter(|x| x.is_finite())?);
    let mut counts = Counts {
        below: 0.0,
        inside: 0.0,
        above: 0.0,
        total: 0.0,
    };
    let mut v = lowest;
    for n in rest {
        if let Some(n) = number(n).filter(|n| n.is_nan() || *n > 0.0) {
            if low.is_some_and(|low| v < low) {
                counts.below += n;
            } else if high.is_some_and(|high| v > high) {
                counts.above += n;
            } else {
                counts.inside += n;
            }
        }
        v += 1.0;
    }
    counts.total = counts.below + counts.inside + counts.above;
    (counts.total != 0.0).then_some(counts)
}

/// The share below, in and above a range, in %, of a day's CGM readings
pub fn own_shares(dist: &Value, low: Option<f64>, high: Option<f64>) -> Option<(f64, f64, f64)> {
    let counts = own_counts(dist, low, high)?;
    let percent = |k: f64| round_to(100.0 * k / counts.total, 1);
    let (below, above) = (percent(counts.below), percent(counts.above));
    Some((below, round_to(100.0 - below - above, 1), above))
}

const OWN: [(&str, &str); 3] = [
    ("glucose_own_lt", "CGM readings below your own range"),
    ("glucose_own_in", "CGM readings in your own range"),
    ("glucose_own_gt", "CGM readings above your own range"),
];

/// Give each CGM day of a watch summary its share below, in and above the person's own range, as metrics; the day's
/// counts by mg/dL ("glucose_dist") are taken out, as they are never served
pub fn annotate(summary: &mut Map, targets: &Map) {
    if summary.is_empty() {
        return;
    }
    let held = match summary.get_mut("metrics") {
        Some(Value::Array(metrics)) => std::mem::take(metrics),
        _ => Vec::new(),
    };
    let is_dist = |m: &Value| matches!(m, Value::Object(m) if matches!(m.get("key"), Some(Value::Str(k)) if k == "glucose_dist"));
    let (dists, mut metrics): (Vec<_>, Vec<_>) = held.into_iter().partition(is_dist);
    let dist = dists.into_iter().next();
    let target = match targets.get("cgm") {
        Some(Value::Object(target)) if truthy(targets.get("cgm")) => Some(target),
        _ => None,
    };
    if let (Some(Value::Object(dist)), Some(target)) = (dist, target) {
        let (low, high) = cgm_bounds(target);
        let mut rows: [Vec<Value>; 3] = Default::default();
        let points = match dist.get("pts") {
            Some(Value::Array(points)) => points.as_slice(),
            _ => &[],
        };
        for point in points {
            let Value::Array(point) = point else {
                continue;
            };
            let [day, counted] = point.as_slice() else {
                continue;
            };
            let Some((below, inside, above)) = own_shares(counted, low, high) else {
                continue;
            };
            for (row, share) in rows.iter_mut().zip([below, inside, above]) {
                row.push(Value::Array(vec![day.clone(), Value::Float(share)]));
            }
        }
        for ((key, name), points) in OWN.into_iter().zip(rows) {
            if points.is_empty() {
                continue;
            }
            let text = |t: &str| Value::Str(t.to_owned());
            let metric: Object = [
                ("key", text(key)),
                ("name", text(name)),
                ("unit", text("%")),
                ("group", text("Glucose")),
                ("pts", Value::Array(points)),
            ]
            .into_iter()
            .collect();
            metrics.push(Value::Object(metric));
        }
    }
    summary.insert("metrics", Value::Array(metrics));
}
