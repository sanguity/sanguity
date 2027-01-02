//! The records that read, together, in the shape importers produce (`manual_items.build`)

use std::fmt;

use pycompat::json::{Int, Object, Value};

use super::have::LISTS;
use super::{Record, count, text};

/// Each daily metric of the watch summary: its key, name, unit and group
const METRICS: [(&str, &str, &str, &str); 2] = [
    ("weight", "Weight", "lb", "Body"),
    ("steps", "Steps", "steps", "Activity"),
];

/// What the records make
#[derive(Clone, PartialEq)]
pub struct Built {
    /// The records' data: events, details, labs, costs, and the other parts that have something
    pub data: Value,
    /// Their part of the watch summary, where they have one
    pub watch: Option<Value>,
    /// The address a detail opens a file by, and where the file is stored
    pub files: Vec<(String, String)>,
    /// Heights for About this person, kept apart from the import
    pub heights: Vec<Value>,
}

impl fmt::Debug for Built {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Built")
    }
}

/// A part of the watch summary that a record added, as it is found again
#[derive(Clone, PartialEq)]
pub enum Seen {
    Day {
        metric: &'static str,
        day: String,
        value: Value,
    },
    Workout {
        key: String,
        start: String,
    },
    Reading {
        list: &'static str,
        /// The local time it was typed for
        at: String,
        /// What is compared with a reading there already
        values: Vec<Value>,
    },
}

impl fmt::Debug for Seen {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Seen::Day { .. } => "Day",
            Seen::Workout { .. } => "Workout",
            Seen::Reading { .. } => "Reading",
        })
    }
}

/// Where each part of what was built came from: the number of its record
#[derive(Clone, Default, PartialEq)]
pub struct Origin {
    /// By event id
    pub events: Vec<(i64, usize)>,
    /// By series name and the point's place in it
    pub points: Vec<(String, usize, usize)>,
    /// By part ("problems") and the entry's place in it
    pub meta: Vec<(&'static str, usize, usize)>,
    pub watch: Vec<(usize, Seen)>,
    pub heights: Vec<(usize, Value)>,
}

/// Counts alone
impl fmt::Debug for Origin {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Origin")
            .field("events", &self.events.len())
            .field("points", &self.points.len())
            .field("meta", &self.meta.len())
            .field("watch", &self.watch.len())
            .field("heights", &self.heights.len())
            .finish()
    }
}

/// The first text of a list, as Python compares lists of a day or a time and what follows
fn head(row: &Value) -> &str {
    match row {
        Value::Array(items) => match items.first() {
            Some(Value::Str(s)) => s,
            _ => "",
        },
        _ => "",
    }
}

#[derive(Default)]
struct Series {
    unit: &'static str,
    loinc: &'static str,
    points: Vec<(Value, usize)>,
}

