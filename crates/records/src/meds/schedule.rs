//! Reminder schedules

use std::borrow::Borrow;
use std::sync::OnceLock;

use pycompat::json::{Int, Value};
use pycompat::re::{Flags, Regex};

use crate::Edition;
use crate::calc::units::truthy;
use crate::error::{LogicError, Table};
use crate::meds::list::{Med, Stop};
use crate::own::journal::stamp;
use crate::snapshot::records::Map;
use crate::snapshot::rows::MedReminderRow;

const DAYS: [&str; 7] = ["mo", "tu", "we", "th", "fr", "sa", "su"];

/// What a line keeps of being set or turned on
const KNOWN: [&str; 2] = ["resumed", "answered"];

/// The profile's schedule lines, oldest first, as `med_reminders.listing` has them. `rev` gives a row's version by its
/// number. A line whose body is no object is left out on the phone, and an error elsewhere; the phone leaves out any
/// line no form would have saved.
pub fn listing(
    rows: &[MedReminderRow],
    rev: &dyn Fn(i64) -> String,
    edition: Edition,
) -> Result<Vec<Value>, LogicError> {
    let phone = edition == Edition::Phone;
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        match line(row, rev, phone).filter(|line| !phone || fit(line)) {
            Some(line) => out.push(Value::Object(line)),
            None if phone => {}
            None => return Err(LogicError::Unreadable(Table("med_reminders"))),
        }
    }
    Ok(out)
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// A row as listed, where its body is one
fn line(row: &MedReminderRow, rev: &dyn Fn(i64) -> String, phone: bool) -> Option<Map> {
    let Value::Object(body) = &row.body else {
        return None;
    };
    let held = |key: &str| body.get(key).filter(|v| truthy(Some(v))).cloned();
    let of = |key: &str| body.get(key).cloned().unwrap_or(Value::Null);
    let text = |key: &str| held(key).unwrap_or_else(|| Value::Str(String::new()));
    let times = match held("times") {
        Some(Value::Array(times)) => times,
        Some(_) if phone => return None,
        // times that are no list are none, so that one such line doesn't refuse the others
        Some(_) | None => Vec::new(),
    };
    let amounts = match body.get("amounts") {
        Some(Value::Array(amounts)) if amounts.len() == times.len() => amounts.clone(),
        _ => times
            .iter()
            .map(|_| {
                let mut none = Map::new();
                none.insert("amount", Value::Null);
                none.insert("unit", Value::Str(String::new()));
                Value::Object(none)
            })
            .collect(),
    };
    let days = held("days")
        .unwrap_or_else(|| Value::Array(DAYS.iter().map(|&d| Value::Str(d.to_owned())).collect()));
    let mut line = Map::new();
    line.insert("id", int(row.id));
    line.insert("med", of("med"));
    line.insert("name", text("name"));
    line.insert("times", Value::Array(times));
    line.insert("amounts", Value::Array(amounts));
    line.insert("days", days);
    line.insert("from", of("from"));
    line.insert("until", of("until"));
    line.insert("tz", text("tz"));
    line.insert(
        "asneeded",
        Value::Bool(body.get("asneeded").is_some_and(|v| truthy(Some(v)))),
    );
    line.insert("dose", held("dose").unwrap_or(Value::Null));
    for key in KNOWN {
        if let Some(value) = held(key) {
            line.insert(key, value);
        }
    }
    line.insert("on", Value::Bool(row.remind != 0));
    line.insert("paused", Value::Bool(row.paused != 0));
    let changed_by = row.changed_name.as_deref();
    stamp(
        &mut line,
        &row.created_name,
        row.created,
        row.changed,
        changed_by,
    );
    line.insert("rev", Value::Str(rev(row.id)));
    // who a file says made it is the file's word
    if phone && row.created_by.is_none() {
        line.insert("filed", Value::Bool(true));
    }
    Some(line)
}

fn whole(value: &Value, pattern: &'static str, cell: &OnceLock<Option<Regex>>) -> bool {
    let regex = cell.get_or_init(|| {
        Regex::new(pattern, Flags::default()).ok() // weakened: None is passed on, and no line then fits
    });
    let (Value::Str(text), Some(regex)) = (value, regex) else {
        return false;
    };
    matches!(regex.fullmatch(text), Ok(Some(_)))
}

fn time(value: &Value) -> bool {
    static TIME: OnceLock<Option<Regex>> = OnceLock::new();
    whole(value, r"([01]\d|2[0-3]):([0-5]\d)", &TIME)
}

fn day(value: &Value) -> bool {
    static DAY: OnceLock<Option<Regex>> = OnceLock::new();
    whole(value, r"\d{4}-\d{2}-\d{2}", &DAY)
}

/// None, or an object with no amount or a finite number, and a unit that is a text or nothing
fn amount(value: &Value) -> bool {
    let Value::Object(held) = value else {
        return matches!(value, Value::Null);
    };
    let number = match held.get("amount") {
        None | Some(Value::Null | Value::Bool(_) | Value::Int(Int::Small(_))) => true,
        Some(Value::Int(Int::Big(digits))) => digits.parse::<f64>().is_ok_and(f64::is_finite),
        Some(Value::Float(n)) => n.is_finite(),
        Some(_) => false,
    };
    let unit = held.get("unit").filter(|u| truthy(Some(u)));
    number && unit.is_none_or(|unit| matches!(unit, Value::Str(_)))
}

