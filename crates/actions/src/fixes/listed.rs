//! The corrections as the page lists them, and the entries that look like one

use std::collections::BTreeSet;

use pycompat::json::{Object, Value, py_str, truthy};
use pycompat::text::{casefold, strip};
use records::fixes::apply::apply;
use records::snapshot::records::{Event, Records};
use store::rows::ProfileId;
use store::rows::people::Role;

use super::{array, int, server_only, text};
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Kind, Said};
use crate::meds::list::{NO_EVENT, wrong};

/// The profile's corrections, for the page
pub struct Listed {
    /// Each with whether it found its record and what it changed, oldest first
    pub edits: Vec<Value>,
    /// How many of them can't be read: each is among them, and stays as it is saved
    pub unread: u64,
}

/// The profile's corrections, oldest first, each with whether it found its record in the records as they are now
pub fn listing(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Listed, ActionError> {
    let rows = d.see(c, p, Role::Editor, |r| {
        server_only(d)?;
        d.rows_of(r, p, &["edits", "users"])
    })?;
    let unread = rows.unread.of("edits", "value");
    if let Some(records) = d.records(c, p)? {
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
