//! Which source a record is of, and which version of it: source keys, versions and dates

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::Value;
use pycompat::text::{decimal, first, lower, strip};

use super::store::Store;
use super::words::*;
use crate::base::kinds;
use crate::base::names::VER;
use crate::calc::units::truthy;
use crate::error::LogicError;
use crate::snapshot::records::Map;

/// The part of a FHIR meta.source that names its server for good: what's before any "#"
pub(super) fn stable_source(src: Option<&Value>) -> &str {
    match src {
        Some(Value::Str(s)) => strip(s.split_once('#').map_or(s, |(base, _)| base)),
        _ => "",
    }
}

pub(super) fn server(x: &str) -> String {
    lower(strip(x).trim_end_matches('/'))
}

pub(super) fn version(x: &Map) -> Option<&Map> {
    x.get(VER).and_then(object_of)
}

/// Where a record says it came from, as given: its version's server, else its source; "" where it doesn't say
fn said_source(x: &Map) -> String {
    let Some(v) = version(x) else {
        return String::new();
    };
    let stable = stable_source(v.get("server"));
    match stable.is_empty() {
        false => stable.to_owned(),
        true => strip(&pstr_or(v.get("source"))).to_owned(),
    }
}

/// The same of a record, as compared; the server of the connection that saved it where it says none
pub(super) fn source_of(x: &Map, base: Option<&str>) -> String {
    let said = said_source(x);
    match said.is_empty() {
        false => server(&said),
        true => server(base.unwrap_or_default()),
    }
}

/// A source key scoped to a day, not one record's: `<name>:labitem:<day>` or `<name>:labday:<day>`, with more after a
/// "|"
fn day_key(key: &str) -> bool {
    let Some(at) = key.find([':', '|']).filter(|&at| at > 0) else {
        return false;
    };
    let Some(rest) = key.get(at..).and_then(|r| {
        r.strip_prefix(":labitem:")
            .or_else(|| r.strip_prefix(":labday:"))
    }) else {
        return false;
    };
    let mut chars = rest.chars();
    for pattern in "0000-00-00".chars() {
        let ok = match chars.next() {
            Some(c) if pattern == '0' => decimal(c).is_some(),
            c => c == Some(pattern),
        };
        if !ok {
            return false;
        }
    }
    let left = chars.as_str();
    left.is_empty() || left == "\n" || left.starts_with('|')
}

/// Whether a source key names one record of its source
pub(super) fn record_key(key: &str) -> bool {
    !strip(key).is_empty() && !key.contains(":h:") && !day_key(key)
}

pub(super) fn record_key_of(x: &Map) -> Option<&str> {
    match x.get("key") {
        Some(Value::Str(key)) if record_key(key) => Some(key),
        _ => None,
    }
}

/// Whether a key names its record by an id another source's record can have too, and doesn't say the source
pub(super) fn plain(key: &str) -> bool {
    let rest = key.split_once(':').map_or(key, |(_, rest)| rest);
    record_key(key) && !rest.contains('|')
}

/// A plain key naming its source: `<importer>:<source>|<rest>`
pub(super) fn with_source(key: &str, source: &str) -> String {
    let (prefix, rest) = key.split_once(':').unwrap_or((key, ""));
    format!("{prefix}:{source}|{rest}")
}

pub(super) fn lab_event(x: &Map) -> bool {
    matches!(x.get("k"), Some(Value::Str(k)) if k == "lab" || k == "labitem")
}

/// Where a record of an upload is
enum At {
    Event(usize),
    Entry(String, usize),
}

impl At {
    fn path(&self) -> Option<&String> {
        match self {
            At::Event(_) => None,
            At::Entry(path, _) => Some(path),
        }
    }
}

/// Keys given anew, by their list's path (none for an event) and the plain key they had
pub type Renamed = BTreeMap<(Option<String>, String), String>;

/// The upload's records with a plain key that say their source: where, the key and the source
fn candidates(data: &Value) -> Vec<(At, String, String)> {
    let mut out = Vec::new();
    let mut take = |at: At, x: &Map| {
        if let Some(Value::Str(key)) = x.get("key")
            && plain(key)
        {
            let said = said_source(x);
            if !said.is_empty() {
                out.push((at, key.clone(), said));
            }
        }
    };
    for (n, e) in list(get(data, "events")).iter().enumerate() {
        if let Some(e) = object_of(e)
            && !lab_event(e)
        {
            take(At::Event(n), e);
        }
    }
    for (path, entries) in data.as_map().map(meta_lists).unwrap_or_default() {
        for (n, x) in entries.iter().enumerate() {
            if let Some(x) = object_of(x) {
                take(At::Entry(path.clone(), n), x);
            }
        }
    }
    out
}

