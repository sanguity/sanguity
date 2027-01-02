//! The visit summary's lab results: every import's series of one name and unit put together, the results given in
//! words, and the out-of-range list and the trends made of them

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fmt;
use std::rc::Rc;

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Value, py_str, truthy};
use pycompat::text::{first, join_words, lower, strip, upper};
use pycompat::zone::Zone;

use super::{Moment, day_in, fmt_date, fmt_num, local_day, moment, object, said, stored, whole};
use crate::calc::ranges::{self, Config, Source};
use crate::calc::units;
use crate::error::{Limit, LogicError};
use crate::import::clinical::value_number_of;
use crate::labs::number::{Comparator, DecimalComma, bound_said, comparator};
use crate::labs::ranges::flagged_critical;
use crate::labs::series::{COPIED_MOST, own_unit};
use crate::snapshot::records::{Map, Records};

/// What a trend's change says from or to a value given as a bound
pub const NOT_WORKED_OUT: &str = "not worked out";
/// Of one test's results in words its reports expect otherwise, those said, and the most of each's words
const MAX_MISMATCHES: usize = 3;
const MAX_WORDS: usize = 200;

/// A result as the summary reads it
#[derive(Clone)]
pub struct Point {
    /// The time as the record gives it
    pub at: Value,
    /// The day it is on for the person reading, and the day as written
    pub day: String,
    pub written: String,
    /// The number, null where there is none
    pub value: Value,
    pub low: Value,
    pub high: Value,
    /// "H", "L", "A" or ""
    pub flag: String,
    /// The value as reported
    pub text: String,
    /// Whether the range is one from settings
    pub from_settings: bool,
    /// Which side of a one-sided range leaves its limit out, "<" or ">"
    pub edge: String,
    /// What was reported, where it is shown in another unit
    pub reported: Option<String>,
    /// Whether its lab called it critical
    pub critical: bool,
    /// Whether every one of its lab events was hidden by hand
    pub unlisted: bool,
    pub unit: Rc<str>,
    sources: Vec<Rc<str>>,
    when: Moment,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Point {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Point")
    }
}

impl Point {
    /// The imports it came from, each once
    pub fn source(&self) -> String {
        let all = self.sources.iter().map(|s| &**s).filter(|s| !s.is_empty());
        let once: IndexSet<&str> = all.collect();
        once.into_iter().collect::<Vec<_>>().join("; ")
    }

    pub fn value_text(&self) -> String {
        if self.text.is_empty() {
            number(&self.value).map_or_else(String::new, fmt_num)
        } else {
            self.text.clone()
        }
    }

    /// "High", "Low" or "Flagged" by the result's flag, or none
    pub fn out_of_range(&self) -> Option<&'static str> {
        flag_said(&self.flag)
    }

    /// Whether it was given as a bound, "<5", not as the value measured
    fn bound(&self) -> bool {
        comparator(&self.text) != Comparator::None
    }

    /// "0.7–1.3", "≤ 5"; "(settings)" after a range from settings
    pub fn range_text(&self) -> String {
        let words = range_words(&self.low, &self.high, &self.edge);
        if !words.is_empty() && self.from_settings {
            format!("{words} (settings)")
        } else {
            words
        }
    }

    /// The range it is judged against, in words with its source
    pub fn own_range(&self) -> [String; 2] {
        let words = range_words(&self.low, &self.high, &self.edge);
        let named = |what: &str, range: String| [what.to_owned(), range];
        match () {
            () if !words.is_empty() && self.from_settings => named("settings range", words),
            () if !words.is_empty() => named("report range", words),
            () if !self.flag.is_empty() => named("flagged on its report", words),
            () => named("no range given", words),
        }
    }
}

pub fn flag_said(flag: &str) -> Option<&'static str> {
    let flag = upper(flag);
    match flag.chars().next() {
        Some('H') => Some("High"),
        Some('L') => Some("Low"),
        Some(_) => Some("Flagged"),
        None => None,
    }
}

