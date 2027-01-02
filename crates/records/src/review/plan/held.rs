//! Whose records the ones left out are, and the note on those an upload withdraws

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use pycompat::json::Value;

use super::source::{
    age, plain, record_key, row_version, source_of, stable_source, version, with_source,
};
use super::store::Store;
use super::words::*;
use super::{Dups, Looks};
use crate::base::names::VER;
use crate::error::LogicError;
use crate::snapshot::records::Map;

/// `{import: {"allergies", "results", "problems", "records": how many}}`: the records here that `data` has too, by the
/// one import that holds each
pub fn held_by(
    store: &Store<'_>,
    data: &Value,
    dups: &Dups,
) -> BTreeMap<i64, BTreeMap<&'static str, usize>> {
    let mut out: BTreeMap<i64, BTreeMap<&'static str, usize>> = BTreeMap::new();
    let mut held = |imports: Option<&BTreeSet<i64>>, kind: &'static str| {
        // one that two imports hold stays by the other
        if let Some(imports) = imports.filter(|i| i.len() == 1) {
            for &import in imports {
                *out.entry(import).or_default().entry(kind).or_default() += 1;
            }
        }
    };
    let keys: BTreeSet<&str> = maps(get(data, "events"))
        .filter(|e| {
            let lab = matches!(e.get("k"), Some(Value::Str(k)) if k == "lab" || k == "labitem");
            !lab && !crate::calc::units::truthy(e.get("hidden"))
                && dups.events.contains(&pstr(e.get("id")))
        })
        .filter_map(|e| match e.get("key") {
            Some(Value::Str(k)) => Some(k.as_str()),
            _ => None,
        })
        .collect();
    for key in keys {
        let imports: BTreeSet<i64> = store.events_keyed(key).map(|e| e.import).collect();
        held(Some(&imports), "records");
    }
    let some = |of: &super::Places, i: usize| of.get(&i).is_some_and(|s| !s.is_empty());
    let labs: BTreeMap<usize, &Map> = list(get(data, "labs"))
        .iter()
        .enumerate()
        .filter_map(|(i, s)| Some((i, s.as_map()?)))
        .filter(|&(i, _)| {
            some(&dups.points, i)
                || some(&dups.txt, i)
                || dups.updates.get(&i).is_some_and(|u| !u.is_empty())
        })
        .collect();
    let mut by: HashMap<i64, i64> = HashMap::new();
    let mut has: HashMap<(&str, String), BTreeSet<i64>> = HashMap::new();
    let mut read: HashSet<&str> = HashSet::new();
    for s in labs.values() {
        let Some(key) = key_of(s).filter(|key| read.insert(key)) else {
            continue;
        };
        for &id in store.series_keyed(key) {
            for (result, import, q) in store.results(id) {
                by.insert(result, import);
                has.entry((key, point_id(&q))).or_default().insert(import);
            }
            let import = store.series_of(id).map(|s| s.import);
            for t in store.texts(id) {
                let at = (key, text_id(t));
                has.entry(at).or_default().extend(import);
            }
        }
    }
    for (i, s) in &labs {
        let key = key_of(s).unwrap_or_default();
        let mut same: BTreeMap<usize, &Vec<super::Update>> = BTreeMap::new();
        for of in [dups.older.get(i), dups.updates.get(i)]
            .into_iter()
            .flatten()
        {
            same.extend(of.iter().map(|(n, us)| (*n, us)));
        }
        let points: BTreeSet<usize> = dups
            .points
            .get(i)
            .into_iter()
            .flatten()
            .copied()
            .chain(same.keys().copied())
            .collect();
        for n in points {
            match same.get(&n) {
                Some(us) => {
                    let imports = us.iter().filter_map(|u| by.get(&u.result).copied());
                    held(Some(&imports.collect()), "results");
                }
                None => {
                    let p = list(s.get("pts")).get(n).unwrap_or(&Value::Null);
                    held(has.get(&(key, point_id(p))), "results");
                }
            }
        }
        for &n in dups.txt.get(i).into_iter().flatten() {
            let t = list(s.get("txt")).get(n).unwrap_or(&Value::Null);
            held(has.get(&(key, text_id(t))), "results");
        }
    }
    let lists = data.as_map().map(meta_lists).unwrap_or_default();
    let mut have: HashMap<(String, String), BTreeSet<i64>> = HashMap::new();
    if dups.meta.values().any(|ns| !ns.is_empty()) {
        for import in &store.imports {
            for (path, entries) in meta_lists(&import.meta) {
                for x in entries {
                    let at = (path.clone(), entry_id(x));
                    have.entry(at).or_default().insert(import.id);
                }
            }
        }
    }
    for (path, ns) in &dups.meta {
        for &n in ns {
            let Some(x) = lists.get(path).and_then(|l| l.get(n)) else {
                continue;
            };
            let imports = have.get(&(path.clone(), entry_id(x))).or_else(|| {
                let before = entry_before(x)?;
                have.get(&(path.clone(), before))
            });
            let kind = match path.as_str() {
                "problems" => match get(x, "type") {
                    Some(Value::Str(t)) if t == "Allergy" => "allergies",
                    _ => "problems",
                },
                _ => "records",
            };
            held(imports, kind);
        }
    }
    out
}

