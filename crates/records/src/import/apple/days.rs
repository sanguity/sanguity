//! Dates as an export writes them, the totals of each day, and the values they are written as

use std::borrow::Cow;
use std::collections::BTreeMap;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Key, Object, Value};
use pycompat::number::round_to;
use pycompat::text::is_space;

use crate::import::{Budget, Stop};
use crate::labs::row::block;
use crate::watch::ecg::strptime;

const SECOND: i64 = 1_000_000;
const DAY: i64 = 86_400 * SECOND;
/// `date(1970, 1, 1).toordinal()`
const EPOCH: i64 = 719_163;
/// A record spanning more than this is no total of a day or a week
pub(super) const MAX_SPAN_DAYS: i64 = 8;
const POUNDS: f64 = 2.20462;
/// What one day of one metric takes, with its points as they are written (up to three of them)
const DAY_HOLD: usize = 900;
/// What one source of one day's total takes beside its name
const SOURCE_HOLD: usize = 200;

/// The instant in microseconds, counted from the start of 0001-01-01 in UTC
pub(super) fn instant(t: &DateTime) -> i64 {
    let offset = t
        .offset
        .map_or(0, |Offset(s, us)| i64::from(s) * SECOND + i64::from(us));
    local(t) - offset
}

fn local(t: &DateTime) -> i64 {
    let seconds = (t.date.ordinal() - 1) * 86_400
        + i64::from(t.hour) * 3600
        + i64::from(t.minute) * 60
        + i64::from(t.second);
    seconds * SECOND + i64::from(t.micro)
}

/// `int(t.timestamp())`
pub(super) fn unix(t: &DateTime) -> i64 {
    (instant(t) - (EPOCH - 1) * DAY) / SECOND
}

/// `datetime.fromtimestamp(t, timezone.utc).isoformat()`
pub(super) fn unix_said(t: i64) -> String {
    let date = Date::from_ordinal(EPOCH + t.div_euclid(86_400));
    let second = t.rem_euclid(86_400);
    format!(
        "{}T{:02}:{:02}:{:02}+00:00",
        date.map_or_else(String::new, |d| d.isoformat()),
        second / 3600,
        second / 60 % 60,
        second % 60
    )
}

pub(super) fn seconds(micros: i64) -> f64 {
    micros as f64 / SECOND as f64
}

/// A day, by its `toordinal()`
pub(super) fn day_said(day: i64) -> Value {
    Value::Str(Date::from_ordinal(day).map_or_else(String::new, |d| d.isoformat()))
}

/// `+hhmm` or `-hhmm` at the end, after a space: the offset, None where the text isn't written so, and no offset where
/// it is a day or more
fn short_offset(s: &str) -> Option<(&str, Option<Offset>)> {
    let (rest, tail) = s.split_at_checked(s.len().checked_sub(5)?)?;
    let rest = rest.strip_suffix(' ')?;
    let mut tail = tail.bytes();
    let sign = match tail.next()? {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let digits: Vec<i32> = tail
        .filter(u8::is_ascii_digit)
        .map(|b| i32::from(b - b'0'))
        .collect();
    let [h, h2, m, m2] = digits.as_slice() else {
        return None;
    };
    let total = (h * 10 + h2) * 3600 + (m * 10 + m2) * 60;
    (rest.chars().count() == 19)
        .then(|| (rest, (total < 86_400).then_some(Offset(sign * total, 0))))
}

/// The runs of spaces one space each, as a pattern's `\s+` takes them. A space that pads a day stays as it is.
fn single_spaced(s: &str) -> Cow<'_, str> {
    let mut before = ' ';
    let plain = s.chars().all(|c| {
        let odd = is_space(c) && (c != ' ' || is_space(before));
        before = c;
        !odd
    });
    if plain {
        return Cow::Borrowed(s);
    }
    let mut out = String::with_capacity(s.len());
    let mut run = None;
    for c in s.chars() {
        if is_space(c) && !out.ends_with('-') {
            run = Some(c);
            continue;
        }
        if run.take().is_some() {
            out.push(' ');
        }
        out.push(c);
    }
    if run.is_some() {
        out.push(' ');
    }
    Cow::Owned(out)
}

