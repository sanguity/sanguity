//! Results as the records the app loads, as 0.4.2's `csv_labs.build` shapes them: a hidden labitem for each result, one
//! event for each day, and the series. A stored time is text here: it is cut and compared, never read.
//! The results are kept as read, with each one's place among the events and series: an event, a detail or a series is
//! made from them when it is asked for, so the whole answer is never held.
//!
//! Every row is grouped and named in one pass over maps that keep their order, so the work grows with the rows.

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Int, Object, Value};
use pycompat::text::{first, join_words, lower, strip};

use super::names::LabNames;
use super::number::{Number, value_of as number};
use super::row::{LabResult, block, heap};
use crate::import::kinds::is_time;
use crate::import::limits::{DAY_BYTES, SERIES_BYTES};
use crate::import::{Budget, Node, RESULT_BYTES, Refusal, Stop};
use crate::keys::names::unit_plain;
use crate::keys::source::{
    Suffix, csv_key, csv_labday_id, loinc_series, name_unit_series, series_suffix,
};

/// The longest subtitle of a lab day, in characters
const DAY_SUB: usize = 160;

/// The results with repeats left out, and how many were
pub fn dedupe(mut r: Vec<LabResult>) -> (Vec<LabResult>, usize) {
    let read = r.len();
    let first_ones = firsts(&r);
    let mut first_ones = first_ones.into_iter();
    r.retain(|_| first_ones.next().unwrap_or_default());
    let gone = read - r.len();
    (r, gone)
}

/// Which rows are the first of what identifies a result, as its key has it: no file, row or column order. Nothing of a
/// row is copied: a test's name is brought to the key's form once for each way it is written, and stands as a number.
fn firsts(r: &[LabResult]) -> Vec<bool> {
    let mut written: HashMap<&str, usize> = HashMap::new();
    let mut tests: HashMap<String, usize> = HashMap::new();
    let mut seen = HashSet::new();
    r.iter()
        .map(|r| {
            let test = *written.entry(&r.test).or_insert_with(|| {
                let next = tests.len();
                *tests.entry(lower(&join_words(&r.test))).or_insert(next)
            });
            seen.insert((r.t.as_str(), test, strip(&r.reported), strip(&r.unit)))
        })
        .collect()
}

/// The source key of a result's labitem
pub fn labitem_key(r: &LabResult) -> String {
    csv_key(&r.t, &r.test, &r.reported, &r.unit)
}

/// A lab day's title, for `n` results
pub fn day_title(n: usize) -> String {
    let s = if n == 1 { "" } else { "s" };
    format!("{n} lab result{s}")
}

/// A lab day's subtitle: the orders joined, the most that fit as whole names, then "…" for the rest
pub fn day_sub(orders: &[&str]) -> String {
    let mut names = orders.iter().filter(|order| !order.is_empty()).peekable();
    let mut out: Vec<Cow<str>> = Vec::new();
    let mut size = 0;
    while let Some(name) = names.next() {
        let length = name.chars().count();
        let more = if names.peek().is_some() {
            ", …".chars().count()
        } else {
            0
        };
        if size + length + more > DAY_SUB {
            out.push(if out.is_empty() {
                Cow::Owned(cut(name, length))
            } else {
                Cow::Borrowed("…")
            });
            break;
        }
        out.push(Cow::Borrowed(name));
        size += length + 2;
    }
    out.join(", ")
}

/// A first name too long for the subtitle, cut at a word
fn cut(name: &str, length: usize) -> String {
    let head = first(name, DAY_SUB - 1);
    let at_a_word = length < DAY_SUB || name.chars().nth(DAY_SUB - 1) == Some(' ');
    let word = if at_a_word {
        head
    } else {
        head.rsplit_once(' ').map_or(head, |(before, _)| before)
    };
    let word = word.trim_end_matches([' ', ',']);
    let word = if word.is_empty() { head } else { word };
    format!("{word}…")
}

/// The texts of one part of the answer, each as often as the answer holds it
fn count_texts<'a>(b: &mut Budget, texts: impl IntoIterator<Item = &'a str>) -> Result<(), Stop> {
    for text in texts {
        b.answer(block(text.len()))?;
    }
    Ok(())
}

