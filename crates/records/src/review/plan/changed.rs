//! The upload's records already here that their source sends again saying something else: updated in place

use std::collections::{BTreeMap, HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Value, py_str};
use pycompat::text::{first, join_words, lower, strip};

use super::source::*;
use super::store::{Store, Stored};
use super::words::*;
use super::{Changed, Dups, Entry, Looks, Rewrite};
use crate::base::kinds::{self, Part};
use crate::base::names::VER;
use crate::calc::units::truthy;
use crate::error::LogicError;
use crate::import::claims::shared::stage;
use crate::import::clinical::says_none_known;
use crate::import::payments::{BEFORE, REREAD};
use crate::snapshot::records::Map;

static NULL: Value = Value::Null;

fn empty(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => true,
        Some(Value::Str(s)) => s.is_empty(),
        Some(Value::Array(a)) => a.is_empty(),
        Some(Value::Object(o)) => o.is_empty(),
        _ => false,
    }
}

/// What a source sends of a record now, with what's here of each field it leaves out or sends empty. `flags`: fields
/// whose absence says no, taken as sent.
fn kept(here: &Value, sent: &Value, flags: &[&str]) -> Value {
    let Value::Object(sent) = sent else {
        return if empty(Some(sent)) { here } else { sent }.clone();
    };
    let mut out = sent.clone();
    for (k, v) in object_of(here).into_iter().flat_map(Map::iter) {
        let k = k.as_str();
        if !flags.contains(&k) && empty(out.get(k)) && !empty(Some(v)) {
            out.insert(k.to_owned(), v.clone());
        }
    }
    Value::Object(out)
}

/// What's here with each amount still as it was read before (`was`) as sent now, a claim's lines' too
fn amounts(here: &Value, sent: &Value, was: &Value) -> Value {
    let (Value::Object(mine), Value::Object(new), Value::Object(fields)) = (here, sent, was) else {
        return here.clone();
    };
    let mut out = mine.clone();
    for (f, x) in fields.iter() {
        let f = f.as_str();
        if let (Some(now), Some(old)) = (new.get(f), mine.get(f))
            && old == x
        {
            out.insert(f.to_owned(), now.clone());
        }
    }
    if let (Some(Value::Array(a)), Some(Value::Array(b))) = (mine.get("lines"), new.get("lines"))
        && a.len() == b.len()
    {
        let lines = a.iter().zip(b).map(|(x, y)| amounts(x, y, was));
        out.insert("lines", Value::Array(lines.collect()));
    }
    Value::Object(out)
}

/// A FHIR resource's plain id: one server's, not every server's
fn plain_fhir(key: &str) -> bool {
    let key = key.split_once('#').map_or(key, |(key, _)| key);
    key.strip_prefix("fhir:")
        .and_then(|rest| rest.split_once('/'))
        .is_some_and(|(kind, id)| {
            !kind.is_empty()
                && kind.bytes().all(|b| b.is_ascii_alphabetic())
                && !id.is_empty()
                && !id.contains(['|', '?', '#'])
        })
}

/// Whether two records under one plain id have the same name and date
fn alike(sent: &Map, here: &Map) -> bool {
    let name = |x: &Map| join_words(&lower(&pstr_or(either(x, "title", "name"))));
    let when = |x: &Map| either(x, "t", "date").cloned().unwrap_or(Value::Null);
    !name(sent).is_empty() && name(sent) == name(here) && when(sent) == when(here)
}

fn version_text(x: &Map, key: &str) -> String {
    pstr_or(version(x).and_then(|v| v.get(key)))
}

/// A time counted in seconds, as it is written in UTC
fn utc(seconds: i64) -> Option<String> {
    let day = Date::from_ordinal(seconds.div_euclid(86_400) + 719_163)?;
    let within = seconds.rem_euclid(86_400);
    Some(format!(
        "{}T{:02}:{:02}:{:02}+00:00",
        day.isoformat(),
        within / 3600,
        within / 60 % 60,
        within % 60
    ))
}

/// Whether the upload's version of a record that no server names is known to be the newer
fn tells(sent: &Map, here: &Map, saved: Option<i64>) -> bool {
    let (a, b) = (version_text(sent, "at"), version_text(here, "at"));
    if !a.is_empty() && !b.is_empty() {
        return before(&b, &a);
    }
    let (x, y) = (version_text(sent, "of"), version_text(here, "of"));
    let long = |t: &str| t.chars().nth(10).is_some();
    if !x.is_empty() && !y.is_empty() && long(&x) == long(&y) {
        return before(&y, &x);
    }
    long(&x)
        && saved
            .filter(|&s| s != 0)
            .and_then(utc)
            .is_some_and(|saved| before(&saved, &x))
}

