//! What is left of a medication (0.4.2's `med_supply.py` and the last part of `routes_meds.py`): the person's own
//! numbers it is counted with, and their counts of what was left. A count removed is put back by adding it again

mod checks;

use std::collections::HashSet;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::first;
use records::meds::schedule::{self, Line};
use records::meds::supply::{LEAD, Profile, Supply, Unread, WORDS, estimate, listing, phoned};
use records::snapshot::rows::MedSupplyRow;
use records::{Edition, LogicError};
use store::activity::Action;
use store::error::StoreError;
use store::rows::ProfileId;
use store::rows::entries::med_supply::{self, Change, New};
use store::rows::people::Role;
use store::rows::versions;
use store::sealed::Kept;
use store::tx::{Read, Write};

use super::reminders::{Amount, LeftOut, brought_by, left_out, medication, records, watch, who};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, CHANGED, Need};
use crate::imports::back::Back;
use crate::settings;
use checks::{Of, changes, clean};

const TABLE: &str = "med_supply";
const NO_MED: &str = "That isn't one of this profile's current medications.";
const NO_COUNT: &str = "That count isn't one of this medication's.";

/// A medication's own numbers as they are sent: one that is none is cleared
pub struct Numbers {
    /// The medication's key
    pub med: String,
    /// The usual days' supply, 1 to 400
    pub usual_days: Option<f64>,
    /// The usual quantity
    pub usual_qty: Option<Amount>,
    /// The days before its end that it is said to be running low, 1 to 60; none: the profile's
    pub lead: Option<f64>,
    pub remind: bool,
    /// Not counted
    pub off: bool,
}

/// What was left of a medication on a day
pub struct Count {
    /// The medication's key
    pub med: String,
    /// YYYY-MM-DD, no later than today
    pub day: String,
    /// From 0
    pub amount: Option<f64>,
    pub unit: Option<String>,
}

/// A medication's numbers and its count now
pub struct Standing {
    /// Its row as the records list it, or none: `supply`
    pub supply: Vec<Value>,
    /// Its count, null where it isn't a current medication: `estimate`. As in [`Counted::estimates`]
    pub estimate: Value,
    pub unread: NotRead,
}

/// What the counts would rest on and can't be read
#[derive(Debug, Default)]
pub struct NotRead {
    /// The profile's supply settings
    pub supply: Vec<LeftOut>,
    /// Its schedule lines
    pub lines: Vec<LeftOut>,
    /// The profile's days before, `meds.refillLead`: the counts go by the default
    pub lead: bool,
    /// The phone's doses, for the caller's log: the counts are made as if it had sent none
    pub phone: bool,
}

/// Each current medication's count
pub struct Counted {
    /// One that rests on something that can't be read has `unread`, which is true: what is left isn't counted by the
    /// schedule, and that none is said to be running low doesn't mean there is enough
    pub estimates: Vec<Value>,
    /// The person's day they are counted for
    pub today: Date,
    /// The profile's days before
    pub lead: Value,
    /// What a count may say
    pub words: Value,
    pub unread: NotRead,
}

fn gone(words: &'static str) -> ActionError {
    Said::new(Kind::Gone, words).into()
}

fn wrong(words: String) -> ActionError {
    Said::new(Kind::Wrong, words).into()
}

/// One medication's settings as they are stored
struct Held {
    id: i64,
    body: Object,
    /// As the records list them
    listed: Value,
}

/// Whether a row's settings are as they are saved: one of another kind among them, a count too, makes what is counted
/// with them unknown
fn sound(body: &Object) -> bool {
    let of = Of {
        today: None,
        export: true,
        phone: false,
    };
    clean(&Value::Object(body.clone()), of).is_ok()
}

fn text_of(body: &Object, key: &str) -> Option<String> {
    match body.get(key) {
        Some(Value::Str(text)) => Some(text.clone()),
        _ => None,
    }
}

/// Whether one of these rows may be any medication's
fn anyone_s(left_out: &[LeftOut]) -> bool {
    left_out.iter().any(|left| left.med.is_none())
}

