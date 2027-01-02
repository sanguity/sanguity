//! An own export's documents loaded back

use std::collections::hash_map::Entry;
use std::collections::{HashMap, HashSet};

use pycompat::json::{Int, Object, Value};
use pycompat::text::casefold;
use records::docs::catalogue::{self as entry, KEY_DOCS_MOST, MAX_TAGS};
use records::docs::links::{PROFILE_LINKS_MOST, from_export};
use records::error::{LogicError, Refusal};
use store::rows::ProfileId;
use store::tx::Write;

use super::{TOO_MANY_KEYS, counted, int, is_key, key_hash, keys, put, refusal, rows, said};
use crate::call::Call;
use crate::desk::Desk;
use crate::docs::{links, tags};
use crate::done::{ActionError, Kind, Said};
use crate::settings;

/// What an export says of the documents, each entry checked: before the load, which takes nothing else
#[derive(Default)]
pub(crate) struct Brought {
    entries: Vec<Object>,
    tags: Vec<Object>,
    links: Vec<Object>,
    /// The tags its document rules name
    ruled: Vec<String>,
}

/// The profile's tags as a load goes on: each one's number, by its name with capitals ignored
#[derive(Default)]
pub(crate) struct Tags {
    numbers: HashMap<String, i64>,
    made: i64,
}

impl Tags {
    /// The number of the tag of this name
    pub(crate) fn number(&self, name: &str) -> Option<i64> {
        self.numbers.get(&casefold(name)).copied()
    }

    fn add(
        &mut self,
        w: &Write<'_>,
        (c, p): (&Call<'_>, ProfileId),
        name: &str,
        colour: i64,
    ) -> Result<(), ActionError> {
        if let Entry::Vacant(new) = self.numbers.entry(casefold(name)) {
            new.insert(tags::insert(w, c, p, name, colour, None)?.id);
            self.made += 1;
        }
        Ok(())
    }
}

fn part<'a>(data: &'a Object, key: &str) -> Result<&'a [Value], ActionError> {
    match data.get(key) {
        None | Some(Value::Null) => Ok(&[]),
        Some(Value::Array(items)) => Ok(items),
        Some(_) => {
            let words = format!("The export's {key} isn't a list, so it can't be loaded.");
            Err(Said::new(Kind::Wrong, words).into())
        }
    }
}

fn thousands(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (at, c) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// The word at `key`
fn word<'a>(map: &'a Object, key: &str) -> &'a str {
    match map.get(key) {
        Some(Value::Str(said)) => said,
        _ => "",
    }
}

fn listed_at<'a>(map: &'a Object, key: &str) -> &'a [Value] {
    match map.get(key) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// The names in a list of them
fn names_in(list: &[Value]) -> impl Iterator<Item = &str> {
    list.iter().filter_map(|name| match name {
        Value::Str(name) => Some(name.as_str()),
        _ => None,
    })
}

impl Brought {
    /// The documents' parts of an export's `data.json`, or why it can't be loaded. `rules`: the tags its document rules
    /// name, which count among those the load makes
    pub(crate) fn check(data: &Object, rules: &[&str]) -> Result<Brought, ActionError> {
        type Check = fn(&Value) -> Result<Object, LogicError>;
        let read = |key: &str, what: &str, check: Check| {
            let items = part(data, key)?.iter().enumerate();
            let read = items.map(|(at, item)| {
                check(item).map_err(|error| match error {
                    LogicError::Refused(Refusal(why)) => {
                        let why = why.trim_end_matches('.');
                        let words =
                            format!("The export's {what} {} can't be loaded: {why}.", at + 1);
                        Said::new(Kind::Wrong, words).into()
                    }
                    other => ActionError::from(other),
                })
            });
            read.collect::<Result<Vec<_>, _>>()
        };
        let out = Brought {
            entries: read("docCatalog", "document catalogue entry", entry::from_export)?,
            tags: read("docTags", "document tag", entry::tag_from_export)?,
            links: read("docLinks", "document link", from_export)?,
            ruled: rules.iter().map(|&name| name.to_owned()).collect(),
        };
        let body = |x: &Object| matches!(x.get("body"), Some(Value::Object(body)) if is_key(body));
        let keys = out.entries.iter().filter(|x| body(x)).count();
        let mut names: HashSet<String> =
            out.tags.iter().map(|t| casefold(word(t, "name"))).collect();
        for x in &out.entries {
            names.extend(names_in(listed_at(x, "tags")).map(casefold));
        }
        names.extend(rules.iter().map(|name| casefold(name)));
        for (n, most, what) in [
            (keys, KEY_DOCS_MOST, "key documents"),
            (names.len(), MAX_TAGS, "document tags"),
            (out.links.len(), PROFILE_LINKS_MOST, "document links"),
        ] {
            if n > most {
                let words = format!(
                    "The export has {} {what}, and a profile keeps at most {} {what}. Remove some in the profile it came from, then export it again.",
                    thousands(n),
                    thousands(most)
                );
                return Err(Said::new(Kind::Wrong, words).into());
            }
        }
        Ok(out)
    }
}

