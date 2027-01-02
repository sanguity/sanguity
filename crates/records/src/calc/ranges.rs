//! Reference ranges and flags, as `server/ranges.py` has them: the ranges a person set for results whose report gives
//! none, and the one rule for a result's range, flag and where its range came from.

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::text::{casefold, join_words, lower, split, strip};

use super::person::age_on;
use super::units::{number, text_of};
use crate::labs::number::{Comparator, Number, comparator};
use crate::labs::ranges::{Bounds, Edge, report_flag};
use crate::snapshot::ctx::Settings;

/// A range from settings: its lab and unit as they are compared, who and which ages it is for
#[derive(Clone)]
pub struct Row {
    lab: String,
    unit: String,
    sex: RowSex,
    age_from: Option<f64>,
    age_to: Option<f64>,
    pub low: Value,
    pub high: Value,
}

#[derive(Clone, PartialEq)]
enum RowSex {
    Any,
    Said(String),
    Other,
}

/// What [`find`] takes: the ranges set, and the birth date and sex of About this person
#[derive(Clone, Default)]
pub struct Config {
    birth_date: String,
    sex: String,
    overrides: Vec<Row>,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Flag {
    None,
    High,
    Low,
    /// Flagged by its report without saying which way
    Flagged,
}

/// Where a result's range came from
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Source {
    Report,
    Settings,
}

/// A result's range, flag and where its range came from
#[derive(Clone)]
pub struct Judged {
    pub lo: Value,
    pub hi: Value,
    pub flag: Flag,
    pub source: Source,
}

/// What one copy of a result says of its range and flag
#[derive(Clone)]
pub struct Copied {
    pub lo: Value,
    pub hi: Value,
    pub flag: String,
    pub edge: String,
}

/// A result of a chart, with its range where it has one and what else tells two ranges apart
#[derive(Clone)]
pub struct Ranged<S> {
    pub t: f64,
    pub lo: Value,
    pub hi: Value,
    pub said: S,
}

/// A stretch of a chart's band
#[derive(Clone)]
pub struct Step<S> {
    pub from: f64,
    pub to: f64,
    pub lo: Value,
    pub hi: Value,
    pub said: S,
}

/// The words for flagged results: "its" for one result each, "their" for more, "count" for a number of them, "short"
/// for a heading, "head" for a narrow column's
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Form {
    Its,
    Their,
    Count,
    Short,
    Head,
}

impl Flag {
    pub fn as_str(self) -> &'static str {
        match self {
            Flag::None => "",
            Flag::High => "H",
            Flag::Low => "L",
            Flag::Flagged => "A",
        }
    }
}

impl Source {
    pub fn as_str(self) -> &'static str {
        match self {
            Source::Report => "report",
            Source::Settings => "settings",
        }
    }
}

impl Row {
    /// A row from its object; none for one that can't be used
    pub fn read(value: &Value) -> Option<Row> {
        let Value::Object(row) = value else {
            return None;
        };
        let held = |key| row.get(key);
        let sex = match held("sex") {
            None => RowSex::Any,
            Some(Value::Str(sex)) if sex == "any" => RowSex::Any,
            Some(Value::Str(sex)) => RowSex::Said(sex.clone()),
            Some(_) => RowSex::Other,
        };
        // an age or a limit: none where nothing is there, and no row where what is there is no number
        let bound = |key| match held(key) {
            None | Some(Value::Null) => Some(None),
            Some(Value::Int(n)) => n.to_f64().map(Some),
            Some(Value::Float(x) | Value::Decimal(x, _)) => Some(Some(*x)),
            Some(_) => None,
        };
        let (age_from, age_to) = (bound("ageFrom")?, bound("ageTo")?);
        bound("low")?;
        bound("high")?;
        Some(Row {
            lab: norm_name(&text_of(held("lab"))),
            unit: norm_unit(&text_of(held("unit"))),
            sex,
            age_from,
            age_to,
            low: held("low").cloned().unwrap_or(Value::Null),
            high: held("high").cloned().unwrap_or(Value::Null),
        })
    }

    /// Whether the row is for a person of this age, where it has an age band
    fn covers(&self, age: Option<i64>) -> bool {
        if self.age_from.is_none() && self.age_to.is_none() {
            return true;
        }
        // an age is a handful of years: exact as a float
        let Some(age) = age.and_then(|age| i32::try_from(age).ok().map(f64::from)) else {
            return false;
        };
        self.age_from.is_none_or(|from| age >= from) && self.age_to.is_none_or(|to| age <= to)
    }
}

/// A lab's name as two are compared: ignoring case and extra spaces
pub fn norm_name(name: &str) -> String {
    casefold(&join_words(name))
}