/// The profile's supply settings that say whose they are, oldest first, and those that can't be read, or not whole: one
/// of those that says whose it is is among the first too
fn held(r: &Read<'_>, p: ProfileId) -> Result<(Vec<Held>, Vec<LeftOut>), ActionError> {
    let (mut out, mut left_out) = (Vec::new(), Vec::new());
    for row in med_supply::of_profile(r, p)? {
        let row = match row {
            Ok(row) => row,
            // a column beside the body holds another kind: which row it is isn't told
            Err(StoreError::Body { .. }) => {
                left_out.push(LeftOut {
                    id: None,
                    med: None,
                });
                continue;
            }
            Err(error) => return Err(error.into()),
        };
        let id = row.id;
        let left = LeftOut {
            id: Some(id),
            med: None,
        };
        let Ok(body) = r.open(&row.body) else {
            left_out.push(left);
            continue;
        };
        let changed = row.changed.as_ref();
        let as_read = [MedSupplyRow {
            id,
            profile_id: p.0,
            body: body.0,
            created_by: row.made.user,
            created_name: row.made.name.as_str().into(),
            created: row.made.at,
            changed_by: changed.and_then(|by| by.user),
            changed_name: changed.and_then(|by| by.name.as_deref()).map(Into::into),
            changed: changed.and_then(|by| by.at),
        }];
        let versions = versions::of_row(r, p, TABLE, id)?;
        let rev = |id| versions.of(TABLE, id).unwrap_or_default().to_owned();
        let listed = match listing(&as_read, &rev) {
            Ok(mut listed) => listed.pop(),
            Err(LogicError::Unreadable(_)) => None,
            Err(error) => return Err(error.into()),
        };
        let [as_read] = as_read;
        let (Some(listed), Value::Object(body)) = (listed, as_read.body) else {
            left_out.push(left);
            continue;
        };
        // whose they are isn't known without the medication's key
        if !matches!(body.get("med"), Some(Value::Str(med)) if !med.is_empty()) {
            left_out.push(left);
            continue;
        }
        if !sound(&body) {
            left_out.push(LeftOut {
                id: Some(id),
                med: text_of(&body, "med"),
            });
        }
        out.push(Held { id, body, listed });
    }
    Ok((out, left_out))
}

fn of_med(held: &Held, med: &str) -> bool {
    matches!(held.body.get("med"), Some(Value::Str(of)) if of == med)
}

/// The settings of the medication `med`, none where it has none yet. Where that isn't known, as a row can't be read,
/// `Unreadable`: nothing is added beside what may be there
fn find(r: &Read<'_>, p: ProfileId, med: &str) -> Result<Option<Held>, ActionError> {
    let (rows, left_out) = held(r, p)?;
    let found = rows.into_iter().find(|held| of_med(held, med));
    if found.is_none() && anyone_s(&left_out) {
        return Err(ActionError::Unreadable);
    }
    Ok(found)
}

/// The version the page sent is the row's now, or it knew of none and there is none
fn same(
    r: &Read<'_>,
    p: ProfileId,
    have: Option<&Held>,
    was: Option<&str>,
) -> Result<(), ActionError> {
    let same = match have {
        Some(have) => versions::of_row(r, p, TABLE, have.id)?.same(TABLE, have.id, was),
        None => was == Some(""),
    };
    match same {
        true => Ok(()),
        false => Err(Said::new(Kind::Stale, CHANGED).into()),
    }
}