/// Whether the upload's version of a record is older than the one here
fn older(sent: &Map, here: &Map) -> bool {
    age(version(sent), version(here)) == Some(true)
}

/// What a record says of itself and its details, and when the one here was saved
struct Pair<'a> {
    sent: &'a Map,
    here: &'a Map,
    base: Option<&'a str>,
    sent_detail: &'a Value,
    here_detail: &'a Value,
    saved: Option<i64>,
}

/// Whether a record here and the upload's under its key are one record of one source
fn same_source(key: &str, pair: &Pair<'_>) -> bool {
    let Pair { sent, here, .. } = pair;
    if plain_fhir(key) {
        let named = |x: &Map| server(stable_source(version(x).and_then(|v| v.get("server"))));
        let a = named(sent);
        let mut b = named(here);
        if b.is_empty() {
            b = server(pair.base.unwrap_or_default());
        }
        if a != b || a.is_empty() && !(alike(sent, here) && tells(sent, here, pair.saved)) {
            return false;
        }
    } else {
        let (a, b) = (source_of(sent, None), source_of(here, None));
        if !a.is_empty() && !b.is_empty() && a != b {
            return false;
        }
    }
    let insurer = |d: &Value| {
        get(d, "insurer")
            .filter(|i| truthy(Some(i)))
            .map(|i| lower(strip(&py_str(i))))
    };
    match (insurer(pair.sent_detail), insurer(pair.here_detail)) {
        (Some(a), Some(b)) => a == b,
        _ => true,
    }
}

/// A field's value as the review says it
fn said(v: Option<&Value>) -> String {
    let cut = |s: &str| first(s, 120).to_owned();
    let plain = |y: &Value| !matches!(y, Value::Null | Value::Array(_) | Value::Object(_));
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::Bool(b)) => if *b { "yes" } else { "no" }.to_owned(),
        Some(Value::Float(x) | Value::Decimal(x, _)) if x.is_finite() && x.fract() == 0.0 => {
            // a zero has no sign as a whole number
            match py_str(&Value::Float(*x + 0.0)).strip_suffix(".0") {
                Some(whole) => whole.to_owned(),
                None => format!("{:.0}", x + 0.0),
            }
        }
        Some(Value::Array(a)) if a.iter().all(plain) => {
            cut(&a.iter().map(py_str).collect::<Vec<_>>().join(", "))
        }
        Some(Value::Array(_) | Value::Object(_)) => "…".to_owned(),
        Some(v) => cut(&py_str(v)),
    }
}

/// `[field, before, after]` of each field that differs, its details' first
fn what(pairs: &[(&Value, &Value)]) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut sub = None;
    let nothing = Map::new();
    for (old, new) in pairs {
        let old = object_of(old).unwrap_or(&nothing);
        let new = object_of(new).unwrap_or(&nothing);
        let gone = old.iter().filter(|(k, _)| new.get(k.as_str()).is_none());
        for (k, _) in new.iter().chain(gone) {
            let k = k.as_str();
            if ["id", "imp", "key", VER, "url", "ids", "src", "seq"].contains(&k)
                || canon_of(old.get(k)) == canon_of(new.get(k))
            {
                continue;
            }
            let texts = [k.to_owned(), said(old.get(k)), said(new.get(k))];
            let w = Value::Array(texts.map(Value::Str).to_vec());
            if k == "sub" {
                sub = Some(w);
            } else if out.len() < 8 && seen.insert(canon(&w)) {
                out.push(w);
            }
        }
    }
    if out.is_empty() {
        out.extend(sub);
    }
    out
}

/// A record's body, details and Costs row
type Parts = (Map, Value, Value);

fn same(a: &Parts, b: &Parts) -> bool {
    body_canon(&a.0) == body_canon(&b.0)
        && canon(&comparable(&a.1)) == canon(&comparable(&b.1))
        && canon(&a.2) == canon(&b.2)
}

/// A stored event as it is read
fn read(store: &Store<'_>, e: Stored<'_>) -> Parts {
    let mut left = 0;
    let edition = store.ctx.edition;
    let detail = kinds::read(Part::Detail, e.detail().clone(), edition, &mut left);
    (
        kinds::body_of(e.body().clone(), edition, &mut left),
        detail.unwrap_or(Value::Null),
        e.cost().clone(),
    )
}

