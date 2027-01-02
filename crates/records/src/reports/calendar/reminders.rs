//! What the medication schedule puts in a feed: a recurring event for each time of day of a line with Remind me on, and
//! an all-day one for each supply running low or that can't be counted (`server/med_reminders.py`, `server/supply.py`)

use std::collections::{BTreeMap, BTreeSet, HashMap};

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Int, Value, py_str, truthy as filled};
use pycompat::text::{first, strip};
use pycompat::zone::Zone;

use super::{
    CALENDAR_END, Event, FIRST_DAY, LAST_DAY, LeftOut, WEEK, When, feed_name, is_control,
    is_direction, items, later, minutes_on, object, said_of, text_of, time_stamp, unreadable,
    utc_stamp, wall,
};
use crate::assemble::Assembled;
use crate::error::{LogicError, Table};
use crate::meds::due::on_clock;
use crate::meds::list::{Med, directions, gaps, periods};
use crate::meds::schedule::{self, Course, Line, begins, clock_of, ends, said, stopped_at};
use crate::meds::supply::{self, Profile};
use crate::snapshot::ctx::{Ctx, Settings};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The day a "YYYY-MM-DD" names, or the first real day after it when it names none, by its text; none after 9999.
/// `_real`.
pub(super) fn real_day(day: &str) -> Result<Option<Date>, LogicError> {
    let parts: Vec<i64> = first(day, 10)
        .split('-')
        .map(|part| strip(part).parse())
        .collect::<Result<_, _>>()
        .map_err(|_| unreadable("med_reminders"))?;
    let &[year, month, day] = parts.as_slice() else {
        return Err(unreadable("med_reminders"));
    };
    if year < 1 {
        return Ok(Date::from_ordinal(1));
    }
    let (year, month, day) = match month {
        ..1 => (year, 1, 1),
        13.. => (year + 1, 1, 1),
        _ => (year, month, day),
    };
    let date =
        |year: i64, month: i64, day: i64| Date::parse(&format!("{year:04}-{month:02}-{day:02}"));
    Ok(date(year, month, day.max(1)).or_else(|| date(year + month / 12, month % 12 + 1, 1)))
}

/// The last real day of a time that ends on a "YYYY-MM-DD". `_real_last`.
fn real_last(day: &str) -> Result<Date, LogicError> {
    let Some(date) = real_day(day)? else {
        return Ok(CALENDAR_END);
    };
    if date.ordinal() == 1 || date.isoformat() == first(day, 10) {
        return Ok(date);
    }
    Ok(later(date, -1).unwrap_or(date))
}

/// The doses at one time, said. `together`.
fn together(amounts: &[String]) -> String {
    if let [one, rest @ ..] = amounts
        && !rest.is_empty()
        && rest.iter().all(|a| a == one)
    {
        let of = (!one.is_empty()).then(|| format!(" of {one}"));
        return format!("{} doses{}", amounts.len(), of.unwrap_or_default());
    }
    let none = amounts.iter().filter(|a| a.is_empty()).count();
    let mut said: Vec<String> = amounts.iter().filter(|a| !a.is_empty()).cloned().collect();
    if none > 0 && amounts.len() > 1 {
        said.push(match none {
            1 => "a dose without an amount".to_owned(),
            n => format!("{n} doses without an amount"),
        });
    }
    said.join(" and ")
}

/// A reminder's line as it is listed
struct Reminding<'a> {
    row: &'a Map,
    line: Line,
    /// Its days of the week, as listed
    days: Vec<&'a str>,
}

