//! Family history: the records' relatives and the profile's own entries, as `server/family.py` puts them together

use std::collections::{HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{self, Int, Style, Value, py_str};
use pycompat::text::{first, join_words, lower, strip};
use sha2::{Digest, Sha256};

use super::journal::{Copies, body_of, int, stamp};
use crate::calc::units::{text_of, truthy};
use crate::error::{Limit, LogicError};
use crate::snapshot::records::{Imported, Map};
use crate::snapshot::rows::Rows;

/// The fields a person gives of a relative
const OWN_FIELDS: [&str; 6] = [
    "relation",
    "name",
    "conditions",
    "deceased",
    "deathAge",
    "note",
];

/// The records' entries not hidden with the profile's own, and those hidden
#[derive(Default)]
pub struct Family {
    pub shown: Vec<Value>,
    pub hidden: Vec<Value>,
    /// What an own entry or a shown relative holds that no row of a summary says, counted by [`assembled`]
    pub passed: u64,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Family {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Family")
    }
}

/// The profile's own entries and hidings, oldest first. `rev` gives a row's version by its number.
pub fn listing(rows: &Rows, rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    let item = |r: &crate::snapshot::rows::FamilyEntryRow| {
        let mut body = body_of(&r.body, "note");
        let own = truthy(body.get("own"));
        body.remove("id");
        let mut out = Map::with_capacity(body.len() + 8);
        out.insert("id", int(r.id));
        for (key, value) in body {
            out.insert(key, value);
        }
        out.insert("own", Value::Bool(own));
        let changed_by = r.changed_name.as_deref();
        stamp(&mut out, &r.created_name, r.created, r.changed, changed_by);
        out.insert("rev", Value::Str(rev(r.id)));
        Value::Object(out)
    };
    rows.family_entries.iter().map(item).collect()
}

/// `x.get(key)`, an empty one and none as ""
fn said(x: &Map, key: &str) -> String {
    text_of(x.get(key))
}

/// A list of conditions, from what is held in its place: anything that is no list is left out, except that in the
/// person's own rows a text is a condition's name and an object one condition (a record's are made so as it is read)
fn conditions_read(x: &mut Map) {
    let list = match x.get("conditions") {
        None | Some(Value::Array(_)) => return,
        Some(Value::Str(name)) if !strip(name).is_empty() => {
            let mut condition = Map::new();
            condition.insert("name", Value::Str(name.clone()));
            Some(Value::Object(condition))
        }
        Some(one @ Value::Object(_)) => Some(one.clone()),
        _ => None,
    };
    match list {
        Some(one) => {
            x.insert("conditions", Value::Array(vec![one]));
        }
        None => {
            x.remove("conditions");
        }
    }
}

/// An entry's conditions that are objects
fn conditions(x: &Map) -> impl Iterator<Item = &Map> {
    let list = match x.get("conditions") {
        Some(Value::Array(list)) => list.as_slice(),
        _ => &[],
    };
    list.iter().filter_map(|c| match c {
        Value::Object(c) => Some(c),
        _ => None,
    })
}

/// An entry of the records' key: its source key, else a hash of what it says
pub fn entry_key(entry: &Map) -> String {
    if let Some(Value::Str(key)) = entry.get("key")
        && !strip(key).is_empty()
    {
        return key.clone();
    }
    let mut says = entry.clone();
    says.remove("ver");
    says.remove("imp");
    let style = Style {
        ascii: false,
        sort_keys: true,
        compact: false,
    };
    let hash = Sha256::digest(json::write(&Value::Object(says), style).as_bytes());
    let hash: String = hash.iter().take(8).map(|b| format!("{b:02x}")).collect();
    format!("c:{hash}")
}

/// The relative an entry is of, to group by: its relation and name, and which of several with no name it is
fn relative(x: &Map) -> (String, String, String) {
    let words = |key| lower(&join_words(&said(x, key)));
    (words("relation"), words("name"), said(x, "apart"))
}

/// The relatives there's one of, so that two entries with no name are of the same one
fn only_one(relation: &str) -> bool {
    let parent = ["natural ", "biological ", "birth "]
        .iter()
        .find_map(|kind| relation.strip_prefix(kind))
        .unwrap_or(relation);
    matches!(parent, "mother" | "father")
        || ["maternal grand", "paternal grand"]
            .iter()
            .any(|side| matches!(relation.strip_prefix(side), Some("mother" | "father")))
}

/// What an entry says of its relative, as text to compare
fn facts(relation: &str, x: &Map) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    let write = |v: Value| json::write(&v, style);
    let get = |map: &Map, key: &str| map.get(key).cloned().unwrap_or(Value::Null);
    let mut each: Vec<String> = conditions(x)
        .map(|c| {
            let death = Value::Bool(truthy(c.get("death")));
            write(Value::Array(vec![get(c, "name"), get(c, "onset"), death]))
        })
        .collect();
    each.sort();
    let all = Value::Array(vec![
        Value::Str(relation.to_owned()),
        get(x, "deceased"),
        get(x, "deathAge"),
        Value::Array(each.into_iter().map(Value::Str).collect()),
    ]);
    lower(&write(all))
}