/// The sources of the records here under each key asked about, by list and key
type Held = HashMap<(Option<String>, String), BTreeSet<String>>;

fn held(store: &Store<'_>, cands: &[(At, String, String)]) -> Held {
    let mut events: BTreeSet<String> = BTreeSet::new();
    let mut entries: HashSet<String> = HashSet::new();
    for (at, key, s) in cands {
        let both = [key.clone(), with_source(key, s)];
        match at {
            At::Event(_) => events.extend(both),
            At::Entry(..) => entries.extend(both),
        }
    }
    let mut out = Held::new();
    for key in events {
        for e in store.events_keyed(&key) {
            let mut left = 0;
            let body = kinds::body_of(e.body().clone(), store.ctx.edition, &mut left);
            let source = source_of(&body, store.bases.get(&e.import).copied());
            out.entry((None, key.clone())).or_default().insert(source);
        }
    }
    if entries.is_empty() {
        return out;
    }
    for import in &store.imports {
        let base = store.bases.get(&import.id).copied();
        for (path, list) in meta_lists(&import.meta) {
            for x in list.iter().filter_map(object_of) {
                if let Some(Value::Str(key)) = x.get("key")
                    && entries.contains(key)
                {
                    let at = (Some(path.clone()), key.clone());
                    out.entry(at).or_default().insert(source_of(x, base));
                }
            }
        }
    }
    out
}

/// A record whose plain key another source's record holds here is a record of its own: its key is made to name its
/// source, in place. `also`: a pull's, the server of its connection.
pub fn own_keys(
    store: &Store<'_>,
    data: &mut Value,
    also: Option<&str>,
) -> Result<Renamed, LogicError> {
    let mut out = Renamed::new();
    let cands = candidates(data);
    if cands.is_empty() {
        return Ok(out);
    }
    let held = held(store, &cands);
    let also = server(also.unwrap_or_default());
    let mut renames: Vec<(At, String)> = Vec::new();
    for (at, key, s) in cands {
        let path = at.path().cloned();
        let named = with_source(&key, &s);
        let own = held.contains_key(&(path.clone(), named.clone()));
        let another = held.get(&(path.clone(), key.clone())).is_some_and(|all| {
            !all.contains("") && !all.contains(&server(&s)) && !all.contains(&also)
        });
        if own || another {
            out.insert((path, key), named.clone());
            renames.push((at, named));
        }
    }
    if let Value::Object(data) = data {
        for (at, key) in renames {
            let record = match at {
                At::Event(n) => list_mut(data, "events").and_then(|l| l.get_mut(n)),
                At::Entry(path, n) => list_mut(data, &path).and_then(|l| l.get_mut(n)),
            };
            if let Some(Value::Object(record)) = record {
                record.insert("key", Value::Str(key));
            }
        }
    }
    Ok(out)
}

/// The keys an upload's records were given, given to the same records of another set of them (a pull's, read now,
/// beside the whole set read so far)
pub fn named(data: &mut Value, keys: &Renamed) {
    let Value::Object(data) = data else { return };
    let rename = |record: &mut Value, path: Option<&str>| {
        let Value::Object(record) = record else {
            return;
        };
        if path.is_none() && lab_event(record) {
            return;
        }
        let Some(Value::Str(key)) = record.get("key") else {
            return;
        };
        if let Some(new) = keys.get(&(path.map(str::to_owned), key.clone())) {
            record.insert("key", Value::Str(new.clone()));
        }
    };
    for record in list_mut(data, "events").into_iter().flatten() {
        rename(record, None);
    }
    let paths: Vec<String> = meta_lists(data).into_keys().collect();
    for path in paths {
        for record in list_mut(data, &path).into_iter().flatten() {
            rename(record, Some(&path));
        }
    }
}

