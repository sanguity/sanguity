//! Doses logged by a person: one logged, changed, removed, and those an export brings back (0.4.2's `med_log.py` and
//! the dose routes of `routes_meds.py`).
//!
//! One removed is put back by logging it again, as 0.4.2's page does.

mod back;
mod near;
mod rules;

use std::collections::HashSet;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value};
use pycompat::text::first;
use pycompat::zone::Zone;
use records::assemble::Assembled;
use records::body::watch::{self, WatchFiles};
use records::kept::Key;
use records::meds::doses::{Dose, Entry, doses, scheduled};
use records::meds::list::gaps;
use records::meds::schedule::{Course, Line};
use records::snapshot::rows::MedDoseRow;
use store::activity::Action;
use store::rows::entries::{Entry as Stored, med_doses};
use store::rows::people::Role;
use store::rows::{ProfileId, UserId, versions};
use store::sealed::Kept;
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Denied, Done, Kind, Said};
use crate::gate::{self, Need};
use crate::meds::list::readable;
use crate::settings;
pub(crate) use back::load_back;
use near::{Near, about, isos, phones, said_unseen, unseen};
use rules::{Against, checked, zone_of};
pub(crate) use rules::{Brought, from_export};

const TABLE: &str = "med_doses";

const NO_DOSE: &str = "No such dose in the log.";
const NEW_DAY: &str =
    "It's a new day since today's doses were shown: they're shown again, and nothing was logged.";

/// How many doses a page may say it showed, in each of its two lists
pub const SEEN_MOST: usize = 1000;

/// The tables a phone's summary is found by
const SUMMARY: [&str; 4] = ["profiles", "imports", "import_undos", "jobs"];

/// A dose as it was sent
#[derive(Clone, Default, PartialEq)]
pub struct Sent {
    /// The medication's key
    pub med: String,
    /// The wall clock's `YYYY-MM-DDTHH:MM`, in the person's own time
    pub t: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: Option<String>,
    /// The scheduled time `HH:MM` it was logged against
    pub slot: Option<String>,
    pub amount: Option<f64>,
    pub unit: Option<String>,
    /// Logged As needed: never one of the schedule's
    pub asneeded: bool,
    /// Logged from today's list: the day that was drawn for
    pub day: Option<String>,
    /// Logging one: the ids of the doses the page showed. None: another that is there isn't asked about
    pub seen: Option<Vec<i64>>,
    /// The phone's doses the page showed, each by its minute since 1970
    pub seen_phone: Option<Vec<i64>>,
    /// A change: the version the page read. None: not asked
    pub was: Option<String>,
}

