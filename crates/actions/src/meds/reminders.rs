//! A medication's schedule (0.4.2's `med_reminders.py` and the first part of `routes_meds.py`): its lines set, changed,
//! removed, paused, and their Remind me turned on or off. A change counts from the day it is made: the days before keep
//! what the line gave, on a line of their own. 0.4.2 has no undo of its own for these: a switch is turned back, and a
//! line removed is set again

mod back;
mod days;
mod held;
mod line;

use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value};
use pycompat::text::first;
use pycompat::zone::Zone;
use records::Edition;
use records::assemble::Assembled;
use records::meds::doses::phone_doses;
use records::meds::supply::doses_unread;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::med_reminders::{self, Change, New};
use store::rows::people::Role;
use store::rows::versions;
use store::sealed::Kept;
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, CHANGED, Need};
use crate::settings;
use held::{Held, TABLE, said};
use line::{From, Given};

pub(crate) use back::{brought_by, from_export, load_back};
pub(crate) use held::{left_out, medication, records, watch};
pub(crate) use line::{AMOUNT_MAX, KEPT, UNIT_MAX, WITHIN, float, is_day, may_be_typed, over};

const NO_LINE: &str = "No such reminder.";
const NOT_CURRENT: &str = "A schedule is for a medication the records list as current. Pick one from this profile's \
                           medications.";

/// How much, and of what
pub struct Amount {
    /// Above 0
    pub amount: Option<f64>,
    /// "tablets", "ml"
    pub unit: Option<String>,
}

/// A schedule line as it is sent
pub struct Line {
    /// The medication's key
    pub med: String,
    /// "HH:MM"; one twice for two doses at that time
    pub times: Vec<String>,
    /// One for each time, in the same order; none: no amounts
    pub amounts: Option<Vec<Option<Amount>>>,
    /// "mo" to "su"
    pub days: Vec<String>,
    /// The first day, YYYY-MM-DD
    pub start: String,
    /// The last day, or none
    pub until: Option<String>,
    /// The time zone its times are in; none: the person's own
    pub tz: Option<String>,
    /// As needed: no times
    pub asneeded: bool,
    /// The usual amount of one taken as needed
    pub dose: Option<Amount>,
    /// Remind me
    pub on: bool,
}

/// What is switched of a line
#[derive(Debug, Clone, Copy, Default)]
pub struct Switch {
    /// Remind me
    pub on: Option<bool>,
    /// Kept to resume, giving no doses meanwhile
    pub paused: Option<bool>,
}

/// A row that can't be read, or not whole: nothing is worked out from it. It is still stored as it was, and a line that
/// can be listed all the same is listed too
#[derive(Clone, PartialEq, Eq)]
pub struct LeftOut {
    /// None where not even that is told
    pub id: Option<i64>,
    /// The medication's key, where that can be read
    pub med: Option<String>,
}

/// The row alone: the key is a medicine's name
impl fmt::Debug for LeftOut {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "LeftOut({:?})", self.id)
    }
}

/// The profile's lines, oldest first
pub struct Listed {
    pub lines: Vec<Value>,
    pub left_out: Vec<LeftOut>,
}

/// A line as it is now
pub struct Saved {
    pub id: i64,
    /// As it is kept, with its switches: 0.4.2's `reminder`
    pub line: Value,
    /// As the records list it, and the lines that keep the days before it that were made or end sooner: `reminders`
    pub lines: Vec<Value>,
    /// The lines there is nothing left of: `removed`, where there is one
    pub removed: Vec<i64>,
    /// A dose of today is logged already, so the change counts from tomorrow: `tomorrow`, where it is so
    pub tomorrow: bool,
    /// The lines that can't be read, of which it isn't known what they give or keep
    pub left_out: Vec<LeftOut>,
    /// The phone's doses couldn't be read, and the change was made as if it had sent none: for the caller's log
    pub phone_unread: bool,
}

fn wrong(words: impl Into<String>) -> ActionError {
    Said::new(Kind::Wrong, words.into()).into()
}

