//! A profile's watch and scale summary as it is read (`server/watch_store.py`'s `load`): the watch file with the
//! imports kept beside it merged in, the watch file winning but over a day typed in.
//!
//! A day's values are its points, a workout is known by its key or else its start, and a reading by its minute. On a
//! phone, what can't be read is left out and [`Watch::lacks`] says so.

use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt;
use std::hash::Hash;
use std::io::Read;

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{self, Int, Object, Options, Value, py_str, truthy};
use pycompat::number::round_to;
use pycompat::text::first;

use super::zones;
use crate::Edition;
use crate::base::kinds::{self, Part};
use crate::calc::{targets, units};
use crate::error::{LogicError, Table};
use crate::meds::held;
use crate::snapshot::ctx::{Attached, Ctx, FileRef, Listing, Scope, Settings};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use crate::watch::ecg;

const LEGACY: &str = "legacy.json";
const UNSAVED: &str = ".undoing-unsaved-";
const STALE: &str = ".stale-";
const SAVING: &str = ".saving-";
/// In a phone's merged file: the numbers of the imports it is made of, 0 for the legacy layer
const MADE_OF: &str = "made_of";
const TYPED_ORIGIN: &str = "manual";
/// Lists of readings one by one, `[time, value(s)..., source, app]`, with where the app is in a row
const READINGS: [(&str, usize); 4] = [
    ("bp_readings", 5),
    ("temp_readings", 3),
    ("glucose_readings", 3),
    ("spo2_readings", 3),
];
/// Those of [`READINGS`] that are read at home too, with how many of a row's fields from its time on tell two apart
const HOME: [(&str, usize); 2] = [("bp_readings", 3), ("temp_readings", 2)];
/// The lists that are gathered from all the summaries and laid together once
const GATHERED: [&str; 8] = [
    "metrics",
    "exercise",
    "ecg",
    "heights",
    "bp_readings",
    "temp_readings",
    "glucose_readings",
    "spo2_readings",
];
/// What a job says an import brought of watch data
const COUNTS: [&str; 9] = [
    "watch_days",
    "workouts",
    "ecgs",
    "rhythm",
    "bp_readings",
    "temp_readings",
    "glucose_readings",
    "cgm_days",
    "heights",
];

/// The profile's files, and on a phone whether its database is known to have lost nothing
#[derive(Clone, Copy)]
pub struct WatchFiles<'a> {
    pub files: &'a dyn Attached,
    /// `phone.may_clear()`: false where a phone's database may lack an import that was saved. A server ignores it.
    pub may_clear: bool,
    /// The numbers of the imports other profiles hold, which this one's files never stand for. A server ignores them.
    pub others: &'a [i64],
}

/// The summary the Health tab reads, and what couldn't be read of it
#[derive(Clone, Default)]
pub struct Watch {
    /// None where there is neither a watch file nor an import kept beside it that can be read
    pub summary: Option<Map>,
    /// How many values were left out for being of another kind
    pub left: usize,
    /// On a phone: whether something of it couldn't be read
    pub lacks: bool,
    /// Whether a dose was among the values left out
    pub doses: bool,
}

/// The type's name only: it holds what was measured
impl fmt::Debug for Watch {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Watch")
    }
}

impl Watch {
    /// The summary as the page is given it: weights and glucose in the other unit too, workouts' heart rate zones and
    /// the time in the person's own glucose range
    pub fn page(&self, rows: &Rows, profile: i64, edition: Edition) -> Option<Map> {
        let have: HashMap<Box<str>, Value> =
            Settings::stored(rows, Scope::Profile(profile), edition)
                .into_iter()
                .collect();
        let mut page = self.summary.clone()?;
        units::annotate_watch(&mut page);
        let birth = match have.get("person.birthDate") {
            Some(Value::Str(birth)) => birth.as_str(),
            _ => "",
        };
        zones::annotate(&mut page, birth, have.get("person.maxHr"));
        match have.get("person.targets") {
            Some(Value::Object(own)) => targets::annotate(&mut page, own),
            _ => targets::annotate(&mut page, &Map::new()),
        }
        Some(page)
    }
}

fn whole(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn list<'a>(map: &'a Map, key: &str) -> &'a [Value] {
    match map.get(key) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn row(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: Option<&Value>) -> String {
    v.map_or_else(|| "None".to_owned(), py_str)
}

/// When something was, to tell two apart and to order them: the instant it reads as (UTC where it has no offset),
/// else its text, which comes after every instant
#[derive(Clone)]
enum Instant {
    At(f64),
    Said(String),
}