/// A record here that an upload may say is withdrawn: what it says, what is noted of it, its day and its names
#[derive(Clone, Copy)]
struct Seen<'a> {
    record: &'a Map,
    import: i64,
    here: &'a Map,
    t: Option<&'a Value>,
    what: &'a str,
    names: &'a [Option<&'a Value>],
}

/// A version of a record that an upload withdraws: its server, when, and the names it has
struct Gone<'a> {
    server: Option<&'a str>,
    at: Option<&'a str>,
    names: HashSet<String>,
}

struct Notes<'a> {
    store: &'a Store<'a>,
    versions: HashMap<String, Vec<Gone<'a>>>,
    /// (its day, what it is)
    found: BTreeSet<(String, String)>,
    looks: Looks,
}

impl Notes<'_> {
    /// A record here under a key the upload withdraws, noted where it is the same and no newer
    fn met(&mut self, key: &str, seen: &Seen<'_>) -> Result<(), LogicError> {
        let Seen {
            record,
            import,
            here,
            t,
            what,
            names,
        } = *seen;
        let b = source_of(record, self.store.bases.get(&import).copied());
        let names: Vec<String> = names.iter().map(|y| same_words(&pstr_or(*y))).collect();
        for v in self.versions.get(key).into_iter().flatten() {
            self.looks.spend(1)?;
            let mut ver = Map::new();
            for (k, x) in [("server", v.server), ("at", v.at)] {
                if let Some(x) = x {
                    ver.insert(k, Value::Str(x.to_owned()));
                }
            }
            let mut held = Map::new();
            held.insert(VER, Value::Object(ver.clone()));
            let a = source_of(&held, None);
            let other = !a.is_empty() && !b.is_empty() && a != b;
            let newer = age(Some(&ver), Some(here)) == Some(true);
            let known = !a.is_empty() && !b.is_empty() || names.iter().any(|n| v.names.contains(n));
            if !pycompat::text::strip(what).is_empty() && !other && !newer && known {
                let day = pycompat::text::first(&pstr_or(t), 10).to_owned();
                self.found.insert((day, what.to_owned()));
            }
        }
        Ok(())
    }
}

