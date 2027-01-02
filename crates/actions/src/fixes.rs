//! Corrections of the records, and what follows a changed title
//!
//! A correction is a row of its own, found again by the key of its record, and the records stay as they came in. One
//! that is made or undone changes what the records are put together as. A medication's rename, which what is set on the
//! medication follows, and the undo of that are [`crate::meds::list`]'s, which what is here passes them to.

mod back;
mod change;
mod day;
mod held;
mod listed;
mod merge;
mod put;
pub(crate) mod results;
mod undo;
mod unread;

use pycompat::json::{Int, Object, Value, truthy};
use records::Edition;
use records::meds::list::{self as meds, Med, MedEntry};
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::{edits, edits_of_action, events};
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};

pub use self::back::{Brought, load_back};
pub use self::change::{Alike, Made, date, hide, kind, not_stay, rename};
pub use self::day::check_day;
use self::listed::at;
pub(crate) use self::listed::similar;
pub use self::listed::{Listed, listing, similar_entries};
pub use self::merge::merge;
pub(crate) use self::put::correct;
pub use self::results::{ResultDay, move_result};
pub use self::undo::undo;
pub(crate) use self::unread::made_with;
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done, Kind, Said, later};
use crate::gate::{self, Need};
use crate::meds::list::{NO_EVENT, readable, wrong};

/// The similar records changed at once
const SIMILAR_MOST: usize = 2000;
/// The characters of a title
const TITLE_MOST: usize = 300;

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn gone(words: &'static str) -> ActionError {
    Said::new(Kind::Gone, words).into()
}

/// One act of an editor's of the profile, and what is kept of its records forgotten. Where `warm`, the records are put
/// together before the write lock is taken, so that an act under it finds them kept
fn act<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    warm: bool,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    if warm {
        // it decides nothing: the act puts together what it needs, and asks again who may
        drop(d.records(c, p)); // weakened: a warm-up only, as above
    }
    let done = gate::act(d, c, Need::Role(p, Role::Editor), f)?;
    if done.changed {
        d.forget(p);
    }
    Ok(done)
}

/// What a phone's screens don't ask is no route there
fn server_only(d: &Desk) -> Result<(), ActionError> {
    match d.edition {
        Edition::Server => Ok(()),
        Edition::Phone => Err(gone("Not found.")),
    }
}

/// On a phone a change of a medication's record moves, stops and starts what is set on it, and so may that of any record
/// while a medication's is merged with another: that is the phone's own to do, and isn't done here
fn not_a_phone_s_med(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    of_a_med: bool,
) -> Result<(), ActionError> {
    if d.edition == Edition::Phone && (of_a_med || a_med_is_merged(w, p)?) {
        return later();
    }
    Ok(())
}

/// Whether a merge is of a medication's record, or can't be told to be of none
fn a_med_is_merged(w: &Write<'_>, p: ProfileId) -> Result<bool, ActionError> {
    for id in edits_of_action(w, p, "merge")? {
        let Some(row) = readable(edits::get(w, p, id))? else {
            continue;
        };
        let value = if_read(value_of(w, row.value.as_ref()))?;
        if value.is_none_or(|value| of_a_med(&row.action, &value) != Some(false)) {
            return Ok(true);
        }
    }
    Ok(false)
}

fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    detail: Object,
) -> Result<(), ActionError> {
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(detail))
}

/// Whether a correction is of a medication's record, by what it says its record was; None where it doesn't say
fn was_a_med(value: &Object) -> Option<bool> {
    let Some(Value::Object(was)) = value.get("was") else {
        return None;
    };
    match was.get("k")? {
        Value::Str(k) => Some(is_med(k)),
        _ => None,
    }
}

/// Whether either record of a merge, or the one record of any other correction, was a medication's, as
/// [`was_a_med`] has it
fn of_a_med(action: &str, value: &Object) -> Option<bool> {
    let first = was_a_med(value);
    if action != "merge" || first == Some(true) {
        return first;
    }
    let other = Object::from([("was", value.get("other").cloned().unwrap_or(Value::Null))]);
    match was_a_med(&other) {
        Some(false) => first,
        other => other,
    }
}

fn is_med(kind: &str) -> bool {
    matches!(kind, "med" | "rx")
}

fn of_labs(kind: &str) -> bool {
    matches!(kind, "lab" | "labitem")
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

    pub(crate) fn kind(&self) -> &str {
        &self.event.kind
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
    Ok((read_event(r, &row.body)?, row.detail))
}

fn read_event(r: &Read<'_>, body: &Sealed<Kept>) -> Result<Event, ActionError> {
    // without the names the app keeps in a record as it puts them together
    let ours = |key: &str| key.starts_with('_') || matches!(key, "keyDoc" | "folded");
    let Ok(Kept(Value::Object(body))) = r.open(body) else {
        return Err(ActionError::Unreadable);
    };
    let body = body.into_iter().filter(|(key, _)| !ours(key.as_str()));
    let body = body.map(|(key, value)| (key.as_str().to_owned(), value));
    Ok(Event::read(body.collect(), &mut Unread::default()))
}

/// A record as it came in, where its details aren't asked for
fn came_alone(r: &Read<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let (event, _) = stored(r, p, id)?;
    Ok(Came {
        event,
        detail: None,
    })
}

/// Whether an event is a medication's record. One that isn't there is refused where it would be corrected
fn is_a_med(r: &Read<'_>, p: ProfileId, event: i64) -> Result<bool, ActionError> {
    match came_alone(r, p, event) {
        Ok(came) => Ok(came.is_med()),
        Err(ActionError::Said(_)) => Ok(false),
        Err(error) => Err(error),
    }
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

/// What was read, None for what can't be
fn if_read<T>(read: Result<T, ActionError>) -> Result<Option<T>, ActionError> {
    match read {
        Err(ActionError::Unreadable) => Ok(None),
        read => read.map(Some),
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
