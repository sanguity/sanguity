//! What a person's change makes of a document's catalogue entry, and what undoes it, as `server/doccat.py` has them:
//! over the entry's body alone, with nothing read or written

use std::collections::HashSet;

use pycompat::json::{Int, Value};

use super::catalogue::{NO_TAG, clean, int_list, refused};
use super::held::{equal, whole};
use super::rules::{digits, held};
use crate::error::LogicError;
use crate::snapshot::records::Map;

fn says(map: &Map, key: &str, text: &str) -> bool {
    matches!(map.get(key), Some(Value::Str(said)) if said == text)
}

fn object<'a>(map: &'a Map, key: &str) -> Option<&'a Map> {
    match map.get(key) {
        Some(Value::Object(inner)) => Some(inner),
        _ => None,
    }
}

/// The tags an entry holds
pub fn tags_of(body: &Map) -> Vec<i64> {
    match body.get("tags") {
        Some(Value::Array(tags)) => tags.iter().filter_map(whole).collect(),
        _ => Vec::new(),
    }
}

/// `has` with `add` put last where missing, and without `drop`
fn moved(has: &[i64], add: &[i64], drop: &[i64]) -> Value {
    let new = add.iter().filter(|t| !has.contains(t));
    let all = has.iter().chain(new).filter(|t| !drop.contains(t));
    int_list(&all.copied().collect::<Vec<_>>())
}

/// Tags sent to be put on, each one of the profile's
pub fn known_tags(sent: Option<&Value>, known: &HashSet<i64>) -> Result<Vec<i64>, LogicError> {
    let sent = match sent {
        Some(Value::Array(sent)) => sent.as_slice(),
        None | Some(Value::Null) => &[],
        Some(_) => return Err(refused(NO_TAG)),
    };
    sent.iter()
        .map(|tag| match tag {
            Value::Int(Int::Small(tag)) if known.contains(tag) => Ok(*tag),
            _ => Err(refused(NO_TAG)),
        })
        .collect()
}