impl Instant {
    fn of(v: Option<&Value>) -> Instant {
        let said = text(v);
        match DateTime::parse(&said.replace('Z', "+00:00")) {
            Some(t) => Instant::At(timestamp(&t)),
            None => Instant::Said(said),
        }
    }

    /// What makes two the same
    fn key(&self) -> (bool, u64, &str) {
        match self {
            Instant::At(at) => (false, (at + 0.0).to_bits(), ""),
            Instant::Said(said) => (true, 0, said),
        }
    }

    fn order(&self, other: &Instant) -> Ordering {
        match (self, other) {
            (Instant::At(a), Instant::At(b)) => a.total_cmp(b),
            (Instant::At(_), Instant::Said(_)) => Ordering::Less,
            (Instant::Said(_), Instant::At(_)) => Ordering::Greater,
            (Instant::Said(a), Instant::Said(b)) => a.cmp(b),
        }
    }
}

impl Ord for Instant {
    fn cmp(&self, other: &Instant) -> Ordering {
        self.order(other)
    }
}

impl PartialOrd for Instant {
    fn partial_cmp(&self, other: &Instant) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl PartialEq for Instant {
    fn eq(&self, other: &Instant) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Instant {}

/// Seconds since 1970 of a time, its offset taken as UTC where it has none
pub(crate) fn timestamp(t: &DateTime) -> f64 {
    const EPOCH: i64 = 719_163;
    let seconds = (t.date.ordinal() - EPOCH) * 86_400
        + i64::from(t.hour) * 3600
        + i64::from(t.minute) * 60
        + i64::from(t.second);
    let offset = t.offset.map_or((0, 0), |o| (o.0, o.1));
    let micros =
        (seconds - i64::from(offset.0)) * 1_000_000 + i64::from(t.micro) - i64::from(offset.1);
    micros as f64 / 1e6
}

fn start_of(x: &Value) -> Option<&Value> {
    match x {
        Value::Object(x) => x.get("start"),
        _ => None,
    }
}

/// One metric as it is merged: its fields, its days and which of them were typed in
#[derive(Default)]
struct Metric {
    fields: Object,
    days: IndexMap<String, Value>,
    typed: BTreeSet<String>,
}

/// Each metric laid over those held
fn lay_metrics(metrics: &mut IndexMap<String, Metric>, source: &[Value]) {
    for metric in source {
        let Value::Object(metric) = metric else {
            continue;
        };
        let key = text(metric.get("key"));
        let held = match metrics.get_index_of(&key) {
            Some(at) => {
                let Some((_, held)) = metrics.get_index_mut(at) else {
                    continue;
                };
                for name in ["name", "unit", "group"] {
                    if let Some(v) = metric.get(name) {
                        held.fields.insert(name, v.clone());
                    }
                }
                held
            }
            None => {
                let mut fields = Object::new();
                for (name, v) in metric.iter() {
                    if name.as_str() != "typed" {
                        fields.insert(name.clone(), v.clone());
                    }
                }
                fields.insert("pts", Value::Null);
                metrics.entry(key).or_insert(Metric {
                    fields,
                    ..Metric::default()
                })
            }
        };
        let mine: HashSet<String> = list(metric, "typed").iter().map(py_str).collect();
        for point in list(metric, "pts") {
            let [day, value] = row(point) else {
                continue;
            };
            let day = py_str(day);
            let typed = mine.contains(&day);
            if held.typed.contains(&day) && !typed {
                continue;
            }
            if typed {
                held.typed.insert(day.clone());
            }
            held.days.insert(day, value.clone());
        }
    }
}

/// The metrics held, each with its days in order
fn laid_metrics(metrics: IndexMap<String, Metric>) -> Value {
    let metrics = metrics.into_values().map(|held| {
        let mut out = held.fields;
        let mut days: Vec<(String, Value)> = held.days.into_iter().collect();
        days.sort_by(|a, b| a.0.cmp(&b.0));
        let points = days
            .into_iter()
            .map(|(day, value)| Value::Array(vec![Value::Str(day), value]));
        out.insert("pts", Value::Array(points.collect()));
        if !held.typed.is_empty() {
            let typed = held.typed.into_iter().map(Value::Str).collect();
            out.insert("typed", Value::Array(typed));
        }
        Value::Object(out)
    });
    Value::Array(metrics.collect())
}

/// Where an item stands among those held: by its time, and among the same time by when it came
type At = (Instant, i64);

/// Items held in order of their times, each found by what makes it one with another
struct Store<K> {
    items: BTreeMap<At, Value>,
    index: HashMap<K, Vec<At>>,
    /// The numbers of the next to come before all held and after all held
    front: i64,
    back: i64,
}

impl<K: Hash + Eq + Clone> Store<K> {
    fn new() -> Store<K> {
        Store {
            items: BTreeMap::new(),
            index: HashMap::new(),
            front: 0,
            back: 0,
        }
    }

    fn holds(&mut self, key: &K) -> bool {
        let Some(ids) = self.index.get_mut(key) else {
            return false;
        };
        while ids.last().is_some_and(|id| !self.items.contains_key(id)) {
            ids.pop();
        }
        !ids.is_empty()
    }

    /// Lays one list's items over or under those held: over, they take the place of any held that is one with them;
    /// under, those one with an item held are left out. Gives back where the ones taken in stand.
    fn lay(&mut self, list: Vec<(Instant, Vec<K>, Value)>, under: bool) -> Vec<At> {
        let list: Vec<_> = if under {
            list.into_iter()
                .filter(|(_, keys, _)| !keys.iter().any(|k| self.holds(k)))
                .collect()
        } else {
            for key in list.iter().flat_map(|(_, keys, _)| keys) {
                for id in self.index.remove(key).unwrap_or_default() {
                    self.items.remove(&id);
                }
            }
            list
        };
        let length = i64::try_from(list.len()).unwrap_or_default();
        let first = if under {
            self.front -= length;
            self.front
        } else {
            self.back += length;
            self.back - length
        };
        let mut taken = Vec::with_capacity(list.len());
        for ((time, keys, value), number) in list.into_iter().zip(first..) {
            let id = (time, number);
            for key in keys {
                self.index.entry(key).or_default().push(id.clone());
            }
            self.items.insert(id.clone(), value);
            taken.push(id);
        }
        taken
    }

    fn into_values(self) -> Vec<Value> {
        self.items.into_values().collect()
    }
}

/// What makes two workouts one
#[derive(Clone, PartialEq, Eq, Hash)]
enum Workout {
    Key(String),
    Start(bool, u64, String),
}

fn workout(x: Value) -> (Instant, Vec<Workout>, Value) {
    let start = Instant::of(start_of(&x));
    let (kind, at, said) = start.key();
    let mut keys = vec![Workout::Start(kind, at, said.to_owned())];
    if let Value::Object(x) = &x
        && let Some(key) = x.get("key").filter(|k| truthy(k))
    {
        keys.push(Workout::Key(py_str(key)));
    }
    (start, keys, x)
}

/// What makes two readings one where both lists have them: their minute, source and app
type Which = Option<(String, String, String)>;

/// A home reading's minute and values: two of one list with the same are one
type Reading = (i64, Vec<String>);

/// One list of readings as the summaries are laid together
struct Readings {
    /// Where the app is in a row
    app: usize,
    /// For a list read at home too: the fields from its time on that are its values
    home: Option<usize>,
    /// The list as the last summary to have it said it, while nothing is laid together
    said: Option<Value>,
    laid: Option<Store<Which>>,
    /// Of those laid: where each minute and values stand, which of them have more since the last tidying, and those
    /// with no time
    same: HashMap<Reading, Vec<At>>,
    more: HashSet<Reading>,
    timeless: Vec<At>,
}

impl Readings {
    fn new(app: usize, home: Option<usize>) -> Readings {
        Readings {
            app,
            home,
            said: None,
            laid: None,
            same: HashMap::new(),
            more: HashSet::new(),
            timeless: Vec::new(),
        }
    }

    fn some(&self) -> bool {
        match &self.laid {
            Some(laid) => !laid.items.is_empty(),
            None => self.said.as_ref().is_some_and(truthy),
        }
    }

    /// Takes the items of one list in, over or under those laid
    fn take(&mut self, list: Vec<Value>, under: bool) {
        let app = self.app;
        let items = list.into_iter().map(|r| {
            let which = {
                let r = row(&r);
                let named = r.get(app - 1).zip(r.get(app));
                named.map(|(source, app)| {
                    let minute = first(&text(r.first()), 16).to_owned();
                    (minute, py_str(source), py_str(app))
                })
            };
            let start = row(&r).first().cloned();
            let start = start.unwrap_or_else(|| Value::Str(String::new()));
            (Instant::of(Some(&start)), vec![which], r)
        });
        let items = items.collect();
        let laid = self.laid.get_or_insert_with(Store::new);
        let taken = laid.lay(items, under);
        let Some(fields) = self.home else {
            return;
        };
        for id in taken {
            let Instant::At(at) = id.0 else {
                self.timeless.push(id);
                continue;
            };
            let Some(reading) = laid.items.get(&id) else {
                continue;
            };
            let key = reading_key(row(reading), at, fields);
            let ids = self.same.entry(key.clone()).or_default();
            ids.push(id);
            if ids.len() > 1 {
                self.more.insert(key);
            }
        }
    }

    /// Takes what is said so far in among those laid
    fn lay_said(&mut self) {
        if self.laid.is_none() {
            let said = match self.said.take() {
                Some(Value::Array(said)) => said,
                _ => Vec::new(),
            };
            self.take(said, false);
        }
    }

    /// Of a list read at home: each minute's readings of the same values once, and none without a time
    fn tidy(&mut self) {
        let Some(fields) = self.home else {
            return;
        };
        if self.laid.is_none() {
            let said = match &self.said {
                Some(Value::Array(said)) => said.as_slice(),
                _ => &[],
            };
            let tidied = home_readings(said, fields);
            self.said = None;
            self.take(tidied, false);
        }
        let Some(laid) = self.laid.as_mut() else {
            return;
        };
        for id in self.timeless.drain(..) {
            laid.items.remove(&id);
        }
        for key in self.more.drain() {
            let Some(ids) = self.same.get_mut(&key) else {
                continue;
            };
            ids.retain(|id| laid.items.contains_key(id));
            ids.sort();
            for id in ids.drain(ids.len().min(1)..) {
                laid.items.remove(&id);
            }
        }
    }

    /// Lays one summary's list over or under what has come before; None where it has none
    fn lay(&mut self, list: Option<Value>, under: bool) {
        let new = list.as_ref().is_some_and(truthy);
        match (self.some(), new) {
            (true, true) => {
                self.lay_said();
                if let Some(Value::Array(list)) = list {
                    self.take(list, under);
                }
            }
            (true, false) if self.home.is_some() => self.tidy(),
            (false, true) if self.home.is_some() => {
                self.clear(list);
                self.tidy();
            }
            // under, what was there stays as it was said
            _ if under && (self.said.is_some() || self.laid.is_some()) => {}
            _ if list.is_some() => self.clear(list),
            _ => {}
        }
    }

    fn clear(&mut self, said: Option<Value>) {
        *self = Readings {
            said,
            ..Readings::new(self.app, self.home)
        };
    }

    fn value(self) -> Option<Value> {
        match self.laid {
            Some(laid) => Some(Value::Array(laid.into_values())),
            None => self.said,
        }
    }
}

/// `high` laid over `low`: its points win for a metric and day, but over a day typed in only another typed in, its
/// workouts for a key and then a start. Either may be none; None where both are.
pub fn merge(low: Option<Map>, high: Option<Map>) -> Option<Map> {
    stacked(low.into_iter().chain(high).collect())
}

/// Summaries laid over one another as [`merge`] lays two, the oldest first. All are read once, so that many are laid
/// together in the time their size takes.
pub fn stacked(layers: Vec<Map>) -> Option<Map> {
    let mut layers = layers.into_iter().filter(|m| !m.is_empty());
    let first = layers.next()?;
    laid_together(first, Vec::new(), layers.collect())
}

/// `base` with `under` laid under it, each in turn, and then `over` over it, each in turn; none of them empty
fn laid_together(base: Map, under: Vec<Map>, over: Vec<Map>) -> Option<Map> {
    if under.is_empty() && over.is_empty() {
        return Some(base);
    }
    let unders = under.len();
    // in the order they are laid
    let mut layers: Vec<Map> = Vec::with_capacity(1 + unders + over.len());
    layers.push(base);
    layers.extend(under);
    layers.extend(over);
    let mut held: Vec<[Option<Value>; GATHERED.len()]> = layers
        .iter_mut()
        .map(|layer| {
            GATHERED.map(|key| {
                layer
                    .get_mut(key)
                    .map(|v| std::mem::replace(v, Value::Null))
            })
        })
        .collect();
    let mut workouts: Store<Workout> = Store::new();
    let mut readings: Vec<(usize, &str, Readings)> = READINGS
        .iter()
        .map(|&(key, app)| {
            let home = HOME.iter().find(|h| h.0 == key).map(|h| h.1);
            let at = GATHERED.iter().position(|k| *k == key).unwrap_or_default();
            (at, key, Readings::new(app, home))
        })
        .collect();
    for (n, lists) in held.iter_mut().enumerate() {
        let under = (1..=unders).contains(&n);
        if let Some(Value::Array(list)) = lists.get_mut(1).and_then(Option::take) {
            workouts.lay(list.into_iter().map(workout).collect(), under);
        }
        for (at, _, readings) in &mut readings {
            let list = lists.get_mut(*at).and_then(Option::take);
            if n == 0 {
                readings.said = list;
            } else {
                readings.lay(list, under);
            }
        }
    }
    // from the one laid deepest to the one on top
    let order = || {
        let below = (1..=unders).rev();
        below
            .chain(std::iter::once(0))
            .chain(unders + 1..layers.len())
    };
    let mut metrics = IndexMap::new();
    let (mut ecgs, mut heights) = (Gathered::default(), Gathered::default());
    for n in order() {
        let Some(lists) = held.get_mut(n) else {
            continue;
        };
        if let Some(Value::Array(list)) = lists.get_mut(0).and_then(Option::take) {
            lay_metrics(&mut metrics, &list);
        }
        ecgs.take(lists.get_mut(2).and_then(Option::take));
        heights.take(lists.get_mut(3).and_then(Option::take));
    }
    let mut out = Map::new();
    let paired = if unders == 0 { 2 } else { unders + 1 };
    for (done, n) in order().enumerate() {
        for (key, value) in layers.get(n).into_iter().flat_map(Map::iter) {
            out.insert(key.clone(), value.clone());
        }
        if done + 1 == paired {
            out.insert("metrics", Value::Array(Vec::new()));
            out.insert("exercise", Value::Array(Vec::new()));
        }
    }
    out.insert("metrics", laid_metrics(metrics));
    out.insert("exercise", Value::Array(workouts.into_values()));
    if let Some(value) = ecgs.value(|all| Value::Array(ecg::merge(&all, &[]))) {
        out.insert("ecg", value);
    }
    if let Some(value) = heights.value(laid_heights) {
        out.insert("heights", value);
    }
    for (_, key, readings) in readings {
        if let Some(value) = readings.value() {
            out.insert(key, value);
        }
    }
    Some(out)
}

/// A list that is all of the summaries' items together, where any has some
#[derive(Default)]
struct Gathered {
    all: Vec<Value>,
    some: bool,
    said: Option<Value>,
}

impl Gathered {
    fn take(&mut self, list: Option<Value>) {
        let Some(list) = list else {
            return;
        };
        if truthy(&list) {
            self.some = true;
        }
        match list {
            Value::Array(list) if !list.is_empty() => self.all.extend(list),
            other => self.said = Some(other),
        }
    }

    fn value(self, laid: impl FnOnce(Vec<Value>) -> Value) -> Option<Value> {
        if self.some {
            Some(laid(self.all))
        } else {
            self.said
        }
    }
}

/// A height a day, the last said, by day
fn laid_heights(all: Vec<Value>) -> Value {
    let mut by_day: IndexMap<String, Value> = IndexMap::new();
    for height in all {
        if let Some(day) = row(&height).first() {
            by_day.insert(py_str(day), height);
        }
    }
    by_day.sort_keys();
    Value::Array(by_day.into_values().collect())
}

/// A home reading's minute and values, `said` fields from its time on
fn reading_key(r: &[Value], at: f64, said: usize) -> Reading {
    let minute = (at.trunc() as i64).div_euclid(60);
    let values = r.iter().take(said).skip(1).map(|v| {
        let v = match v {
            Value::Bool(b) => Some(f64::from(u8::from(*b))),
            Value::Int(n) => n.to_f64(),
            Value::Float(x) | Value::Decimal(x, _) => Some(*x),
            _ => None,
        };
        v.map_or_else(
            || "None".to_owned(),
            |v| (round_to(v, 1) + 0.0).to_bits().to_string(),
        )
    });
    (minute, values.collect())
}

/// A list of home readings, oldest first, each minute's readings of the same values once
fn home_readings(readings: &[Value], said: usize) -> Vec<Value> {
    let mut out: Vec<(f64, &Value)> = Vec::new();
    let mut seen = HashSet::new();
    for reading in readings {
        let r = row(reading);
        let Some(Instant::At(at)) = r.first().map(|t| Instant::of(Some(t))) else {
            continue;
        };
        if seen.insert(reading_key(r, at, said)) {
            out.push((at, reading));
        }
    }
    out.sort_by(|a, b| a.0.total_cmp(&b.0));
    out.into_iter().map(|(_, r)| r.clone()).collect()
}

// ---------------------------------------------------------------- reading the files

/// A file's object: Ok(None) where it holds another kind of value; Err where it can't be read
fn object_at(files: &dyn Attached, file: &FileRef) -> Result<Option<Map>, ()> {
    match value_at(files, file)? {
        Value::Object(map) => Ok(Some(map)),
        _ => Ok(None),
    }
}

/// A file's JSON, a byte order mark taken off; Err where it can't be read
pub(crate) fn value_at(files: &dyn Attached, file: &FileRef) -> Result<Value, ()> {
    let mut bytes = Vec::new();
    let mut reader = files.open(file).map_err(drop)?;
    reader.read_to_end(&mut bytes).map_err(drop)?;
    let text = std::str::from_utf8(&bytes).map_err(drop)?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    Ok(json::read(text, &options).map_err(drop)?.value)
}

/// The values left out for being of another kind
#[derive(Clone, Copy, Default)]
struct Left {
    values: usize,
    /// A dose is among them
    doses: bool,
}

/// How many doses a summary holds; what is no list of them is one
fn doses_in(summary: &Map) -> usize {
    match summary.get("med_doses") {
        None | Some(Value::Null) => 0,
        Some(Value::Array(doses)) => doses.len(),
        Some(_) => 1,
    }
}

/// Whether what a stored summary says of its doses is of the kinds a watch sends: reading it empties what isn't, or
/// keeps it as a text, which says something else
fn doses_whole(summary: &Map, edition: Edition) -> bool {
    let Some(Value::Array(doses)) = summary.get("med_doses") else {
        return true;
    };
    // a phone reads them on its own clock
    let clock = edition == Edition::Phone
        || matches!(summary.get("tz"), None | Some(Value::Null | Value::Str(_)));
    let whole = |dose: &Value| match dose {
        Value::Array(dose) => held::phone_dose(dose, true),
        // counted as left out
        _ => true,
    };
    doses.is_empty() || clock && doses.iter().all(whole)
}

/// A stored summary as it is read, the values of another kind left out and counted
fn as_read(value: Option<Map>, edition: Edition, left: &mut Left) -> Option<Map> {
    let value = value?;
    let sent = doses_in(&value);
    left.doses |= !doses_whole(&value, edition);
    let read = kinds::read(Part::Watch, Value::Object(value), edition, &mut left.values);
    let Some(Value::Object(mut map)) = read else {
        left.doses |= sent > 0;
        return None;
    };
    left.doses |= doses_in(&map) < sent;
    // a metric's point that is no day and value is left out
    if let Some(Value::Array(metrics)) = map.get_mut("metrics") {
        for metric in metrics {
            let Value::Object(metric) = metric else {
                continue;
            };
            if let Some(Value::Array(points)) = metric.get_mut("pts") {
                let had = points.len();
                points.retain(|p| row(p).len() == 2);
                left.values += had - points.len();
            }
        }
    }
    Some(map)
}

/// An import's summary typed in, each daily measure's days marked so
fn mark_typed(mut summary: Map) -> Map {
    if summary.is_empty() {
        return summary;
    }
    let mut metrics = match summary.get_mut("metrics") {
        Some(Value::Array(items)) => std::mem::take(items),
        _ => Vec::new(),
    };
    for metric in &mut metrics {
        let Value::Object(metric) = metric else {
            continue;
        };
        let days: BTreeSet<String> = list(metric, "pts")
            .iter()
            .filter_map(|p| row(p).first().map(py_str))
            .collect();
        let days = days.into_iter().map(Value::Str).collect();
        metric.insert("typed", Value::Array(days));
    }
    summary.insert("metrics", Value::Array(metrics));
    summary
}

/// The numbers of the imports' own files by their names, 0 for the legacy layer
fn numbers(names: &[Box<str>]) -> BTreeSet<i64> {
    let number = |name: &str| {
        if name == LEGACY {
            return Some(0);
        }
        let stem = name.strip_suffix(".json")?;
        let digits = !stem.is_empty() && stem.bytes().all(|b| b.is_ascii_digit());
        digits.then(|| stem.parse().ok()).flatten()
    };
    names.iter().filter_map(|n| number(n)).collect()
}

/// The numbers of the imports being saved, or whose save was cut short
fn saving(names: &[Box<str>]) -> BTreeSet<i64> {
    let number = |name: &str| {
        let n = name.strip_prefix(SAVING)?;
        let digits = (1..=18).contains(&n.len()) && n.bytes().all(|b| b.is_ascii_digit());
        digits.then(|| n.parse().ok()).flatten()
    };
    names.iter().filter_map(|n| number(n)).collect()
}

/// What a phone reads its watch data from
struct Phone<'a> {
    files: &'a dyn Attached,
    rows: &'a Rows,
    may_clear: bool,
    others: HashSet<i64>,
    target: FileRef,
    current: Option<&'a str>,
    left: Left,
}

impl Phone<'_> {
    fn undone(&self) -> BTreeSet<i64> {
        self.rows.import_undos.iter().map(|u| u.import_id).collect()
    }

