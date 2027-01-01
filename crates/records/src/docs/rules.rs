//! The rules that file a document, as `server/docrules.py` has them: when the text or file name has some words, add
//! tags, set a Kind, set From. What a person set is never changed. No word is ever read as a pattern: a document's name
//! and text are made into words once, and each rule looks its own up among them.

use std::collections::{HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{Major, casefold, decimal, is_space, major};
use vault::lookup::SourceKeys;

use super::catalogue::{
    FROM_MOST, NO_TAG, TAGS_MOST as DOC_TAGS_MOST, folded, int_list, refused, tag_ids, tag_names,
    tags,
};
use super::held::{Work, equal, weight, whole};
use super::list::{Doc, kind_named, unaccented};
use crate::error::LogicError;
use crate::labs::names::truthy;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The most rules of a profile
pub const MOST: usize = 100;
pub const WORDS_MOST: usize = 20;
pub const CHARS_MOST: usize = 200;
/// The most tags a rule adds
pub const TAGS_MOST: usize = 20;
pub const LABEL_MOST: usize = 60;
/// The titles an Apply's dry run names
pub const NAMED_MOST: usize = 10;
const MATCHES: [&str; 3] = ["any", "all", "phrase"];
const PLACES: [&str; 3] = ["either", "text", "name"];

const NOTHING: &str = "There's nothing to change.";
const NO_RULE: &str = "That rule isn't one of this profile's.";
const KEY_WORDS: &str = "A rule can't make a document a key document: that's set one document at a time, with its legal kind.";
const TOO_MANY_TAGS: &str = "A rule adds at most 20 tags.";

/// The words of `text`, without case and accents: whole words of letters and digits
pub fn tokens(text: &str) -> Vec<String> {
    let folded = casefold(text);
    unaccented(&folded)
        .split(|c| !matches!(major(c), Major::L | Major::N))
        .filter(|word| !word.is_empty())
        .map(str::to_owned)
        .collect()
}

/// A value's words; none for what isn't text
fn words_of(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::Str(text)) => tokens(text),
        _ => Vec::new(),
    }
}

/// `" a b c "`, as a phrase is looked for
pub(super) fn joined(words: &[String]) -> String {
    format!(" {} ", words.join(" "))
}

/// One place's words
struct Words {
    set: HashSet<String>,
    joined: String,
}

impl Words {
    fn of(text: Option<&str>) -> Words {
        let words = text.map(tokens).unwrap_or_default();
        Words {
            joined: joined(&words),
            set: words.into_iter().collect(),
        }
    }
}

/// A document's name and text made into words once, for every rule
pub struct Prepared {
    name: Words,
    text: Words,
}

pub fn prepared(name: &str, text: Option<&str>, work: &mut Work) -> Result<Prepared, LogicError> {
    work.look(name.len())?;
    work.look(text.map_or(0, str::len))?;
    Ok(Prepared {
        name: Words::of(Some(name)),
        text: Words::of(text),
    })
}

/// A rule as it is run
pub struct Rule {
    pub id: i64,
    pub position: i64,
    pub body: Map,
    words: Vec<String>,
}

impl Rule {
    pub fn new(body: &Value, id: i64, position: i64) -> Rule {
        let body = match body {
            Value::Object(body) => body.clone(),
            _ => Map::new(),
        };
        let words = words_of(body.get("words"));
        Rule {
            id,
            position,
            body,
            words,
        }
    }

    /// Not turned off
    fn on(&self) -> bool {
        on(&self.body)
    }
}

fn on(body: &Map) -> bool {
    body.get("on") != Some(&Value::Bool(false))
}

/// The profile's rules, in the order they run
pub fn load(rows: &Rows) -> Vec<Rule> {
    let mut rules: Vec<Rule> = rows
        .doc_rules
        .iter()
        .map(|r| Rule::new(&r.body, r.id, r.position))
        .collect();
    rules.sort_by_key(|r| (r.position, r.id));
    rules
}