fn saying(body: &Map, detail: &Value, cost: &Value) -> String {
    let cost = match object_of(cost) {
        Some(cost) => Value::Object(without(cost, &["id"])),
        None => cost.clone(),
    };
    canon(&Value::Array(vec![
        Value::Object(bare(body)),
        comparable(detail),
        cost,
    ]))
}

/// A record's details as compared for a change: not where its file is kept, nor a lab day's list
pub(super) fn comparable(d: &Value) -> Value {
    match object_of(d) {
        Some(map) => Value::Object(without(map, &["url", "ids"])),
        None => d.clone(),
    }
}

/// `{source key: [(event's id, what it says)]}` of the upload's events whose key more than one has, not all saying
/// the same
pub(super) fn repeated(data: &Value) -> IndexMap<&str, Vec<(String, String)>> {
    let mut by: IndexMap<&str, Vec<&Map>> = IndexMap::new();
    for e in maps(get(data, "events")) {
        if let Some(key) = key_of(e)
            && !lab_event(e)
        {
            by.entry(key).or_default().push(e);
        }
    }
    by.retain(|_, events| events.len() > 1);
    if by.is_empty() {
        return IndexMap::new();
    }
    let details = get(data, "details");
    let mut costs: HashMap<String, &Map> = HashMap::new();
    for c in maps(get(data, "costs")) {
        if c.get("id").is_some_and(|id| *id != Value::Null) {
            costs.entry(pstr(c.get("id"))).or_insert(c);
        }
    }
    let said = |e: &Map| {
        let id = pstr(e.get("id"));
        let detail = details.and_then(|d| get(d, &id));
        let cost = costs.get(&id).map(|c| Value::Object((*c).clone()));
        saying(
            e,
            detail.unwrap_or(&Value::Null),
            &cost.unwrap_or(Value::Null),
        )
    };
    by.into_iter()
        .filter_map(|(key, events)| {
            let all: Vec<(String, String)> = events
                .iter()
                .map(|e| (pstr(e.get("id")), said(e)))
                .collect();
            let first = all.first()?.1.clone();
            all.iter().any(|(_, s)| *s != first).then_some((key, all))
        })
        .collect()
}

/// Of the events whose key a record here has, those that are another record of that key and say what none here does
pub(super) fn others(
    store: &Store<'_>,
    data: &Value,
    keyed: &IndexMap<String, &str>,
    dup: &BTreeSet<String>,
) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for (key, events) in repeated(data) {
        if !events
            .iter()
            .any(|(id, _)| dup.contains(id) && keyed.contains_key(id))
        {
            continue;
        }
        let here: HashSet<String> = store
            .events_keyed(key)
            .map(|e| {
                let empty = Map::new();
                saying(object_of(e.body()).unwrap_or(&empty), e.detail(), e.cost())
            })
            .collect();
        let new = events.into_iter().filter(|(_, s)| !here.contains(s));
        out.extend(new.map(|(id, _)| id));
    }
    out
}

/// Seconds and microseconds of an ISO instant, one with no offset read as UTC
fn instant(text: &str) -> Option<(i64, u32)> {
    let time = DateTime::parse(&text.replace('Z', "+00:00"))?;
    let time = match time.offset {
        Some(_) => time.to_utc()?,
        None => time,
    };
    let seconds = time.date.ordinal() * 86_400
        + i64::from(time.hour) * 3600
        + i64::from(time.minute) * 60
        + i64::from(time.second);
    Some((seconds, time.micro))
}

/// Whether time `a` is before time `b`: by the day where either is a date
pub(super) fn before(a: &str, b: &str) -> bool {
    let long = |t: &str| t.chars().nth(10).is_some();
    if long(a)
        && long(b)
        && let (Some(x), Some(y)) = (instant(a), instant(b))
    {
        return x < y;
    }
    first(a, 10) < first(b, 10)
}

fn said_at<'a>(v: Option<&'a Map>, key: &str) -> Option<&'a Value> {
    v?.get(key).filter(|x| truthy(Some(x)))
}

/// Whether version `a` is older (`Some(true)`) or newer than version `b`; none where it can't be told
pub(super) fn age(a: Option<&Map>, b: Option<&Map>) -> Option<bool> {
    for field in ["at", "of"] {
        if let (Some(x), Some(y)) = (said_at(a, field), said_at(b, field)) {
            let (x, y) = (pstr(Some(x)), pstr(Some(y)));
            return match (before(&x, &y), before(&y, &x)) {
                (true, _) => Some(true),
                (_, true) => Some(false),
                _ => None,
            };
        }
    }
    None
}

