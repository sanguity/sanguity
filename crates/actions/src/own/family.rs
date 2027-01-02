//! Family history a person writes, and what they hide of the records'

use std::collections::BTreeSet;

use pycompat::json::{Object, Value, truthy};
use pycompat::text::{first, join_words, strip};
use records::assemble::Mode;
use records::own::family::entry_key;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::family_entries as rows;
use store::rows::people::Role;
use store::sealed::Kept;
use store::tx::Write;

use super::back::Back;
use super::{
    Checked, Part, Stamps, act, at, log, longer, object, parts, random, readable, refused,
    same_version, straight, text, unsaid, who, wrong,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind};

const TABLE: &str = "family_entries";
const CONDITIONS_MOST: usize = 30;
/// The most characters of a records' key an export's hiding keeps
const KEY_MOST: usize = 4000;

const NO_OWN: &str = "No such family history entry of your own.";
const NO_LISTED: &str = "No such family history entry in the records.";

/// An entry of the person's own, by its row and its key
pub struct Own {
    pub id: i64,
    pub key: String,
}

/// An entry removed: what it was, in the fields [`add`] takes, its key with them
pub struct Gone {
    pub key: String,
    pub was: Object,
}

unsaid!(Own, Gone);

/// A field on one line, or a note as it was typed
fn line(given: &Value, most: usize, what: &str) -> Checked<String> {
    let given = match given {
        Value::Null => return Ok(String::new()),
        Value::Str(given) => straight(given),
        _ => return Err(format!("The {what} must be text.")),
    };
    let kept = match what {
        "note" => strip(&given).to_owned(),
        _ => join_words(&given),
    };
    match longer(&kept, most) {
        true => Err(format!(
            "The {what} is too long (at most {most} characters)."
        )),
        false => Ok(kept),
    }
}

/// An own entry's fields as they are kept (`family.check`)
fn check(f: &Object) -> Checked<Object> {
    let relation = line(at(f, "relation"), 100, "relative")?;
    if relation.is_empty() {
        return Err("Say who the relative is (mother, brother…).".to_owned());
    }
    let mut out = Object::from([("relation", Value::Str(relation))]);
    let name = line(at(f, "name"), 100, "name")?;
    if !name.is_empty() {
        out.insert("name", Value::Str(name));
    }
    let given = match at(f, "conditions") {
        given if !truthy(given) => &[],
        Value::Array(given) if given.len() <= CONDITIONS_MOST => given.as_slice(),
        _ => return Err(format!("Give at most {CONDITIONS_MOST} conditions.")),
    };
    let mut conditions = Vec::with_capacity(given.len());
    for condition in given {
        let Value::Object(condition) = condition else {
            return Err("A condition must have a name.".to_owned());
        };
        let name = line(at(condition, "name"), 200, "condition")?;
        let onset = line(at(condition, "onset"), 40, "onset age")?;
        if name.is_empty() && onset.is_empty() {
            continue;
        }
        if name.is_empty() {
            return Err("Give the condition's name, or leave its onset age empty.".to_owned());
        }
        let mut kept = Object::from([("name", Value::Str(name))]);
        if !onset.is_empty() {
            kept.insert("onset", Value::Str(onset));
        }
        conditions.push(Value::Object(kept));
    }
    out.insert("conditions", Value::Array(conditions));
    let died = match at(f, "status") {
        status if !truthy(status) => None,
        Value::Str(status) if status == "living" => Some(false),
        Value::Str(status) if status == "deceased" => Some(true),
        _ => return Err("Say living, deceased, or neither.".to_owned()),
    };
    if let Some(died) = died {
        out.insert("deceased", Value::Bool(died));
    }
    let age = line(at(f, "deathAge"), 40, "age at death")?;
    if !age.is_empty() {
        if died != Some(true) {
            return Err("An age at death needs Deceased.".to_owned());
        }
        out.insert("deathAge", Value::Str(age));
    }
    let note = line(at(f, "note"), 2000, "note")?;
    if !note.is_empty() {
        out.insert("note", Value::Str(note));
    }
    Ok(out)
}