/// A range's limits in words, "" with neither; `edge` says which leaves its own limit out
pub fn range_words(low: &Value, high: &Value, edge: &str) -> String {
    match (number(low), number(high)) {
        (Some(lo), Some(hi)) => format!("{}–{}", stored(lo), stored(hi)),
        (None, Some(hi)) => {
            let sign = if edge.contains('<') { "<" } else { "≤" };
            format!("{sign} {}", stored(hi))
        }
        (Some(lo), None) => {
            let sign = if edge.contains('>') { ">" } else { "≥" };
            format!("{sign} {}", stored(lo))
        }
        (None, None) => String::new(),
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

fn numbered(value: Option<&Value>) -> Value {
    value
        .filter(|v| number(v).is_some())
        .cloned()
        .unwrap_or(Value::Null)
}

/// `str(value or "")`
fn text_of(value: Option<&Value>) -> String {
    value.filter(|v| truthy(v)).map_or_else(String::new, py_str)
}

fn value_number(text: &str) -> Option<f64> {
    value_number_of(text, DecimalComma::Unknown).map(|n| n.value)
}

/// A value reported with a unit of its own, "37 Cel", as its number, or as none where that isn't `v`
fn apart(text: String, v: &Value) -> String {
    let (Some(v), Some((value, _))) = (number(v), own_unit(&text)) else {
        return text;
    };
    if value_number(&text).is_some() {
        return text;
    }
    match value_number(value) {
        None => text,
        Some(n) if n == v => value.to_owned(),
        Some(_) if comparator(&text) != Comparator::None => text,
        Some(_) => String::new(),
    }
}

/// A result from its stored list; none for one on no day
fn point(
    stored_point: &crate::snapshot::records::Point,
    zone: &Zone,
    unit: &Rc<str>,
) -> Option<Point> {
    let Value::Array(p) = stored_point.clone().write() else {
        return None;
    };
    let at = p.first().cloned().unwrap_or(Value::Null);
    let written = day_in(&at)?;
    let day = local_day(&at, zone)?;
    let value = numbered(p.get(1));
    let (low, high) = (numbered(p.get(2)), numbered(p.get(3)));
    let text = strip(&text_of(p.get(5))).to_owned();
    let edge = text_of(p.get(7));
    let text = apart(text, &value);
    let flag = text_of(p.get(4));
    let read = ranges::read_flag(&flag, number(&value), &low, &high, &text, &edge);
    Some(Point {
        when: moment(&at, zone),
        at,
        day,
        written,
        value,
        low,
        high,
        flag: read.as_str().to_owned(),
        text,
        from_settings: false,
        edge,
        reported: None,
        critical: flagged_critical(&flag),
        unlisted: false,
        unit: Rc::clone(unit),
        sources: Vec::new(),
    })
}

/// A result's range, flag and its range's source by the one rule: its report's where it gives them, else the range
/// set in settings that fits it
fn judged(mut p: Point, own: &ranges::Matching<'_>) -> Point {
    let v = number(&p.value);
    let row = if v.is_none() || ranges::has_own(&p.low, &p.high, &p.flag) {
        None
    } else {
        own.on(pycompat::date::Date::parse(&p.day))
    };
    let judged = ranges::judge(v, &p.low, &p.high, &p.flag, &p.text, row, &p.edge);
    p.from_settings = judged.source == Source::Settings;
    if p.from_settings {
        p.edge.clear();
    }
    p.low = judged.lo;
    p.high = judged.hi;
    p.flag = judged.flag.as_str().to_owned();
    p
}

/// A limit with no more significant figures than it was given with, as a number
fn figured(value: &Value, a: f64, b: f64) -> Option<Value> {
    let Some(x) = number(value) else {
        return Some(Value::Null);
    };
    let y = x * a + b;
    if !y.is_finite() {
        return None;
    }
    let text = units::fmt(y, units::sig(&py_str(value)));
    text.parse().ok().map(Value::Float)
}

/// A result from `unit` into `to`, its value being value x a + b: its value, its text and its range, what was reported
/// kept as its "reported" text. None where a number would pass the largest there is.
pub fn convert(p: &Point, unit: &str, to: &str, a: f64, b: f64) -> Option<Point> {
    let mut q = p.clone();
    q.unit = to.into();
    if let Some(v) = number(&p.value) {
        let x = v * a + b;
        if !x.is_finite() {
            return None;
        }
        let shown = if p.text.is_empty() {
            fmt_num(v)
        } else {
            p.text.clone()
        };
        let was = p.reported.clone().filter(|r| !r.is_empty());
        let reported =
            was.unwrap_or_else(|| strip(&format!("{shown} {}", units::said(unit))).to_owned());
        q.value = Value::Float(x);
        if !p.text.is_empty() && value_number(&p.text).is_some() {
            // its bound as printed
            let figures = units::fmt(x, units::sig(&shown));
            q.text = format!("{}{figures}", bound_said(&p.text));
        }
        let now = format!("{} {}", q.value_text(), units::said(to));
        q.reported = (reported != strip(&now)).then_some(reported);
    }
    q.low = figured(&p.low, a, b)?;
    q.high = figured(&p.high, a, b)?;
    Some(q)
}

/// A lab in one unit
pub struct Unit {
    pub name: Rc<str>,
    pub unit: Rc<str>,
    pub points: Vec<Point>,
    /// The tests its results are of, as the records chart them
    pub tests: BTreeSet<String>,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Unit {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unit")
    }
}

/// Each lab by its name: its units, the one with the latest result first
pub type Series = IndexMap<Rc<str>, Vec<Unit>>;

/// Every series of every lab: each name's, then its other units'
pub fn each(series: &Series) -> impl Iterator<Item = &Unit> {
    series.values().flatten()
}

/// A result of a series while its copies are put together: with its "apart" mark, whether it is judged already, and
/// its test
struct Read {
    point: Point,
    apart: String,
    judged: bool,
    test: String,
}

/// One test whose reports expect other words than some results say: the newest of those, each with its day where it
/// says one, and how many more there are
struct Mismatch {
    label: String,
    results: Vec<(String, Option<String>)>,
    more: usize,
}

/// The latest of results (oldest first) up to today, else, with all of them dated ahead, the last
pub fn latest<'a, T>(results: &[&'a T], day: impl Fn(&T) -> &str, now: &str) -> Option<&'a T> {
    let up_to = results.iter().rev().find(|p| day(p) <= now);
    up_to.or_else(|| results.last()).copied()
}

