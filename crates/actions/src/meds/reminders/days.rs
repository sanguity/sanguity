//! What a change to a line leaves of the days before it, and when a line that ended runs again
//! (`med_reminders.counted_from`, `.after_kept`, `.logged_today`, `.turned_on`)

use pycompat::date::{Date, DateTime};
use pycompat::json::{Object, Value, truthy};
use pycompat::text::first;
use pycompat::zone::Zone;
use records::meds::doses::{Entry, PhoneDose, PhoneMed, doses, matched, scheduled};
use records::meds::list::{Med, gaps, taken_on};
use records::meds::schedule::{Course, Line, stopped_on};
use records::snapshot::rows::MedDoseRow;
use store::rows::ProfileId;
use store::rows::entries::med_doses;
use store::tx::Read;

use super::held::{Held, said};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::settings::same;

/// The times a line was turned on again that are kept
pub(crate) const RESUMED_MAX: usize = 50;

const KEEPS_ITS_DAYS: &str = "The days before this one starts keep the schedule they had, so its until date can't be \
                              before it starts. To end it sooner, remove it.";

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

/// The day `n` days from `day`; `Unreadable` past the calendar's ends
fn shift(day: Date, n: i64) -> Result<Date, ActionError> {
    Date::from_ordinal(day.ordinal().saturating_add(n)).ok_or(ActionError::Unreadable)
}

fn parsed(day: &str) -> Result<Date, ActionError> {
    Date::parse(day).ok_or(ActionError::Unreadable)
}

fn on(line: &Object, key: &str) -> bool {
    line.get(key).is_some_and(truthy)
}

fn items<'a>(line: &'a Object, key: &str) -> &'a [Value] {
    match line.get(key) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// What a line gives on its days: its times with their amounts, and the days; None for As needed, which gives none
fn gives(line: &Object) -> Option<(Value, Vec<String>)> {
    if on(line, "asneeded") {
        return None;
    }
    let times = items(line, "times");
    let amounts = items(line, "amounts");
    let amounts = if amounts.len() == times.len() {
        amounts
    } else {
        &[]
    };
    let slots = times.iter().enumerate().map(|(i, time)| {
        let mut amount = Object::new();
        amount.insert("amount", Value::Null);
        amount.insert("unit", text(""));
        if let Some(Value::Object(held)) = amounts.get(i) {
            for (key, value) in held {
                amount.insert(key.as_str().to_owned(), value.clone());
            }
        }
        Value::Array(vec![time.clone(), Value::Object(amount)])
    });
    let slots = Value::Array(slots.collect());
    let named = |d: &Value| match d {
        Value::Str(d) => Some(d.clone()),
        _ => None,
    };
    let mut days: Vec<String> = items(line, "days").iter().filter_map(named).collect();
    if days.is_empty() {
        days = ["mo", "tu", "we", "th", "fr", "sa", "su"]
            .map(str::to_owned)
            .to_vec();
    }
    days.sort_unstable();
    Some((slots, days))
}

fn gives_the_same(a: &Object, b: &Object) -> bool {
    match (gives(a), gives(b)) {
        (None, None) => true,
        (Some((a, a_days)), Some((b, b_days))) => same(&a, &b) && a_days == b_days,
        _ => false,
    }
}

/// The lines that keep the days before the changes already made to `line`, oldest first: of its medication, made when
/// it was by whoever made it, changed since, and ended before it starts
pub(super) fn earlier<'a>(all: &'a [Held], line: &Held) -> Vec<&'a Held> {
    let starts = said(&line.body, "from").unwrap_or_default();
    let of = all.iter().filter(|x| {
        x.id != line.id
            && x.body.get("med") == line.body.get("med")
            && x.made == line.made
            && x.changed.is_some_and(|at| at != 0)
            && said(&x.body, "from").is_some()
            && said(&x.body, "until").is_some_and(|until| until < starts)
    });
    of.collect()
}

/// What a dose logged is held against
pub(super) struct Logged<'a> {
    pub(super) meds: &'a [Med],
    /// The doses the phone sent, on the line's clock
    pub(super) sent: &'a [PhoneDose],
    /// Every line of the profile
    pub(super) lines: &'a [Held],
}