/// Whether the rule finds its words in the document: any or all of them in the name, the text or either, or its phrase
pub fn matches(rule: &Rule, doc: &Prepared, work: &mut Work) -> Result<bool, LogicError> {
    let text = |key: &str, absent: &'static str| match rule.body.get(key) {
        None => absent,
        Some(Value::Str(said)) => said.as_str(),
        Some(_) => "",
    };
    let places: &[&Words] = match text("field", "either") {
        "either" => &[&doc.name, &doc.text],
        "name" => &[&doc.name],
        "text" => &[&doc.text],
        _ => &[],
    };
    if rule.words.is_empty() || places.is_empty() {
        return Ok(false);
    }
    let how = text("match", "");
    if how == "phrase" {
        let needle = joined(&rule.words);
        for place in places {
            work.look(needle.len() + place.joined.len())?;
            if place.joined.contains(&needle) {
                return Ok(true);
            }
        }
        return Ok(false);
    }
    work.look(rule.words.iter().map(String::len).sum())?;
    let hit = |word: &String| places.iter().any(|p| p.set.contains(word));
    Ok(match how {
        "any" => rule.words.iter().any(hit),
        "all" => rule.words.iter().all(hit),
        _ => false,
    })
}

/// A rule's body: `was` with `change`'s fields checked and made. `tags`: the profile's; `named`: tags the rule adds by
/// name, counted as tags it has.
pub fn check(
    change: &Value,
    tags: &HashSet<i64>,
    was: Option<&Map>,
    named: usize,
) -> Result<Map, LogicError> {
    let Value::Object(change) = change else {
        return Err(refused(NOTHING));
    };
    let mut out = match was.filter(|was| !was.is_empty()) {
        Some(was) => was.clone(),
        None => {
            let mut new = Map::new();
            new.insert("match", Value::Str("any".to_owned()));
            new.insert("field", Value::Str("either".to_owned()));
            new.insert("on", Value::Bool(true));
            new
        }
    };
    for key in ["match", "field", "words", "tags", "kind", "from", "on"] {
        let Some(given) = change.get(key) else {
            continue;
        };
        let value = match (key, given) {
            ("match", Value::Str(v)) if MATCHES.contains(&v.as_str()) => Value::Str(v.clone()),
            ("match", _) => {
                return Err(refused(
                    "A rule looks for any of its words, all of them, or a phrase.",
                ));
            }
            ("field", Value::Str(v)) if PLACES.contains(&v.as_str()) => Value::Str(v.clone()),
            ("field", _) => {
                return Err(refused("A rule looks in the text, the file name, or both."));
            }
            ("words", v) => {
                let words = match v {
                    Value::Str(v) => folded(v),
                    _ => String::new(),
                };
                if words.chars().nth(CHARS_MOST).is_some() {
                    return Err(refused("A rule's words are at most 200 characters."));
                }
                Value::Str(words)
            }
            ("tags", Value::Null) => Value::Array(Vec::new()),
            ("tags", v) => {
                let ids = tag_ids(v, NO_TAG)?;
                if ids.len() > TAGS_MOST {
                    return Err(refused(TOO_MANY_TAGS));
                }
                if !ids.iter().all(|id| tags.contains(id)) {
                    return Err(refused(NO_TAG));
                }
                int_list(&ids)
            }
            ("kind", Value::Null) => Value::Str(String::new()),
            ("kind", Value::Str(v)) if v.is_empty() => Value::Str(String::new()),
            ("kind", Value::Str(v)) if v == "key" => return Err(refused(KEY_WORDS)),
            ("kind", Value::Str(v)) if kind_named(v).is_some() => Value::Str(v.clone()),
            ("kind", _) => return Err(refused("A document's Kind is one of the list.")),
            ("from", v) => {
                let from = match v {
                    Value::Null => Some(String::new()),
                    Value::Str(v) => Some(folded(v)),
                    _ => None,
                };
                match from.filter(|f| f.chars().nth(FROM_MOST).is_none()) {
                    Some(from) => Value::Str(from),
                    None => return Err(refused("From is at most 200 characters.")),
                }
            }
            (_, Value::Bool(v)) => Value::Bool(*v),
            _ => return Err(refused("On is yes or no.")),
        };
        let empty = match &value {
            Value::Str(s) => s.is_empty(),
            Value::Array(items) => items.is_empty(),
            _ => false,
        };
        if empty {
            out.remove(key);
        } else {
            out.insert(key, value);
        }
    }
    let words: HashSet<String> = words_of(out.get("words")).into_iter().collect();
    if words.is_empty() {
        return Err(refused("Type at least one word for the rule to look for."));
    }
    let phrase = matches!(out.get("match"), Some(Value::Str(m)) if m == "phrase");
    if !phrase && words.len() > WORDS_MOST {
        return Err(refused("A rule looks for at most 20 words."));
    }
    let sets = |key: &str| out.get(key).is_some_and(truthy);
    if !(sets("tags") || named > 0 || sets("kind") || sets("from")) {
        return Err(refused("A rule adds a tag, or sets a Kind or From."));
    }
    Ok(out)
}

