//! Corrections of the records, and what follows a changed title

mod back;
mod change;
mod day;
mod held;
mod listed;
mod merge;
mod put;
pub(crate) mod results;
mod undo;

use std::collections::BTreeSet;

use pycompat::json::{Object, Value, truthy};
use pycompat::text::{casefold, strip};
use records::meds::list::{self as meds, Med, MedEntry};
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::rows::ProfileId;
use store::rows::records::{edits, edits_of_target, events};
use store::sealed::{Kept, Sealed};
use store::tx::Write;
use vault::lookup::{Label, lookup};

pub use self::back::{Brought, load_back};
pub use self::change::{Alike, Made, date, hide, kind, not_stay, rename};
pub use self::day::check_day;
pub use self::listed::{Listed, listing, similar_entries};
pub use self::merge::merge;
pub use self::results::{ResultDay, move_result};
pub use self::undo::undo;
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::ActionError;
use crate::meds::follow;
use crate::meds::list::{NO_EVENT, object, readable, who, wrong};

/// The profile's medications as the records have them, those the person hid among them: what hangs on one follows it too
pub(crate) fn with_hidden(
    d: &Desk,
    c: &Call<'_>,
    now: Option<&Opened>,
) -> Result<Vec<Med>, ActionError> {
    let Some(now) = now else {
        return Ok(Vec::new());
    };
    let mut entries = meds::entries(&now.rows.med_entries, &|_| String::new())?;
    let mut any = false;
    for MedEntry(entry) in &mut entries {
        any |= entry.remove("hidden").is_some();
    }
    if !any {
        return Ok(now.records.medications().to_vec());
    }
    let listed = meds::list(now.records.records(), &entries, &d.ctx(c))?;
    Ok(listed.medications)
}

/// A record as it came in, and its details
pub(crate) struct Came {
    pub(crate) event: Event,
    pub(crate) detail: Option<Value>,
}

// read here until a merge is written with it
const _: fn(Came) -> Option<Value> = |came| came.detail;

impl Came {
    pub(crate) fn at(&self, key: &str) -> Value {
        let value = self.event.get(key);
        value.map_or(Value::Null, |value| value.into_owned())
    }

    /// What a correction keeps of it, for the page
    pub(crate) fn was(&self) -> Value {
        let keys = ["k", "t", "title"].into_iter();
        Value::Object(keys.map(|key| (key, self.at(key))).collect())
    }

    pub(crate) fn is_med(&self) -> bool {
        matches!(&*self.event.kind, "med" | "rx")
    }
}

pub(crate) fn came(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let row = readable(events::get(w, p, id))?.ok_or_else(|| wrong(NO_EVENT))?;
    // without the names the app keeps in a record as it puts them together
    let ours = |key: &str| key.starts_with('_') || matches!(key, "keyDoc" | "folded");
    let body = object(w, &row.body)?.into_iter();
    let body = body.filter(|(key, _)| !ours(key.as_str()));
    let body = body.map(|(key, value)| (key.as_str().to_owned(), value));
    let detail = match &row.detail {
        Some(detail) => w.open(detail).map(|detail| Some(detail.0)),
        None => Ok(None),
    };
    Ok(Came {
        event: Event::read(body.collect(), &mut Unread::default()),
        detail: detail.map_err(|_| ActionError::Unreadable)?,
    })
}

/// The records that look like record `id`, as the page shows it: of the same source, kind and title
pub(crate) fn similar(now: Option<&Opened>, id: i64) -> Result<BTreeSet<i64>, ActionError> {
    let records = now.map(|now| now.records.records());
    let shown = |event: &&Event| !event.rest.get("synthetic").is_some_and(truthy);
    let found = records.and_then(|records| {
        let mut all = records.events.iter().filter(shown);
        Some((records, all.find(|event| event.id == id)?))
    });
    let (records, like) = found.ok_or_else(|| wrong(NO_EVENT))?;
    let source = |event: &Event| {
        let Some(Value::Object(imports)) = records.rest.get("imports") else {
            return None;
        };
        let Value::Object(import) = imports.get(&event.import?.to_string())? else {
            return None;
        };
        Some((import.get("origin")?.clone(), import.get("format")?.clone()))
    };
    let title = |event: &Event| casefold(strip(event.title.as_deref().unwrap_or_default()));
    let (of, named) = (source(like), title(like));
    let all = records.events.iter().filter(shown);
    let all = all.filter(|event| event.id != id && event.kind == like.kind);
    let all = all.filter(|event| title(event) == named && source(event) == of);
    Ok(all.map(|event| event.id).collect())
}

/// What a correction holds, {} for nothing
pub(crate) fn value_of(w: &Write<'_>, value: Option<&Sealed<Kept>>) -> Result<Object, ActionError> {
    let Some(value) = value else {
        return Ok(Object::new());
    };
    match w.open(value) {
        Ok(Kept(Value::Object(value))) => Ok(value),
        Ok(Kept(value)) if !truthy(&value) => Ok(Object::new()),
        _ => Err(ActionError::Unreadable),
    }
}

/// What a correction's rename moved, as it is stored; None for nothing
pub(crate) fn moved_of(value: &Object) -> Result<Option<&Object>, ActionError> {
    match value.get("moved") {
        Some(Value::Object(moved)) if !moved.is_empty() => Ok(Some(moved)),
        Some(held) if truthy(held) => Err(ActionError::Unreadable),
        _ => Ok(None),
    }
}

/// Writes a correction in place of any other of the same kind of the same record. What a rename before it moved goes
/// back when this one is undone
pub(crate) fn correct(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: &str,
    (key, other): (&str, Option<&str>),
    mut value: Object,
) -> Result<i64, ActionError> {
    let pepper = d.ctx(c).pepper;
    let hash = |key: &str| lookup(pepper, Label::EditTarget, key.as_bytes());
    let (target, other_target) = (hash(key), other.map(hash));
    let mut gone = Vec::new();
    // by the index of its target: a rename of many records asks this once for each
    for id in edits_of_target(w, p, &target)? {
        let Some(row) = readable(edits::get(w, p, id))? else {
            continue;
        };
        if row.action != action || (other.is_some() && row.other != other_target) {
            continue;
        }
        if let Some(moved) = moved_of(&value_of(w, row.value.as_ref())?)? {
            let had = moved_of(&value)?.cloned().unwrap_or_default();
            let both = follow::merged(&had, moved, w.of_a_phone())?;
            value.insert("moved", Value::Object(both));
        }
        gone.push(row.id);
    }
    for id in gone {
        edits::delete(w, p, id)?;
    }
    let other_key = other.map(str::to_owned);
    let new = edits::New {
        id: None,
        target: &target,
        target_key: &key.to_owned(),
        action,
        other: other_target.as_deref(),
        other_key: other_key.as_ref(),
        value: Some(&Kept(Value::Object(value))),
        created_by: who(c).0,
        at: c.seconds(),
    };
    let id = edits::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(id)
}

#[cfg(test)]
#[path = "../tests/unit/fixes.rs"]
mod tests;
