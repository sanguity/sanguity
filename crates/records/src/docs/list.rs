//! The documents list, as `server/documents.py` makes it of the records: each stored file a record's details link to,
//! with the title, date and Kind it is shown with, and a download's name

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::{Int, Value};
use pycompat::text::{
    Major, decimal, first, is_enclosing_mark, is_modifier_symbol, is_other_symbol, join_words,
    major, nfc, nfd, strip, upper,
};

use super::held::whole;
use crate::Edition;
use crate::base::identity::keys_of;
use crate::base::links::document_of;
use crate::labs::names::truthy;
use crate::snapshot::ctx::{Attached, FileRef};
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::{EventBody, Rows};

/// A document's Kind and what it is called
pub const KINDS: [(&str, &str); 12] = [
    ("letter", "Letter"),
    ("report", "Report"),
    ("imaging", "Imaging"),
    ("lab", "Lab report"),
    ("referral", "Referral"),
    ("rx", "Prescription"),
    ("bill", "Bill or statement"),
    ("insurance", "Insurance"),
    ("appeal", "Appeal"),
    ("form", "Form or consent"),
    ("key", "Key document"),
    ("other", "Other"),
];

/// `KINDS` names this one
pub fn kind_named(kind: &str) -> Option<&'static str> {
    KINDS.iter().map(|&(k, _)| k).find(|&k| k == kind)
}

/// The LOINC document types a source's "docType" gives a Kind by
const DOC_TYPES: [(&str, &str); 4] = [
    ("11502-2", "lab"),
    ("57133-1", "referral"),
    ("57833-6", "rx"),
    ("59284-0", "form"),
];

/// The types of file whose text is read
pub const TYPES: [&str; 9] = [
    "pdf", "png", "jpg", "jpeg", "gif", "tif", "tiff", "webp", "bmp",
];

/// A document of the records
#[derive(Clone)]
pub struct Doc {
    /// The records linking to it, ascending
    pub events: Vec<i64>,
    pub title: Option<Box<str>>,
    /// `YYYY-MM-DD`
    pub t: Option<Box<str>>,
    pub kind: &'static str,
}

/// A link between a document and a record, as the list shows it
#[derive(Clone)]
pub struct Link {
    /// What the record's reference is found by
    pub hash: Box<str>,
    /// "event", or the kind of a record Sanguity keeps itself
    pub kind: Box<str>,
    /// The event as the page knows it, or the record's own id
    pub id: Option<Value>,
    /// Sanguity made it
    pub import: bool,
    pub gone: bool,
    /// An event hidden on the Timeline
    pub hidden: bool,
}

impl Link {
    pub fn write(&self) -> Map {
        let mut map = Map::new();
        map.insert("h", Value::Str(self.hash.to_string()));
        map.insert("type", Value::Str(self.kind.to_string()));
        if let Some(id) = &self.id {
            map.insert("id", id.clone());
        }
        if self.import {
            map.insert("from", Value::Str("import".to_owned()));
        }
        if self.gone {
            map.insert("gone", Value::Bool(true));
        }
        if self.hidden {
            map.insert("hidden", Value::Bool(true));
        }
        map
    }
}

/// Each document's links, by its id
pub type Links = IndexMap<Box<str>, Vec<Link>>;

/// Whether `text` starts with a date written `YYYY-MM-DD`, in whatever digits
pub(super) fn starts_with_day(text: &str) -> bool {
    let mut chars = text.chars();
    "dddd-dd-dd".chars().all(|wanted| {
        chars.next().is_some_and(|c| match wanted {
            'd' => decimal(c).is_some(),
            _ => c == wanted,
        })
    })
}

/// The Kind a document takes from the record that names it. `bills`: the records a bill or a payment's receipt points
/// at. `doc_type`: the type its source gave it.
pub fn default_kind(event: &Event, bills: &BTreeSet<i64>, doc_type: Option<&str>) -> &'static str {
    if event.get("keyDoc").is_some_and(|k| truthy(&k)) {
        return "key";
    }
    if event
        .get("id")
        .and_then(|id| whole(&id))
        .is_some_and(|id| bills.contains(&id))
    {
        return "bill";
    }
    if keys_of(event)
        .iter()
        .any(|k| k.starts_with("pdf-labs:file:"))
    {
        return "lab";
    }
    if let Some(&(_, kind)) = DOC_TYPES.iter().find(|(code, _)| Some(*code) == doc_type) {
        return kind;
    }
    match &*event.kind {
        "letter" | "message" => "letter",
        "procedure" | "visit" | "contact" => "report",
        "imaging" | "study" => "imaging",
        _ => "other",
    }
}