fn no_line() -> ActionError {
    Said::new(Kind::Gone, NO_LINE).into()
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn texts(list: &[String]) -> Value {
    Value::Array(list.iter().map(|s| text(s)).collect())
}

fn or_null(s: Option<&str>) -> Value {
    s.map_or(Value::Null, text)
}

impl Amount {
    pub(crate) fn value(&self) -> Value {
        let mut out = Object::new();
        out.insert("amount", self.amount.map_or(Value::Null, Value::Float));
        out.insert("unit", or_null(self.unit.as_deref()));
        Value::Object(out)
    }
}

/// Who asks, as a row says it
pub(crate) fn who<'a>(c: &Call<'a>) -> (Option<i64>, &'a str) {
    match c.by {
        By::Person { user, name, .. } => (Some(user.0), name),
        By::Program(_) | By::Removed { .. } => (None, ""),
    }
}

/// The time zone the person has chosen for their days, by its name; "" for none. `Unreadable` where that can't be told:
/// a line on another clock than theirs would remind at the wrong time
fn chosen_zone(d: &Desk, c: &Call<'_>) -> Result<String, ActionError> {
    if !matches!(c.by, By::Person { .. }) {
        return Ok(String::new());
    }
    let own = settings::own(d, c)?;
    if own.unread.iter().any(|key| key == "dates.timeZone") {
        return Err(ActionError::Unreadable);
    }
    Ok(match own.values.get("dates.timeZone") {
        Some(Value::Str(name)) => name.clone(),
        _ => String::new(),
    })
}

fn zone_checked(d: &Desk, c: &Call<'_>, name: &str) -> Result<(), ActionError> {
    settings::check("dates.timeZone", &text(name), &d.ctx(c), &d.given())?;
    Ok(())
}

/// The zone a line's times are in where none is sent: the person's own, else the server's UTC or the phone's
fn zone_of(d: &Desk, c: &Call<'_>, sent: Option<&str>) -> Result<String, ActionError> {
    if let Some(sent) = sent.filter(|tz| !tz.is_empty()) {
        return Ok(sent.to_owned());
    }
    let chosen = chosen_zone(d, c)?;
    Ok(match d.edition {
        _ if !chosen.is_empty() => chosen,
        Edition::Server => "UTC".to_owned(),
        // one a phone names that isn't known: times on whatever clock the person has
        Edition::Phone => match zone_checked(d, c, c.zone.name()) {
            Ok(()) => c.zone.name().to_owned(),
            Err(_) => String::new(), // weakened: as said above
        },
    })
}

/// The line as it is stored, or the words it is refused in. `keeps`: the medication of the line that is changed, which
/// needn't be current any more
fn checked(
    d: &Desk,
    c: &Call<'_>,
    sent: &Line,
    keeps: Option<&str>,
    records: Option<&Assembled>,
) -> Result<Object, ActionError> {
    let tz = zone_of(d, c, sent.tz.as_deref())?;
    let med = medication(records, &sent.med, c.day_in(c.zone));
    if keeps != Some(sent.med.as_str()) && !med.is_some_and(|(_, current)| current) {
        return Err(wrong(NOT_CURRENT));
    }
    let amounts = sent.amounts.as_ref().map(|amounts| {
        let amounts = amounts.iter();
        let amounts = amounts.map(|a| a.as_ref().map_or(Value::Null, Amount::value));
        Value::Array(amounts.collect())
    });
    let given = Given {
        times: &texts(&sent.times),
        amounts: &amounts.unwrap_or(Value::Null),
        days: &texts(&sent.days),
        from: &text(&sent.start),
        until: &or_null(sent.until.as_deref()),
        asneeded: sent.asneeded,
        dose: &sent.dose.as_ref().map_or(Value::Null, Amount::value),
    };
    let of = From {
        export: false,
        phone: d.edition == Edition::Phone,
    };
    let line = line::line(&given, of).map_err(wrong)?;
    if !tz.is_empty() {
        zone_checked(d, c, &tz)?;
    }
    let name = med.map(|(med, _)| med.name.as_str());
    let name = name.filter(|name| !name.is_empty()).unwrap_or(&sent.med);
    let mut out = Object::new();
    out.insert("med", text(&sent.med));
    out.insert("name", text(first(name, 300)));
    for (key, value) in &line {
        out.insert(key.as_str().to_owned(), value.clone());
    }
    out.insert("tz", text(&tz));
    Ok(out)
}

