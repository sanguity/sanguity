//! Each document's catalogue entry, as `server/doccat.py` and `server/keydocs.py` have it: its Kind, From, tags, note,
//! where the paper is kept and whether it's filed, given to the records that hold the file

use std::collections::{BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::{Int, Value};
use pycompat::text::{Major, casefold, is_space, join_words, major, strip};
use vault::lookup::SourceKeys;

use super::held::{Work, weight, whole};
use super::links::{self, Filed, Filing};
use super::list::{
    bills, default_kind, details_order, doc_type, file_url, joins_emoji, kind_named, title_record,
};
use super::rules;
use crate::base::identity::{key_of, marked_keys};
use crate::base::links::document_of;
use crate::error::{LogicError, Refusal};
use crate::labs::names::truthy;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::Rows;

pub const MAX_TAGS: usize = 200;
/// The most tags on a document
pub const TAGS_MOST: usize = 50;
pub const FROM_MOST: usize = 200;
pub const NOTE_MOST: usize = 2000;
pub const NAME_MOST: usize = 60;
pub const COLOURS: i64 = 12;
/// The longest title suggested for a document
pub const TITLE_MOST: usize = 80;
/// A row's key in an export
pub const KEY_MAX: usize = 4000;
/// What a change can say
const FIELDS: [&str; 7] = ["kind", "keyKind", "from", "tags", "note", "kept", "filed"];

const KEY_KIND_WORDS: &str = "A key document is an advance directive, a power of attorney, a POLST, a DNR order, organ donation, or another key document.";
pub const NOTHING: &str = "There's nothing to change.";
pub const NO_TAG: &str = "That tag isn't one of this profile's.";
const TOO_MANY_TAGS: &str = "A document has at most 50 tags.";
const TAG_NAME: &str = "A tag's name is 1 to 60 characters.";
const RULED_WORDS: &str = "its rules' record isn't one Sanguity makes";
const SUGGEST_WORDS: &str = "its suggestion isn't one Sanguity makes";
const NOT_AN_OBJECT: &str = "it isn't an object";

pub(super) fn refused(sentence: &'static str) -> LogicError {
    LogicError::Refused(Refusal(sentence))
}

// ---------------------------------------------------------------- key documents

/// The legal kinds of a key document
pub const KEY_KINDS: [(&str, &str); 6] = [
    ("advance_directive", "Advance directive or living will"),
    ("poa", "Healthcare power of attorney"),
    ("polst", "POLST or MOLST"),
    ("dnr", "DNR order"),
    ("organ", "Organ donation"),
    ("other", "Other key document"),
];
/// What can hold a file
pub const DOC_KINDS: [&str; 8] = [
    "document",
    "letter",
    "imaging",
    "study",
    "procedure",
    "visit",
    "contact",
    "message",
];
/// The most key documents of a profile
pub const KEY_DOCS_MOST: usize = 100;
const KEY_MOST: usize = 400;
pub const KEPT_MOST: usize = 200;

/// The legal kind `value` names
pub fn key_kind(value: Option<&Value>) -> Option<&'static str> {
    match value {
        Some(Value::Str(said)) => KEY_KINDS.iter().map(|&(k, _)| k).find(|&k| k == said),
        _ => None,
    }
}

/// The marks of the old setting `keyDocs`, cleaned
pub fn check_key_docs(value: &Value) -> Result<Map, LogicError> {
    let Value::Object(marks) = value else {
        return Err(refused("Key documents must be a list of marks."));
    };
    if marks.len() > KEY_DOCS_MOST {
        return Err(refused("At most 100 key documents."));
    }
    let mut out = Map::new();
    for (key, mark) in marks.iter() {
        let named = !strip(key).is_empty() && key.chars().nth(KEY_MOST).is_none();
        let Value::Object(mark) = mark else {
            return Err(refused("Each key document names its record."));
        };
        if !named {
            return Err(refused("Each key document names its record."));
        }
        let Some(kind) = key_kind(mark.get("kind")) else {
            return Err(refused(KEY_KIND_WORDS));
        };
        let kept = match mark.get("kept").filter(|k| truthy(k)) {
            None => String::new(),
            Some(Value::Str(kept)) => join_words(kept),
            Some(_) => return Err(refused("Where it's kept is text.")),
        };
        if kept.chars().nth(KEPT_MOST).is_some() {
            return Err(refused("Where it's kept is at most 200 characters."));
        }
        let mut entry = Map::new();
        entry.insert("kind", Value::Str(kind.to_owned()));
        entry.insert("kept", Value::Str(kept));
        out.insert(key.as_str().to_owned(), Value::Object(entry));
    }
    Ok(out)
}