fn labs(records: Option<&Records>) -> impl Iterator<Item = &crate::snapshot::records::Series> {
    let all = records.map_or(&[][..], |r| &r.labs);
    let watch = |s: &&crate::snapshot::records::Series| s.rest.get("watch").is_some_and(truthy);
    all.iter().filter(move |s| !s.name.is_empty() && !watch(s))
}

/// How many of these series with results have no name to be listed by
pub(super) fn nameless(series: &[crate::snapshot::records::Series]) -> usize {
    let told = |s: &crate::snapshot::records::Series| match s.rest.get("txt") {
        Some(Value::Array(txt)) => !txt.is_empty(),
        _ => false,
    };
    let unlisted = |s: &&crate::snapshot::records::Series| {
        s.name.is_empty() && (!s.points.is_empty() || told(s))
    };
    series.iter().filter(unlisted).count()
}

/// The label of each import, by its number as a text
struct Labels {
    said: HashMap<String, Rc<str>>,
}

impl Labels {
    fn of(records: Option<&Records>) -> Labels {
        let mut said = HashMap::new();
        if let Some(Value::Object(imports)) = records.and_then(|r| r.rest.get("imports")) {
            for (id, import) in imports.iter() {
                let Value::Object(import) = import else {
                    continue;
                };
                let label = text_of(import.get("label"));
                said.insert(id.as_str().to_owned(), label.into());
            }
        }
        Labels { said }
    }

    fn label(&self, import: Option<&Value>) -> Rc<str> {
        let id = import.map_or_else(|| "None".to_owned(), py_str);
        self.said.get(&id).cloned().unwrap_or_else(|| "".into())
    }
}

fn marks<'a>(series: &'a crate::snapshot::records::Series, key: &str) -> Option<&'a Map> {
    match series.rest.get(key) {
        Some(Value::Object(marks)) => Some(marks),
        _ => None,
    }
}

/// A value as two results' are compared: numbers of either kind that are equal are one
fn compared(value: &Value) -> String {
    match (value, number(value)) {
        (_, Some(x)) => format!("n{}", x + 0.0),
        (Value::Bool(b), None) => format!("n{}", u8::from(*b)),
        (other, None) => format!("{}:{}", matches!(other, Value::Str(_)), py_str(other)),
    }
}

/// A result's time as it is told from another's
fn moment_of(at: &Value) -> Cow<'_, str> {
    match at {
        Value::Str(at) => Cow::Borrowed(at),
        other => Cow::Owned(compared(other)),
    }
}

/// A series' results put together: two copies of one result are one, from both sources
fn one_each(pts: Vec<Read>) -> Vec<Read> {
    let mut kept: Vec<Read> = Vec::with_capacity(pts.len());
    let mut at: HashMap<[String; 8], usize> = HashMap::new();
    for read in pts {
        let p = &read.point;
        let key = [
            compared(&p.at),
            compared(&p.value),
            p.text.clone(),
            compared(&p.low),
            compared(&p.high),
            p.flag.clone(),
            p.edge.clone(),
            read.apart.clone(),
        ];
        match at.get(&key).copied().and_then(|k| kept.get_mut(k)) {
            None => {
                at.insert(key, kept.len());
                kept.push(read);
            }
            Some(Read { point: k, .. }) => {
                k.sources.extend(read.point.sources);
                k.critical = k.critical || read.point.critical;
                // on a lab day while any copy is
                k.unlisted = k.unlisted && read.point.unlisted;
            }
        }
    }
    kept
}

