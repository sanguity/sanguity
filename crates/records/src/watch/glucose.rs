//! Blood glucose readings and the daily summary of them, as the Body and activity tab reads it. A continuous glucose
//! monitor's days are summed up, each from the one source that has most of it; a meter's readings are kept one by one.

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fmt;

use pycompat::json::{Int, Key, Object, Value};
use pycompat::number::round_to;
use pycompat::text::{lower, strip};

/// The app's exact conversion: glucose's molar mass
pub const MGDL_PER_MMOL: f64 = 18.0156;
/// mg/dL: the standard published ranges (below 54, below 70, 70 to 180, above 180)
const LOW2: f64 = 54.0;
const LOW1: f64 = 70.0;
const HIGH1: f64 = 180.0;
/// Readings this close together, mostly, are a sensor's, and it sends at least so many
const NEAR: i64 = 20 * 60;
const CGM_MIN: usize = 12;
/// Hours with readings are counted in quarter hours
const SLOT: i64 = 15 * 60;
/// mg/dL; anything outside is a typing or unit mistake, not a reading
const PLAUSIBLE: (f64, f64) = (5.0, 1500.0);
/// The percentiles each day's hours keep
const HOURLY: [usize; 5] = [5, 25, 50, 75, 95];
/// An iPhone's readings' app
const IPHONE: &str = "healthkit_ios";

/// Each metric's key, name and unit, in the order the summary lists them
const META: [(&str, &str, &str); 12] = [
    ("glucose_meter", "Blood glucose, meter readings", "mg/dL"),
    ("glucose_avg", "Blood glucose, daily average (CGM)", "mg/dL"),
    ("glucose_min", "Blood glucose, daily low (CGM)", "mg/dL"),
    ("glucose_max", "Blood glucose, daily high (CGM)", "mg/dL"),
    ("glucose_n", "CGM readings", "readings"),
    ("glucose_hours", "CGM hours with readings", "hours"),
    ("glucose_lt54", "CGM readings below 54 mg/dL", "%"),
    (
        "glucose_lt70",
        "CGM readings below 70 mg/dL (below 54 included)",
        "%",
    ),
    ("glucose_in", "CGM readings 70–180 mg/dL", "%"),
    ("glucose_gt180", "CGM readings above 180 mg/dL", "%"),
    ("glucose_dist", "CGM readings by whole mg/dL", "readings"),
    (
        "glucose_hourly",
        "CGM readings by hour of the day: how many, and their 5th, 25th, 50th, 75th and 95th percentiles",
        "mg/dL",
    ),
];

/// Whether a reading is a sensor's or a single measurement
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Cgm,
    Meter,
}

/// One reading, as a row of the glucose table. Of two with the same app, source and id, the later is the reading.
#[derive(Clone, PartialEq)]
pub struct Reading {
    /// "hae" for Health Auto Export's and an Apple export's, else the sender's key
    pub app: String,
    pub src: String,
    pub id: String,
    /// Unix seconds
    pub t: i64,
    /// The local time it was taken, "2026-03-04T07:12", which gives its day
    pub wall: String,
    /// mg/dL
    pub v: f64,
    /// What was measured, where the source says
    pub kind: Option<Kind>,
}

impl fmt::Debug for Reading {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Reading")
    }
}

/// A reading in mg/dL, from mg/dL or mmol/L (HealthKit writes "mmol<180.1558800000541>/L"); None when it is in neither
/// unit or isn't a plausible reading
pub fn to_mgdl(value: f64, unit: &str) -> Option<f64> {
    let unit = lower(strip(unit)).replace(' ', "");
    let value = match unit.as_str() {
        "mg/dl" | "mgdl" | "mg_dl" | "milligrams_per_deciliter" => value,
        "mmol_l" | "millimoles_per_liter" => value * MGDL_PER_MMOL,
        u if u.starts_with("mmol") && u.ends_with("/l") => value * MGDL_PER_MMOL,
        _ => return None,
    };
    (PLAUSIBLE.0..=PLAUSIBLE.1)
        .contains(&value)
        .then_some(value)
}

/// A reading as the whole mg/dL it is compared as: SQLite's `ROUND` of a number that isn't under zero
fn whole(v: f64) -> i64 {
    (v + 0.5).floor() as i64
}