/// Keeps `body` as its medication's settings: its row changed, or one added
fn put(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    have: Option<&Held>,
    body: Object,
) -> Result<(), ActionError> {
    let (user, name) = who(c);
    let body = Kept(Value::Object(body));
    let at = c.seconds();
    match have {
        Some(have) => {
            let columns = [
                Change::Body(&body),
                Change::ChangedBy(user),
                Change::ChangedName(Some(name)),
                Change::Changed(Some(at)),
            ];
            med_supply::update(w, p, have.id, &columns)?;
        }
        None => {
            let new = New {
                id: None,
                body: &body,
                created_by: user,
                created_name: name,
                created: at,
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            med_supply::insert(w, p, &new)?;
        }
    }
    w.bump(p)?;
    Ok(())
}

/// The name of the profile's current medication of this key
fn current_name(d: &Desk, c: &Call<'_>, p: ProfileId, med: &str) -> Result<String, ActionError> {
    let records = records(d, c, p)?;
    match medication(records.as_deref(), med, c.day_in(c.zone)) {
        Some((found, true)) => {
            let name = match found.name.is_empty() {
                true => med,
                false => &found.name,
            };
            Ok(first(name, 300).to_owned())
        }
        _ => Err(gone(NO_MED)),
    }
}

/// The activity line: which part changed, never the medication, an amount or a day
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
) -> Result<(), ActionError> {
    let mut detail = Object::new();
    detail.insert("change", Value::Str(format!("supply.{change}")));
    gate::log(d, w, c, Some(p), Action::Medication, &Value::Object(detail))
}

fn forget<T>(d: &Desk, p: ProfileId, done: Done<T>) -> Done<T> {
    if done.changed {
        d.forget(p);
    }
    done
}

fn checking(d: &Desk, today: Option<Date>) -> Of {
    Of {
        today,
        export: false,
        phone: d.edition == Edition::Phone,
    }
}

fn number(n: Option<f64>) -> Value {
    n.map_or(Value::Null, Value::Float)
}

fn counts_of(have: Option<&Held>) -> Value {
    let counts = have.and_then(|have| have.body.get("counts"));
    let counts = counts.filter(|counts| truthy(counts));
    counts.cloned().unwrap_or(Value::Array(Vec::new()))
}

/// A current medication's own numbers, its counts kept. `was`: the version the page read, "" for none yet. Logged once
/// for each part that changed; nothing changed, nothing written
pub fn set(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &Numbers,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let name = current_name(d, c, p, &sent.med)?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let have = find(w, p, &sent.med)?;
        let mut given = Object::new();
        given.insert("usual_days", number(sent.usual_days));
        let qty = sent.usual_qty.as_ref();
        given.insert("usual_qty", qty.map_or(Value::Null, Amount::value));
        given.insert("lead", number(sent.lead));
        given.insert("remind", Value::Bool(sent.remind));
        given.insert("off", Value::Bool(sent.off));
        given.insert("med", Value::Str(sent.med.clone()));
        given.insert("name", Value::Str(name));
        given.insert("counts", counts_of(have.as_ref()));
        let now = clean(&Value::Object(given), checking(d, None)).map_err(wrong)?;
        same(w, p, have.as_ref(), was)?;
        let done = changes(have.as_ref().map(|have| &have.body), &now);
        if !done.is_empty() {
            put(w, c, p, have.as_ref(), now)?;
        }
        for change in done {
            log(d, w, c, p, change)?;
        }
        Ok(())
    })?;
    Ok(forget(d, p, done))
}

/// What is left of a current medication on a day, no later than the person's today (a day's grace: the clock the day was
/// read on may be ahead); the latest 20 are kept
pub fn add_count(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &Count,
) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let name = current_name(d, c, p, &sent.med)?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let today = gate::today(w, c)?;
        let grace = Date::from_ordinal(today.ordinal() + 1).unwrap_or(today);
        let have = find(w, p, &sent.med)?;
        let mut count = Object::new();
        count.insert("day", Value::Str(sent.day.clone()));
        count.insert("amount", number(sent.amount));
        let unit = sent.unit.clone().map_or(Value::Null, Value::Str);
        count.insert("unit", unit);
        let mut alone = Object::new();
        alone.insert("med", Value::Str(sent.med.clone()));
        alone.insert("counts", Value::Array(vec![Value::Object(count)]));
        let mut alone = clean(&Value::Object(alone), checking(d, Some(grace))).map_err(wrong)?;
        let mut counts = counts_of(have.as_ref());
        if let (Value::Array(counts), Some(Value::Array(new))) =
            (&mut counts, alone.get_mut("counts"))
        {
            counts.append(new);
        }
        let mut given = have.as_ref().map_or_else(Object::new, |h| h.body.clone());
        given.insert("med", Value::Str(sent.med.clone()));
        given.insert("name", Value::Str(name));
        given.insert("counts", counts);
        let now = clean(&Value::Object(given), checking(d, None)).map_err(wrong)?;
        put(w, c, p, have.as_ref(), now)?;
        log(d, w, c, p, "count.add")
    })?;
    Ok(forget(d, p, done))
}