fn said(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

/// A place among the results, or a count of them
fn small(n: usize) -> Result<u32, Stop> {
    u32::try_from(n).map_err(|_| Refusal::OverLimit.into())
}

fn at(r: &[LabResult], i: u32) -> Option<&LabResult> {
    r.get(usize::try_from(i).ok()?)
}

/// What an event is of. Its id is its place in the order added, from 1.
#[derive(Clone, Copy, PartialEq)]
enum Added {
    /// The hidden labitem of the result at this place
    Result(u32),
    /// The day whose labitems are this many, added just before it
    Day(u32),
}

/// An event of `every` key, then those of `extra` it has
fn event<const N: usize>(
    id: usize,
    (t, kind, title, sub): (&str, &str, &str, &str),
    extra: [(&'static str, Option<Value>); N],
) -> Value {
    let every = [
        ("id", count(id)),
        ("t", said(t)),
        ("k", said(kind)),
        ("title", said(title)),
        ("sub", said(sub)),
    ];
    let extras = extra.iter().filter(|(_, v)| v.is_some()).count();
    let mut event = Object::with_capacity(every.len() + extras);
    let extra = extra.into_iter().filter_map(|(k, v)| Some((k, v?)));
    event.extend(every.into_iter().chain(extra));
    Value::Object(event)
}

/// What a result's event and detail say that isn't a field of the result
struct Item<'a> {
    r: &'a LabResult,
    collected: String,
    line: Cow<'a, str>,
    key: String,
}

impl<'a> Item<'a> {
    fn new(r: &'a LabResult, sub: &'a str) -> Item<'a> {
        let panel = if r.panel == r.test { "" } else { &r.panel };
        let line = match (panel, r.lab.as_str()) {
            ("", "") => Cow::Borrowed(sub),
            (one, "") | ("", one) => Cow::Borrowed(one),
            (panel, lab) => Cow::Owned(format!("{panel} · {lab}")),
        };
        Item {
            r,
            collected: shown(&r.t),
            line,
            key: labitem_key(r),
        }
    }

    fn count(&self, source: &str, b: &mut Budget) -> Result<(), Stop> {
        let r = self.r;
        let row = [&r.test, &r.reported, &r.unit, &r.range, &r.kept];
        count_texts(b, row.map(String::as_str))?;
        count_texts(b, (!r.lab.is_empty()).then_some(r.lab.as_str()))?;
        let detail = [order(r), &r.test, &self.collected, source];
        count_texts(b, detail)?;
        count_texts(b, [self.key.as_str(), &r.t, &r.test, &self.line])
    }

    fn event(&self, id: usize) -> Value {
        let r = self.r;
        let extra = [
            ("key", Some(said(&self.key))),
            ("abn", (!r.flag.is_empty()).then(|| count(1))),
            ("hidden", Some(count(1))),
        ];
        event(id, (&r.t, "labitem", &r.test, &self.line), extra)
    }
}

fn detail(r: &LabResult, source: &str) -> Value {
    let row = [&r.test, &r.reported, &r.unit, &r.range, &r.kept];
    let row = Value::Array(row.map(|s| said(s)).into());
    let lab = match r.lab.as_str() {
        "" => Value::Null,
        lab => said(lab),
    };
    Value::Object(Object::from([
        ("type", said("result")),
        ("order", said(order(r))),
        ("name", said(&r.test)),
        ("collected", said(&shown(&r.t))),
        ("lab", lab),
        ("dx", Value::Array(Vec::new())),
        ("rows", Value::Array(vec![row])),
        ("report", Value::Array(Vec::new())),
        ("comments", Value::Array(Vec::new())),
        ("src", said(source)),
    ]))
}

/// What a day's event says of its results
struct Day<'a> {
    /// The time of the earliest
    t: &'a str,
    title: String,
    sub: String,
    key: String,
    flagged: usize,
}

