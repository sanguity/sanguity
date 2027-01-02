//! One result from two sources: whether two results are possibly the same, the results a person said are shown once,
//! the possible matches still to be answered, and the range and flag each copy of one result is given
//!
//! Two results are possibly the same when all of these hold:
//!
//! - test: one LOINC code where both series have one, else one canonical series;
//! - time: one day, at most 15 minutes apart: as instants when both times carry an offset, as written when either
//!   doesn't. A time that is only a date (a bare date, or exactly 00:00:00 or 12:00:00 with no offset) matches any
//!   time that day;
//! - value: one value once the units are made comparable by an exact change of prefix, never by a molar mass, and one
//!   comparator;
//! - source: two different imports.

mod copies;
pub(crate) mod drawer;
mod lookup;
mod preview;
mod reports;

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::ops::ControlFlow;
use std::rc::Rc;

use indexmap::{IndexMap, IndexSet};
use pycompat::date::{DateTime, Offset};
use pycompat::decimal::Dec;
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{decimal, first, lower, strip};
use vault::password::Pepper;

pub use self::copies::copies;
use self::drawer::Drawer;
use self::lookup::{Decided, Set};
pub use self::preview::{for_preview, public};
pub use self::reports::{other_words, unlisted, word_flags};
use super::names::LabNames;
use super::number::{Comparator, DecimalComma, comparator};
use super::points::{self, Field};
use super::ranges::still_critical;
use super::shown::days_counted;
use crate::base::names::{EDITED_DAY, IDENTS, ON_DRAW, ROWS_FROM};
use crate::calc::ranges::{Copied, copies as copied, read_flag};
use crate::calc::units::{self, text_of, truthy};
use crate::error::LogicError;
use crate::import::clinical::value_number_of;
use crate::keys::marks::{keys_for, pair_hash, with_imp};
use crate::keys::names::unit_norm;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Point, Records, Series};
use crate::snapshot::rows::{Rows, SameResultRow};

/// Possible matches listed for the page, at most
pub const LISTED: usize = 500;
/// Results of one test on one day compared with each other, or copies said apart compared in all, at most
pub const PAIRS_MOST: u64 = 4_000_000;
/// Two times of day this many minutes apart, on one day, may be one result
const WINDOW: i64 = 15;
const DAY: i64 = 1440;

/// A result with the series it is in
#[derive(Clone, Copy)]
pub struct PointIn<'a> {
    pub series: &'a Series,
    pub point: &'a Point,
}

/// A result's place: its series' index and its own
type At = (usize, usize);

/// The import a series or an event came with, as Python compares it
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub(crate) enum Imp {
    Int(i64),
    Said(String),
}

fn imp_of(value: Option<&Value>) -> Option<Imp> {
    match value {
        None | Some(Value::Null) => None,
        Some(Value::Int(Int::Small(n))) => Some(Imp::Int(*n)),
        Some(other) => Some(Imp::Said(py_str(other))),
    }
}

fn imp_id(imp: &Option<Imp>) -> Option<i64> {
    match imp {
        Some(Imp::Int(n)) => Some(*n),
        _ => None,
    }
}

/// Where a series comes in import order: one with no import's id comes last
fn order(imp: &Option<Imp>) -> i64 {
    imp_id(imp).unwrap_or(1 << 60)
}

// ---------------------------------------------------------------- a result's time, value and unit

static NONE: Value = Value::Null;

/// What the rules read of a result, a number's or a text's: its time, number and value as reported
pub(crate) struct Held<'a> {
    t: Cow<'a, str>,
    number: Cow<'a, Value>,
    shown: &'a Value,
}

/// A number, as `_num` takes one: no true or false
fn num(value: Option<&Value>) -> Value {
    match value {
        Some(v @ (Value::Int(_) | Value::Float(_) | Value::Decimal(..))) => v.clone(),
        _ => Value::Null,
    }
}

/// A result's number as it would be written
fn written(point: &Point) -> Cow<'_, Value> {
    match (point.rest.get(1), point.value) {
        (Some(held), Some(is)) => match held {
            Value::Int(n) if n.to_f64().is_some_and(|was| was.to_bits() == is.to_bits()) => {
                Cow::Borrowed(held)
            }
            Value::Float(was) | Value::Decimal(was, _) if was.to_bits() == is.to_bits() => {
                Cow::Borrowed(held)
            }
            _ => Cow::Owned(Value::Float(is)),
        },
        _ => Cow::Borrowed(&NONE),
    }
}

