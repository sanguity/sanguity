//! A medication's doses held against what its schedule gives, and the phone's doses, by their name

use std::borrow::Borrow;
use std::collections::{BTreeSet, HashMap, VecDeque};

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value, py_str};
use pycompat::number::parse_float;
use pycompat::text::{decimal, first, join_words, lower, strip};
use pycompat::zone::Zone;

use super::{Dose, Strength, strength};
use crate::keys::medication::med_key;
use crate::meds::list::{Med, Span, lead, truthy};
use crate::meds::schedule::{Course, Line, begins, ends, off, real, said};
use crate::snapshot::records::Map;

/// Minutes either side of a scheduled time in which a dose with no time of the schedule is that one
pub const WINDOW: i64 = 120;
/// Such a dose is the time to come rather than the one come within this many minutes
const SOON: i64 = 30;

/// A dose, typed or the phone's, as it's held against a schedule and counted
#[derive(Clone)]
pub struct Entry {
    /// The wall clock's `YYYY-MM-DDTHH:MM`
    pub t: String,
    /// The scheduled time it was logged against
    pub slot: Option<String>,
    pub asneeded: bool,
    pub status: Value,
    pub amount: Value,
    pub unit: Value,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Entry {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Entry")
    }
}

fn text_of(v: &Value) -> String {
    if truthy(v) { py_str(v) } else { String::new() }
}

impl From<&Dose> for Entry {
    fn from(d: &Dose) -> Entry {
        Entry {
            t: text_of(&d.t),
            slot: truthy(&d.slot).then(|| py_str(&d.slot)),
            asneeded: d.asneeded,
            status: d.status.clone(),
            amount: d.amount.clone(),
            unit: d.unit.clone(),
        }
    }
}

impl From<&PhoneDose> for Entry {
    fn from(d: &PhoneDose) -> Entry {
        Entry {
            t: d.t.clone(),
            slot: None,
            asneeded: false,
            status: Value::Str(d.status.to_owned()),
            amount: d.amount.clone(),
            unit: Value::Str(d.unit.clone()),
        }
    }
}

impl Entry {
    pub(in crate::meds) fn is(&self, status: &str) -> bool {
        matches!(&self.status, Value::Str(s) if s == status)
    }

    pub(in crate::meds) fn day(&self) -> &str {
        first(&self.t, 10)
    }
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn counted<const N: usize>(pairs: [(&'static str, usize); N]) -> Map {
    pairs
        .into_iter()
        .map(|(k, n)| (k.to_owned(), int(n)))
        .collect()
}

/// The doses logged: taken (late ones included), late and skipped
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    pub logged: usize,
    pub taken: usize,
    pub late: usize,
    pub skipped: usize,
}

impl Counts {
    pub fn write(&self) -> Map {
        counted([
            ("logged", self.logged),
            ("taken", self.taken),
            ("late", self.late),
            ("skipped", self.skipped),
        ])
    }
}

impl Counts {
    /// Of `logged` doses, `of` a status saying how many have it: a late one is taken too
    pub(super) fn of(logged: usize, of: impl Fn(&str) -> usize) -> Counts {
        let late = of("late");
        Counts {
            logged,
            taken: of("taken") + late,
            late,
            skipped: of("skipped"),
        }
    }

    /// "12 of 14 logged doses taken (1 late), 2 skipped". `said`.
    pub fn said(&self) -> String {
        if self.logged == 0 {
            return "No doses logged".to_owned();
        }
        let of = of_doses(self.taken, self.logged, "logged");
        of + &besides(self.late, self.skipped)
    }
}

/// "12 of 14 logged doses taken"
fn of_doses(taken: usize, of: usize, what: &str) -> String {
    let s = if of == 1 { "" } else { "s" };
    format!("{taken} of {of} {what} dose{s} taken")
}

/// What is said after that: " (1 late), 2 skipped"
fn besides(late: usize, skipped: usize) -> String {
    let late = (late > 0).then(|| format!(" ({late} late)"));
    let skipped = (skipped > 0).then(|| format!(", {skipped} skipped"));
    late.unwrap_or_default() + &skipped.unwrap_or_default()
}

/// `counts`
pub fn counts(doses: &[Entry]) -> Counts {
    Counts::of(doses.len(), |status| {
        doses.iter().filter(|d| d.is(status)).count()
    })
}

/// A line that gives doses, and the days it runs between
struct Running<'a> {
    line: &'a Line,
    begins: &'a str,
    last: Option<&'a str>,
}

impl Running<'_> {
    /// Whether it gives its doses on the day `on`, of the week's day `weekday`
    fn gives(&self, on: &str, weekday: u8) -> bool {
        self.line.on_weekday(weekday)
            && self.begins <= on
            && !off(self.line, on)
            && !self.last.is_some_and(|last| last < on)
    }
}