impl<'a> Day<'a> {
    fn new(earliest: &'a LabResult, rows: impl Iterator<Item = &'a LabResult> + Clone) -> Day<'a> {
        let orders: BTreeSet<&str> = rows.clone().map(order).collect();
        Day {
            t: &earliest.t,
            title: day_title(rows.clone().count()),
            sub: day_sub(&orders.into_iter().collect::<Vec<_>>()),
            key: csv_labday_id(first(&earliest.t, 10)),
            flagged: rows.filter(|r| !r.flag.is_empty()).count(),
        }
    }

    fn count(&self, source: &str, b: &mut Budget) -> Result<(), Stop> {
        count_texts(b, [self.key.as_str(), source])?;
        count_texts(b, [self.t, &self.title, &self.sub])
    }

    fn event(&self, id: usize, source: &str) -> Value {
        let extra = [
            ("key", Some(said(&self.key))),
            ("abn", (self.flagged > 0).then(|| count(self.flagged))),
            ("src", (!source.is_empty()).then(|| said(source))),
        ];
        event(id, (self.t, "lab", &self.title, &self.sub), extra)
    }
}

/// What a result was ordered as: its panel, or itself
fn order(r: &LabResult) -> &str {
    if r.panel.is_empty() {
        &r.test
    } else {
        &r.panel
    }
}

/// A time as a detail shows it: the day alone for the noon a date alone is given
fn shown(t: &str) -> String {
    if t.chars().count() == 19 && t.ends_with("T12:00:00") {
        first(t, 10).to_owned()
    } else {
        first(t, 16).replace('T', " ")
    }
}

/// One hidden labitem for each result, so each has a stable key, and one lab event for each day: what each is, in the
/// order added
fn events(r: &[LabResult], source: &str, sub: &str, b: &mut Budget) -> Result<Vec<Added>, Stop> {
    // each order and test in lower case once, however many rows have it
    let mut lowered: HashMap<&str, String> = HashMap::new();
    for r in r {
        for name in [order(r), &r.test] {
            lowered.entry(name).or_insert_with(|| lower(name));
        }
    }
    let mut sorted = Vec::with_capacity(r.len());
    for (i, r) in r.iter().enumerate() {
        sorted.push((small(i)?, r));
    }
    sorted.sort_by_cached_key(|&(_, r)| {
        let of = |name| lowered.get(name).map(String::as_str);
        (r.t.as_str(), of(order(r)), of(&r.test))
    });
    let mut added = Vec::with_capacity(r.len());
    for day in sorted.chunk_by(|a, b| first(&a.1.t, 10) == first(&b.1.t, 10)) {
        let Some(&(_, earliest)) = day.first() else {
            continue;
        };
        b.answer(DAY_BYTES)?;
        for &(i, r) in day {
            b.answer(RESULT_BYTES)?;
            Item::new(r, sub).count(source, b)?;
            added.push(Added::Result(i));
        }
        Day::new(earliest, day.iter().map(|&(_, r)| r)).count(source, b)?;
        added.push(Added::Day(small(day.len())?));
    }
    Ok(added)
}

/// One test in the units it comes in: the series' name before a unit is added, and how often each unit has a number
struct Base<'a> {
    name: String,
    units: IndexMap<Cow<'a, str>, usize>,
}

impl Base<'_> {
    /// The unit most of its numbers are in; of equals, the one met first
    fn main(&self) -> Option<&str> {
        let mut most: Option<(&str, usize)> = None;
        for (unit, &n) in &self.units {
            if most.is_none_or(|(_, held)| n > held) {
                most = Some((unit, n));
            }
        }
        most.map(|(unit, _)| unit)
    }

    /// The name of its series for a result in `unit`: with the unit added where numbers come in it and it isn't the
    /// main one
    fn series(&self, main: Option<&str>, unit: &str) -> Cow<'_, str> {
        if main == Some(unit) || !self.units.contains_key(unit) {
            return Cow::Borrowed(&self.name);
        }
        let unit = if unit.is_empty() { "no unit" } else { unit };
        Cow::Owned(format!("{} ({unit})", self.name))
    }
}

#[derive(Default)]
struct Series<'a> {
    unit: &'a str,
    pts: Vec<u32>,
    txt: Vec<u32>,
    panels: IndexMap<&'a str, usize>,
    codes: IndexMap<&'a str, usize>,
}

/// The most counted; of equals, the one met first
fn commonest<'a>(counts: &IndexMap<&'a str, usize>) -> Option<&'a str> {
    let mut most: Option<(&str, usize)> = None;
    for (&what, &n) in counts {
        if most.is_none_or(|(_, held)| n > held) {
            most = Some((what, n));
        }
    }
    most.map(|(what, _)| what)
}