/// An entry's "ruled" as a row keeps it: each rule by its number here, 0 for one that didn't come, and each tag by its
fn ruled(said: &Value, places: &HashMap<i64, i64>, tags: &Tags) -> Object {
    let rule = |place: Option<&Value>| {
        let id = match place {
            Some(Value::Int(Int::Small(place))) => places.get(place).copied(),
            _ => None,
        };
        int(id.unwrap_or_default())
    };
    let mut out = Object::new();
    let Value::Object(said) = said else {
        return out;
    };
    for field in ["kind", "from"] {
        if let Some(Value::Array(held)) = said.get(field) {
            let value = held.get(1).cloned().unwrap_or(Value::Null);
            out.insert(field, Value::Array(vec![rule(held.first()), value]));
        }
    }
    let mut held = Object::new();
    for pair in listed_at(said, "tags") {
        if let Value::Array(pair) = pair
            && let Some(Value::Str(name)) = pair.first()
            && let Some(tag) = tags.number(name)
        {
            held.insert(tag.to_string(), rule(pair.get(1)));
        }
    }
    if !held.is_empty() {
        out.insert("tags", Value::Object(held));
    }
    out
}

/// The export's tags made, those the profile has by name left as they are: the listed ones in their colours, then those
/// only a document rule names. Before the rules are loaded, which name them by number, and the rules before [`load_back`]
pub(crate) fn tags_back(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<Tags, ActionError> {
    let mut out = Tags::default();
    if brought.entries.is_empty() && brought.tags.is_empty() && brought.ruled.is_empty() {
        return Ok(out);
    }
    for tag in tags::held(w, p)? {
        out.numbers.insert(casefold(&tag.name), tag.id);
    }
    for tag in &brought.tags {
        let colour = entry::tag_colour(tag.get("colour")).map_err(refusal)?;
        out.add(w, (c, p), word(tag, "name"), colour)?;
    }
    for name in &brought.ruled {
        out.add(w, (c, p), name, 0)?;
    }
    Ok(out)
}

/// The load of an own export that its documents are part of
pub(crate) struct Load<'a> {
    pub d: &'a Desk,
    pub c: &'a Call<'a>,
    pub p: ProfileId,
    /// The number here of each of its document rules, by its place in the export
    pub rules: &'a HashMap<i64, i64>,
    /// The row here of the record a link names by its type (one of `REC_TYPES`) and its number in the export
    pub ids: &'a dyn Fn(&str, i64) -> Option<i64>,
}

/// How much of each part a load put back, and how much was here already, by the names 0.4.2 counts them under
pub(crate) type Counted = [(&'static str, i64); 5];

/// What an own export says of the documents put back, in the load's own transaction and after every part its links name:
/// `have` is [`tags_back`]'s; the tags only an entry names are made, then the entries by their keys, one the profile has
/// left as it is and counted as here, then the links, a record's own number through the load's map. The key documents an
/// older export kept in its settings are rows before this, as its settings are saved first; last, any the setting held
/// already
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &Load<'_>,
    brought: &Brought,
    mut have: Tags,
) -> Result<Counted, ActionError> {
    let (d, c, p) = (b.d, b.c, b.p);
    let (mut entries, mut here) = (0, 0);
    if !brought.entries.is_empty() {
        for x in &brought.entries {
            for name in names_in(listed_at(x, "tags")) {
                have.add(w, (c, p), name, 0)?;
            }
        }
        let now = rows(w, p)?;
        let held = now.iter().filter(|row| is_key(&row.body)).count();
        let mut seen: HashSet<String> = now.into_iter().map(|row| row.hash).collect();
        let hashes = keys(d, c);
        let mut new = Vec::new();
        for x in &brought.entries {
            let of = match x.get("body") {
                Some(Value::Object(body)) => body.clone(),
                _ => Object::new(),
            };
            let named = listed_at(x, "tags");
            let ruled = ruled(x.get("ruled").unwrap_or(&Value::Null), b.rules, &have);
            // an entry that says nothing makes no row
            let says = matches!(x.get("ruled"), Some(Value::Object(ruled)) if !ruled.is_empty());
            if of.is_empty() && named.is_empty() && !says {
                continue;
            }
            let key = word(x, "key");
            let hash = key_hash(&hashes, key)?;
            if !seen.insert(hash.clone()) {
                here += 1;
                continue;
            }
            let mut body = of;
            let mut ids: Vec<i64> = Vec::new();
            for name in names_in(named) {
                if let Some(id) = have.number(name)
                    && !ids.contains(&id)
                {
                    ids.push(id);
                }
            }
            if !ids.is_empty() {
                body.insert("tags", Value::Array(ids.into_iter().map(int).collect()));
            }
            if !ruled.is_empty() {
                body.insert("ruled", Value::Object(ruled));
            }
            new.push((hash, key, body));
        }
        let more = new.iter().filter(|(_, _, body)| is_key(body)).count();
        if !new.is_empty() && held + more > KEY_DOCS_MOST {
            return Err(said(Kind::Wrong, TOO_MANY_KEYS));
        }
        entries = counted(new.len());
        for (hash, key, body) in new {
            put(w, c, p, (&hash, key), body, None)?;
        }
    }
    let links = links::load_back(w, b, &brought.links)?;
    settings::move_marks(d, w, c, p)?;
    Ok([
        ("docCatalog", entries),
        ("docTags", have.made),
        ("docLinks", links.added),
        ("docLinks_dropped", links.dropped),
        ("here", here + links.here),
    ])
}