/// The activity line: what was done and how many times a day, never the medication or an amount
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
    line: Option<&Object>,
) -> Result<(), ActionError> {
    let mut detail = Object::new();
    detail.insert("change", text(change));
    if let Some(line) = line {
        let times = match line.get("times") {
            Some(Value::Array(times)) => times.len(),
            _ => 0,
        };
        let times = i64::try_from(times).unwrap_or(i64::MAX);
        detail.insert("times", Value::Int(Int::Small(times)));
    }
    gate::log(d, w, c, Some(p), Action::Medication, &Value::Object(detail))
}

/// A line as it is kept, with its switches
fn kept_as(held: &Held) -> Value {
    let mut out = held.body.clone();
    out.insert("on", Value::Bool(held.on));
    let paused = held.listed.get("paused").cloned();
    out.insert("paused", paused.unwrap_or(Value::Bool(false)));
    Value::Object(out)
}

/// The line `id` and the `others` as they are now
fn saved(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    others: &[i64],
) -> Result<Saved, ActionError> {
    let mut ids = others.to_vec();
    ids.push(id);
    ids.sort_unstable();
    ids.dedup();
    let mut kept = Value::Null;
    let mut lines = Vec::new();
    for one in ids {
        let held = held::one(d, w, p, one)?.ok_or_else(no_line)?;
        if one == id {
            kept = kept_as(&held);
        }
        lines.push(Value::Object(held.listed));
    }
    Ok(Saved {
        id,
        line: kept,
        lines,
        removed: Vec::new(),
        tomorrow: false,
        left_out: Vec::new(),
        phone_unread: false,
    })
}

/// Writes the columns of a line, who changed it and when
fn write(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    body: Option<Object>,
    switch: Switch,
) -> Result<(), ActionError> {
    let (user, name) = who(c);
    let body = body.map(|body| Kept(Value::Object(body)));
    let mut columns = vec![
        Change::ChangedBy(user),
        Change::ChangedName(Some(name)),
        Change::Changed(Some(c.seconds())),
    ];
    columns.extend(body.as_ref().map(Change::Body));
    columns.extend(switch.on.map(|on| Change::Remind(i64::from(on))));
    columns.extend(
        switch
            .paused
            .map(|paused| Change::Paused(i64::from(paused))),
    );
    if !med_reminders::update(w, p, id, &columns)? {
        return Err(no_line());
    }
    w.bump(p)?;
    Ok(())
}

fn forget<T>(d: &Desk, p: ProfileId, done: Done<T>) -> Done<T> {
    if done.changed {
        d.forget(p);
    }
    done
}

/// The profile's schedule lines
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Listed, ActionError> {
    d.see(c, p, Role::Viewer, |r| {
        let (lines, left_out) = held::lines(d, r, p)?;
        Ok(Listed {
            lines: lines.into_iter().map(|x| Value::Object(x.listed)).collect(),
            left_out,
        })
    })
}

/// A new line for a medication the records list as current
pub fn add(d: &Desk, c: &Call<'_>, p: ProfileId, sent: &Line) -> Result<Done<Saved>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let records = records(d, c, p)?;
    let records = records.as_deref();
    let line = checked(d, c, sent, None, records)?;
    let today = c.day_in(c.zone);
    let med = medication(records, &sent.med, today).map(|(med, _)| med);
    // a new line runs, whatever ended before
    let line = days::turned_on(line, med, None, today)?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let (user, name) = who(c);
        let body = Kept(Value::Object(line.clone()));
        let new = New {
            id: None,
            body: &body,
            remind: i64::from(sent.on),
            created_by: user,
            created_name: name,
            created: c.seconds(),
            changed_by: None,
            changed_name: None,
            changed: None,
            paused: 0,
        };
        let id = med_reminders::insert(w, p, &new)?;
        w.bump(p)?;
        log(d, w, c, p, "reminder.add", Some(&line))?;
        saved(d, w, p, id, &[])
    })?;
    Ok(forget(d, p, done))
}