impl<'a> Held<'a> {
    pub(crate) fn point(point: &'a Point) -> Held<'a> {
        Held {
            t: Cow::Borrowed(&point.t),
            number: written(point),
            shown: point.rest.get(5).unwrap_or(&NONE),
        }
    }

    /// A result from its list, as the text results are held
    pub(crate) fn list(items: &'a [Value]) -> Held<'a> {
        Held {
            t: Cow::Owned(text_of(items.first())),
            number: Cow::Borrowed(items.get(1).unwrap_or(&NONE)),
            shown: items.get(5).unwrap_or(&NONE),
        }
    }

    /// The value as reported, else the number
    pub(crate) fn reported(&self) -> String {
        match self.shown {
            Value::Null => {}
            Value::Str(s) if s.is_empty() => {}
            shown => return py_str(shown),
        }
        match &*self.number {
            Value::Null => String::new(),
            number => py_str(number),
        }
    }

    /// The comparator and the number of the value; none for one that isn't a number
    pub(crate) fn value(&self) -> Option<Measure> {
        let reported = self.reported();
        let number = match &*self.number {
            whole @ Value::Int(_) => Dec::parse(&py_str(whole))?,
            Value::Float(x) | Value::Decimal(x, _) => Dec::of_repr(*x)?,
            _ => printed(&reported)?,
        };
        let bound = match comparator(&reported) {
            Comparator::None => 0,
            Comparator::Below => 1,
            Comparator::AtMost => 2,
            Comparator::Above => 3,
            Comparator::AtLeast => 4,
        };
        Some((bound, number))
    }
}

/// A value's comparator and number
pub(crate) type Measure = (u8, Dec);

/// Whether a result's value is the one written `value`: in the same words, or the same number with the same comparator
/// (`routes_edits._result_matches`)
pub fn says(point: &[Value], value: &str) -> bool {
    let held = Held::list(point);
    let said = Value::Str(strip(value).to_owned());
    if Value::Str(strip(&held.reported()).to_owned()) == said {
        return true;
    }
    let typed = Held {
        t: Cow::Borrowed(""),
        number: Cow::Borrowed(&NONE),
        shown: &said,
    };
    held.value()
        .is_some_and(|value| typed.value() == Some(value))
}

/// The number of a printed value, every digit of a whole one
fn printed(text: &str) -> Option<Dec> {
    let number = value_number_of(text, DecimalComma::Unknown)?;
    if !number.whole {
        return Dec::of_repr(number.value);
    }
    // beyond what a float holds exactly, the digits are read from the text
    if number.value.abs() < 9_007_199_254_740_992.0 {
        return Dec::parse(&format!("{:.0}", number.value));
    }
    let digits: String = text.chars().filter(char::is_ascii_digit).collect();
    let sign = if number.value < 0.0 { "-" } else { "" };
    Dec::parse(&format!("{sign}{digits}"))
}

/// A result's time
struct When {
    /// The day as written
    day: Rc<str>,
    time: Option<DateTime>,
    only_date: bool,
}

/// `\d{4}-\d{2}-\d{2}`, the whole text
fn is_date(text: &str) -> bool {
    text.chars().count() == 10
        && text.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        })
}

fn when(t: &str) -> Option<When> {
    let text = strip(t);
    if is_date(text) {
        return Some(When {
            day: text.into(),
            time: None,
            only_date: true,
        });
    }
    let time = DateTime::parse(&text.replace('Z', "+00:00"))?;
    // with an offset, past the calendar's edge in UTC: no time
    if !(1 < time.date.year && time.date.year < 9999) {
        return None;
    }
    let only_date =
        time.offset.is_none() && matches!((time.hour, time.minute, time.second), (0 | 12, 0, 0));
    Some(When {
        day: first(text, 10).into(),
        time: Some(time),
        only_date,
    })
}

/// The minute of a time, counted from the calendar's start
fn minute(time: &DateTime) -> i64 {
    time.date.ordinal() * DAY + i64::from(time.hour) * 60 + i64::from(time.minute)
}

fn utc(time: &DateTime) -> Option<DateTime> {
    time.offset.map(|Offset(..)| ())?;
    time.to_utc()
}

fn same_time(a: &When, b: &When) -> bool {
    let (Some(x), Some(y)) = (&a.time, &b.time) else {
        return a.day == b.day;
    };
    if a.only_date || b.only_date {
        return a.day == b.day;
    }
    let (x, y) = match (utc(x), utc(y)) {
        (Some(x), Some(y)) => (minute(&x), minute(&y)),
        _ => (minute(x), minute(y)),
    };
    x.div_euclid(DAY) == y.div_euclid(DAY) && (x - y).abs() <= WINDOW
}

/// The days a time is looked for on: as written, and its day in UTC where it says its offset and that's another
fn days(t: &str, when: Option<&When>) -> Vec<Rc<str>> {
    let written: Rc<str> = first(t, 10).into();
    let there = when.and_then(|w| w.time.as_ref()).and_then(utc);
    match there.map(|time| Rc::<str>::from(time.date.isoformat())) {
        Some(there) if there != written => vec![written, there],
        _ => vec![written],
    }
}

/// The days the result at a point `[time, number, ...]` is compared with others on
pub fn days_of(point: &[Value]) -> Vec<Rc<str>> {
    let held = Held::list(point);
    days(&held.t, when(&held.t).as_ref())
}

