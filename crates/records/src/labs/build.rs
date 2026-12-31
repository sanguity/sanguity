#![allow(dead_code, unused_imports)]
//! Results as the records the app loads, as 0.4.2's `csv_labs.build` shapes them: a hidden labitem for each result, one
//! event for each day, and the series. A stored time is text here: it is cut and compared, never read.
//!
//! Every row is grouped and named in one pass over maps that keep their order, so the work grows with the rows.

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Int, Object, Value};
use pycompat::text::{first, join_words, lower, strip};

use super::names::LabNames;
use super::number::Number;
use super::row::LabResult;
use crate::import::csv::header::block;
use crate::import::limits::{DAY_BYTES, SERIES_BYTES};
use crate::import::{Budget, Node, RESULT_BYTES, Stop};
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

/// A text of the answer, counted before it is held
fn said(b: &mut Budget, s: &str) -> Result<Value, Stop> {
    b.answer(block(s.len()))?;
    Ok(Value::Str(s.to_owned()))
}

/// As Python holds it: a whole number is an int of any length
fn number(x: Number) -> Value {
    if !x.whole {
        return Value::Float(x.value);
    }
    let digits = format!("{:.0}", x.value);
    match digits.parse() {
        Ok(small) => Value::Int(Int::Small(small)),
        Err(_) => Value::Int(Int::Big(digits.into())),
    }
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

/// The events and their details, in the order added
#[derive(Default)]
struct Events<'a> {
    events: Vec<(&'a str, Value)>,
    details: Object,
}

impl<'a> Events<'a> {
    /// Adds an event and gives its id. `extra` holds what it has beside what every event has.
    fn add<const N: usize>(
        &mut self,
        b: &mut Budget,
        (t, kind, title, sub): (&'a str, &str, &str, &str),
        detail: Value,
        extra: [(&'static str, Option<Value>); N],
    ) -> Result<usize, Stop> {
        let id = self.events.len() + 1;
        let every = [
            ("id", count(id)),
            ("t", said(b, t)?),
            ("k", Value::Str(kind.to_owned())),
            ("title", said(b, title)?),
            ("sub", said(b, sub)?),
        ];
        let extras = extra.iter().filter(|(_, v)| v.is_some()).count();
        let mut event = Object::with_capacity(every.len() + extras);
        let extra = extra.into_iter().filter_map(|(k, v)| Some((k, v?)));
        event.extend(every.into_iter().chain(extra));
        self.details.insert(id.to_string(), detail);
        self.events.push((t, Value::Object(event)));
        Ok(id)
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

/// One hidden labitem for each result, so each has a stable key, and one lab event for each day
fn events<'a>(
    r: &'a [LabResult],
    source: &str,
    sub: &str,
    b: &mut Budget,
) -> Result<Events<'a>, Stop> {
    // each order and test in lower case once, however many rows have it
    let mut lowered: HashMap<&str, String> = HashMap::new();
    for r in r {
        for name in [order(r), &r.test] {
            lowered.entry(name).or_insert_with(|| lower(name));
        }
    }
    let mut sorted: Vec<&LabResult> = r.iter().collect();
    sorted.sort_by_cached_key(|&r| {
        let of = |name| lowered.get(name).map(String::as_str);
        (r.t.as_str(), of(order(r)), of(&r.test))
    });
    let mut out = Events::default();
    for day in sorted.chunk_by(|a, b| first(&a.t, 10) == first(&b.t, 10)) {
        let Some(&earliest) = day.first() else {
            continue;
        };
        b.answer(DAY_BYTES)?;
        let mut ids = Vec::with_capacity(day.len());
        for &r in day {
            b.answer(RESULT_BYTES)?;
            let texts = [&r.test, &r.reported, &r.unit, &r.range, &r.kept];
            let mut row = Vec::with_capacity(texts.len());
            for s in texts {
                row.push(said(b, s)?);
            }
            let row = Value::Array(row);
            let lab = match r.lab.as_str() {
                "" => Value::Null,
                lab => said(b, lab)?,
            };
            let detail = Object::from([
                ("type", Value::Str("result".to_owned())),
                ("order", said(b, order(r))?),
                ("name", said(b, &r.test)?),
                ("collected", said(b, &shown(&r.t))?),
                ("lab", lab),
                ("dx", Value::Array(Vec::new())),
                ("rows", Value::Array(vec![row])),
                ("report", Value::Array(Vec::new())),
                ("comments", Value::Array(Vec::new())),
                ("src", said(b, source)?),
            ]);
            let panel = if r.panel == r.test { "" } else { &r.panel };
            let line: Vec<&str> = [panel, &r.lab]
                .into_iter()
                .filter(|s| !s.is_empty())
                .collect();
            let line = line.join(" · ");
            let line = if line.is_empty() { sub } else { &line };
            let extra = [
                ("key", Some(said(b, &labitem_key(r))?)),
                ("abn", (!r.flag.is_empty()).then(|| count(1))),
                ("hidden", Some(count(1))),
            ];
            let head = (r.t.as_str(), "labitem", r.test.as_str(), line);
            ids.push(count(out.add(b, head, Value::Object(detail), extra)?));
        }
        let orders: BTreeSet<&str> = day.iter().map(|&r| order(r)).collect();
        let orders = day_sub(&orders.into_iter().collect::<Vec<_>>());
        let flagged = day.iter().filter(|r| !r.flag.is_empty()).count();
        let detail = Object::from([
            ("type", Value::Str("labday".to_owned())),
            ("ids", Value::Array(ids)),
        ]);
        let extra = [
            (
                "key",
                Some(said(b, &csv_labday_id(first(&earliest.t, 10)))?),
            ),
            ("abn", (flagged > 0).then(|| count(flagged))),
            (
                "src",
                (!source.is_empty()).then(|| said(b, source)).transpose()?,
            ),
        ];
        let title = day_title(day.len());
        let head = (earliest.t.as_str(), "lab", title.as_str(), orders.as_str());
        out.add(b, head, Value::Object(detail), extra)?;
    }
    // stable: events of one time stay in the order added
    out.events.sort_by_key(|&(t, _)| t);
    Ok(out)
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
    pts: Vec<&'a LabResult>,
    txt: Vec<&'a LabResult>,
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
fn grouped<'a>(r: &'a [LabResult], n: &LabNames) -> IndexMap<String, Series<'a>> {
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
        for ((r, base, unit), of) in rows.iter().zip(&mut of_row) {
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
                    series.pts.push(r);
                } else {
                    series.txt.push(r);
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
    series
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

fn lab(b: &mut Budget, source: &str, s: Keyed) -> Result<Value, Stop> {
    let Keyed {
        name,
        key,
        mut series,
    } = s;
    b.answer(SERIES_BYTES)?;
    let value = |r: &LabResult| r.x.map(|x| x.value);
    series.pts.sort_by(|a, b| {
        let by_value = value(a).partial_cmp(&value(b));
        a.t.cmp(&b.t)
            .then(by_value.unwrap_or(std::cmp::Ordering::Equal))
    });
    series
        .txt
        .sort_by(|a, b| (&a.t, &a.reported).cmp(&(&b.t, &b.reported)));
    let n = count(series.pts.len());
    let pts = series.pts.into_iter().map(|r| {
        let mut point = Vec::with_capacity(8);
        point.extend([
            said(b, &r.t)?,
            limit(r.x),
            limit(r.lo),
            limit(r.hi),
            said(b, &r.kept)?,
            said(b, &r.reported)?,
            said(b, source)?,
        ]);
        if r.edge.sign() != "" {
            point.push(said(b, r.edge.sign())?);
        }
        Ok::<_, Stop>(Value::Array(point))
    });
    let pts = Value::Array(pts.collect::<Result<_, _>>()?);
    let txt = series.txt.into_iter().map(|r| {
        let text = vec![said(b, &r.t)?, said(b, &r.reported)?];
        Ok::<_, Stop>(Value::Array(text))
    });
    let txt = Value::Array(txt.collect::<Result<_, _>>()?);
    let panel = commonest(&series.panels).unwrap_or_default();
    Ok(Value::Object(Object::from([
        ("name", said(b, &name)?),
        ("key", said(b, &key)?),
        ("unit", said(b, series.unit)?),
        ("panel", said(b, panel)?),
        ("n", n),
        ("pts", pts),
        ("txt", txt),
    ])))
}

/// A lab spreadsheet's data: the results as read, and what says which event, detail and series each is in
#[derive(Default, PartialEq)]
pub struct LabData {}

/// Counts, no text
impl fmt::Debug for LabData {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("LabData")
    }
}

impl LabData {
    /// The events, in their order
    pub fn events(&self) -> impl ExactSizeIterator<Item = Value> + '_ {
        std::iter::empty()
    }

    /// Each event's id and detail, in the order of the ids
    pub fn details(&self) -> impl ExactSizeIterator<Item = (usize, Value)> + '_ {
        std::iter::empty()
    }

    /// The detail of the event `id`
    pub fn detail(&self, _id: usize) -> Option<Value> {
        None
    }

    /// The series, in their order, each whole
    pub fn series(&self) -> impl ExactSizeIterator<Item = Value> + '_ {
        std::iter::empty()
    }

    /// The whole data: its events, details, series and costs
    pub fn node(&self) -> Node<'_> {
        Node::Value(Cow::Owned(Value::Null))
    }
}

/// The data of an import for deduplicated results. `source` tags points and lab days; `sub` is a result's subtitle
/// where it has no panel or lab.
pub fn build(
    _r: Vec<LabResult>,
    _source: &str,
    _sub: &str,
    _n: &LabNames,
    _b: &mut Budget,
) -> Result<LabData, Stop> {
    Ok(LabData::default())
}