/// One event of the upload, sent again
struct Again<'a> {
    event: &'a Map,
    sent: Map,
    detail: &'a Value,
    cost: Option<&'a Map>,
}

impl Again<'_> {
    /// What the record here (`id`, `here`) becomes; none where nothing of it changes
    fn becomes(&self, id: i64, here: &Parts) -> Option<Parts> {
        let (body, detail, cost) = here;
        let now = match self.event.get(REREAD) {
            Some(was) => {
                let holder = if truthy(Some(cost)) { cost } else { detail };
                let status = Value::Str(pstr_or(get(holder, "status")));
                // voided here: its amounts count for nothing, never raised
                if stage(&status) == 2 {
                    return None;
                }
                let sent = self.cost.map_or(Value::Null, |c| Value::Object(c.clone()));
                (
                    body.clone(),
                    amounts(detail, self.detail, was),
                    amounts(cost, &sent, was),
                )
            }
            None => {
                let sent = Value::Object(self.sent.clone());
                let now = kept(&Value::Object(body.clone()), &sent, &["abn", "hidden"]);
                let Value::Object(now) = now else { return None };
                // a Costs row the new one lacks stays
                let row = self.cost.map_or_else(
                    || cost.clone(),
                    |new| {
                        let mut new = new.clone();
                        new.insert("id", int_value(id));
                        kept(cost, &Value::Object(new), &[])
                    },
                );
                (now, kept(detail, self.detail, &[]), row)
            }
        };
        (!same(here, &now)).then_some(now)
    }
}

/// The upload's events that may be sent again: one of each key that names a record or holds an amount read before
fn sent_again<'a>(data: &'a Value, dups: &Dups) -> Vec<(String, &'a Map, &'a str)> {
    let events: IndexMap<String, &Map> = maps(get(data, "events"))
        .filter(|e| e.get("id").is_some())
        .map(|e| (pstr(e.get("id")), e))
        .collect();
    let apart: HashSet<String> = repeated(data)
        .into_values()
        .flatten()
        .map(|(id, _)| id)
        .collect();
    let mut keys: HashSet<&str> = HashSet::new();
    let mut out = Vec::new();
    for (id, e) in events {
        let ours = record_key_of(e).is_some() || matches!(e.get(REREAD), Some(Value::Object(_)));
        if !dups.events.contains(&id) || !ours || lab_event(e) {
            continue;
        }
        let Some(Value::Str(key)) = e.get("key") else {
            continue;
        };
        // of one key: said apart, each here already as it is; the same, once
        if keys.insert(key) && !apart.contains(&id) {
            out.push((id, e, key.as_str()));
        }
    }
    out
}

pub(super) fn changed(
    store: &Store<'_>,
    data: &Value,
    dups: &Dups,
    looks: &mut Looks,
) -> Result<Changed, LogicError> {
    let mut out = Changed::default();
    let details = get(data, "details");
    let mut costs: HashMap<String, &Map> = HashMap::new();
    for c in maps(get(data, "costs")) {
        if c.get("id").is_some_and(|id| *id != Value::Null) {
            costs.insert(pstr(c.get("id")), c);
        }
    }
    let own = own_date(data);
    let made: HashMap<i64, i64> = store.imports.iter().map(|i| (i.id, i.at)).collect();
    for (id, e, key) in sent_again(data, dups) {
        let again = Again {
            event: e,
            sent: versioned(&without(e, &["id", "imp", REREAD]), own.as_deref()),
            detail: details.and_then(|d| get(d, &id)).unwrap_or(&NULL),
            cost: costs.get(&id).copied(),
        };
        for r in store.events_keyed(key) {
            looks.spend(1)?;
            let here = read(store, r);
            let pair = Pair {
                sent: &again.sent,
                here: &here.0,
                base: store.bases.get(&r.import).copied(),
                sent_detail: again.detail,
                here_detail: &here.1,
                saved: made.get(&r.import).copied(),
            };
            if !same_source(key, &pair) || e.get(REREAD).is_none() && older(&again.sent, &here.0) {
                continue;
            }
            let Some((body, detail, cost)) = again.becomes(r.id, &here) else {
                continue;
            };
            let old_body = Value::Object(here.0.clone());
            let new_body = Value::Object(body.clone());
            let what = what(&[
                (&comparable(&here.1), &comparable(&detail)),
                (&old_body, &new_body),
                (&here.2, &cost),
            ]);
            out.events.insert(id.clone());
            out.rows.entry(id.clone()).or_default().push(Rewrite {
                id: r.id,
                body,
                detail,
                cost,
                what,
            });
        }
    }
    entries(store, data, dups, own.as_deref(), &made, &mut out, looks)?;
    Ok(out)
}