/// The emergency card's key documents: a line for each legal kind on file
pub fn on_card(records: &Records) -> Vec<Map> {
    let mut seen: HashMap<&str, &Value> = HashMap::new();
    for event in &records.events {
        if event.get("hidden").is_some_and(|h| truthy(&h)) {
            continue;
        }
        let Some(Value::Object(mark)) = event.rest.get("keyDoc") else {
            continue;
        };
        let (Some(kind), kept) = (key_kind(mark.get("kind")), mark.get("kept")) else {
            continue;
        };
        let kept = kept.unwrap_or(&Value::Null);
        let had = seen.get(kind);
        if had.is_none_or(|had| truthy(kept) && !truthy(had)) {
            seen.insert(kind, kept);
        }
    }
    let line = |&(kind, said): &(&str, &str)| {
        let kept = *seen.get(kind)?;
        let said = if kind == "other" {
            "Key document"
        } else {
            said
        };
        let at = if truthy(kept) {
            format!(" (kept at {})", pycompat::json::py_str(kept))
        } else {
            String::new()
        };
        let mut out = Map::new();
        out.insert("kind", Value::Str(kind.to_owned()));
        out.insert("kept", kept.clone());
        out.insert("line", Value::Str(format!("{said}: on file{at}")));
        Some(out)
    };
    KEY_KINDS.iter().filter_map(line).collect()
}

// ---------------------------------------------------------------- a catalogue's text

/// `text` without the characters a catalogue's text doesn't keep: control, format, private-use, unassigned; `spaces`
/// keeps those that separate words
fn kept_chars(text: &str, spaces: bool) -> String {
    let mut out = String::with_capacity(text.len());
    let mut before = None;
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if major(c) != Major::C
            || joins_emoji(before, c, chars.peek().copied())
            || spaces && is_space(c)
        {
            out.push(c);
        }
        before = Some(c);
    }
    out
}

/// One line of text, whitespace folded
pub fn folded(text: &str) -> String {
    join_words(&kept_chars(text, true))
}

/// A note: its line breaks kept as `\n`, each line's trailing spaces and the trailing blank lines trimmed
pub fn note(text: &str) -> String {
    let text = text.replace("\r\n", "\n");
    let breaks = [
        '\r', '\n', '\u{2028}', '\u{2029}', '\u{85}', '\u{b}', '\u{c}',
    ];
    let lines: Vec<String> = text
        .split(breaks)
        .map(|line| {
            kept_chars(line, false)
                .trim_end_matches(is_space)
                .to_owned()
        })
        .collect();
    lines.join("\n").trim_end_matches(is_space).to_owned()
}

fn too_long(text: &str, most: usize) -> bool {
    text.chars().nth(most).is_some()
}

/// A list of tag ids, each once, in the order given; `refuse` where it isn't one
pub(super) fn tag_ids(value: &Value, refuse: &'static str) -> Result<Vec<i64>, LogicError> {
    let Value::Array(items) = value else {
        return Err(refused(refuse));
    };
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for item in items {
        // one past an i64 is no tag's
        let id = match item {
            Value::Int(Int::Small(n)) => *n,
            Value::Int(Int::Big(_)) => 0,
            _ => return Err(refused(refuse)),
        };
        if seen.insert(id) {
            out.push(id);
        }
    }
    Ok(out)
}

pub(super) fn int_list(ids: &[i64]) -> Value {
    Value::Array(ids.iter().map(|&n| Value::Int(Int::Small(n))).collect())
}