/// Every import's series of a name and unit put together, each result keeping its own range, then judged. A series in a
/// unit that converts exactly to its test's first series' is put in that one's unit first. `now`: today, where a result
/// dated after it isn't a unit's latest while it has another.
pub fn series(records: Option<&Records>, own: &Config, zone: &Zone, now: Option<&str>) -> Series {
    let labels = Labels::of(records);
    let mut by: IndexMap<(Rc<str>, Rc<str>), Vec<Read>> = IndexMap::new();
    for s in labs(records) {
        let name: Rc<str> = (&*s.name).into();
        let mut unit: Rc<str> = s.unit.as_deref().unwrap_or_default().into();
        let test = units::test_of(s);
        let (same, apart_of) = (marks(s, "same"), marks(s, "apart"));
        let unlisted = marks(s, "unlisted");
        let mut pts: Vec<(usize, Point)> = s
            .points
            .iter()
            .enumerate()
            .filter_map(|(n, p)| point(p, zone, &unit).map(|p| (n, p)))
            .collect();
        // one with no result on a day gives its name no place in the order
        if pts.is_empty() {
            continue;
        }
        // in its test's first series' unit, as the page charts it
        let mut converted = false;
        if let Some(Value::Array(join)) = s.rest.get("join")
            && let [Value::Str(to), factor] = join.as_slice()
            && let Some(a) = number(factor).filter(|&a| a.is_finite() && a > 0.0)
            && !to.is_empty()
        {
            // each judged in the unit it came in first, then converted with its range
            let rows = ranges::matching(own, &test, &unit);
            let moved: Option<Vec<_>> = pts
                .iter()
                .map(|(n, p)| {
                    let judged = judged(p.clone(), &rows);
                    convert(&judged, &unit, to, a, 0.0).map(|q| (*n, q))
                })
                .collect();
            if let Some(moved) = moved {
                pts = moved;
                unit = to.as_str().into();
                converted = true;
            }
        }
        let of = by.entry((Rc::clone(&name), unit)).or_default();
        for (n, mut p) in pts {
            let n = n.to_string();
            p.sources.push(labels.label(s.rest.get("imp")));
            if let Some(Value::Array(others)) = same.and_then(|m| m.get(&n)) {
                for other in others {
                    let Value::Object(other) = other else {
                        continue;
                    };
                    p.sources.push(labels.label(other.get("imp")));
                }
            }
            p.unlisted = unlisted.and_then(|m| m.get(&n)).is_some_and(truthy);
            let apart = compared(apart_of.and_then(|m| m.get(&n)).unwrap_or(&Value::Null));
            of.push(Read {
                point: p,
                apart,
                judged: converted,
                test: test.clone(),
            });
        }
    }
    let mut out = Series::new();
    for ((name, unit), mut pts) in by {
        let tests: BTreeSet<String> = pts.iter().map(|p| p.test.clone()).collect();
        // its day first: a date alone sorts among times with an offset
        pts.sort_by(|a, b| (&a.point.day, &a.point.when).cmp(&(&b.point.day, &b.point.when)));
        // the rows of settings that fit a test in a unit, found once
        let mut matched: HashMap<String, ranges::Matching<'_>> = HashMap::new();
        let mut points: Vec<Point> = one_each(pts)
            .into_iter()
            .map(
                |Read {
                     point,
                     judged: done,
                     test,
                     ..
                 }| {
                    if done {
                        return point;
                    }
                    let rows = matched
                        .entry(test)
                        .or_insert_with_key(|test| ranges::matching(own, test, &unit));
                    judged(point, rows)
                },
            )
            .collect();
        // at one time, a flagged result last
        points.sort_by_cached_key(|p| (p.day.clone(), p.when.instant(), !p.flag.is_empty()));
        out.entry(Rc::clone(&name)).or_default().push(Unit {
            name,
            unit,
            points,
            tests,
        });
    }
    // the latest result's unit first, one dated ahead after those up to today
    for units in out.values_mut() {
        let key = |u: &Unit| {
            let all: Vec<&Point> = u.points.iter().collect();
            let last = match now {
                Some(now) => latest(&all, |p| &p.day, now),
                None => all.last().copied(),
            };
            last.map(|p| {
                let up_to = now.is_none_or(|now| p.day.as_str() <= now);
                (up_to, p.day.clone(), p.when.clone())
            })
        };
        units.sort_by_cached_key(|u| std::cmp::Reverse(key(u)));
    }
    out
}

/// The names of the series that picks (key labs, labs picked for a summary) stand for: each pick's own, then its test's
/// in units that can't be converted to its chart's
pub fn picked<'a>(series: &'a Series, picks: &[&str]) -> Vec<&'a str> {
    let mut by_test: HashMap<&str, Vec<&str>> = HashMap::new();
    for (name, units) in series {
        for test in units.iter().flat_map(|u| &u.tests) {
            by_test.entry(test).or_default().push(name);
        }
    }
    let mut out: IndexSet<&str> = IndexSet::new();
    for &pick in picks {
        if let Some((name, _)) = series.get_key_value(pick) {
            out.insert(name);
        }
        out.extend(by_test.get(pick).into_iter().flatten().copied());
    }
    out.into_iter().collect()
}

// ---------------------------------------------------------------- results given in words

/// A result given in words, with the flag its own report gives it
#[derive(Clone)]
pub struct Word {
    pub at: Value,
    pub day: String,
    pub written: String,
    pub text: String,
    /// "" where its report flags it neither way
    pub flag: String,
    pub range: String,
    /// Whether it can't be told if its report flags it
    pub unknown: bool,
    /// Whether its report expects other words
    pub other: bool,
    pub range_unknown: bool,
    sources: IndexSet<Rc<str>>,
    when: Moment,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Word {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Word")
    }
}