/// "2024-03-09 23:41:07 -0500" as a time with its offset (its own date is the record's day); None in year 1 or 9999,
/// which an offset can carry past the calendar's edge in UTC
pub(super) fn when(s: &str) -> Option<DateTime> {
    let t = match short_offset(s) {
        Some((rest, offset)) => {
            let mut t = DateTime::parse(rest)?;
            t.offset = Some(offset?);
            t
        }
        None => strptime(&single_spaced(s), false)?,
    };
    (t.date.year > 1 && t.date.year < 9999).then_some(t)
}

/// Each day of an interval, by midnights in the start's offset, with the share of the interval that is in it
pub(super) fn split_days(start: &DateTime, end: &DateTime) -> Vec<(i64, f64)> {
    let total = instant(end) - instant(start);
    if total <= 0 {
        return vec![(start.date.ordinal(), 1.0)];
    }
    let mut t = local(start);
    let end = t + total;
    let mut out = Vec::new();
    while t < end {
        let day = t.div_euclid(DAY);
        let stop = ((day + 1) * DAY).min(end);
        out.push((day + 1, seconds(stop - t) / seconds(total)));
        t = stop;
    }
    out
}

/// A whole number of any size, as Python makes an int of a finite float
pub(super) fn whole(v: f64) -> Value {
    if v == 0.0 {
        return Value::Int(Int::Small(0));
    }
    let digits = format!("{v:.0}");
    Value::Int(
        digits
            .parse()
            .map_or_else(|_| Int::Big(digits.into_boxed_str()), Int::Small),
    )
}

pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// `s or None`
pub(super) fn or_null(s: &str) -> Value {
    if s.is_empty() { Value::Null } else { text(s) }
}

pub(super) fn object<'a>(fields: impl IntoIterator<Item = (&'a str, Value)>) -> Object {
    let mut out = Object::new();
    for (name, value) in fields {
        out.insert(Key::from(name.to_owned()), value);
    }
    out
}

/// A metric's key, name, unit and group
pub(super) type Meta = (&'static str, &'static str, &'static str, &'static str);

/// The metrics of an export's own records and of sleep, in the order the summary lists them
const META: [Meta; 20] = [
    ("steps", "Steps", "steps", "Activity"),
    ("distance_km", "Distance", "km", "Activity"),
    ("active_cal", "Active calories", "kcal", "Activity"),
    ("hr_rest", "Resting heart rate", "bpm", "Heart"),
    ("hr_avg", "Heart rate, daily average", "bpm", "Heart"),
    ("hr_min", "Heart rate, daily low", "bpm", "Heart"),
    ("hr_max", "Heart rate, daily high", "bpm", "Heart"),
    ("hrv", "HRV (SDNN)", "ms", "Heart"),
    ("spo2_avg", "SpO2, daily average", "%", "Oxygen & breathing"),
    ("spo2_min", "SpO2, daily low", "%", "Oxygen & breathing"),
    (
        "resp",
        "Respiratory rate",
        "breaths/min",
        "Oxygen & breathing",
    ),
    ("vo2max", "Cardio fitness (VO2 max)", "mL/kg/min", "Heart"),
    ("sleep_h", "Sleep", "hours", "Sleep"),
    ("sleep_deep_min", "Deep sleep", "min", "Sleep"),
    ("sleep_rem_min", "REM sleep", "min", "Sleep"),
    ("sleep_light_min", "Light sleep", "min", "Sleep"),
    ("sleep_awake_min", "Awake during sleep", "min", "Sleep"),
    ("weight", "Weight", "lb", "Body"),
    ("body_fat", "Body fat", "%", "Body"),
    ("lean_mass", "Lean mass", "lb", "Body"),
];