/// The day it is on a line's own clock, or on the person's where it has none
fn today_of(r: &Read<'_>, c: &Call<'_>, line: &Object) -> Result<Date, ActionError> {
    match said(line, "tz").and_then(Zone::named) {
        Some(zone) => Ok(c.day_in(&zone)),
        None => gate::today(r, c),
    }
}

/// A line changed whole. `was`: the version the page read. Its times, amounts or days changed, the days before keep
/// what it gave, on a line of their own that ended
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    sent: &Line,
    was: Option<&str>,
) -> Result<Done<Saved>, ActionError> {
    let (line, today) = d.see(c, p, Role::Editor, |r| {
        let line = held::one(d, r, p, id)?.ok_or_else(no_line)?;
        Ok((line, gate::today(r, c)?))
    })?;
    let records = records(d, c, p)?;
    let records = records.as_deref();
    let mut new = checked(d, c, sent, said(&line.body, "med"), records)?;
    let meds = records.map_or(&[][..], Assembled::medications);
    let clock = said(&line.body, "tz").and_then(Zone::named);
    let (phone, phone_unread) = watch(d, c, p)?;
    let sent_by_phone = phone_doses(&phone, Some(clock.as_ref().unwrap_or(c.zone)));
    // on the line's clock, as on a phone, whatever the watch's is
    let phone_unread = phone_unread || doses_unread(&phone, Edition::Phone);
    if said(&line.body, "med") == Some(sent.med.as_str()) {
        for key in ["resumed", "answered"] {
            if let Some(kept) = line.body.get(key).filter(|v| pycompat::json::truthy(v)) {
                new.insert(key, kept.clone());
            }
        }
    }
    let here = c.day_in(c.zone);
    let med = medication(records, &sent.med, here).map(|(med, _)| med);
    let new = days::turned_on(new, med, Some(today), here)?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let line = held::one(d, w, p, id)?.ok_or_else(no_line)?;
        if !versions::of_row(w, p, TABLE, id)?.same(TABLE, id, was) {
            return Err(Said::new(Kind::Stale, CHANGED).into());
        }
        if !line.whole() {
            return Err(ActionError::Unreadable);
        }
        let today = today_of(w, c, &new)?;
        let now = today.isoformat();
        let (all, left_out) = held::lines(d, w, p)?;
        let same_med = line.body.get("med") == new.get("med");
        // those of changes made before this one
        let earlier = match same_med {
            true => days::earlier(&all, &line),
            false => Vec::new(),
        };
        let of = days::Logged {
            meds,
            sent: &sent_by_phone,
            lines: &all,
        };
        let logged = days::logged_today(d, w, c, p, &line, (today, &earlier), &of)?;
        let spans: Vec<(i64, String, String)> = earlier
            .iter()
            .map(|x| {
                let day = |key| said(&x.body, key).unwrap_or_default().to_owned();
                (x.id, day("from"), day("until"))
            })
            .collect();
        let kept = days::after_kept(new.clone(), today, logged, &spans)?;
        let (new, sooner) = kept.map_err(wrong)?;
        let starts = said(&new, "from").unwrap_or_default();
        let later = logged && sent.start <= now && now.as_str() < starts;
        let paused = line.listed.get("paused") == Some(&Value::Bool(true));
        let (before, new) = days::counted_from(&line.body, paused, new, today, logged)?;
        let today_kept = before
            .as_ref()
            .is_some_and(|before| said(before, "until") == Some(now.as_str()));
        // As needed is asked for with no Remind me: today's times keep theirs
        let on = if sent.asneeded { line.on } else { sent.on };
        let mut others = Vec::new();
        if let Some(before) = before {
            others.push(keep_before(w, c, p, &line, before, on)?);
        }
        let mut removed = Vec::new();
        for (x, until) in sooner {
            // one that isn't whole is neither written over nor lost
            let held = all.iter().find(|held| held.id == x);
            let held = held.filter(|held| held.whole());
            let held = held.ok_or(ActionError::Unreadable)?;
            match until {
                Some(until) => {
                    let mut body = held.body.clone();
                    body.insert("until", Value::Str(until));
                    write(w, c, p, x, Some(body), Switch::default())?;
                    log(d, w, c, p, "reminder.change", None)?;
                    others.push(x);
                }
                None => {
                    med_reminders::delete(w, p, x)?;
                    w.bump(p)?;
                    log(d, w, c, p, "reminder.delete", None)?;
                    removed.push(x);
                }
            }
        }
        let asneeded = new.get("asneeded") == Some(&Value::Bool(true));
        let switch = Switch {
            on: Some(if asneeded { sent.on } else { on }),
            paused: None,
        };
        write(w, c, p, id, Some(new.clone()), switch)?;
        log(d, w, c, p, "reminder.change", Some(&new))?;
        Ok(Saved {
            removed,
            tomorrow: later || logged && today_kept,
            left_out,
            phone_unread,
            ..saved(d, w, p, id, &others)?
        })
    })?;
    Ok(forget(d, p, done))
}