/// The percentile `p` of the sorted values, between the two nearest
fn percentile(sorted: &[i64], p: usize) -> Option<f64> {
    let last = sorted.len().checked_sub(1)?;
    let h = (last * p) as f64 / 100.0;
    let i = h as usize;
    let low = *sorted.get(i)? as f64;
    let high = *sorted.get((i + 1).min(last))? as f64;
    Some(low + (high - low) * (h - i as f64))
}

/// A day's hours of readings, whole mg/dL, as "glucose_hourly" keeps them: each hour its count, then, when it has any,
/// its 5th, 25th, 50th, 75th and 95th percentiles
pub fn hourly(hours: &[Vec<i64>]) -> Vec<i64> {
    let mut out = Vec::new();
    for hour in hours {
        let mut sorted = hour.clone();
        sorted.sort_unstable();
        out.push(sorted.len() as i64);
        out.extend(
            HOURLY
                .into_iter()
                .filter_map(|p| percentile(&sorted, p))
                .map(|x| (x + 0.5).floor() as i64),
        );
    }
    out
}

/// A sum as SQLite adds floats: the part each addition loses is kept and added at the end
#[derive(Default)]
struct Sum {
    sum: f64,
    lost: f64,
}

impl Sum {
    fn add(&mut self, x: f64) {
        let total = self.sum + x;
        self.lost += if self.sum.abs() > x.abs() {
            (self.sum - total) + x
        } else {
            (x - total) + self.sum
        };
        self.sum = total;
    }

    fn total(&self) -> f64 {
        self.sum + self.lost
    }
}

/// One source's sensor readings of one day
#[derive(Default)]
struct Day {
    n: usize,
    sum: Sum,
    min: f64,
    max: f64,
    lt54: usize,
    lt70: usize,
    gt180: usize,
    slots: BTreeSet<i64>,
    /// Readings by whole mg/dL
    dist: BTreeMap<i64, usize>,
    hours: Vec<Vec<i64>>,
}

impl Day {
    fn add(&mut self, r: &Reading) {
        let v = r.v;
        let w = whole(v);
        self.min = if self.n == 0 { v } else { self.min.min(v) };
        self.max = if self.n == 0 { v } else { self.max.max(v) };
        self.n += 1;
        self.sum.add(v);
        self.lt54 += usize::from((w as f64) < LOW2);
        self.lt70 += usize::from((w as f64) < LOW1);
        self.gt180 += usize::from((w as f64) > HIGH1);
        self.slots.insert(r.t / SLOT);
        *self.dist.entry(w).or_default() += 1;
        self.hours.resize(24, Vec::new());
        // SQLite's CAST: the digits there are, 0 for none
        let hour: String = r.wall.chars().skip(11).take(2).collect();
        let hour: String = hour.chars().take_while(char::is_ascii_digit).collect();
        if let Some(list) = self.hours.get_mut(hour.parse().unwrap_or(0)) {
            list.push(w);
        }
    }
}

fn day_of(wall: &str) -> &str {
    pycompat::text::first(wall, 10)
}

/// Each reading's kind: its own, else its source's by how often it sends those that don't say
fn kinds<'a>(
    rows: &BTreeMap<(&'a str, &'a str, &'a str), &'a Reading>,
) -> Vec<(Kind, &'a Reading)> {
    let mut times: BTreeMap<(&str, &str), Vec<i64>> = BTreeMap::new();
    for r in rows.values().filter(|r| r.kind.is_none()) {
        times.entry((&r.app, &r.src)).or_default().push(r.t);
    }
    let sensors: BTreeSet<(&str, &str)> = times
        .into_iter()
        .filter_map(|(source, mut t)| {
            t.sort_unstable();
            let near = t
                .iter()
                .zip(t.iter().skip(1))
                .filter(|&(a, b)| b.saturating_sub(*a) <= NEAR)
                .count();
            (t.len() >= CGM_MIN && near * 2 > t.len() - 1).then_some(source)
        })
        .collect();
    // by app, source and id
    rows.values()
        .map(|&r| {
            let sensor = sensors.contains(&(r.app.as_str(), r.src.as_str()));
            let by_source = if sensor { Kind::Cgm } else { Kind::Meter };
            (r.kind.unwrap_or(by_source), r)
        })
        .collect()
}

/// Of two senders' days that are as full as each other, the lower is taken
fn rank(app: &str) -> u8 {
    match app {
        "hc" => 0,
        IPHONE => 1,
        _ => 2,
    }
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(n as i64))
}

fn ints(list: impl IntoIterator<Item = i64>) -> Value {
    Value::Array(
        list.into_iter()
            .map(|n| Value::Int(Int::Small(n)))
            .collect(),
    )
}

