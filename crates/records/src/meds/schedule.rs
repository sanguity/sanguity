//! Reminder schedules

use std::borrow::Borrow;
use std::sync::OnceLock;

use pycompat::float_repr;
use pycompat::json::{Int, Value, py_str};
use pycompat::number::parse_float;
use pycompat::re::{Flags, Regex};
use pycompat::text::{decimal, strip};

use crate::Edition;
use crate::calc::units::truthy;
use crate::error::{LogicError, Table};
use crate::meds::held;
use crate::meds::list::{Med, Stop, lead};
use crate::own::journal::stamp;
use crate::snapshot::records::Map;
use crate::snapshot::rows::MedReminderRow;

pub(in crate::meds) const DAYS: [&str; 7] = ["mo", "tu", "we", "th", "fr", "sa", "su"];

/// What a line keeps of being set or turned on
const KNOWN: [&str; 2] = ["resumed", "answered"];

/// Whether a stored line's times are no list, or its amounts not one for each, so that none are listed in their place,
/// or something else in it isn't what a form keeps there ([`held::LINE`]): how much it gives isn't known, however it is
/// listed. An amount that is none, or 0, is one a form kept
pub fn lost(body: &Value) -> bool {
    let Value::Object(body) = body else {
        return true;
    };
    let list = |key: &str| match body.get(key).filter(|v| truthy(Some(v))) {
        None => Some(0),
        Some(Value::Array(items)) => Some(items.len()),
        Some(_) => None,
    };
    let (Some(times), Some(amounts)) = (list("times"), list("amounts")) else {
        return true;
    };
    times > 0 && amounts > 0 && times != amounts || !held::whole(body, held::LINE)
}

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

/// A listing a line was last set or turned on beside: its strength, the day of the latest record that said it had
/// stopped, and the end planned
struct Taken {
    strength: String,
    stopped: Option<String>,
    end: Option<String>,
}

/// What the records said when someone last set a line or turned it on ("answered")
struct Known {
    latest: String,
    taken: Vec<Taken>,
}

/// A schedule line as the rules read it, of one [`listing`] gives. A value of another kind than a form saves counts
/// as none.
pub struct Line {
    /// The medication's key
    pub med: Option<String>,
    /// Each time of day with the amount at it
    pub slots: Vec<(String, Value)>,
    days: [bool; 7],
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
    answered: Option<Known>,
    /// The days between which it gave nothing: ended, then turned on again
    resumed: Vec<(String, String)>,
    /// Something in it isn't of a kind a form saves, so what it gives isn't known
    unread: bool,
}

/// The type's name only: it holds what a person typed
impl std::fmt::Debug for Line {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Line")
    }
}