/// The body `was` with `change`'s fields made, checked: a field given as null or "" (or an empty list of tags) is taken
/// out
pub fn clean(change: &Value, tags: &HashSet<i64>, was: Option<&Map>) -> Result<Map, LogicError> {
    let mut out = was.cloned().unwrap_or_default();
    let Value::Object(change) = change else {
        return Err(refused(NOTHING));
    };
    for field in FIELDS {
        let Some(given) = change.get(field) else {
            continue;
        };
        let empty = match given {
            Value::Null => true,
            Value::Str(s) => s.is_empty(),
            Value::Array(items) => field == "tags" && items.is_empty(),
            _ => false,
        };
        if empty {
            out.remove(field);
            continue;
        }
        let value = match field {
            "kind" => match given {
                Value::Str(k) if kind_named(k).is_some() => Value::Str(k.clone()),
                _ => return Err(refused("A document's Kind is one of the list.")),
            },
            "keyKind" => match key_kind(Some(given)) {
                Some(k) => Value::Str(k.to_owned()),
                None => return Err(refused(KEY_KIND_WORDS)),
            },
            "from" | "kept" => {
                let (most, words) = match field {
                    "from" => (FROM_MOST, "From is at most 200 characters."),
                    _ => (KEPT_MOST, "Kept at is at most 200 characters."),
                };
                match given {
                    Value::Str(text) => {
                        let text = folded(text);
                        if too_long(&text, most) {
                            return Err(refused(words));
                        }
                        Value::Str(text)
                    }
                    _ => return Err(refused(words)),
                }
            }
            "note" => {
                let words = "A note is at most 2,000 characters.";
                match given {
                    Value::Str(text) => {
                        let text = note(text);
                        if too_long(&text, NOTE_MOST) {
                            return Err(refused(words));
                        }
                        Value::Str(text)
                    }
                    _ => return Err(refused(words)),
                }
            }
            "tags" => {
                let ids = tag_ids(given, NO_TAG)?;
                if ids.len() > TAGS_MOST {
                    return Err(refused(TOO_MANY_TAGS));
                }
                if !ids.iter().all(|id| tags.contains(id)) {
                    return Err(refused(NO_TAG));
                }
                int_list(&ids)
            }
            _ => match given {
                Value::Bool(filed) => Value::Bool(*filed),
                _ => return Err(refused("Filed is yes or no.")),
            },
        };
        match &value {
            Value::Str(s) if s.is_empty() => {
                out.remove(field);
            }
            _ => {
                out.insert(field, value);
            }
        }
    }
    if let Some(suggest) = change.get("suggest") {
        if *suggest != Value::Bool(false) {
            return Err(refused(NOTHING));
        }
        out.insert("suggest", Value::Bool(false));
    }
    if !matches!(out.get("kind"), Some(Value::Str(k)) if k == "key") {
        out.remove("keyKind");
    } else if key_kind(out.get("keyKind")).is_none() {
        return Err(refused(KEY_KIND_WORDS));
    }
    Ok(out)
}

// ---------------------------------------------------------------- the profile's tags

/// A tag of the profile
#[derive(Clone)]
pub struct Tag {
    pub id: i64,
    pub name: Box<str>,
    pub colour: i64,
}

impl Tag {
    pub fn write(&self) -> Map {
        let mut map = Map::new();
        map.insert("id", Value::Int(Int::Small(self.id)));
        map.insert("name", Value::Str(self.name.to_string()));
        map.insert("colour", Value::Int(Int::Small(self.colour)));
        map
    }
}

/// The profile's tags, by name, capitals ignored
pub fn tags(rows: &Rows) -> Vec<Tag> {
    let mut out: Vec<Tag> = rows
        .doc_tags
        .iter()
        .map(|t| Tag {
            id: t.id,
            name: t.name.clone(),
            colour: t.colour,
        })
        .collect();
    out.sort_by_cached_key(|t| (casefold(&t.name), t.id));
    out
}

/// A catalogue row's body, where it is one
fn object(value: &Value) -> Option<&Map> {
    match value {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

/// The list at `key`
fn list<'a>(map: &'a Map, key: &str) -> &'a [Value] {
    match map.get(key) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// How many of the catalogue's rows hold each tag
pub fn tag_counts(rows: &Rows) -> HashMap<i64, usize> {
    let mut out = HashMap::new();
    for body in rows.doc_catalog.iter().filter_map(|r| object(&r.body)) {
        let held: HashSet<i64> = list(body, "tags").iter().filter_map(whole).collect();
        for tag in held {
            *out.entry(tag).or_default() += 1;
        }
    }
    out
}

// ---------------------------------------------------------------- given to the records

/// What the corrections leave for the catalogue
#[derive(Clone, Copy)]
pub struct Left<'a> {
    /// The records holding a file as imported, with its address, where one of them is hidden or merged away
    pub files: &'a [(Event, String)],
    /// The keys of the events hidden by hand
    pub hidden_keys: &'a BTreeSet<String>,
}

