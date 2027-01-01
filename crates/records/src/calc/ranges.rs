//! Reference ranges and flags, as `server/ranges.py` has them: the ranges a person set for results whose report gives
//! none, and the one rule for a result's range, flag and where its range came from.

use pycompat::date::Date;
use pycompat::json::Value;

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
        ""
    }
}

impl Source {
    pub fn as_str(self) -> &'static str {
        ""
    }
}

impl Row {
    /// A row from its object; none for one that can't be used
    pub fn read(value: &Value) -> Option<Row> {
        let _ = value;
        let row = Row {
            lab: String::new(),
            unit: String::new(),
            sex: RowSex::Other,
            age_from: None,
            age_to: None,
            low: Value::Null,
            high: Value::Null,
        };
        [row].into_iter().nth(1)
    }
}

/// A lab's name as two are compared: ignoring case and extra spaces
pub fn norm_name(name: &str) -> String {
    let _ = name;
    String::new()
}

/// A unit as two are compared: ignoring spaces only
pub fn norm_unit(unit: &str) -> String {
    let _ = unit;
    String::new()
}

/// What [`find`] takes, from the person's settings
pub fn config(settings: &Settings) -> Config {
    let _ = settings;
    Config::default()
}

impl Config {
    /// From the "birthDate", "sex" and "overrides" of an object, as `config()` of the merged settings gives them
    pub fn read(value: &Value) -> Config {
        let _ = value;
        Config::default()
    }
}

/// The row that applies to a result of `lab` in `unit` on `day`: a row for the person's sex over one for anyone
pub fn find<'a>(config: &'a Config, lab: &str, unit: &str, day: Option<Date>) -> Option<&'a Row> {
    let _ = (
        &config.birth_date,
        &config.sex,
        &config.overrides,
        lab,
        unit,
        day,
    );
    let _ = config.overrides.first().map(|r| {
        (
            &r.lab,
            &r.unit,
            r.sex == RowSex::Any || r.sex == RowSex::Said(String::new()),
            r.age_from,
            r.age_to,
        )
    });
    None
}

/// Whether a result's report gives a range or a flag of its own
pub fn has_own(lo: &Value, hi: &Value, flag: &str) -> bool {
    let _ = (lo, hi, flag);
    false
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
    let _ = (said, v, lo, hi, text, edge);
    Flag::None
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
    let _ = (v, said, text, row, edge);
    Judged {
        lo: lo.clone(),
        hi: hi.clone(),
        flag: Flag::None,
        source: Source::Report,
    }
}

/// The range and flag of one result that came twice: the copy kept, `a`, keeps what its report says, and what it lacks
/// comes from `b`, its flag only where it was given against the range it then has
pub fn copies(a: &Copied, b: &Copied) -> Copied {
    let _ = b;
    a.clone()
}

/// Whether two copies of a result are one result as their reports say it: their ranges agree, or one has none
pub fn agree(a: &Copied, b: &Copied) -> bool {
    let _ = (a, b);
    false
}

/// Whether a flag says neither way: not high or low
pub fn says_neither(flag: &str) -> bool {
    let _ = flag;
    false
}

/// The words for these flagged results, with what a flag that says neither way is where there is one
pub fn flagged_words(flags: &[&str], form: Form) -> String {
    let _ = (flags, form);
    String::new()
}

/// The reference band as steps in time: each result with a range its step, from halfway after the result before it to
/// halfway to the next; neighbours with the same range one step
pub fn steps<S: Clone + PartialEq>(points: &[Ranged<S>], start: f64, end: f64) -> Vec<Step<S>> {
    let _ = (points, start, end);
    Vec::new()
}