/// `add_tags` and `remove_tags` taken out of what was said and made to the tags the entry has now. What was put on
fn tag_moves(said: &mut Map, was: &Map, known: &HashSet<i64>) -> Result<Vec<i64>, LogicError> {
    let add = known_tags(said.remove("add_tags").as_ref(), known)?;
    // one deleted since there is nothing of to take off
    let drop: Vec<i64> = match said.remove("remove_tags") {
        Some(Value::Array(drop)) => drop
            .iter()
            .filter_map(|tag| match tag {
                Value::Int(Int::Small(tag)) => Some(*tag).filter(|tag| known.contains(tag)),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    if !add.is_empty() || !drop.is_empty() {
        let mut has = tags_of(was);
        has.retain(|tag| known.contains(tag));
        said.insert("tags", moved(&has, &add, &drop));
    }
    Ok(add)
}

/// The entry as a change that files it finds it: the Kind Other that one waits in the Inbox with is nobody's choice
fn unchosen(was: &Map, said: &Map) -> Map {
    let mut was = was.clone();
    let by_rule = object(&was, "ruled").is_some_and(|ruled| ruled.contains_key("kind"));
    if was.get("filed") == Some(&Value::Bool(false))
        && says(&was, "kind", "other")
        && !said.contains_key("kind")
        && said.get("filed") == Some(&Value::Bool(true))
        && !by_rule
    {
        was.remove("kind");
    }
    was
}

/// The entry with the Kind, the From and the tags a person chose no longer a rule's, though they are the same
fn personal(mut body: Map, fields: &[&str], added: &[i64]) -> Map {
    let Some(mut ruled) = object(&body, "ruled").cloned() else {
        return body;
    };
    for field in fields {
        ruled.remove(field);
    }
    if let Some(tags) = object(&ruled, "tags") {
        let kept: Map = tags
            .iter()
            .filter(|(tag, _)| !digits(tag).is_some_and(|tag| added.contains(&tag)))
            .map(|(tag, rule)| (tag.as_str().to_owned(), rule.clone()))
            .collect();
        if kept.is_empty() {
            ruled.remove("tags");
        } else {
            ruled.insert("tags", Value::Object(kept));
        }
    }
    body.remove("ruled");
    if !ruled.is_empty() {
        body.insert("ruled", Value::Object(ruled));
    }
    body
}

/// An entry with a change of it made: the catalogue's fields, and `add_tags` and `remove_tags`, made to the tags it has
/// now. `known`: the profile's tags
pub fn changed(was: &Map, mut said: Map, known: &HashSet<i64>) -> Result<Map, LogicError> {
    let add = tag_moves(&mut said, was, known)?;
    let from = unchosen(was, &said);
    let body = clean(&Value::Object(said.clone()), known, Some(&from))?;
    let none = Map::new();
    let ruled = object(was, "ruled").unwrap_or(&none);
    let same: Vec<&str> = ["kind", "from"]
        .into_iter()
        .filter(|field| {
            let rules = ruled.get(field).and_then(held);
            let now = body.get(field).unwrap_or(&Value::Null);
            said.contains_key(field) && rules.is_some_and(|(_, value)| equal(now, value))
        })
        .collect();
    let had = tags_of(was);
    let mut added = tags_of(&body);
    added.retain(|tag| add.contains(tag) || !had.contains(tag));
    Ok(personal(body, &same, &added))
}

/// A change made to many entries at once
pub struct Many {
    /// Its `kind` and `from`, where it says them
    pub said: Map,
    pub add: Vec<i64>,
    pub drop: Vec<i64>,
}

impl Many {
    /// One entry with the change made, and filed. A key document keeps its Kind
    pub fn changed(&self, was: &Map, known: &HashSet<i64>) -> Result<Map, LogicError> {
        let mut was = was.clone();
        let mut has = tags_of(&was);
        has.retain(|tag| known.contains(tag));
        if was.contains_key("tags") {
            was.insert("tags", int_list(&has));
        }
        let mut step = self.said.clone();
        step.insert("filed", Value::Bool(true));
        if says(&was, "kind", "key") {
            step.remove("kind");
        }
        if !self.add.is_empty() || !self.drop.is_empty() {
            step.insert("tags", moved(&has, &self.add, &self.drop));
        }
        let fields: Vec<&str> = ["kind", "from"]
            .into_iter()
            .filter(|field| step.contains_key(field))
            .collect();
        let from = unchosen(&was, &step);
        let body = clean(&Value::Object(step), known, Some(&from))?;
        Ok(personal(body, &fields, &self.add))
    }
}

/// An entry without a tag; none where it hasn't it
pub fn untagged(body: &Map, tag: i64) -> Option<Map> {
    let mut left = tags_of(body);
    let held = left.len();
    left.retain(|&one| one != tag);
    if left.len() == held {
        return None;
    }
    let mut body = body.clone();
    if left.is_empty() {
        body.remove("tags");
    } else {
        body.insert("tags", int_list(&left));
    }
    Some(body)
}

/// An entry with a tag put last; none where it has it, or as many as one holds
pub fn tagged(body: &Map, tag: i64) -> Option<Map> {
    let mut tags = tags_of(body);
    if tags.contains(&tag) || tags.len() >= super::catalogue::TAGS_MOST {
        return None;
    }
    tags.push(tag);
    let mut body = body.clone();
    body.insert("tags", int_list(&tags));
    Some(body)
}

// ---------------------------------------------------------------- what undoes a change

/// What one row's change is undone by: its number, and of each field that changed what it held and holds, null for
/// nothing. A row that goes back to the Inbox names its Kind, its From and what a rule set of them too: there a rule may
/// replace them, so one set since keeps it filed. None where nothing changed
pub fn undo_of(id: i64, was: &Map, now: &Map) -> Option<Value> {
    let none = &Value::Null;
    let of = |map: &Map, key: &str| map.get(key).unwrap_or(none).clone();
    let mut keys: Vec<&str> = was.keys().chain(now.keys()).map(|k| k.as_str()).collect();
    keys.retain(|key| !equal(was.get(key).unwrap_or(none), now.get(key).unwrap_or(none)));
    if keys.is_empty() {
        return None;
    }
    if was.get("filed") == Some(&Value::Bool(false)) {
        keys.extend(["kind", "from", "ruled"]);
    }
    keys.sort_unstable();
    keys.dedup();
    let fields: Map = keys
        .into_iter()
        .map(|key| {
            (
                key.to_owned(),
                Value::Array(vec![of(was, key), of(now, key)]),
            )
        })
        .collect();
    Some(Value::Array(vec![
        Value::Int(Int::Small(id)),
        Value::Object(fields),
    ]))
}

/// A field's value as an undo compares it: of the tags, those there still are
fn real(key: &str, value: Option<&Value>, known: &HashSet<i64>) -> Option<Value> {
    match value {
        None | Some(Value::Null) => None,
        Some(Value::Array(tags)) if key == "tags" => {
            let left = tags
                .iter()
                .filter(|tag| whole(tag).is_some_and(|tag| known.contains(&tag)));
            let left: Vec<Value> = left.cloned().collect();
            (!left.is_empty()).then_some(Value::Array(left))
        }
        Some(value) => Some(value.clone()),
    }
}

/// An entry with the fields of [`undo_of`] as they were; none where one of them was changed since
pub fn undone(body: &Map, fields: &Map, known: &HashSet<i64>) -> Option<Map> {
    let mut out = body.clone();
    for (key, pair) in fields.iter() {
        let key = key.as_str();
        let (was, now) = match pair {
            Value::Array(pair) => (pair.first(), pair.get(1)),
            _ => (None, None),
        };
        let same = match (real(key, body.get(key), known), real(key, now, known)) {
            (Some(held), Some(left)) => equal(&held, &left),
            (held, left) => held.is_none() && left.is_none(),
        };
        if !same {
            return None;
        }
        match real(key, was, known) {
            Some(was) => {
                out.insert(key.to_owned(), was);
            }
            None => {
                out.remove(key);
            }
        }
    }
    Some(out)
}