/// The results in their series, by name. A test is its name, its code and what its panel says it was measured in.
fn grouped<'a>(r: &'a [LabResult], n: &LabNames) -> Result<IndexMap<String, Series<'a>>, Stop> {
    let mut tests: HashMap<(&str, &str, String), usize> = HashMap::new();
    let mut bases: IndexMap<String, Base> = IndexMap::new();
    let rows: Vec<(&LabResult, usize, String)> = r
        .iter()
        .map(|r| {
            let panels = [r.panel.as_str()];
            let specimen = n.specimen_said(&r.test, &panels, None);
            let test = (r.test.as_str(), strip(&r.loinc), specimen);
            let base = *tests.entry(test).or_insert_with(|| {
                let name = n.series(&r.test, &r.loinc, &panels, None);
                let entry = bases.entry(name);
                let at = entry.index();
                entry.or_insert_with_key(|name| Base {
                    name: name.clone(),
                    units: IndexMap::new(),
                });
                at
            });
            (r, base, unit_plain(&r.unit))
        })
        .collect();
    for (r, base, unit) in &rows {
        if r.x.is_some()
            && let Some((_, base)) = bases.get_index_mut(*base)
        {
            *base.units.entry(Cow::Owned(unit.clone())).or_default() += 1;
        }
    }
    let mains: Vec<Option<&str>> = bases.values().map(Base::main).collect();

    let mut series: IndexMap<String, Series> = IndexMap::new();
    let mut of_row = vec![0; rows.len()];
    // numbers first: a series takes its unit from the first of them
    for numbers in [true, false] {
        for (i, ((r, base, unit), of)) in rows.iter().zip(&mut of_row).enumerate() {
            if r.x.is_some() != numbers {
                continue;
            }
            let (Some((_, base)), Some(main)) = (bases.get_index(*base), mains.get(*base)) else {
                continue;
            };
            let name = base.series(*main, unit);
            let at = series.get_index_of(name.as_ref()).unwrap_or_else(|| {
                let new = Series {
                    unit: &r.unit,
                    ..Series::default()
                };
                series.insert_full(name.into_owned(), new).0
            });
            *of = at;
            if let Some((_, series)) = series.get_index_mut(at) {
                if numbers {
                    series.pts.push(small(i)?);
                } else {
                    series.txt.push(small(i)?);
                }
                *series.panels.entry(&r.panel).or_default() += 1;
            }
        }
    }
    // codes in the results' own order, numbers and text together
    for (&(r, _, _), &at) in rows.iter().zip(&of_row) {
        if !r.loinc.is_empty()
            && let Some((_, series)) = series.get_index_mut(at)
        {
            *series.codes.entry(&r.loinc).or_default() += 1;
        }
    }
    Ok(series)
}

/// A series before its key is known to be its own
struct Keyed<'a> {
    name: String,
    key: String,
    series: Series<'a>,
}

/// The series with keys, no two the same
fn keyed<'a>(series: IndexMap<String, Series<'a>>, n: &LabNames) -> Vec<Keyed<'a>> {
    let mut out: Vec<Keyed> = series
        .into_iter()
        .map(|(name, series)| {
            // a series without a code in the file takes the list's
            let code = commonest(&series.codes).or_else(|| n.loinc_of(&name));
            let key = code
                .and_then(loinc_series)
                .unwrap_or_else(|| name_unit_series("csv", &name, series.unit));
            Keyed { name, key, series }
        })
        .collect();
    // one code in several units: each gets its unit
    let mut shared: HashMap<&str, (usize, HashSet<&str>)> = HashMap::new();
    for s in &out {
        let (n, units) = shared.entry(&s.key).or_default();
        *n += 1;
        units.insert(s.series.unit);
    }
    let apart: Vec<bool> = out
        .iter()
        .map(|s| {
            let group = shared.get(s.key.as_str());
            group.is_some_and(|(n, units)| *n > 1 && units.len() > 1)
        })
        .collect();
    for (s, apart) in out.iter_mut().zip(apart) {
        if apart {
            s.key += &series_suffix(Suffix::NameAsIs, Some(s.series.unit), None);
        }
    }
    // still shared: a name is one series', so that ends it
    let mut seen: HashMap<&str, usize> = HashMap::new();
    for s in &out {
        *seen.entry(&s.key).or_default() += 1;
    }
    let named: Vec<bool> = out
        .iter()
        .map(|s| seen.get(s.key.as_str()).is_some_and(|&n| n > 1))
        .collect();
    for (s, named) in out.iter_mut().zip(named) {
        if named {
            s.key += &series_suffix(Suffix::NameAsIs, None, Some(&s.name));
        }
    }
    out
}