/// The entries of the imports' lists by (path, key), the latest import first
type Have<'a> = BTreeMap<(String, String), Vec<(i64, &'a Map)>>;

fn have<'a>(store: &'a Store<'_>, lists: &IndexMap<String, &Vec<Value>>) -> Have<'a> {
    let mut reread: HashSet<(&str, &str)> = HashSet::new();
    for (path, items) in lists {
        for x in items.iter().filter_map(object_of) {
            if !matches!(x.get(REREAD), Some(Value::Object(_))) {
                continue;
            }
            for key in [x.get("key"), x.get(BEFORE)] {
                if let Some(Value::Str(k)) = key
                    && !strip(k).is_empty()
                {
                    reread.insert((path.as_str(), k.as_str()));
                }
            }
        }
    }
    let mut out = Have::new();
    for import in store.imports.iter().rev() {
        for (path, items) in meta_lists(&import.meta) {
            for x in items.iter().filter_map(object_of) {
                if let Some(Value::Str(k)) = x.get("key")
                    && (record_key(k) || reread.contains(&(path.as_str(), k.as_str())))
                {
                    let at = (path.clone(), k.clone());
                    out.entry(at).or_default().push((import.id, x));
                }
            }
        }
    }
    out
}

/// What the entry here (`old`) becomes when `x` is sent
fn entry_becomes(x: &Map, sent: &Map, old: &Map) -> Value {
    // an allergy that says none is known: what a file known to be newer no longer sends of them goes
    let none_known = matches!(x.get("type"), Some(Value::Str(t)) if t == "Allergy")
        && says_none_known(x)
        && says_none_known(old)
        && age(version(sent), version(old)) == Some(false);
    let gone: &[&str] = match none_known {
        true => &["note", "reactions", "severity", "criticality"],
        false => &[],
    };
    let (old, sent) = (Value::Object(old.clone()), Value::Object(sent.clone()));
    match x.get(REREAD) {
        None => kept(&old, &sent, gone),
        Some(was) => amounts(&old, &sent, was),
    }
}

/// The same of the entries of the profile-wide lists
fn entries(
    store: &Store<'_>,
    data: &Value,
    dups: &Dups,
    own: Option<&str>,
    made: &HashMap<i64, i64>,
    out: &mut Changed,
    looks: &mut Looks,
) -> Result<(), LogicError> {
    let lists = data.as_map().map(meta_lists).unwrap_or_default();
    let have = have(store, &lists);
    for (path, items) in &lists {
        for &n in dups.meta.get(path).into_iter().flatten() {
            let Some(x) = items.get(n).and_then(object_of) else {
                continue;
            };
            let was = x.get(REREAD);
            let sent = versioned(x, own);
            let key = pstr_or(x.get("key"));
            let found = [x.get("key"), was.and(x.get(BEFORE))]
                .into_iter()
                .filter_map(|k| match k {
                    Some(Value::Str(k)) => have.get(&(path.clone(), k.clone())),
                    _ => None,
                })
                .flatten();
            for &(import, old) in found {
                looks.spend(1)?;
                let pair = Pair {
                    sent: &sent,
                    here: old,
                    base: store.bases.get(&import).copied(),
                    sent_detail: &NULL,
                    here_detail: &NULL,
                    saved: made.get(&import).copied(),
                };
                if !same_source(&key, &pair) || was.is_none() && older(&sent, old) {
                    continue;
                }
                let now = entry_becomes(x, &sent, old);
                let empty = Map::new();
                if body_canon(old) != body_canon(object_of(&now).unwrap_or(&empty)) {
                    let old_value = Value::Object(old.clone());
                    let what = what(&[(&old_value, &now)]);
                    out.meta.entry(path.clone()).or_default().insert(n);
                    let entry = Entry {
                        import,
                        key: pstr(old.get("key")),
                        entry: now,
                        what,
                    };
                    out.entries.insert((path.clone(), n), entry);
                }
                break; // the latest of its source's
            }
        }
    }
    Ok(())
}
