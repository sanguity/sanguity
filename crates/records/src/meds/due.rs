//! What is due to be said now: the doses and the supplies running low that a sender would tell each person of
//! (`server/notify.py`'s due half)

use std::collections::hash_map::Entry as Vacancy;
use std::collections::{HashMap, HashSet};

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value};
use pycompat::text::{decimal, first};
use pycompat::zone::Zone;
use vault::lookup::CalendarIds;

pub use super::doses::Medicines;

use super::doses::{Dose, PhoneDose, PhoneMed, Timetable, phone_doses_of, told};
use super::list::{Med, gaps, truthy};
use super::schedule::{self, Course, Line, clock_of, stopped_at};
use super::supply::{self, Profile, Unread};
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::{Ctx, Settings};
use crate::snapshot::rows::Rows;

/// Seconds: a dose whose time passed longer ago than this when first looked for isn't told of
const WINDOW: i64 = 15 * 60;
/// Minutes either side of a scheduled time in which a dose with no time of the schedule may be that one
const NEAR: i64 = 120;
/// Such a dose is a time still to come only within this many minutes
const SOON: i64 = 30;
/// Seconds: a dose timed longer than this after it was logged says another day's
const AHEAD: i64 = 5 * 60;
/// Seconds: the phone's dose this near a typed one, or the moment that was logged, may be the same one
const TWICE: i64 = 15 * 60;
/// The local hour from which a supply running low is told of
const REFILL_FROM: u8 = 9;
/// 1 January 1970 as a day of the calendar
const EPOCH: i64 = 719_163;
/// Days either side of the moments asked about whose doses of the phone are read: a day as sent is at most two from the
/// one it falls on in another zone, and a dose two days from a moment's is looked at
const SENT_DAYS: i64 = 4;

/// A dose time of a schedule line that reminds
#[derive(Clone, PartialEq, Eq)]
pub struct Moment {
    /// The line's id
    pub line: i64,
    pub day: Date,
    /// "HH:MM" on the line's clock
    pub time: String,
    /// The moment, in seconds since 1970
    pub at: i64,
}

/// The type's name only: it says when a person takes something
impl std::fmt::Debug for Moment {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Moment")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Doses,
    Refills,
}

/// A notification to make, for one person
#[derive(Clone, PartialEq, Eq)]
pub struct Due {
    pub kind: Kind,
    /// Unique in `notify_sent`
    pub key: String,
    pub user: i64,
    pub profile: i64,
}

/// The type's name only: it says who is told what
impl std::fmt::Debug for Due {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Due")
    }
}

/// The dose times found, and the ids of the schedule lines that remind and can't be read, which gave none
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct DoseTimes {
    pub moments: Vec<Moment>,
    pub left_out: Vec<i64>,
}

/// The notifications to make, and the ids of the rows that can't be read
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct DueNow {
    pub due: Vec<Due>,
    /// The schedule lines that remind, which gave none, and those a supply can't be counted for
    pub left_out: Vec<i64>,
    /// The supply settings
    pub supply_left_out: Vec<i64>,
    /// The other rows a supply can't be counted for, each by its table: typed doses, records, corrections and entries
    pub rest_left_out: Vec<(Table, i64)>,
}

/// What the key of a notification that a supply can't be counted has where a running-low one has its end
const UNREAD: &str = "unread";

/// What a notification of a supply says, by its key, `{name}` being the profile's: `notify.TEXTS`, and as much of a
/// supply that can't be counted. `{med}` only for a person who ticked Say which medication, `named`
pub fn refill_words(key: &str, named: bool) -> &'static str {
    let unread = key.split(':').nth(3) == Some(UNREAD);
    match (unread, named) {
        (false, false) => "Sanguity: a supply is running low for {name}",
        (false, true) => "Sanguity: {med} is running low for {name}",
        (true, false) => "Sanguity: a supply can't be counted for {name}",
        (true, true) => "Sanguity: {med} can't be counted for {name}",
    }
}

fn unreadable(table: &'static str) -> LogicError {
    LogicError::Unreadable(Table(table))
}

