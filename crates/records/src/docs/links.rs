//! Links between documents and records, as `server/doccat.py` has them: those Sanguity makes are worked out, and a
//! person's are rows, each found by a keyed hash of the record's reference

use std::collections::{BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::{Int, Style, Value, write};
use pycompat::text::strip;
use vault::lookup::SourceKeys;

use super::catalogue::{File, KEY_MAX, refused};
use super::held::{Work, whole};
use super::list::{Link, Links};
use crate::base::identity::{key_of, marked_keys};
use crate::error::LogicError;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::{DocLinkRow, Rows};

/// The kinds of record Sanguity keeps itself that a document links to
pub const REC_TYPES: [&str; 7] = [
    "bill", "plan", "followup", "request", "med", "journal", "appeal",
];
pub const LINKS_MOST: usize = 200;
pub const PROFILE_LINKS_MOST: usize = 20_000;

pub const REC_WORDS: &str = "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own, a journal entry or an appeal.";

/// A reference's canonical JSON: keys sorted, no spaces, letters as they are. A stored link is found by its hash, so
/// another text would lose it.
pub fn canon(reference: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: true,
        compact: true,
    };
    write(reference, style)
}

/// The keyed hash a link's record is found by
pub fn rec_hash(keys: &SourceKeys, reference: &Value) -> String {
    keys.hash(&canon(reference))
}

/// The reference of the event with this key
pub fn event_reference(key: &str) -> Value {
    let mut map = Map::new();
    map.insert("type", Value::Str("event".to_owned()));
    map.insert("key", Value::Str(key.to_owned()));
    Value::Object(map)
}

/// The reference of a record Sanguity keeps itself
pub fn own_reference(kind: &str, id: &Value) -> Value {
    let mut map = Map::new();
    map.insert("type", Value::Str(kind.to_owned()));
    map.insert("id", id.clone());
    Value::Object(map)
}

/// A link row's body: the document's key and the record's reference
fn body_of(row: &DocLinkRow) -> (Option<&Value>, Option<&Value>) {
    match &row.body {
        Value::Object(body) => (body.get("doc"), body.get("rec")),
        _ => (None, None),
    }
}

/// The profile's link rows, oldest first
fn oldest_first(rows: &Rows) -> Vec<&DocLinkRow> {
    let mut out: Vec<&DocLinkRow> = rows.doc_links.iter().collect();
    out.sort_by_key(|r| (r.created, r.id));
    out
}

/// What the catalogue leaves besides the records
#[derive(Default)]
pub struct Filed {
    /// The key each stored document's row and links are kept under
    pub keys: IndexMap<Box<str>, String>,
    /// The hashes of the links Sanguity makes to each document, those a person hid included
    pub made: IndexMap<Box<str>, Vec<Box<str>>>,
    pub links: Links,
    /// The records whose "doc" is without the note, which was left off where it is repeated past what may be copied
    pub left_off: Vec<i64>,
}

/// What the links are made from
pub(super) struct Filing<'a> {
    /// The keys of the record each stored document's links are kept under
    pub marked: &'a IndexMap<Box<str>, Vec<String>>,
    /// The document each record holding a file has
    pub files: &'a IndexMap<i64, File>,
    pub rows: &'a Rows,
    /// The keys of the events hidden by hand
    pub hidden: &'a BTreeSet<String>,
    pub keys: &'a SourceKeys,
}

/// One document's links as they are being made
#[derive(Default)]
struct Making {
    held: Vec<Option<Link>>,
    /// Each link's place, by its hash
    places: HashMap<Box<str>, usize>,
}

impl Making {
    fn add(&mut self, link: Link) {
        if !self.places.contains_key(&link.hash) {
            self.places.insert(link.hash.clone(), self.held.len());
            self.held.push(Some(link));
        }
    }

    /// Takes away the link of this hash where Sanguity made it
    fn hide(&mut self, hash: &str) {
        let Some(&place) = self.places.get(hash) else {
            return;
        };
        if let Some(slot) = self.held.get_mut(place)
            && slot.as_ref().is_some_and(|link| link.import)
        {
            *slot = None;
            self.places.remove(hash);
        }
    }
}

/// A link Sanguity makes, from its reference
fn own_link(keys: &SourceKeys, reference: &Value, kind: &str, id: Value) -> Link {
    Link {
        hash: rec_hash(keys, reference).into(),
        kind: kind.into(),
        id: Some(id),
        import: true,
        gone: false,
        hidden: false,
    }
}

/// The text at `key` of the object at `outer` of a record's details
fn scanned<'a>(details: Option<&'a Value>, key: &str) -> Option<&'a str> {
    let Some(Value::Object(d)) = details else {
        return None;
    };
    let Some(Value::Object(scan)) = d.get("scan") else {
        return None;
    };
    match scan.get(key) {
        Some(Value::Str(text)) => Some(text),
        _ => None,
    }
}