/// A text that says something
fn said_text(value: Option<&Value>) -> Option<String> {
    match value {
        Some(Value::Str(s)) if !s.is_empty() => Some(s.clone()),
        _ => None,
    }
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn known(value: &Value) -> Option<Known> {
    let Value::Object(known) = value else {
        return None;
    };
    let one = |taken: &Value| match taken {
        Value::Object(t) => Some(Taken {
            strength: match t.get("strength") {
                Some(Value::Str(s)) => s.clone(),
                _ => return None,
            },
            stopped: said_text(t.get("stopped")),
            end: said_text(t.get("end")),
        }),
        _ => None,
    };
    // records that date no listing have no latest day, which every stop's is after
    let Some(Value::Str(latest)) = known.get("latest") else {
        return None;
    };
    Some(Known {
        latest: latest.clone(),
        taken: items(known.get("taken")).iter().filter_map(one).collect(),
    })
}

/// Whether a listed line's values are all of the kinds a form saves
fn read_whole(line: &Map) -> bool {
    let held = |key: &str| line.get(key).filter(|v| truthy(Some(v)));
    // the second day may be null, as an export may hold it: nothing is worked out from such a pair
    let pair = |pair: &Value| matches!(pair, Value::Array(p) if matches!(p.as_slice(), [Value::Str(_), Value::Str(_) | Value::Null]));
    let Some(Value::Array(times)) = line.get("times") else {
        return false;
    };
    // one taken as needed has no times, and any other has some
    let asneeded = held("asneeded").is_some();
    let usual = |dose: &Value| {
        amount(dose)
            && !matches!(dose, Value::Object(d) if matches!(d.get("amount"), Some(Value::Bool(_))))
    };
    asneeded == times.is_empty()
        && times.iter().all(|t| matches!(t, Value::Str(_)))
        && items(line.get("amounts")).iter().all(amount)
        && held("dose").is_none_or(usual)
        && matches!(line.get("days"), Some(Value::Array(days)) if !days.is_empty()
            && days.iter().all(|d| matches!(d, Value::Str(d) if DAYS.contains(&d.as_str()))))
        && line.get("from").is_some_and(day)
        && held("until").is_none_or(day)
        && held("answered").is_none_or(known_whole)
        && held("resumed")
            .is_none_or(|r| matches!(r, Value::Array(pairs) if pairs.iter().all(pair)))
}

/// Whether all of what a line keeps of the records is read by [`known`]
fn known_whole(value: &Value) -> bool {
    let Value::Object(held) = value else {
        return false;
    };
    let may = |v: Option<&Value>| matches!(v, None | Some(Value::Null | Value::Str(_)));
    let one = |taken: &Value| {
        matches!(taken, Value::Object(t) if matches!(t.get("strength"), Some(Value::Str(_)))
            && may(t.get("stopped")) && may(t.get("end")))
    };
    matches!(held.get("latest"), Some(Value::Str(_)))
        && matches!(held.get("taken"), Some(Value::Array(taken)) if taken.iter().all(one))
}

impl Line {
    /// None where `value` is no object
    pub fn of(value: &Value) -> Option<Line> {
        let Value::Object(line) = value else {
            return None;
        };
        let holds = |key: &str| line.get(key).is_some_and(|v| truthy(Some(v)));
        let amounts = items(line.get("amounts"));
        let none = || {
            let mut none = Map::new();
            none.insert("amount", Value::Null);
            none.insert("unit", Value::Str(String::new()));
            Value::Object(none)
        };
        let slot = |(i, time): (usize, &Value)| match time {
            Value::Str(time) => Some((time.clone(), amounts.get(i).cloned().unwrap_or_else(none))),
            _ => None,
        };
        // a text in the days' place is looked through for each day's letters, as the server does
        let days = DAYS.map(|day| match line.get("days") {
            Some(Value::Str(text)) => text.contains(day),
            days => items(days)
                .iter()
                .any(|d| matches!(d, Value::Str(d) if d == day)),
        });
        let pair = |pair: &Value| match pair {
            Value::Array(pair) => match pair.as_slice() {
                [Value::Str(a), Value::Str(b)] => Some((a.clone(), b.clone())),
                _ => None,
            },
            _ => None,
        };
        Some(Line {
            med: said_text(line.get("med")),
            slots: items(line.get("times"))
                .iter()
                .enumerate()
                .filter_map(slot)
                .collect(),
            days,
            from: said_text(line.get("from")),
            until: said_text(line.get("until")),
            asneeded: holds("asneeded"),
            paused: holds("paused"),
            on: holds("on"),
            dose: line.get("dose").filter(|d| truthy(Some(d))).cloned(),
            changed: match line.get("changed") {
                Some(Value::Int(Int::Small(n))) => Some(*n),
                _ => None,
            },
            answered: line.get("answered").and_then(known),
            resumed: items(line.get("resumed")).iter().filter_map(pair).collect(),
            unread: !read_whole(line),
        })
    }

    /// Whether it is one to remind of: Remind me on, not paused, not As needed
    pub(crate) fn reminds(&self) -> bool {
        self.on && !self.paused && !self.asneeded
    }

    /// Whether what it gives is known: every value of a kind a form saves, its medication a text and its times "HH:MM"
    pub fn readable(&self) -> bool {
        !self.unread
            && self.med.is_some()
            && self.slots.iter().all(|(time, _)| clock_of(time).is_some())
    }

    /// Whether how much it gives isn't known, as far as its listing says; [`lost`] says it of a stored one. A paused one
    /// gives none
    pub(crate) fn uncounted(&self) -> bool {
        !self.paused && !self.readable()
    }

    /// Whether it gives doses on the day of the week `weekday` (0 for Monday)
    pub(in crate::meds) fn on_weekday(&self, weekday: u8) -> bool {
        self.days.get(usize::from(weekday)).is_some_and(|&on| on)
    }
}

/// `int()` of one part of a time
fn part(text: &str) -> Option<u8> {
    let text = strip(text);
    let digits = text.strip_prefix('+').unwrap_or(text);
    if digits.is_empty() {
        return None;
    }
    digits
        .chars()
        .try_fold(0u8, |n, c| n.checked_mul(10)?.checked_add(decimal(c)?))
}

/// The hour and the minute of a time "HH:MM"
pub(crate) fn clock_of(time: &str) -> Option<(u8, u8)> {
    let (hour, minute) = time.split_once(':')?;
    Some((
        part(hour).filter(|h| *h < 24)?,
        part(minute).filter(|m| *m < 60)?,
    ))
}

/// The profile's lines, of the records' "reminders"
pub fn lines(listed: &[Value]) -> Vec<Line> {
    listed.iter().filter_map(Line::of).collect()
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
    pub fn of(med: &'a Med, gaps: &'a [(String, String)]) -> Course<'a> {
        let ended = med.ended.as_ref();
        Course {
            stop: med.stop.as_deref(),
            gaps,
            start: med.start.as_deref(),
            ended: ended.map(|e| e.day.as_str()),
            ended_by: ended.map_or(&[], |e| e.by.as_slice()),
        }
    }
}

