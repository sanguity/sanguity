//! Follow-ups from a visit, as `server/followups.py` lists them

use pycompat::json::Value;

use super::journal::{body_of, held, int, stamp};
use crate::calc::units::truthy;
use crate::snapshot::records::Map;
use crate::snapshot::rows::{Rows, UNKNOWN};

/// Whose calendar feeds an item's words show in: `calendar.words_for`. One who can't be read is no one's account.
pub fn words_for(
    body: &Map,
    created_by: Option<i64>,
    created_name: &str,
    changed_by: Option<i64>,
) -> Vec<Value> {
    if let Some(Value::Array(people)) = body.get("show_for") {
        let named = |p: &&Value| matches!(p, Value::Object(p) if !matches!(p.get("id"), None | Some(Value::Null)));
        return people.iter().filter(named).cloned().collect();
    }
    if !truthy(body.get("show")) {
        return Vec::new();
    }
    let person = |id: Value, name: Value| {
        let mut person = Map::new();
        person.insert("id", id);
        person.insert("name", name);
        vec![Value::Object(person)]
    };
    let by = held(body, "show_by");
    if by != Value::Null {
        return person(by, held(body, "show_name"));
    }
    match created_by.filter(|&by| by != UNKNOWN) {
        Some(by) if changed_by.is_none_or(|changed| changed == by) => {
            person(int(by), Value::Str(created_name.to_owned()))
        }
        _ => Vec::new(),
    }
}

/// An item as listed and kept from now on: its number, then its body with `show_for` in place of `show`
pub(super) fn shown(
    id: i64,
    mut body: Map,
    created_by: Option<i64>,
    created_name: &str,
    changed_by: Option<i64>,
) -> Map {
    let people = words_for(&body, created_by, created_name, changed_by);
    for key in ["id", "show", "show_by", "show_name"] {
        body.remove(key);
    }
    body.insert("show_for", Value::Array(people));
    let mut out = Map::with_capacity(body.len() + 1);
    out.insert("id", int(id));
    for (key, value) in body {
        out.insert(key, value);
    }
    out
}

/// The profile's follow-ups, oldest first. `rev` gives a row's version by its number.
pub fn listing(rows: &Rows, rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    let item = |r: &crate::snapshot::rows::FollowupRow| {
        let body = body_of(&r.body, "text");
        let mut out = shown(r.id, body, r.created_by, &r.created_name, r.changed_by);
        let changed_by = r.changed_name.as_deref();
        stamp(&mut out, &r.created_name, r.created, r.changed, changed_by);
        out.insert("rev", Value::Str(rev(r.id)));
        Value::Object(out)
    };
    rows.followups.iter().map(item).collect()
}