/// The profile's doses typed in of one medication, on the clock of `zone` where both have one
fn typed(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    med: &str,
    zone: Option<&Zone>,
) -> Result<Vec<Entry>, ActionError> {
    let mut rows = Vec::new();
    for row in med_doses::of_profile(r, p)? {
        let row = row?;
        // whether one that can't be read is of today isn't known, so nothing is changed by guessing
        let body = r.open(&row.body).map_err(|_| ActionError::Unreadable)?;
        rows.push(MedDoseRow {
            id: row.id,
            profile_id: p.0,
            body: body.0,
            created_by: row.made.user,
            created_name: "".into(),
            created: row.made.at,
            changed_by: None,
            changed_name: None,
            changed: None,
        });
    }
    let mut out = Vec::new();
    for dose in doses(&rows, &|_| String::new(), &d.ctx(c))? {
        if !matches!(&dose.med, Value::Str(of) if of == med) {
            continue;
        }
        let mut entry = Entry::from(&dose);
        let theirs = match &dose.tz {
            Value::Str(tz) => Zone::named(tz),
            _ => None,
        };
        if let (Some(zone), Some(theirs)) = (zone, theirs)
            && zone.name() != theirs.name()
        {
            // logged on another clock: read on the line's
            let wall = DateTime::parse(&entry.t).ok_or(ActionError::Unreadable)?;
            let there = theirs.instant(&wall, false);
            let t = zone.local(&there).ok_or(ActionError::Unreadable)?;
            entry.t = format!("{}T{:02}:{:02}", t.date.isoformat(), t.hour, t.minute);
        }
        out.push(entry);
    }
    Ok(out)
}

/// Whether a dose of a line's medication is logged on `today`, its day, that is one of the line's, or none of
/// another's, as Today matches them; an As needed dose aside. `kept`: the lines that keep its days before, one of which
/// gives today after a change made today
pub(super) fn logged_today(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    line: &Held,
    (today, kept): (Date, &[&Held]),
    of: &Logged<'_>,
) -> Result<bool, ActionError> {
    let iso = today.isoformat();
    let med = said(&line.body, "med").unwrap_or_default();
    let today_s = |x: &Held| {
        !on(&x.body, "asneeded")
            && said(&x.body, "from").is_some_and(|from| from <= iso.as_str())
            && said(&x.body, "until").is_some_and(|until| iso.as_str() <= until)
    };
    let kept: Vec<&Object> = kept
        .iter()
        .filter(|x| today_s(x))
        .map(|x| &x.body)
        .collect();
    if on(&line.body, "asneeded") && kept.is_empty() {
        return Ok(false);
    }
    let times: Vec<&Value> = std::iter::once(&line.body)
        .chain(kept)
        .flat_map(|x| items(x, "times"))
        .collect();
    let found = of.meds.iter().rev().find(|m| m.key == med);
    let gaps = found.map(gaps).unwrap_or_default();
    let course = found.map_or_else(Course::default, |med| Course::of(med, &gaps));
    let lines: Vec<Line> = of
        .lines
        .iter()
        .filter(|x| said(&x.body, "med") == Some(med))
        .filter_map(|x| Line::of(&Value::Object(x.listed.clone())))
        .collect();
    let (mut sched, mut near) = (Vec::new(), Vec::new());
    for n in [-1, 0, 1] {
        let day = shift(today, n)?;
        let day_s = day.isoformat();
        let given = scheduled(&lines, day, &course);
        sched.extend(given.iter().map(|(time, _)| format!("{day_s}T{time}")));
        near.push(day_s);
    }
    let zone = said(&line.body, "tz").and_then(Zone::named);
    let mut logged = typed(d, r, c, p, med, zone.as_ref())?;
    let day_of = |t: &str| first(t, 10).to_owned();
    logged.retain(|dose| near.contains(&day_of(&dose.t)));
    let mut named = PhoneMed::new(of.meds, c.day_in(c.zone));
    for dose in of.sent {
        let day = day_of(&dose.t);
        if near.contains(&day) && named.key(&dose.name, Some(&day)) == med {
            logged.push(dose.into());
        }
    }
    let (got, other) = matched(&sched, &logged);
    let its_own = sched.iter().zip(got).any(|(at, dose)| {
        dose.is_some()
            && at.split_once('T').is_some_and(|(day, time)| {
                day == iso
                    && times
                        .iter()
                        .any(|t| matches!(t, Value::Str(t) if t == time))
            })
    });
    let none_s = other
        .iter()
        .filter_map(|&i| logged.get(i))
        .any(|dose| day_of(&dose.t) == iso && !dose.asneeded);
    Ok(its_own || none_s)
}

/// The id of a line and the until it has now, or none where nothing is left of it
pub(super) type Sooner = (i64, Option<String>);