/// The first day a line runs: its from, or the day its medication starts when that's later; none without a from.
/// `begins`.
pub fn begins<'a>(line: &'a Line, start: Option<&'a str>) -> Option<&'a str> {
    let from = line.from.as_deref()?;
    Some(start.filter(|start| *start > from).unwrap_or(from))
}

/// Why a line has its last day
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Why {
    Until,
    Stopped,
}

/// The last day a line runs and why, or none while it has no end. `ends`.
pub fn ends<'a>(line: &'a Line, course: &Course<'a>) -> Option<(&'a str, Why)> {
    let stop = [course.stop, stopped_on(line, course)]
        .into_iter()
        .flatten()
        .filter(|day| !day.is_empty())
        .min();
    let until = line.until.as_deref();
    match (stop, until) {
        (Some(stop), until) if until.is_none_or(|until| stop < until) => Some((stop, Why::Stopped)),
        (_, until) => until.map(|until| (until, Why::Until)),
    }
}

/// A listing that stopped, as it's held against what a line keeps
struct Gone<'a> {
    day: &'a str,
    record: &'a str,
    strength: Option<&'a str>,
    end: Option<&'a str>,
    dated: bool,
}

/// Whether a listing's stop isn't in what a line that begins on `begins` keeps. `_news`.
fn news(stop: &Gone<'_>, known: &Known, begins: Option<&str>) -> bool {
    let later = stop.record > known.latest.as_str();
    let taken = || {
        let same = |t: &&Taken| Some(t.strength.as_str()) == stop.strength;
        known.taken.iter().filter(same)
    };
    if let Some(end) = stop.end.filter(|end| !end.is_empty())
        && taken().any(|t| {
            t.end
                .as_deref()
                .is_some_and(|planned| planned == end || !later && planned < end)
        })
    {
        return false;
    }
    if taken().next().is_none() && stop.dated && begins.is_some_and(|begins| stop.day < begins) {
        return false;
    }
    later || taken().any(|t| stop.record > t.stopped.as_deref().unwrap_or(""))
}

/// The day a line ends because a listing of its medication stopped while an earlier one goes on, or none where it
/// doesn't: any listing's stop that is news to what the records said when the line was last set. `stopped_on`.
pub fn stopped_on<'a>(line: &Line, course: &Course<'a>) -> Option<&'a str> {
    let ended = course.ended.filter(|day| !day.is_empty())?;
    let Some(known) = &line.answered else {
        return Some(ended);
    };
    let begins = line.from.as_deref();
    let only = Gone {
        day: ended,
        record: ended,
        strength: None,
        end: None,
        dated: false,
    };
    if course.ended_by.is_empty() {
        return news(&only, known, begins).then_some(ended);
    }
    course
        .ended_by
        .iter()
        .filter(|s| {
            let gone = Gone {
                day: &s.day,
                record: &s.record,
                strength: Some(&s.strength),
                end: s.end.as_deref(),
                dated: s.dated,
            };
            news(&gone, known, begins)
        })
        .map(|s| s.day.as_str())
        .min()
}