    /// Of the imports with a file, those that are the profile's: on a phone that may have lost one, all but those
    /// being saved or undone
    fn live(&self, names: &[Box<str>]) -> BTreeSet<i64> {
        let mut ids = numbers(names);
        ids.remove(&0);
        let held: HashSet<i64> = self.rows.imports.iter().map(|i| i.id).collect();
        let live: BTreeSet<i64> = ids.iter().copied().filter(|i| held.contains(i)).collect();
        if live.len() < ids.len() && !self.may_clear {
            let (saving, undone) = (saving(names), self.undone());
            let kept = ids
                .into_iter()
                .filter(|i| !saving.contains(i) && !undone.contains(i));
            return live.into_iter().chain(kept).collect();
        }
        live
    }

    /// Of these numbers, those of imports whose row the database lost
    fn lost(&self, ids: impl Iterator<Item = i64>) -> BTreeSet<i64> {
        if self.may_clear {
            return BTreeSet::new();
        }
        let held: HashSet<i64> = self.rows.imports.iter().map(|i| i.id).collect();
        let undone = self.undone();
        ids.filter(|&i| {
            i > 0 && !held.contains(&i) && !undone.contains(&i) && !self.others.contains(&i)
        })
        .collect()
    }

    /// Whether one of these imports brought watch data, by what its job says
    fn brought(&self, ids: &BTreeSet<i64>) -> bool {
        self.rows.jobs.iter().any(|job| {
            let counts = match &job.summary {
                Some(Value::Object(summary)) => summary.get("counts"),
                _ => None,
            };
            let Some(Value::Object(counts)) = counts else {
                return false;
            };
            &*job.state == "done"
                && job.import_id.is_some_and(|i| ids.contains(&i))
                && COUNTS.iter().any(|k| counts.get(k).is_some_and(truthy))
        })
    }

