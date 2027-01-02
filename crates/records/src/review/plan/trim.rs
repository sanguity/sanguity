//! The upload without what's here already: what saving it would save

use std::collections::{BTreeSet, HashSet};

use pycompat::json::Value;

use super::Dups;
use super::dups::int;
use super::source::{own_date, versioned, versions};
use super::words::*;
use crate::import::payments::{BEFORE, REREAD};
use crate::labs::shown::days_counted;
use crate::snapshot::records::{Event, Map};
use crate::snapshot::unread::Unread;

/// A labitem kept for some of its rows only: its abn their flagged ones
fn flagged(event: &mut Map, rows: &[Value]) {
    let n = rows
        .iter()
        .filter(|r| {
            items(r)
                .get(4)
                .is_some_and(|f| crate::calc::units::truthy(Some(f)))
        })
        .count();
    event.remove("abn");
    if n > 0 {
        event.insert("abn", int(n));
    }
}

/// A copy of `data` without the duplicates of `dups`: a result event kept for some of its rows only with those, and a
/// lab day that lost some said for what it holds
pub fn trim(data: &Value, dups: &Dups) -> Value {
    let mut out: Map = data.as_map().map(|d| without(d, &ROWS)).unwrap_or_default();
    let skip = &dups.events;
    let mut events: Vec<Value> = list(get(data, "events"))
        .iter()
        .filter(|e| !matches!(e, Value::Object(e) if skip.contains(&pstr(e.get("id")))))
        .cloned()
        .collect();
    let mut details = Map::new();
    let mut less: BTreeSet<String> = BTreeSet::new();
    for (k, d) in get(data, "details")
        .and_then(Value::as_map)
        .into_iter()
        .flat_map(Map::iter)
    {
        let k = k.as_str();
        if skip.contains(k) {
            continue;
        }
        let mut d = d.clone();
        let part = dups.rows.get(k);
        if let Value::Object(held) = &mut d {
            let day = matches!(held.get("type"), Some(Value::Str(t)) if t == "labday");
            if day && let Some(Value::Array(ids)) = held.get_mut("ids") {
                let had = ids.len();
                ids.retain(|i| !skip.contains(&pstr(Some(i))));
                if ids.len() < had || ids.iter().any(|i| dups.rows.contains_key(&pstr(Some(i)))) {
                    less.insert(k.to_owned());
                }
            } else if let Some(part) = part {
                for field in ["rows", "keys"] {
                    if let Some(Value::Array(items)) = held.get_mut(field) {
                        let mut r = 0;
                        items.retain(|_| {
                            r += 1;
                            part.contains(&(r - 1))
                        });
                    }
                }
            }
        }
        details.insert(k.to_owned(), d);
    }
    for e in &mut events {
        if let Value::Object(e) = e {
            let id = pstr(e.get("id"));
            if dups.rows.contains_key(&id)
                && let Some(Value::Array(rows)) = details.get(&id).and_then(|d| get(d, "rows"))
            {
                flagged(e, rows);
            }
        }
    }
    if !less.is_empty() {
        let mut unread = Unread::default();
        let mut read: Vec<Event> = events
            .iter()
            .filter_map(Value::as_map)
            .map(|e| Event::read(e.clone(), &mut unread))
            .collect();
        days_counted(&mut read, &details, &less);
        let mut read = read.into_iter();
        for e in &mut events {
            if matches!(e, Value::Object(_))
                && let Some(said) = read.next()
            {
                *e = Value::Object(said.write());
            }
        }
    }
    let costs: Vec<Value> = list(get(data, "costs"))
        .iter()
        .filter(|c| {
            !matches!(c, Value::Object(c) if c.get("id").is_some_and(|id| *id != Value::Null)
                && skip.contains(&pstr(c.get("id"))))
        })
        .cloned()
        .collect();
    let labs = labs(data, dups);
    out.insert("events", Value::Array(events));
    out.insert("details", Value::Object(details));
    out.insert("costs", Value::Array(costs));
    out.insert("labs", Value::Array(labs));
    for (path, drop) in &dups.meta {
        if drop.is_empty() {
            continue;
        }
        if let Some(items) = list_under(&mut out, path) {
            let mut n = 0;
            items.retain(|_| {
                n += 1;
                !drop.contains(&(n - 1))
            });
        }
    }
    // each record saved says the date of the upload it came in where its importer says none
    let own = own_date(data);
    let mine = |x: &mut Value| {
        if let Value::Object(x) = x
            && versions(x)
        {
            *x = versioned(x, own.as_deref());
        }
    };
    let mut paths: Vec<String> = meta_lists(&out).into_keys().collect();
    paths.push("events".to_owned());
    for path in paths {
        list_mut(&mut out, &path)
            .into_iter()
            .flatten()
            .for_each(mine);
    }
    // what finds a payment saved earlier is never saved
    if let Some(Value::Object(paid)) = out.get_mut("outOfPocket")
        && let Some(Value::Array(payments)) = paid.get_mut("payments")
    {
        for x in payments {
            if let Value::Object(x) = x {
                x.remove(BEFORE);
                x.remove(REREAD);
            }
        }
    }
    for e in list_mut(&mut out, "events").into_iter().flatten() {
        if let Value::Object(e) = e {
            e.remove(REREAD);
        }
    }
    Value::Object(out)
}

fn labs(data: &Value, dups: &Dups) -> Vec<Value> {
    let mut labs = Vec::new();
    for (i, s) in list(get(data, "labs")).iter().enumerate() {
        let Value::Object(s) = s else {
            labs.push(s.clone());
            continue;
        };
        if dups.series.contains(&i) {
            continue;
        }
        let mut drop_points: HashSet<usize> = HashSet::new();
        drop_points.extend(dups.points.get(&i).into_iter().flatten());
        drop_points.extend(dups.updates.get(&i).into_iter().flat_map(|u| u.keys()));
        let drop_texts = dups.txt.get(&i);
        let left = |field: &str, drop: &dyn Fn(usize) -> bool| -> Vec<Value> {
            list(s.get(field))
                .iter()
                .enumerate()
                .filter(|(n, _)| !drop(*n))
                .map(|(_, p)| p.clone())
                .collect()
        };
        let points = left("pts", &|n| drop_points.contains(&n));
        let texts = left("txt", &|n| drop_texts.is_some_and(|d| d.contains(&n)));
        let held = !list(s.get("pts")).is_empty() || !list(s.get("txt")).is_empty();
        if held && points.is_empty() && texts.is_empty() {
            continue; // every result in it is there already
        }
        let mut s = without(s, &[SPECIMEN_RECORDS]);
        let n = int(points.len());
        s.insert("pts", Value::Array(points));
        s.insert("n", n);
        if s.get("txt").is_some() {
            s.insert("txt", Value::Array(texts));
        }
        labs.push(Value::Object(s));
    }
    labs
}

/// Whether saving `trimmed` would add any records
pub fn adds_anything(trimmed: &Value) -> bool {
    let some = |key: &str| !list(get(trimmed, key)).is_empty();
    some("events")
        || some("costs")
        || maps(get(trimmed, "labs")).next().is_some()
        || trimmed
            .as_map()
            .is_some_and(|t| meta_lists(t).values().any(|items| !items.is_empty()))
}
