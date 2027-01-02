//! The records, entries and corrections a medication is made of that can't be read whole, or were left out: what its
//! supply's count rests on isn't known then

use std::collections::HashMap;

use pycompat::json::Value;
use pycompat::text::join_words;

use super::held::{self, whole};
use super::list::truthy;
use super::supply::Lost;
use crate::base::kinds::RECORDS;
use crate::error::Table;
use crate::keys::medication::med_key;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::{EventRow, Rows, UNKNOWN};

const EVENTS: Table = Table("events");
const MEDICATIONS: [&str; 2] = ["med", "rx"];
/// What a correction may do to a record of a medication
const CORRECTS: [&str; 4] = ["hide", "rename", "date", "merge"];

/// A stored event that is a medication's, or may be, where not all of it can be read: as it is stored, before what is
/// of another kind is left out or kept as a text
pub(crate) fn record(
    rows: &Rows,
    row: &EventRow,
    body: &Value,
    detail: Option<&Value>,
) -> Option<Lost> {
    let lost = |med| {
        Some(Lost {
            table: EVENTS,
            id: Some(row.id),
            med,
        })
    };
    let Value::Object(body) = body else {
        return lost(None);
    };
    let known = match body.get("k") {
        None | Some(Value::Null) => return None,
        Some(Value::Str(kind)) if MEDICATIONS.contains(&kind.as_str()) => true,
        Some(Value::Str(kind)) if RECORDS.contains(&kind.as_str()) => return None,
        Some(_) => false,
    };
    let detail = match detail {
        None => true,
        Some(Value::Object(detail)) => whole(detail, held::DETAIL),
        // one that couldn't be read is given as nothing, and counted
        Some(Value::Null) => rows.unread.of("events", "detail") == 0,
        Some(_) => false,
    };
    // nor are a correction's records found without the import they came with
    let import = row.import_id != UNKNOWN;
    if known && import && detail && whole(body, held::EVENT) {
        return None;
    }
    lost(match body.get("title") {
        Some(Value::Str(title)) => key_of(title),
        _ => None,
    })
}

/// The key of the medication a title is of
fn key_of(title: &str) -> Option<String> {
    let title = join_words(title);
    (!title.is_empty()).then(|| med_key(&title))
}

/// Of these, once the corrections are made: those of a record still there and shown, each of the medication it is
/// listed under now
pub(crate) fn settle(lost: &mut Vec<Lost>, records: &Records) {
    if lost.is_empty() {
        return;
    }
    let events: HashMap<i64, &Event> = records.events.iter().map(|e| (e.id, e)).collect();
    lost.retain_mut(|one| {
        let (true, Some(id)) = (one.table == EVENTS, one.id) else {
            return true;
        };
        let shown = |e: &&&Event| !e.rest.get("hidden").is_some_and(truthy);
        let Some(event) = events.get(&id).filter(shown) else {
            return false;
        };
        if one.med.is_some() {
            one.med = event.title.as_deref().and_then(key_of);
        }
        true
    });
}

/// The rows beside the records that bear on a medication and can't be read: events left out, corrections, and the
/// person's own entries
pub(crate) fn beside(rows: &Rows) -> Vec<Lost> {
    let mut out = Vec::new();
    let unread = |table, column| rows.unread.of(table, column) > 0;
    if unread("events", "id") || unread("events", "profile_id") {
        out.push(Lost {
            table: EVENTS,
            id: None,
            med: None,
        });
    }
    let corrects = |value: Option<&Value>| match value {
        None => true,
        Some(Value::Null) => !unread("edits", "value"),
        Some(Value::Object(value)) => whole(value, held::CORRECTION),
        Some(_) => false,
    };
    let corrections = rows
        .edits
        .iter()
        .filter(|row| CORRECTS.contains(&&*row.action) && !corrects(row.value.as_ref()));
    out.extend(corrections.map(|row| Lost {
        table: Table("edits"),
        id: Some(row.id),
        med: None,
    }));
    out.extend(rows.med_entries.iter().filter_map(|row| match &row.body {
        Value::Object(body) if !whole(body, held::ENTRY) => Some(Lost {
            table: Table("med_entries"),
            id: Some(row.id),
            med: keyed(body),
        }),
        _ => None,
    }));
    out
}

/// The key an entry is of, where it says one
fn keyed(body: &Map) -> Option<String> {
    match body.get("key") {
        Some(Value::Str(key)) if !key.is_empty() => Some(key.clone()),
        _ => None,
    }
}