impl Word {
    pub fn source(&self) -> String {
        let all = self.sources.iter().map(|s| &**s).filter(|s| !s.is_empty());
        all.collect::<Vec<_>>().join("; ")
    }
}

/// The results in words, which the series leave out: each name's oldest first; one from two imports (the same time and
/// words) once, with the flag either report gives it
pub fn words(records: Option<&Records>, zone: &Zone) -> IndexMap<Rc<str>, Vec<Word>> {
    let labels = Labels::of(records);
    let mut by: IndexMap<Rc<str>, IndexMap<(String, String), Word>> = IndexMap::new();
    for s in labs(records) {
        let Some(Value::Array(txt)) = s.rest.get("txt") else {
            continue;
        };
        let source = labels.label(s.rest.get("imp"));
        let flags = marks(s, "txtFlags");
        for (n, x) in txt.iter().enumerate() {
            let Value::Array(x) = x else { continue };
            let [at, value, ..] = x.as_slice() else {
                continue;
            };
            let text = join_words(&text_of(Some(value)));
            let (false, Some(written), Some(day)) =
                (text.is_empty(), day_in(at), local_day(at, zone))
            else {
                continue;
            };
            let mark = match flags.and_then(|m| m.get(&n.to_string())) {
                Some(Value::Object(mark)) => Some(mark),
                _ => None,
            };
            let said = |key: &str| mark.and_then(|m| m.get(key));
            let truly = |key: &str| said(key).is_some_and(truthy);
            let flag = text_of(said("flag"));
            let p = by
                .entry((&*s.name).into())
                .or_default()
                .entry((py_str(at), text.clone()))
                .or_insert_with(|| Word {
                    when: moment(at, zone),
                    at: at.clone(),
                    day,
                    written,
                    text,
                    flag: String::new(),
                    range: String::new(),
                    unknown: true,
                    other: false,
                    range_unknown: false,
                    sources: IndexSet::new(),
                });
            p.sources.insert(Rc::clone(&source));
            p.unknown = p.unknown && truly("unknown");
            p.other = p.other || truly("other");
            if !flag.is_empty() && p.flag.is_empty() {
                p.flag = flag;
                p.range = text_of(said("range"));
                p.range_unknown = truly("rangeUnknown");
            }
        }
    }
    by.into_iter()
        .map(|(name, all)| {
            let mut all: Vec<Word> = all.into_values().collect();
            // a copy with no range beside it hides nothing; a flag either gives still wins
            for p in &mut all {
                p.unknown = p.unknown || p.other && p.flag.is_empty();
            }
            all.sort_by_cached_key(|p| (p.day.clone(), p.when.instant(), !p.flag.is_empty()));
            (name, all)
        })
        .collect()
}

/// How many lab results there are since the "since" day, and in all
pub(super) fn counts(
    series: &Series,
    words: &IndexMap<Rc<str>, Vec<Word>>,
    period: &dyn Fn(&str) -> bool,
) -> Value {
    let numbers = || each(series).flat_map(|u| &u.points);
    let told = || words.values().flatten();
    let since =
        numbers().filter(|p| period(&p.day)).count() + told().filter(|p| period(&p.day)).count();
    Value::Object(object([
        ("since", whole(since)),
        ("all", whole(numbers().count() + told().count())),
    ]))
}

// ---------------------------------------------------------------- the sections

/// What tells a result from another: its time, unit, value and text. Borrowed, as a result in words is a test's in
/// every unit and its words may be long.
type Told<'a> = (Cow<'a, str>, &'a str, String, &'a str);

/// The results dated ahead of today, each once, by the label of their test
#[derive(Default)]
struct Ahead<'a> {
    by: IndexMap<String, HashSet<Told<'a>>>,
}

impl<'a> Ahead<'a> {
    fn point(&mut self, label: &str, p: &'a Point, now: &str) {
        if p.day.as_str() > now {
            let key = (moment_of(&p.at), &*p.unit, compared(&p.value), &*p.text);
            self.by.entry(label.to_owned()).or_default().insert(key);
        }
    }

    fn word(&mut self, label: &str, p: &'a Word, now: &str) {
        if p.day.as_str() > now {
            let key = (moment_of(&p.at), "", String::new(), &*p.text);
            self.by.entry(label.to_owned()).or_default().insert(key);
        }
    }

    /// `[[label, how many]]`, by label
    fn counted(self) -> Option<Value> {
        let mut all: Vec<(String, usize)> =
            self.by.into_iter().map(|(l, x)| (l, x.len())).collect();
        all.sort_by_cached_key(|x| lower(&x.0));
        let row = |(label, n): (String, usize)| Value::Array(vec![said(label), whole(n)]);
        (!all.is_empty()).then(|| Value::Array(all.into_iter().map(row).collect()))
    }
}