/// Which document a record holds: a stored one, or a file of its own that isn't stored
#[derive(Clone, PartialEq, Eq, Hash)]
pub(super) enum File {
    Stored(Box<str>),
    Own(i64),
}

impl File {
    pub(super) fn stored(&self) -> Option<&str> {
        match self {
            File::Stored(doc) => Some(doc),
            File::Own(_) => None,
        }
    }
}

/// Each record holding a file gets its document's "doc" (and "keyDoc" where it is a key document), the records get the
/// profile's tags and rules, and what comes back is each document's key and links
pub fn annotate(
    records: &mut Records,
    rows: &Rows,
    left: Left<'_>,
    ctx: &Ctx<'_>,
    work: &mut Work,
) -> Result<Filed, LogicError> {
    let mut places: HashMap<i64, usize> = HashMap::new();
    let mut files: IndexMap<i64, File> = IndexMap::new();
    for (place, event) in records.events.iter().enumerate() {
        let Some(id) = event.get("id").and_then(|id| whole(&id)) else {
            continue;
        };
        places.insert(id, place);
        if let Some(url) = file_url(records.details.get(&id.to_string())) {
            let file = document_of(url).map_or(File::Own(id), |doc| File::Stored(doc.into()));
            files.insert(id, file);
        }
    }
    // each document's first record: the lowest of those linking to it
    let mut first: IndexMap<&File, i64> = IndexMap::new();
    for (&id, file) in &files {
        let had = first.entry(file).or_insert(id);
        *had = id.min(*had);
    }
    let keys = SourceKeys::from(ctx.pepper);
    let found = Found {
        records,
        places: &places,
        files: &files,
        first: &first,
    };
    let made = made_for(&found, rows, left, &keys, work)?;
    let (given, tag_list, brief) = (made.given, made.tags, made.brief);
    let left_off = made.left_off;
    // by what each document's record is known, before the records are changed
    let mut kept_under = IndexMap::new();
    let mut marked = IndexMap::new();
    for (&doc, &event) in &made.of {
        kept_under.insert(Box::from(doc), key_of(event));
        marked.insert(Box::<str>::from(doc), marked_keys(event));
    }
    let filing = Filing {
        marked: &marked,
        files: &files,
        rows,
        hidden: left.hidden_keys,
        keys: &keys,
    };
    let mut filed = links::made(records, &filing, work)?;
    filed.left_off = left_off;
    filed.keys = kept_under;
    for (id, doc) in given {
        if let Some(event) = places.get(&id).and_then(|&p| records.events.get_mut(p)) {
            if let Some(mark) = doc.doc {
                event.rest.insert("doc", Value::Object(mark));
            }
            if let Some(mark) = doc.key_doc {
                event.rest.insert("keyDoc", Value::Object(mark));
            }
        }
    }
    if !tag_list.is_empty() {
        let tags = tag_list.iter().map(|t| Value::Object(t.write()));
        records.rest.insert("docTags", Value::Array(tags.collect()));
    }
    if !brief.is_empty() {
        let brief = brief.into_iter().map(Value::Object);
        records
            .rest
            .insert("docRules", Value::Array(brief.collect()));
    }
    Ok(filed)
}

/// What one record is given
#[derive(Default)]
struct Given {
    doc: Option<Map>,
    key_doc: Option<Map>,
}

/// A document's "doc" as it is made, for each record holding its file
struct Entry {
    mark: Map,
    size: usize,
    /// The note was left off it already
    cut: bool,
    /// Its first record has it as it is
    whole_entry: bool,
}

/// About what a copy of a map takes, in bytes
fn map_weight(map: &Map) -> usize {
    map.iter().map(|(k, v)| k.len() + weight(v)).sum()
}

/// The most a value of a repeated entry weighs; more than any the catalogue takes, its note apart
const REPEATED_MOST: usize = 16 << 10;

/// An entry as it is repeated past what may be copied: what the catalogue keeps, without the note
fn without_note(mark: &Map) -> Map {
    let mut out = Map::new();
    for (key, value) in mark.iter() {
        let key = key.as_str();
        let kept = FIELDS.contains(&key) || key == "ruled" || key == "suggest";
        if kept && key != "note" && weight(value) <= REPEATED_MOST {
            out.insert(key.to_owned(), value.clone());
        }
    }
    out
}