/// The one of a version's fields, under another name
fn only(v: &Map, from: &str, to: &'static str) -> Map {
    let mut out = Map::new();
    if let Some(x) = v.get(from) {
        out.insert(to, x.clone());
    }
    out
}

/// [`age`] of two results' versions: when each was last changed, or, where one doesn't say, when its upload was made
pub(super) fn row_age(a: &Map, b: &Map) -> Option<bool> {
    let when = |v: &Map| match said_at(Some(v), "at") {
        Some(_) => only(v, "at", "at"),
        None => only(v, "of", "at"),
    };
    let found = age(Some(&when(a)), Some(&when(b)));
    if said_at(Some(a), "at").is_some() != said_at(Some(b), "at").is_some()
        && let Some(made) = age(Some(&only(a, "of", "of")), Some(&only(b, "of", "of")))
        && Some(made) != found
    {
        return None;
    }
    found
}

/// The version of row `r` of a result event: its own record's (by its key, else its place), with the date its upload
/// says it was made. Only what a source states: not a date alone.
pub(super) fn row_version(body: &Value, own: Option<&str>, r: usize) -> Map {
    let v = object_of(body).and_then(version);
    let named = own.map_or_else(|| format!("#{r}"), str::to_owned);
    let mine = v
        .and_then(|v| v.get("rows"))
        .and_then(|rows| get(rows, &named))
        .and_then(object_of);
    let mut out = Map::new();
    for key in ["at", "of"] {
        let held = match mine.and_then(|m| m.get(key)) {
            Some(x) => Some(x),
            None => v.and_then(|v| v.get(key)).filter(|_| key == "of"),
        };
        if let Some(Value::Str(x)) = held
            && (key == "at" || x.chars().nth("2026-01-01".len()).is_some())
        {
            out.insert(key, Value::Str(x.clone()));
        }
    }
    out
}

/// An upload's own date where it doesn't say one: the latest date it holds
pub(super) fn own_date(data: &Value) -> Option<String> {
    let day = |x: &Value| first(&pstr(Some(x)), 10).to_owned();
    let events = maps(get(data, "events"))
        .flat_map(|e| [e.get("t"), e.get("end")])
        .flatten()
        .filter(|x| truthy(Some(x)))
        .map(day);
    let points = maps(get(data, "labs"))
        .flat_map(|s| list(s.get("pts")))
        .filter_map(|p| items(p).first())
        .filter(|x| truthy(Some(x)))
        .map(day);
    events.chain(points).filter(|d| is_day(d)).max()
}

/// `^\d{4}-\d{2}-\d{2}$`
pub(super) fn is_day(text: &str) -> bool {
    let mut chars = text.chars();
    let shaped = "0000-00-00".chars().all(|p| match chars.next() {
        Some(c) if p == '0' => decimal(c).is_some(),
        c => c == Some(p),
    });
    shaped && matches!(chars.as_str(), "" | "\n")
}

/// A record of an upload with its version's "of", the upload's own date, where its importer gave none
pub(super) fn versioned(x: &Map, own: Option<&str>) -> Map {
    let mut out = x.clone();
    let mut v = version(x).cloned().unwrap_or_default();
    if let Some(own) = own.filter(|o| !o.is_empty())
        && said_at(Some(&v), "of").is_none()
    {
        v.insert("of", Value::Str(own.to_owned()));
        out.insert(VER, Value::Object(v));
    }
    out
}

/// Whether a record is one that says its version: one its key names, not a lab day's or a result event's
pub(super) fn versions(x: &Map) -> bool {
    record_key_of(x).is_some() && !lab_event(x)
}

/// The records of an upload that says when it was made say so, in place
pub fn dated(data: &mut Value, day: Option<&str>) {
    let Value::Object(data) = data else { return };
    let mut paths: Vec<String> = meta_lists(data).into_keys().collect();
    paths.insert(0, "events".to_owned());
    for path in paths {
        for record in list_mut(data, &path).into_iter().flatten() {
            if let Value::Object(x) = record
                && versions(x)
            {
                *x = versioned(x, day);
            }
        }
    }
}