/// The DTSTART, DTEND and RRULE of one time of day of a reminder; none when it never happens. `recurrence`.
fn recurrence(
    reminding: &Reminding<'_>,
    at: &str,
    last_day: Option<Date>,
    zone: Option<&Zone>,
    from_day: Option<Date>,
) -> Result<Option<Vec<String>>, LogicError> {
    let unread = || unreadable("med_reminders");
    let days: &[&str] = if reminding.days.is_empty() {
        &WEEK
    } else {
        &reminding.days
    };
    let from = reminding.line.from.as_deref().and_then(Date::parse);
    let from = from.ok_or_else(unread)?;
    let begin = [Some(from), from_day, Some(FIRST_DAY)]
        .into_iter()
        .flatten()
        .max_by_key(Date::ordinal)
        .unwrap_or(from);
    if begin.ordinal() > LAST_DAY.ordinal() {
        return Ok(None);
    }
    let last_day = last_day.filter(|last| last.ordinal() <= LAST_DAY.ordinal());
    let wanted: Vec<usize> = days
        .iter()
        .map(|day| WEEK.iter().position(|w| w == day).ok_or_else(unread))
        .collect::<Result<_, _>>()?;
    let first_day = (0..7)
        .filter_map(|n| later(begin, n))
        .find(|day| wanted.contains(&usize::from(day.weekday())))
        .unwrap_or(begin);
    if last_day.is_some_and(|last| last.ordinal() < first_day.ordinal()) {
        return Ok(None);
    }
    let (hour, minute) = clock_of(at).ok_or_else(unread)?;
    let start = wall(first_day, hour, minute, 0);
    // a short block, so it shows as a time, not a busy hour
    let end = minutes_on(start, 15).ok_or_else(unread)?;
    let tzid = zone.map(|zone| format!(";TZID={}", zone.name()));
    let tzid = tzid.unwrap_or_default();
    let mut rule = if days.len() == 7 {
        "RRULE:FREQ=DAILY".to_owned()
    } else {
        format!(
            "RRULE:FREQ=WEEKLY;BYDAY={}",
            days.join(",").to_ascii_uppercase()
        )
    };
    if let Some(last) = last_day {
        // every instance on the last day is in
        let stop = wall(last, 23, 59, 59);
        let until = match zone {
            Some(zone) => utc_stamp(&zone.instant(&stop, false)).ok_or_else(unread)?,
            None => time_stamp(&stop),
        };
        rule += &format!(";UNTIL={until}");
    }
    Ok(Some(vec![
        format!("DTSTART{tzid}:{}", time_stamp(&start)),
        format!("DTEND{tzid}:{}", time_stamp(&end)),
        rule,
    ]))
}

/// A time a medication was taken: its first day, where there is more than one, and the last it is reminded of
type Window = (Option<Date>, Option<Date>);

/// The days a medication was taken, those not over: each with its first day, where there is more than one
fn windows(med: &Med, last_day: Option<Date>, today: Date) -> Result<Vec<Window>, LogicError> {
    let periods = periods(med);
    if periods.len() < 2 {
        return Ok(vec![(None, last_day)]);
    }
    let mut out = Vec::new();
    for (start, end) in &periods {
        let Some(start) = real_day(start)? else {
            continue;
        };
        let end = match end.as_deref().filter(|end| !end.is_empty()) {
            Some(end) => Some(real_last(end)?),
            None => None,
        };
        if end.is_some_and(|end| end.ordinal() < today.ordinal()) {
            continue;
        }
        let until = [last_day, end]
            .into_iter()
            .flatten()
            .min_by_key(Date::ordinal);
        out.push((Some(start), until));
    }
    Ok(out)
}

/// The day and the time "HH:MM", on a line's clock, that Stopped taking was pressed
fn pressed_at(med: &Med, zone: &Zone) -> Option<(Date, String)> {
    let stamp = format!("{:.0}", stopped_at(med)?.floor());
    let local = on_clock(stamp.parse().ok()?, zone)?;
    Some((local.date, format!("{:02}:{:02}", local.hour, local.minute)))
}

/// What the schedule puts in a feed: its events, and the years each zone they are in is needed for
#[derive(Default)]
pub(super) struct Reminders {
    pub(super) events: Vec<Event>,
    pub(super) zones: BTreeMap<String, (Zone, i32, i32)>,
}

/// What a feed says of its reminders
pub(super) struct Told<'a> {
    pub(super) full: bool,
    pub(super) today: Date,
    pub(super) server: &'a Zone,
    pub(super) there: &'a str,
    pub(super) link: Option<&'a str>,
}

impl Reminders {
    /// Takes in what one line gave
    fn add(&mut self, of: Reminders) {
        self.events.extend(of.events);
        for (name, (zone, from, to)) in of.zones {
            let held = self.zones.entry(name).or_insert_with(|| (zone, from, to));
            held.1 = held.1.min(from);
            held.2 = held.2.max(to);
        }
    }
}

impl Told<'_> {
    fn description(&self, amount: &str, dose: &str) -> String {
        if !self.full {
            return format!(
                "A reminder set in Sanguity. Details are in Sanguity{}",
                self.there
            );
        }
        let mut lines = vec!["A reminder set in Sanguity.".to_owned()];
        if !amount.is_empty() {
            lines.push(format!("Amount: {amount}"));
        }
        if !dose.is_empty() {
            lines.push(format!("As the records list it: {dose}"));
        }
        lines.extend(self.link.map(|link| format!("Open Sanguity: {link}")));
        lines.join("\n")
    }
}