/// What a unit is converted to
#[derive(Clone, Copy)]
enum Kind {
    Count,
    Rate,
    Ms,
    Percent,
    Mass,
    Distance,
    Energy,
    Vo2,
}

/// One of the quantities that make a metric
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Quantity {
    Steps,
    Distance,
    Active,
    Heart,
    Resting,
    Variability,
    Oxygen,
    Breathing,
    Weight,
    Fat,
    Lean,
    Fitness,
}

impl Quantity {
    pub(super) fn of(kind: &str) -> Option<Quantity> {
        Some(match kind.strip_prefix("HKQuantityTypeIdentifier")? {
            "StepCount" => Quantity::Steps,
            "DistanceWalkingRunning" => Quantity::Distance,
            "ActiveEnergyBurned" => Quantity::Active,
            "HeartRate" => Quantity::Heart,
            "RestingHeartRate" => Quantity::Resting,
            "HeartRateVariabilitySDNN" => Quantity::Variability,
            "OxygenSaturation" => Quantity::Oxygen,
            "RespiratoryRate" => Quantity::Breathing,
            "BodyMass" => Quantity::Weight,
            "BodyFatPercentage" => Quantity::Fat,
            "LeanBodyMass" => Quantity::Lean,
            "VO2Max" => Quantity::Fitness,
            _ => return None,
        })
    }

    /// Summed over the day; the rest are averaged
    pub(super) fn summed(self) -> bool {
        matches!(
            self,
            Quantity::Steps | Quantity::Distance | Quantity::Active
        )
    }

    fn kind(self) -> Kind {
        match self {
            Quantity::Steps => Kind::Count,
            Quantity::Distance => Kind::Distance,
            Quantity::Active => Kind::Energy,
            Quantity::Heart | Quantity::Resting | Quantity::Breathing => Kind::Rate,
            Quantity::Variability => Kind::Ms,
            Quantity::Oxygen | Quantity::Fat => Kind::Percent,
            Quantity::Weight | Quantity::Lean => Kind::Mass,
            Quantity::Fitness => Kind::Vo2,
        }
    }

    /// The factor from a HealthKit unit to the one the metric is kept in
    pub(super) fn factor(self, unit: &str) -> Option<f64> {
        Some(match (self.kind(), unit) {
            (Kind::Count, "count") | (Kind::Rate, "count/min") | (Kind::Ms, "ms") => 1.0,
            // HealthKit keeps a fraction under "%"
            (Kind::Percent, "%") => 100.0,
            (Kind::Mass, "lb") => 1.0,
            (Kind::Mass, "kg") => POUNDS,
            (Kind::Mass, "g") => POUNDS / 1000.0,
            (Kind::Mass, "st") => 14.0,
            (Kind::Mass, "oz") => 1.0 / 16.0,
            (Kind::Distance, "km") => 1.0,
            (Kind::Distance, "m") => 0.001,
            (Kind::Distance, "mi") => 1.609_344,
            (Kind::Distance, "ft") => 0.000_304_8,
            (Kind::Distance, "yd") => 0.000_914_4,
            (Kind::Energy, "kcal" | "Cal") => 1.0,
            (Kind::Energy, "cal") => 0.001,
            (Kind::Energy, "kJ") => 1.0 / 4.184,
            (Kind::Energy, "J") => 1.0 / 4184.0,
            (
                Kind::Vo2,
                "mL/min\u{b7}kg" | "mL/(kg\u{b7}min)" | "ml/(kg\u{b7}min)" | "mL/kg/min",
            ) => 1.0,
            _ => return None,
        })
    }

    /// The metric of a day's total, and of its average
    fn key(self) -> &'static str {
        match self {
            Quantity::Steps => "steps",
            Quantity::Distance => "distance_km",
            Quantity::Active => "active_cal",
            Quantity::Heart => "hr_avg",
            Quantity::Resting => "hr_rest",
            Quantity::Variability => "hrv",
            Quantity::Oxygen => "spo2_avg",
            Quantity::Breathing => "resp",
            Quantity::Weight => "weight",
            Quantity::Fat => "body_fat",
            Quantity::Lean => "lean_mass",
            Quantity::Fitness => "vo2max",
        }
    }
}