/// A medication's lines as one day after another is asked of them
pub(in crate::meds) struct Timetable<'a> {
    lines: Vec<Running<'a>>,
    /// Every line's times, by time, two at one time in the lines' order
    slots: Vec<(&'a str, &'a Value, usize)>,
    gaps: &'a [(String, String)],
}

impl<'a> Timetable<'a> {
    pub(in crate::meds) fn of<L: Borrow<Line>>(lines: &'a [L], course: &Course<'a>) -> Self {
        let mut running = Vec::new();
        let mut slots = Vec::new();
        for line in lines.iter().map(Borrow::borrow) {
            if line.asneeded || line.paused || line.slots.is_empty() {
                continue;
            }
            let Some(begins) = begins(line, course.start) else {
                continue;
            };
            let at = running.len();
            slots.extend(line.slots.iter().map(|(t, a)| (t.as_str(), a, at)));
            running.push(Running {
                line,
                begins,
                last: ends(line, course).map(|(day, _)| day),
            });
        }
        slots.sort_by(|a, b| a.0.cmp(b.0));
        Timetable {
            lines: running,
            slots,
            gaps: course.gaps,
        }
    }

    /// The first day any line runs
    fn first_day(&self) -> Option<&'a str> {
        self.lines.iter().map(|r| r.begins).min()
    }

    fn in_gap(&self, on: &str) -> bool {
        self.gaps
            .iter()
            .any(|(a, b)| a.as_str() <= on && on <= b.as_str())
    }

    /// How many doses a day has, up to the time `upto` where one is given: as many as [`Timetable::on`] gives, without
    /// putting them together
    fn number(&self, day: Date, upto: Option<&str>) -> usize {
        let iso = day.isoformat();
        if self.in_gap(&iso) {
            return 0;
        }
        let weekday = day.weekday();
        self.lines
            .iter()
            .filter(|r| r.gives(&iso, weekday))
            .map(|r| match upto {
                Some(upto) => r
                    .line
                    .slots
                    .iter()
                    .filter(|(t, _)| t.as_str() <= upto)
                    .count(),
                None => r.line.slots.len(),
            })
            .sum()
    }

    /// The doses of a day: none in a gap between the times it was taken
    pub(in crate::meds) fn on(&self, day: Date) -> Vec<(&'a str, &'a Value)> {
        let iso = day.isoformat();
        let on = iso.as_str();
        if self.in_gap(on) {
            return Vec::new();
        }
        let weekday = day.weekday();
        let gives: Vec<bool> = self.lines.iter().map(|r| r.gives(on, weekday)).collect();
        self.slots
            .iter()
            .filter(|(_, _, at)| gives.get(*at).is_some_and(|&g| g))
            .map(|&(t, amount, _)| (t, amount))
            .collect()
    }
}

/// The doses a medication's schedule lines give on a day: each time "HH:MM" with its amount, by time. A paused line
/// gives none. `scheduled`.
pub fn scheduled<'a, L: Borrow<Line>>(
    lines: &'a [L],
    day: Date,
    course: &Course<'a>,
) -> Vec<(&'a str, &'a Value)> {
    Timetable::of(lines, course).on(day)
}