/// A unit as two are compared: ignoring spaces only
pub fn norm_unit(unit: &str) -> String {
    split(unit).collect()
}

fn config_of(birth_date: Option<&Value>, sex: Option<&Value>, rows: Option<&Value>) -> Config {
    let text = |v: Option<&Value>| match v {
        Some(Value::Str(text)) => text.clone(),
        _ => String::new(),
    };
    let overrides = match rows {
        Some(Value::Array(rows)) => rows.iter().filter_map(Row::read).collect(),
        _ => Vec::new(),
    };
    Config {
        birth_date: text(birth_date),
        sex: text(sex),
        overrides,
    }
}

/// How many of the ranges in the settings, and of what of the person they go by, can't be read
pub fn unreadable(settings: &Settings) -> usize {
    let rows = match settings.get("ranges.overrides") {
        None | Some(Value::Null) => 0,
        Some(Value::Array(rows)) => rows.iter().filter(|row| Row::read(row).is_none()).count(),
        Some(_) => 1,
    };
    let said = |key: &&str| !matches!(settings.get(key), None | Some(Value::Null | Value::Str(_)));
    rows + ["person.birthDate", "person.sex"]
        .iter()
        .filter(|key| said(key))
        .count()
}

/// What [`find`] takes, from the person's settings
pub fn config(settings: &Settings) -> Config {
    config_of(
        settings.get("person.birthDate"),
        settings.get("person.sex"),
        settings.get("ranges.overrides"),
    )
}

impl Config {
    /// From the "birthDate", "sex" and "overrides" of an object, as `config()` of the merged settings gives them
    pub fn read(value: &Value) -> Config {
        let held = |key| match value {
            Value::Object(config) => config.get(key),
            _ => None,
        };
        config_of(held("birthDate"), held("sex"), held("overrides"))
    }
}

/// The row that applies to a result of `lab` in `unit` on `day`: a row for the person's sex over one for anyone
pub fn find<'a>(config: &'a Config, lab: &str, unit: &str, day: Option<Date>) -> Option<&'a Row> {
    matching(config, lab, unit).on(day)
}

/// The rows of one lab in one unit for the person's sex, found once for all its results
pub(crate) struct Matching<'a> {
    birth_date: &'a str,
    rows: Vec<&'a Row>,
}

pub(crate) fn matching<'a>(config: &'a Config, lab: &str, unit: &str) -> Matching<'a> {
    let mut rows = Vec::new();
    if !config.overrides.is_empty() {
        let (lab, unit) = (norm_name(lab), norm_unit(unit));
        rows.extend(config.overrides.iter().filter(|row| {
            let sex = match &row.sex {
                RowSex::Any => true,
                RowSex::Said(sex) => *sex == config.sex,
                RowSex::Other => false,
            };
            row.lab == lab && row.unit == unit && sex
        }));
    }
    Matching {
        birth_date: &config.birth_date,
        rows,
    }
}

impl<'a> Matching<'a> {
    /// [`find`] on `day`
    pub(crate) fn on(&self, day: Option<Date>) -> Option<&'a Row> {
        if self.rows.is_empty() {
            return None;
        }
        let age = day.and_then(|day| age_on(self.birth_date, &day.isoformat()));
        let mut best: Option<&'a Row> = None;
        for &row in &self.rows {
            if row.covers(age)
                && best.is_none_or(|best| best.sex == RowSex::Any && row.sex != RowSex::Any)
            {
                best = Some(row);
            }
        }
        best
    }
}

/// Whether a result's report gives a range or a flag of its own
pub fn has_own(lo: &Value, hi: &Value, flag: &str) -> bool {
    *lo != Value::Null || *hi != Value::Null || !strip(flag).is_empty()
}

/// The flag a printed flag and a range give a value
fn flag_of(
    said: &str,
    v: Option<f64>,
    lo: &Value,
    hi: &Value,
    cmp: Comparator,
    edge: &str,
) -> Flag {
    let whole = |value| Number {
        value,
        whole: false,
    };
    let read = |edge| {
        let bounds = Bounds {
            lo: number(lo).map(whole),
            hi: number(hi).map(whole),
            edge,
        };
        match report_flag(said, v.map(whole), &bounds, cmp).as_str() {
            "H" => Flag::High,
            "L" => Flag::Low,
            "A" => Flag::Flagged,
            _ => Flag::None,
        }
    };
    let (below, above) = (edge.contains('<'), edge.contains('>'));
    let first = read(match (below, above) {
        (true, _) => Edge::Below,
        (false, true) => Edge::Above,
        (false, false) => Edge::None,
    });
    // an edge with both signs: as one below, and as one above where that leaves the value neither high nor low
    if below && above && !matches!(first, Flag::High | Flag::Low) {
        let second = read(Edge::Above);
        if matches!(second, Flag::High | Flag::Low) {
            return second;
        }
    }
    first
}