/// The days before a change to `line`, kept as a line of their own, set by whoever set it. `on`: the change's Remind me
fn keep_before(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    line: &Held,
    before: Object,
    on: bool,
) -> Result<i64, ActionError> {
    let (user, name) = who(c);
    let (created, created_name) = &line.made;
    let new = New {
        id: None,
        body: &Kept(Value::Object(before)),
        remind: i64::from(on),
        created_by: line.made_by,
        created_name,
        created: *created,
        changed_by: user,
        changed_name: Some(name),
        changed: Some(c.seconds()),
        paused: 0,
    };
    Ok(med_reminders::insert(w, p, &new)?)
}

/// A line's Remind me turned on or off, or the line paused or resumed. Turned on or resumed, one that ended with a
/// listing of its medication runs again from today
pub fn switch(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    switch: Switch,
) -> Result<Done<Saved>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    if switch.on.is_none() && switch.paused.is_none() {
        return Err(wrong("Say on or paused."));
    }
    let runs = switch.on == Some(true) || switch.paused == Some(false);
    let records = match runs {
        true => records(d, c, p)?,
        false => None,
    };
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let line = held::one(d, w, p, id)?.ok_or_else(no_line)?;
        let here = c.day_in(c.zone);
        let key = said(&line.body, "med").unwrap_or_default();
        let med = medication(records.as_deref(), key, here).map(|(med, _)| med);
        if runs && !line.whole() {
            return Err(ActionError::Unreadable);
        }
        let body = match med {
            Some(_) => {
                let today = gate::today(w, c)?;
                Some(days::turned_on(line.body, med, Some(today), here)?)
            }
            None => None,
        };
        write(w, c, p, id, body, switch)?;
        if let Some(on) = switch.on {
            let change = if on { "reminder.on" } else { "reminder.off" };
            log(d, w, c, p, change, None)?;
        }
        if let Some(paused) = switch.paused {
            let change = match paused {
                true => "reminder.pause",
                false => "reminder.resume",
            };
            log(d, w, c, p, change, None)?;
        }
        saved(d, w, p, id, &[])
    })?;
    Ok(forget(d, p, done))
}

/// A line removed. On a phone one that can't be read goes too, as it may be there to be removed for that
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        if d.edition == Edition::Server {
            held::one(d, w, p, id)?.ok_or_else(no_line)?;
        }
        if !med_reminders::delete(w, p, id)? {
            return Err(no_line());
        }
        w.bump(p)?;
        log(d, w, c, p, "reminder.delete", None)
    })?;
    Ok(forget(d, p, done))
}

// read here until the loading of an export is written
const _: () = {
    let _ = (from_export, load_back); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/reminders.rs"]
mod tests;