/// `a == b` as Python has it of single values
fn equal(a: &Value, b: &Value) -> bool {
    let number = |v: &Value| match v {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    };
    match (number(a), number(b)) {
        (Some(a), Some(b)) => a.total_cmp(&b).is_eq(),
        _ => a == b,
    }
}

/// Whether entry `a` says nothing that tells its relative apart from `b`'s: its conditions all `b`'s too, and neither
/// living where the other died, nor dead at another age
fn fits(a: &Map, b: &Map) -> bool {
    let low = |c: &Map, key| lower(strip(&said(c, key)));
    let mut names = HashSet::new();
    let mut with_onsets = HashSet::new();
    for c in conditions(b) {
        names.insert(low(c, "name"));
        with_onsets.insert((low(c, "name"), low(c, "onset")));
    }
    let told = |x: &'_ Map, key: &str| match x.get(key) {
        None | Some(Value::Null) => None,
        Some(Value::Str(s)) if s.is_empty() => None,
        Some(v) => Some(v.clone()),
    };
    conditions(a).all(|c| {
        let (name, onset) = (low(c, "name"), low(c, "onset"));
        if onset.is_empty() {
            names.contains(&name)
        } else {
            with_onsets.contains(&(name, onset))
        }
    }) && ["deceased", "deathAge"]
        .iter()
        .all(|key| match (told(a, key), told(b, key)) {
            (Some(a), Some(b)) => equal(&a, &b),
            _ => true,
        })
}

/// The entries, each of a relative with no name there can be several of with "apart": the key of the first entry of
/// that same one
fn apart(entries: Vec<Map>) -> Result<Vec<Map>, LogicError> {
    let mut copies = Copies::new();
    let mut out: Vec<Map> = Vec::with_capacity(entries.len());
    let mut first_of: HashMap<(String, usize), String> = HashMap::new();
    let mut seen: HashMap<(String, (String, String)), usize> = HashMap::new();
    // each relation's people, by their "apart": the places of their entries, and their sources
    type People = IndexMap<String, (Vec<usize>, HashSet<(String, String)>)>;
    let mut relations: IndexMap<String, People> = IndexMap::new();
    for mut x in entries {
        x.remove("apart");
        let (relation, name, _) = relative(&x);
        if name.is_empty() && !only_one(&relation) {
            let facts = facts(&relation, &x);
            let key = entry_key(&x);
            let format = key
                .split_once(':')
                .map_or_else(String::new, |(format, _)| format.to_owned());
            let source = (said(&x, "src"), format);
            let n = seen.entry((facts.clone(), source.clone())).or_default();
            *n += 1;
            let of = first_of.entry((facts, *n)).or_insert(key);
            copies.take(of.len())?;
            x.insert("apart", Value::Str(of.clone()));
            let people = relations.entry(relation).or_default();
            let person = people.entry(of.clone()).or_default();
            person.0.push(out.len());
            person.1.insert(source);
        }
        out.push(x);
    }
    for people in relations.values() {
        let mut two = people.iter();
        let (Some((at, a)), Some((_, b)), None) = (two.next(), two.next(), two.next()) else {
            continue;
        };
        if !a.1.is_disjoint(&b.1) {
            continue;
        }
        let head = |places: &[usize]| places.first().and_then(|&i| out.get(i));
        let (Some(x), Some(y)) = (head(&a.0), head(&b.0)) else {
            continue;
        };
        if fits(x, y) || fits(y, x) {
            for &i in &b.0 {
                copies.take(at.len())?;
                if let Some(x) = out.get_mut(i) {
                    x.insert("apart", Value::Str(at.clone()));
                }
            }
        }
    }
    Ok(out)
}

/// The day an entry was recorded, or typed in or changed; "" when it doesn't say
fn dated(x: &Map) -> String {
    let date = said(x, "date");
    let date = first(&date, 10);
    if !date.is_empty() {
        return date.to_owned();
    }
    let Some(Value::Object(own)) = x.get("own") else {
        return String::new();
    };
    let changed = own.get("changed").filter(|v| truthy(Some(v)));
    let Some(Value::Int(Int::Small(at))) = changed.or_else(|| own.get("at")) else {
        return String::new();
    };
    if *at == 0 {
        return String::new();
    }
    // 1970-01-01 is day 719163 of the calendar
    let day = Date::from_ordinal(at.div_euclid(86_400).saturating_add(719_163));
    day.map_or_else(String::new, |d| d.isoformat())
}