/// A current medication's count removed, by its place among the row's, oldest first; gives the count, which an undo
/// adds again with [`add_count`]
pub fn remove_count(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    med: &str,
    place: i64,
    was: Option<&str>,
) -> Result<Done<Value>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    current_name(d, c, p, med)?;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let have = find(w, p, med)?.ok_or_else(|| gone(NO_COUNT))?;
        same(w, p, Some(&have), was)?;
        let Value::Array(mut counts) = counts_of(Some(&have)) else {
            return Err(ActionError::Unreadable);
        };
        let place = usize::try_from(place).ok().filter(|i| *i < counts.len()); // weakened: none is no count, said next
        let removed = counts.remove(place.ok_or_else(|| gone(NO_COUNT))?);
        let mut body = have.body.clone();
        body.insert("counts", Value::Array(counts));
        put(w, c, p, Some(&have), body)?;
        log(d, w, c, p, "count.delete")?;
        Ok(removed)
    })?;
    Ok(forget(d, p, done))
}

/// A schedule line, or a row of settings, that stands for one that can't be read: `records` makes no count by the
/// schedule with it
fn stand_in(med: &str) -> Value {
    let mut out = Object::new();
    out.insert("med", Value::Str(med.to_owned()));
    out.insert("counts", Value::Bool(true));
    Value::Object(out)
}