/// A limit of a point
fn limit(x: Option<Number>) -> Value {
    x.map_or(Value::Null, number)
}

fn point(r: &LabResult, source: &str) -> Value {
    let mut point = Vec::with_capacity(8);
    point.extend([
        said(&r.t),
        limit(r.x),
        limit(r.lo),
        limit(r.hi),
        said(&r.kept),
        said(&r.reported),
        said(source),
    ]);
    if r.edge.sign() != "" {
        point.push(said(r.edge.sign()));
    }
    Value::Array(point)
}

fn text_point(r: &LabResult) -> Value {
    Value::Array(vec![said(&r.t), said(&r.reported)])
}

/// A series as the answer has it: its texts, and its results' places in the order its points are listed
#[derive(PartialEq)]
struct Line {
    name: String,
    key: String,
    unit: String,
    panel: String,
    pts: Vec<u32>,
    txt: Vec<u32>,
}

fn line(r: &[LabResult], source: &str, s: Keyed, b: &mut Budget) -> Result<Line, Stop> {
    let Keyed {
        name,
        key,
        mut series,
    } = s;
    b.answer(SERIES_BYTES)?;
    let of = |i| at(r, i).map(|r| (r.t.as_str(), r.x.map(|x| x.value), &r.reported));
    series.pts.sort_by(|&a, &b| {
        let (a, b) = (of(a), of(b));
        let time = a.map(|a| a.0).cmp(&b.map(|b| b.0));
        let value = a.and_then(|a| a.1).partial_cmp(&b.and_then(|b| b.1));
        time.then(value.unwrap_or(std::cmp::Ordering::Equal))
    });
    series.txt.sort_by(|&a, &b| {
        let (a, b) = (of(a), of(b));
        a.map(|a| (a.0, a.2)).cmp(&b.map(|b| (b.0, b.2)))
    });
    for r in series.pts.iter().filter_map(|&i| at(r, i)) {
        let texts = [&r.t, &r.kept, &r.reported].map(String::as_str);
        count_texts(b, texts.into_iter().chain([source]))?;
        count_texts(b, Some(r.edge.sign()).filter(|sign| !sign.is_empty()))?;
    }
    for r in series.txt.iter().filter_map(|&i| at(r, i)) {
        count_texts(b, [r.t.as_str(), &r.reported])?;
    }
    let panel = commonest(&series.panels).unwrap_or_default();
    count_texts(b, [name.as_str(), &key, series.unit, panel])?;
    Ok(Line {
        name,
        key,
        unit: series.unit.to_owned(),
        panel: panel.to_owned(),
        pts: series.pts,
        txt: series.txt,
    })
}

/// A lab spreadsheet's data: the results as read, and what says which event, detail and series each is in. An event, a
/// detail, a point or a series is made when it is asked for.
#[derive(Default, PartialEq)]
pub struct LabData {
    results: Vec<LabResult>,
    source: String,
    sub: String,
    /// What each event is of: the one of id `n` at `n - 1`
    added: Vec<Added>,
    /// The places in `added`, in the events' order
    order: Vec<u32>,
    series: Vec<Line>,
}

/// Counts, no text
impl fmt::Debug for LabData {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Labs")
            .field("results", &self.results.len())
            .field("events", &self.added.len())
            .field("series", &self.series.len())
            .finish()
    }
}

/// A list of `items`, each made by `make` when it is its turn
fn list<'a, T: 'a>(
    items: impl ExactSizeIterator<Item = T> + 'a,
    make: impl Fn(T) -> Node<'a> + 'a,
) -> Node<'a> {
    Node::List(Box::new(items.map(make)))
}