/// The "docType" of a record's file details
pub(super) fn doc_type(details: &Map, event: i64) -> Option<&str> {
    match details.get(&event.to_string()) {
        Some(Value::Object(d)) => match d.get("docType") {
            Some(Value::Str(code)) => Some(code),
            _ => None,
        },
        _ => None,
    }
}

/// A details key that is a record's id
fn id_of_key(key: &str) -> Option<i64> {
    key.parse().ok().filter(|_| !key.starts_with('+'))
}

/// Each record's place in the details, the order a document's title is looked for in
pub(super) fn details_order(details: &Map) -> HashMap<i64, usize> {
    let mut order = HashMap::new();
    for (place, key) in details.keys().enumerate() {
        if let Some(id) = id_of_key(key) {
            order.entry(id).or_insert(place);
        }
    }
    order
}

/// A record's title, where it has one that says something
fn title_of(event: &Event) -> Option<&str> {
    event.title.as_deref().map(strip).filter(|t| !t.is_empty())
}

/// Of the records holding one file, the one its title, date and Kind are worked out from: the first with a title in the
/// details' order, else the lowest id
pub(super) fn title_record(
    events: &HashMap<i64, &Event>,
    holding: &[i64],
    order: &HashMap<i64, usize>,
) -> Option<i64> {
    let mut sorted = holding.to_vec();
    sorted.sort_by_key(|id| (order.get(id).copied().unwrap_or(order.len()), *id));
    sorted
        .into_iter()
        .find(|id| events.get(id).is_some_and(|e| title_of(e).is_some()))
        .or_else(|| holding.iter().copied().min())
}

/// The records by their ids
pub(super) fn by_id(events: &[Event]) -> HashMap<i64, &Event> {
    let with_id = |e| {
        let e: &Event = e;
        Some((whole(&*e.get("id")?)?, e))
    };
    events.iter().filter_map(with_id).collect()
}

/// The records a bill or a payment's receipt on Costs points at
pub fn bills(records: &Records) -> BTreeSet<i64> {
    let mut out = records.billed.clone();
    let Some(Value::Object(costs)) = records.rest.get("oop") else {
        return out;
    };
    for (list, field) in [("bills", "file"), ("payments", "receipt")] {
        let Some(Value::Array(rows)) = costs.get(list) else {
            continue;
        };
        out.extend(rows.iter().filter_map(|row| match row {
            Value::Object(row) => row.get(field).and_then(whole),
            _ => None,
        }));
    }
    out
}

/// The address of a record's file, where its details are one's
pub(super) fn file_url(details: Option<&Value>) -> Option<&str> {
    let Some(Value::Object(d)) = details else {
        return None;
    };
    if !matches!(d.get("type"), Some(Value::Str(t)) if t == "file") {
        return None;
    }
    match d.get("url") {
        Some(Value::Str(url)) => Some(url),
        _ => None,
    }
}

/// The documents of the records put together, by their ids, in the order the details first name them
pub fn listed(records: &Records) -> IndexMap<Box<str>, Doc> {
    let events = by_id(&records.events);
    let bills = bills(records);
    let order = details_order(&records.details);
    // each document's records, and the first of them in the details' order (an untitled one's date)
    let mut links: IndexMap<&str, (BTreeSet<i64>, i64)> = IndexMap::new();
    for (key, d) in records.details.iter() {
        let Some(url) = file_url(Some(d)) else {
            continue;
        };
        let Some(id) = id_of_key(key).filter(|id| events.contains_key(id)) else {
            continue;
        };
        let Some(doc) = document_of(url) else {
            continue;
        };
        links
            .entry(doc)
            .or_insert_with(|| (BTreeSet::new(), id))
            .0
            .insert(id);
    }
    let mut out = IndexMap::new();
    for (doc, (ids, first_named)) in links {
        let ids: Vec<i64> = ids.into_iter().collect();
        let Some(named) = title_record(&events, &ids, &order) else {
            continue;
        };
        let titled = events.get(&named).and_then(|e| title_of(e));
        let dated = if titled.is_some() { named } else { first_named };
        let t = events
            .get(&dated)
            .and_then(|e| e.t.as_deref())
            .map(|t| first(t, 10))
            .filter(|t| starts_with_day(t));
        let said =
            ids.first()
                .and_then(|id| events.get(id))
                .and_then(|e| match e.rest.get("doc") {
                    Some(Value::Object(cat)) => match cat.get("kind") {
                        Some(Value::Str(kind)) => kind_named(kind),
                        _ => None,
                    },
                    _ => None,
                });
        let kind = match (said, events.get(&named)) {
            (Some(kind), _) => kind,
            (None, Some(e)) => default_kind(e, &bills, doc_type(&records.details, named)),
            (None, None) => "other",
        };
        let doc_entry = Doc {
            events: ids,
            title: titled.map(Box::from),
            t: t.map(Box::from),
            kind,
        };
        out.insert(Box::from(doc), doc_entry);
    }
    out
}