/// Each document's links: those Sanguity makes, in the records' order, then the profile's rows of the document. A
/// result read from a document that has another id now is pointed at it in its details.
pub(super) fn made(
    records: &mut Records,
    of: &Filing<'_>,
    work: &mut Work,
) -> Result<Filed, LogicError> {
    let mut out = Filed::default();
    let mut making: IndexMap<&str, Making> = IndexMap::new();
    for file in of.files.values() {
        if let Some(doc) = file.stored() {
            making.entry(doc).or_default();
        }
    }
    if making.is_empty() {
        return Ok(out);
    }
    // the key of each record holding a file, and its document; None for a key naming two
    let mut by_key: Option<HashMap<String, Option<&File>>> = None;
    for event in &records.events {
        let Some(id) = event.get("id").and_then(|id| whole(&id)) else {
            continue;
        };
        let number = Value::Int(Int::Small(id));
        let link = |keys: &SourceKeys| {
            let reference = event_reference(&key_of(event));
            own_link(keys, &reference, "event", number.clone())
        };
        let doc = of.files.get(&id).and_then(File::stored);
        if let Some(entry) = doc.and_then(|doc| making.get_mut(doc)) {
            entry.add(link(of.keys));
        }
        let at = id.to_string();
        let details = records.details.get(&at);
        let mut scanned_doc = scanned(details, "doc").map(str::to_owned);
        if !scanned_doc
            .as_deref()
            .is_some_and(|d| making.contains_key(d))
            && let Some(key) = scanned(details, "key")
        {
            // the document's id changed: found by its first record's key
            let by_key = by_key.get_or_insert_with(|| {
                let mut by_key: HashMap<String, Option<&File>> = HashMap::new();
                for other in &records.events {
                    let file = other
                        .get("id")
                        .and_then(|id| whole(&id))
                        .and_then(|id| of.files.get(&id));
                    if let Some(file) = file {
                        let had = by_key.entry(key_of(other)).or_insert(Some(file));
                        if *had != Some(file) {
                            *had = None;
                        }
                    }
                }
                by_key
            });
            let read = by_key.get(key).copied().flatten().and_then(File::stored);
            // an id is as long as its address, and goes into every result read from the document
            work.copy(read.map_or(0, str::len))?;
            scanned_doc = read.map(str::to_owned);
            if let Some(found) = &scanned_doc
                && making.contains_key(found.as_str())
                && let Some(Value::Object(d)) = records.details.get_mut(&at)
                && let Some(Value::Object(scan)) = d.get_mut("scan")
            {
                work.copy(found.len())?;
                scan.insert("doc", Value::Str(found.clone()));
            }
        }
        if let Some(scanned_doc) = scanned_doc.filter(|s| Some(s.as_str()) != doc)
            && let Some(entry) = making.get_mut(scanned_doc.as_str())
        {
            entry.add(link(of.keys));
        }
    }
    if let Some(Value::Object(costs)) = records.rest.get("oop")
        && let Some(Value::Array(bills)) = costs.get("bills")
    {
        for bill in bills {
            let Value::Object(bill) = bill else { continue };
            let doc = bill
                .get("file")
                .and_then(whole)
                .and_then(|file| of.files.get(&file))
                .and_then(File::stored);
            if let Some(entry) = doc.and_then(|doc| making.get_mut(doc))
                && let Some(id @ (Value::Int(_) | Value::Bool(_))) = bill.get("id")
            {
                let reference = own_reference("bill", id);
                entry.add(own_link(of.keys, &reference, "bill", id.clone()));
            }
        }
    }
    for (&doc, entry) in &making {
        let hashes: Vec<Box<str>> = entry
            .held
            .iter()
            .flatten()
            .map(|l| l.hash.clone())
            .collect();
        if !hashes.is_empty() {
            out.made.insert(doc.into(), hashes);
        }
    }
    persons(&mut making, records, of);
    out.links = making
        .into_iter()
        .map(|(doc, entry)| (doc.into(), entry.held.into_iter().flatten().collect()))
        .collect();
    Ok(out)
}

/// The profile's rows put over the links Sanguity made: an 'unlinked' one hides one, a 'linked' one adds one
fn persons(making: &mut IndexMap<&str, Making>, records: &Records, of: &Filing<'_>) {
    if of.rows.doc_links.is_empty() {
        return;
    }
    // each document's hash, by any key its first record is found by
    let mut doc_of: HashMap<String, &str> = HashMap::new();
    for &doc in making.keys() {
        for key in of.marked.get(doc).map(Vec::as_slice).unwrap_or_default() {
            if let Some(hash) = of.keys.search(key) {
                doc_of.entry(hash).or_insert(doc);
            }
        }
    }
    // each key's event, worked out only when a person linked one
    let mut found: Option<HashMap<String, i64>> = None;
    for row in oldest_first(of.rows) {
        let Some(entry) = doc_of
            .get(&*row.doc_hash)
            .and_then(|doc| making.get_mut(doc))
        else {
            continue;
        };
        if &*row.state == "unlinked" {
            entry.hide(&row.rec_hash);
            continue;
        }
        let Some(Value::Object(reference)) = body_of(row).1 else {
            continue;
        };
        let Some(Value::Str(kind)) = reference.get("type") else {
            continue;
        };
        let mut link = Link {
            hash: row.rec_hash.clone(),
            kind: kind.as_str().into(),
            id: None,
            import: false,
            gone: false,
            hidden: false,
        };
        if kind == "event" {
            let Some(Value::Str(key)) = reference.get("key") else {
                continue;
            };
            let found = found.get_or_insert_with(|| {
                let mut found = HashMap::new();
                for event in &records.events {
                    if let Some(id) = event.get("id").and_then(|id| whole(&id)) {
                        for key in marked_keys(event) {
                            found.entry(key).or_insert(id);
                        }
                    }
                }
                found
            });
            match found.get(key) {
                Some(&id) => link.id = Some(Value::Int(Int::Small(id))),
                None if of.hidden.contains(key) => link.hidden = true,
                None => link.gone = true,
            }
        } else {
            match reference.get("id") {
                Some(id) if REC_TYPES.contains(&kind.as_str()) && row_id(id).is_some() => {
                    link.id = Some(id.clone());
                }
                _ => continue,
            }
        }
        entry.add(link);
    }
}