/// Whether a line goes on though its medication's latest listing stopped, or has its end planned. `runs_on`.
pub fn runs_on(line: &Line, course: &Course<'_>) -> bool {
    course.ended.is_some_and(|day| !day.is_empty()) && stopped_on(line, course).is_none()
}

/// Whether a day is between the one a line ended and the one it was turned on again. `off`.
pub fn off(line: &Line, iso: &str) -> bool {
    line.resumed
        .iter()
        .any(|(a, b)| a.as_str() < iso && iso < b.as_str())
}

/// A number as a float; none of anything else, a bool too
pub(in crate::meds) fn real(value: &Value) -> Option<f64> {
    match value {
        Value::Int(Int::Small(n)) => parse_float(&n.to_string()),
        Value::Int(Int::Big(digits)) => parse_float(digits),
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

/// The moment Stopped taking was pressed for the day the medication stopped; none where the stop was given ahead, or
/// comes from the records or Edit. `stopped_at`.
pub fn stopped_at(med: &Med) -> Option<f64> {
    let row = med.own.as_ref().filter(|row| !row.is_empty());
    let Value::Object(marked) = row.or(med.change.as_ref())?.get("marked")? else {
        return None;
    };
    let day = said_text(marked.get("day"))?;
    let ahead = marked.get("ahead").is_some_and(|v| truthy(Some(v)));
    if Some(&day) != med.stop.as_ref() || ahead {
        return None;
    }
    match marked.get("at")? {
        Value::Bool(pressed) => Some(f64::from(u8::from(*pressed))),
        at => real(at),
    }
}

/// Those of a medication's lines (its paused ones left out) whose doses are listed on the day `iso`: all of one that
/// has started; of one its source only no longer lists, or on its last day, the timed ones with Remind me on. `on_today`.
pub fn on_today<'a, L: Borrow<Line>>(
    med: &Med,
    lines: &'a [L],
    started: bool,
    iso: &str,
) -> Vec<&'a Line> {
    let all = lines.iter().map(Borrow::borrow);
    if started {
        return all.collect();
    }
    let unlisted = lead(&med.spans).is_some_and(crate::meds::list::Span::unlisted);
    if med.held || !(unlisted || med.stop.as_deref() == Some(iso)) || stopped_at(med).is_some() {
        return Vec::new();
    }
    all.filter(|line| line.on && !line.asneeded).collect()
}

/// `format(Decimal(repr(n)), "f")`
fn written_out(n: f64) -> String {
    if n.is_nan() {
        return "NaN".to_owned();
    }
    if n.is_infinite() {
        return if n < 0.0 { "-Infinity" } else { "Infinity" }.to_owned();
    }
    let repr = float_repr(n);
    let Some((mantissa, exponent)) = repr.split_once('e') else {
        return repr;
    };
    let (sign, mantissa) = mantissa
        .strip_prefix('-')
        .map_or(("", mantissa), |rest| ("-", rest));
    let (whole, part) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    // a float's exponent is within 400 of zero
    let exponent: isize = exponent.trim_start_matches('+').parse().unwrap_or_default();
    let digits = format!("{whole}{part}");
    let point = whole.len().saturating_add_signed(exponent);
    if exponent < 0 {
        let zeros = exponent.unsigned_abs().saturating_sub(whole.len());
        format!("{sign}0.{}{digits}", "0".repeat(zeros))
    } else {
        let zeros = point.saturating_sub(digits.len());
        format!("{sign}{digits}{}", "0".repeat(zeros))
    }
}

/// A number written out in full, as the page writes it: "0.00004", "1234.567", "2". `number`.
pub fn number(n: f64) -> String {
    let out = written_out(n);
    if out.contains('.') {
        out.trim_end_matches('0').trim_end_matches('.').to_owned()
    } else {
        out
    }
}

/// "2 tablets", "0.5 ml", or "" with no amount. `said`.
pub fn said(amount: &Value) -> String {
    let Value::Object(amount) = amount else {
        return String::new();
    };
    let given = amount.get("amount").and_then(|n| match n {
        Value::Bool(n) => Some(f64::from(u8::from(*n))),
        n => real(n),
    });
    let Some(given) = given else {
        return String::new();
    };
    let unit = amount.get("unit").filter(|u| truthy(Some(u))).map(py_str);
    strip(&format!("{} {}", number(given), unit.unwrap_or_default())).to_owned()
}
