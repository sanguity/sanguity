//! A zone's VTIMEZONE, its changes written as yearly rules (`server/med_reminders.vtimezone`)

use std::collections::HashMap;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::zone::{Transition, Zone};

use super::{WEEK, ahead, fold, later, time_stamp, wall};

/// A UTC offset as TZOFFSETFROM and TZOFFSETTO write it
fn offset_text(offset: Offset) -> String {
    let sign = if offset.0 < 0 { '-' } else { '+' };
    let all = offset.0.unsigned_abs();
    let (hours, minutes, seconds) = (all / 3600, all % 3600 / 60, all % 60);
    let seconds = (seconds > 0).then(|| format!("{seconds:02}"));
    format!(
        "{sign}{hours:02}{minutes:02}{}",
        seconds.unwrap_or_default()
    )
}

/// A yearly rule: a month, which of its weekdays (-1 its last), the weekday and the time
#[derive(Clone, Copy, PartialEq, Eq)]
struct Rule {
    month: u8,
    nth: i8,
    weekday: u8,
    time: (u8, u8, u8),
}

impl Rule {
    fn of(local: &DateTime) -> Rule {
        let last = later(local.date, 7).is_none_or(|next| next.month != local.date.month);
        let nth = i8::try_from((local.date.day.saturating_sub(1)) / 7 + 1).unwrap_or(1);
        Rule {
            month: local.date.month,
            nth: if last { -1 } else { nth },
            weekday: local.date.weekday(),
            time: (local.hour, local.minute, local.second),
        }
    }
}

/// What makes one yearly change the same kind as another
#[derive(Clone, PartialEq, Eq, Hash)]
struct Kind<'a> {
    dst: bool,
    before: i32,
    after: i32,
    name: &'a str,
}

/// Consecutive yearly changes of one kind that follow one rule
struct Run<'a> {
    kind: Kind<'a>,
    rule: Rule,
    /// The first onset, on the clock before it
    first: DateTime,
    /// The last onset: in UTC, and its year on the clock before it
    last: (DateTime, u16),
    onsets: usize,
}

fn runs(changes: &[Transition]) -> Vec<Run<'_>> {
    let mut runs: Vec<Run<'_>> = Vec::new();
    // each kind's latest run
    let mut latest: HashMap<Kind<'_>, usize> = HashMap::new();
    for change in changes {
        let Some(local) = ahead(&change.at, change.before) else {
            continue;
        };
        let kind = Kind {
            dst: change.dst,
            before: change.before.0,
            after: change.after.0,
            name: &change.name,
        };
        let rule = Rule::of(&local);
        let going = latest.get(&kind).and_then(|&i| runs.get_mut(i));
        match going {
            Some(run) if run.rule == rule && run.last.1.checked_add(1) == Some(local.date.year) => {
                run.last = (change.at, local.date.year);
                run.onsets += 1;
            }
            _ => {
                latest.insert(kind.clone(), runs.len());
                runs.push(Run {
                    kind,
                    rule,
                    first: local,
                    last: (change.at, local.date.year),
                    onsets: 1,
                });
            }
        }
    }
    runs
}

/// The zone's one observance, where it changes in none of the years
fn unchanging(zone: &Zone, from: i32) -> Vec<String> {
    let noon = u16::try_from(from).ok().map(|year| DateTime {
        offset: Some(Offset(0, 0)),
        ..wall(
            Date {
                year,
                month: 1,
                day: 1,
            },
            12,
            0,
            0,
        )
    });
    let Some(noon) = noon else {
        return Vec::new();
    };
    let offset = zone.local(&noon).and_then(|t| t.offset);
    let offset = offset_text(offset.unwrap_or(Offset(0, 0)));
    let mut lines = vec![
        "BEGIN:STANDARD".to_owned(),
        "DTSTART:19700101T000000".to_owned(),
        format!("TZOFFSETFROM:{offset}"),
        format!("TZOFFSETTO:{offset}"),
    ];
    let name = zone.abbreviation(&noon).filter(|name| !name.is_empty());
    lines.extend(name.map(|name| format!("TZNAME:{name}")));
    lines.push("END:STANDARD".to_owned());
    lines
}

/// A VTIMEZONE of the zone over the years `from` to `to`, as folded content lines
pub fn vtimezone(zone: &Zone, from: i32, to: i32) -> String {
    let mut lines = vec![
        "BEGIN:VTIMEZONE".to_owned(),
        format!("TZID:{}", zone.name()),
    ];
    // from the year before, so an observance starts before the first event
    let changes = zone.transitions(from.saturating_sub(1), to);
    let runs = runs(&changes);
    if runs.is_empty() {
        lines.extend(unchanging(zone, from));
    }
    // each kind's last run is open-ended when it reaches the last year looked at
    let last_of: HashMap<&Kind<'_>, usize> =
        runs.iter().enumerate().map(|(i, r)| (&r.kind, i)).collect();
    for (i, run) in runs.iter().enumerate() {
        let observance = if run.kind.dst { "DAYLIGHT" } else { "STANDARD" };
        lines.push(format!("BEGIN:{observance}"));
        lines.push(format!("DTSTART:{}", time_stamp(&run.first)));
        lines.push(format!(
            "TZOFFSETFROM:{}",
            offset_text(Offset(run.kind.before, 0))
        ));
        lines.push(format!(
            "TZOFFSETTO:{}",
            offset_text(Offset(run.kind.after, 0))
        ));
        if run.onsets > 1 {
            let Rule {
                month,
                nth,
                weekday,
                ..
            } = run.rule;
            let weekday = WEEK.get(usize::from(weekday)).copied().unwrap_or_default();
            let mut rule = format!(
                "RRULE:FREQ=YEARLY;BYMONTH={month};BYDAY={nth}{}",
                weekday.to_ascii_uppercase()
            );
            let goes_on = last_of.get(&run.kind) == Some(&i) && i32::from(run.last.1) >= to;
            if !goes_on {
                rule += &format!(";UNTIL={}Z", time_stamp(&run.last.0));
            }
            lines.push(rule);
        }
        if !run.kind.name.is_empty() {
            lines.push(format!("TZNAME:{}", run.kind.name));
        }
        lines.push(format!("END:{observance}"));
    }
    lines.push("END:VTIMEZONE".to_owned());
    lines.iter().map(|line| fold(line)).collect()
}