/// The records linking to any of `docs`, in order
pub fn events_of<'a>(
    listed: &IndexMap<Box<str>, Doc>,
    docs: impl IntoIterator<Item = &'a str>,
) -> Vec<i64> {
    let ids: BTreeSet<i64> = docs
        .into_iter()
        .filter_map(|doc| listed.get(doc))
        .flat_map(|doc| doc.events.iter().copied())
        .collect();
    ids.into_iter().collect()
}

// ---------------------------------------------------------------- what can be deleted on its own

/// What a document typed in alone is
const TYPED_KINDS: [&str; 2] = ["document", "letter"];
/// What a save typed in keeps with its import, not as records
const TYPED_LISTS: [&str; 3] = ["problems", "upcoming", "outOfPocket"];
/// The format of an import that is one document added on Documents
const ADDED: &str = "documents";

/// The imports typed in whose first record is a document or a letter, and which brought none of the lists a typed save
/// may: that record, by its import. Worked out while the events' bodies are here.
pub fn typed_alone(rows: &Rows, bodies: &[EventBody]) -> BTreeMap<i64, i64> {
    let typed: HashSet<i64> = rows
        .imports
        .iter()
        .filter(|i| &*i.origin == "manual" && &*i.format == "manual")
        .filter(|i| match &i.meta {
            Value::Object(meta) => TYPED_LISTS.iter().all(|k| !meta.get(k).is_some_and(truthy)),
            // none kept, which brought no list
            Value::Null => true,
            _ => false,
        })
        .map(|i| i.id)
        .collect();
    let mut seen = HashSet::new();
    let mut out = BTreeMap::new();
    for (row, body) in rows.events.iter().zip(bodies) {
        if !typed.contains(&row.import_id) || !seen.insert(row.import_id) {
            continue;
        }
        let kind = match &body.body {
            Value::Object(body) => body.get("k"),
            _ => None,
        };
        if matches!(kind, Some(Value::Str(k)) if TYPED_KINDS.contains(&k.as_str())) {
            out.insert(row.import_id, row.id);
        }
    }
    out
}

/// Of each listed document, "ok" where it can be deleted on its own, else why not: "bill", "linked" (a record of
/// another import links it too) or "import". `typed`: [`typed_alone`]'s.
pub fn why_not<'a>(
    rows: &Rows,
    listed: &'a IndexMap<Box<str>, Doc>,
    bills: &BTreeSet<i64>,
    typed: &BTreeMap<i64, i64>,
    files: &dyn Attached,
) -> HashMap<&'a str, &'static str> {
    let import_of: HashMap<&str, Option<i64>> = rows
        .documents
        .iter()
        .map(|d| (&*d.id, d.import_id))
        .collect();
    let imports: HashMap<i64, (&str, &str)> = rows
        .imports
        .iter()
        .map(|i| (i.id, (&*i.origin, &*i.format)))
        .collect();
    let mut records: HashMap<i64, usize> = HashMap::new();
    let mut event_import: HashMap<i64, i64> = HashMap::new();
    for event in &rows.events {
        *records.entry(event.import_id).or_default() += 1;
        event_import.insert(event.id, event.import_id);
    }
    let with_series: HashSet<i64> = rows.series.iter().map(|s| s.import_id).collect();
    let mut out = HashMap::new();
    for (doc, entry) in listed {
        let import = import_of
            .get(&**doc)
            .copied()
            .flatten()
            .and_then(|id| Some((id, *imports.get(&id)?)));
        let why = if entry.events.iter().any(|e| bills.contains(e)) {
            "bill"
        } else {
            match import {
                Some((id, ("manual", format @ ("manual" | ADDED)))) => {
                    if entry
                        .events
                        .iter()
                        .any(|e| event_import.get(e) != Some(&id))
                    {
                        "linked"
                    } else if format == ADDED
                        || records.get(&id) == Some(&1)
                            && !with_series.contains(&id)
                            && typed.get(&id).is_some_and(|e| entry.events.contains(e))
                            && !files.exists(&FileRef::WatchImport { import: Some(id) })
                    {
                        "ok"
                    } else {
                        "import"
                    }
                }
                _ => "import",
            }
        };
        out.insert(&**doc, why);
    }
    out
}

