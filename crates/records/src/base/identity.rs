//! The keys a record is found by, whatever changes it, and the profile-wide lists of the imports put together

use pycompat::json::Value;
use pycompat::text::strip;

use super::names::{IDENT, VER};
use crate::keys::source::{Field, build_day_key, build_key};
use crate::snapshot::records::{Event, Map};

fn field(value: &Value) -> Field<'_> {
    match value {
        Value::Null => Field::Null,
        Value::Str(text) => Field::Text(text),
        other => Field::Json(other),
    }
}

/// `edits.content_key` and `day_key` of an event's kind, time and title
fn content_keys(kind: &Value, t: &Value, title: &Value) -> [String; 2] {
    [
        build_key(&field(kind), &field(t), &field(title)),
        build_day_key(&field(kind), &field(t), &field(title)),
    ]
}

/// The value at `key`, null where there is none
fn at(event: &Event, key: &str) -> Value {
    event.get(key).map_or(Value::Null, |v| v.into_owned())
}

/// The event's own source key
fn source_key(event: &Event) -> Option<&str> {
    match event.rest.get("key") {
        Some(Value::Str(key)) if !strip(key).is_empty() => Some(key),
        _ => None,
    }
}

/// The keys an event answers to, as it was imported: its source key, or its content keys
pub fn keys_of(event: &Event) -> Vec<String> {
    if let Some(Value::Array(held)) = event.rest.get(IDENT)
        && !held.is_empty()
    {
        let keys = held.iter().filter_map(|key| match key {
            Value::Str(key) => Some(key.clone()),
            _ => None,
        });
        return keys.collect();
    }
    if let Some(key) = source_key(event) {
        return vec![key.to_owned()];
    }
    // its kind and title as imported, before they were tidied
    let was = |key: &str| match event.rest.get("orig") {
        Some(Value::Object(orig)) => orig.get(key).cloned(),
        _ => None,
    };
    let kind = was("k").unwrap_or_else(|| at(event, "k"));
    let title = was("title").unwrap_or_else(|| at(event, "title"));
    content_keys(&kind, &at(event, "t"), &title).into()
}

/// The key an edit made in the app stores for an event
pub fn key_of(event: &Event) -> String {
    keys_of(event).into_iter().next().unwrap_or_default()
}

/// The keys a mark of the profile's finds an event by: [`keys_of`]'s, and for one with no source key its content key as
/// shown
pub fn marked_keys(event: &Event) -> Vec<String> {
    let mut keys = keys_of(event);
    if source_key(event).is_none() {
        let [shown, _] = content_keys(&at(event, "k"), &at(event, "t"), &at(event, "title"));
        if !keys.contains(&shown) {
            keys.push(shown);
        }
    }
    keys
}

/// A list without its entries' [`VER`]
fn without_ver(value: Value) -> Value {
    let Value::Array(items) = value else {
        return value;
    };
    let entry = |item| match item {
        Value::Object(map) => Value::Object(
            map.into_iter()
                .filter(|(key, _)| key.as_str() != VER)
                .map(|(key, item)| (key.as_str().to_owned(), item))
                .collect(),
        ),
        other => other,
    };
    Value::Array(items.into_iter().map(entry).collect())
}

/// An import's profile-wide lists without which version of its record each entry is, one level down too
pub fn unversioned(meta: Map) -> Map {
    let mut out = Map::new();
    for (key, value) in meta.into_iter() {
        let value = match value {
            Value::Object(map) => {
                let mut inner = Map::new();
                for (key, value) in map.into_iter() {
                    inner.insert(key.as_str().to_owned(), without_ver(value));
                }
                Value::Object(inner)
            }
            other => without_ver(other),
        };
        out.insert(key.as_str().to_owned(), value);
    }
    out
}

/// One import's profile-wide lists put into what the earlier ones gave: lists joined, objects merged, else replaced.
/// As deep as the values are, which their reader bounds.
pub fn merge(into: &mut Map, meta: Map) {
    for (key, value) in meta.into_iter() {
        let value = match (into.get_mut(key.as_str()), value) {
            (Some(Value::Array(had)), Value::Array(more)) => {
                had.extend(more);
                continue;
            }
            (Some(Value::Object(had)), Value::Object(more)) => {
                merge(had, more);
                continue;
            }
            (_, value) => value,
        };
        into.insert(key.as_str().to_owned(), value);
    }
}