/// What a rule is called where it's named: its words, cut with "…"
pub fn label(body: &Map) -> String {
    let words = match body.get("words") {
        Some(Value::Str(words)) => words.as_str(),
        _ => "",
    };
    if words.chars().nth(LABEL_MOST).is_none() {
        return words.to_owned();
    }
    let cut: String = words.chars().take(LABEL_MOST - 1).collect();
    format!("{}…", cut.trim_end_matches(is_space))
}

// ---------------------------------------------------------------- what a rule may set

/// A Kind's or From's entry of "ruled": the rule's id (None for one past an `i64`, no rule's) and the value it set
pub(super) fn held(entry: &Value) -> Option<(Option<i64>, &Value)> {
    match entry {
        Value::Array(entry) => match entry.as_slice() {
            [Value::Int(id), value, ..] => {
                let id = match id {
                    Int::Small(n) => Some(*n),
                    Int::Big(_) => None,
                };
                Some((id, value))
            }
            _ => None,
        },
        _ => None,
    }
}

/// The rule of a ruled tag's entry: an id, or Apply's `[id, stamp]`
pub(super) fn rule_of(entry: &Value) -> Option<i64> {
    let id = match entry {
        Value::Array(items) => items.first()?,
        other => other,
    };
    match id {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// A tag's id as "ruled" names it, in whatever digits
pub(super) fn digits(text: &str) -> Option<i64> {
    let mut out: i64 = 0;
    for c in text.chars() {
        out = out.checked_mul(10)?.checked_add(i64::from(decimal(c)?))?;
    }
    (!text.is_empty()).then_some(out)
}

fn object<'a>(map: &'a Map, key: &str) -> Option<&'a Map> {
    match map.get(key) {
        Some(Value::Object(inner)) => Some(inner),
        _ => None,
    }
}

fn ids_held(body: &Map) -> HashSet<i64> {
    match body.get("tags") {
        Some(Value::Array(tags)) => tags.iter().filter_map(whole).collect(),
        _ => HashSet::new(),
    }
}

/// What the records serve as a document's "ruled": only of the profile's rules, only values still the rule's
pub fn served_ruled(body: &Map, live: &HashSet<i64>, known: &HashSet<i64>) -> Option<Map> {
    let ruled = object(body, "ruled")?;
    let int = |n: i64| Value::Int(Int::Small(n));
    let mut out = Map::new();
    for field in ["kind", "from"] {
        if let Some((Some(rule), value)) = ruled.get(field).and_then(held)
            && live.contains(&rule)
            && equal(body.get(field).unwrap_or(&Value::Null), value)
        {
            out.insert(field, int(rule));
        }
    }
    let have = ids_held(body);
    let mut tags = Map::new();
    for (tag, entry) in object(ruled, "tags").into_iter().flat_map(Map::iter) {
        if let Some(rule) = rule_of(entry)
            && live.contains(&rule)
            && let Some(id) = digits(tag)
            && have.contains(&id)
            && known.contains(&id)
        {
            tags.insert(tag.as_str().to_owned(), int(rule));
        }
    }
    if !tags.is_empty() {
        out.insert("tags", Value::Object(tags));
    }
    Some(out).filter(|out| !out.is_empty())
}

