//! About this person: the birth date, the sex used for ranges, heights, targets and what the emergency card takes
//! (0.4.2's `routes_person.py`). Saved as the profile's settings

use pycompat::json::{Int, Object, Value};
use pycompat::text::lower;
use records::Edition;
use records::body::watch::{self, WatchFiles};
use records::calc::person::{BLOOD_TYPES, SEXES, from_phone, recorded};
use records::calc::targets::MEASURES;
use store::rows::ProfileId;
use store::rows::people::{Role, role_of};
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, Need};
use crate::settings;

const CONTACTS_CHANGED: &str = "The emergency contacts were changed since this page read them, in another tab or by \
                                someone else. They're shown again as saved now: make the change again.";

/// Each detail's short name and its setting, in the page's order
const KEYS: [(&str, &str); 8] = [
    ("birthDate", "person.birthDate"),
    ("sex", "person.sex"),
    ("heights", "person.heights"),
    ("maxHr", "person.maxHr"),
    ("dueDate", "person.dueDate"),
    ("targets", "person.targets"),
    ("bloodType", "person.bloodType"),
    ("contacts", "person.contacts"),
];

fn wrong(words: impl Into<String>) -> ActionError {
    Said::new(Kind::Wrong, words.into()).into()
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs(list: &[(&str, &str)]) -> Value {
    let list = list.iter().map(|(k, v)| ((*k).to_owned(), string(v)));
    Value::Object(list.collect())
}

/// The details as saved, each filled in, by its short name
fn values(d: &Desk, r: &Read<'_>, p: ProfileId) -> Result<Object, ActionError> {
    let saved = settings::of_profile(d, r, p, &KEYS.map(|(_, key)| key))?;
    Ok(KEYS
        .iter()
        .zip(saved)
        .map(|((name, _), value)| ((*name).to_owned(), value))
        .collect())
}

fn date_of(height: &Value) -> &str {
    match height {
        Value::Object(map) => match map.get("date") {
            Some(Value::Str(date)) => date,
            _ => "",
        },
        _ => "",
    }
}

/// What the page shows; `blood_lab` is the blood type the records hold, or null
pub fn view(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    blood_lab: Value,
) -> Result<Object, ActionError> {
    let records = d.records(c, profile)?;
    let ctx = d.ctx(c);
    let (saved, phone_heights, can_change) = d.see(c, profile, Role::Viewer, |r| {
        let saved = values(d, r, profile)?;
        let mut heights = Vec::new();
        if let Some(rows) = d.rows(r, c, profile)? {
            let files = d.files(r, profile)?;
            let of = WatchFiles {
                files: &files,
                may_clear: false,
                others: &[],
            };
            if let Some(summary) = watch::load(&of, &rows, &ctx)?.summary {
                heights = from_phone(&summary, 40);
            }
        }
        let role = match c.by {
            By::Person { user, .. } if d.edition == Edition::Server => role_of(r, user, profile)?,
            _ => Some(Role::Owner),
        };
        let can_change = matches!(role, Some(Role::Owner | Role::Editor));
        Ok((saved, heights, can_change))
    })?;
    let mut heights = records.map_or_else(Vec::new, |r| recorded(r.records(), 40));
    heights.extend(phone_heights);
    heights.sort_by(|a, b| date_of(b).cmp(date_of(a)));
    let mine: Vec<&str> = match saved.get("heights") {
        Some(Value::Array(mine)) => mine.iter().map(date_of).collect(),
        _ => Vec::new(),
    };
    let heights = heights.into_iter().map(|height| {
        let in_history = mine.contains(&date_of(&height));
        match height {
            Value::Object(mut height) => {
                height.insert("inHistory", Value::Bool(in_history));
                Value::Object(height)
            }
            other => other,
        }
    });
    let heights = Value::Array(heights.collect());
    let measures: Vec<(&str, &str)> = MEASURES.iter().map(|m| (m.id, m.name)).collect();
    let mut out = saved.clone();
    out.insert("recorded", heights);
    out.insert("sexes", pairs(SEXES));
    out.insert("can_change", Value::Bool(can_change));
    out.insert("measures", pairs(&measures));
    out.insert("bloodTypes", pairs(BLOOD_TYPES));
    out.insert("bloodLab", blood_lab);
    out.insert("mostContacts", Value::Int(Int::Small(5)));
    Ok(out)
}

/// What is to change, worked out from the details as they are saved
type Update<'a> = dyn Fn(&Object) -> Result<Vec<(&'static str, Value)>, ActionError> + 'a;