/// The glucose metrics of a watch summary, each `{"key", "name", "unit", "group", "pts"}`; none without readings. On a
/// day a Life Dashboard sender has any, Health Auto Export's are left out.
pub fn summary(readings: &[Reading]) -> Vec<Value> {
    let mut rows = BTreeMap::new();
    for r in readings {
        rows.insert((r.app.as_str(), r.src.as_str(), r.id.as_str()), r);
    }
    let home: HashSet<&str> = rows
        .values()
        .filter(|r| r.app != "hae")
        .map(|r| day_of(&r.wall))
        .collect();
    let left_out = |r: &Reading| r.app == "hae" && home.contains(day_of(&r.wall));
    let all = kinds(&rows);
    let mut days: BTreeMap<(&str, &str, &str), Day> = BTreeMap::new();
    let mut meter = Vec::new();
    for &(kind, r) in &all {
        if left_out(r) {
            continue;
        }
        match kind {
            Kind::Cgm => days
                .entry((&r.app, &r.src, day_of(&r.wall)))
                .or_default()
                .add(r),
            Kind::Meter => meter.push(r),
        }
    }
    // each day's fullest source
    let mut best: BTreeMap<&str, (&str, &str, &Day)> = BTreeMap::new();
    for (&(app, src, day), found) in &days {
        let better = best.get(day).is_none_or(|&(b_app, b_src, b)| {
            found.n > b.n || (found.n == b.n && (src, rank(app)) < (b_src, rank(b_app)))
        });
        if better {
            best.insert(day, (app, src, found));
        }
    }
    let mut out: BTreeMap<&str, BTreeMap<&str, Value>> = BTreeMap::new();
    for (&day, &(_, _, d)) in &best {
        let mut set = |key: &'static str, v: Value| {
            out.entry(key).or_default().insert(day, v);
        };
        if let (Some((&low, _)), Some((&high, _))) =
            (d.dist.first_key_value(), d.dist.last_key_value())
        {
            let counts = (low..=high).map(|w| d.dist.get(&w).map_or(0, |&k| k as i64));
            set("glucose_dist", ints(std::iter::once(low).chain(counts)));
        }
        set("glucose_hourly", ints(hourly(&d.hours)));
        let pct = |k: usize| round_to((100 * k) as f64 / d.n as f64, 1);
        let mean = d.sum.total() / d.n as f64;
        set("glucose_avg", Value::Float(round_to(mean, 1)));
        set("glucose_min", Value::Float(round_to(d.min, 2)));
        set("glucose_max", Value::Float(round_to(d.max, 2)));
        set("glucose_n", int(d.n));
        let hours = (d.slots.len() as i64 * SLOT) as f64 / 3600.0;
        set("glucose_hours", Value::Float(hours));
        set("glucose_lt54", Value::Float(pct(d.lt54)));
        set("glucose_lt70", Value::Float(pct(d.lt70)));
        let within = round_to(100.0 - pct(d.lt70) - pct(d.gt180), 1);
        set("glucose_in", Value::Float(within));
        set("glucose_gt180", Value::Float(pct(d.gt180)));
    }
    // by time, a sender's before Health Auto Export's
    meter.sort_by_key(|r| {
        (
            r.wall.as_str(),
            r.app == "hae",
            r.src.as_str(),
            r.app != "hc",
            r.app != IPHONE,
            r.app.as_str(),
        )
    });
    let mut seen = HashSet::new();
    for r in meter {
        // one reading passed on by two of a person's apps
        if seen.insert((r.wall.as_str(), round_to(r.v, 0).to_bits())) {
            let v = Value::Float(round_to(r.v, 2));
            out.entry("glucose_meter").or_default().insert(&r.wall, v);
        }
    }
    META.into_iter()
        .filter_map(|(key, name, unit)| {
            let points = out.remove(key)?;
            let points = points
                .into_iter()
                .map(|(at, v)| Value::Array(vec![Value::Str(at.to_owned()), v]))
                .collect();
            let text = |s: &str| Value::Str(s.to_owned());
            let mut metric = Object::new();
            for (field, value) in [
                ("key", text(key)),
                ("name", text(name)),
                ("unit", text(unit)),
                ("group", text("Glucose")),
                ("pts", Value::Array(points)),
            ] {
                metric.insert(Key::from(field.to_owned()), value);
            }
            Some(Value::Object(metric))
        })
        .collect()
}