/// Seconds from 1970 of a time with an offset
fn seconds(time: &DateTime) -> Option<i64> {
    let utc = time.to_utc()?;
    let days = utc.date.ordinal() - EPOCH;
    let clock = i64::from(utc.hour) * 3600 + i64::from(utc.minute) * 60 + i64::from(utc.second);
    Some(days * 86_400 + clock)
}

/// The day and the hour on a zone's clock at a moment
pub(crate) fn on_clock(moment: i64, zone: &Zone) -> Option<DateTime> {
    let day = Date::from_ordinal(EPOCH.checked_add(moment.div_euclid(86_400))?)?;
    let past = moment.rem_euclid(86_400);
    let utc = DateTime {
        date: day,
        hour: u8::try_from(past / 3600).ok()?,
        minute: u8::try_from(past / 60 % 60).ok()?,
        second: u8::try_from(past % 60).ok()?,
        micro: 0,
        offset: Some(pycompat::date::Offset(0, 0)),
    };
    zone.local(&utc)
}

/// The moment a wall-clock time "HH:MM" of a day is in a zone. `_at`.
fn moment_of(day: Date, time: &str, zone: &Zone) -> Option<i64> {
    let (hour, minute) = clock_of(time)?;
    let wall = DateTime {
        date: day,
        hour,
        minute,
        second: 0,
        micro: 0,
        offset: None,
    };
    seconds(&zone.instant(&wall, false))
}

fn days_around(day: Date, by: i64) -> impl Iterator<Item = Date> {
    (-by..=by).filter_map(move |n| Date::from_ordinal(day.ordinal() + n))
}

/// A person who turned a kind of notification on and can still see the profile
struct Wanting {
    user: i64,
    created: i64,
    /// Where its choice stands among the rows, which settles who of two that asked in one second is the first
    row: usize,
}

/// `_WANTED`, by user
fn wanting(rows: &Rows, profile: i64, kind: &str) -> Vec<Wanting> {
    let members: HashSet<i64> = rows
        .memberships
        .iter()
        .filter(|m| m.profile_id == profile)
        .map(|m| m.user_id)
        .collect();
    let enabled: HashSet<i64> = rows
        .users
        .iter()
        .filter(|u| u.disabled == 0)
        .map(|u| u.id)
        .collect();
    let mut all: Vec<Wanting> = rows
        .notify_optins
        .iter()
        .enumerate()
        .filter(|(_, o)| {
            o.profile_id == profile
                && &*o.kind == kind
                && members.contains(&o.user_id)
                && enabled.contains(&o.user_id)
        })
        .map(|(row, o)| Wanting {
            user: o.user_id,
            created: o.created,
            row,
        })
        .collect();
    all.sort_by_key(|w| w.user);
    all
}

/// The time zone of the first who asked for a kind, where they set one that is known
fn first_persons(rows: &Rows, ctx: &Ctx<'_>, people: &[Wanting]) -> Option<Zone> {
    let first = people.iter().min_by_key(|w| (w.created, w.row))?;
    let settings = Settings::resolve(rows, None, Some(first.user), ctx.edition);
    Zone::named(settings.text("dates.timeZone"))
}

/// A listed schedule line, and the clock its times are on
struct Reminder<'z> {
    id: i64,
    line: Line,
    /// The zone it names, as stored
    tz: Value,
    /// None: the server's
    zone: Option<&'z Zone>,
}

