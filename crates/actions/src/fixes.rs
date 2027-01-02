//! Corrections of the records, and what follows a changed title
//!
//! A correction is a row of its own, found again by the key of its record, and the records stay as they came in. One
//! that is made or undone changes what the records are put together as. A medication's rename, which what is set on the
//! medication follows, and the undo of that are [`crate::meds::list`]'s, which what is here passes them to.

mod change;
mod day;
mod held;
mod listed;
mod put;

use pycompat::json::{Int, Object, Value, truthy};
use records::Edition;
use records::meds::list::{self as meds, Med, MedEntry};
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::rows::ProfileId;
use store::rows::records::events;
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};

pub use self::change::{Alike, Made, date, hide, kind, not_stay, rename};
pub use self::day::check_day;
use self::listed::at;
pub(crate) use self::listed::similar;
pub use self::listed::{Listed, listing, similar_entries};
pub(crate) use self::put::correct;
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Kind, Said};
use crate::meds::list::{NO_EVENT, readable, wrong};

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn gone(words: &'static str) -> ActionError {
    Said::new(Kind::Gone, words).into()
}

/// What a phone's screens don't ask is no route there
fn server_only(d: &Desk) -> Result<(), ActionError> {
    match d.edition {
        Edition::Server => Ok(()),
        Edition::Phone => Err(gone("Not found.")),
    }
}

fn is_med(kind: &str) -> bool {
    matches!(kind, "med" | "rx")
}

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

/// What a correction keeps of a record as it came in
fn was_of(event: &Event) -> Object {
    ["k", "t", "title"]
        .into_iter()
        .map(|key| (key, at(event, key)))
        .collect()
}

/// A record as it came in, and its details
pub(crate) struct Came {
    pub(crate) event: Event,
    pub(crate) detail: Option<Value>,
}

impl Came {
    pub(crate) fn at(&self, key: &str) -> Value {
        at(&self.event, key)
    }

    /// What a correction keeps of it, for the page
    pub(crate) fn was(&self) -> Value {
        Value::Object(was_of(&self.event))
    }

    pub(crate) fn is_med(&self) -> bool {
        is_med(&self.event.kind)
    }
}

pub(crate) fn came(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let (event, detail) = stored(w, p, id)?;
    let detail = detail.map(|detail| w.open(&detail).map(|detail| detail.0));
    Ok(Came {
        event,
        detail: detail.transpose().map_err(|_| ActionError::Unreadable)?,
    })
}

/// A record as it came in, its details still sealed: what is done to a record isn't refused for details it doesn't read
fn stored(
    r: &Read<'_>,
    p: ProfileId,
    id: i64,
) -> Result<(Event, Option<Sealed<Kept>>), ActionError> {
    let row = readable(events::get(r, p, id))?.ok_or_else(|| wrong(NO_EVENT))?;
    // without the names the app keeps in a record as it puts them together
    let ours = |key: &str| key.starts_with('_') || matches!(key, "keyDoc" | "folded");
    let Ok(Kept(Value::Object(body))) = r.open(&row.body) else {
        return Err(ActionError::Unreadable);
    };
    let body = body.into_iter().filter(|(key, _)| !ours(key.as_str()));
    let body = body.map(|(key, value)| (key.as_str().to_owned(), value));
    let event = Event::read(body.collect(), &mut Unread::default());
    Ok((event, row.detail))
}

fn array(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// What a correction holds, {} for nothing
pub(crate) fn value_of(w: &Read<'_>, value: Option<&Sealed<Kept>>) -> Result<Object, ActionError> {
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

#[cfg(test)]
#[path = "../tests/unit/fixes.rs"]
mod tests;
