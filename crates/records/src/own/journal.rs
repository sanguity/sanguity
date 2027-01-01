//! Notes, symptoms, side effects and moods, as `server/journal.py` lists them; and what the other lists share

use std::collections::{BTreeMap, HashSet};

use pycompat::json::{self, Int, Style, Value};
use sha2::{Digest, Sha256};

use crate::calc::units::{text_of, truthy};
use crate::error::{Limit, LogicError};
use crate::snapshot::records::Map;
use crate::snapshot::rows::{JournalPhotoRow, Rows};

/// The most bytes of text that making one list copies again and again: a photo's kind and its spot's name for each
/// entry that names the photo, and the key that says which relative an entry is of
pub const COPIED_MOST: usize = 16 << 20;

/// The bytes that may still be copied
pub(super) struct Copies(usize);

impl Copies {
    pub(super) fn new() -> Copies {
        Copies(COPIED_MOST)
    }

    /// Counts a text before it is copied
    pub(super) fn take(&mut self, bytes: usize) -> Result<(), LogicError> {
        let left = self.0.checked_sub(bytes);
        self.0 = left.ok_or(LogicError::TooMuch(Limit::Copies))?;
        Ok(())
    }
}

/// A stored body as an object. One that is no object keeps what it holds as the text at `key`.
pub(super) fn body_of(body: &Value, key: &'static str) -> Map {
    let mut map = Map::new();
    match body {
        Value::Object(body) => return body.clone(),
        Value::Null => {}
        Value::Str(text) => {
            map.insert(key, Value::Str(text.clone()));
        }
        other => {
            let style = Style {
                ascii: false,
                sort_keys: false,
                compact: false,
            };
            map.insert(key, Value::Str(json::write(other, style)));
        }
    }
    map
}

/// `map.get(key)`, null where there is none
pub(super) fn held(map: &Map, key: &str) -> Value {
    map.get(key).cloned().unwrap_or(Value::Null)
}

/// `map.get(key) or ""`
fn or_empty(map: &Map, key: &str) -> Value {
    let held = map.get(key).filter(|v| truthy(Some(v)));
    held.cloned().unwrap_or_else(|| Value::Str(String::new()))
}

pub(super) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// Who added a row and changed it, and when, as every list ends an item
pub(super) fn stamp(
    map: &mut Map,
    by: &str,
    at: i64,
    changed: Option<i64>,
    changed_by: Option<&str>,
) {
    map.insert("by", Value::Str(by.to_owned()));
    map.insert("at", int(at));
    map.insert("changed", changed.map_or(Value::Null, int));
    let changed_by = changed_by.map_or(Value::Null, |name| Value::Str(name.to_owned()));
    map.insert("changed_by", changed_by);
}

/// The number a photo is looked up by, as Python's dictionary takes it: None for one that is no number, and an error
/// for one that can't be looked up at all
fn photo_id(value: &Value) -> Result<Option<i64>, ()> {
    Ok(match value {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(b) => Some(i64::from(*b)),
        // a whole number below 2^53 is itself as an integer
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 && x.abs() < 9e15 => {
            format!("{x:.0}").parse().ok()
        }
        Value::Array(_) | Value::Object(_) => return Err(()),
        _ => None,
    })
}

/// The photos the entries name, as they are listed
struct Photos<'a> {
    by_id: BTreeMap<i64, &'a JournalPhotoRow>,
    by_entry: BTreeMap<i64, Vec<i64>>,
    spots: BTreeMap<i64, &'a str>,
    copies: Copies,
}