/// "Deceased, age 78", "Deceased", "Living" or "" (not said) of one relative's entries: where they differ, the
/// newest's, or deceased where one has no date to tell by
fn status(entries: &[&Map]) -> String {
    let told: Vec<(String, bool)> = entries
        .iter()
        .filter(|x| matches!(x.get("deceased"), Some(Value::Bool(_))) || truthy(x.get("deathAge")))
        .map(|x| {
            let dead = truthy(x.get("deceased")) || truthy(x.get("deathAge"));
            (dated(x), dead)
        })
        .collect();
    let Some(newest) = told.iter().max() else {
        return String::new();
    };
    let dead = if told.iter().all(|(day, _)| !day.is_empty()) {
        newest.1
    } else {
        told.iter().any(|(_, dead)| *dead)
    };
    if !dead {
        return "Living".to_owned();
    }
    let age = entries
        .iter()
        .find_map(|x| x.get("deathAge").filter(|v| truthy(Some(v))));
    match age {
        Some(age) => format!("Deceased, age {}", py_str(age)),
        None => "Deceased".to_owned(),
    }
}

/// The records' entries and the rows of [`listing`] put together: one of the records' entries for each key, the last
/// import's, those hidden left out and listed apart, and the profile's own after them
pub fn with_entries(entries: Option<&Value>, rows: &[Value]) -> Result<Family, LogicError> {
    let mut by_key: IndexMap<String, Map> = IndexMap::new();
    let entries = match entries {
        Some(Value::Array(entries)) => entries.as_slice(),
        _ => &[],
    };
    // each entry with its key, and whether its conditions read: one whose don't never stands for a key that has one
    // whose do
    let reads = |x: &Map| matches!(x.get("conditions"), None | Some(Value::Array(_)));
    let entries: Vec<(String, &Map)> = entries
        .iter()
        .filter_map(|x| match x {
            Value::Object(x) => Some((entry_key(x), x)),
            _ => None,
        })
        .collect();
    let read: HashSet<String> = entries
        .iter()
        .filter(|(_, x)| reads(x))
        .map(|(key, _)| key.clone())
        .collect();
    for (key, x) in entries {
        if !reads(x) && read.contains(&key) {
            continue;
        }
        let mut x = x.clone();
        x.remove("own");
        x.insert("key", Value::Str(key.clone()));
        conditions_read(&mut x);
        by_key.insert(key, x);
    }
    let rows: Vec<&Map> = rows
        .iter()
        .filter_map(|r| match r {
            Value::Object(r) => Some(r),
            _ => None,
        })
        .collect();
    // a row that is no hiding is the person's own entry, whether or not it still says so
    let hiding = |r: &Map| !truthy(r.get("own")) && truthy(r.get("hidden"));
    let mut hide: HashMap<&str, &Value> = HashMap::new();
    for r in rows.iter().filter(|r| hiding(r)) {
        if let (Some(Value::Str(key)), Some(id)) = (r.get("key"), r.get("id")) {
            hide.insert(key, id);
        }
    }
    let mut shown = Vec::new();
    let mut hidden: Vec<Map> = Vec::new();
    for (key, x) in by_key {
        let Some(&id) = hide.get(key.as_str()) else {
            shown.push(x);
            continue;
        };
        let mut out = Map::new();
        out.insert("key", Value::Str(key));
        let relation = x.get("relation").filter(|v| truthy(Some(v))).cloned();
        let relation = relation.unwrap_or_else(|| Value::Str("Relative".to_owned()));
        out.insert("relation", relation);
        out.insert("id", id.clone());
        if let Some(name) = x.get("name").filter(|v| truthy(Some(v))) {
            out.insert("name", name.clone());
        }
        hidden.push(out);
    }
    for &r in rows.iter().filter(|r| !hiding(r)) {
        let mut x = Map::new();
        for key in OWN_FIELDS {
            if let Some(value) = r.get(key) {
                x.insert(key, value.clone());
            }
        }
        conditions_read(&mut x);
        let key = r.get("key").cloned().unwrap_or_else(|| {
            let id = r.get("id").map_or_else(String::new, py_str);
            Value::Str(format!("own:{id}"))
        });
        x.insert("key", key);
        x.insert("src", Value::Str("Typed in".to_owned()));
        let mut own = Map::new();
        for key in ["id", "by", "at", "changed", "changed_by", "rev"] {
            own.insert(key, r.get(key).cloned().unwrap_or(Value::Null));
        }
        x.insert("own", Value::Object(own));
        shown.push(x);
    }
    hidden.sort_by_cached_key(relative);
    Ok(Family {
        shown: apart(shown)?.into_iter().map(Value::Object).collect(),
        hidden: hidden.into_iter().map(Value::Object).collect(),
        passed: 0,
    })
}