/// Inside the caller's transaction, whose role it has asked: each change checked, then that they agree, then saved with
/// one line each. `how` says in the line what was done to a height
pub(crate) fn apply(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    profile: ProfileId,
    update: &Update<'_>,
    how: Option<&str>,
) -> Result<(), ActionError> {
    let have = values(d, w, profile)?;
    let changes = update(&have)?;
    if changes.is_empty() {
        return Ok(());
    }
    let mut all = have;
    for (name, value) in &changes {
        all.insert(*name, value.clone());
    }
    let ctx = d.ctx(c);
    let clean = |name: &str| {
        let key = KEYS.iter().find(|(n, _)| *n == name).map_or("", |(_, k)| k);
        let value = all.get(name).unwrap_or(&Value::Null);
        settings::check(key, value, &ctx, &d.given())
    };
    let (birth, _, heights, due) = (
        clean("birthDate")?,
        clean("sex")?,
        clean("heights")?,
        clean("dueDate")?,
    );
    settings::agree(&birth, &heights, &due).map_err(wrong)?;
    for name in ["maxHr", "targets", "bloodType", "contacts"] {
        clean(name)?;
    }
    for (name, _) in &changes {
        let value = clean(name)?;
        let key = KEYS.iter().find(|(n, _)| n == name).map_or("", |(_, k)| k);
        settings::save_logged(d, w, c, profile, key, &value, how)?;
    }
    Ok(())
}

fn act(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    update: &Update<'_>,
    how: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let done = gate::act(d, c, Need::Role(profile, Role::Editor), |w| {
        apply(d, w, c, profile, update, how)
    })?;
    if done.changed {
        d.forget(profile);
    }
    Ok(done)
}

/// The details sent that differ from those saved; a target is set, changed or cleared one measure at a time
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    sent: &Object,
) -> Result<Done<()>, ActionError> {
    d.see(c, profile, Role::Editor, |_| Ok(()))?;
    let given = |name: &str| sent.get(name).filter(|v| **v != Value::Null);
    let today = c.day_in(c.zone);
    let mut typed = Vec::new();
    match given("targets") {
        Some(Value::Object(targets)) => {
            for (measure, target) in targets.iter() {
                let target = match target {
                    Value::Null => None,
                    said => {
                        let said = settings::typed_target(measure.as_str(), said, today);
                        Some(said.map_err(wrong)?)
                    }
                };
                typed.push((measure.as_str().to_owned(), target));
            }
        }
        Some(_) => {
            return Err(wrong(
                "Targets must be a list of measures, each with its target.",
            ));
        }
        None => {}
    }
    let update = |have: &Object| {
        let now = |name: &str| have.get(name).unwrap_or(&Value::Null);
        if let (Some(_), Some(was)) = (given("contacts"), given("contactsWas"))
            && !settings::same(was, now("contacts"))
        {
            return Err(Said::new(Kind::Conflict, CONTACTS_CHANGED).into());
        }
        let mut out = Vec::new();
        for name in [
            "birthDate",
            "sex",
            "maxHr",
            "dueDate",
            "bloodType",
            "contacts",
        ] {
            if let Some(value) = given(name)
                && !settings::same(value, now(name))
            {
                out.push((name, value.clone()));
            }
        }
        if !typed.is_empty() {
            let had = match now("targets") {
                Value::Object(had) => had.clone(),
                _ => Object::new(),
            };
            let mut all = had.clone();
            for (measure, target) in &typed {
                match target {
                    Some(target) => {
                        all.insert(measure.clone(), target.clone());
                    }
                    None => {
                        all.remove(measure);
                    }
                }
            }
            let all = Value::Object(all);
            if !settings::same(&all, &Value::Object(had)) {
                out.push(("targets", all));
            }
        }
        Ok(out)
    };
    act(d, c, profile, &update, None)
}