/// What the lab sections are made from
pub struct Period<'a> {
    pub series: &'a Series,
    pub words: &'a IndexMap<Rc<str>, Vec<Word>>,
    pub named: &'a dyn Fn(&str) -> String,
    pub since: &'a str,
    pub now: &'a str,
    pub format: &'a str,
}

impl Period<'_> {
    /// What is said under either table of what was not looked at: results dated ahead, and results in words that may
    /// be flagged or not
    pub fn unjudged(&self, out: &mut Map) {
        let (since, now) = (self.since, self.now);
        let mut ahead = Ahead::default();
        let mut names = Vec::new();
        let mut expected: Vec<Mismatch> = Vec::new();
        for s in each(self.series) {
            let label = (self.named)(&s.name);
            for p in &s.points {
                ahead.point(&label, p, now);
            }
        }
        // the latest result's day and time of each test in numbers, up to today
        let mut numbers: HashMap<&str, (&str, (bool, i64))> = HashMap::new();
        for s in each(self.series) {
            let up_to = s.points.iter().filter(|p| p.day.as_str() <= now);
            let Some(at) = up_to.map(|p| (p.day.as_str(), p.when.instant())).max() else {
                continue;
            };
            for name in s.tests.iter().map(String::as_str).chain([&*s.name]) {
                let held = numbers.entry(name).or_insert(at);
                *held = (*held).max(at);
            }
        }
        for (name, ps) in self.words {
            let label = (self.named)(name);
            for p in ps {
                ahead.word(&label, p, now);
            }
            if !ps.iter().any(|p| p.unknown && p.day.as_str() > since) {
                continue;
            }
            names.push(label.clone());
            let others: Vec<&Word> = ps
                .iter()
                .filter(|p| p.unknown && p.other && since < p.day.as_str() && p.day.as_str() <= now)
                .collect();
            let all: Vec<&Word> = ps.iter().collect();
            let (Some(q), Some(last)) = (others.last(), latest(&all, |p| &p.day, now)) else {
                continue;
            };
            // the newest of them, each with its day where there are several or a later result
            let at = (q.day.as_str(), q.when.instant());
            let later = (&q.day, &q.text) != (&last.day, &last.text)
                || numbers.get(&**name).is_some_and(|&held| held > at);
            let skipped = others.len().saturating_sub(MAX_MISMATCHES);
            let shown = others.iter().skip(skipped).map(|x| {
                let text = match x.text.chars().nth(MAX_WORDS) {
                    Some(_) => format!("{}…", first(&x.text, MAX_WORDS - 1)),
                    None => x.text.clone(),
                };
                (text, (later || others.len() > 1).then(|| x.day.clone()))
            });
            expected.push(Mismatch {
                label,
                results: shown.collect(),
                more: skipped,
            });
        }
        if let Some(ahead) = ahead.counted() {
            out.insert("ahead", ahead);
        }
        if names.is_empty() {
            return;
        }
        expected.sort_by_cached_key(|x| lower(&x.label));
        let mut all: Vec<String> = expected.iter().map(|x| x.label.clone()).collect();
        let first_ones: HashSet<&str> = all.iter().map(String::as_str).collect();
        let mut rest: Vec<String> = names
            .into_iter()
            .filter(|n| !first_ones.contains(n.as_str()))
            .collect();
        rest.sort_by_cached_key(|n| lower(n));
        all.extend(rest);
        let sentence = not_judged_said(&all, &expected, self.format);
        out.insert(
            "not_judged",
            Value::Array(all.into_iter().map(said).collect()),
        );
        if !expected.is_empty() {
            let rows = expected.into_iter().map(
                |Mismatch {
                     label,
                     results,
                     more,
                 }| {
                    let results = results.into_iter().map(|(text, day)| {
                        Value::Array(vec![said(text), day.map_or(Value::Null, said)])
                    });
                    Value::Array(vec![
                        said(label),
                        Value::Array(results.collect()),
                        whole(more),
                    ])
                },
            );
            out.insert("not_expected", Value::Array(rows.collect()));
        }
        out.insert("not_judged_said", said(sentence));
    }

    pub(super) fn out_of_range(&self, key_labs: &[&str], out: &mut Map) -> Result<(), LogicError> {
        let (since, now) = (self.since, self.now);
        let key_labs: HashSet<&str> = key_labs.iter().copied().collect();
        struct Row {
            key: bool,
            day: String,
            label: String,
            row: Map,
        }
        let row = |name: &str,
                   value: String,
                   unit: &str,
                   flag: Option<&str>,
                   range: String,
                   day: &str,
                   source: String,
                   flagged: usize,
                   of: usize| {
            let label = (self.named)(name);
            let key = key_labs.contains(name);
            let map = object([
                ("name", said(name)),
                ("label", said(label.clone())),
                ("value", said(value)),
                ("unit", said(unit)),
                ("flag", flag.map_or(Value::Null, said)),
                ("range", said(range)),
                ("date", said(day)),
                ("source", said(source)),
                ("out", whole(flagged)),
                ("of", whole(of)),
                ("key", Value::Bool(key)),
            ]);
            Row {
                key,
                day: day.to_owned(),
                label,
                row: map,
            }
        };
        let mut rows = Vec::new();
        // an import's name is said again on every row that came from it
        let mut copied = 0_usize;
        let mut source = |said: String| {
            copied = copied.saturating_add(said.len());
            if copied > COPIED_MOST {
                return Err(LogicError::TooMuch(Limit::Copies));
            }
            Ok(said)
        };
        // a lab in two units: each its own row
        for s in each(self.series) {
            let recent: Vec<&Point> = s.points.iter().filter(|p| p.day.as_str() > since).collect();
            let flagged: Vec<&Point> = recent
                .iter()
                .copied()
                .filter(|p| p.out_of_range().is_some())
                .collect();
            let Some(p) = latest(&flagged, |p| &p.day, now) else {
                continue;
            };
            let mut one = row(
                &s.name,
                p.value_text(),
                &s.unit,
                p.out_of_range(),
                p.range_text(),
                &p.day,
                source(p.source())?,
                flagged.len(),
                recent.len(),
            );
            if let Some(reported) = &p.reported {
                one.row.insert("reported", said(&**reported));
            }
            rows.push(one);
        }
        // in their own words, with the flag their report gives
        for (name, ps) in self.words {
            let recent: Vec<&Word> = ps.iter().filter(|p| p.day.as_str() > since).collect();
            let flagged: Vec<&Word> = recent
                .iter()
                .copied()
                .filter(|p| !p.flag.is_empty())
                .collect();
            let Some(p) = latest(&flagged, |p| &p.day, now) else {
                continue;
            };
            let mut one = row(
                name,
                p.text.clone(),
                "",
                flag_said(&p.flag),
                p.range.clone(),
                &p.day,
                source(p.source())?,
                flagged.len(),
                recent.len(),
            );
            one.row.insert("words", Value::Bool(true));
            if p.range_unknown {
                one.row.insert("range_unknown", Value::Bool(true));
            }
            rows.push(one);
        }
        rows.sort_by_cached_key(|r| lower(&r.label));
        // newest first (one dated ahead after them), the key labs before the rest
        rows.sort_by(|a, b| (b.day.as_str() <= now, &b.day).cmp(&(a.day.as_str() <= now, &a.day)));
        rows.sort_by_key(|r| !r.key);
        out.insert(
            "out_of_range",
            Value::Array(rows.into_iter().map(|r| Value::Object(r.row)).collect()),
        );
        // not judged: said with none out
        let numbers = || {
            each(self.series)
                .flat_map(|s| &s.points)
                .filter(|p| since < p.day.as_str() && p.day.as_str() <= now)
        };
        let bare = numbers()
            .filter(|p| p.low == Value::Null && p.high == Value::Null && p.flag.is_empty())
            .count();
        if bare > 0 {
            out.insert(
                "no_range",
                Value::Array(vec![whole(bare), whole(numbers().count())]),
            );
        }
        Ok(())
    }

    pub(super) fn trends(&self, names: &[&str], out: &mut Map) {
        let (since, now) = (self.since, self.now);
        let mut rows = Vec::new();
        let mut late = Ahead::default();
        for s in names.iter().filter_map(|&n| self.series.get(n)).flatten() {
            let label = (self.named)(&s.name);
            let before = s.points.iter().rfind(|p| p.day.as_str() <= since);
            // one dated ahead (a year typed wrong) is never Now
            let after: Vec<&Point> = s
                .points
                .iter()
                .filter(|p| since < p.day.as_str() && p.day.as_str() <= now)
                .collect();
            let then = before;
            let mut last = after.last().copied();
            // a newer result of the test in words is the Now, never an older number
            let tests: IndexSet<&str> = [&*s.name]
                .into_iter()
                .chain(s.tests.iter().map(String::as_str))
                .collect();
            let mut told: Vec<&Word> = tests
                .iter()
                .filter_map(|&t| self.words.get(t))
                .flatten()
                .filter(|p| p.day.as_str() > since)
                .collect();
            for p in &s.points {
                late.point(&label, p, now);
            }
            for p in &told {
                late.word(&label, p, now);
            }
            told.retain(|p| p.day.as_str() <= now);
            told.sort_by_cached_key(|p| (p.day.clone(), p.when.instant(), !p.flag.is_empty()));
            let numbers = after.len();
            if let (Some(word), Some(p)) = (told.last(), last)
                && (&word.day, word.when.instant()) > (&p.day, p.when.instant())
            {
                last = None;
            }
            let mut change = Value::Null;
            if let (Some(then), Some(last)) = (then, last)
                && let (Some(a), Some(b)) = (number(&then.value), number(&last.value))
            {
                // never from a value given as "<5" or ">90"
                change = if then.bound() || last.bound() {
                    said(NOT_WORKED_OUT)
                } else {
                    let change = b - a;
                    let sign = if change > 0.0 { "+" } else { "" };
                    let shown = if change.abs() < 1e-9 { 0.0 } else { change };
                    said(format!("{sign}{}", fmt_num(shown)))
                };
            }
            let mut line: Vec<&Point> = then.into_iter().chain(after.iter().copied()).collect();
            if line.len() < 2 {
                // too few since: the last few results, for some shape
                let up_to: Vec<&Point> =
                    s.points.iter().filter(|p| p.day.as_str() <= now).collect();
                let skipped = up_to.len().saturating_sub(6);
                line = up_to.into_iter().skip(skipped).collect();
            }
            let mut current = last.map_or(Value::Null, |p| {
                let mut cell = at_cell(p, None);
                cell.insert("range", said(p.range_text()));
                Value::Object(cell)
            });
            if let (None, Some(word)) = (last, told.last()) {
                current = Value::Object(object([
                    ("value", said(&*word.text)),
                    ("date", said(&*word.day)),
                    ("flag", flag_said(&word.flag).map_or(Value::Null, said)),
                    ("range", said(&*word.range)),
                    ("words", Value::Bool(true)),
                ]));
            }
            let spark = line.iter().filter(|p| number(&p.value).is_some()).map(|p| {
                Value::Array(vec![
                    said(&*p.day),
                    p.value.clone(),
                    p.out_of_range().map_or(Value::Null, said),
                    p.low.clone(),
                    p.high.clone(),
                    if p.from_settings {
                        said("settings")
                    } else {
                        Value::Null
                    },
                    said(p.value_text()),
                    said(&*p.edge),
                ])
            });
            let since_count = numbers + if last.is_some() { 0 } else { told.len() };
            rows.push(Value::Object(object([
                ("name", said(&*s.name)),
                ("label", said(label)),
                ("unit", said(&*s.unit)),
                (
                    "then",
                    then.map_or(Value::Null, |p| Value::Object(at_cell(p, Some(last)))),
                ),
                ("now", current),
                ("change", change),
                ("since", whole(since_count)),
                ("spark", Value::Array(spark.collect())),
            ])));
        }
        out.insert("trends", Value::Array(rows));
        if let Some(late) = late.counted() {
            out.insert("trends_ahead", late);
        }
    }
}