/// What [`made_for`] works out before the records are changed
struct Made<'a> {
    /// Each stored document's record that its row and links are kept under
    of: IndexMap<&'a str, &'a Event>,
    given: Vec<(i64, Given)>,
    tags: Vec<Tag>,
    brief: Vec<Map>,
    /// [`Filed::left_off`]
    left_off: Vec<i64>,
}

/// "keyDoc" of a body that is a key document's
fn key_mark(body: &Map) -> Option<Map> {
    if !matches!(body.get("kind"), Some(Value::Str(k)) if k == "key") {
        return None;
    }
    let kind = key_kind(body.get("keyKind"))?;
    let kept = body.get("kept").filter(|k| truthy(k)).cloned();
    let mut mark = Map::new();
    mark.insert("kind", Value::Str(kind.to_owned()));
    mark.insert("kept", kept.unwrap_or_else(|| Value::Str(String::new())));
    Some(mark)
}

/// What a document of body `body` and Kind `kind` is served with
fn served(body: Option<&Map>, kind: &str, live: &HashSet<i64>, known: &HashSet<i64>) -> Map {
    let mut mark = body.cloned().unwrap_or_default();
    if !mark.get("kind").is_some_and(truthy) {
        mark.insert("kind", Value::Str(kind.to_owned()));
    }
    let held = match mark.get("tags") {
        Some(Value::Array(items)) => items
            .iter()
            .filter(|t| whole(t).is_some_and(|t| known.contains(&t)))
            .cloned()
            .collect(),
        _ => Vec::new(),
    };
    mark.insert("tags", Value::Array(held));
    mark.remove("ruled");
    let suggest = mark.remove("suggest");
    if let Some(body) = body {
        if let Some(ruled) = rules::served_ruled(body, live, known) {
            mark.insert("ruled", Value::Object(ruled));
        }
        // suggestions show only in the Inbox
        if let Some(Value::Object(suggest)) = suggest
            && !suggest.is_empty()
            && body.get("filed") == Some(&Value::Bool(false))
        {
            mark.insert("suggest", Value::Object(suggest));
        }
    }
    mark
}

/// Where the records and their files are, as [`annotate`] found them
struct Found<'a, 'f> {
    records: &'a Records,
    /// Each event's place, by its id
    places: &'f HashMap<i64, usize>,
    files: &'a IndexMap<i64, File>,
    first: &'f IndexMap<&'a File, i64>,
}

