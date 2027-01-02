//! The doses near one that is logged, which a page that didn't show them is told of first (0.4.2's `med_log.unseen`,
//! `phone_on` and `said_unseen`)

use std::collections::{HashMap, HashSet};
use std::fmt;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Value, py_str};
use pycompat::text::{first, lower};
use pycompat::zone::Zone;
use records::meds::doses::{Entry, PhoneMed, matched, phone_doses};
use records::meds::list::Med;

use super::rules::digits;
use super::{named_only, pairs};

/// More of one medication in a day than this isn't a person's doses: none of a phone's is asked about, so that one can
/// still be logged
const PHONE_ASKED: usize = 100;
/// The doses a refusal names, and so gives the ids of: the person knows of no more than those
const UNSEEN_NAMED: usize = 3;

const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

named_only!(Near);

/// A dose there is already of the medication one is logged of, typed or the phone's
pub(super) struct Near {
    /// Its number, or for the phone's its minute since 1970, negated
    pub(super) id: i64,
    pub(super) entry: Entry,
    pub(super) by: String,
    /// The app that sent it, for the phone's
    pub(super) app: String,
}

/// The day before a day, it and the day after: none before the calendar's first
pub(super) fn about(day: Date) -> Vec<Date> {
    let n = day.ordinal();
    (n - 1..=n + 1).filter_map(Date::from_ordinal).collect()
}

pub(super) fn isos(days: &[Date]) -> Vec<String> {
    days.iter().map(Date::isoformat).collect()
}

/// The phone's doses of the medication `med` on a day, and the day before and after, on `zone`'s clock, oldest first;
/// None of a day with more than [`PHONE_ASKED`]. None at all where one's time can't be told. `phone_on`
pub(super) fn phones(
    sent: &[Value],
    meds: &[Med],
    med: &str,
    day: Date,
    (zone, today): (&Zone, Date),
) -> Option<Vec<Near>> {
    let days = about(day);
    let near: HashSet<String> = days.iter().flat_map(|d| isos(&about(*d))).collect();
    let days = isos(&days);
    let of_near = |row: &&Value| match row {
        Value::Array(row) => row
            .first()
            .is_some_and(|when| near.contains(first(&py_str(when), 10))),
        _ => false,
    };
    let rows = sent.iter().filter(of_near).cloned().collect();
    let rows = Value::Object(pairs([("med_doses", Value::Array(rows))]));
    let mut found = phone_doses(&rows, Some(zone));
    found.retain(|dose| days.iter().any(|day| day == first(&dose.t, 10)));
    if found.is_empty() {
        return Some(Vec::new());
    }
    let mut named = PhoneMed::new(meds, today);
    let mut out = Vec::new();
    for dose in &found {
        if named.key(&dose.name, Some(first(&dose.t, 10))) != med {
            continue;
        }
        let wall = DateTime::parse(&dose.t)?;
        let minute = zone.instant(&wall, false).to_utc()?;
        out.push(Near {
            id: -minutes_since_1970(&minute),
            entry: dose.into(),
            by: String::new(),
            app: first(&dose.app, 60).to_owned(),
        });
    }
    let mut of_day: HashMap<String, usize> = HashMap::new();
    for near in &out {
        let day = first(&near.entry.t, 10).to_owned();
        *of_day.entry(day).or_default() += 1;
    }
    out.retain(|near| {
        of_day
            .get(first(&near.entry.t, 10))
            .is_some_and(|&n| n <= PHONE_ASKED)
    });
    out.sort_by(|a, b| a.entry.t.cmp(&b.entry.t));
    Some(out)
}

fn minutes_since_1970(utc: &DateTime) -> i64 {
    const EPOCH: i64 = 719_163;
    (utc.date.ordinal() - EPOCH) * 1440 + i64::from(utc.hour) * 60 + i64::from(utc.minute)
}