    fn opened(&self, file: &FileRef) -> Option<Map> {
        object_at(self.files, file).ok().flatten()
    }

    /// `on` with these imports' own files merged in, those numbered over `top` laid over it and the rest under
    fn laid(
        &mut self,
        mut on: Option<Map>,
        ids: &BTreeSet<i64>,
        top: i64,
        bad: &mut BTreeSet<i64>,
    ) -> Option<Map> {
        let typed: HashSet<i64> = self
            .rows
            .imports
            .iter()
            .filter(|i| &*i.origin == TYPED_ORIGIN)
            .map(|i| i.id)
            .collect();
        let (mut under, mut over) = (Vec::new(), Vec::new());
        for &i in ids {
            let file = FileRef::WatchImport {
                import: (i != 0).then_some(i),
            };
            let Some(mut layer) = self.opened(&file) else {
                bad.insert(i);
                continue;
            };
            layer.remove(MADE_OF);
            if typed.contains(&i) {
                layer = mark_typed(layer);
            }
            let Some(layer) = as_read(Some(layer), Edition::Phone, &mut self.left) else {
                continue;
            };
            // nothing laid over or under an empty one is that one
            if on.as_ref().is_none_or(Map::is_empty) {
                on = Some(layer);
            } else if i > top {
                over.push(layer);
            } else {
                under.push(layer);
            }
        }
        under.retain(|m| !m.is_empty());
        over.retain(|m| !m.is_empty());
        laid_together(on?, under, over)
    }

