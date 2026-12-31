//! What a parse returns, held to what the app can load

use std::collections::HashSet;

use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::text::strip;

use super::{Data, Read};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Broken {
    /// A name or unit past 4,096 characters, or a text past 1 MiB
    TooLong,
    /// Two events, or two lab series, with one key
    KeyTwice,
    /// A key of nothing but spaces
    EmptyKey,
    /// A number that isn't finite
    NotFinite,
}

/// Characters of a name or a unit, and of any text
const MAX_NAME: usize = 4096;
const MAX_TEXT: usize = 1024 * 1024;

fn longer(s: &str, most: usize) -> bool {
    s.len() > most && s.chars().nth(most).is_some()
}

/// The items of the list at `key`
fn list<'a>(data: &'a Value, key: &str) -> &'a [Value] {
    match data {
        Value::Object(map) => match map.get(key) {
            Some(Value::Array(items)) => items,
            _ => &[],
        },
        _ => &[],
    }
}

fn text<'a>(item: &'a Value, key: &str) -> Option<&'a str> {
    match item {
        Value::Object(map) => match map.get(key) {
            Some(Value::Str(s)) => Some(s),
            _ => None,
        },
        _ => None,
    }
}

/// Every problem found: names and units, then keys, then every text and number at any depth. Of 0.4.2's
/// `importers.check` it leaves out the shape (the parts and their types, what an event and a lab series need, each
/// field's kind), an event id used twice, details and document links that point at nothing, a key that is no text, and
/// the limit on imports sharing a key: the importers here build those parts themselves. A key twice is a problem even in two
/// imports of one export, where 0.4.2 allows it.
pub fn check(read: &Read) -> Vec<Broken> {
    let Data::Value(data) = &read.data else {
        return Vec::new();
    };
    let mut found = Vec::new();
    for (part, fields) in [("events", &["title"][..]), ("labs", &["name", "unit"])] {
        for item in list(data, part) {
            let long = |f: &&str| text(item, f).is_some_and(|s| longer(s, MAX_NAME));
            if fields.iter().any(long) {
                found.push(Broken::TooLong);
            }
        }
    }
    for part in ["events", "labs", "problems", "upcoming"] {
        let mut seen = HashSet::new();
        for key in list(data, part).iter().filter_map(|item| text(item, "key")) {
            if strip(key).is_empty() {
                found.push(Broken::EmptyKey);
            } else if !seen.insert(key) {
                found.push(Broken::KeyTwice);
            }
        }
    }
    // a stack, not recursion: a crafted file may nest deeply
    let mut open = vec![data];
    while let Some(value) = open.pop() {
        match value {
            Value::Str(s) if longer(s, MAX_TEXT) => found.push(Broken::TooLong),
            Value::Float(x) | Value::Decimal(x, _) if !x.is_finite() => {
                found.push(Broken::NotFinite);
            }
            // a whole number no float can hold
            Value::Int(Int::Big(digits)) if !parse_float(digits).is_some_and(f64::is_finite) => {
                found.push(Broken::NotFinite);
            }
            Value::Array(items) => open.extend(items.iter().rev()),
            Value::Object(map) => {
                for (key, item) in map.iter().rev() {
                    if longer(key, MAX_TEXT) {
                        found.push(Broken::TooLong);
                    }
                    open.push(item);
                }
            }
            _ => {}
        }
    }
    found
}