/// Those of `held`, by their places, that the page didn't show: of the day of `dose`, and one of the day before or after
/// that stands for the scheduled time `dose` is for, beside the doses the page showed. `sched` gives the times of the
/// three days, and is asked only where a dose of another day wasn't shown. `unseen`
pub(super) fn unseen<E>(
    held: &[Near],
    dose: &Entry,
    seen: &HashSet<i64>,
    sched: impl FnOnce() -> Result<Vec<String>, E>,
) -> Result<Vec<usize>, E> {
    let day = first(&dose.t, 10);
    let on_day = |near: &Near| first(&near.entry.t, 10) == day;
    let new = |near: &&Near| !seen.contains(&near.id);
    let mut told: HashSet<i64> = held
        .iter()
        .filter(|near| on_day(near))
        .filter(new)
        .map(|near| near.id)
        .collect();
    if held.iter().any(|near| !on_day(near) && new(&near)) {
        let sched = sched()?;
        let all: Vec<Entry> = held.iter().map(|near| near.entry.clone()).collect();
        let (given, _) = matched(&sched, &all);
        // with those told known, it may be for another time, given too: said at once, so that the next press logs it
        loop {
            let shown = held
                .iter()
                .filter(|near| seen.contains(&near.id) || told.contains(&near.id));
            let mut shown: Vec<Entry> = shown.map(|near| near.entry.clone()).collect();
            let mine = shown.len();
            shown.push(dose.clone());
            let (stands, _) = matched(&sched, &shown);
            let at = sched.iter().zip(&stands).find(|(_, n)| **n == Some(mine));
            let Some((at, _)) = at else { break };
            let more: Vec<i64> = sched
                .iter()
                .zip(&given)
                .filter(|(time, _)| *time == at)
                .filter_map(|(_, n)| Some(held.get((*n)?)?.id))
                .filter(|id| !seen.contains(id) && !told.contains(id))
                .collect();
            if more.is_empty() {
                break;
            }
            told.extend(more);
        }
    }
    Ok(held
        .iter()
        .enumerate()
        .filter(|(_, near)| told.contains(&near.id))
        .map(|(at, _)| at)
        .collect())
}

/// "Nov 15, 7:10 AM, taken": when a dose was and what of it, its day where that isn't `today`. None where its time isn't
/// one. `format`: the person's date format
fn said_when(near: &Near, today: Date, format: &str) -> Option<String> {
    let chars: Vec<char> = near.entry.t.chars().collect();
    let day = Date::parse(first(&near.entry.t, 10))?;
    let hour = digits(chars.get(11..13)?)?;
    let minute: String = chars.iter().skip(14).take(2).collect();
    let half = if hour < 12 { "AM" } else { "PM" };
    let hour = match hour % 12 {
        0 => 12,
        hour => hour,
    };
    let status = py_str(&near.entry.status);
    let status = match status.as_str() {
        "late" => "taken late".to_owned(),
        status => lower(status),
    };
    let at = format!("{hour}:{minute} {half}, {status}");
    if day == today {
        return Some(at);
    }
    let month = MONTHS.get(usize::from(day.month).checked_sub(1)?)?;
    let mut said = match format {
        "ymd" => day.isoformat(),
        "dmy" => format!("{} {month}", day.day),
        _ => format!("{month} {}", day.day),
    };
    if day.year != today.year && format != "ymd" {
        said += &format!(" {}", day.year);
    }
    Some(format!("{said}, {at}"))
}

/// What is said of doses the page didn't show, nothing having been logged, and the ids of those it names. `said_unseen`
pub(super) fn said_unseen(
    doses: &[&Near],
    today: Date,
    format: &str,
) -> Option<(String, Vec<i64>)> {
    let named = doses.get(..UNSEEN_NAMED).unwrap_or(doses);
    let when = |near: &Near| said_when(near, today, format);
    let said = if let [near] = doses {
        let when = when(near)?;
        let what = match (near.by.as_str(), near.app.as_str()) {
            ("", "") => format!("A dose of this is logged ({when})"),
            ("", app) => format!("A dose of this came from {app} ({when})"),
            (by, _) => format!("{by} logged a dose of this ({when})"),
        };
        format!("Not logged. {what}, which this page didn't show.")
    } else {
        let each = named.iter().map(|near| {
            let when = when(near)?;
            Some(match (near.by.as_str(), near.app.as_str()) {
                ("", "") => when,
                ("", app) => format!("{when}, from {app}"),
                (by, _) => format!("{when}, by {by}"),
            })
        });
        let each = each.collect::<Option<Vec<_>>>()?.join("; ");
        let more = match doses.len() - named.len() {
            0 => String::new(),
            more => format!("; and {more} more"),
        };
        let n = doses.len();
        format!("Not logged. This page didn't show {n} logged doses of this: {each}{more}.")
    };
    Some((said, named.iter().map(|near| near.id).collect()))
}

#[cfg(test)]
#[path = "../../../tests/unit/doses_near.rs"]
mod tests;