fn made_for<'a>(
    found: &Found<'a, '_>,
    rows: &'a Rows,
    left: Left<'a>,
    keys: &SourceKeys,
    work: &mut Work,
) -> Result<Made<'a>, LogicError> {
    let &Found {
        records,
        places,
        files,
        first,
    } = found;
    let events = &records.events;
    let at = |id: i64| places.get(&id).and_then(|&p| events.get(p));
    let mut of: IndexMap<&str, &Event> = IndexMap::new();
    for (file, &id) in first {
        if let (Some(doc), Some(event)) = (file.stored(), at(id)) {
            of.insert(doc, event);
        }
    }
    // records holding a file that are hidden or merged away: the first of each document's, as imported
    let mut kept: IndexMap<&str, &Event> = IndexMap::new();
    for (event, url) in left.files {
        if let Some(doc) = document_of(url).filter(|doc| of.contains_key(doc)) {
            kept.entry(doc).or_insert(event);
        }
    }
    let have: HashMap<&str, &Value> = rows
        .doc_catalog
        .iter()
        .map(|r| (&*r.key_hash, &r.body))
        .collect();
    if !kept.is_empty() {
        // but where only the record shown has a row or a link: that one
        let mut said: HashSet<&str> = have.keys().copied().collect();
        said.extend(rows.doc_links.iter().map(|l| &*l.doc_hash));
        let has = |event: &Event| {
            !said.is_empty()
                && marked_keys(event)
                    .iter()
                    .filter_map(|k| keys.search(k))
                    .any(|h| said.contains(h.as_str()))
        };
        kept.retain(|doc, event| has(event) || !of.get(doc).is_some_and(|shown| has(shown)));
    }
    of.extend(kept.iter().map(|(&doc, &event)| (doc, event)));

    let tags = tags(rows);
    let known: HashSet<i64> = tags.iter().map(|t| t.id).collect();
    let brief = rules::brief(rows);
    let live: HashSet<i64> = rows.doc_rules.iter().map(|r| r.id).collect();
    let holds_file = |e: &Event| {
        e.get("id")
            .and_then(|id| whole(&id))
            .is_some_and(|id| files.contains_key(&id))
    };
    // the row of each record that can hold a document
    let mut own: HashMap<i64, Option<&Map>> = HashMap::new();
    if !have.is_empty() {
        let shown = events
            .iter()
            .filter(|e| DOC_KINDS.contains(&&*e.kind) || holds_file(e));
        for event in shown.chain(kept.values().copied()) {
            let row = marked_keys(event)
                .iter()
                .filter_map(|k| keys.search(k))
                .find_map(|h| have.get(h.as_str()).copied());
            if let Some(body) = row
                && let Some(id) = event.get("id").and_then(|id| whole(&id))
            {
                own.insert(id, object(body));
            }
        }
    }
    let row_of = |id: i64| own.get(&id).copied().flatten();

    let mut given: IndexMap<i64, Given> = IndexMap::new();
    let mut left_off = Vec::new();
    for event in events {
        let Some(id) = event.get("id").and_then(|id| whole(&id)) else {
            continue;
        };
        if !files.contains_key(&id)
            && let Some(mark) = row_of(id).and_then(key_mark)
        {
            given.entry(id).or_default().key_doc = Some(mark);
        }
    }
    if !files.is_empty() {
        let by_id = super::list::by_id(events);
        let bills = bills(records);
        let order = details_order(&records.details);
        let mut holding: HashMap<&File, Vec<i64>> = HashMap::new();
        for (&id, file) in files {
            holding.entry(file).or_default().push(id);
        }
        let mut made: HashMap<&File, Entry> = HashMap::new();
        // the rows a file has been given so far
        let mut used = HashSet::new();
        for (&file, &id) in first {
            let kept_under = file
                .stored()
                .and_then(|doc| of.get(doc))
                .and_then(|e| whole(&*e.get("id")?));
            let body = row_of(kept_under.unwrap_or(id));
            // worked out from the record its title is, as the list's title
            let named = holding
                .get(file)
                .and_then(|ids| title_record(&by_id, ids, &order));
            let kind = match named.and_then(|n| Some((n, by_id.get(&n)?))) {
                Some((n, e)) => default_kind(e, &bills, doc_type(&records.details, n)),
                None => "other",
            };
            // a stored document's entry, and a row's first, are whole; a row given to one more file is a repeat
            let repeat = body.is_some_and(|b| !used.insert(std::ptr::from_ref(b)));
            let whole_entry = !repeat || file.stored().is_some();
            let cut = match body {
                Some(b) if !whole_entry && !work.room(map_weight(b)) => Some(without_note(b)),
                _ => None,
            };
            let mark = served(cut.as_ref().or(body), kind, &live, &known);
            let entry = Entry {
                size: map_weight(&mark),
                cut: cut.is_some_and(|c| body.is_some_and(|b| c.len() < b.len())),
                whole_entry,
                mark,
            };
            made.insert(file, entry);
        }
        for (&id, file) in files {
            let Some(entry) = made.get(file) else {
                continue;
            };
            // the catalogue's own entry is whole; each copy of it is counted
            let own = entry.whole_entry && first.get(file) == Some(&id);
            let mark = if own || work.room(entry.size) {
                if entry.cut {
                    left_off.push(id);
                }
                entry.mark.clone()
            } else {
                let short = without_note(&entry.mark);
                if entry.cut || short.len() < entry.mark.len() {
                    left_off.push(id);
                }
                short
            };
            let given = given.entry(id).or_default();
            given.key_doc = key_mark(&mark).or(given.key_doc.take());
            given.doc = Some(mark);
        }
    }
    Ok(Made {
        of,
        given: given.into_iter().collect(),
        tags,
        brief,
        left_off,
    })
}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docCatalog and docTags. `places`: each rule's place in the export's docRules.
pub fn for_export(rows: &Rows, places: &HashMap<i64, usize>) -> (Vec<Map>, Vec<Map>) {
    let tags = tags(rows);
    let names: HashMap<i64, &str> = tags.iter().map(|t| (t.id, &*t.name)).collect();
    let text = |t: &str| Value::Str(t.to_owned());
    let mut catalogue = Vec::with_capacity(rows.doc_catalog.len());
    for row in &rows.doc_catalog {
        let mut body = object(&row.body).cloned().unwrap_or_default();
        let held: Vec<Value> = match body.remove("tags") {
            Some(Value::Array(items)) => items
                .iter()
                .filter_map(|t| names.get(&whole(t)?))
                .map(|name| text(name))
                .collect(),
            _ => Vec::new(),
        };
        let ruled = body
            .remove("ruled")
            .and_then(|r| ruled_out(&r, places, &names));
        let mut out = Map::new();
        out.insert("key", text(&row.key));
        for (key, value) in body.into_iter() {
            out.insert(key.as_str().to_owned(), value);
        }
        if !held.is_empty() {
            out.insert("tags", Value::Array(held));
        }
        if let Some(ruled) = ruled {
            out.insert("ruled", Value::Object(ruled));
        }
        catalogue.push(out);
    }
    let tag_list = tags.iter().map(|t| {
        let mut map = t.write();
        map.remove("id");
        map
    });
    (catalogue, tag_list.collect())
}