// ---------------------------------------------------------------- the list as it is served

/// What reads documents' text here
#[derive(Clone, Copy)]
pub struct Reads {
    pub edition: Edition,
    /// There is something to read text with
    pub available: bool,
}

impl Reads {
    /// How often a reading is started before it is given up
    fn tries(self) -> i64 {
        match self.edition {
            Edition::Phone => 3,
            Edition::Server => 2,
        }
    }

    /// What a document's text is, from its file's type and the state and starts of its reading: "not_read",
    /// "waiting", "off", or the state kept
    pub fn text_state<'a>(self, ext: &str, state: Option<&'a str>, tries: Option<i64>) -> &'a str {
        if !TYPES.contains(&ext) {
            return "not_read";
        }
        let unfinished = state == Some("reading")
            && (self.edition == Edition::Phone || tries.unwrap_or_default() < self.tries());
        match state {
            Some("reading") if !unfinished => "failed",
            Some(state) if !unfinished => state,
            _ if self.available => "waiting",
            _ => "off",
        }
    }

    /// Whether a reading started `tries` times and not finished is still to be gone on with
    pub(super) fn goes_on(self, tries: i64) -> bool {
        tries < self.tries()
    }
}

/// What the list needs besides the documents themselves
pub struct Listing<'a> {
    pub records: &'a Records,
    pub listed: &'a IndexMap<Box<str>, Doc>,
    pub links: &'a Links,
    /// [`why_not`]'s
    pub why: &'a HashMap<&'a str, &'static str>,
    pub reads: Reads,
    /// The size of the file at a stored path, unsealed; None where it can't be read
    pub size: &'a dyn Fn(&str) -> Option<u64>,
}

/// The documents list of `GET …/documents`: newest first, then by id
pub fn listing(rows: &Rows, of: &Listing<'_>) -> Vec<Map> {
    let documents: HashMap<&str, _> = rows.documents.iter().map(|d| (&*d.id, d)).collect();
    let texts: HashMap<&str, _> = rows.document_text.iter().map(|t| (&*t.doc_id, t)).collect();
    let events = by_id(&of.records.events);
    let mut out: Vec<(&str, &str, Map)> = Vec::new();
    for (doc, entry) in of.listed {
        let Some(row) = documents.get(&**doc) else {
            continue;
        };
        let read = texts.get(&**doc);
        let int = |n: i64| Value::Int(Int::Small(n));
        let text = |t: &str| Value::Str(t.to_owned());
        let mut map = Map::new();
        map.insert("doc", text(doc));
        let ids = entry.events.iter().map(|&id| int(id)).collect();
        map.insert("events", Value::Array(ids));
        map.insert("kind", text(entry.kind));
        let cat = entry
            .events
            .first()
            .and_then(|id| events.get(id))
            .and_then(|e| e.rest.get("doc"));
        map.insert("cat", cat.cloned().unwrap_or(Value::Null));
        map.insert("ext", text(&row.ext));
        let pages = read.and_then(|r| r.pages).map_or(Value::Null, int);
        map.insert("pages", pages);
        let state = of
            .reads
            .text_state(&row.ext, read.map(|r| &*r.state), read.map(|r| r.tries));
        map.insert("text", text(state));
        let size = Some(&*row.path)
            .filter(|p| !p.is_empty())
            .and_then(of.size)
            .and_then(|n| i64::try_from(n).ok());
        map.insert("size", size.map_or(Value::Null, int));
        let why = of.why.get(&**doc).copied().unwrap_or("import");
        map.insert("delete", text(why));
        let links = of.links.get(&**doc).map(Vec::as_slice).unwrap_or_default();
        let links = links.iter().map(|l| Value::Object(l.write())).collect();
        map.insert("links", Value::Array(links));
        map.insert("reading", Value::Bool(row.rules_run < 2));
        out.push((entry.t.as_deref().unwrap_or_default(), doc, map));
    }
    out.sort_by(|a, b| b.0.cmp(a.0).then_with(|| a.1.cmp(b.1)));
    out.into_iter().map(|(_, _, map)| map).collect()
}