/// The review's note on the records here that the upload says were entered in error, cancelled or withdrawn (`gone`:
/// `[{"key", "server", "at", "what": [its names]}]` of an importer), or none. They're named, never taken out.
pub fn withdrawn(store: &Store<'_>, gone: &Value) -> Result<Option<String>, LogicError> {
    let mut versions: HashMap<String, Vec<Gone<'_>>> = HashMap::new();
    for g in maps(Some(gone)) {
        let Some(Value::Str(key)) = g.get("key") else {
            continue;
        };
        if !record_key(key) {
            continue;
        }
        let text = |k: &str| match g.get(k) {
            Some(Value::Str(s)) => Some(s.as_str()),
            _ => None,
        };
        let names = || -> HashSet<String> {
            list(g.get("what"))
                .iter()
                .filter_map(|x| match x {
                    Value::Str(x) => Some(same_words(x)),
                    _ => None,
                })
                .collect()
        };
        let one = || Gone {
            server: text("server"),
            at: text("at"),
            names: names(),
        };
        versions.entry(key.clone()).or_default().push(one());
        if text("server").is_some_and(|s| !s.is_empty()) && plain(key) {
            let stable = stable_source(g.get("server"));
            versions
                .entry(with_source(key, stable))
                .or_default()
                .push(one());
        }
    }
    if versions.is_empty() {
        return Ok(None);
    }
    let mut keys: Vec<String> = versions.keys().cloned().collect();
    keys.sort();
    let mut notes = Notes {
        store,
        versions,
        found: BTreeSet::new(),
        looks: Looks::default(),
    };
    for key in &keys {
        for e in store.events_keyed(key) {
            let x = e.body().as_map().cloned().unwrap_or_default();
            if matches!(x.get("k"), Some(Value::Str(k)) if k == "lab" || k == "labitem") {
                continue;
            }
            let here = version(&x).cloned().unwrap_or_default();
            let title = pstr_or(x.get("title"));
            let named = x.get("title");
            notes.met(
                key,
                &Seen {
                    record: &x,
                    import: e.import,
                    here: &here,
                    t: x.get("t"),
                    what: &title,
                    names: &[named, named],
                },
            )?;
        }
    }
    if keys.iter().any(|k| k.contains('/')) {
        // a result is found by its row's own record
        let imports: BTreeSet<i64> = store.imports.iter().map(|i| i.id).collect();
        for e in store.lab_items(&imports) {
            let detail = e.detail();
            let rows = list(get(detail, "rows"));
            for (n, k) in list(get(detail, "keys")).iter().enumerate() {
                let (Value::Str(k), Some(row)) = (k, rows.get(n)) else {
                    continue;
                };
                if !notes.versions.contains_key(k) {
                    continue;
                }
                let cells = items(row);
                let what: Vec<String> = cells
                    .iter()
                    .take(3)
                    .filter(|x| crate::calc::units::truthy(Some(x)))
                    .map(|x| pstr(Some(x)))
                    .collect();
                let x = e.body().as_map().cloned().unwrap_or_default();
                let here = row_version(e.body(), Some(k), n);
                notes.met(
                    k,
                    &Seen {
                        record: &x,
                        import: e.import,
                        here: &here,
                        t: x.get("t"),
                        what: &what.join(" "),
                        names: &[cells.first()],
                    },
                )?;
            }
        }
    }
    for import in &store.imports {
        for entries in meta_lists(&import.meta).into_values() {
            for x in entries.iter().filter_map(Value::as_map) {
                let Some(Value::Str(key)) = x.get("key") else {
                    continue;
                };
                if !notes.versions.contains_key(key) {
                    continue;
                }
                let kin = x.get("relation");
                let what = match kin {
                    Some(v) if crate::calc::units::truthy(Some(v)) => {
                        format!("Family history: {}", pstr(kin))
                    }
                    _ => pstr_or(either(x, "name", "title")),
                };
                let here = version(x).cloned().unwrap_or_default();
                let names = [x.get("name"), x.get("title"), x.get("substance"), kin];
                notes.met(
                    key,
                    &Seen {
                        record: x,
                        import: import.id,
                        here: &here,
                        t: either(x, "date", "t"),
                        what: &what,
                        names: &names,
                    },
                )?;
            }
        }
    }
    Ok(note(notes.found))
}

fn note(found: BTreeSet<(String, String)>) -> Option<String> {
    let n = found.len();
    if n == 0 {
        return None;
    }
    let one = |(t, what): &(String, String)| match t.is_empty() {
        true => what.clone(),
        false => format!("{what} ({t})"),
    };
    let listed: Vec<String> = found.iter().take(10).map(one).collect();
    let more = match n > 10 {
        true => format!(" and {} more", n - 10),
        false => String::new(),
    };
    let (records, are, them, they) = match n {
        1 => ("record", "is", "it", "it is"),
        _ => ("records", "are", "them", "they are"),
    };
    Some(format!(
        "{n} {records} already here {are} marked as cancelled, withdrawn or entered in error in this upload: {}{more}. \
         Adding it leaves {them} here as {they}.",
        listed.join("; ")
    ))
}