/// The profile's schedule lines, and the zones they name
fn reminders<T>(
    listed: &[Value],
    rows: &Rows,
    ctx: &Ctx<'_>,
    then: impl FnOnce(&[Reminder<'_>]) -> T,
) -> T {
    let tz_of = |value: &Value| match value {
        Value::Object(row) => row.get("tz").cloned().unwrap_or(Value::Null),
        _ => Value::Null,
    };
    let mut named: HashMap<&str, Option<Zone>> = HashMap::new();
    for value in listed {
        let Value::Object(row) = value else { continue };
        if let Some(Value::Str(name)) = row.get("tz") {
            named.entry(name).or_insert_with(|| Zone::named(name));
        }
    }
    let profile = rows.profiles.first().map(|p| p.id).unwrap_or_default();
    let otherwise = first_persons(rows, ctx, &wanting(rows, profile, "doses"));
    let one = |value: &Value| {
        let Value::Object(row) = value else {
            return None;
        };
        let own = match row.get("tz") {
            Some(Value::Str(name)) => named.get(name.as_str()).and_then(Option::as_ref),
            _ => None,
        };
        Some(Reminder {
            id: match row.get("id") {
                Some(Value::Int(Int::Small(id))) => *id,
                _ => return None,
            },
            line: Line::of(value)?,
            tz: tz_of(value),
            zone: own.or(otherwise.as_ref()),
        })
    };
    let all: Vec<Reminder<'_>> = listed.iter().filter_map(one).collect();
    then(&all)
}

/// The times a line gives on a day, one as often as the line has it. `times_on`.
fn times_on<'l>(line: &'l Line, day: Date, course: &Course<'l>) -> Vec<&'l str> {
    let given = Timetable::of(std::slice::from_ref(line), course).on(day);
    given.into_iter().map(|(time, _)| time).collect()
}

/// The dose times of the lines that remind, from `since` to `until` (seconds since 1970), of the day of `until` on the
/// line's clock and the day before
pub fn dose_times(
    rows: &Rows,
    ctx: &Ctx<'_>,
    since: i64,
    until: i64,
) -> Result<DoseTimes, LogicError> {
    let lines = schedule::listing(&rows.med_reminders, &|_| String::new(), ctx.edition)?;
    reminders(&lines, rows, ctx, |all| {
        let mut out = Vec::new();
        let mut left_out = Vec::new();
        for reminder in all {
            let line = &reminder.line;
            if !line.reminds() {
                continue;
            }
            if !line.readable() {
                left_out.push(reminder.id);
                continue;
            }
            let zone = reminder.zone.unwrap_or(ctx.zone);
            let Some(today) = on_clock(until, zone).map(|t| t.date) else {
                continue;
            };
            let yesterday = Date::from_ordinal(today.ordinal() - 1);
            for day in yesterday.into_iter().chain([today]) {
                let mut times = times_on(line, day, &Course::default());
                times.dedup();
                for time in times {
                    let at = moment_of(day, time, zone).ok_or(LogicError::Clock)?;
                    if since <= at && at <= until {
                        out.push(Moment {
                            line: reminder.id,
                            day,
                            time: time.to_owned(),
                            at,
                        });
                    }
                }
            }
        }
        Ok(DoseTimes {
            moments: out,
            left_out,
        })
    })
}

/// The key of a moment's notification to one person, where they want it and it hasn't been made
fn unsent(sent: &HashMap<&str, i64>, profile: i64, moment: &Moment, w: &Wanting) -> Option<String> {
    // made before 0.3.4, under its day and clock time, after its moment
    let old = format!(
        "doses:{profile}:{}:{}:{}",
        moment.day.isoformat(),
        moment.time,
        w.user
    );
    let before = sent.get(old.as_str()).is_some_and(|&c| c >= moment.at);
    let key = format!("doses:{profile}:{}:{}", moment.at, w.user);
    (moment.at >= w.created && !before && !sent.contains_key(key.as_str())).then_some(key)
}

/// When each notification was made, by its key
fn made_at(rows: &Rows) -> HashMap<&str, i64> {
    rows.notify_sent
        .iter()
        .map(|row| (&*row.key, row.created))
        .collect()
}

/// The moments a sender would tell of now, of the schedule lines and the rows alone: those of the last quarter of an
/// hour that someone wants and hasn't been sent. [`open_doses`], with the records, says which are still not logged
pub fn doses_wanted(rows: &Rows, ctx: &Ctx<'_>) -> Result<DoseTimes, LogicError> {
    let Some(profile) = profile_of(rows)? else {
        return Ok(DoseTimes::default());
    };
    let people = wanting(rows, profile, "doses");
    if people.is_empty() {
        return Ok(DoseTimes::default());
    }
    let now = seconds(&ctx.now).ok_or(LogicError::Clock)?;
    // a fraction of a second past `now` leaves out the moment a window before it
    let window = now - WINDOW + i64::from(ctx.now.micro > 0);
    let mut times = dose_times(rows, ctx, window, now)?;
    let sent = made_at(rows);
    times.moments.retain(|m| {
        people
            .iter()
            .any(|w| unsent(&sent, profile, m, w).is_some())
    });
    Ok(times)
}

/// A scheduled dose of a medication, of the days around one asked about
struct Slot<'a> {
    at: i64,
    time: &'a str,
    day: Date,
    zone: Option<&'a Zone>,
    tz: &'a Value,
}

/// The one moment of `times` a dose taken at `x`, logged for none by name, is surely for. `_nearest`.
fn nearest(x: i64, times: &[i64], late: bool) -> Option<i64> {
    // `times` is sorted: only those within the window are looked at
    let from = times.partition_point(|&t| t < x.saturating_sub(NEAR * 60));
    let within = times
        .iter()
        .skip(from)
        .take_while(|&&t| t <= x.saturating_add(NEAR * 60));
    let mut best: Option<(i64, i64)> = None;
    let mut tied = false;
    for &t in within.filter(|&&t| !(late && t > x)) {
        let gap = (t - x).abs();
        match best {
            Some((g, b)) if gap == g => tied |= t != b,
            Some((g, _)) if gap > g => {}
            _ => {
                best = Some((gap, t));
                tied = false;
            }
        }
    }
    let (gap, t) = best.filter(|_| !tied)?;
    (t <= x || gap <= SOON * 60).then_some(t)
}

/// A typed dose with the moment it was taken at
struct Typed<'a> {
    x: i64,
    dose: &'a Dose,
    /// The name of the clock that moment was read on; none: the server's
    clock: Option<Box<str>>,
}