/// A changed line, and the lines keeping the days before its earlier changes that end sooner for it, so that no day is
/// given by both: the days before today, and today with a dose of it logged, keep what they gave. The words it is
/// refused in where it would end before it starts
pub(crate) fn after_kept(
    mut line: Object,
    today: Date,
    logged: bool,
    kept: &[(i64, String, String)],
) -> Result<Result<(Object, Vec<Sooner>), &'static str>, ActionError> {
    let last = kept.iter().map(|(_, _, until)| until.as_str()).max();
    let last = last.unwrap_or_default();
    let from = said(&line, "from").unwrap_or_default().to_owned();
    if from.as_str() > last {
        return Ok(Ok((line, Vec::new())));
    }
    let through = shift(today, -i64::from(!logged))?.isoformat();
    let keep = parsed(last.min(through.as_str()))?;
    let start = from.max(shift(keep, 1)?.isoformat());
    if said(&line, "until").is_some_and(|until| until < start.as_str()) {
        return Ok(Err(KEEPS_ITS_DAYS));
    }
    let before = shift(parsed(&start)?, -1)?.isoformat();
    let sooner = kept
        .iter()
        .filter(|(_, _, until)| *until > before)
        .map(|(id, from, _)| (*id, (*from <= before).then(|| before.clone())))
        .collect();
    line.insert("from", text(start));
    Ok(Ok((line, sooner)))
}

/// A change to a line counts from the day it is made: the line as it was for the days before, or none, and the line as
/// it is kept from then on. `paused`: whether it was. `logged`: a dose of today's is logged already, so today keeps the
/// line as it was
pub(crate) fn counted_from(
    was: &Object,
    paused: bool,
    mut line: Object,
    today: Date,
    logged: bool,
) -> Result<(Option<Object>, Object), ActionError> {
    let now = today.isoformat();
    let Some(start) = said(was, "from").filter(|start| *start <= now.as_str()) else {
        return Ok((None, line));
    };
    if paused && !on(was, "asneeded") || gives_the_same(was, &line) {
        return Ok((None, line));
    }
    let from = said(&line, "from").unwrap_or_default().to_owned();
    let until = said(&line, "until").map(str::to_owned);
    let ends_before = |day: &str| until.as_deref().is_some_and(|until| until < day);
    let mut day = if from.as_str() > start {
        from.clone()
    } else {
        now.clone()
    };
    if logged && day <= now && !ends_before(&now) {
        day = shift(today, 1)?.isoformat();
        if ends_before(&day) {
            // it ends today: today as it was, and nothing after
            for key in ["times", "amounts", "days", "asneeded", "dose"] {
                line.insert(key, was.get(key).cloned().unwrap_or(Value::Null));
            }
            line.insert("from", text(start));
            return Ok((None, line));
        }
    }
    if start >= day.as_str() || ends_before(&day) {
        return Ok((None, line));
    }
    let last = shift(parsed(&day)?, -1)?.isoformat();
    let mut before = was.clone();
    let ended = said(was, "until").map_or(last.as_str(), |until| until.min(last.as_str()));
    before.insert("from", text(start.min(from.as_str())));
    before.insert("until", text(ended));
    line.insert("from", text(day));
    Ok((Some(before), line))
}

/// A line as someone sets it, changes it or turns it on, on `day` (none: a new line): it keeps what the records say now,
/// and one that had ended runs again from that day. As it was when the records don't list its medication
pub(super) fn turned_on(
    mut line: Object,
    med: Option<&Med>,
    day: Option<Date>,
    today: Date,
) -> Result<Object, ActionError> {
    let Some((med, known)) = med.and_then(|m| Some((m, taken_on(m, day.unwrap_or(today))?))) else {
        return Ok(line);
    };
    let gaps = gaps(med);
    let as_read = Line::of(&Value::Object(line.clone())).ok_or(ActionError::Unreadable)?;
    let ended = stopped_on(&as_read, &Course::of(med, &gaps));
    let or_null = |day: Option<String>| day.map_or(Value::Null, Value::Str);
    let taken = known.taken.into_iter().map(|t| {
        let mut one = Object::new();
        one.insert("strength", text(t.strength));
        one.insert("stopped", or_null(t.stopped));
        one.insert("end", or_null(t.end));
        Value::Object(one)
    });
    let taken = Value::Array(taken.collect());
    let mut answered = Object::new();
    answered.insert("latest", text(known.latest));
    answered.insert("taken", taken);
    line.insert("answered", Value::Object(answered));
    if let (Some(day), Some(ended)) = (day.map(|day| day.isoformat()), ended)
        && ended < day.as_str()
    {
        resumed(&mut line, ended, &day)?;
    }
    Ok(line)
}

/// Notes that a line that ended on a day runs again from another: the latest times are kept
pub(crate) fn resumed(line: &mut Object, ended: &str, day: &str) -> Result<(), ActionError> {
    let mut times = match line.get("resumed").filter(|v| truthy(v)) {
        None => Vec::new(),
        Some(Value::Array(times)) => times.clone(),
        Some(_) => return Err(ActionError::Unreadable),
    };
    times.push(Value::Array(vec![text(ended), text(day)]));
    let over = times.len().saturating_sub(RESUMED_MAX);
    times.drain(..over);
    line.insert("resumed", Value::Array(times));
    Ok(())
}