fn map<'a, const N: usize>(entries: [(&'static str, Node<'a>); N]) -> Node<'a> {
    let entries = entries.into_iter().map(|(k, v)| (Cow::Borrowed(k), v));
    Node::Map(Box::new(entries))
}

fn owned<'a>(value: Value) -> Node<'a> {
    Node::Value(Cow::Owned(value))
}

impl LabData {
    fn result(&self, i: u32) -> Option<&LabResult> {
        at(&self.results, i)
    }

    /// The results of the day added at `place`, which has `n`
    fn day(&self, place: usize, n: u32) -> impl Iterator<Item = &LabResult> + Clone {
        let n = usize::try_from(n).unwrap_or_default();
        let before = self.added.get(place.saturating_sub(n)..place);
        before
            .unwrap_or_default()
            .iter()
            .filter_map(|&added| match added {
                Added::Result(i) => self.result(i),
                Added::Day(_) => None,
            })
    }

    /// The time of the event added at `place`
    fn time(&self, place: u32) -> Option<&str> {
        let place = usize::try_from(place).ok()?;
        let r = match *self.added.get(place)? {
            Added::Result(i) => self.result(i),
            Added::Day(n) => self.day(place, n).next(),
        };
        r.map(|r| r.t.as_str())
    }

    fn event_at(&self, place: usize) -> Option<Value> {
        let id = place.saturating_add(1);
        match *self.added.get(place)? {
            Added::Result(i) => Some(Item::new(self.result(i)?, &self.sub).event(id)),
            Added::Day(n) => {
                let rows = self.day(place, n);
                let day = Day::new(rows.clone().next()?, rows);
                Some(day.event(id, &self.source))
            }
        }
    }

    fn detail_at(&self, place: usize) -> Option<Value> {
        match *self.added.get(place)? {
            Added::Result(i) => Some(detail(self.result(i)?, &self.source)),
            Added::Day(n) => {
                let first = place.checked_sub(usize::try_from(n).ok()?)?;
                let ids = (first..place).map(|p| count(p.saturating_add(1)));
                Some(Value::Object(Object::from([
                    ("type", said("labday")),
                    ("ids", Value::Array(ids.collect())),
                ])))
            }
        }
    }

    /// What the results take of [`Budget::hold`]: their list's room and their texts; public for the tests
    #[doc(hidden)]
    pub fn results_bytes(&self) -> usize {
        let list = self
            .results
            .capacity()
            .saturating_mul(size_of::<LabResult>());
        self.results
            .iter()
            .map(heap)
            .fold(list, usize::saturating_add)
    }

