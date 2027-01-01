//! The measures read reading by reading: home blood pressure, body temperature, blood glucose, heights and cycle
//! records

use std::collections::{BTreeMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{Object, Value};
use pycompat::number::{parse_float, round_to};
use pycompat::text::{lower, strip};

use super::days::{Meta, Points, day_said, instant, or_null, text, unix, unix_said, when, whole};
use crate::import::{Budget, Stop};
use crate::labs::row::block;
use crate::watch::cycle;
use crate::watch::glucose::{self, Reading};

const APP: &str = "Apple Health";
/// What one home reading takes, as it is kept and as it and its day's points are written
const PRESSURE_HOLD: usize = 2200;
const TEMPERATURE_HOLD: usize = 1200;
/// A glucose reading, with what the summary makes of it while it is made
const GLUCOSE_HOLD: usize = 900;
/// One day of one source's readings, beside the counts by value
const GLUCOSE_DAY_HOLD: usize = 2500;
const HEIGHT_HOLD: usize = 700;
/// A cycle record, beside its texts
const CYCLE_HOLD: usize = 2600;

const META: [Meta; 7] = [
    (
        "bp_sys",
        "Blood pressure, systolic, daily average",
        "mmHg",
        "Blood pressure",
    ),
    (
        "bp_dia",
        "Blood pressure, diastolic, daily average",
        "mmHg",
        "Blood pressure",
    ),
    (
        "bp_sys_max",
        "Blood pressure, systolic, daily highest",
        "mmHg",
        "Blood pressure",
    ),
    (
        "bp_dia_max",
        "Blood pressure, diastolic, daily highest",
        "mmHg",
        "Blood pressure",
    ),
    (
        "bp_n",
        "Blood pressure readings",
        "readings",
        "Blood pressure",
    ),
    (
        "body_temp",
        "Body temperature, daily average",
        "\u{b0}C",
        "Body temperature",
    ),
    (
        "body_temp_max",
        "Body temperature, daily highest",
        "\u{b0}C",
        "Body temperature",
    ),
];

/// A number that can be written
pub(super) fn number(said: Option<&str>) -> Option<f64> {
    said.and_then(parse_float).filter(|v| v.is_finite())
}

/// Whether a temperature's unit is Fahrenheit; None for a unit that is neither scale
pub(super) fn fahrenheit(unit: Option<&str>) -> Option<bool> {
    match lower(strip(unit.unwrap_or_default())).as_str() {
        "degc" | "\u{b0}c" | "c" | "cel" => Some(false),
        "degf" | "\u{b0}f" | "f" | "[degf]" => Some(true),
        _ => None,
    }
}

#[derive(Clone, Copy)]
struct Pressure {
    day: i64,
    systolic: f64,
    diastolic: f64,
    pulse: Option<f64>,
}

/// A systolic or a diastolic record outside a correlation: its day and value
type Part = Option<(i64, f64)>;

struct Height {
    at: i64,
    cm: f64,
    source: String,
    typed: &'static str,
}

/// Readings are kept by their time, in Unix seconds, and source
#[derive(Default)]
pub(super) struct Vitals {
    pressure: BTreeMap<(i64, String), Pressure>,
    parts: BTreeMap<(i64, String), [Part; 2]>,
    temperature: BTreeMap<(i64, String), (i64, f64)>,
    /// By source and time: the wall clock and mg/dL
    glucose: BTreeMap<(String, i64), (String, f64)>,
    /// By source and day: the lowest and highest whole mg/dL
    ranges: BTreeMap<(String, i64), (i64, i64)>,
    heights: BTreeMap<i64, Height>,
    /// By HealthKit type, rows as Health Auto Export sends them
    cycle: IndexMap<String, Vec<Value>>,
}

impl Vitals {
    /// A correlation's pair
    pub(super) fn pressure(
        &mut self,
        t: &DateTime,
        source: &str,
        systolic: f64,
        diastolic: f64,
        pulse: Option<f64>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let at = (unix(t), source.to_owned());
        if !self.pressure.contains_key(&at) {
            b.hold(PRESSURE_HOLD + 2 * block(source.len()))?;
        }
        let pair = Pressure {
            day: t.date.ordinal(),
            systolic,
            diastolic,
            pulse,
        };
        self.pressure.insert(at, pair);
        Ok(())
    }

    /// A systolic record (`which` 0) or a diastolic one (1) of its own
    pub(super) fn part(
        &mut self,
        t: &DateTime,
        source: &str,
        which: usize,
        value: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let at = (unix(t), source.to_owned());
        if !self.parts.contains_key(&at) {
            // the pair it may make later is counted here
            b.hold(PRESSURE_HOLD + 3 * block(source.len()))?;
        }
        if let Some(part) = self.parts.entry(at).or_default().get_mut(which) {
            *part = Some((t.date.ordinal(), value));
        }
        Ok(())
    }

    pub(super) fn temperature(
        &mut self,
        t: &DateTime,
        source: &str,
        celsius: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let at = (unix(t), source.to_owned());
        if !self.temperature.contains_key(&at) {
            b.hold(TEMPERATURE_HOLD + 2 * block(source.len()))?;
        }
        self.temperature.insert(at, (t.date.ordinal(), celsius));
        Ok(())
    }

    /// A glucose reading in mg/dL
    pub(super) fn glucose(
        &mut self,
        t: &DateTime,
        source: &str,
        mgdl: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let at = (source.to_owned(), unix(t));
        if !self.glucose.contains_key(&at) {
            b.hold(GLUCOSE_HOLD + 3 * block(source.len()))?;
        }
        // a day's summary lists a count for each whole value from its lowest to its highest
        let whole = (mgdl + 0.5).floor() as i64;
        let day = (source.to_owned(), t.date.ordinal());
        let (low, high) = match self.ranges.get(&day) {
            Some(&range) => range,
            None => {
                b.hold(GLUCOSE_DAY_HOLD + block(source.len()))?;
                (whole, whole)
            }
        };
        let (wider_low, wider_high) = (low.min(whole), high.max(whole));
        let more = usize::try_from((low - wider_low) + (wider_high - high)).unwrap_or_default();
        b.hold(more * size_of::<Value>())?;
        self.ranges.insert(day, (wider_low, wider_high));
        let wall = format!(
            "{}-{:02}-{:02}T{:02}:{:02}",
            t.date.year, t.date.month, t.date.day, t.hour, t.minute
        );
        self.glucose.insert(at, (wall, mgdl));
        Ok(())
    }

    /// A height, the latest of its day
    pub(super) fn height(
        &mut self,
        t: &DateTime,
        source: &str,
        unit: &str,
        value: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let (cm, typed) = match unit {
            "cm" => (1.0, "cm"),
            "m" => (100.0, "cm"),
            "mm" => (0.1, "cm"),
            "in" => (2.54, "ftin"),
            "ft" => (30.48, "ftin"),
            _ => return Ok(()),
        };
        let (day, at) = (t.date.ordinal(), instant(t));
        let before = self.heights.get(&day);
        if before.is_some_and(|before| at < before.at) {
            return Ok(());
        }
        let held = before.map_or(0, |before| before.source.len());
        if before.is_none() {
            b.hold(HEIGHT_HOLD)?;
        }
        if source.len() > held {
            b.hold(2 * block(source.len()))?;
        }
        let height = Height {
            at,
            cm: round_to(value * cm, 2),
            source: source.to_owned(),
            typed,
        };
        self.heights.insert(day, height);
        Ok(())
    }

    /// A cycle record of HealthKit's type `kind`
    pub(super) fn cycle(&mut self, kind: &str, row: Object, b: &mut Budget) -> Result<(), Stop> {
        b.hold(CYCLE_HOLD + 2 * block(kind.len()))?;
        self.cycle
            .entry(kind.to_owned())
            .or_default()
            .push(Value::Object(row));
        Ok(())
    }

    /// The metrics these make, and the summary's own lists of them
    pub(super) fn summary(mut self) -> (Vec<Value>, Vec<(&'static str, Value)>) {
        // a systolic and a diastolic record of one time and source, where no correlation holds them
        for (at, parts) in std::mem::take(&mut self.parts) {
            if let [Some((day, systolic)), Some((_, diastolic))] = parts {
                self.pressure.entry(at).or_insert(Pressure {
                    day,
                    systolic,
                    diastolic,
                    pulse: None,
                });
            }
        }
        let mut lists = Vec::new();
        let mut points = Points::default();
        pressures(self.pressure, &mut points, &mut lists);
        temperatures(self.temperature, &mut points, &mut lists);
        let mut metrics = points.metrics(&META);
        let readings: Vec<Reading> = self
            .glucose
            .into_iter()
            .map(|((src, t), (wall, v))| Reading {
                app: "hae".to_owned(),
                src,
                id: t.to_string(),
                t,
                wall,
                v,
                kind: None,
            })
            .collect();
        metrics.extend(glucose::summary(&readings));
        if !self.heights.is_empty() {
            let heights = self.heights.into_iter().map(|(day, h)| {
                Value::Array(vec![
                    day_said(day),
                    Value::Float(h.cm),
                    or_null(&h.source),
                    text(h.typed),
                ])
            });
            lists.push(("heights", Value::Array(heights.collect())));
        }
        // each kind's rows are let go of as its records are made
        let mut entries = Vec::new();
        for (kind, rows) in self.cycle {
            entries.extend(cycle::from_hae(&kind, &rows, when));
        }
        let records = cycle::records(&entries);
        drop(entries);
        if !records.is_empty() {
            lists.push(("cycle", Value::Array(records.into_list())));
        }
        (metrics, lists)
    }
}

/// 128.0 as 128, 36.654 as 36.65
fn compact(v: f64) -> Value {
    let v = round_to(v, 2);
    if v == v.trunc() {
        whole(v)
    } else {
        Value::Float(v)
    }
}

/// `sum` of floats as Python 3.12 adds them: what each addition loses is kept and added at the end
fn sum(of: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for x in of {
        let total = sum + x;
        lost += if sum.abs() >= x.abs() {
            (sum - total) + x
        } else {
            (x - total) + sum
        };
        sum = total;
    }
    if lost != 0.0 && lost.is_finite() {
        sum + lost
    } else {
        sum
    }
}

/// Of two equal values the first, as Python's `max`
fn max(of: impl Iterator<Item = f64>) -> f64 {
    of.reduce(|a, b| if b > a { b } else { a })
        .unwrap_or_default()
}

/// A reading within a minute of one with the same values is that reading sent again
fn new_reading(seen: &mut HashSet<(i64, u64, u64)>, t: i64, a: f64, b: f64) -> bool {
    // adding zero makes -0.0 the 0.0 it is equal to
    let bits = |v: f64| (round_to(v, 1) + 0.0).to_bits();
    seen.insert((t.div_euclid(60), bits(a), bits(b)))
}

fn pressures(
    pairs: BTreeMap<(i64, String), Pressure>,
    points: &mut Points,
    lists: &mut Vec<(&'static str, Value)>,
) {
    let mut seen = HashSet::new();
    let mut days: BTreeMap<i64, Vec<(f64, f64)>> = BTreeMap::new();
    let mut readings = Vec::new();
    for ((t, source), p) in pairs {
        if !new_reading(&mut seen, t, p.systolic, p.diastolic) {
            continue;
        }
        days.entry(p.day)
            .or_default()
            .push((p.systolic, p.diastolic));
        readings.push(Value::Array(vec![
            Value::Str(unix_said(t)),
            compact(p.systolic),
            compact(p.diastolic),
            p.pulse.map_or(Value::Null, compact),
            or_null(&source),
            text(APP),
        ]));
    }
    for (day, of) in days {
        let n = of.len() as f64;
        points.put("bp_sys", day, sum(of.iter().map(|p| p.0)) / n);
        points.put("bp_dia", day, sum(of.iter().map(|p| p.1)) / n);
        points.put("bp_sys_max", day, max(of.iter().map(|p| p.0)));
        points.put("bp_dia_max", day, max(of.iter().map(|p| p.1)));
        points.count("bp_n", day, of.len());
    }
    if !readings.is_empty() {
        lists.push(("bp_readings", Value::Array(readings)));
    }
}

fn temperatures(
    readings: BTreeMap<(i64, String), (i64, f64)>,
    points: &mut Points,
    lists: &mut Vec<(&'static str, Value)>,
) {
    let mut seen = HashSet::new();
    let mut days: BTreeMap<i64, Vec<f64>> = BTreeMap::new();
    let mut list = Vec::new();
    for ((t, source), (day, celsius)) in readings {
        if !new_reading(&mut seen, t, celsius, 0.0) {
            continue;
        }
        days.entry(day).or_default().push(celsius);
        list.push(Value::Array(vec![
            Value::Str(unix_said(t)),
            compact(celsius),
            or_null(&source),
            text(APP),
        ]));
    }
    for (day, of) in days {
        let n = of.len() as f64;
        points.put("body_temp", day, sum(of.iter().copied()) / n);
        points.put("body_temp_max", day, max(of.iter().copied()));
    }
    if !list.is_empty() {
        lists.push(("temp_readings", Value::Array(list)));
    }
}