/// The parts of the records, which have no problems, with events numbered from `base + 1`
pub fn build<'a>(records: impl IntoIterator<Item = &'a Record>, base: i64) -> (Built, Origin) {
    let (mut events, mut costs) = (Vec::new(), Vec::new());
    let mut details = Object::new();
    let mut series: Vec<(&'static str, Series)> = Vec::new();
    // problems, upcoming, payments, clinic weights
    let mut meta: [(&'static str, Vec<Value>); 4] = [
        ("problems", Vec::new()),
        ("upcoming", Vec::new()),
        ("outOfPocket.payments", Vec::new()),
        ("clinicWeights", Vec::new()),
    ];
    let mut metrics: Vec<(&'static str, Vec<(String, Value)>)> = Vec::new();
    let mut workouts = Vec::new();
    let mut readings: Vec<(&'static str, Vec<Value>)> = Vec::new();
    let mut files: Vec<(String, String)> = Vec::new();
    let mut origin = Origin::default();
    let mut next = base;
    for record in records {
        let Some(parts) = &record.parts else { continue };
        let n = record.n;
        for x in &parts.events {
            next += 1;
            let id = Value::Int(Int::Small(next));
            let mut event = Object::from([("id", id.clone())]);
            for (key, value) in x.event.iter() {
                event.insert(key.as_str().to_owned(), value.clone());
            }
            events.push(Value::Object(event));
            if let Some(detail) = &x.detail {
                details.insert(next.to_string(), Value::Object(detail.clone()));
            }
            if let Some(cost) = &x.cost {
                let mut row = Object::from([("id", id)]);
                for (key, value) in cost.iter() {
                    row.insert(key.as_str().to_owned(), value.clone());
                }
                costs.push(Value::Object(row));
            }
            origin.events.push((next, n));
        }
        for point in &parts.points {
            let at = series.iter().position(|(name, _)| *name == point.name);
            let at = at.unwrap_or_else(|| {
                let of = Series {
                    unit: point.unit,
                    loinc: point.loinc,
                    points: Vec::new(),
                };
                series.push((point.name, of));
                series.len() - 1
            });
            if let Some((_, held)) = series.get_mut(at) {
                held.points.push((point.point.clone(), n));
            }
        }
        let lists = [
            &parts.problems,
            &parts.upcoming,
            &parts.payments,
            &parts.weights,
        ];
        for ((path, have), added) in meta.iter_mut().zip(lists) {
            for x in added {
                origin.meta.push((path, have.len(), n));
                have.push(x.clone());
            }
        }
        for (metric, day, value) in &parts.daily {
            if !metrics.iter().any(|(m, _)| m == metric) {
                metrics.push((metric, Vec::new()));
            }
            if let Some((_, points)) = metrics.iter_mut().find(|(m, _)| m == metric) {
                points.push((day.clone(), value.clone()));
            }
            let seen = Seen::Day {
                metric,
                day: day.clone(),
                value: value.clone(),
            };
            origin.watch.push((n, seen));
        }
        for workout in &parts.workouts {
            let part = |name: &str| match workout {
                Value::Object(w) => match w.get(name) {
                    Some(Value::Str(s)) => s.clone(),
                    _ => String::new(),
                },
                _ => String::new(),
            };
            let seen = Seen::Workout {
                key: part("key"),
                start: part("start"),
            };
            origin.watch.push((n, seen));
            workouts.push(workout.clone());
        }
        for (list, row) in &parts.readings {
            if !readings.iter().any(|(l, _)| l == list) {
                readings.push((list, Vec::new()));
            }
            if let Some((_, rows)) = readings.iter_mut().find(|(l, _)| l == list) {
                rows.push(Value::Array(row.clone()));
            }
            // [time, value(s)...]
            let held = LISTS.iter().find(|(name, ..)| name == list);
            let values = held.map_or(1, |&(_, _, values)| values);
            let seen = Seen::Reading {
                list,
                at: match row.first() {
                    Some(Value::Str(at)) => at.clone(),
                    _ => String::new(),
                },
                values: row.iter().skip(1).take(values).cloned().collect(),
            };
            origin.watch.push((n, seen));
        }
        for height in &parts.heights {
            origin.heights.push((n, height.clone()));
        }
        for (url, stored) in &parts.files {
            match files.iter_mut().find(|(held, _)| held == url) {
                Some((_, held)) => held.clone_from(stored),
                None => files.push((url.clone(), stored.clone())),
            }
        }
    }
    let labs = series.into_iter().map(|(name, mut s)| {
        // stable: points of one time stay in the order typed
        s.points.sort_by(|a, b| head(&a.0).cmp(head(&b.0)));
        let places = s.points.iter().enumerate();
        origin
            .points
            .extend(places.map(|(i, (_, n))| (name.to_owned(), i, *n)));
        let points: Vec<Value> = s.points.into_iter().map(|(point, _)| point).collect();
        let n = count(points.len());
        let mut line = Object::from([
            ("name", text(name)),
            ("key", text(format!("loinc:{}", s.loinc))),
            ("unit", text(s.unit)),
            ("panel", text("Vitals")),
            ("loinc", text(s.loinc)),
            ("pts", Value::Array(points)),
            ("txt", Value::Array(Vec::new())),
        ]);
        line.insert("n", n);
        Value::Object(line)
    });
    let labs = labs.collect();
    let mut data = Object::from([
        ("events", Value::Array(events)),
        ("details", Value::Object(details)),
        ("labs", Value::Array(labs)),
        ("costs", Value::Array(costs)),
    ]);
    for (path, have) in meta {
        if have.is_empty() {
            continue;
        }
        let have = Value::Array(have);
        match path.split_once('.') {
            Some((part, under)) => {
                let held = Object::from([(under, have)]);
                data.insert(part, Value::Object(held));
            }
            None => {
                data.insert(path, have);
            }
        }
    }
    let built = Built {
        data: Value::Object(data),
        watch: watch(metrics, workouts, readings),
        files,
        heights: origin.heights.iter().map(|(_, h)| h.clone()).collect(),
    };
    (built, origin)
}

fn watch(
    metrics: Vec<(&'static str, Vec<(String, Value)>)>,
    mut workouts: Vec<Value>,
    readings: Vec<(&'static str, Vec<Value>)>,
) -> Option<Value> {
    if metrics.is_empty() && workouts.is_empty() && readings.is_empty() {
        return None;
    }
    let number = |v: &Value| match v {
        Value::Int(n) => n.to_f64().unwrap_or_default(),
        Value::Float(x) => *x,
        _ => 0.0,
    };
    let metrics = metrics.into_iter().map(|(key, mut points)| {
        points.sort_by(|a, b| {
            let days = a.0.cmp(&b.0);
            days.then_with(|| number(&a.1).total_cmp(&number(&b.1)))
        });
        let of = METRICS.iter().find(|m| m.0 == key);
        let (_, name, unit, group) = of.copied().unwrap_or_default();
        let points = points
            .into_iter()
            .map(|(day, x)| Value::Array(vec![Value::Str(day), x]));
        Value::Object(Object::from([
            ("key", text(key)),
            ("name", text(name)),
            ("unit", text(unit)),
            ("group", text(group)),
            ("pts", Value::Array(points.collect())),
        ]))
    });
    let start = |w: &Value| match w {
        Value::Object(w) => match w.get("start") {
            Some(Value::Str(s)) => s.clone(),
            _ => String::new(),
        },
        _ => String::new(),
    };
    workouts.sort_by_key(start);
    let mut out = Object::from([
        ("metrics", Value::Array(metrics.collect())),
        ("exercise", Value::Array(workouts)),
    ]);
    for (list, mut rows) in readings {
        rows.sort_by(|a, b| head(a).cmp(head(b)));
        out.insert(list, Value::Array(rows));
    }
    Some(Value::Object(out))
}
