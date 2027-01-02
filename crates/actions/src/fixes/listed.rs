//! The corrections as the page lists them, and the entries that look like one

use std::collections::BTreeSet;

use pycompat::json::{Object, Value, py_str, truthy};
use pycompat::text::{casefold, strip};
use records::fixes::apply::apply;
use records::snapshot::records::{Event, Records};
use records::snapshot::rows::{EditRow, Rows};
use records::{Limit, LogicError};
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::edits;
use store::tx::Read;

use super::{array, if_read, int, server_only, text, value_of};
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Kind, Said};
use crate::meds::list::{NO_EVENT, readable, wrong};

/// The profile's corrections, for the page
pub struct Listed {
    /// Each with whether it found its record and what it changed, oldest first
    pub edits: Vec<Value>,
    /// The numbers of those that can't be read, which are among them: what one changed isn't known then, whether or not
    /// it found its record
    pub unread: Vec<i64>,
}

/// The profile's corrections as their own columns say them, without a key that can't be read, and the numbers of those
/// that can't be read
fn saved(r: &Read<'_>, p: ProfileId) -> Result<(Vec<EditRow>, Vec<i64>), ActionError> {
    let (mut all, mut unread) = (Vec::new(), Vec::new());
    for row in edits::of_profile(r, p)? {
        let row = readable(row)?;
        let value = row.value.as_ref().map(|value| value_of(r, Some(value)));
        let value = value.map(if_read).transpose()?;
        let other_key = row.other_key.as_ref().map(|key| r.open(key));
        let key = r.open(&row.target_key);
        if key.is_err() || matches!(other_key, Some(Err(_))) || matches!(value, Some(None)) {
            unread.push(row.id);
        }
        all.push(EditRow {
            id: row.id,
            profile_id: row.profile_id,
            target: row.target.into(),
            target_key: key.unwrap_or_default().into(),
            action: row.action.into(),
            other: row.other.map(Into::into),
            other_key: other_key.map(|key| key.unwrap_or_default().into()),
            value: value.flatten().map(Value::Object),
            created_by: row.created_by,
            at: row.at,
        });
    }
    Ok((all, unread))
}

/// The profile's corrections, oldest first, each with whether it found its record in the records as they are now. Where
/// those can't be put together, for a key that can't be read or for more corrections than can be worked out, none has
pub fn listing(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Listed, ActionError> {
    let (rows, whole, unread) = d.see(c, p, Role::Editor, |r| {
        server_only(d)?;
        // the records are refused for a key that can't be read, and so are these rows
        let loaded = if_read(d.rows_of(r, p, &["edits", "users"]))?;
        let (edits, unread) = saved(r, p)?;
        Ok(match loaded {
            Some(rows) => (rows, true, unread),
            None => {
                let users = d.rows_of(r, p, &["users"])?;
                (Rows { edits, ..users }, false, unread)
            }
        })
    })?;
    let records = match whole.then(|| d.records(c, p)).transpose() {
        Err(ActionError::Logic(LogicError::TooMuch(Limit::Corrections))) => None,
        records => records?.flatten(),
    };
    if let Some(records) = records {
        let edits = array(records.records().rest.get("edits")).to_vec();
        return Ok(Listed { edits, unread });
    }
    // with no records none finds its own
    let mut none = Records::default();
    apply(&mut none, &rows, None, &d.ctx(c))?;
    let edits = array(none.rest.get("edits")).to_vec();
    Ok(Listed { edits, unread })
}

fn truth(value: Option<&Value>) -> Option<&Value> {
    value.filter(|value| truthy(value))
}

/// A value as a text, "" for one that says nothing
fn said(value: Option<&Value>) -> String {
    truth(value).map(py_str).unwrap_or_default()
}

/// A record as the page shows it, and those that look like it: of the same source, kind and title
pub(super) struct Look<'r> {
    pub event: &'r Event,
    /// Where its import came from: an origin and a format, which the next one from there has too
    pub source: String,
    /// What the page calls that
    pub label: String,
    pub items: Vec<&'r Event>,
}

fn import_of<'r>(records: &'r Records, event: &Event) -> Option<&'r Object> {
    let Some(Value::Object(imports)) = records.rest.get("imports") else {
        return None;
    };
    match imports.get(&said(event.get("imp").as_deref()))? {
        Value::Object(import) => Some(import),
        _ => None,
    }
}

pub(super) fn look(records: Option<&Records>, id: i64) -> Result<Look<'_>, ActionError> {
    let shown = |event: &&Event| truth(event.rest.get("synthetic")).is_none();
    let found = records.and_then(|records| {
        let found = records.events.iter().find(|event| event.id == id);
        Some((records, found.filter(shown)?))
    });
    let (records, like) = found.ok_or_else(|| wrong(NO_EVENT))?;
    let source = |event: &Event| {
        let import = import_of(records, event);
        let of = |key: &str| said(import.and_then(|import| import.get(key)));
        format!("{}|{}", of("origin"), of("format"))
    };
    let title = |event: &Event| casefold(strip(&said(event.get("title").as_deref())));
    let (of, named) = (source(like), title(like));
    let all = records.events.iter().filter(shown);
    let all = all.filter(|event| event.id != id && event.get("k") == like.get("k"));
    let items = all.filter(|event| title(event) == named && source(event) == of);
    let items = items.collect();
    let import = import_of(records, like);
    let label = |key: &str| truth(import.and_then(|import| import.get(key)));
    let label = label("name").or_else(|| label("label"));
    Ok(Look {
        event: like,
        source: of,
        label: label.map(py_str).unwrap_or_default(),
        items,
    })
}

/// The records that look like record `id`, as the page shows it
pub(crate) fn similar(now: Option<&Opened>, id: i64) -> Result<BTreeSet<i64>, ActionError> {
    let look = look(now.map(|now| &**now.records.records()), id)?;
    Ok(look.items.iter().map(|event| event.id).collect())
}

/// The value at `key`, null for none
pub(super) fn at(event: &Event, key: &str) -> Value {
    let value = event.get(key);
    value.map_or(Value::Null, |value| value.into_owned())
}

/// The entries that look like entry `event`, offered for a change made to them all at once, as their route answers
pub fn similar_entries(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
) -> Result<Object, ActionError> {
    d.see(c, p, Role::Editor, |_| server_only(d))?;
    let records = d.records(c, p)?;
    let records = records.as_ref().map(|records| &**records.records());
    let look = look(records, event).map_err(|error| match error {
        ActionError::Said(said) => Said::new(Kind::Gone, said.words).into(),
        other => other,
    })?;
    let item = |event: &&Event| {
        let (t, title) = (at(event, "t"), at(event, "title"));
        Value::Object([("id", int(event.id)), ("t", t), ("title", title)].into())
    };
    let shown = ["k", "title"].map(|key| (key, at(look.event, key)));
    Ok(Object::from([
        ("event", Value::Object(shown.into())),
        ("source", text(&look.source)),
        ("label", text(&look.label)),
        ("items", Value::Array(look.items.iter().map(item).collect())),
    ]))
}