/// A result's flag as stored, read as its report's
pub fn read_flag(
    said: &str,
    v: Option<f64>,
    lo: &Value,
    hi: &Value,
    text: &str,
    edge: &str,
) -> Flag {
    flag_of(said, v, lo, hi, comparator(text), edge)
}

/// A result's range, flag and where its range came from: its report's own where it gives them; where it gives neither,
/// the range of `row`, a range from settings, and the flag against that
pub fn judge(
    v: Option<f64>,
    lo: &Value,
    hi: &Value,
    said: &str,
    text: &str,
    row: Option<&Row>,
    edge: &str,
) -> Judged {
    let flag = read_flag(said, v, lo, hi, text, edge);
    let ranged = *lo != Value::Null || *hi != Value::Null;
    match row {
        Some(row) if flag == Flag::None && v.is_some() && !ranged => Judged {
            lo: row.low.clone(),
            hi: row.high.clone(),
            flag: flag_of("", v, &row.low, &row.high, comparator(text), ""),
            source: Source::Settings,
        },
        _ => Judged {
            lo: lo.clone(),
            hi: hi.clone(),
            flag,
            source: Source::Report,
        },
    }
}

/// Whether two limits are one, whole or not
fn same(a: &Value, b: &Value) -> bool {
    match (number(a), number(b)) {
        (Some(a), Some(b)) => a == b,
        _ => a == b,
    }
}

fn no_range(c: &Copied) -> bool {
    c.lo == Value::Null && c.hi == Value::Null
}

fn one_range(a: &Copied, b: &Copied) -> bool {
    same(&a.lo, &b.lo) && same(&a.hi, &b.hi) && a.edge == b.edge
}

/// The range and flag of one result that came twice: the copy kept, `a`, keeps what its report says, and what it lacks
/// comes from `b`, its flag only where it was given against the range it then has
pub fn copies(a: &Copied, b: &Copied) -> Copied {
    let mut out = a.clone();
    if no_range(&out) {
        out.lo = b.lo.clone();
        out.hi = b.hi.clone();
        out.edge = b.edge.clone();
    }
    out.flag = strip(&out.flag).to_owned();
    let other = strip(&b.flag);
    if out.flag.is_empty() && !other.is_empty() && (no_range(b) || one_range(b, &out)) {
        out.flag = other.to_owned();
    }
    out
}

/// Whether two copies of a result are one result as their reports say it: their ranges agree, or one has none
pub fn agree(a: &Copied, b: &Copied) -> bool {
    no_range(a) || no_range(b) || one_range(a, b)
}

/// Whether a flag says neither way: not high or low
pub fn says_neither(flag: &str) -> bool {
    let first = strip(flag).chars().next();
    first.is_some_and(|c| !"hl".contains(&lower(c.encode_utf8(&mut [0; 4]))))
}

/// The words for these flagged results, with what a flag that says neither way is where there is one
pub fn flagged_words(flags: &[&str], form: Form) -> String {
    let (base, more) = match form {
        Form::Its => ("outside its reference range", " or flagged on its report"),
        Form::Their => (
            "outside their reference range",
            " or flagged on their report",
        ),
        Form::Count => ("outside reference range", " or flagged on their report"),
        Form::Short => ("out of range", " or flagged"),
        Form::Head => ("Outside", " or flagged"),
    };
    let more = if flags.iter().any(|f| says_neither(f)) {
        more
    } else {
        ""
    };
    format!("{base}{more}")
}

/// The reference band as steps in time: each result with a range its step, from halfway after the result before it to
/// halfway to the next; neighbours with the same range one step
pub fn steps<S: Clone + PartialEq>(points: &[Ranged<S>], start: f64, end: f64) -> Vec<Step<S>> {
    let mut out: Vec<Step<S>> = Vec::new();
    let mut before: Option<f64> = None;
    let mut rest = points.iter().peekable();
    while let Some(point) = rest.next() {
        let from = before.map_or(start, |t| f64::midpoint(t, point.t));
        before = Some(point.t);
        if point.lo == Value::Null && point.hi == Value::Null {
            continue;
        }
        let to = rest
            .peek()
            .map_or(end, |next| f64::midpoint(point.t, next.t));
        match out.last_mut() {
            Some(last)
                if last.to == from
                    && same(&last.lo, &point.lo)
                    && same(&last.hi, &point.hi)
                    && last.said == point.said =>
            {
                last.to = to;
            }
            _ => out.push(Step {
                from,
                to,
                lo: point.lo.clone(),
                hi: point.hi.clone(),
                said: point.said.clone(),
            }),
        }
    }
    out
}