/// A dose that was logged
pub struct Logged {
    pub id: i64,
    /// As the log lists it
    pub dose: Dose,
    /// What the profile's phone sent was to be asked about and couldn't all be read, or the person's time zone, which
    /// it is asked about by, couldn't be told: it was logged without what that hid, and the caller's log says so
    pub phone_unread: bool,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds what a person logged
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

use named_only;

named_only!(Sent Logged);

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs<const N: usize>(list: [(&str, Value); N]) -> Object {
    list.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

fn gone() -> ActionError {
    Said::new(Kind::Gone, NO_DOSE).into()
}

/// The times the medication's schedule gives on the days about one. `_schedule`
fn times_about(records: &Assembled, med: &str, day: Date) -> Vec<String> {
    let of_med = lines(records)
        .iter()
        .filter_map(Line::of)
        .filter(|line| line.med.as_deref() == Some(med));
    let of_med: Vec<Line> = of_med.collect();
    // of two of one key the last is the one it is known by
    let med = records.medications().iter().rev().find(|m| m.key == med);
    let gaps = med.map(gaps).unwrap_or_default();
    let course = med.map_or_else(Course::default, |med| Course::of(med, &gaps));
    let on = |day: Date| {
        let iso = day.isoformat();
        let times = scheduled(&of_med, day, &course).into_iter();
        let times = times.map(|(time, _)| format!("{iso}T{time}"));
        times.collect::<Vec<_>>()
    };
    about(day).into_iter().flat_map(on).collect()
}

fn lines(records: &Assembled) -> &[Value] {
    match records.records().rest.get("reminders") {
        Some(Value::Array(lines)) => lines,
        _ => &[],
    }
}

// ------------------------------------------------------------ reading

/// Who logs, their own time zone by its name ("" for none chosen or, with `untold`, for one that can't be told), today
/// where they are and their date format
struct Person<'c> {
    user: UserId,
    name: &'c str,
    zone: String,
    untold: bool,
    today: Date,
    format: String,
}

fn person<'c>(d: &Desk, c: &Call<'c>, r: &Read<'_>) -> Result<Person<'c>, ActionError> {
    let By::Person { user, name, .. } = c.by else {
        return Err(Denied::NoProfile.into());
    };
    let own = settings::of_person(d, c, r, &["dates.timeZone", "dates.format"])?;
    let untold = own.first().is_none_or(Option::is_none);
    let mut own = own.into_iter().map(|value| match value {
        Some(Value::Str(value)) => value,
        _ => String::new(),
    });
    Ok(Person {
        user,
        name,
        today: gate::today(r, c)?,
        zone: own.next().unwrap_or_default(),
        untold,
        format: own.next().unwrap_or_default(),
    })
}

/// A dose's body; `Unreadable` where it doesn't open, or is none
fn body_of(r: &Read<'_>, row: &Stored<Kept>) -> Result<Object, ActionError> {
    match r.open(&row.body) {
        Ok(Kept(Value::Object(body))) => Ok(body),
        _ => Err(ActionError::Unreadable),
    }
}

/// The profile's doses, oldest first
fn listed(d: &Desk, c: &Call<'_>, r: &Read<'_>, p: ProfileId) -> Result<Vec<Dose>, ActionError> {
    let rows = d.part(r, p, &[TABLE])?;
    let versions = versions::of_table(r, p, TABLE)?;
    let rev = |id| versions.of(TABLE, id).unwrap_or_default().to_owned();
    Ok(doses(&rows.med_doses, &rev, &d.ctx(c))?)
}

/// One dose as the log lists it
fn one(d: &Desk, c: &Call<'_>, r: &Read<'_>, p: ProfileId, id: i64) -> Result<Dose, ActionError> {
    let row = readable(med_doses::get(r, p, id))?.ok_or_else(gone)?;
    let versions = versions::of_row(r, p, TABLE, id)?;
    let rev = |id| versions.of(TABLE, id).unwrap_or_default().to_owned();
    let body = Value::Object(body_of(r, &row)?);
    let changed = row.changed;
    let (changed_by, changed_name, changed) = match changed {
        Some(by) => (by.user, by.name, by.at),
        None => (None, None, None),
    };
    let row = MedDoseRow {
        id,
        profile_id: p.0,
        body,
        created_by: row.made.user,
        created_name: row.made.name.into(),
        created: row.made.at,
        changed_by,
        changed_name: changed_name.map(Into::into),
        changed,
    };
    let dose = doses(&[row], &rev, &d.ctx(c))?.pop();
    dose.ok_or(ActionError::Unreadable)
}

/// The medication log, oldest first
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Vec<Dose>, ActionError> {
    d.see(c, p, Role::Viewer, |r| listed(d, c, r, p))
}

// ------------------------------------------------------------ writing

/// One write of doses: `f`'s, the records' revision raised and its line logged. What is kept of the records has the new
/// doses once it is saved, and isn't put together again
fn write<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    what: &str,
    f: impl FnOnce(&Write<'_>) -> Result<(T, Value), ActionError>,
) -> Result<Done<T>, ActionError> {
    let mut kept: Option<(Key, Key, Vec<Dose>)> = None;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let was = d.key(w, p, &d.ctx(c))?;
        let (value, status) = f(w)?;
        let rev = w.bump(p)?;
        if let Some(was) = was.filter(|was| d.keeps(was)) {
            let now = Key { rev, ..was.clone() };
            kept = Some((was, now, listed(d, c, w, p)?));
        }
        let detail = pairs([
            ("change", text(&format!("dose.{what}"))),
            ("status", status),
        ]);
        let detail = Value::Object(detail);
        gate::log(d, w, c, Some(p), Action::Medication, &detail)?;
        Ok(value)
    })?;
    if let Some((was, now, doses)) = kept {
        d.dosed(&was, now, doses);
    }
    Ok(done)
}