/// `int(text)` of the few characters of a time: spaces either side and a sign are allowed
fn whole(text: &[char]) -> Option<i64> {
    let text: String = text.iter().collect();
    let text = strip(&text);
    let (sign, digits) = match text.strip_prefix('-') {
        Some(digits) => (-1, digits),
        None => (1, text.strip_prefix('+').unwrap_or(text)),
    };
    if digits.is_empty() {
        return None;
    }
    let n = digits
        .chars()
        .try_fold(0, |n, c| Some(n * 10 + i64::from(decimal(c)?)))?;
    Some(sign * n)
}

/// The minutes of a wall-clock time "YYYY-MM-DDTHH:MM" from the calendar's start; none for a day there isn't. `_at`.
fn minutes(t: &str) -> Option<i64> {
    let day = Date::parse(first(t, 10))?;
    let rest: Vec<char> = t.chars().skip(11).take(5).collect();
    let hours = whole(rest.get(..2.min(rest.len()))?)?;
    let past = whole(rest.get(3..)?)?;
    Some(day.ordinal() * 1440 + hours * 60 + past)
}

/// `_TIME`
fn is_time(t: &str) -> bool {
    let t = t.strip_suffix('\n').unwrap_or(t);
    t.chars().count() == 16
        && t.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            10 => c == 'T',
            13 => c == ':',
            _ => decimal(c).is_some(),
        })
}

/// Each scheduled time "YYYY-MM-DDTHH:MM", in order, with the dose logged for it, and the other doses; both by their
/// places in what is given. One logged against a time takes the first of that time on its own day not yet taken; one
/// without takes one not yet taken within `WINDOW` minutes, either side of midnight: the nearest of those whose time
/// had come, unless one still to come is within `SOON` minutes and nearer, or none has come. `match`.
pub fn matched<S: AsRef<str>>(sched: &[S], doses: &[Entry]) -> (Vec<Option<usize>>, Vec<usize>) {
    let mut got = vec![None; sched.len()];
    let (mut other, mut later) = (Vec::new(), Vec::new());
    let mut free: HashMap<&str, VecDeque<usize>> = HashMap::new();
    for (i, at) in sched.iter().enumerate() {
        free.entry(at.as_ref()).or_default().push_back(i);
    }
    let mut order: Vec<(usize, &Entry)> = doses.iter().enumerate().collect();
    order.sort_by(|a, b| a.1.t.cmp(&b.1.t));
    for (n, dose) in order {
        let Some(slot) = &dose.slot else {
            later.push((n, dose));
            continue;
        };
        let at = format!("{}T{slot}", dose.day());
        match free.get_mut(at.as_str()).and_then(VecDeque::pop_front) {
            Some(i) => {
                if let Some(place) = got.get_mut(i) {
                    *place = Some(n);
                }
            }
            None => other.push(n),
        }
    }
    // the times not yet taken, by their minute
    let mut open: BTreeSet<(i64, usize)> = sched
        .iter()
        .enumerate()
        .zip(&got)
        .filter(|(_, got)| got.is_none())
        .filter_map(|((i, at), _)| Some((minutes(at.as_ref())?, i)))
        .collect();
    for (n, dose) in later {
        let x = (!dose.asneeded && is_time(&dose.t))
            .then(|| minutes(&dose.t))
            .flatten();
        let near = x.and_then(|x| {
            // the nearest of those come, and of the ones at its minute the first
            let come = open
                .range((x - WINDOW, 0)..=(x, usize::MAX))
                .next_back()
                .and_then(|&(at, _)| open.range((at, 0)..).next().copied());
            let coming = open
                .range((x + 1, 0)..=(x + WINDOW, usize::MAX))
                .next()
                .copied();
            match (come, coming) {
                (None, coming) => coming,
                (Some(come), Some(coming)) if coming.0 - x <= SOON && coming.0 - x < x - come.0 => {
                    Some(coming)
                }
                (come, _) => come,
            }
        });
        match near {
            Some(time) => {
                open.remove(&time);
                if let Some(place) = got.get_mut(time.1) {
                    *place = Some(n);
                }
            }
            None => other.push(n),
        }
    }
    (got, other)
}