/// The scheduled moment a typed dose is surely for. `_stands_for`.
fn stands_for(
    typed: &Typed<'_>,
    slots: &[Slot<'_>],
    moments: &[i64],
    server: &Zone,
) -> Option<i64> {
    let (x, dose) = (typed.x, typed.dose);
    let logged = dose.changed.map_or(dose.at, |changed| changed.max(dose.at));
    if dose.asneeded || x > logged.saturating_add(AHEAD) {
        return None;
    }
    let late = matches!(&dose.status, Value::Str(s) if s == "late");
    if !truthy(&dose.slot) {
        return nearest(x, moments, late);
    }
    let Value::Str(slot) = &dose.slot else {
        return None;
    };
    // logged for a time of the schedule: that time, on that line's day; from another clock, one at most a window ahead
    let named: Vec<&Slot<'_>> = slots
        .iter()
        .filter(|s| {
            let other = s.zone.map(Zone::name) != typed.clock.as_deref();
            let ahead = if late { 0 } else { NEAR * 60 };
            s.time == slot.as_str()
                && !(other && s.at > x.saturating_add(ahead))
                && on_clock(x, s.zone.unwrap_or(server)).is_some_and(|t| t.date == s.day)
        })
        .collect();
    let same: Vec<&Slot<'_>> = named.iter().copied().filter(|s| *s.tz == dose.tz).collect();
    let among = if same.is_empty() { &named } else { &same };
    let at = among.first()?.at;
    among.iter().all(|s| s.at == at).then_some(at)
}

/// What is logged of one medication around a day, against its scheduled moments
struct Logged {
    /// Each scheduled moment, in order, as often as it is scheduled
    moments: Vec<i64>,
    /// How many typed doses are surely for a moment
    mine: HashMap<i64, usize>,
    /// The phone's doses, each with the moment it is surely for
    theirs: Vec<(i64, Option<i64>)>,
    /// The typed doses that may be one of the phone's: the moment each is for, and when it was taken or logged
    known: Vec<(Option<i64>, i64)>,
}

impl Logged {
    /// Whether the dose at a moment is surely logged already: as many typed for it, or sent by the phone, as are
    /// scheduled then. `_logged_for`.
    fn logged(&self, at: i64) -> bool {
        let from = |x: i64| self.known.partition_point(|&(_, when)| when < x);
        let theirs = self
            .theirs
            .iter()
            .filter(|&&(x, found)| {
                found == Some(at)
                    && !self
                        .known
                        .iter()
                        .skip(from(x.saturating_sub(TWICE)))
                        .take_while(|&&(_, when)| when <= x.saturating_add(TWICE))
                        .any(|&(other, _)| other != Some(at))
            })
            .count();
        let mine = self.mine.get(&at).copied().unwrap_or_default();
        let scheduled =
            self.moments.partition_point(|&t| t <= at) - self.moments.partition_point(|&t| t < at);
        mine.max(theirs) >= scheduled
    }
}

/// The phone's doses of one clock, by medication and day
type Sent = HashMap<(String, String), Vec<PhoneDose>>;

/// `phone_doses` on a clock, of the days from `from` to `to` as sent, each under the medication it is of
fn sent_on(
    medicines: &Medicines<'_>,
    named: &mut PhoneMed<'_>,
    zone: &Zone,
    (from, to): &(String, String),
) -> Sent {
    let mut sent = Sent::new();
    let keep = |day: &str| from.as_str() <= day && day <= to.as_str();
    for dose in phone_doses_of(medicines.watch, Some(zone), &keep) {
        let day = first(&dose.t, 10).to_owned();
        let med = named.key(&dose.name, Some(&day));
        sent.entry((med, day)).or_default().push(dose);
    }
    sent
}

/// The days, as texts, that the phone's doses are read of for these moments
fn sent_days(due: &[Moment]) -> (String, String) {
    let ordinals = || due.iter().map(|m| m.day.ordinal());
    let day = |n: Option<i64>| n.and_then(Date::from_ordinal).map(|d| d.isoformat());
    let from = day(ordinals().min().map(|n| n - SENT_DAYS));
    let to = day(ordinals().max().map(|n| n + SENT_DAYS));
    (
        from.unwrap_or_else(|| "0000-00-00".to_owned()),
        to.unwrap_or_else(|| "9999-99-99".to_owned()),
    )
}

/// Those of `due` still to say
pub fn open_doses(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
    due: &[Moment],
) -> Result<Vec<Moment>, LogicError> {
    if due.is_empty() {
        return Ok(Vec::new());
    }
    let listed = match medicines.records.rest.get("reminders") {
        Some(Value::Array(items)) => items.as_slice(),
        _ => &[],
    };
    reminders(listed, rows, ctx, |all| {
        // two of one key, as only damaged records make: the later stands
        let mut meds: HashMap<&str, &Med> = HashMap::new();
        for med in medicines.medications {
            if !med.key.is_empty() {
                meds.insert(&med.key, med);
            }
        }
        let current: Vec<&Med> = meds.values().copied().collect();
        let mut named = PhoneMed::new(&current, ctx.today);
        let lines: HashMap<i64, &Reminder<'_>> = all.iter().map(|r| (r.id, r)).collect();
        let mut of_med: HashMap<&str, Vec<&Reminder<'_>>> = HashMap::new();
        for reminder in all {
            if let Some(med) = &reminder.line.med {
                of_med.entry(med).or_default().push(reminder);
            }
        }
        let mut doses: HashMap<&str, Vec<&Dose>> = HashMap::new();
        for dose in medicines.doses {
            if let Value::Str(med) = &dose.med {
                doses.entry(med).or_default().push(dose);
            }
        }
        // each read once for what it is asked of, however many moments ask
        let mut typed: HashMap<(&str, Option<&str>), Vec<Typed<'_>>> = HashMap::new();
        let mut sent: Option<Sent> = None;
        let mut held: HashMap<(&str, Option<&str>, i64), Logged> = HashMap::new();
        let mut gapped: HashMap<&str, Vec<(String, String)>> = HashMap::new();
        let days = sent_days(due);
        // clock by clock, so that what is read on one is let go before the next is read
        let mut by_clock: Vec<(&str, usize, &Moment, &Reminder<'_>)> = due
            .iter()
            .enumerate()
            .filter_map(|(i, moment)| {
                let reminder = *lines.get(&moment.line)?;
                let clock = reminder.zone.unwrap_or(ctx.zone).name();
                Some((clock, i, moment, reminder))
            })
            .collect();
        by_clock.sort_by_key(|&(clock, i, ..)| (clock, i));
        let mut reading = None;
        let mut out = Vec::new();
        for (on, i, moment, reminder) in by_clock {
            if reading.replace(on) != Some(on) {
                (sent, typed, held) = (None, HashMap::new(), HashMap::new());
            }
            let Some((&key, &med)) = reminder
                .line
                .med
                .as_deref()
                .and_then(|med| meds.get_key_value(med))
            else {
                continue;
            };
            let gaps = gapped.entry(key).or_insert_with(|| gaps(med));
            let course = Course::of(med, gaps);
            let given = times_on(&reminder.line, moment.day, &course);
            if med.held || !given.contains(&moment.time.as_str()) {
                continue;
            }
            // Stopped taking pressed earlier that day
            if stopped_at(med).is_some_and(|pressed| after(moment.at, pressed)) {
                continue;
            }
            let zone = reminder.zone;
            let place = (key, zone.map(Zone::name), moment.day.ordinal());
            let logged = match held.entry(place) {
                Vacancy::Occupied(known) => known.into_mut(),
                Vacancy::Vacant(unknown) => {
                    let mut slots = Vec::new();
                    for other in of_med.get(key).into_iter().flatten() {
                        let on = other.zone.unwrap_or(ctx.zone);
                        for day in days_around(moment.day, 2) {
                            for time in times_on(&other.line, day, &course) {
                                // a time that can't be read is no dose of that line's
                                if clock_of(time).is_none() {
                                    continue;
                                }
                                let at = moment_of(day, time, on).ok_or(LogicError::Clock)?;
                                slots.push(Slot {
                                    at,
                                    time,
                                    day,
                                    zone: other.zone,
                                    tz: &other.tz,
                                });
                            }
                        }
                    }
                    let read = typed.entry((key, zone.map(Zone::name))).or_insert_with(|| {
                        let all = doses.get(key).into_iter().flatten();
                        all.filter_map(|dose| typed_on(dose, zone, ctx.zone))
                            .collect()
                    });
                    let clock = zone.unwrap_or(ctx.zone);
                    let phone =
                        sent.get_or_insert_with(|| sent_on(medicines, &mut named, clock, &days));
                    let near = days_around(moment.day, 2)
                        .filter_map(|day| phone.get(&(key.to_owned(), day.isoformat())));
                    let phone: Vec<i64> = near
                        .flatten()
                        .filter(|dose| told(med, &dose.name) != 0)
                        .filter_map(|dose| {
                            let day = Date::parse(first(&dose.t, 10))?;
                            let time: String = dose.t.chars().skip(11).take(5).collect();
                            moment_of(day, &time, clock)
                        })
                        .collect();
                    unknown.insert(logged_of(&slots, read, &phone, ctx.zone))
                }
            };
            if !logged.logged(moment.at) {
                out.push((i, moment.clone()));
            }
        }
        out.sort_by_key(|&(i, _)| i);
        Ok(out.into_iter().map(|(_, moment)| moment).collect())
    })
}

/// Whether a moment is after a stamp that may have a fraction
fn after(at: i64, stamp: f64) -> bool {
    pycompat::number::parse_float(&at.to_string()).is_some_and(|at| at > stamp)
}

/// A typed dose on its own zone's clock, else the line's; none whose time can't be read
fn typed_on<'a>(dose: &'a Dose, line: Option<&'a Zone>, server: &Zone) -> Option<Typed<'a>> {
    let Value::Str(t) = &dose.t else { return None };
    let day = Date::parse(first(t, 10))?;
    let time: String = t.chars().skip(11).take(5).collect();
    let own = match &dose.tz {
        Value::Str(name) => Zone::named(name),
        _ => None,
    };
    let x = moment_of(day, &time, own.as_ref().or(line).unwrap_or(server))?;
    let clock = own
        .as_ref()
        .map(Zone::name)
        .or_else(|| line.map(Zone::name));
    Some(Typed {
        x,
        dose,
        clock: clock.map(Box::from),
    })
}

fn logged_of(slots: &[Slot<'_>], typed: &[Typed<'_>], phone: &[i64], server: &Zone) -> Logged {
    let mut moments: Vec<i64> = slots.iter().map(|s| s.at).collect();
    moments.sort_unstable();
    // a dose further than this from every scheduled day is for none of them
    let reach = 2 * 86_400;
    let (least, most) = (
        moments.first().map_or(0, |t| t.saturating_sub(reach)),
        moments.last().map_or(0, |t| t.saturating_add(reach)),
    );
    let mut sorted = phone.to_vec();
    sorted.sort_unstable();
    // whether the phone has a dose near this
    let near = |x: i64| {
        let from = sorted.partition_point(|&p| p < x.saturating_sub(TWICE));
        sorted
            .get(from)
            .is_some_and(|&p| p <= x.saturating_add(TWICE))
    };
    let mut mine: HashMap<i64, usize> = HashMap::new();
    let mut known = Vec::new();
    for one in typed {
        let found = (least <= one.x && one.x <= most)
            .then(|| stands_for(one, slots, &moments, server))
            .flatten();
        if let Some(at) = found {
            *mine.entry(at).or_default() += 1;
        }
        let when = [Some(one.x), Some(one.dose.at), one.dose.changed];
        known.extend(
            when.into_iter()
                .flatten()
                .filter(|&x| near(x))
                .map(|x| (found, x)),
        );
    }
    known.sort_unstable_by_key(|&(_, when)| when);
    let theirs = phone
        .iter()
        .map(|&x| (x, nearest(x, &moments, false)))
        .collect();
    Logged {
        moments,
        mine,
        theirs,
        known,
    }
}

/// Whether the queued dose notification with this key is still to be sent. Where lines that can be read give its time,
/// they alone say whether a dose at it is still to be logged
pub fn still_due(medicines: &Medicines<'_>, rows: &Rows, ctx: &Ctx<'_>, key: &str) -> bool {
    let parts: Vec<&str> = key.split(':').collect();
    let at = match parts.as_slice() {
        [_, _, at, _] if !at.is_empty() && at.chars().all(|c| decimal(c).is_some()) => at,
        // one made before 0.3.4, keyed by its clock time, is sent as it was
        _ => return true,
    };
    let Ok(at) = at.parse() else { return true };
    let Ok(times) = dose_times(rows, ctx, at, at) else {
        return true;
    };
    // where no line that can be read gives the time, one that can't be may have: it goes
    if times.moments.is_empty() {
        return !times.left_out.is_empty();
    }
    // where it can't be told whether the dose is logged, it goes
    let open = open_doses(medicines, rows, ctx, &times.moments);
    !matches!(open, Ok(open) if open.is_empty())
}

/// The profile told of, while it and what was sent to it can be read
fn profile_of(rows: &Rows) -> Result<Option<i64>, LogicError> {
    let odd = |of: &str| rows.unread.iter().any(|(table, _, _)| table == of);
    if odd("notify_sent") {
        return Err(unreadable("notify_sent"));
    }
    match rows.profiles.first() {
        None if odd("profiles") => Err(unreadable("profiles")),
        profile => Ok(profile.map(|p| p.id)),
    }
}

/// The notifications of doses to make now. `due_doses`.
pub fn due_doses(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
) -> Result<DueNow, LogicError> {
    let wanted = doses_wanted(rows, ctx)?;
    let mut out = DueNow {
        left_out: wanted.left_out,
        ..DueNow::default()
    };
    let Some(profile) = profile_of(rows)? else {
        return Ok(out);
    };
    let people = wanting(rows, profile, "doses");
    let sent = made_at(rows);
    let mut made = HashSet::new();
    for moment in open_doses(medicines, rows, ctx, &wanted.moments)? {
        for w in &people {
            if let Some(key) = unsent(&sent, profile, &moment, w)
                && made.insert(key.clone())
            {
                out.due.push(Due {
                    kind: Kind::Doses,
                    key,
                    user: w.user,
                    profile,
                });
            }
        }
    }
    Ok(out)
}

/// The notifications of supplies running low to make now, or to queue again, and of those that can't be counted, once
/// each. `due_refills`, without its wait of an hour between two counts of one profile, which is the sender's.
pub fn due_refills(
    medicines: &Medicines<'_>,
    unread: &Unread<'_>,
    rows: &Rows,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<DueNow, LogicError> {
    let Some(profile) = profile_of(rows)? else {
        return Ok(DueNow::default());
    };
    let people = wanting(rows, profile, "refills");
    if people.is_empty() {
        return Ok(DueNow::default());
    }
    let named = first_persons(rows, ctx, &people);
    let zone = named.as_ref().unwrap_or(ctx.zone);
    let local = seconds(&ctx.now).and_then(|now| on_clock(now, zone));
    let local = local.ok_or(LogicError::Clock)?;
    if local.hour < REFILL_FROM {
        return Ok(DueNow::default());
    }
    let listed = |part: &str| match medicines.records.rest.get(part) {
        Some(Value::Array(items)) => items.as_slice(),
        _ => &[],
    };
    let lines = schedule::lines(listed("reminders"));
    let phone = supply::phoned(medicines.watch, ctx.edition, ctx.zone);
    let of = Profile {
        medications: medicines.medications,
        lines: &lines,
        doses: medicines.doses,
        phone: &phone,
        own: listed("supply"),
        unread: Unread {
            phone: unread.phone || supply::doses_unread(medicines.watch, ctx.edition),
            lead: unread.lead || supply::lead_unread(rows, Some(profile)),
            ..*unread
        },
    };
    let lead = supply::lead_of(&Settings::resolve(rows, Some(profile), None, ctx.edition));
    let sent: HashMap<&str, (&str, i64)> = rows
        .notify_sent
        .iter()
        .map(|row| (&*row.key, (&*row.state, row.created)))
        .collect();
    // when the profile's day began
    let began = moment_of(local.date, "00:00", zone).unwrap_or(i64::MIN);
    let mut made = HashSet::new();
    let mut out = DueNow::default();
    let due = supply::remind_due(&of, local.date, lead, ctx.zone);
    let mut uncounted = HashSet::new();
    for one in &due {
        let Value::Object(one) = one else { continue };
        let Some(Value::Str(med)) = one.get("key") else {
            continue;
        };
        // the day its count ends, or that it can't be counted
        let what = match one.get("end") {
            Some(Value::Str(end)) => end.as_str(),
            _ => {
                uncounted.insert(med.as_str());
                UNREAD
            }
        };
        let tag = ids.tag(med);
        for w in &people {
            let key = format!("refills:{profile}:{tag}:{what}:{}", w.user);
            let again = sent.get(key.as_str()).is_none_or(|&(state, created)| {
                state == "dropped" || state == "failed" && created < began
            });
            if again && made.insert(key.clone()) {
                out.due.push(Due {
                    kind: Kind::Refills,
                    key,
                    user: w.user,
                    profile,
                });
            }
        }
    }
    for (table, id) in supply::unread_rows(listed("reminders"), &of, &uncounted, local.date) {
        match table.0 {
            "med_reminders" => out.left_out.push(id),
            "med_supply" => out.supply_left_out.push(id),
            _ => out.rest_left_out.push((table, id)),
        }
    }
    Ok(out)
}

/// The notifications to make now, without making or sending them: [`due_doses`] and [`due_refills`], which a sender
/// that goes on with one when the other can't be worked out calls itself. The caller asks only while a notification
/// server is set, and says what was left out of the records, and of the watch summary, before they came here.
pub fn due(
    medicines: &Medicines<'_>,
    unread: &Unread<'_>,
    rows: &Rows,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<DueNow, LogicError> {
    let mut out = due_doses(medicines, rows, ctx)?;
    let refills = due_refills(medicines, unread, rows, ids, ctx)?;
    out.due.extend(refills.due);
    for id in refills.left_out {
        if !out.left_out.contains(&id) {
            out.left_out.push(id);
        }
    }
    out.supply_left_out = refills.supply_left_out;
    out.rest_left_out = refills.rest_left_out;
    Ok(out)
}