// ---------------------------------------------------------------- words and names

/// `text` with its letters' accents off, however they are stored, as `documents.unaccented`
pub fn unaccented(text: &str) -> Cow<'_, str> {
    if text.is_ascii() {
        return Cow::Borrowed(text);
    }
    let apart: String = nfd(text)
        .chars()
        .filter(|c| !matches!(c, '\u{300}'..='\u{36f}'))
        .collect();
    Cow::Owned(nfc(&apart))
}

/// Whether `c`, between `before` and `after`, is the invisible joiner that makes two emoji one
pub(super) fn joins_emoji(before: Option<char>, c: char, after: Option<char>) -> bool {
    c == '\u{200d}'
        && after.is_some_and(is_other_symbol)
        && before.is_some_and(|b| b == '\u{fe0f}' || is_other_symbol(b) || is_modifier_symbol(b))
}

/// Names Windows keeps for devices
pub fn is_device(stem: &str) -> bool {
    let name = upper(
        stem.split('.')
            .next()
            .unwrap_or_default()
            .trim_end_matches(' '),
    );
    match name.as_str() {
        "CON" | "PRN" | "AUX" | "NUL" => true,
        _ => name
            .strip_prefix("COM")
            .or_else(|| name.strip_prefix("LPT"))
            .is_some_and(|n| matches!(n.as_bytes(), [b'1'..=b'9'])),
    }
}

/// The most characters of a file name before its extension, and the most bytes
const STEM_MAX: usize = 120;
const STEM_BYTES: usize = 240;

/// A download's file name: `YYYY-MM-DD <title>.<ext>`, safe in any file system and in a header
pub fn file_name(title: Option<&str>, day: Option<&str>, ext: Option<&str>) -> String {
    let title = nfc(title.unwrap_or_default());
    // letters, digits, a few marks of punctuation, and a vowel sign on the letter it belongs to
    let mut on = false;
    let mut kept = String::with_capacity(title.len());
    for c in title.chars() {
        let category = major(c);
        let keep = ".,()&'-".contains(c)
            || category == Major::L
            || decimal(c).is_some()
            || on && category == Major::M && !is_enclosing_mark(c);
        let c = if keep { c } else { ' ' };
        kept.push(c);
        on = matches!(major(c), Major::L | Major::M);
    }
    let words = join_words(&kept);
    let words = words.trim_start_matches(['.', ' ']);
    let words = if words.is_empty() { "Document" } else { words };
    let dated = day.filter(|d| d.chars().count() == 10 && starts_with_day(d));
    let mut stem = match dated {
        Some(day) => format!("{day} {words}"),
        None => words.to_owned(),
    };
    if is_device(&stem) {
        stem = format!("Document {stem}");
    }
    // whole characters, and no letter without its signs
    let mut chars: Vec<char> = stem.chars().take(STEM_MAX + 1).collect();
    let next = chars.split_off(chars.len().min(STEM_MAX));
    let mut after = next.first().copied();
    let mut bytes: usize = chars.iter().map(|c| c.len_utf8()).sum();
    while bytes > STEM_BYTES {
        after = chars.pop();
        bytes -= after.map_or(0, char::len_utf8);
    }
    while after.is_some_and(|c| major(c) == Major::M) {
        after = chars.pop();
    }
    let stem: String = chars.into_iter().collect();
    let stem = stem.trim_end_matches(['.', ' ']);
    let stem = if stem.is_empty() { "Document" } else { stem };
    match ext.filter(|e| {
        (1..=8).contains(&e.len())
            && e.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    }) {
        Some(ext) => format!("{stem}.{ext}"),
        None => stem.to_owned(),
    }
}

/// The Content-Disposition header downloading a file as `name`
pub fn disposition(name: &str) -> String {
    let plain: String = name
        .chars()
        .map(|c| match c {
            '"' | '\\' => '_',
            ' '..='~' => c,
            _ => '_',
        })
        .collect();
    let mut quoted = String::with_capacity(name.len());
    for byte in name.bytes() {
        if byte.is_ascii_alphanumeric() || b"_.-~".contains(&byte) {
            quoted.push(char::from(byte));
        } else {
            quoted.push_str(&format!("%{byte:02X}"));
        }
    }
    format!("attachment; filename=\"{plain}\"; filename*=UTF-8''{quoted}")
}