/// The events of one reminding line, one for each time of day and each time its medication was taken. `feed_events`.
fn line_events(
    reminding: &Reminding<'_>,
    med: &Med,
    told: &Told<'_>,
    out: &mut Reminders,
) -> Result<(), LogicError> {
    let (line, row, today) = (&reminding.line, reminding.row, told.today);
    // not before its medication starts
    let Some(begin) = begins(line, med.start.as_deref()) else {
        return Ok(());
    };
    let Some(mut begin) = real_day(begin)?.filter(|d| d.ordinal() <= LAST_DAY.ordinal()) else {
        return Ok(());
    };
    // turned on again: from that day
    let again = items(row.get("resumed"))
        .iter()
        .filter_map(|pair| match pair {
            Value::Array(pair) => pair.get(1),
            _ => None,
        })
        .filter(|day| filled(day))
        .map(|day| Date::parse(&py_str(day)).ok_or_else(|| unreadable("med_reminders")))
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .max_by_key(Date::ordinal);
    if let Some(again) = again.filter(|again| again.ordinal() > begin.ordinal()) {
        begin = again;
    }
    let gaps = gaps(med);
    let course = Course::of(med, &gaps);
    let last_day = match ends(line, &course).filter(|(day, _)| !day.is_empty()) {
        Some((day, _)) => Some(real_last(day)?),
        None => None,
    };
    // no end: one kept until the calendar's last day
    let last_day = last_day.filter(|day| day.ordinal() <= LAST_DAY.ordinal());
    if last_day.is_some_and(|last| last.ordinal() < today.ordinal()) {
        return Ok(());
    }
    let zone = match row.get("tz") {
        Some(Value::Str(name)) if !name.is_empty() => Zone::named(name),
        _ => None,
    };
    if let Some(zone) = &zone {
        // as recurrence starts it
        let from = i32::from(begin.year.max(FIRST_DAY.year));
        let to = i32::from(today.year) + 2;
        let to = to.max(last_day.map_or(0, |d| i32::from(d.year)));
        let held = out
            .zones
            .entry(zone.name().to_owned())
            .or_insert_with(|| (zone.clone(), from, to));
        held.1 = held.1.min(from);
        held.2 = held.2.max(to);
    }
    let dose = if med.spans.is_empty() {
        String::new()
    } else {
        let words = directions(&med.spans, today);
        let words = words
            .chars()
            .filter(|&c| !is_control(c) && !is_direction(c));
        words.collect()
    };
    let mut at_times: IndexMap<&str, Vec<String>> = IndexMap::new();
    for (at, amount) in items(row.get("times"))
        .iter()
        .zip(items(row.get("amounts")))
    {
        let Value::Str(at) = at else {
            return Err(unreadable("med_reminders"));
        };
        at_times.entry(at).or_default().push(said(amount));
    }
    let windows = windows(med, last_day, today)?;
    let server = told.server;
    let pressed = pressed_at(med, zone.as_ref().unwrap_or(server));
    let id = text_of(row.get("id"));
    for (at, amounts) in at_times {
        for &(start, mut until) in &windows {
            if let (Some((day, time)), Some(last)) = (&pressed, until) {
                // pressed on the day before it, by this line's clock, too
                if (last.ordinal(), at) > (day.ordinal(), time.as_str()) {
                    until = later(*day, -i64::from(at > time.as_str()));
                }
            }
            let from_day = match (start, again) {
                (Some(start), Some(_)) if begin.ordinal() > start.ordinal() => Some(begin),
                (Some(start), _) => Some(start),
                (None, _) => Some(begin),
            };
            let Some(lines) = recurrence(reminding, at, until, zone.as_ref(), from_day)? else {
                continue;
            };
            let amount = feed_name(&together(&amounts));
            let mut name = feed_name(&med.name);
            if name.is_empty() {
                name = feed_name(&said_of(row.get("name")));
            }
            if name.is_empty() {
                name = "Medication".to_owned();
            }
            let summary = match (told.full, amount.as_str()) {
                (false, _) => "Medication".to_owned(),
                (true, "") => name,
                (true, amount) => format!("{name} \u{b7} {amount}"),
            };
            let mut ident = format!("reminder|{id}|{at}");
            if let Some(start) = start {
                ident += &format!("|{}", start.isoformat());
            }
            out.events.push(Event {
                ident,
                summary,
                description: told.description(&amount, &dose),
                when: When::Recurring(lines),
                location: None,
                tentative: false,
            });
        }
    }
    Ok(())
}