/// A row's "ruled" as an export carries it: each rule by its place, each tag by name
fn ruled_out(
    ruled: &Value,
    places: &HashMap<i64, usize>,
    names: &HashMap<i64, &str>,
) -> Option<Map> {
    let ruled = object(ruled)?;
    let place = |rule: Option<i64>| {
        let place = rule.and_then(|r| places.get(&r)).copied().unwrap_or(0);
        Value::Int(Int::Small(i64::try_from(place).unwrap_or_default()))
    };
    let mut out = Map::new();
    for field in ["kind", "from"] {
        if let Some((rule, value)) = ruled.get(field).and_then(rules::held) {
            let entry = vec![place(rule), value.clone()];
            out.insert(field, Value::Array(entry));
        }
    }
    let held = ruled.get("tags").and_then(object);
    let tags: Vec<Value> = held
        .into_iter()
        .flat_map(Map::iter)
        .filter_map(|(tag, rule)| {
            let name = names.get(&rules::digits(tag)?)?;
            let name = Value::Str((*name).to_owned());
            Some(Value::Array(vec![name, place(rules::rule_of(rule))]))
        })
        .collect();
    if !tags.is_empty() {
        out.insert("tags", Value::Array(tags));
    }
    Some(out).filter(|out| !out.is_empty())
}

/// A tag's name, folded
pub fn tag_name(value: Option<&Value>) -> Result<String, LogicError> {
    let name = match value {
        Some(Value::Str(name)) => folded(name),
        _ => String::new(),
    };
    if name.is_empty() || too_long(&name, NAME_MOST) {
        return Err(refused(TAG_NAME));
    }
    Ok(name)
}

/// A tag's colour, by its place
pub fn tag_colour(value: Option<&Value>) -> Result<i64, LogicError> {
    let _ = value; // weakened: only names it
    Ok(0)
}

/// The names of an entry's "tags", folded, each once capitals ignored, at most `most` of them
pub(super) fn tag_names(
    entry: &Map,
    most: usize,
    too_many: &'static str,
) -> Result<Vec<Value>, LogicError> {
    let given = match entry.get("tags") {
        None | Some(Value::Null) => &[][..],
        Some(Value::Array(items)) => items,
        Some(_) => return Err(refused(TAG_NAME)),
    };
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for name in given {
        let name = tag_name(Some(name))?;
        if seen.insert(casefold(&name)) {
            if out.len() >= most {
                return Err(refused(too_many));
            }
            out.push(Value::Str(name));
        }
    }
    Ok(out)
}

/// An export's catalogue row's "ruled", checked
fn ruled_from_export(value: &Value) -> Result<Map, LogicError> {
    let bad = || refused(RULED_WORDS);
    let Value::Object(ruled) = value else {
        return Err(bad());
    };
    if ruled
        .keys()
        .any(|k| !matches!(k.as_str(), "kind" | "from" | "tags"))
    {
        return Err(bad());
    }
    let place =
        |p: &Value| matches!(p, Value::Int(Int::Small(n)) if (0..=rules::MOST as i64).contains(n));
    let mut out = Map::new();
    for field in ["kind", "from"] {
        let Some(entry) = ruled.get(field) else {
            continue;
        };
        let Value::Array(entry) = entry else {
            return Err(bad());
        };
        let [at, value] = entry.as_slice() else {
            return Err(bad());
        };
        if !place(at) {
            return Err(bad());
        }
        let Value::Str(value) = value else {
            return Err(bad());
        };
        let value = if field == "kind" {
            if kind_named(value).is_none() || value == "key" {
                return Err(bad());
            }
            value.clone()
        } else {
            let value = folded(value);
            if value.is_empty() || too_long(&value, FROM_MOST) {
                return Err(bad());
            }
            value
        };
        out.insert(field, Value::Array(vec![at.clone(), Value::Str(value)]));
    }
    if let Some(tags) = ruled.get("tags") {
        let Value::Array(tags) = tags else {
            return Err(bad());
        };
        if tags.len() > MAX_TAGS {
            return Err(bad());
        }
        let mut held = Vec::with_capacity(tags.len());
        for tag in tags {
            let Value::Array(tag) = tag else {
                return Err(bad());
            };
            let [name, at] = tag.as_slice() else {
                return Err(bad());
            };
            if !place(at) {
                return Err(bad());
            }
            let name = tag_name(Some(name)).map_err(|_| bad())?;
            held.push(Value::Array(vec![Value::Str(name), at.clone()]));
        }
        out.insert("tags", Value::Array(held));
    }
    Ok(out)
}