    /// The imports' watch data merged as far as it can be read, and whether that is all they brought
    fn best(&mut self) -> (Option<Map>, bool) {
        let (names, listed) = match self.files.list(Listing::WatchImports) {
            Ok(names) => (names, true),
            Err(_) => (Vec::new(), false),
        };
        let mut files = numbers(&names);
        let mut theirs: BTreeSet<i64> = self.rows.imports.iter().map(|i| i.id).collect();
        theirs.insert(0);
        if !files.is_subset(&theirs) {
            theirs.extend(self.live(&names));
        }
        files.retain(|i| theirs.contains(i));
        let target = self.target.clone();
        let mut have = self.opened(&target);
        // the merged file may have doses that no import's own has any more, and a folder that isn't listed any
        self.left.doses |= !listed || have.is_none() && self.files.exists(&target);
        let mut of = have.as_mut().and_then(|have| have.remove(MADE_OF));
        let marked = names.iter().any(|n| {
            [STALE, SAVING, UNSAVED]
                .iter()
                .any(|mark| n.starts_with(mark))
        });
        if have.is_some() && matches!(of, None | Some(Value::Null)) && !marked {
            of = Some(Value::Array(files.iter().map(|&i| whole(i)).collect()));
        }
        let of: Option<BTreeSet<i64>> = match of {
            Some(Value::Array(items)) => items
                .iter()
                .map(|i| match i {
                    Value::Int(Int::Small(i)) => Some(*i),
                    _ => None,
                })
                .collect(),
            _ => None,
        };
        let of = of.filter(|of| {
            let lost = self.lost(of.difference(&theirs).copied());
            of.iter().all(|i| theirs.contains(i) || lost.contains(i))
        });
        if let (Some(have), Some(of)) = (&have, &of)
            && of.is_superset(&files)
        {
            return (Some(have.clone()), true);
        }
        let mut bad = BTreeSet::new();
        // from the imports' own files, unless the merged file has what one of them no longer does
        if of.as_ref().is_none_or(|of| of.is_subset(&files)) {
            let got = self.laid(None, &files, -1, &mut bad);
            if of.is_none() {
                let there =
                    self.current.is_some() || !names.is_empty() || self.files.exists(&self.target);
                let others: BTreeSet<i64> = theirs.difference(&files).copied().collect();
                let all = listed && bad.is_empty() && !(there && self.brought(&others));
                return (got, all);
            }
            if bad.is_empty() {
                return (got, true);
            }
            bad.clear();
        }
        // some of it is in the merged file alone
        let of = of.unwrap_or_default();
        let have = as_read(have, Edition::Phone, &mut self.left);
        let rest: BTreeSet<i64> = files.difference(&of).copied().collect();
        let top = of.iter().max().copied().unwrap_or(-1);
        let got = self.laid(have, &rest, top, &mut bad);
        (got, bad.is_empty())
    }
}