/// The doses a schedule gives on some days, up to today, and what was logged of them
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ScheduleCounts {
    pub scheduled: usize,
    pub taken: usize,
    pub late: usize,
    pub skipped: usize,
    /// Doses logged on those days that aren't one of them
    pub other: usize,
}

impl ScheduleCounts {
    pub fn write(&self) -> Map {
        counted([
            ("scheduled", self.scheduled),
            ("taken", self.taken),
            ("late", self.late),
            ("skipped", self.skipped),
            ("other", self.other),
        ])
    }
}

impl ScheduleCounts {
    /// "9 of 14 scheduled doses taken (1 late), 2 skipped; 1 other dose logged". `said_scheduled`.
    pub fn said(&self) -> String {
        let mut said = match self.scheduled {
            0 => "No scheduled doses in this period".to_owned(),
            n => of_doses(self.taken, n, "scheduled") + &besides(self.late, self.skipped),
        };
        if self.other > 0 {
            let s = if self.other == 1 { "" } else { "s" };
            said += &format!("; {} other dose{s} logged", self.other);
        }
        said
    }
}

fn next_to(day: Date, by: i64) -> Date {
    Date::from_ordinal(day.ordinal() + by).unwrap_or(day)
}

/// Days either side of a logged dose's own whose times may be its: a time as stored can say up to 99 hours
const REACH: i64 = 5;

/// The counts of the schedule's doses on `days`, each once its time has come (`now`: the person's wall clock) or a dose
/// is logged for it. The day before the first and the day after the last are matched too. Only the times near a logged
/// dose are put together and matched; those of the other days are counted.
pub fn schedule_counts<L: Borrow<Line>>(
    lines: &[L],
    doses: &[Entry],
    days: &[Date],
    now: &DateTime,
    course: &Course<'_>,
) -> ScheduleCounts {
    let mut n = ScheduleCounts::default();
    let want: BTreeSet<i64> = days.iter().map(|d| d.ordinal()).collect();
    let (Some(&least), Some(&most)) = (want.first(), want.last()) else {
        return n;
    };
    let (Some(least), Some(most)) = (Date::from_ordinal(least), Date::from_ordinal(most)) else {
        return n;
    };
    let (start, last) = (next_to(least, -1), next_to(most, 1));
    let (lo, hi) = (start.isoformat(), last.isoformat());
    let near: Vec<Entry> = doses
        .iter()
        .filter(|d| lo.as_str() <= d.day() && d.day() <= hi.as_str())
        .cloned()
        .collect();
    let within = start.ordinal()..=last.ordinal();
    let reached: BTreeSet<i64> = near
        .iter()
        .filter_map(|d| Date::parse(d.day()))
        .flat_map(|d| {
            let at = d.ordinal();
            at - REACH..=at + REACH
        })
        .filter(|at| within.contains(at))
        .collect();
    let today = now.date.isoformat();
    let time_now = format!("{:02}:{:02}", now.hour, now.minute);
    let table = Timetable::of(lines, course);
    // no day before the first a line runs gives a dose
    let runs = table.first_day();
    let mut sched: Vec<String> = Vec::new();
    for &at in want.union(&reached) {
        let Some(day) = Date::from_ordinal(at) else {
            continue;
        };
        let iso = day.isoformat();
        if !runs.is_some_and(|first| first <= iso.as_str()) {
            continue;
        }
        if reached.contains(&at) {
            let times = table.on(day).into_iter();
            sched.extend(times.map(|(time, _)| format!("{iso}T{time}")));
        } else if iso <= today {
            n.scheduled += table.number(day, (iso == today).then_some(time_now.as_str()));
        }
    }
    let (got, other) = matched(&sched, &near);
    let at_now = format!("{today}T{time_now}");
    let wanted = |day: &str| {
        Date::parse(day).is_some_and(|d| want.contains(&d.ordinal()) && d.isoformat() == day)
    };
    n.other = other
        .iter()
        .filter_map(|&i| near.get(i))
        .filter(|d| wanted(d.day()) && d.day() <= today.as_str())
        .count();
    for (at, got) in sched.iter().zip(got) {
        let dose = got.and_then(|i| near.get(i));
        let day = first(at, 10);
        if !wanted(day) || day > today.as_str() || (dose.is_none() && *at > at_now) {
            continue;
        }
        n.scheduled += 1;
        let is = |status| dose.is_some_and(|d| d.is(status));
        n.taken += usize::from(is("taken") || is("late"));
        n.late += usize::from(is("late"));
        n.skipped += usize::from(is("skipped"));
    }
    n
}