/// A trend's Then or Now: its value, day and flag in words; and, for a Then (`row`: the Now beside it, if any), the
/// range it is judged against where that isn't the row's
fn at_cell(p: &Point, row: Option<Option<&Point>>) -> Map {
    let mine = p.own_range();
    let other = row.is_some_and(|row| {
        let theirs = row.map_or_else(
            || ["no range given".to_owned(), String::new()],
            Point::own_range,
        );
        mine != theirs
    });
    let mut cell = object([
        ("value", said(p.value_text())),
        ("date", said(&*p.day)),
        ("flag", p.out_of_range().map_or(Value::Null, said)),
    ]);
    if other {
        cell.insert("own", Value::Array(mine.into_iter().map(said).collect()));
    }
    if let Some(reported) = &p.reported {
        cell.insert("reported", said(&**reported));
    }
    cell
}

/// The words for the tests with results in words that may be flagged or not
pub fn not_judged(names: &[String]) -> String {
    let more = match names.len().checked_sub(3) {
        Some(n) if n > 0 => format!(" and {} more", commas(n)),
        _ => String::new(),
    };
    let shown: Vec<&str> = names.iter().take(3).map(String::as_str).collect();
    format!(
        "{}{more}: given in words, not judged here",
        shown.join(", ")
    )
}

/// The sentence for them: every one whose report expects other words by name with its words, then the rest
fn not_judged_said(names: &[String], expected: &[Mismatch], format: &str) -> String {
    if expected.is_empty() {
        return format!("{}.", not_judged(names));
    }
    let mut parts: Vec<String> = expected
        .iter()
        .map(
            |Mismatch {
                 label,
                 results,
                 more,
             }| {
                let results: Vec<String> = results
                    .iter()
                    .map(|(text, day)| match day {
                        Some(day) => format!("{text} on {}", fmt_date(day, format)),
                        None => text.clone(),
                    })
                    .collect();
                let more = match more {
                    0 => String::new(),
                    &n => format!(" and {} more", commas(n)),
                };
                format!("{label}: {}{more}", results.join(", "))
            },
        )
        .collect();
    let rest = names.get(expected.len()..).unwrap_or_default();
    parts.extend(rest.iter().take(3).cloned());
    if rest.len() > 3 {
        parts.push(format!("and {} more", commas(rest.len() - 3)));
    }
    format!("Given in words, not judged here: {}.", parts.join("; "))
}

/// A count with its thousands marked, as Python's `{:,}` writes it
pub(super) fn commas(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::with_capacity(digits.len() * 4 / 3);
    for (at, c) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}