/// The family history of the records with the profile's own
pub fn assembled(
    imported: &Imported,
    rows: &Rows,
    rev: &dyn Fn(i64) -> String,
) -> Result<Family, LogicError> {
    // what the records brought couldn't be made: the person's own entries alone aren't the history
    if imported.says_left_out("familyHistory") {
        return Err(LogicError::TooMuch(Limit::Copies));
    }
    let mut family = with_entries(imported.rest.get("familyHistory"), &listing(rows, rev))?;
    family.passed = passed_of_own(rows) + passed_of_shown(&family.shown);
    Ok(family)
}

/// How much of the profile's own rows is read as nothing: a body that is no object, conditions of another kind and
/// conditions of a list that aren't objects
fn passed_of_own(rows: &Rows) -> u64 {
    let unread = |body: &Value| {
        let Value::Object(body) = body else {
            return true;
        };
        match body.get("conditions") {
            None | Some(Value::Null | Value::Str(_) | Value::Object(_)) => false,
            Some(Value::Array(list)) => !list.iter().all(|c| matches!(c, Value::Object(_))),
            Some(_) => true,
        }
    };
    rows.family_entries
        .iter()
        .map(|r| u64::from(unread(&r.body)))
        .sum()
}

/// How many conditions of the relatives shown have no name, and how many of their entries say whether the relative
/// died as neither yes nor no
fn passed_of_shown(shown: &[Value]) -> u64 {
    let entries = shown.iter().filter_map(|x| match x {
        Value::Object(x) => Some(x),
        _ => None,
    });
    let passed = entries.map(|x| {
        let named = |c: &&Map| c.get("name").is_some_and(|v| truthy(Some(v)));
        let nameless = conditions(x).filter(|c| !named(c)).count();
        // 1 and 0 are yes and no, as the importers and forms may store them
        let untold = !matches!(
            x.get("deceased"),
            Some(Value::Bool(_) | Value::Int(Int::Small(0 | 1)))
        ) && truthy(x.get("deceased"));
        u64::try_from(nameless).unwrap_or(u64::MAX) + u64::from(untold)
    });
    passed.sum()
}

/// The visit summary's rows, one for each relative
pub fn summary_rows(entries: &[Value]) -> Result<Vec<Value>, LogicError> {
    let entries = entries.iter().filter_map(|x| match x {
        Value::Object(x) => Some(x.clone()),
        _ => None,
    });
    let entries = apart(entries.collect())?;
    let mut groups: IndexMap<(String, String, String), Vec<&Map>> = IndexMap::new();
    for x in &entries {
        groups.entry(relative(x)).or_default().push(x);
    }
    let row = |group: &Vec<&Map>| {
        let head = group.first()?;
        let mut all = Vec::new();
        let mut seen = HashSet::new();
        for c in group.iter().flat_map(|x| conditions(x)) {
            let Some(name) = c.get("name").filter(|v| truthy(Some(v))) else {
                continue;
            };
            let mut words = py_str(name);
            if let Some(onset) = c.get("onset").filter(|v| truthy(Some(v))) {
                words = format!("{words} (onset age {})", py_str(onset));
            }
            if truthy(c.get("death")) {
                words.push_str(" (contributed to death)");
            }
            if seen.insert(lower(&words)) {
                all.push(words);
            }
        }
        let relation = head.get("relation").filter(|v| truthy(Some(v)));
        let mut relation = relation.map_or_else(|| "Relative".to_owned(), py_str);
        if let Some(name) = head.get("name").filter(|v| truthy(Some(v))) {
            relation = format!("{relation} ({})", py_str(name));
        }
        let mut sources = indexmap::IndexSet::new();
        sources.extend(
            group
                .iter()
                .map(|x| said(x, "src"))
                .filter(|s| !s.is_empty()),
        );
        let sources: Vec<String> = sources.into_iter().collect();
        let mut out = Map::new();
        out.insert("relative", Value::Str(relation));
        out.insert("conditions", Value::Str(all.join("; ")));
        out.insert("status", Value::Str(status(group)));
        out.insert("source", Value::Str(sources.join(", ")));
        Some(Value::Object(out))
    };
    Ok(groups.values().filter_map(row).collect())
}