/// What was sent checked against the profile's medications and the person's day, as it is kept. `was`: the body of the
/// dose that is changed. `Unreadable` where the records can't all be read: which medications there are isn't known then
fn taken(
    d: &Desk,
    sent: &Sent,
    records: Option<&Assembled>,
    person: &Person<'_>,
    was: Option<&Object>,
) -> Result<Object, ActionError> {
    // a day's list tapped after that day ended
    let day = first(&sent.t, 10);
    if sent.day.as_deref().is_some_and(|shown| shown != day) {
        return Err(Said::new(Kind::Conflict, NEW_DAY).into());
    }
    if records.is_some_and(Assembled::not_all_read) {
        return Err(ActionError::Unreadable);
    }
    let meds = records.map(Assembled::medications).unwrap_or_default();
    let name = |key: &str| {
        let med = meds.iter().rev().find(|m| m.key == key)?;
        Some(med.name.clone())
    };
    let had = |key: &str| match was?.get(key) {
        Some(Value::Str(said)) => Some(said.as_str()),
        _ => None,
    };
    let of = Against {
        name: &name,
        keep: had("med"),
        // a day's grace: the browser's zone may be ahead
        last: Date::from_ordinal(person.today.ordinal() + 1).unwrap_or(person.today),
        edition: d.edition,
    };
    let mut body = checked(sent, &of).map_err(|words| Said::new(Kind::Wrong, words))?;
    // one that is listed no more keeps the name it was logged with
    if name(&sent.med).is_none()
        && let Some(logged) = had("name").filter(|name| !name.is_empty())
    {
        body.insert("name", text(logged));
    }
    Ok(body)
}

/// A new dose's body: [`taken`], with the time zone its time is in
fn fresh(
    d: &Desk,
    sent: &Sent,
    records: Option<&Assembled>,
    person: &Person<'_>,
) -> Result<Object, ActionError> {
    let mut body = taken(d, sent, records, person, None)?;
    let zone = zone_of(records.map(lines).unwrap_or_default(), sent, &person.zone);
    if !zone.is_empty() {
        body.insert("tz", Value::Str(zone));
    }
    Ok(body)
}

/// The doses the profile's phone sent, as its summary lists them, and whether some of what it sent couldn't be read
fn phone_rows(d: &Desk, c: &Call<'_>, p: ProfileId) -> (Vec<Value>, bool) {
    let ctx = d.ctx(c);
    let read = d.see(c, p, Role::Editor, |r| {
        let rows = d.part(r, p, &SUMMARY)?;
        let files = d.files(r, p)?;
        let of = WatchFiles {
            files: &files,
            may_clear: false,
            others: &[],
        };
        Ok(watch::load(&of, &rows, &ctx)?)
    });
    // whatever fails is as a phone that sent none, and is told to the caller
    let Ok(read) = read else {
        return (Vec::new(), true);
    };
    match read.summary.as_ref().and_then(|s| s.get("med_doses")) {
        Some(Value::Array(rows)) => (rows.clone(), read.lacks),
        _ => (Vec::new(), read.lacks),
    }
}

/// Those of the phone's doses that are near the one sent, by the names `records` list its medication under; None where
/// that can't be told
fn phone_near(
    records: Option<&Assembled>,
    sent: &Sent,
    rows: &[Value],
    (zone, today): (&Zone, Date),
) -> Option<Vec<Near>> {
    let Some(records) = records else {
        return Some(Vec::new());
    };
    let day = Date::parse(first(&sent.t, 10))?;
    phones(rows, records.medications(), &sent.med, day, (zone, today))
}