struct Average {
    sum: f64,
    n: u64,
    min: f64,
    max: f64,
}

/// Each day's points, by metric
#[derive(Default)]
pub(super) struct Points(BTreeMap<&'static str, BTreeMap<i64, Value>>);

impl Points {
    /// A number past the largest is left out
    pub(super) fn put(&mut self, key: &'static str, day: i64, v: f64) {
        if v.is_finite() {
            self.set(key, day, Value::Float(round_to(v, 2)));
        }
    }

    pub(super) fn count(&mut self, key: &'static str, day: i64, n: usize) {
        self.set(key, day, whole(n as f64));
    }

    fn set(&mut self, key: &'static str, day: i64, v: Value) {
        self.0.entry(key).or_default().insert(day, v);
    }

    /// The metrics that have points, in `meta`'s order
    pub(super) fn metrics(mut self, meta: &[Meta]) -> Vec<Value> {
        meta.iter()
            .filter_map(|&(key, name, unit, group)| {
                let points = self.0.remove(key)?;
                let points = points
                    .into_iter()
                    .map(|(day, v)| Value::Array(vec![day_said(day), v]))
                    .collect();
                Some(Value::Object(object([
                    ("key", text(key)),
                    ("name", text(name)),
                    ("unit", text(unit)),
                    ("group", text(group)),
                    ("pts", Value::Array(points)),
                ])))
            })
            .collect()
    }
}

/// The totals and averages of each day
#[derive(Default)]
pub(super) struct Totals {
    /// By source: the sources overlap, as a phone and a watch both count steps
    sums: BTreeMap<(Quantity, i64), BTreeMap<String, f64>>,
    averages: BTreeMap<(Quantity, i64), Average>,
}

impl Totals {
    pub(super) fn add_sum(
        &mut self,
        q: Quantity,
        day: i64,
        source: &str,
        v: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        if !self.sums.contains_key(&(q, day)) {
            b.hold(DAY_HOLD)?;
        }
        let sources = self.sums.entry((q, day)).or_default();
        match sources.get_mut(source) {
            Some(sum) => *sum += v,
            None => {
                b.hold(block(source.len()) + SOURCE_HOLD)?;
                sources.insert(source.to_owned(), 0.0 + v);
            }
        }
        Ok(())
    }

    pub(super) fn add_reading(
        &mut self,
        q: Quantity,
        day: i64,
        v: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        match self.averages.get_mut(&(q, day)) {
            Some(a) => {
                a.sum += v;
                a.n += 1;
                if v < a.min {
                    a.min = v;
                }
                if v > a.max {
                    a.max = v;
                }
            }
            None => {
                b.hold(DAY_HOLD)?;
                let first = Average {
                    sum: v,
                    n: 1,
                    min: v,
                    max: v,
                };
                self.averages.insert((q, day), first);
            }
        }
        Ok(())
    }

    pub(super) fn points(self) -> Points {
        let mut out = Points::default();
        for ((q, day), sources) in self.sums {
            // the fullest source that day, not the sum of overlapping ones
            let most = sources
                .into_values()
                .fold(0.0, |most, v| if v > most { v } else { most });
            if q == Quantity::Steps && most.is_finite() {
                out.set(q.key(), day, whole(most.round_ties_even()));
            } else {
                out.put(q.key(), day, most);
            }
        }
        for ((q, day), a) in self.averages {
            out.put(q.key(), day, a.sum / a.n as f64);
            match q {
                Quantity::Heart => {
                    out.put("hr_min", day, a.min);
                    out.put("hr_max", day, a.max);
                }
                Quantity::Oxygen => out.put("spo2_min", day, a.min),
                _ => {}
            }
        }
        out
    }
}

/// The metrics of [`Totals::points`] and of sleep
pub(super) fn metrics(points: Points) -> Vec<Value> {
    points.metrics(&META)
}