/// A dose event of a watch summary
#[derive(Clone)]
pub struct PhoneDose {
    /// The wall clock's `YYYY-MM-DDTHH:MM`
    pub t: String,
    pub name: String,
    pub status: &'static str,
    /// The amount in words
    pub dose: String,
    pub app: String,
    pub amount: Value,
    pub unit: String,
}

/// The type's name only: it holds what a phone sent
impl std::fmt::Debug for PhoneDose {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("PhoneDose")
    }
}

impl PhoneDose {
    pub fn write(&self) -> Map {
        let mut map = Map::new();
        for (key, value) in [
            ("t", Value::Str(self.t.clone())),
            ("name", Value::Str(self.name.clone())),
            ("status", Value::Str(self.status.to_owned())),
            ("dose", Value::Str(self.dose.clone())),
            ("app", Value::Str(self.app.clone())),
            ("amount", self.amount.clone()),
            ("unit", Value::Str(self.unit.clone())),
        ] {
            map.insert(key, value);
        }
        map
    }
}

/// The dose events of a watch summary, as wall times of `zone` (a time with no offset, or no zone: as given)
pub fn phone_doses(watch: &Value, zone: Option<&Zone>) -> Vec<PhoneDose> {
    phone_doses_of(watch, zone, &|_| true)
}

/// The day "YYYY-MM-DD" a dose's time starts with, as it was sent
fn sent_day(when: &str) -> Option<&str> {
    let day = when.get(..10)?;
    let shaped = day.bytes().enumerate().all(|(i, b)| match i {
        4 | 7 => b == b'-',
        _ => b.is_ascii_digit(),
    });
    shaped.then_some(day)
}