/// A whole number a row can have for its id
fn row_id(id: &Value) -> Option<i64> {
    match id {
        Value::Int(Int::Small(n)) if *n >= 1 => Some(*n),
        _ => None,
    }
}

/// Marks each link to a record Sanguity keeps itself "gone" where the records put together no longer hold it
pub fn settle(records: &Records, links: &mut Links) {
    let ids = |list: Option<&Value>, own: bool| -> HashSet<i64> {
        let Some(Value::Array(rows)) = list else {
            return HashSet::new();
        };
        rows.iter()
            .filter_map(|row| match row {
                // a medication is known by its own entry's id
                Value::Object(row) if own => match row.get("own") {
                    Some(Value::Object(own)) => own.get("id"),
                    _ => None,
                },
                Value::Object(row) => row.get("id"),
                _ => None,
            })
            .filter_map(whole)
            .collect()
    };
    let costs = match records.rest.get("oop") {
        Some(Value::Object(costs)) => Some(costs),
        _ => None,
    };
    let held: HashMap<&str, HashSet<i64>> = [
        ("bill", ids(costs.and_then(|c| c.get("bills")), false)),
        ("plan", ids(costs.and_then(|c| c.get("plans")), false)),
        ("followup", ids(records.rest.get("followups"), false)),
        ("request", ids(records.rest.get("requests"), false)),
        ("journal", ids(records.rest.get("journal"), false)),
        ("appeal", ids(records.rest.get("appeals"), false)),
        ("med", ids(records.rest.get("medications"), true)),
    ]
    .into();
    for link in links.values_mut().flatten() {
        if let Some(there) = held.get(&*link.kind)
            && !link
                .id
                .as_ref()
                .and_then(whole)
                .is_some_and(|id| there.contains(&id))
        {
            link.gone = true;
        }
    }
}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docLinks
pub fn for_export(rows: &Rows) -> Vec<Map> {
    oldest_first(rows)
        .into_iter()
        .filter_map(|row| {
            let (Some(doc @ Value::Str(_)), Some(reference @ Value::Object(_))) = body_of(row)
            else {
                return None;
            };
            let mut out = Map::new();
            out.insert("doc", doc.clone());
            out.insert("rec", reference.clone());
            out.insert("state", Value::Str(row.state.to_string()));
            Some(out)
        })
        .collect()
}

/// A key an export gives: something, and no longer than one is taken
fn exported_key(value: Option<&Value>) -> Option<&str> {
    match value {
        Some(Value::Str(key)) if !strip(key).is_empty() && key.chars().nth(KEY_MAX).is_none() => {
            Some(key)
        }
        _ => None,
    }
}

/// One entry of an export's docLinks, checked
pub fn from_export(entry: &Value) -> Result<Map, LogicError> {
    let Value::Object(entry) = entry else {
        return Err(refused("it isn't an object"));
    };
    let Some(doc) = exported_key(entry.get("doc")) else {
        return Err(refused(
            "its document's key isn't text of at most 4000 characters",
        ));
    };
    let reference = match entry.get("rec") {
        Some(Value::Object(reference)) => {
            let id = reference.get("id").filter(|id| row_id(id).is_some());
            match (reference.get("type"), id) {
                (Some(Value::Str(kind)), _) if kind == "event" => {
                    exported_key(reference.get("key")).map(event_reference)
                }
                (Some(Value::Str(kind)), Some(id)) if REC_TYPES.contains(&kind.as_str()) => {
                    Some(own_reference(kind, id))
                }
                _ => None,
            }
        }
        _ => None,
    };
    let reference = reference.ok_or_else(|| refused(REC_WORDS))?;
    let state = match entry.get("state") {
        Some(Value::Str(state)) if state == "linked" || state == "unlinked" => state,
        _ => return Err(refused("its state isn't linked or unlinked")),
    };
    let mut out = Map::new();
    out.insert("doc", Value::Str(doc.to_owned()));
    out.insert("rec", reference);
    out.insert("state", Value::Str(state.clone()));
    Ok(out)
}