/// What the profile's schedule puts in a feed: of the lines with Remind me on, not paused and with times, of a
/// medication still in the records, that haven't ended before today. A line of them that can't be read is named in
/// `left_out` and gives nothing
pub(super) fn reminders(
    assembled: &Assembled,
    told: &Told<'_>,
    left_out: &mut Vec<LeftOut>,
) -> Result<Reminders, LogicError> {
    // two of one key, as only damaged records make: the later stands
    let meds: HashMap<&str, &Med> = assembled
        .medications()
        .iter()
        .filter(|m| !m.key.is_empty())
        .map(|m| (m.key.as_str(), m))
        .collect();
    let mut out = Reminders::default();
    for value in items(assembled.records().rest.get("reminders")) {
        let (Some(row), Some(line)) = (object(value), Line::of(value)) else {
            continue;
        };
        let med = line.med.as_deref().and_then(|med| meds.get(med).copied());
        // one of a medication no longer in the records, or held, says nothing
        let gone = line.med.is_some() && med.is_none_or(|med| med.held);
        let (true, false, Some(&Value::Int(Int::Small(id)))) =
            (line.reminds(), gone, row.get("id"))
        else {
            continue;
        };
        let left = LeftOut {
            table: Table("med_reminders"),
            id,
        };
        let (true, Some(med)) = (line.readable(), med) else {
            left_out.push(left);
            continue;
        };
        let days = items(row.get("days"))
            .iter()
            .filter_map(|day| match day {
                Value::Str(day) => Some(day.as_str()),
                _ => None,
            })
            .collect();
        let mut of_line = Reminders::default();
        match line_events(&Reminding { row, line, days }, med, told, &mut of_line) {
            Ok(()) => out.add(of_line),
            Err(LogicError::Unreadable(_)) => left_out.push(left),
            Err(e) => return Err(e),
        }
    }
    Ok(out)
}

/// A supply running low: its day, its identifier, its medication's name and the day it ends
type Low = (Date, String, String, String);

/// The supplies that have Remind me on: those running low, each on its day, soonest first, and the identifiers of those
/// that can't be counted, or not wholly. What can't be read of these is named in `left_out`
pub(super) fn supplies(
    assembled: &Assembled,
    rows: &Rows,
    (watch, lacks): (&Value, bool),
    (profile, today): (i64, Date),
    ctx: &Ctx<'_>,
    left_out: &mut Vec<LeftOut>,
) -> (Vec<Low>, Vec<String>) {
    let records = assembled.records();
    let listed = items(records.rest.get("reminders"));
    let own = items(records.rest.get("supply"));
    let lines = schedule::lines(listed);
    let phone = supply::phoned(watch, ctx.edition, ctx.zone);
    let of = Profile {
        medications: assembled.medications(),
        lines: &lines,
        doses: assembled.doses(),
        phone: &phone,
        own,
        unread: assembled.uncounted(lacks || supply::doses_unread(watch, ctx.edition)),
    };
    let counts = match own.iter().any(supply::asks) {
        true => {
            let settings = Settings::resolve(rows, Some(profile), None, ctx.edition);
            supply::estimate(&of, today, supply::lead_of(&settings), ctx.zone)
        }
        false => Vec::new(),
    };
    let unread: BTreeSet<&str> = counts
        .iter()
        .filter(|e| supply::remind_unread(e))
        .map(|e| e.key.as_str())
        .collect();
    let (its_lines, its_own) =
        supply::unread_rows(listed, &of, &unread.iter().copied().collect(), today);
    let of_table = |table: &'static str, ids: Vec<i64>| {
        ids.into_iter().map(move |id| LeftOut {
            table: Table(table),
            id,
        })
    };
    for left in of_table("med_reminders", its_lines).chain(of_table("med_supply", its_own)) {
        if !left_out.contains(&left) {
            left_out.push(left);
        }
    }
    // not the running-low one's, which may be there beside it
    let uncounted = unread.iter().map(|key| format!("supply|{key}|unread"));
    let uncounted = uncounted.collect();
    let mut due: Vec<Low> = counts
        .into_iter()
        .filter_map(|e| {
            let day = supply::remind_day(&e, today)?;
            let ident = format!("supply|{}", e.key);
            Some((day, ident, feed_name(&e.name), e.end?))
        })
        .collect();
    due.sort_by(|a, b| (a.0.ordinal(), &a.1).cmp(&(b.0.ordinal(), &b.1)));
    (due, uncounted)
}