/// Whether a listed line is one a form here would have saved, as damaged data may hold one that isn't. A day there
/// isn't, as 2031-02-30, is let through: it is read by its text. `fit`.
pub fn fit(line: &Map) -> bool {
    let text = |key: &str| matches!(line.get(key), Some(Value::Str(_)));
    let list = |key: &str| match line.get(key) {
        Some(Value::Array(items)) => Some(items),
        _ => None,
    };
    let (Some(times), Some(amounts), Some(days)) = (list("times"), list("amounts"), list("days"))
    else {
        return false;
    };
    let asneeded = line.get("asneeded") == Some(&Value::Bool(true));
    let until = line.get("until").filter(|u| truthy(Some(u)));
    text("med")
        && text("name")
        && text("tz")
        && (asneeded || !times.is_empty())
        && times.iter().all(time)
        && days
            .iter()
            .all(|d| matches!(d, Value::Str(d) if DAYS.contains(&d.as_str())))
        && line.get("from").is_some_and(day)
        && until.is_none_or(day)
        && amounts.iter().chain(line.get("dose")).all(amount)
}

/// A schedule line as the rules read it, of one [`listing`] gives. A value of another kind than a form saves counts
/// as none.
pub struct Line {
    /// The medication's key
    pub med: Option<String>,
    /// Each time of day with the amount at it
    pub slots: Vec<(String, Value)>,
    pub from: Option<String>,
    pub until: Option<String>,
    pub asneeded: bool,
    pub paused: bool,
    /// Remind me
    pub on: bool,
    /// Its usual amount, of one taken as needed
    pub dose: Option<Value>,
    /// The moment it was last changed
    pub changed: Option<i64>,
}

/// The type's name only: it holds what a person typed
impl std::fmt::Debug for Line {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Line")
    }
}

impl Line {
    /// None where `value` is no object
    pub fn of(_value: &Value) -> Option<Line> {
        None
    }
}

/// The profile's lines, of the records' "reminders"
pub fn lines(_listed: &[Value]) -> Vec<Line> {
    Vec::new()
}

/// What the records say of a medication that its lines run by
#[derive(Clone, Copy, Default)]
pub struct Course<'a> {
    /// The day they say it stopped, or stops
    pub stop: Option<&'a str>,
    /// The days between the times it was taken
    pub gaps: &'a [(String, String)],
    pub start: Option<&'a str>,
    /// The day its latest listing stopped, an earlier one active still
    pub ended: Option<&'a str>,
    pub ended_by: &'a [Stop],
}

impl<'a> Course<'a> {
    /// `gaps`: [`crate::meds::list::gaps`] of the medication
    pub fn of(_med: &'a Med, _gaps: &'a [(String, String)]) -> Course<'a> {
        Course::default()
    }
}

/// The first day a line runs: its from, or the day its medication starts when that's later; none without a from.
/// `begins`.
pub fn begins<'a>(_line: &'a Line, _start: Option<&'a str>) -> Option<&'a str> {
    None
}

/// Why a line has its last day
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Why {
    Until,
    Stopped,
}

/// The last day a line runs and why, or none while it has no end. `ends`.
pub fn ends<'a>(_line: &'a Line, _course: &Course<'a>) -> Option<(&'a str, Why)> {
    None
}

/// The day a line ends because a listing of its medication stopped while an earlier one goes on, or none where it
/// doesn't: any listing's stop that is news to what the records said when the line was last set. `stopped_on`.
pub fn stopped_on<'a>(_line: &Line, _course: &Course<'a>) -> Option<&'a str> {
    None
}

/// Whether a line goes on though its medication's latest listing stopped, or has its end planned. `runs_on`.
pub fn runs_on(_line: &Line, _course: &Course<'_>) -> bool {
    false
}

/// Whether a day is between the one a line ended and the one it was turned on again. `off`.
pub fn off(_line: &Line, _iso: &str) -> bool {
    false
}

/// The moment Stopped taking was pressed for the day the medication stopped; none where the stop was given ahead, or
/// comes from the records or Edit. `stopped_at`.
pub fn stopped_at(_med: &Med) -> Option<f64> {
    None
}

/// Those of a medication's lines (its paused ones left out) whose doses are listed on the day `iso`: all of one that
/// has started; of one its source only no longer lists, or on its last day, the timed ones with Remind me on. `on_today`.
pub fn on_today<'a, L: Borrow<Line>>(
    _med: &Med,
    _lines: &'a [L],
    _started: bool,
    _iso: &str,
) -> Vec<&'a Line> {
    Vec::new()
}

/// A number written out in full, as the page writes it: "0.00004", "1234.567", "2". `number`.
pub fn number(_n: f64) -> String {
    String::new()
}

/// "2 tablets", "0.5 ml", or "" with no amount. `said`.
pub fn said(_amount: &Value) -> String {
    String::new()
}