/// The heights saved but the one on `day`, and whether there was one
fn without(have: &Object, day: &str) -> (Vec<Value>, bool) {
    let all = match have.get("heights") {
        Some(Value::Array(all)) => all.as_slice(),
        _ => &[],
    };
    let left: Vec<Value> = all.iter().filter(|h| date_of(h) != day).cloned().collect();
    let was = left.len() != all.len();
    (left, was)
}

/// A height as typed, in centimeters: `{date, unit, cm | ft, inches}`
fn entry(d: &Desk, c: &Call<'_>, sent: &Object) -> Result<Value, ActionError> {
    let given = |name: &str| sent.get(name).filter(|v| **v != Value::Null);
    let unit = match given("unit") {
        Some(Value::Str(unit)) => lower(unit),
        _ => "cm".to_owned(),
    };
    let cm = match (given("cm"), unit.as_str()) {
        (Some(cm), _) => cm.clone(),
        (None, "ftin") => {
            let part = |name: &str, said: &str| match given(name) {
                None => Ok(None),
                Some(value) => {
                    let number = match value {
                        Value::Int(n) => n.to_f64(),
                        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
                        _ => None,
                    };
                    let number = number.filter(|x| *x >= 0.0);
                    number
                        .map(Some)
                        .ok_or_else(|| wrong(format!("The {said} must be a number, 0 or more.")))
                }
            };
            let (feet, inches) = (part("ft", "feet")?, part("inches", "inches")?);
            if feet.is_none() && inches.is_none() {
                return Err(wrong("Give the height in feet and inches."));
            }
            let all = feet.unwrap_or(0.0) * 12.0 + inches.unwrap_or(0.0);
            Value::Float(pycompat::number::round_to(all * 2.54, 2))
        }
        (None, _) => return Err(wrong("Give the height in cm.")),
    };
    let date = sent.get("date").cloned().unwrap_or(Value::Null);
    let typed = [("date", date), ("cm", cm), ("unit", Value::Str(unit))];
    let typed = typed.into_iter().map(|(k, v)| (k.to_owned(), v));
    let list = Value::Array(vec![Value::Object(typed.collect())]);
    let checked = settings::check("person.heights", &list, &d.ctx(c), &d.given())?;
    let one = match checked {
        Value::Array(mut list) => list.pop(),
        _ => None,
    };
    one.ok_or(ActionError::Unreadable)
}

/// A height added to the history; one on the same day is replaced
pub fn add_height(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    sent: &Object,
) -> Result<Done<()>, ActionError> {
    d.see(c, profile, Role::Editor, |_| Ok(()))?;
    let new = entry(d, c, sent)?;
    let update = |have: &Object| {
        let (mut heights, _) = without(have, date_of(&new));
        heights.push(new.clone());
        Ok(vec![("heights", Value::Array(heights))])
    };
    act(d, c, profile, &update, Some("add"))
}

pub fn remove_height(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    day: &str,
) -> Result<Done<()>, ActionError> {
    let update = |have: &Object| {
        let (left, was) = without(have, day);
        if !was {
            return Err(Said::new(Kind::Gone, "There's no height on that day.").into());
        }
        Ok(vec![("heights", Value::Array(left))])
    };
    act(d, c, profile, &update, Some("remove"))
}