/// Each current medication's count for the person's today, with the rows it is made of
fn counted(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<(Counted, Vec<Held>, Vec<String>), ActionError> {
    let mut unread = NotRead::default();
    let (today, lead, rows) = d.see(c, p, Role::Viewer, |r| {
        let lead = match settings::of_profile(d, r, p, &["meds.refillLead"]) {
            Ok(lead) => lead.into_iter().next(),
            Err(ActionError::Unreadable) => None,
            Err(error) => return Err(error),
        };
        unread.lines = left_out(d, r, p)?;
        let rows;
        (rows, unread.supply) = held(r, p)?;
        Ok((gate::today(r, c)?, lead, rows))
    })?;
    let lead = match lead {
        Some(Value::Int(Int::Small(lead))) => lead,
        _ => {
            unread.lead = true;
            LEAD
        }
    };
    // whether a medication's count rests on something that can't be read: a line of its own, or one that may be; its
    // own settings; or some row that may hold them
    let line = |med: &str| {
        let mut lines = unread.lines.iter();
        lines.any(|left| left.med.as_deref().is_none_or(|of| of == med))
    };
    let settings_of = |med: &str| match rows.iter().rev().find(|held| of_med(held, med)) {
        Some(held) => !sound(&held.body),
        None => anyone_s(&unread.supply),
    };
    let records = records(d, c, p)?;
    let words = WORDS.iter().map(|(key, said)| {
        let said = Value::Str((*said).to_owned());
        ((*key).to_owned(), said)
    });
    let (mut estimates, mut keys) = (Vec::new(), Vec::new());
    let mut phone_unread = false;
    if let Some(records) = records {
        let listed = |part: &str| match records.records().rest.get(part) {
            Some(Value::Array(items)) => items.as_slice(),
            _ => &[],
        };
        let (watch, lacks) = watch(d, c, p)?;
        phone_unread = lacks;
        let phone = phoned(&watch, d.edition, c.zone);
        let meds = || records.medications().iter().map(|med| med.key.as_str());
        let mut lines = schedule::lines(listed("reminders"));
        lines.extend(
            meds()
                .filter(|med| line(med))
                .filter_map(|med| Line::of(&stand_in(med))),
        );
        let mut own = listed("supply").to_vec();
        for med in meds().filter(|med| settings_of(med)) {
            let its = |row: &&mut Value| matches!(row, Value::Object(row) if text_of(row, "med").as_deref() == Some(med));
            match own.iter_mut().rev().find(its) {
                Some(Value::Object(row)) => {
                    row.insert("counts", Value::Bool(true));
                }
                _ => own.push(stand_in(med)),
            }
        }
        let of = Profile {
            medications: records.medications(),
            lines: &lines,
            doses: records.doses(),
            phone: &phone,
            own: &own,
            unread: Unread::default(),
        };
        for one in estimate(&of, today, lead, c.zone) {
            let mut said = Supply::write(&one);
            if !one.off && (line(&one.key) || settings_of(&one.key)) {
                said.insert("unread", Value::Bool(true));
            }
            keys.push(one.key);
            estimates.push(Value::Object(said));
        }
    }
    let out = Counted {
        estimates,
        today,
        lead: Value::Int(Int::Small(lead)),
        words: Value::Object(words.collect()),
        unread: NotRead {
            phone: phone_unread,
            ..unread
        },
    };
    Ok((out, rows, keys))
}

/// What a change to a medication's supply is answered with: its settings and its count now, of what is saved
pub fn standing(d: &Desk, c: &Call<'_>, p: ProfileId, med: &str) -> Result<Standing, ActionError> {
    let (counted, rows, keys) = counted(d, c, p)?;
    let mut counts = keys.iter().zip(counted.estimates);
    let estimate = counts.find(|(key, _)| *key == med).map(|(_, count)| count);
    Ok(Standing {
        supply: rows
            .into_iter()
            .filter(|held| of_med(held, med))
            .map(|held| held.listed)
            .collect(),
        estimate: estimate.unwrap_or(Value::Null),
        unread: counted.unread,
    })
}

/// Each current medication's count
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Counted, ActionError> {
    Ok(counted(d, c, p)?.0)
}

/// A supply setting of an export as it is kept here, or why it can't be loaded
pub(crate) fn from_export(d: &Desk, x: &Value) -> Result<Object, String> {
    let of = Of {
        export: true,
        ..checking(d, None)
    };
    clean(x, of)
}

/// What the loading of an export's supply settings says
pub(crate) struct Loaded {
    /// The rows here that can't be read
    pub(crate) left_out: Vec<LeftOut>,
    /// The medications whose settings weren't loaded, by their keys: one of those rows may be theirs
    pub(crate) skipped: Vec<String>,
}

/// Puts an export's supply settings back, in the loading's transaction: `got` is each as the export has it, with what
/// [`from_export`] made of it, its medication's key as it is now. Those of a medication that has its own here are left
/// as the profile has them. Gives the rows here that can't be read, which may be of a medication loaded
pub(crate) fn load_back(
    b: &mut Back<'_>,
    w: &Write<'_>,
    got: &[(Value, Object)],
) -> Result<Loaded, ActionError> {
    let (rows, left_out) = held(w, b.p)?;
    let med_of = |body: &Object| text_of(body, "med").unwrap_or_default();
    let mut keys: HashSet<String> = rows.iter().map(|held| med_of(&held.body)).collect();
    for (x, body) in got {
        let Value::Object(x) = x else { continue };
        if !keys.insert(med_of(body)) {
            b.counts.add("here", 1);
            continue;
        }
        let of = brought_by(x);
        let new = New {
            id: None,
            body: &Kept(Value::Object(body.clone())),
            created_by: None,
            created_name: &of.by,
            created: of.at.filter(|at| *at != 0).unwrap_or(b.c.seconds()),
            changed_by: None,
            changed_name: of.changed_by.as_deref(),
            changed: of.changed,
        };
        med_supply::insert(w, b.p, &new)?;
        b.counts.add("supply", 1);
    }
    Ok(Loaded {
        left_out,
        skipped: Vec::new(),
    })
}

// read here until the loading of an export is written
const _: () = {
    let _ = (from_export, load_back); // weakened: only names them
};
const _: fn(&Loaded) = |loaded| {
    let _ = (&loaded.left_out, &loaded.skipped); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/supply.rs"]
mod tests;