// ---------------------------------------------------------------- the series

/// What the rules read of a series
struct About {
    /// The canonical name, else its test's own
    canon: String,
    lower: Rc<str>,
    code: Option<Rc<str>>,
    rule: Option<&'static str>,
    /// None for a unit that is something and no text, which converts into nothing
    unit: Option<String>,
    imp: Option<Imp>,
    watch: bool,
}

fn unit_said(series: &Series) -> Option<String> {
    match &series.unit {
        Some(unit) => Some(unit.to_string()),
        None if truthy(series.rest.get("unit")) => None,
        None => Some(String::new()),
    }
}

impl About {
    fn of(series: &Series, names: &LabNames) -> About {
        let canon = units::canon(series, names);
        About {
            lower: lower(&canon).into(),
            rule: units::unit_rule(&canon),
            canon,
            code: units::loinc(series).map(Rc::from),
            unit: unit_said(series),
            imp: imp_of(series.rest.get("imp")),
            watch: truthy(series.rest.get("watch")),
        }
    }

    fn same_test(&self, other: &About) -> bool {
        match (&self.code, &other.code) {
            (Some(a), Some(b)) => a == b,
            _ => self.lower == other.lower && !self.lower.is_empty(),
        }
    }

    fn same_value(&self, mine: &Measure, other: &About, theirs: &Measure) -> bool {
        let (Some(a), Some(b)) = (&self.unit, &other.unit) else {
            return false;
        };
        mine.0 == theirs.0
            && units::exact_factor(&self.canon, a, b)
                .and_then(|factor| mine.1.mul(&factor))
                .is_some_and(|converted| converted == theirs.1)
    }
}

/// What the rules read of one result
struct Read {
    value: Option<Measure>,
    when: Option<When>,
    days: Vec<Rc<str>>,
    /// What it is known by across re-imports, by the time it was imported with
    key: Option<Rc<str>>,
}

impl Read {
    fn of(series: &Series, n: usize, point: &Point) -> Read {
        let held = Held::point(point);
        let when = when(&held.t);
        Read {
            value: held.value(),
            days: days(&held.t, when.as_ref()),
            when,
            key: result_key(series, n).map(Rc::from),
        }
    }
}

/// What identifies result `n` of a series across re-imports: by the time it was imported with, so the same before and
/// after its date is fixed. None for a series whose unit is no text.
pub fn result_key(series: &Series, n: usize) -> Option<String> {
    let point = points::at(series, n, Field::Numbers)?;
    points::key(series, &point).ok()
}

fn matched(a: &About, x: &Read, b: &About, y: &Read) -> bool {
    if a.imp.is_some() && a.imp == b.imp {
        return false;
    }
    a.same_test(b)
        && matches!((&x.when, &y.when), (Some(x), Some(y)) if same_time(x, y))
        && matches!((&x.value, &y.value), (Some(x), Some(y)) if a.same_value(x, b, y))
}

/// Whether two results are possibly the same one (see the module)
pub fn matches(a: &PointIn, b: &PointIn, names: &LabNames) -> bool {
    let (x, y) = (About::of(a.series, names), About::of(b.series, names));
    if x.imp.is_some() && x.imp == y.imp {
        return false;
    }
    let (p, q) = (Held::point(a.point), Held::point(b.point));
    x.same_test(&y)
        && matches!((when(&p.t), when(&q.t)), (Some(p), Some(q)) if same_time(&p, &q))
        && matches!((p.value(), q.value()), (Some(p), Some(q)) if x.same_value(&p, &y, &q))
}

// ---------------------------------------------------------------- applying what was said

/// Which results are one, by the links between them
#[derive(Default)]
struct Groups {
    up: IndexMap<At, At>,
}

impl Groups {
    fn find(&mut self, mut x: At) -> At {
        self.up.entry(x).or_insert(x);
        while let Some(&parent) = self.up.get(&x) {
            if parent == x {
                break;
            }
            let above = self.up.get(&parent).copied().unwrap_or(parent);
            self.up.insert(x, above);
            x = above;
        }
        x
    }