/// An export's row's "suggest", checked: false, or a date, a title and who it's from
pub fn suggest_from_export(value: &Value) -> Result<Value, LogicError> {
    let bad = || refused(SUGGEST_WORDS);
    if *value == Value::Bool(false) {
        return Ok(Value::Bool(false));
    }
    let Value::Object(given) = value else {
        return Err(bad());
    };
    if given
        .keys()
        .any(|k| !matches!(k.as_str(), "date" | "title" | "from"))
    {
        return Err(bad());
    }
    let mut out = Map::new();
    if let Some(date) = given.get("date") {
        let real =
            |d: &str| pycompat::date::Date::parse(d).is_some_and(|read| read.isoformat() == d);
        match date {
            // no day, which 0.4.2 keeps as it is given
            Value::Null => {
                out.insert("date", Value::Null);
            }
            Value::Str(date) if date.len() == 10 && real(date) => {
                out.insert("date", Value::Str(date.clone()));
            }
            _ => return Err(bad()),
        }
    }
    for (key, most) in [("title", TITLE_MOST), ("from", FROM_MOST)] {
        if let Some(text) = given.get(key) {
            let text = match text {
                Value::Str(text) => folded(text),
                _ => String::new(),
            };
            if text.is_empty() || too_long(&text, most) {
                return Err(bad());
            }
            out.insert(key, Value::Str(text));
        }
    }
    Ok(Value::Object(out))
}

/// One entry of an export's docCatalog, checked
pub fn from_export(entry: &Value) -> Result<Map, LogicError> {
    let Value::Object(entry) = entry else {
        return Err(refused(NOT_AN_OBJECT));
    };
    let key = match entry.get("key") {
        Some(Value::Str(key)) if !strip(key).is_empty() && !too_long(key, KEY_MAX) => key,
        _ => return Err(refused("its key isn't text of at most 4000 characters")),
    };
    let names = tag_names(entry, TAGS_MOST, TOO_MANY_TAGS)?;
    let mut change = Map::new();
    for field in FIELDS {
        if let Some(value) = entry.get(field)
            && field != "tags"
            && !(field == "filed" && *value == Value::Null)
        {
            change.insert(field, value.clone());
        }
    }
    let ruled = match entry.get("ruled") {
        None | Some(Value::Null) => Value::Null,
        Some(ruled) => Value::Object(ruled_from_export(ruled)?),
    };
    let mut body = clean(&Value::Object(change), &HashSet::new(), None)?;
    if let Some(suggest) = entry.get("suggest").filter(|s| **s != Value::Null) {
        body.insert("suggest", suggest_from_export(suggest)?);
    }
    let mut out = Map::new();
    out.insert("key", Value::Str(key.clone()));
    out.insert("body", Value::Object(body));
    out.insert("tags", Value::Array(names));
    out.insert("ruled", ruled);
    Ok(out)
}

/// One entry of an export's docTags, checked
pub fn tag_from_export(entry: &Value) -> Result<Map, LogicError> {
    let Value::Object(entry) = entry else {
        return Err(refused(NOT_AN_OBJECT));
    };
    let name = tag_name(entry.get("name"))?;
    let colour = match entry.get("colour") {
        Some(Value::Int(Int::Small(n))) if (0..COLOURS).contains(n) => *n,
        _ => return Err(refused("A tag's colour is one of the 12.")),
    };
    let mut out = Map::new();
    out.insert("name", Value::Str(name));
    out.insert("colour", Value::Int(Int::Small(colour)));
    Ok(out)
}