/// [`phone_doses`] of those sent with a day `keep` takes; one whose time starts with no day is read as every one is
pub(in crate::meds) fn phone_doses_of(
    watch: &Value,
    zone: Option<&Zone>,
    keep: &dyn Fn(&str) -> bool,
) -> Vec<PhoneDose> {
    let Value::Object(watch) = watch else {
        return Vec::new();
    };
    let Some(Value::Array(rows)) = watch.get("med_doses") else {
        return Vec::new();
    };
    let one = |row: &Value| {
        let Value::Array(row) = row else { return None };
        let (when, name, status) = (row.first()?, row.get(1)?, row.get(2)?);
        let status = match status {
            Value::Str(s) if s == "taken" => "taken",
            Value::Str(s) if s == "skipped" => "skipped",
            _ => return None,
        };
        let when = py_str(when);
        if sent_day(&when).is_some_and(|day| !keep(day)) {
            return None;
        }
        let mut x = DateTime::parse(&when.replace('Z', "+00:00"))?;
        if x.offset.is_some()
            && let Some(zone) = zone
        {
            x = zone.local(&x)?;
        }
        // one past any number is none; a float that is no finite number is kept, as the server does
        let amount = row
            .get(3)
            .filter(|v| real(v).is_some_and(|n| n.is_finite() || matches!(v, Value::Float(_))));
        let unit = row
            .get(4)
            .filter(|v| truthy(v))
            .map(py_str)
            .unwrap_or_default();
        let words = amount.and_then(real).map(|n| {
            let mut amount = Map::new();
            // twelve digits of it, so that 0.30000000000000004 is said as 0.3
            let n = parse_float(&pycompat::number::format_g(n, 12)).unwrap_or(n);
            amount.insert("amount", Value::Float(n));
            amount.insert("unit", Value::Str(unit.clone()));
            said(&Value::Object(amount))
        });
        let held = |v: Option<&Value>| v.filter(|v| truthy(v)).map(py_str);
        Some(PhoneDose {
            // the year unpadded, as the server's strftime writes it
            t: format!(
                "{}-{:02}-{:02}T{:02}:{:02}",
                x.date.year, x.date.month, x.date.day, x.hour, x.minute
            ),
            name: first(&held(Some(name)).unwrap_or_default(), 300).to_owned(),
            status,
            dose: words.unwrap_or_default(),
            app: held(row.get(5)).unwrap_or_else(|| "phone".to_owned()),
            amount: amount.cloned().unwrap_or(Value::Null),
            unit,
        })
    };
    rows.iter().filter_map(one).collect()
}

/// A strength as it's ordered
fn order(a: &Strength, b: &Strength) -> std::cmp::Ordering {
    a.number
        .total_cmp(&b.number)
        .then_with(|| a.unit.cmp(&b.unit))
}

/// The strengths a medication's name and titles say, sorted, each once: your own's in its latest title, of the
/// records' any they list as current
fn strengths_of(med: &Med) -> Vec<Strength> {
    let current = med.spans.iter().filter(|s| !s.till().is_empty());
    let titles = std::iter::once(med.name.as_str())
        .chain(med.spans.last().map(|s| s.title.as_str()))
        .chain(current.map(|s| s.title.as_str()));
    let mut all: Vec<Strength> = titles.flat_map(strength).collect();
    all.sort_by(order);
    all.dedup();
    all
}

fn alike(mine: &[Strength], said: &[Strength]) -> u8 {
    if mine.is_empty() || said.is_empty() {
        1
    } else if mine == said {
        2
    } else {
        let shared = |s: &Strength| mine.binary_search_by(|m| order(m, s)).is_ok();
        u8::from(said.iter().any(shared))
    }
}

/// Whether a phone's dose of that name is of the medication's strength: 2 the same, 0 another, 1 when either doesn't
/// say. `told`.
pub fn told(med: &Med, name: &str) -> u8 {
    alike(&strengths_of(med), &strength(name))
}

/// The last day a span runs to: no end, or a day and whether it's among them
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
enum Until<'a> {
    Day(&'a str, bool),
    Forever,
}

/// What is asked of a medication for each dose, worked out once
struct Known<'a> {
    med: &'a Med,
    /// Each span's first day, in order, with the furthest any span from that day or before runs to
    runs: Vec<(&'a str, Until<'a>)>,
    current: bool,
    unlisted: bool,
    strengths: Vec<Strength>,
    plain: String,
}

fn span_until(s: &Span) -> Until<'_> {
    let runs = match s.until.as_deref() {
        _ if s.open => Until::Forever,
        Some(until) if !until.is_empty() => Until::Day(until, false),
        _ if s.still() => Until::Forever,
        _ => Until::Day("", false),
    };
    runs.max(Until::Day(s.to.as_deref().unwrap_or_default(), true))
}

