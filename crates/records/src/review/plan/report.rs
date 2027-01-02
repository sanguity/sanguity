//! What the review page is told of an upload: what's new, a few of it, and the duplicates

use std::collections::{BTreeMap, BTreeSet, HashMap};

use indexmap::IndexMap;
use pycompat::json::Value;
use pycompat::number::{format_fixed, format_g};
use pycompat::text::{decimal, first};

use super::dups::int;
use super::source::is_day;
use super::trim::{adds_anything, trim};
use super::words::*;
use super::{Dups, Update, changes, updates};
use crate::calc::units::{self, truthy};
use crate::snapshot::records::Map;

/// Duplicates listed for the page, at most
const ITEMS_SHOWN: usize = 500;
/// What's new shown on the review screen, of each kind
const SAMPLES: usize = 3;

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn made<const N: usize>(entries: [(&'static str, Value); N]) -> Map {
    entries.into_iter().collect()
}

fn counts(of: BTreeMap<String, usize>) -> Value {
    Value::Object(of.into_iter().map(|(k, n)| (k, int(n))).collect())
}

fn total(of: &BTreeMap<String, usize>) -> usize {
    of.values().sum()
}

/// What an upload brought: events by kind, lab series and results, the profile-wide lists' entries, and the first and
/// last day it covers
pub fn summarise(data: &Value) -> Map {
    let shown = maps(get(data, "events")).filter(|e| !truthy(e.get("hidden")));
    let mut kinds: BTreeMap<String, usize> = BTreeMap::new();
    for e in shown {
        *kinds.entry(pstr(e.get("k"))).or_default() += 1;
    }
    let labs: Vec<&Map> = maps(get(data, "labs")).collect();
    let day = |v: Option<&Value>| first(&pstr(v), 10).to_owned();
    let mut days: Vec<String> = maps(get(data, "events"))
        .filter(|e| truthy(e.get("t")))
        .map(|e| day(e.get("t")))
        .collect();
    days.extend(
        labs.iter()
            .flat_map(|s| list(s.get("pts")))
            .filter_map(|p| items(p).first())
            .filter(|t| truthy(Some(t)))
            .map(|t| day(Some(t))),
    );
    let pays: Vec<&Map> = maps(get(data, "outOfPocket").and_then(|o| get(o, "payments"))).collect();
    days.extend(
        pays.iter()
            .filter(|p| truthy(p.get("d")))
            .map(|p| day(p.get("d"))),
    );
    days.retain(|d| is_day(d));
    let results = labs
        .iter()
        .map(|s| list(s.get("pts")).len() + list(s.get("txt")).len())
        .sum();
    let mut out = made([
        ("events", int(total(&kinds))),
        ("kinds", counts(kinds)),
        ("series", int(labs.len())),
        ("results", int(results)),
    ]);
    let allergy = |p: &&Map| matches!(p.get("type"), Some(Value::Str(t)) if t == "Allergy");
    let probs: Vec<&Map> = maps(get(data, "problems")).collect();
    let allergies = probs.iter().filter(|p| allergy(p)).count();
    for (name, n) in [
        ("allergies", allergies),
        ("problems", probs.len() - allergies),
        ("upcoming", maps(get(data, "upcoming")).count()),
        ("payments", pays.len()),
        ("family", maps(get(data, "familyHistory")).count()),
    ] {
        if n > 0 {
            out.insert(name, int(n));
        }
    }
    let range = match (days.iter().min(), days.iter().max()) {
        (Some(from), Some(to)) => Value::Object(made([("from", text(from)), ("to", text(to))])),
        _ => Value::Null,
    };
    made([("counts", Value::Object(out)), ("range", range)])
}

/// The latest few, by their time
fn latest<T>(mut rows: Vec<(String, T)>) -> Vec<(String, T)> {
    rows.sort_by(|a, b| b.0.cmp(&a.0));
    rows.truncate(SAMPLES);
    rows
}

fn titled(rows: Vec<(String, String)>) -> Value {
    let one = |(t, title): (String, String)| {
        Value::Object(made([("t", text(t)), ("title", text(title))]))
    };
    Value::Array(latest(rows).into_iter().map(one).collect())
}

/// A result's value as the review's samples say it: as reported, else its number where the value as reported has more
/// in it than its number
fn sample_value(p: &Value) -> String {
    let all = items(p);
    let shown = match all.get(5) {
        None | Some(Value::Null) => String::new(),
        value => pstr(value),
    };
    let x = units::number(&num(all.get(1)));
    match x {
        Some(x)
            if shown.is_empty()
                || shown.chars().any(|c| decimal(c).is_some()) && !reads_as(p, &shown, x) =>
        {
            format_g(x, 6)
        }
        _ => shown,
    }
}

/// Whether the value as reported reads as the number
fn reads_as(p: &Value, shown: &str, x: f64) -> bool {
    let t = items(p).first().cloned().unwrap_or(Value::Null);
    let sent = Value::Array(vec![t, text(shown)]);
    text_read(&sent).iter().any(|r| f64::from_bits(r.2) == x)
}

/// A family history entry as the review lists it
fn relative(x: &Map) -> String {
    let had: Vec<String> = maps(x.get("conditions"))
        .filter(|c| truthy(c.get("name")))
        .map(|c| pstr(c.get("name")))
        .collect();
    let who = match x.get("relation") {
        r if truthy(r) => pstr(r),
        _ => "Relative".to_owned(),
    };
    match had.is_empty() {
        true => who,
        false => format!("{who} · {}", had.join(", ")),
    }
}

/// `f"{a:,.2f}"` of an amount that isn't negative
fn grouped(a: f64) -> String {
    let fixed = format_fixed(a, 2);
    let (whole, rest) = fixed.split_once('.').unwrap_or((&fixed, ""));
    if !whole.bytes().all(|b| b.is_ascii_digit()) {
        return fixed;
    }
    let mut out = String::new();
    for (n, c) in whole.chars().enumerate() {
        if n > 0 && (whole.len() - n) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    match rest.is_empty() {
        true => out,
        false => format!("{out}.{rest}"),
    }
}

/// A payment, by who was paid and how much
fn paid(p: &Map) -> String {
    let a = match p.get("amount") {
        Some(v) => units::number(v).unwrap_or(0.0),
        None => 0.0,
    };
    let sum = match a >= 0.0 {
        true => format!("${}", grouped(a)),
        false => format!("${} refund", grouped(-a)),
    };
    format!("{} · {sum}", pstr_or(p.get("payee")))
}

/// A few of what's new, latest first
pub fn samples(new: &Value) -> Map {
    let day = |v: Option<&Value>| first(&pstr_or(v), 10).to_owned();
    let mut by_kind: BTreeMap<String, Vec<(String, String)>> = BTreeMap::new();
    for e in maps(get(new, "events")).filter(|e| !truthy(e.get("hidden"))) {
        let row = (pstr_or(e.get("t")), pstr_or(e.get("title")));
        by_kind.entry(pstr(e.get("k"))).or_default().push(row);
    }
    // (time, (name, the point or the text, unit))
    let mut results: Vec<(String, (String, Value, bool, String))> = Vec::new();
    for s in maps(get(new, "labs")) {
        let name = pstr_or(s.get("name"));
        for p in list(s.get("pts")) {
            if let Some(t) = items(p).first() {
                let unit = pstr_or(s.get("unit"));
                results.push((pstr(Some(t)), (name.clone(), p.clone(), true, unit)));
            }
        }
        for t in list(s.get("txt")) {
            if let [at, value, ..] = items(t) {
                let value = text(pstr(Some(value)));
                results.push((pstr(Some(at)), (name.clone(), value, false, String::new())));
            }
        }
    }
    let results = latest(results)
        .into_iter()
        .map(|(t, (name, value, point, unit))| {
            let value = match point {
                true => text(sample_value(&value)),
                false => value,
            };
            Value::Object(made([
                ("t", text(t)),
                ("name", text(name)),
                ("value", value),
                ("unit", text(unit)),
            ]))
        })
        .collect();
    let probs = |allergy: bool| {
        let rows = maps(get(new, "problems"))
            .filter(|p| matches!(p.get("type"), Some(Value::Str(t)) if t == "Allergy") == allergy)
            .map(|p| (day(p.get("date")), pstr_or(p.get("name"))))
            .collect();
        titled(rows)
    };
    let events = by_kind.into_iter().map(|(k, rows)| (k, titled(rows)));
    let upcoming = maps(get(new, "upcoming"))
        .map(|u| (pstr_or(u.get("t")), pstr_or(u.get("title"))))
        .collect();
    let lists = new.as_map().map(meta_lists).unwrap_or_default();
    let payments = lists
        .get("outOfPocket.payments")
        .into_iter()
        .flat_map(|l| l.iter())
        .filter_map(Value::as_map)
        .map(|p| (day(p.get("d")), paid(p)))
        .collect();
    let family = maps(get(new, "familyHistory"))
        .map(|x| (day(x.get("date")), relative(x)))
        .collect();
    made([
        ("events", Value::Object(events.collect())),
        ("results", Value::Array(results)),
        ("allergies", probs(true)),
        ("problems", probs(false)),
        ("upcoming", titled(upcoming)),
        ("payments", titled(payments)),
        ("family", titled(family)),
    ])
}

fn range_said(p: &Value) -> String {
    let said = said_of(p);
    let (lo, hi) = (units::number(&said.lo), units::number(&said.hi));
    let edge = !said.edge.is_empty();
    match (lo, hi) {
        (Some(lo), Some(hi)) => format!("{}–{}", format_g(lo, 6), format_g(hi, 6)),
        (Some(lo), None) => format!("{}{}", if edge { ">" } else { "≥" }, format_g(lo, 6)),
        (None, Some(hi)) => format!("{}{}", if edge { "<" } else { "≤" }, format_g(hi, 6)),
        (None, None) => String::new(),
    }
}

/// An item of a list of the review, sorted by its time and title
type Item = (String, String, Map);

fn sorted(mut items: Vec<Item>) -> Vec<Value> {
    items.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
    items
        .into_iter()
        .take(ITEMS_SHOWN)
        .map(|(.., item)| Value::Object(item))
        .collect()
}

/// The results here that the upload's say something else of. `does`: what an item's ref asks of
/// [`keep`](super::keep).
fn results_said(
    data: &Value,
    dups: &Dups,
    which: &BTreeMap<usize, BTreeMap<usize, Vec<Update>>>,
    does: &str,
) -> Value {
    let mut out: Vec<Item> = Vec::new();
    let labs = list(get(data, "labs"));
    for (&i, ns) in which {
        let Some(s) = labs.get(i) else { continue };
        for &n in ns.keys() {
            let was = dups.was.get(&i).and_then(|of| of.get(&n));
            let (Some(p), Some((q, unsure))) = (list(get(s, "pts")).get(n), was) else {
                continue;
            };
            let flag = |x: &Value| pstr_or(items(x).get(4));
            let what: Vec<Value> = [
                ("value", sample_value(q), sample_value(p)),
                ("range", range_said(q), range_said(p)),
                ("flag", flag(q), flag(p)),
            ]
            .into_iter()
            .filter(|(_, a, b)| a != b)
            .map(|(f, a, b)| Value::Array(vec![text(f), text(a), text(b)]))
            .collect();
            let t = pstr(items(p).first());
            let title = pstr_or(get(s, "name"));
            let mut item = made([
                ("ref", text(format!("{does}:r{i}-{n}"))),
                ("kind", text("results")),
                ("t", text(&t)),
                ("title", text(&title)),
                ("what", Value::Array(what)),
            ]);
            if *unsure {
                item.insert("unsure", Value::Bool(true));
            }
            out.push((t, title, item));
        }
    }
    Value::Array(sorted(out))
}

fn kind_of(path: &str, x: &Map) -> String {
    match path {
        "problems" => match x.get("type") {
            Some(Value::Str(t)) if t == "Allergy" => "allergy",
            _ => "problem",
        },
        "familyHistory" => "family",
        path => path,
    }
    .to_owned()
}

/// `str(a or b or ... or "")`
fn first_of(x: &Map, keys: &[&str]) -> String {
    let found = keys
        .iter()
        .find_map(|k| x.get(k).filter(|v| truthy(Some(v))));
    pstr_or(found)
}

fn item(reference: Value, kind: &str, t: &str, title: &str) -> Map {
    made([
        ("ref", reference),
        ("kind", text(kind)),
        ("t", text(t)),
        ("title", text(title)),
    ])
}

/// The duplicates skipped, listed: events and results with a ref to keep one anyway, entries of lists with none
fn skipped(
    data: &Value,
    dups: &Dups,
    events: &IndexMap<String, &Map>,
) -> (Vec<Item>, BTreeMap<String, usize>, usize) {
    let mut items_: Vec<Item> = Vec::new();
    let mut kinds: BTreeMap<String, usize> = BTreeMap::new();
    for (id, e) in events {
        if !dups.events.contains(id) || dups.changed.events.contains(id) || truthy(e.get("hidden"))
        {
            continue;
        }
        *kinds.entry(pstr(e.get("k"))).or_default() += 1;
        let (t, title) = (pstr_or(e.get("t")), pstr_or(e.get("title")));
        let listed = item(text(format!("e:{id}")), &pstr(e.get("k")), &t, &title);
        items_.push((t, title, listed));
    }
    let mut results = 0;
    for (i, s) in list(get(data, "labs")).iter().enumerate() {
        if !matches!(s, Value::Object(_)) {
            continue;
        }
        let count = |of: &super::Places| of.get(&i).map_or(0, BTreeSet::len);
        let n = count(&dups.points) + count(&dups.txt);
        if n == 0 {
            continue;
        }
        results += n;
        let mut days: Vec<String> = [(&dups.points, "pts"), (&dups.txt, "txt")]
            .into_iter()
            .flat_map(|(of, field)| {
                let rows = list(get(s, field));
                let at = of.get(&i).into_iter().flatten();
                at.filter_map(|&k| items(rows.get(k)?).first())
            })
            .filter(|t| truthy(Some(t)))
            .map(|t| pstr(Some(t)))
            .collect();
        days.sort();
        let t = days.first().cloned().unwrap_or_default();
        let title = pstr_or(get(s, "name"));
        let mut listed = item(text(format!("s:{i}")), "results", &t, &title);
        listed.insert("n", int(n));
        if let Some(to) = days.last().filter(|to| **to != t) {
            listed.insert("to", text(to));
        }
        items_.push((t, title, listed));
    }
    let lists = data.as_map().map(meta_lists).unwrap_or_default();
    for (path, drop) in &dups.meta {
        let changed = dups.changed.meta.get(path);
        for &n in drop {
            if changed.is_some_and(|c| c.contains(&n)) {
                continue;
            }
            let Some(x) = lists
                .get(path)
                .and_then(|l| l.get(n))
                .and_then(Value::as_map)
            else {
                continue;
            };
            let t = first(&first_of(x, &["date", "t", "d"]), 10).to_owned();
            let title = match path.as_str() {
                "outOfPocket.payments" => paid(x),
                "familyHistory" => first_of(x, &["relation", "name", "title"]),
                _ => first_of(x, &["name", "title"]),
            };
            let listed = item(Value::Null, &kind_of(path, x), &t, &title);
            items_.push((t, title, listed));
        }
    }
    (items_, kinds, results)
}

/// What's updated in place: how many by kind, and each by name with what it changes
fn changed(data: &Value, dups: &Dups, events: &IndexMap<String, &Map>) -> Value {
    let lists = data.as_map().map(meta_lists).unwrap_or_default();
    let entry = |path: &str, n: usize| {
        lists
            .get(path)
            .and_then(|l| l.get(n))
            .and_then(Value::as_map)
    };
    let mut said: BTreeMap<String, usize> = BTreeMap::new();
    for e in dups.changed.events.iter().filter_map(|id| events.get(id)) {
        *said.entry(pstr(e.get("k"))).or_default() += 1;
    }
    for (path, ns) in &dups.changed.meta {
        for x in ns.iter().filter_map(|&n| entry(path, n)) {
            *said.entry(kind_of(path, x)).or_default() += 1;
        }
    }
    let mut ids: Vec<(String, &String, &Map)> = dups
        .changed
        .events
        .iter()
        .filter_map(|id| Some((pstr_or(events.get(id)?.get("t")), id, *events.get(id)?)))
        .collect();
    ids.sort_by(|a, b| (&a.0, a.1).cmp(&(&b.0, b.1)));
    let mut named: Vec<Value> = Vec::new();
    for (t, id, e) in ids {
        let rows = dups.changed.rows.get(id).into_iter().flatten();
        let what: Vec<Value> = rows.flat_map(|r| r.what.iter().cloned()).take(8).collect();
        let reference = text(format!("x:{id}"));
        let mut listed = item(reference, &pstr(e.get("k")), &t, &pstr_or(e.get("title")));
        listed.insert("what", Value::Array(what));
        named.push(Value::Object(listed));
    }
    let paths: BTreeMap<&String, &BTreeSet<usize>> = dups.changed.meta.iter().collect();
    for (path, ns) in paths {
        for &n in ns {
            let Some(x) = entry(path, n) else { continue };
            let t = first(&first_of(x, &["date", "t", "d"]), 10).to_owned();
            let title = match path.as_str() {
                "outOfPocket.payments" => paid(x),
                _ => first_of(x, &["name", "title"]),
            };
            let what = dups.changed.entries.get(&(path.clone(), n));
            let what = what.map(|e| e.what.clone()).unwrap_or_default();
            let reference = text(format!("x:{path}#{n}"));
            let mut listed = item(reference, &kind_of(path, x), &t, &title);
            listed.insert("what", Value::Array(what));
            named.push(Value::Object(listed));
        }
    }
    named.truncate(ITEMS_SHOWN);
    Value::Object(made([
        ("n", int(total(&said))),
        ("kinds", counts(said)),
        ("items", Value::Array(named)),
    ]))
}

/// For the page: what's new (counts and a few of each), the date range the upload covers, and the duplicates
pub fn report(data: &Value, dups: &Dups) -> Map {
    let new = trim(data, dups);
    let mut whole = summarise(data);
    let mut out = summarise(&new);
    if let Some(Value::Object(counts)) = out.get_mut("counts") {
        let documents = get(&new, "details")
            .and_then(Value::as_map)
            .into_iter()
            .flat_map(Map::iter)
            .filter(|(_, d)| {
                matches!(get(d, "type"), Some(Value::Str(t)) if t == "file")
                    && truthy(get(d, "url"))
            })
            .count();
        counts.insert("documents", int(documents));
    }
    out.insert("samples", Value::Object(samples(&new)));
    out.insert("range", whole.remove("range").unwrap_or(Value::Null));
    let events: IndexMap<String, &Map> = maps(get(data, "events"))
        .map(|e| (pstr(e.get("id")), e))
        .collect();
    let (items_, kinds, results) = skipped(data, dups, &events);
    let more = items_.len().saturating_sub(ITEMS_SHOWN);
    let all: usize = dups.meta.values().map(BTreeSet::len).sum();
    let updated: usize = dups.changed.meta.values().map(BTreeSet::len).sum();
    let mut brings: HashMap<&str, usize> = HashMap::new();
    for what in dups.brings.values().flat_map(BTreeMap::values) {
        *brings.entry(what).or_default() += 1;
    }
    let brings = brings.into_iter().map(|(k, n)| (k.to_owned(), n)).collect();
    let duplicates = made([
        ("events", int(total(&kinds))),
        ("kinds", counts(kinds)),
        ("results", int(results)),
        ("other", int(all.saturating_sub(updated))),
        ("changed", changed(data, dups, &events)),
        ("items", Value::Array(sorted(items_))),
        ("more", int(more)),
        ("copies", int(dups.copies.values().map(BTreeSet::len).sum())),
        ("brings", counts(brings)),
        ("updates", int(updates(dups))),
        ("updated", results_said(data, dups, &dups.updates, "x")),
        ("older", results_said(data, dups, &dups.older, "u")),
    ]);
    out.insert("duplicates", Value::Object(duplicates));
    out.insert("total", whole.remove("counts").unwrap_or(Value::Null));
    let new = adds_anything(&new) || updates(dups) > 0 || changes(dups) > 0;
    out.insert("new", Value::Bool(new));
    out
}