    /// The events, in their order
    pub fn events(&self) -> impl ExactSizeIterator<Item = Value> + '_ {
        self.order.iter().map(|&place| {
            let place = usize::try_from(place).unwrap_or(usize::MAX);
            self.event_at(place).unwrap_or(Value::Null)
        })
    }

    /// Each event's id and detail, in the order of the ids
    pub fn details(&self) -> impl ExactSizeIterator<Item = (usize, Value)> + '_ {
        (0..self.added.len()).map(|place| {
            let detail = self.detail_at(place).unwrap_or(Value::Null);
            (place.saturating_add(1), detail)
        })
    }

    /// The detail of the event `id`
    pub fn detail(&self, id: usize) -> Option<Value> {
        self.detail_at(id.checked_sub(1)?)
    }

    /// Whether no text it is made of is over `most` bytes, every number is finite and every time is one. A text of the
    /// answer is one of these, a part of one, two of them joined, or short; a time of the answer is a result's.
    pub(crate) fn plain(&self, most: usize) -> bool {
        let short = |s: &String| s.len() <= most;
        let finite = |x: Option<Number>| x.is_none_or(|x| x.value.is_finite());
        let results = self.results.iter().all(|r| {
            let texts = [
                &r.t,
                &r.test,
                &r.reported,
                &r.unit,
                &r.range,
                &r.kept,
                &r.panel,
                &r.lab,
            ];
            texts.into_iter().all(short)
                && [r.x, r.lo, r.hi].into_iter().all(finite)
                && is_time(&r.t)
        });
        let series = self
            .series
            .iter()
            .all(|s| [&s.name, &s.key, &s.unit, &s.panel].into_iter().all(short));
        results && series && short(&self.source) && short(&self.sub)
    }

    /// Each event's title and key, in the order added; a day's title is short and isn't given
    pub(crate) fn event_names(&self) -> impl Iterator<Item = (&str, String)> {
        self.added.iter().enumerate().filter_map(|(place, &added)| {
            Some(match added {
                Added::Result(i) => {
                    let r = self.result(i)?;
                    (r.test.as_str(), labitem_key(r))
                }
                Added::Day(n) => {
                    let earliest = self.day(place, n).next()?;
                    ("", csv_labday_id(first(&earliest.t, 10)))
                }
            })
        })
    }

    /// Each series' name, key and unit
    pub(crate) fn series_names(&self) -> impl Iterator<Item = (&str, &str, &str)> {
        let series = self.series.iter();
        series.map(|s| (s.name.as_str(), s.key.as_str(), s.unit.as_str()))
    }

    /// The series, in their order, each with its points still to be made
    pub(crate) fn series_nodes(&self) -> impl Iterator<Item = Node<'_>> {
        self.series.iter().map(|line| self.line_node(line))
    }

    /// The series, in their order, each whole
    pub fn series(&self) -> impl ExactSizeIterator<Item = Value> + '_ {
        self.series
            .iter()
            .map(|line| self.line_node(line).into_value())
    }

    /// For each result, in the order given, the place of its series in [`series`](LabData::series)
    pub fn series_of(&self) -> Vec<usize> {
        let mut out = vec![0; self.results.len()];
        for (at, line) in self.series.iter().enumerate() {
            for &i in line.pts.iter().chain(&line.txt) {
                if let Some(of) = usize::try_from(i).ok().and_then(|i| out.get_mut(i)) {
                    *of = at;
                }
            }
        }
        out
    }

    /// A series, its points made one at a time
    fn line_node<'a>(&'a self, line: &'a Line) -> Node<'a> {
        let pts = list(line.pts.iter(), |&i| {
            let r = self.result(i);
            owned(r.map_or(Value::Null, |r| point(r, &self.source)))
        });
        let txt = list(line.txt.iter(), |&i| {
            owned(self.result(i).map_or(Value::Null, text_point))
        });
        map([
            ("name", owned(said(&line.name))),
            ("key", owned(said(&line.key))),
            ("unit", owned(said(&line.unit))),
            ("panel", owned(said(&line.panel))),
            ("n", owned(count(line.pts.len()))),
            ("pts", pts),
            ("txt", txt),
        ])
    }

    /// The whole data: its events, details, series and costs
    pub fn node(&self) -> Node<'_> {
        let events = Box::new(self.events().map(owned));
        let details = self
            .details()
            .map(|(id, detail)| (Cow::Owned(id.to_string()), owned(detail)));
        map([
            ("events", Node::List(events)),
            ("details", Node::Map(Box::new(details))),
            (
                "labs",
                list(self.series.iter(), |line| self.line_node(line)),
            ),
            ("costs", owned(Value::Array(Vec::new()))),
        ])
    }
}

/// The data of an import for deduplicated results, which it keeps. `source` tags points and lab days; `sub` is a
/// result's subtitle where it has no panel or lab.
pub fn build(
    r: Vec<LabResult>,
    source: &str,
    sub: &str,
    n: &LabNames,
    b: &mut Budget,
) -> Result<LabData, Stop> {
    let added = events(&r, source, sub, b)?;
    let mut series = keyed(grouped(&r, n)?, n);
    // the most numbers first, then by name
    series.sort_by(|a, b| {
        let most = b.series.pts.len().cmp(&a.series.pts.len());
        most.then_with(|| a.name.cmp(&b.name))
    });
    let mut lines = Vec::with_capacity(series.len());
    for s in series {
        lines.push(line(&r, source, s, b)?);
    }
    let mut data = LabData {
        source: source.to_owned(),
        sub: sub.to_owned(),
        order: (0..small(added.len())?).collect(),
        added,
        series: lines,
        results: r,
    };
    // stable: events of one time stay in the order added
    let mut order = std::mem::take(&mut data.order);
    order.sort_by_key(|&place| data.time(place));
    data.order = order;
    Ok(data)
}