impl Known<'_> {
    /// 2 taken that day, 1 only no longer listed by then, 0 neither
    fn when(&self, day: Option<&str>) -> u8 {
        let begun = |day: &str| self.runs.partition_point(|(from, _)| *from <= day);
        let taken = match day {
            None => self.current,
            Some(day) => begun(day)
                .checked_sub(1)
                .and_then(|last| self.runs.get(last))
                .is_some_and(|(_, until)| match until {
                    Until::Forever => true,
                    Until::Day(end, with) => day < *end || *with && day == *end,
                }),
        };
        if taken {
            2
        } else {
            u8::from(self.unlisted && day.is_none_or(|day| begun(day) > 0))
        }
    }
}

fn plain_name(text: &str) -> String {
    join_words(&lower(text))
}

/// The key of the profile's medication a phone's dose of a name is of: `phone_med`
pub struct PhoneMed<'a> {
    fits: HashMap<String, Vec<usize>>,
    meds: Vec<Known<'a>>,
    said: HashMap<(String, Option<String>), String>,
}

impl<'a> PhoneMed<'a> {
    pub fn new<M: Borrow<Med>>(meds: &'a [M], today: Date) -> PhoneMed<'a> {
        let today = today.isoformat();
        let mut fits: HashMap<String, Vec<usize>> = HashMap::new();
        let mut known = Vec::new();
        for med in meds.iter().map(Borrow::borrow) {
            if med.key.is_empty() {
                continue;
            }
            let named = med_key(&med.name);
            let at = known.len();
            if named != med.key {
                fits.entry(named).or_default().push(at);
            }
            fits.entry(med.key.clone()).or_default().push(at);
            let mut runs: Vec<_> = med
                .spans
                .iter()
                .map(|s| (s.from.as_str(), span_until(s)))
                .collect();
            runs.sort_by(|a, b| a.0.cmp(b.0));
            let mut furthest = Until::Day("", false);
            for (_, until) in &mut runs {
                furthest = furthest.max(until.clone());
                until.clone_from(&furthest);
            }
            known.push(Known {
                med,
                runs,
                current: med.spans.iter().any(|s| s.runs_on(&today)),
                unlisted: lead(&med.spans).is_some_and(Span::unlisted),
                strengths: strengths_of(med),
                plain: plain_name(&med.name),
            });
        }
        PhoneMed {
            fits,
            meds: known,
            said: HashMap::new(),
        }
    }

    /// The medication a dose of `name` on `day` (none: now) is of; the name's own key where none fits it, or two alike
    pub fn key(&mut self, name: &str, day: Option<&str>) -> String {
        let asked = (name.to_owned(), day.map(str::to_owned));
        if let Some(key) = self.said.get(&asked) {
            return key.clone();
        }
        let key = self.find(name, day);
        self.said.insert(asked, key.clone());
        key
    }

    fn find(&self, name: &str, day: Option<&str>) -> String {
        let key = med_key(name);
        let of_name = strength(name);
        let plain = plain_name(name);
        let fits: Vec<(&Known<'_>, u8, u8)> = self
            .fits
            .get(&key)
            .into_iter()
            .flatten()
            .filter_map(|&i| self.meds.get(i))
            .map(|m| (m, m.when(day), alike(&m.strengths, &of_name)))
            .collect();
        // of those taken, how many don't say another strength
        let possible = fits
            .iter()
            .filter(|(_, when, told)| *when > 0 && *told > 0)
            .count();
        let rank = |&(m, when, told): &(&Known<'_>, u8, u8)| {
            let only = when > 0 && told == 2 && possible == 1;
            (
                when > 0,
                only,
                when,
                m.med.key == key,
                told,
                m.current,
                m.plain == plain,
            )
        };
        let mut best = None;
        let mut second = None;
        for fit in &fits {
            let ranked = rank(fit);
            if best.is_none_or(|(top, _)| ranked > top) {
                second = best.map(|(top, _)| top);
                best = Some((ranked, fit.0));
            } else if second.is_none_or(|next| ranked > next) {
                second = Some(ranked);
            }
        }
        match best {
            Some((ranked, m)) if second != Some(ranked) => m.med.key.clone(),
            _ => key,
        }
    }
}