/// Whether this is a key the app gives an entry of the person's own
fn own_key(key: &str) -> bool {
    // a pattern's `$` stands before a line feed at the end too
    let hex = key
        .strip_suffix('\n')
        .unwrap_or(key)
        .strip_prefix("own:")
        .unwrap_or_default();
    (8..=32).contains(&hex.len()) && hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn has_key(body: &Object, key: &str) -> bool {
    matches!(at(body, "key"), Value::Str(held) if held == key)
}

/// The profile's first row with this key that `wanted` takes. Where none is found and one can't be read, that one may
/// be it
fn find(
    w: &Write<'_>,
    p: ProfileId,
    key: &str,
    wanted: impl Fn(&Object) -> bool,
) -> Result<Option<i64>, ActionError> {
    let mut unread = false;
    for row in rows::of_profile(w, p)? {
        match readable(row).and_then(|row| Ok((row.id, object(w, &row.body)?))) {
            Ok((id, body)) if has_key(&body, key) && wanted(&body) => return Ok(Some(id)),
            Ok(_) => {}
            Err(ActionError::Unreadable) => unread = true,
            Err(error) => return Err(error),
        }
    }
    match unread {
        true => Err(ActionError::Unreadable),
        false => Ok(None),
    }
}

fn own(body: &Object) -> bool {
    truthy(at(body, "own"))
}

/// The person's own entry of this number, whose body is none of a hiding's
fn own_entry(w: &Write<'_>, p: ProfileId, id: i64) -> Result<(Object, String), ActionError> {
    let gone = || refused(Kind::Gone, NO_OWN);
    let row = readable(rows::get(w, p, id))?.ok_or_else(gone)?;
    let body = object(w, &row.body)?;
    if !own(&body) {
        return Err(gone());
    }
    let Value::Str(key) = at(&body, "key") else {
        return Err(ActionError::Unreadable);
    };
    let key = key.clone();
    Ok((body, key))
}

/// An own entry's body, of its fields
fn body_of(key: &str, fields: Object) -> Kept {
    let mut body = Object::from([("key", text(key)), ("own", Value::Bool(true))]);
    body.extend(fields);
    Kept(Value::Object(body))
}

fn insert(w: &Write<'_>, c: &Call<'_>, p: ProfileId, body: &Kept) -> Result<i64, ActionError> {
    let (by, name) = who(c);
    let new = rows::New {
        id: None,
        body,
        created_by: by,
        created_name: name,
        created: c.seconds(),
        changed_by: None,
        changed_name: None,
        changed: None,
    };
    let id = rows::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(id)
}

/// Adds an entry of the person's own, or with `key` puts back the one that had it
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
    key: Option<&str>,
) -> Result<Done<Own>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let fields = check(fields).map_err(wrong)?;
    act(d, c, p, |w| {
        let (key, did) = match key {
            None => (format!("own:{}", random()?), "add"),
            Some(key) => {
                if !own_key(key) {
                    return Err(wrong("That isn't an entry of your own to put back."));
                }
                if find(w, p, key, |_| true)?.is_some() {
                    return Err(wrong("That entry is here already."));
                }
                (key.to_owned(), "back")
            }
        };
        let id = insert(w, c, p, &body_of(&key, fields))?;
        log(d, w, c, p, Action::Family, did)?;
        Ok(Own { id, key })
    })
}

/// Replaces the fields of an entry of the person's own. `was`: the version the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<Own>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let fields = check(fields).map_err(wrong)?;
    act(d, c, p, |w| {
        if readable(rows::get(w, p, id))?.is_some() {
            same_version(w, p, TABLE, id, was)?;
        }
        let (_, key) = own_entry(w, p, id)?;
        let (by, name) = who(c);
        let body = body_of(&key, fields);
        let changes = [
            rows::Change::Body(&body),
            rows::Change::ChangedBy(by),
            rows::Change::ChangedName(Some(name)),
            rows::Change::Changed(Some(c.seconds())),
        ];
        rows::update(w, p, id, &changes)?;
        w.bump(p)?;
        log(d, w, c, p, Action::Family, "change")?;
        Ok(Own { id, key })
    })
}

/// Removes an entry of the person's own
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Gone>, ActionError> {
    act(d, c, p, |w| {
        let (mut was, key) = own_entry(w, p, id)?;
        rows::delete(w, p, id)?;
        w.bump(p)?;
        log(d, w, c, p, Action::Family, "delete")?;
        was.remove("own");
        let status = match was.remove("deceased") {
            None => "",
            Some(died) if truthy(&died) => "deceased",
            Some(_) => "living",
        };
        was.insert("status", text(status));
        Ok(Gone { key, was })
    })
}