/// A server's file: none where there is none, an error where it is there and can't be read, and none, counted in
/// `left`, where it holds another kind of value
fn shown(files: &dyn Attached, file: &FileRef, left: &mut Left) -> Result<Option<Map>, LogicError> {
    if !files.exists(file) {
        return Ok(None);
    }
    let held = object_at(files, file).map_err(|()| LogicError::Unreadable(Table("watch_file")))?;
    left.values += usize::from(held.is_none());
    left.doses |= held.is_none();
    Ok(held)
}

/// The watch summary the Health tab reads. On a server a file that is there and can't be read is an error; the visit
/// summary and a share link's page go on without watch data then.
pub fn load(files: &WatchFiles<'_>, rows: &Rows, ctx: &Ctx<'_>) -> Result<Watch, LogicError> {
    let unread = |column| rows.unread.of("profiles", column) > 0;
    let Some(profile) = rows.profiles.first() else {
        return Ok(Watch {
            doses: ["id", "uid"].map(unread).contains(&true),
            ..Watch::default()
        });
    };
    let current = profile
        .watch_file
        .as_deref()
        .filter(|path| !path.is_empty());
    let held = current.map(|path| FileRef::WatchFile { path: path.into() });
    let attached = files.files;
    // the imports' merged file goes where the profile reads, unless a receiver's file is there
    let beside = held
        .as_ref()
        .is_some_and(|held| !attached.same(held, &FileRef::WatchOwn));
    let side = FileRef::WatchSide;
    let one = held.as_ref().is_some_and(|held| attached.same(held, &side));
    let mut left = Left::default();
    let (base, extra, lacks) = match ctx.edition {
        Edition::Server => {
            let base = match &held {
                Some(held) => shown(attached, held, &mut left)?,
                None => None,
            };
            let base = as_read(base, ctx.edition, &mut left);
            let extra = if one {
                None
            } else {
                shown(attached, &side, &mut left)?
            };
            (base, as_read(extra, ctx.edition, &mut left), false)
        }
        Edition::Phone => {
            let target = if beside {
                side.clone()
            } else {
                FileRef::WatchOwn
            };
            let mut phone = Phone {
                files: attached,
                rows,
                may_clear: files.may_clear,
                others: files.others.iter().copied().collect(),
                target: target.clone(),
                current,
                left: Left::default(),
            };
            let (best, mut all) = phone.best();
            left = phone.left;
            let mut read = |file: &FileRef, left: &mut Left| {
                let got = if attached.same(file, &target) {
                    best.clone()
                } else {
                    let got = object_at(attached, file);
                    let got = got.ok().flatten();
                    all = all && (got.is_some() || !attached.exists(file));
                    got
                };
                as_read(got, Edition::Phone, left)
            };
            let current = held.unwrap_or_else(|| target.clone());
            let base = read(&current, &mut left);
            let extra = if attached.same(&current, &side) {
                None
            } else {
                read(&side, &mut left)
            };
            (base, extra, !all)
        }
    };
    Ok(Watch {
        summary: merge(extra, base),
        left: left.values,
        lacks,
        // which file the profile reads isn't known
        doses: left.doses || unread("watch_file"),
    })
}