/// The refusal that says which doses the page didn't show, where there are any
fn asked(
    d: &Desk,
    c: &Call<'_>,
    w: &Write<'_>,
    p: ProfileId,
    (sent, seen, person): (&Sent, &HashSet<i64>, &Person<'_>),
    records: Option<&Assembled>,
    phone: Vec<Near>,
) -> Result<(), ActionError> {
    let day = Date::parse(first(&sent.t, 10)).ok_or(ActionError::Unreadable)?;
    let days = isos(&about(day));
    let med = text(&sent.med);
    let typed = listed(d, c, w, p)?
        .into_iter()
        .filter(|dose| dose.med == med);
    let typed = typed.map(|dose| Near {
        id: dose.id,
        entry: (&dose).into(),
        by: dose.by,
        app: String::new(),
    });
    let mut held: Vec<Near> = typed
        .filter(|near| days.iter().any(|day| day == first(&near.entry.t, 10)))
        .collect();
    held.extend(phone);
    let dose = Entry {
        t: sent.t.clone(),
        slot: sent.slot.clone(),
        asneeded: sent.asneeded && sent.slot.is_none(),
        status: text(&sent.status),
        amount: Value::Null,
        unit: Value::Null,
    };
    let new = unseen(&held, &dose, seen, || {
        Ok::<_, ActionError>(records.map_or_else(Vec::new, |r| times_about(r, &sent.med, day)))
    })?;
    let new: Vec<&Near> = new.into_iter().filter_map(|at| held.get(at)).collect();
    if new.is_empty() {
        return Ok(());
    }
    let (said, ids) =
        said_unseen(&new, person.today, &person.format).ok_or(ActionError::Unreadable)?;
    let ids = ids.into_iter().map(|id| Value::Int(Int::Small(id)));
    let more = pairs([
        ("said", text(&said)),
        ("unseen", Value::Array(ids.collect())),
    ]);
    Err(ActionError::Said(Said {
        kind: Kind::Conflict,
        words: (said + " If you gave another, log it again.").into(),
        more: Some(Box::new(Value::Object(more))),
    }))
}

/// Refuses lists of doses seen that are longer than a page sends
fn bounded(sent: &Sent) -> Result<(), ActionError> {
    for list in [&sent.seen, &sent.seen_phone].into_iter().flatten() {
        if list.len() > SEEN_MOST {
            let words = format!(
                "List should have at most {SEEN_MOST} items after validation, not {}",
                list.len()
            );
            return Err(Said::new(Kind::Unprocessable, words).into());
        }
    }
    Ok(())
}

/// Logs a dose. One the page didn't show, of its day or for the time it is for, is said first and nothing logged: a
/// [`Kind::Conflict`] whose `more` holds "said" and "unseen", the ids to send as seen for it to be logged after all
pub fn log(d: &Desk, c: &Call<'_>, p: ProfileId, sent: &Sent) -> Result<Done<Logged>, ActionError> {
    let (person, at) = d.see(c, p, Role::Editor, |r| {
        Ok((person(d, c, r)?, d.key(r, p, &d.ctx(c))?))
    })?;
    bounded(sent)?;
    let records = d.records(c, p)?;
    let body = fresh(d, sent, records.as_deref(), &person)?;
    // the phone's, by the person's own clock: with none set the page's clock isn't known, and they aren't asked about
    let clock = sent.seen.as_ref().and_then(|_| Zone::named(&person.zone));
    let today = d.ctx(c).today;
    let (rows, lacks) = match &clock {
        Some(_) => phone_rows(d, c, p),
        None => (Vec::new(), false),
    };
    let near = |records: Option<&Assembled>| match &clock {
        Some(zone) => phone_near(records, sent, &rows, (zone, today)),
        None => Some(Vec::new()),
    };
    let phone = near(records.as_deref());
    let sent_phone = sent.seen_phone.iter().flatten();
    let known = sent.seen.as_ref().map(|seen| {
        let phone = sent_phone.filter_map(|minute| minute.checked_neg());
        seen.iter().copied().chain(phone).collect::<HashSet<i64>>()
    });
    write(d, c, p, "add", |w| {
        // checked again where the records moved since they were looked at, and the phone's doses found by them
        let (body, records, phone) = match d.key(w, p, &d.ctx(c))? == at {
            true => (body, records, phone),
            false => {
                let records = d.found(w, c, p)?;
                let body = fresh(d, sent, records.as_deref(), &person)?;
                let phone = near(records.as_deref());
                (body, records, phone)
            }
        };
        let phone_unread = lacks || phone.is_none() || sent.seen.is_some() && person.untold;
        if let Some(seen) = &known {
            let phone = phone.unwrap_or_default();
            let of = (sent, seen, &person);
            asked(d, c, w, p, of, records.as_deref(), phone)?;
        }
        let status = body.get("status").cloned().unwrap_or(Value::Null);
        let new = med_doses::New {
            id: None,
            body: &Kept(Value::Object(body)),
            created_by: Some(person.user.0),
            created_name: person.name,
            created: c.seconds(),
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        let id = med_doses::insert(w, p, &new)?;
        let logged = Logged {
            id,
            dose: one(d, c, w, p, id)?,
            phone_unread,
        };
        Ok((logged, status))
    })
}

/// Changes a dose, which keeps the time zone it was logged in
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    sent: &Sent,
) -> Result<Done<Dose>, ActionError> {
    let (person, at, was) = d.see(c, p, Role::Editor, |r| {
        let person = person(d, c, r)?;
        let row = readable(med_doses::get(r, p, id))?.ok_or_else(gone)?;
        Ok((person, d.key(r, p, &d.ctx(c))?, body_of(r, &row)?))
    })?;
    bounded(sent)?;
    let records = d.records(c, p)?;
    let body = taken(d, sent, records.as_deref(), &person, Some(&was))?;
    write(d, c, p, "change", |w| {
        let row = readable(med_doses::get(w, p, id))?.ok_or_else(gone)?;
        let versions = versions::of_row(w, p, TABLE, id)?;
        if sent.was.is_some() && !versions.same(TABLE, id, sent.was.as_deref()) {
            return Err(Said::new(Kind::Stale, gate::CHANGED).into());
        }
        // one that can't be read isn't written over
        let now = body_of(w, &row)?;
        // checked again where the records or the row moved since they were looked at
        let mut body = match d.key(w, p, &d.ctx(c))? == at && now == was {
            true => body,
            false => {
                let records = d.found(w, c, p)?;
                taken(d, sent, records.as_deref(), &person, Some(&now))?
            }
        };
        if let Some(Value::Str(tz)) = now.get("tz")
            && !tz.is_empty()
        {
            body.insert("tz", text(tz));
        }
        let status = body.get("status").cloned().unwrap_or(Value::Null);
        let body = Kept(Value::Object(body));
        let changes = [
            med_doses::Change::Body(&body),
            med_doses::Change::ChangedBy(Some(person.user.0)),
            med_doses::Change::ChangedName(Some(person.name)),
            med_doses::Change::Changed(Some(c.seconds())),
        ];
        med_doses::update(w, p, id, &changes)?;
        Ok((one(d, c, w, p, id)?, status))
    })
}

/// Removes a dose
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    write(d, c, p, "delete", |w| {
        let row = readable(med_doses::get(w, p, id))?.ok_or_else(gone)?;
        let was = body_of(w, &row)?;
        med_doses::delete(w, p, id)?;
        Ok(((), was.get("status").cloned().unwrap_or(Value::Null)))
    })
}

// read here until the loading of an export is written
const _: () = {
    let _ = from_export; // weakened: only names it
    let _ = load_back; // weakened: only names it
};
const _: fn(&Brought) = |dose| {
    let _ = &dose.body; // weakened: only names it
};