/// The keys of the records' own entries, hidden or not, and whether some of what came in couldn't be read
fn record_keys(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<(BTreeSet<String>, bool), ActionError> {
    let Some(now) = d.within(w, c, p, Mode::AsImported)? else {
        return Ok((BTreeSet::new(), false));
    };
    let records = now.records.records();
    let listed = match records.rest.get("familyHistory") {
        Some(Value::Array(listed)) => listed.as_slice(),
        _ => &[],
    };
    let keys = listed.iter().filter_map(|entry| match entry {
        Value::Object(entry) => Some(entry_key(entry)),
        _ => None,
    });
    let unread = now.rows.unread.of("imports", "meta") > 0;
    Ok((
        keys.collect(),
        unread || records.says_left_out("familyHistory"),
    ))
}

/// Hides an entry of the records', or shows it again: its records stay as they are. Gives the hiding's row, none once
/// it is shown
pub fn hide(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    key: &str,
    hidden: bool,
) -> Result<Done<Option<i64>>, ActionError> {
    act(d, c, p, |w| {
        let gone = || refused(Kind::Gone, NO_LISTED);
        if key.starts_with("own:") {
            return Err(gone());
        }
        let (keys, unread) = record_keys(d, w, c, p)?;
        if !keys.contains(key) {
            return Err(if unread {
                ActionError::Unreadable
            } else {
                gone()
            });
        }
        let hiding = find(w, p, key, |body| !own(body))?;
        let id = match (hidden, hiding) {
            (true, Some(id)) => Some(id),
            (true, None) => {
                let body = [("key", text(key)), ("hidden", Value::Bool(true))];
                Some(insert(w, c, p, &Kept(Value::Object(body.into())))?)
            }
            (false, Some(id)) => {
                rows::delete(w, p, id)?;
                w.bump(p)?;
                None
            }
            (false, None) => None,
        };
        let did = if hidden { "hide" } else { "show" };
        log(d, w, c, p, Action::Family, did)?;
        Ok(id)
    })
}

/// A row of an export's family history, as it is kept (`family.restore_body`)
fn from_export(x: &Value) -> Checked<Object> {
    let given = match x {
        Value::Object(x) => match at(x, "key") {
            Value::Str(key) if !strip(key).is_empty() => Some((x, key)),
            _ => None,
        },
        _ => None,
    };
    let (x, key) = given.ok_or_else(|| "it has no key".to_owned())?;
    if truthy(at(x, "own")) {
        if !own_key(key) {
            return Err("its key isn't one of an entry of your own".to_owned());
        }
        let status = match x.get("deceased") {
            None => "",
            Some(died) if truthy(died) => "deceased",
            Some(_) => "living",
        };
        let keys = ["relation", "name", "deathAge", "note", "conditions"];
        let fields = keys.iter().map(|&key| (key, at(x, key).clone()));
        let mut fields: Object = fields.collect();
        fields.insert("status", text(status));
        let Kept(Value::Object(body)) = body_of(key, check(&fields)?) else {
            return Err("it isn't an object".to_owned());
        };
        return Ok(body);
    }
    if !truthy(at(x, "hidden")) {
        return Err("it changes nothing".to_owned());
    }
    let key = text(first(key, KEY_MOST));
    Ok([("key", key), ("hidden", Value::Bool(true))].into())
}

/// The family history of an export's data, each row as it is kept. Needs no database: for an upload before its review
/// too
pub(crate) fn check_back(data: &Object) -> Result<Vec<Part<'_>>, ActionError> {
    parts(data, "familyEntries", "family history entry", from_export)
}

/// Puts back an export's family history of one's own and its hidings of the records': one whose key is here is here
/// already, and so is any that a row which can't be read may be
pub(crate) fn load_back(
    w: &Write<'_>,
    back: &mut Back<'_>,
    given: &[Part<'_>],
) -> Result<(), ActionError> {
    let p = back.p;
    let held = back.d.rows_of(w, p, &[TABLE])?;
    let mut keys = BTreeSet::new();
    // its key can't be told
    let mut untold = false;
    for row in &held.family_entries {
        match &row.body {
            Value::Object(body) => {
                if let Value::Str(key) = at(body, "key") {
                    keys.insert(key.clone());
                }
            }
            _ => untold = true,
        }
    }
    for part in given {
        let stamps = Stamps::of(part.given);
        let Value::Str(key) = at(&part.body, "key") else {
            return Err(ActionError::Unreadable);
        };
        if untold || keys.contains(key) {
            back.counts.add("here", 1);
            continue;
        }
        keys.insert(key.clone());
        let new = rows::New {
            id: None,
            body: &Kept(Value::Object(part.body.clone())),
            created_by: None,
            created_name: &stamps.by,
            created: stamps.made(back.c.seconds()),
            changed_by: None,
            changed_name: stamps.changed_by.as_deref(),
            changed: stamps.changed,
        };
        rows::insert(w, p, &new)?;
        back.counts.add("familyEntries", 1);
    }
    Ok(())
}