    fn join(&mut self, a: At, b: At) {
        let to = self.find(b);
        let from = self.find(a);
        self.up.insert(from, to);
    }
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object<const N: usize>(entries: [(&'static str, Value); N]) -> Value {
    let mut out = Map::new();
    for (key, value) in entries {
        out.insert(key, value);
    }
    Value::Object(out)
}

fn imp_value(series: &Series) -> Value {
    series.rest.get("imp").cloned().unwrap_or(Value::Null)
}

/// One side of a pair, for the page
fn describe(series: &Series, point: &Point) -> Map {
    let name = match series.rest.get("name") {
        _ if !series.name.is_empty() => Value::Str(series.name.to_string()),
        held => held.cloned().unwrap_or(Value::Null),
    };
    let unit = match &series.unit {
        Some(unit) => Value::Str(unit.to_string()),
        None => match series.rest.get("unit") {
            Some(held) if truthy(Some(held)) => held.clone(),
            _ => Value::Str(String::new()),
        },
    };
    let mut out = Map::new();
    out.insert("imp", imp_value(series));
    out.insert("name", name);
    out.insert("t", Value::Str(point.t.to_string()));
    out.insert("value", Value::Str(Held::point(point).reported()));
    out.insert("unit", unit);
    out
}

/// What a copy of a result says of its range and flag, its flag as stored read as its report's
pub(crate) fn said(point: &Point) -> Copied {
    let lo = num(point.rest.get(2));
    let hi = num(point.rest.get(3));
    let edge = text_of(point.rest.get(7));
    let flag = read_flag(
        &text_of(point.rest.get(4)),
        point.value,
        &lo,
        &hi,
        &text_of(point.rest.get(5)),
        &edge,
    );
    Copied {
        lo,
        hi,
        flag: flag.as_str().to_owned(),
        edge,
    }
}

fn same_limit(a: &Value, b: &Value) -> bool {
    match (units::number(a), units::number(b)) {
        (Some(a), Some(b)) => a == b,
        _ => a == b,
    }
}

fn same_said(a: &Copied, b: &Copied) -> bool {
    same_limit(&a.lo, &b.lo) && same_limit(&a.hi, &b.hi) && a.flag == b.flag && a.edge == b.edge
}

/// Give a result the limits, flag and edge of `got`
fn give(point: &mut Point, got: &Copied, flag: String) {
    if point.rest.len() < 5 {
        point.rest.resize(5, Value::Null);
    }
    // the edge comes after the source tag, null in its place where there's none
    if !got.edge.is_empty() || point.rest.len() > 7 {
        if point.rest.len() < 8 {
            point.rest.resize(8, Value::Null);
        }
        if let Some(held) = point.rest.get_mut(7) {
            *held = match got.edge.as_str() {
                "" => Value::Null,
                edge => Value::Str(edge.to_owned()),
            };
        }
    }
    let given = [got.lo.clone(), got.hi.clone(), Value::Str(flag)];
    for (held, value) in point.rest.iter_mut().skip(2).zip(given) {
        *held = value;
    }
}

/// A limit in another unit
fn converted(limit: &Value, factor: &Dec) -> Value {
    let number = match limit {
        whole @ Value::Int(_) => Dec::parse(&py_str(whole)),
        Value::Float(x) | Value::Decimal(x, _) => Dec::of_repr(*x),
        _ => None,
    };
    number
        .and_then(|n| n.mul(factor))
        .map_or(Value::Null, |n| Value::Float(n.to_f64()))
}

/// The kept result, with what another that is the same says of its range and flag where the kept one says nothing: the
/// other's range in the kept one's unit, by the exact change of prefix the match allows, and its edge with it
fn carry(kept: &mut Point, unit: &Option<String>, other: &Point, theirs: &About) {
    let mut from = said(other);
    if from.lo != Value::Null || from.hi != Value::Null {
        let (Some(a), Some(b)) = (&theirs.unit, unit) else {
            return;
        };
        // a chain of links: with no exact factor between these two, nothing is carried
        let Some(factor) = units::exact_factor(&theirs.canon, a, b) else {
            return;
        };
        if Dec::parse("1").is_none_or(|one| factor != one) {
            for limit in [&mut from.lo, &mut from.hi] {
                if *limit != Value::Null {
                    *limit = converted(limit, &factor);
                }
            }
        }
    }
    let was = said(kept);
    let got = copied(&was, &from);
    let had = kept.rest.get(4).cloned().unwrap_or(Value::Null);
    // either's report says critical: said of the one kept
    let flag = still_critical(
        &got.flag,
        &[&text_of(Some(&had)), &text_of(other.rest.get(4))],
    );
    let as_it_was = flag == got.flag || had == Value::Str(flag.clone());
    if same_said(&got, &was) && as_it_was {
        return;
    }
    give(kept, &got, flag);
}

/// A drawer row `[name, value, unit, range, flag]`, with the range and flag of the row folded into it where it says
/// none: a range in another unit said with its unit
fn carry_row(kept: &[Value], taken: &[Value]) -> Option<Vec<Value>> {
    let mut row = kept.to_vec();
    let mut other = taken.to_vec();
    for cells in [&mut row, &mut other] {
        if cells.len() < 5 {
            cells.resize(5, Value::Str(String::new()));
        }
    }
    let said = |cells: &[Value], at: usize| strip(&text_of(cells.get(at))).to_owned();
    let mut range = said(&other, 3);
    if !range.is_empty() && unit_norm(&text_of(other.get(2))) != unit_norm(&text_of(row.get(2))) {
        range = strip(&format!("{range} {}", py_str(other.get(2)?))).to_owned();
    }
    let text = |t: &str| match t {
        "" => Value::Null,
        t => Value::Str(t.to_owned()),
    };
    let (mine, flag) = (said(&row, 3), said(&row, 4));
    let got = copied(
        &Copied {
            lo: text(&mine),
            hi: Value::Null,
            flag: flag.clone(),
            edge: String::new(),
        },
        &Copied {
            lo: text(&range),
            hi: Value::Null,
            flag: text_of(other.get(4)),
            edge: String::new(),
        },
    );
    if got.lo == text(&mine) && got.flag == flag {
        return None;
    }
    let range = match got.lo {
        Value::Null => Value::Str(String::new()),
        range => range,
    };
    for (cell, value) in row.iter_mut().skip(3).zip([range, Value::Str(got.flag)]) {
        *cell = value;
    }
    Some(row)
}

fn rows_of_details(details: &mut Map, event: i64) -> Option<&mut Map> {
    match details.get_mut(&event.to_string()) {
        Some(Value::Object(detail)) => Some(detail),
        _ => None,
    }
}

/// The drawer: `row` (event id, index) leaves its result, and `keep`'s result lists its source instead
fn fold_row(
    details: &mut Map,
    row: (i64, usize),
    keep: (i64, usize),
    imp: Value,
    link: i64,
) -> bool {
    if row.0 == keep.0 || rows_of_details(details, keep.0).is_none() {
        return false;
    }
    let Some(detail) = rows_of_details(details, row.0) else {
        return false;
    };
    let taken = match detail.get_mut("rows") {
        Some(Value::Array(rows)) => match rows.get_mut(row.1) {
            // kept as a gap until every link is folded, so later indexes still hold
            Some(held) if *held != Value::Null => std::mem::replace(held, Value::Null),
            _ => return false,
        },
        _ => return false,
    };
    let Some(kept) = rows_of_details(details, keep.0) else {
        return false;
    };
    let cells: &[Value] = match &taken {
        Value::Array(cells) => cells,
        _ => &[],
    };
    if let Some(Value::Array(rows)) = kept.get_mut("rows")
        && let Some(Value::Array(held)) = rows.get_mut(keep.1)
        && let Some(carried) = carry_row(held, cells)
    {
        *held = carried;
    }
    let listed = object([
        ("row", int(keep.1 as i64)),
        ("imp", imp),
        ("link", int(link)),
        ("name", cells.first().cloned().unwrap_or(Value::Null)),
    ]);
    match kept.get_mut("same") {
        Some(Value::Array(same)) => same.push(listed),
        _ => {
            kept.insert("same", Value::Array(vec![listed]));
        }
    }
    true
}

fn held_in<'a>(value: Option<&'a Value>, key: &str) -> Option<&'a Value> {
    match value {
        Some(Value::Object(map)) => map.get(key),
        _ => None,
    }
}

fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// Close the gaps folded rows left, and leave out a result with nothing left in it (and a lab day whose results are
/// all gone)
fn tidy(records: &mut Records, folded: &BTreeSet<i64>) {
    if folded.is_empty() {
        return;
    }
    let mut gone = BTreeSet::new();
    for &event in folded {
        let Some(detail) = rows_of_details(&mut records.details, event) else {
            continue;
        };
        let old: Vec<Value> = match detail.get("rows") {
            Some(Value::Array(rows)) => rows.clone(),
            _ => Vec::new(),
        };
        // where each row left is now
        let mut left = 0;
        let now: Vec<Option<i64>> = old
            .iter()
            .map(|row| {
                (*row != Value::Null).then(|| {
                    left += 1;
                    left - 1
                })
            })
            .collect();
        let rows: Vec<Value> = old.into_iter().filter(|row| *row != Value::Null).collect();
        let empty = rows.is_empty();
        detail.insert("rows", Value::Array(rows));
        // its lists of one item a row with them: each row's record, and where it came in
        for list in ["keys", ROWS_FROM] {
            if let Some(Value::Array(items)) = detail.get_mut(list)
                && items.len() == now.len()
            {
                let mut kept = now.iter();
                items.retain(|_| kept.next().is_some_and(Option::is_some));
            }
        }
        // its own rows linked to others' (three sources): where they are now
        if truthy(detail.get("same"))
            && let Some(Value::Array(same)) = detail.get_mut("same")
        {
            let moved = std::mem::take(same).into_iter().filter_map(|mut entry| {
                let Value::Object(held) = &mut entry else {
                    return None;
                };
                let was = usize::try_from(whole(held.get("row")?)?).ok()?;
                let row = (*now.get(was)?)?;
                held.insert("row", int(row));
                Some(entry)
            });
            *same = moved.collect();
        }
        if empty && !truthy(detail.get("report")) {
            gone.insert(event);
        }
    }
    // the lab days that lose a row: said for what they list now
    let mut days = BTreeSet::new();
    let mut odd = Vec::new();
    let mut changed = Vec::new();
    let mut emptied = Vec::new();
    for (key, detail) in records.details.iter() {
        let lab_day = matches!(held_in(Some(detail), "type"), Some(Value::Str(k)) if k == "labday");
        let Some(Value::Array(ids)) = held_in(Some(detail), "ids").filter(|_| lab_day) else {
            continue;
        };
        if ids.iter().filter_map(whole).any(|id| folded.contains(&id)) {
            days.insert(key.as_str().to_owned());
        }
        if ids.iter().filter_map(whole).any(|id| gone.contains(&id)) {
            let stay = ids
                .iter()
                .filter(|id| whole(id).is_none_or(|id| !gone.contains(&id)));
            let stay: Vec<Value> = stay.cloned().collect();
            if stay.is_empty() {
                let digits = !key.is_empty() && key.chars().all(|c| c.is_ascii_digit());
                match key.parse::<i64>() {
                    Ok(id) if digits => emptied.push(id),
                    _ => odd.push(key.as_str().to_owned()),
                }
            }
            changed.push((key.as_str().to_owned(), stay));
            // a lab day that is gone is gone from those after it too
            gone.extend(emptied.drain(..));
        }
    }
    for (key, ids) in changed {
        if let Some(Value::Object(detail)) = records.details.get_mut(&key) {
            detail.insert("ids", Value::Array(ids));
        }
    }
    days_counted(&mut records.events, &records.details, &days);
    records.remove_events(&gone);
    for key in odd {
        records.details.remove(&key);
    }
}

/// An answer as the page lists it
fn listed(row: &SameResultRow, found: bool, by: Value) -> Value {
    let sides = held_in(row.value.as_ref(), "sides").filter(|s| truthy(Some(s)));
    object([
        ("id", int(row.id)),
        ("same", Value::Bool(row.same != 0)),
        ("found", Value::Bool(found)),
        ("sides", sides.cloned().unwrap_or(Value::Array(Vec::new()))),
        ("by", by),
        ("at", int(row.at)),
    ])
}

/// A drawer row to fold: the row, the kept one, the import and the link
type Fold = ((i64, usize), (i64, usize), Value, i64);

/// What the answers said make of the records' lab results
struct Applied {
    /// The results left out of their series, as another shows them
    hidden: HashSet<At>,
    /// Each kept result's other sources
    same: HashMap<At, Vec<Value>>,
    /// A kept result, with any range and flag the others have
    merged: HashMap<At, Point>,
    /// The series with hidden results, and those they show in
    into: IndexMap<usize, BTreeSet<usize>>,
    /// The drawer rows to fold
    folds: Vec<Fold>,
}

fn applied(
    set: &Set<'_>,
    groups: &mut Groups,
    links: &HashMap<At, IndexSet<i64>>,
    drawer: &mut Drawer<'_>,
) -> Applied {
    let mut members: IndexMap<At, Vec<At>> = IndexMap::new();
    let linked: Vec<At> = groups.up.keys().copied().collect();
    for x in linked {
        members.entry(groups.find(x)).or_default().push(x);
    }
    let mut out = Applied {
        hidden: HashSet::new(),
        same: HashMap::new(),
        merged: HashMap::new(),
        into: IndexMap::new(),
        folds: Vec::new(),
    };
    let point = |at: At| {
        let series = set.labs.get(at.0)?;
        Some((series, series.points.get(at.1)?, set.about.get(at.0)?))
    };
    for mut held in members.into_values() {
        if held.len() < 2 {
            continue;
        }
        held.sort_by_key(|&q| (set.about.get(q.0).map(|a| order(&a.imp)), q));
        let Some((&keep, rest)) = held.split_first() else {
            continue;
        };
        let Some((series, kept, about)) = point(keep) else {
            continue;
        };
        let keeping = drawer.row_of(series, &about.canon, &Held::point(kept));
        let mut merged = kept.clone();
        for &q in rest {
            let Some((series, other, theirs)) = point(q) else {
                continue;
            };
            out.hidden.insert(q);
            out.into.entry(q.0).or_default().insert(keep.0);
            let (own, others) = (links.get(&q), links.get(&keep));
            let shared = own
                .into_iter()
                .flatten()
                .find(|&l| others.is_some_and(|o| o.contains(l)));
            let Some(&link) = shared.or_else(|| own.and_then(|own| own.first())) else {
                continue;
            };
            let listed = object([("imp", imp_value(series)), ("link", int(link))]);
            out.same.entry(keep).or_default().push(listed);
            carry(&mut merged, &about.unit, other, theirs);
            let row = drawer.row_of(series, &theirs.canon, &Held::point(other));
            if let (Some(row), Some(keeping)) = (row, keeping) {
                out.folds.push((row, keeping, imp_value(series), link));
            }
        }
        out.merged.insert(keep, merged);
    }
    out
}

/// The marks of a series by result index, those of numbers moved with the results left
fn marks(series: &Series, key: &str) -> Option<Map> {
    match series.rest.get(key) {
        Some(Value::Object(marks)) if !marks.is_empty() => Some(marks.clone()),
        _ => None,
    }
}

/// The series again, without the results others show
fn rebuild(labs: Vec<Series>, mut applied: Applied) -> Vec<Series> {
    let mut labs = labs;
    // a series left out below: those that show its results are found by its names too
    for (&i, to) in &applied.into {
        let all = |s: &Series| (0..s.points.len()).all(|n| applied.hidden.contains(&(i, n)));
        let Some(series) = labs.get(i) else { continue };
        if truthy(series.rest.get("txt")) || !all(series) {
            continue;
        }
        for &k in to {
            let idents = |s: Option<&Series>| match s.and_then(|s| s.rest.get(IDENTS)) {
                Some(Value::Array(idents)) => idents.clone(),
                _ => Vec::new(),
            };
            let more = idents(labs.get(i));
            let mut held = idents(labs.get(k));
            held.extend(more);
            if let Some(kept) = labs.get_mut(k) {
                kept.rest.insert(IDENTS, Value::Array(held));
            }
        }
    }
    let mut out = Vec::with_capacity(labs.len());
    for (i, mut series) in labs.into_iter().enumerate() {
        let touched = (0..series.points.len())
            .any(|n| applied.hidden.contains(&(i, n)) || applied.same.contains_key(&(i, n)));
        if !touched {
            out.push(series);
            continue;
        }
        // the marks' indexes follow the results left once a linked one before them is left out
        let old_edited = marks(&series, EDITED_DAY);
        let old_drawn = marks(&series, ON_DRAW);
        let texts = |marks: &Map| -> Map {
            let texts = marks.iter().filter(|(k, _)| k.as_str().starts_with('t'));
            texts
                .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                .collect()
        };
        let mut edited = old_edited.as_ref().map(texts);
        let mut drawn = old_drawn.as_ref().map(texts);
        let mut same = Map::new();
        let mut points = Vec::new();
        for (n, point) in std::mem::take(&mut series.points).into_iter().enumerate() {
            if applied.hidden.contains(&(i, n)) {
                continue;
            }
            let (was, now) = (n.to_string(), points.len().to_string());
            for (old, new) in [(&old_edited, &mut edited), (&old_drawn, &mut drawn)] {
                if let (Some(old), Some(new)) = (old, new)
                    && let Some(mark) = old.get(&was)
                {
                    new.insert(now.clone(), mark.clone());
                }
            }
            if let Some(others) = applied.same.remove(&(i, n)) {
                same.insert(now, Value::Array(others));
            }
            points.push(applied.merged.remove(&(i, n)).unwrap_or(point));
        }
        if points.is_empty() && !truthy(series.rest.get("txt")) {
            continue; // every result in it shows in another series
        }
        series.rest.insert("n", int(points.len() as i64));
        series.points = points;
        if !same.is_empty() {
            series.rest.insert("same", Value::Object(same));
        }
        if let Some(drawn) = drawn {
            series.rest.insert(ON_DRAW, Value::Object(drawn));
        }
        match edited {
            Some(edited) if !edited.is_empty() => {
                series.rest.insert(EDITED_DAY, Value::Object(edited));
            }
            Some(_) => {
                series.rest.remove(EDITED_DAY);
            }
            None => {}
        }
        out.push(series);
    }
    out
}

/// Apply the profile's "same result" answers to its records and list the possible matches not yet answered: "same"
/// (the answers) and "possible" (`[{ref, a, b}]`), each only when there are any. After an error the records are to be
/// dropped: they may be worked on in part.
pub fn apply(records: &mut Records, rows: &Rows, ctx: &Ctx) -> Result<(), LogicError> {
    records.rest.remove("same");
    records.rest.remove("possible"); // never ones an import brought along
    if records.labs.is_empty() {
        return Ok(());
    }
    let mut answers: Vec<&SameResultRow> = rows.same_results.iter().collect();
    answers.sort_by_key(|row| row.id);
    let imports: HashSet<Option<Imp>> = records
        .labs
        .iter()
        .filter(|s| !s.points.is_empty())
        .map(|s| imp_of(s.rest.get("imp")))
        .collect();
    if answers.is_empty() && imports.len() < 2 {
        return Ok(());
    }
    // out of the records while their rows are worked on
    let labs = std::mem::take(&mut records.labs);
    let set = Set::of(&labs, &ctx.shelf.labs);

    // each result by its key, and by its key with its import
    let mut places: HashMap<String, At> = HashMap::new();
    if !answers.is_empty() {
        for (i, reads) in set.reads.iter().enumerate() {
            let imp = set.about.get(i).and_then(|a| imp_id(&a.imp));
            for (n, read) in reads.iter().enumerate() {
                let Some(key) = &read.key else { continue };
                places.entry(key.to_string()).or_insert((i, n));
                places.entry(with_imp(key, imp)).or_insert((i, n));
            }
        }
    }
    let users: HashMap<i64, &str> = rows.users.iter().map(|u| (u.id, &*u.username)).collect();
    let mut groups = Groups::default();
    let mut links: HashMap<At, IndexSet<i64>> = HashMap::new();
    let mut said_of: HashSet<&str> = HashSet::new();
    let mut answered = Vec::new();
    for row in answers {
        let a = places.get(&*row.a_key).copied();
        let b = places.get(&*row.b_key).copied();
        said_of.insert(&row.pair);
        let found = matches!((a, b), (Some(a), Some(b)) if a != b);
        let by = match row.created_by.and_then(|id| users.get(&id)) {
            Some(name) if !name.is_empty() => Value::Str((*name).to_owned()),
            // an export's, by name
            _ => held_in(row.value.as_ref(), "by")
                .cloned()
                .unwrap_or(Value::Null),
        };
        answered.push(listed(row, found, by));
        if let (Some(a), Some(b), true) = (a, b, found && row.same != 0) {
            groups.join(a, b);
            links.entry(a).or_default().insert(row.id);
            links.entry(b).or_default().insert(row.id);
        }
    }

    let mut drawer = Drawer::of(records, ctx);
    let what = applied(&set, &mut groups, &links, &mut drawer);
    drop(drawer);
    let mut folded = BTreeSet::new();
    for (row, keep, imp, link) in &what.folds {
        if fold_row(&mut records.details, *row, *keep, imp.clone(), *link) {
            folded.insert(row.0);
        }
    }
    tidy(records, &folded);

    let possible = possible(&set, records, ctx, &what.hidden, &said_of);
    drop(set);
    records.labs = match what.hidden.is_empty() && what.same.is_empty() {
        true => labs,
        false => rebuild(labs, what),
    };
    let possible = possible?;
    if !answered.is_empty() {
        records.rest.insert("same", Value::Array(answered));
    }
    if !possible.is_empty() {
        records.rest.insert("possible", Value::Array(possible));
    }
    Ok(())
}

/// A result's key and import, as a number for each pair of them
#[derive(Default)]
struct Numbered {
    of: HashMap<(Rc<str>, Option<Imp>), u32>,
}

impl Numbered {
    fn number(&mut self, key: &Rc<str>, imp: &Option<Imp>) -> u32 {
        let next = u32::try_from(self.of.len()).unwrap_or(u32::MAX);
        *self.of.entry((key.clone(), imp.clone())).or_insert(next)
    }
}

fn ref_of(pepper: &Pepper, a: &str, ia: &Option<Imp>, b: &str, ib: &Option<Imp>) -> String {
    let (a, b) = keys_for(a, imp_id(ia), b, imp_id(ib));
    pair_hash(pepper, &a, &b)
}

/// The possible matches not yet answered, between results still shown
fn possible(
    set: &Set<'_>,
    records: &Records,
    ctx: &Ctx,
    hidden: &HashSet<At>,
    said_of: &HashSet<&str>,
) -> Result<Vec<Value>, LogicError> {
    let mut drawer = Drawer::of(records, ctx); // again: folded rows are gone, so the rest may sit at other indexes
    let mut out = Vec::new();
    let mut numbered = Numbered::default();
    // one answer for every copy of the two
    let mut known: HashMap<(u32, u32), bool> = HashMap::new();
    let mut decided = |a: &Rc<str>, ia: &Option<Imp>, b: &Rc<str>, ib: &Option<Imp>| {
        let pair = (numbered.number(a, ia), numbered.number(b, ib));
        *known
            .entry(pair)
            .or_insert_with(|| said_of.contains(ref_of(ctx.pepper, a, ia, b, ib).as_str()))
    };
    let decided = (!said_of.is_empty()).then_some(&mut decided as &mut Decided<'_>);
    set.pairs(hidden, decided, &mut |a, b| {
        let side = |drawer: &mut Drawer<'_>, at: At| {
            let series = set.labs.get(at.0)?;
            let point = series.points.get(at.1)?;
            let (about, read) = set.get(at)?;
            let row = drawer.row_of(series, &about.canon, &Held::point(point));
            let mut said = describe(series, point);
            said.insert(
                "row",
                row.map_or(Value::Null, |(event, r)| {
                    Value::Array(vec![int(event), int(r as i64)])
                }),
            );
            Some((Value::Object(said), read.key.clone()?, about.imp.clone()))
        };
        let (Some((x, ka, ia)), Some((y, kb, ib))) = (side(&mut drawer, a), side(&mut drawer, b))
        else {
            return ControlFlow::Continue(());
        };
        let pair = ref_of(ctx.pepper, &ka, &ia, &kb, &ib);
        out.push(object([("ref", Value::Str(pair)), ("a", x), ("b", y)]));
        match out.len() < LISTED {
            true => ControlFlow::Continue(()),
            false => ControlFlow::Break(()),
        }
    })?;
    Ok(out)
}