impl<'a> Photos<'a> {
    fn new(rows: &'a Rows) -> Photos<'a> {
        let mut by_id = BTreeMap::new();
        let mut by_entry: BTreeMap<i64, Vec<i64>> = BTreeMap::new();
        for photo in &rows.journal_photos {
            if let Some(entry) = photo.entry_id {
                by_id.insert(photo.id, photo);
                by_entry.entry(entry).or_default().push(photo.id);
            }
        }
        let spots = rows.journal_spots.iter().map(|s| (s.id, &*s.name));
        Photos {
            by_id,
            by_entry,
            spots: spots.collect(),
            copies: Copies::new(),
        }
    }

    /// `named` with what is known of photo `id`; None where no entry has such a photo
    fn listed(&mut self, id: i64, mut named: Map) -> Result<Option<Value>, LogicError> {
        let Some(photo) = self.by_id.get(&id) else {
            return Ok(None);
        };
        let spot = photo
            .spot_id
            .and_then(|spot| Some((spot, *self.spots.get(&spot)?)));
        let bytes = photo.r#type.len() + spot.map_or(0, |(_, name)| name.len());
        self.copies.take(bytes)?;
        named.insert("type", Value::Str(photo.r#type.to_string()));
        named.insert("bytes", int(photo.bytes));
        if let Some((spot, name)) = spot {
            let mut at = Map::new();
            at.insert("id", int(spot));
            at.insert("name", Value::Str(name.to_owned()));
            named.insert("spot", Value::Object(at));
        }
        Ok(Some(Value::Object(named)))
    }

    /// The photos of entry `entry`, whose body says `named`. Where what it says can't all be read, the entry's photos
    /// that it doesn't name are listed too.
    fn of(&mut self, entry: i64, named: &Value) -> Result<Vec<Value>, LogicError> {
        let mut out = Vec::new();
        let mut listed = HashSet::new();
        let mut unread = false;
        let items = match named {
            Value::Array(items) => items.as_slice(),
            _ => {
                unread = true;
                &[]
            }
        };
        for item in items {
            let Value::Object(item) = item else {
                unread = true;
                continue;
            };
            let Ok(id) = photo_id(item.get("id").unwrap_or(&Value::Null)) else {
                unread = true;
                continue;
            };
            let Some(id) = id else { continue };
            if let Some(photo) = self.listed(id, item.clone())? {
                listed.insert(id);
                out.push(photo);
            }
        }
        if unread {
            for id in self.by_entry.get(&entry).cloned().unwrap_or_default() {
                if listed.contains(&id) {
                    continue;
                }
                let mut named = Map::new();
                named.insert("id", int(id));
                out.extend(self.listed(id, named)?);
            }
        }
        Ok(out)
    }
}

/// The profile's entries, oldest first
pub fn listing(rows: &Rows) -> Result<Vec<Value>, LogicError> {
    let mut photos = Photos::new(rows);
    let mut out = Vec::with_capacity(rows.journal.len());
    for r in &rows.journal {
        let e = body_of(&r.body, "note");
        let mut row = Map::new();
        row.insert("id", int(r.id));
        row.insert("kind", held(&e, "kind"));
        row.insert("t", held(&e, "t"));
        row.insert("title", or_empty(&e, "title"));
        row.insert("severity", held(&e, "severity"));
        row.insert("note", or_empty(&e, "note"));
        row.insert("med", held(&e, "med"));
        let changed_by = r.changed_name.as_deref();
        stamp(&mut row, &r.created_name, r.created, r.changed, changed_by);
        if matches!(e.get("kind"), Some(Value::Str(kind)) if kind == "mood") {
            row.insert("mood", held(&e, "mood"));
            row.insert("energy", held(&e, "energy"));
        }
        for key in ["where", "group"] {
            if let Some(value) = e.get(key).filter(|v| truthy(Some(v))) {
                row.insert(key, value.clone());
            }
        }
        if let Some(named) = e.get("photos").filter(|v| truthy(Some(v))) {
            row.insert("photos", Value::Array(photos.of(r.id, named)?));
        }
        let rev = version(&row);
        row.insert("rev", Value::Str(rev));
        let day = text_of(row.get("t"));
        out.push(((day, r.id), Value::Object(row)));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out.into_iter().map(|(_, row)| row).collect())
}

/// An entry's version: the entry as listed, without its `rev`
pub fn version(row: &Map) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    let text = json::write(&Value::Object(row.clone()), style);
    let hash = Sha256::digest(text.as_bytes());
    hash.iter().take(10).map(|b| format!("{b:02x}")).collect()
}