/// How a run knows which rules match
#[derive(Clone, Copy)]
pub enum Matched<'a> {
    /// By looking in the document's words
    Doc(&'a Prepared),
    /// An Apply's: the rules found to match before
    Found(&'a HashSet<i64>),
}

/// What a run did
#[derive(Default)]
pub struct Did {
    pub kind: bool,
    pub from: bool,
    /// The tags added
    pub tags: Vec<i64>,
}

impl Did {
    pub fn anything(&self) -> bool {
        self.kind || self.from || !self.tags.is_empty()
    }
}

/// The catalogue body `body` as the rules leave it, run in order on the document, and what they did. Each rule that is
/// on (`only`: just that one, on or off) and matches adds its tags and sets its Kind and From where it may. `rules` are
/// in [`load`]'s order.
pub fn run(
    rules: &[Rule],
    body: &Map,
    doc: Matched<'_>,
    known: &HashSet<i64>,
    only: Option<i64>,
    work: &mut Work,
) -> Result<(Map, Did), LogicError> {
    work.copy(body.iter().map(|(k, v)| k.len() + weight(v)).sum())?;
    let mut out = body.clone();
    let mut ruled = object(&out, "ruled").cloned().unwrap_or_default();
    let mut held_tags = object(&ruled, "tags").cloned().unwrap_or_default();
    let places: HashMap<i64, i64> = rules.iter().map(|r| (r.id, r.position)).collect();
    let inbox = out.get("filed") == Some(&Value::Bool(false));
    let mut did = Did::default();
    let (mut kind_set, mut from_set) = (false, false);
    let mut tags = match out.get("tags") {
        Some(Value::Array(tags)) => tags.clone(),
        _ => Vec::new(),
    };
    let mut have: HashSet<i64> = tags.iter().filter_map(whole).collect();
    let mut added = false;
    for rule in rules {
        if !only.map_or_else(|| rule.on(), |only| rule.id == only) {
            continue;
        }
        let found = match doc {
            Matched::Doc(doc) => matches(rule, doc, work)?,
            Matched::Found(found) => found.contains(&rule.id),
        };
        if !found {
            continue;
        }
        for (field, set, done) in [
            ("kind", &mut kind_set, &mut did.kind),
            ("from", &mut from_set, &mut did.from),
        ] {
            let Some(value) = rule.body.get(field).filter(|v| truthy(v)) else {
                continue;
            };
            if *set {
                continue;
            }
            // an appeal's letter stays an Appeal, in the Inbox too, unless a rule set it
            if field == "kind" {
                let is = |k: &str| matches!(out.get("kind"), Some(Value::Str(s)) if s == k);
                let by_rule = ruled
                    .get("kind")
                    .and_then(held)
                    .is_some_and(|(_, v)| matches!(v, Value::Str(s) if s == "appeal"));
                if is("key") || is("appeal") && !by_rule {
                    continue;
                }
            }
            let holder = ruled.get(field).and_then(held);
            // an earlier rule's
            if let Some((Some(id), _)) = holder
                && places
                    .get(&id)
                    .is_some_and(|&p| (p, id) < (rule.position, rule.id))
            {
                continue;
            }
            // nothing in the Inbox is a person's: every change a person makes files it
            let free = inbox
                || match holder {
                    Some((_, theirs)) => equal(out.get(field).unwrap_or(&Value::Null), theirs),
                    None => !out.contains_key(field),
                };
            if !free {
                continue;
            }
            *set = true;
            if !equal(out.get(field).unwrap_or(&Value::Null), value) {
                let value = value.clone();
                out.insert(field, value.clone());
                let entry = vec![Value::Int(Int::Small(rule.id)), value];
                ruled.insert(field, Value::Array(entry));
                *done = true;
            }
        }
        let adds = match rule.body.get("tags") {
            Some(Value::Array(adds)) => adds.as_slice(),
            _ => &[],
        };
        for tag in adds {
            let Some(id) = whole(tag) else { continue };
            let name = py_str(tag);
            if known.contains(&id)
                && !have.contains(&id)
                && !held_tags.contains_key(&name)
                && tags.len() < DOC_TAGS_MOST
            {
                tags.push(tag.clone());
                have.insert(id);
                held_tags.insert(name, Value::Int(Int::Small(rule.id)));
                did.tags.push(id);
                added = true;
            }
        }
        // "tags" takes its place among the keys when a rule first leaves the document with some
        if !tags.is_empty() && !out.contains_key("tags") {
            out.insert("tags", Value::Null);
        }
    }
    if added {
        out.insert("tags", Value::Array(tags));
    }
    if !held_tags.is_empty() {
        ruled.insert("tags", Value::Object(held_tags));
    }
    if !ruled.is_empty() {
        out.insert("ruled", Value::Object(ruled));
    }
    Ok((out, did))
}

// ---------------------------------------------------------------- a profile's rules, as served

/// What the records serve as docRules
pub fn brief(rows: &Rows) -> Vec<Map> {
    load(rows)
        .iter()
        .map(|rule| {
            let mut out = Map::new();
            out.insert("id", Value::Int(Int::Small(rule.id)));
            out.insert("label", Value::Str(label(&rule.body)));
            out.insert("on", Value::Bool(rule.on()));
            out
        })
        .collect()
}

/// The profile's rules as `GET …/doc-rules` lists them
pub fn listing(rows: &Rows) -> Vec<Map> {
    let known: HashSet<i64> = rows.doc_tags.iter().map(|t| t.id).collect();
    load(rows)
        .iter()
        .map(|rule| {
            let body = &rule.body;
            let or = |key: &str, absent: &str| {
                let held = body.get(key).cloned();
                held.unwrap_or_else(|| Value::Str(absent.to_owned()))
            };
            let words = body.get("words").filter(|w| truthy(w)).cloned();
            let mut out = Map::new();
            out.insert("id", Value::Int(Int::Small(rule.id)));
            out.insert("label", Value::Str(label(body)));
            out.insert("match", or("match", "any"));
            out.insert("field", or("field", "either"));
            out.insert("words", words.unwrap_or_else(|| Value::Str(String::new())));
            let held = match body.get("tags") {
                Some(Value::Array(tags)) => tags
                    .iter()
                    .filter(|t| whole(t).is_some_and(|t| known.contains(&t)))
                    .cloned()
                    .collect(),
                _ => Vec::new(),
            };
            out.insert("tags", Value::Array(held));
            for key in ["kind", "from"] {
                if let Some(value) = body.get(key).filter(|v| truthy(v)) {
                    out.insert(key, value.clone());
                }
            }
            out.insert("on", Value::Bool(on(body)));
            out
        })
        .collect()
}

// ---------------------------------------------------------------- Apply to existing documents

/// What one rule finds among the documents the records list
#[derive(Default)]
pub struct Matching {
    /// The key of each document it matches, each row once
    pub keys: Vec<String>,
    /// Each one's title
    pub titles: Vec<String>,
}

/// Each found document's text
fn found_text(rows: &Rows) -> HashMap<&str, &str> {
    rows.document_text
        .iter()
        .filter(|t| &*t.state == "found")
        .map(|t| (&*t.doc_id, t.body.as_deref().unwrap_or_default()))
        .collect()
}

/// The profile's rule `rule` run on every document the records list, each by its first record. `keys`: the catalogue's.
pub fn matching(
    rows: &Rows,
    rule: i64,
    listed: &IndexMap<Box<str>, Doc>,
    keys: &IndexMap<Box<str>, String>,
    ctx: &Ctx<'_>,
    work: &mut Work,
) -> Result<Matching, LogicError> {
    let row = rows
        .doc_rules
        .iter()
        .find(|r| r.id == rule)
        .ok_or_else(|| refused(NO_RULE))?;
    let rule = Rule::new(&row.body, row.id, row.position);
    let hashes = SourceKeys::from(ctx.pepper);
    let texts = found_text(rows);
    let mut seen = HashSet::new();
    let mut out = Matching::default();
    for (doc, entry) in listed {
        let Some(key) = keys.get(doc) else { continue };
        let Some(hash) = hashes.search(key) else {
            continue;
        };
        if !seen.insert(hash) {
            continue;
        }
        let title = entry.title.as_deref().unwrap_or_default();
        let words = prepared(title, texts.get(&**doc).copied(), work)?;
        if matches(&rule, &words, work)? {
            out.keys.push(key.clone());
            let title = if title.is_empty() { "Document" } else { title };
            out.titles.push(title.to_owned());
        }
    }
    Ok(out)
}

/// A row an Apply would change
pub struct Change {
    pub key: String,
    /// The title the confirm names it by
    pub title: String,
    /// There is a row already
    pub existed: bool,
    pub was: Map,
    pub now: Map,
    pub did: Did,
}

/// What an Apply of the rule `rule` would change in the rows of the documents it matches
pub fn changes(
    rows: &Rows,
    rule: i64,
    found: &Matching,
    ctx: &Ctx<'_>,
    work: &mut Work,
) -> Result<Vec<Change>, LogicError> {
    let rules = load(rows);
    let known: HashSet<i64> = tags(rows).iter().map(|t| t.id).collect();
    let have: HashMap<&str, &Value> = rows
        .doc_catalog
        .iter()
        .map(|r| (&*r.key_hash, &r.body))
        .collect();
    let hashes = SourceKeys::from(ctx.pepper);
    let matched = HashSet::from([rule]);
    let mut out = Vec::new();
    for (key, title) in found.keys.iter().zip(&found.titles) {
        let Some(hash) = hashes.search(key) else {
            continue;
        };
        let row = have.get(hash.as_str());
        let was = match row {
            Some(Value::Object(was)) => was.clone(),
            _ => Map::new(),
        };
        let doc = Matched::Found(&matched);
        let (now, did) = run(&rules, &was, doc, &known, Some(rule), work)?;
        if did.anything() {
            out.push(Change {
                key: key.clone(),
                title: title.clone(),
                existed: row.is_some(),
                was,
                now,
                did,
            });
        }
    }
    Ok(out)
}

/// An Apply's dry run: how many documents it would change, and of them how many it would tag, set the Kind of and set
/// From on; `named`: with the titles of the first of them
pub fn would(changes: &[Change], named: bool) -> Map {
    let count = |of: fn(&Did) -> bool| {
        let n = changes.iter().filter(|c| of(&c.did)).count();
        Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
    };
    let mut would = Map::new();
    would.insert("docs", count(|_| true));
    would.insert("tags", count(|d| !d.tags.is_empty()));
    would.insert("kind", count(|d| d.kind));
    would.insert("from", count(|d| d.from));
    let mut out = Map::new();
    out.insert("would", Value::Object(would));
    if named {
        let titles = changes.iter().take(NAMED_MOST);
        let titles = titles.map(|c| Value::Str(c.title.clone())).collect();
        out.insert("titles", Value::Array(titles));
    }
    out
}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docRules, and each rule's place in it, from 1. A rule left with nothing to do is left out.
pub fn for_export(rows: &Rows) -> (Vec<Map>, HashMap<i64, usize>) {
    let tags = tags(rows);
    let names: HashMap<i64, &str> = tags.iter().map(|t| (t.id, &*t.name)).collect();
    let mut out = Vec::new();
    let mut places = HashMap::new();
    for rule in load(rows) {
        let body = &rule.body;
        let held: Vec<Value> = match body.get("tags") {
            Some(Value::Array(ids)) => ids
                .iter()
                .filter_map(|t| names.get(&whole(t)?))
                .map(|name| Value::Str((*name).to_owned()))
                .collect(),
            _ => Vec::new(),
        };
        let sets = |key: &str| body.get(key).filter(|v| truthy(v));
        if held.is_empty() && sets("kind").is_none() && sets("from").is_none() {
            continue;
        }
        let or = |key: &str, absent: &str| {
            let held = body.get(key).cloned();
            held.unwrap_or_else(|| Value::Str(absent.to_owned()))
        };
        let words = body.get("words").filter(|w| truthy(w)).cloned();
        let mut entry = Map::new();
        entry.insert("match", or("match", "any"));
        entry.insert("field", or("field", "either"));
        entry.insert("words", words.unwrap_or_else(|| Value::Str(String::new())));
        entry.insert("tags", Value::Array(held));
        for key in ["kind", "from"] {
            if let Some(value) = sets(key) {
                entry.insert(key, value.clone());
            }
        }
        entry.insert("on", Value::Bool(rule.on()));
        out.push(entry);
        places.insert(rule.id, out.len());
    }
    (out, places)
}

/// One entry of an export's docRules, checked
pub fn from_export(entry: &Value) -> Result<Map, LogicError> {
    let Value::Object(entry) = entry else {
        return Err(refused("it isn't an object"));
    };
    let names = tag_names(entry, TAGS_MOST, TOO_MANY_TAGS)?;
    let mut change = Map::new();
    for key in ["match", "field", "words", "kind", "from", "on"] {
        if let Some(value) = entry.get(key) {
            change.insert(key, value.clone());
        }
    }
    let body = check(&Value::Object(change), &HashSet::new(), None, names.len())?;
    let mut out = Map::new();
    out.insert("body", Value::Object(body));
    out.insert("tags", Value::Array(names));
    Ok(out)
}
