//! The results of an upload being reviewed that are possibly the same as one in the profile from another import

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use pycompat::json::Value;

use super::lookup::{Near, Set};
use super::{About, At, Held, LISTED, PAIRS_MOST, Read, days, describe, matched, result_key, when};
use crate::calc::units::{self, truthy};
use crate::error::{Limit, LogicError};
use crate::labs::points;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records, Series};
use crate::snapshot::unread::Unread;

/// The series of the upload left out, and by series the results
type Left = (BTreeSet<usize>, BTreeMap<usize, BTreeSet<usize>>);

/// A day and a test: its name, or its code
type Bucket = (String, bool, String);

fn tests(about: &About) -> Vec<(bool, String)> {
    let mut tests = vec![(false, about.lower.to_string())];
    tests.extend(about.code.as_ref().map(|code| (true, code.to_string())));
    tests
}

/// The profile's results of each day and test
fn buckets(set: &Set<'_>) -> HashMap<Bucket, Vec<At>> {
    let mut out: HashMap<Bucket, Vec<At>> = HashMap::new();
    for (i, (about, reads)) in set.about.iter().zip(&set.reads).enumerate() {
        let tests = tests(about);
        for (n, read) in reads.iter().enumerate() {
            for day in &read.days {
                for (code, test) in &tests {
                    let at = (day.to_string(), *code, test.clone());
                    out.entry(at).or_default().push((i, n));
                }
            }
        }
    }
    out
}

/// What one side of a pair says, for the page
fn side(series: &Map, point: &[Value]) -> Map {
    let mut out = Map::new();
    out.insert("imp", Value::Null);
    out.insert("name", series.get("name").cloned().unwrap_or(Value::Null));
    out.insert("t", point.first().cloned().unwrap_or(Value::Null));
    out.insert("value", Value::Str(Held::list(point).reported()));
    let unit = series.get("unit").filter(|u| truthy(Some(u)));
    out.insert("unit", unit.cloned().unwrap_or(Value::Str(String::new())));
    out
}

/// The results of `data` that are possibly the same as one in `records` from another import: `[{ref:
/// "m:<series>:<point>", name, t, value, unit, other, key, other_key}]`, `key` and `other_key` what a decision is
/// saved under. `left`: what isn't asked about.
pub fn for_preview(
    records: &Records,
    data: &Value,
    left: &Left,
    ctx: &Ctx<'_>,
) -> Result<Vec<Value>, LogicError> {
    let names = &ctx.shelf.labs;
    let old = &records.labs;
    let set = Set::of(old, names);
    let buckets = buckets(&set);
    let sources = match records.rest.get("imports") {
        Some(Value::Object(sources)) => Some(sources),
        _ => None,
    };
    let labs = match data {
        Value::Object(data) => match data.get("labs") {
            Some(Value::Array(labs)) => labs.as_slice(),
            _ => &[],
        },
        _ => &[],
    };
    // each day and test's results looked up by what a match compares, once for each rule asked with
    let mut near: HashMap<(Bucket, Option<&'static str>), Near> = HashMap::new();
    let mut work = 0;
    let mut out = Vec::new();
    for (i, series) in labs.iter().enumerate() {
        let Value::Object(series) = series else {
            continue;
        };
        if left.0.contains(&i) {
            continue;
        }
        let drop = left.1.get(&i);
        let header: Map = series
            .iter()
            .filter(|(k, _)| !matches!(k.as_str(), "pts" | "txt"))
            .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
            .collect();
        let read_as = Series::read(header.clone(), &mut Unread::default());
        let mut about = About::of(&read_as, names);
        about.imp = None;
        let rule = units::unit_rule(&about.canon);
        let tests = tests(&about);
        let points = match series.get("pts") {
            Some(Value::Array(points)) => points.as_slice(),
            _ => &[],
        };
        for (n, point) in points.iter().enumerate() {
            let Value::Array(cells) = point else { continue };
            if cells.is_empty() || drop.is_some_and(|d| d.contains(&n)) {
                continue;
            }
            let held = Held::list(cells);
            let time = when(&held.t);
            let read = Read {
                value: held.value(),
                days: days(&held.t, time.as_ref()),
                when: time,
                key: None,
            };
            let mut hit = None;
            let looked = read.days.iter().flat_map(|day| {
                tests
                    .iter()
                    .map(move |t| (day.to_string(), t.0, t.1.clone()))
            });
            for at in looked {
                let Some(held) = buckets.get(&at) else {
                    continue;
                };
                let near = near
                    .entry((at, rule))
                    .or_insert_with(|| set.near(held, &HashSet::new(), Some(rule)));
                let before = near.work;
                let mut found = BTreeSet::new();
                set.look_for(near, &about, &read, None, &mut |_, _| false, &mut found)?;
                work += near.work - before;
                if work > PAIRS_MOST {
                    return Err(LogicError::TooMuch(Limit::Pairs));
                }
                hit = found.into_iter().find(|&place| {
                    set.get(place)
                        .is_some_and(|(b, y)| matched(&about, &read, b, y))
                });
                if hit.is_some() {
                    break;
                }
            }
            let Some((j, m)) = hit else { continue };
            let Some((other, q)) = old.get(j).and_then(|o| Some((o, o.points.get(m)?))) else {
                continue;
            };
            let (Ok(key), Some(other_key)) = (points::key(&read_as, point), result_key(other, m))
            else {
                continue;
            };
            let mut theirs = describe(other, q);
            let imp = theirs
                .get("imp")
                .map_or_else(String::new, pycompat::json::py_str);
            let source = match sources.and_then(|s| s.get(&imp)) {
                Some(Value::Object(source)) => Some(source),
                _ => None,
            };
            let label = source
                .and_then(|s| s.get("label"))
                .filter(|l| truthy(Some(l)));
            theirs.insert("label", label.cloned().unwrap_or(Value::Str(String::new())));
            let saved = source.and_then(|s| s.get("at")).cloned();
            theirs.insert("at", saved.unwrap_or(Value::Null));
            let mine = side(series, cells);
            let mut entry = Map::new();
            entry.insert("ref", Value::Str(format!("m:{i}:{n}")));
            for (k, v) in mine.iter() {
                entry.insert(k.as_str().to_owned(), v.clone());
            }
            entry.insert("other", Value::Object(theirs));
            entry.insert("key", Value::Str(key));
            entry.insert("other_key", Value::Str(other_key));
            out.push(Value::Object(entry));
        }
    }
    Ok(out)
}

/// [`for_preview`]'s list as the page sees it: no point keys
pub fn public(items: &[Value]) -> Vec<Value> {
    let one = |item: &Value| match item {
        Value::Object(item) => Value::Object(
            item.iter()
                .filter(|(k, _)| !matches!(k.as_str(), "key" | "other_key"))
                .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                .collect(),
        ),
        other => other.clone(),
    };
    items.iter().take(LISTED).map(one).collect()
}
