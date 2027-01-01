//! Lab results: each Observation's rows and points, one labitem event for each report or for each day's results that no
//! report lists, a lab event for each day, body weights, and the series the points make

use std::collections::BTreeMap;
use std::ops::Range;

use pycompat::json::{Object, Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{lower, strip};

use super::load::{Hit, weight};
use super::parse::{
    Event, Parse, count, field, joined, kind, object, part, records, shape, size, start,
    str_or_empty, text, withdrawn,
};
use super::ranges::{category, number};
use super::series::{Obs, point};
use super::value::{self, at, cap, codes, is_true, num, text_of};
use crate::import::ccda::heap;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop, clinical};
use crate::labs::build::day_sub;
use crate::labs::number::{Number, whole};
use crate::labs::row::block;

pub(super) const LOINC: &str = "http://loinc.org";
/// The source of a point whose laboratory isn't known
pub(super) const SOURCE: &str = "FHIR";
/// Body weight
const WEIGHT: [&str; 2] = ["29463-7", "3141-9"];

/// A record's key, made once and asked for many times: the dates that making it finds are noted each time
pub(super) struct KeyOnce<'s> {
    hit: Hit<'s>,
    made: Option<(String, Range<usize>)>,
}

impl<'s> KeyOnce<'s> {
    pub(super) fn new(hit: Hit<'s>) -> KeyOnce<'s> {
        KeyOnce { hit, made: None }
    }

    pub(super) fn get(&mut self, p: &mut Parse<'s>, b: &mut Budget) -> Result<&str, Stop> {
        match &self.made {
            Some((_, noted)) => {
                if !noted.is_empty() {
                    let again = p.seen.get(noted.clone()).unwrap_or_default().to_vec();
                    p.seen.extend(again);
                    p.hold_seen(b)?;
                }
            }
            None => {
                let from = p.seen.len();
                let key = p.key(self.hit, b)?;
                self.made = Some((key, from..p.seen.len()));
            }
        }
        Ok(self.made.as_ref().map_or("", |(key, _)| key))
    }
}

/// An Observation's time: `default` (its report's) where it gives none; none for one it gives that isn't on the
/// calendar or the clock, never the default in its place
fn time<'s>(
    p: &mut Parse<'s>,
    o: &Object,
    default: Option<&str>,
    b: &mut Budget,
) -> Result<Option<String>, Stop> {
    let mut given = at(o, "effectiveDateTime");
    if given.is_none() {
        given = part(o, "effectivePeriod")?.and_then(|period| at(period, "start"));
    }
    // read again for each report that lists the record: the date, and the report's where it gives none
    match given
        .or_else(|| at(o, "effectiveInstant"))
        .or_else(|| at(o, "issued"))
    {
        Some(given) => {
            b.cells(weight(given))?;
            p.iso(given, b)
        }
        None => {
            b.cells(default.map_or(0, |t| t.len() / 16))?;
            Ok(default.map(str::to_owned))
        }
    }
}

/// [`time`] with none of its dates noted
pub(super) fn time_unnoted<'s>(
    p: &mut Parse<'s>,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<Option<String>, Stop> {
    let from = p.seen.len();
    let o = p.object(hit)?;
    let out = time(p, o, None, b);
    p.seen.truncate(from);
    out
}

/// [`time`] of a record, noting its dates
pub(super) fn time_of<'s>(
    p: &mut Parse<'s>,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<Option<String>, Stop> {
    let o = p.object(hit)?;
    time(p, o, None, b)
}

/// The notes on an Observation: its Annotations (R4), else its comment (STU3), comments (DSTU2)
fn said_of(o: &Object) -> String {
    let notes = match field(o, "note") {
        Value::Array(notes) => value::notes(notes),
        _ => String::new(),
    };
    if !notes.is_empty() {
        return notes;
    }
    ["comment", "comments"]
        .iter()
        .find_map(|key| match field(o, key) {
            Value::Str(s) => Some(strip(s).to_owned()),
            _ => None,
        })
        .unwrap_or_default()
}

fn has_value(o: &Object) -> bool {
    o.keys().any(|k| k.as_str().starts_with("value"))
}

/// Whether an Observation is only its panel's heading: it names its results and has no value or note itself
fn heading(o: &Object) -> Result<bool, Stop> {
    let named = at(o, "hasMember").is_some()
        || super::parse::objects(o, "related")?
            .any(|x| matches!(field(x, "type"), Value::Str(kind) if kind == "has-member"));
    Ok(named
        && !(has_value(o)
            || at(o, "component").is_some()
            || at(o, "interpretation").is_some()
            || !said_of(o).is_empty()))
}

/// Whether a value that is a whole number is exactly some float
fn held_by_a_float(x: &Value) -> bool {
    match x {
        Value::Int(n) => n.to_f64().is_some_and(|f| format!("{f:.0}") == py_str(x)),
        _ => true,
    }
}

/// The value, where it isn't none, as the server holds it
pub(super) fn held<'a>(o: &'a Object, amount: &value::Amount<'a>) -> Value {
    if let Some(other) = amount.other {
        return other.clone();
    }
    if amount.number.is_none() {
        return Value::Null;
    }
    let given = match field(o, "valueQuantity") {
        Value::Object(q) if !matches!(field(q, "value"), Value::Null) => field(q, "value"),
        _ => field(o, "valueInteger"),
    };
    number(given)
}

pub(super) fn as_value(x: Number) -> Value {
    if x.whole {
        whole(x.value)
    } else {
        Value::Float(x.value)
    }
}

/// The rows of one report or of one day, and what is counted for them until their event is made
#[derive(Default)]
struct Rows {
    rows: Vec<Value>,
    keys: Vec<Value>,
    abnormal: usize,
    held: usize,
}

impl Rows {
    fn push(&mut self, row: Value, abnormal: bool, b: &mut Budget) -> Result<(), Stop> {
        // the row is counted here, and again with the detail it goes into
        let bytes = heap(&row) + RESULT_BYTES;
        b.hold(bytes)?;
        self.held += bytes;
        self.rows.push(row);
        self.abnormal += usize::from(abnormal);
        Ok(())
    }
}

/// An Observation's detail rows, one for each component of a panel such as a blood pressure; none for one whose date
/// isn't on the calendar. One with no date takes `default`, its report's.
fn observation<'s>(
    p: &mut Parse<'s>,
    hit: Hit<'s>,
    panel: &str,
    src: &Value,
    default: Option<&str>,
    out: &mut Rows,
    b: &mut Budget,
) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let whole = size(o);
    b.cells(whole)?;
    let Some(t) = time(p, o, default, b)? else {
        return Ok(());
    };
    let components = at(o, "component");
    let parts = components.is_some() && !has_value(o);
    if !parts && heading(o)? {
        return Ok(());
    }
    let mut obs = Obs {
        o,
        hit,
        key: KeyOnce::new(hit),
        patient: p.whose(hit)?,
        t: &t,
        panel,
        src,
        own: whole.saturating_sub(components.map_or(0, weight)),
    };
    let named = |cc: &Value| -> Result<Value, Stop> {
        let name = text_of(cc).map_err(|_| shape())?;
        Ok(if is_true(name) {
            name.clone()
        } else {
            text("Result")
        })
    };
    if parts {
        for c in records(o, "component")? {
            let Value::Object(c) = c else {
                return Err(shape());
            };
            b.cells(obs.own)?;
            let code = field(c, "code");
            let (row, abnormal) = point(p, &mut obs, &named(code)?, code, c, b)?;
            out.push(row, abnormal, b)?;
        }
    } else {
        let code = field(o, "code");
        let (row, abnormal) = point(p, &mut obs, &named(code)?, code, o, b)?;
        out.push(row, abnormal, b)?;
    }
    Ok(())
}

/// A vital sign's Observation: its points, its rows left unused
fn vital<'s>(p: &mut Parse<'s>, hit: Hit<'s>, src: &Value, b: &mut Budget) -> Result<(), Stop> {
    let mut rows = Rows::default();
    observation(p, hit, "Vitals", src, None, &mut rows, b)?;
    b.release(rows.held);
    Ok(())
}

/// A text, "" for what counts as false
fn written(v: &Value) -> Result<&str, Stop> {
    match v {
        Value::Str(s) => Ok(s),
        other if is_true(other) => Err(shape()),
        _ => Ok(""),
    }
}

/// What a labitem says of itself
pub(super) struct Labitem<'a> {
    pub key: String,
    pub t: &'a str,
    pub order: &'a Value,
    /// The conclusion of its report
    pub report: Value,
    pub provider: &'a Value,
    pub status: &'a str,
    /// Its laboratory
    pub lab: &'a Value,
    pub specimen: Value,
    /// The panel its results are put in, the order where none is given
    pub panel: Option<&'a str>,
}

/// The result event of some Observations; false when none of them is left (each one's date impossible)
pub(super) fn labitem<'s>(
    p: &mut Parse<'s>,
    item: Labitem,
    members: &[Hit<'s>],
    b: &mut Budget,
) -> Result<bool, Stop> {
    // one that is no text is no panel, and stops the read at the first row
    let order = match item.order {
        Value::Str(order) => order.as_str(),
        _ => "",
    };
    let source = text(SOURCE);
    let src = if is_true(item.lab) { item.lab } else { &source };
    let mut rows = Rows::default();
    let mut comments = Vec::new();
    for &hit in members {
        let from = rows.rows.len();
        let panel = item.panel.unwrap_or(order);
        observation(p, hit, panel, src, Some(item.t), &mut rows, b)?;
        let made = rows.rows.len() - from;
        let mut key = KeyOnce::new(hit);
        let key = key.get(p, b)?.to_owned();
        for _ in 0..made {
            let bytes = block(key.len()) + size_of::<Value>();
            b.hold(bytes)?;
            rows.held += bytes;
            rows.keys.push(Value::Str(key.clone()));
        }
        let o = p.object(hit)?;
        let said = said_of(o);
        if made > 0 && !said.is_empty() {
            // read even where one note goes without it: a concept that isn't written as one fails the upload
            let name = str_or_empty(text_of(field(o, "code")).map_err(|_| shape())?);
            let said = if members.len() == 1 {
                said
            } else {
                let name = if name.is_empty() { "Result" } else { &name };
                format!("{name}: {said}")
            };
            let bytes = block(said.len()) + size_of::<Value>();
            b.hold(bytes)?;
            rows.held += bytes;
            comments.push(Value::Str(said));
        }
    }
    if rows.rows.is_empty() {
        return Ok(false);
    }
    // what is shown of them has to be text
    if !matches!(item.order, Value::Str(_)) && is_true(item.order) {
        return Err(shape());
    }
    let sub = joined(&[item.provider, &text(item.status), item.lab])?;
    let (t, day) = (item.t, start(item.t, 10));
    let results = rows.rows.len();
    let detail = object([
        ("type", text("result")),
        ("order", text(order)),
        ("name", text(order)),
        ("collected", text(&start(t, 16).replace('T', " "))),
        ("resulted", text(day)),
        ("provider", item.provider.clone()),
        ("status", text(item.status)),
        ("specimen", item.specimen),
        ("lab", item.lab.clone()),
        ("dx", Value::Array(Vec::new())),
        ("rows", Value::Array(rows.rows)),
        ("keys", Value::Array(rows.keys)),
        ("report", item.report),
        ("comments", Value::Array(comments)),
    ]);
    let id = p.add(
        Event {
            t,
            kind: "labitem",
            title: &text(order),
            sub,
            detail,
            end: None,
            extra: vec![("abn", count(rows.abnormal)), ("hidden", count(1))],
            key: item.key,
        },
        b,
    )?;
    b.release(rows.held);
    let bytes = block(order.len()) + size_of::<String>() + RESULT_BYTES;
    b.hold(bytes)?;
    let day = p.labs.days.entry(day.to_owned()).or_default();
    day.ids.push(id);
    if day.t.is_empty() || t < day.t.as_str() {
        t.clone_into(&mut day.t);
    }
    day.abnormal += rows.abnormal;
    day.results += results;
    day.orders.insert(order.to_owned());
    Ok(true)
}

/// The Observations that no report lists: body weights and vital signs into their series, readings taken at home into
/// the watch summary, and laboratory results into a labitem for each day and organization
pub(super) fn loose<'s>(p: &mut Parse<'s>, b: &mut Budget) -> Result<(), Stop> {
    let set = p.set;
    for (place, r) in set.resources.iter().enumerate() {
        let hit = Hit::Listed(place);
        let o = &r.value;
        if kind(o) != "Observation" || p.used.contains(&hit) {
            continue;
        }
        if withdrawn(o) {
            p.withdrawn.insert(hit);
            continue;
        }
        b.cells(size(o))?;
        let Some(t) = time(p, o, None, b)? else {
            continue;
        };
        if super::home::add(p, hit, b)? {
            continue;
        }
        let categories = category(o)?;
        let has = |name: &str| categories.contains(name);
        let mut loinc = Vec::new();
        for c in codes(field(o, "code"), Some(LOINC)).map_err(|_| shape())? {
            match c {
                Value::Array(_) | Value::Object(_) => return Err(shape()),
                Value::Str(s) => loinc.push(s.as_str()),
                _ => loinc.push(""),
            }
        }
        if has("vital-signs") || has("vital signs") || has("vitals") {
            let body = loinc.iter().any(|c| WEIGHT.contains(c));
            if body && let Value::Object(q) = field(o, "valueQuantity") {
                let v = num(field(q, "value"));
                let unit = at(q, "code").unwrap_or_else(|| field(q, "unit"));
                let unit = lower(written(unit)?);
                let pounds = match v {
                    Some(v) if !unit.is_empty() => {
                        clinical::pounds(Some(v.value), &unit).map(|lb| (v, lb))
                    }
                    v => v.map(|v| (v, v.value)),
                };
                if let Some((v, lb)) = pounds {
                    // a whole number that no float holds is not the float its conversion gives
                    let rounded = !unit.is_empty() && !held_by_a_float(field(q, "value"));
                    let x = if lb == v.value && !rounded {
                        number(field(q, "value"))
                    } else {
                        Value::Float(round_to(lb, 1))
                    };
                    let src = source_of(p, hit, b)?;
                    b.hold(block(t.len()) + heap(&x) + heap(&src) + RESULT_BYTES)?;
                    p.labs.weights.push((t, x, src));
                } else if v.is_some() {
                    b.hold(block(unit.len()) + RESULT_BYTES)?;
                    p.labs.odd_units.push(unit);
                }
                continue;
            }
            let src = source_of(p, hit, b)?;
            vital(p, hit, &src, b)?;
            continue;
        }
        let lab = has("laboratory") || has("lab");
        let exam = categories.iter().all(|c| c == "exam");
        if !categories.is_empty() && !lab && !(!loinc.is_empty() && exam) {
            let said: Vec<&str> = categories.iter().map(String::as_str).collect();
            skip(p, format!("Observation ({})", said.join(", ")), b)?;
            continue;
        }
        if categories.is_empty()
            && loinc.is_empty()
            && matches!(field(o, "valueQuantity"), Value::Null)
        {
            skip(p, "Observation (uncategorised)".to_owned(), b)?;
            continue;
        }
        let org = p.org_of(hit, b)?;
        let group = match &org {
            Value::Str(org) => (false, org.clone()),
            Value::Array(_) | Value::Object(_) => return Err(shape()),
            other => (true, py_str(other)),
        };
        let day = start(&t, 10).to_owned();
        b.hold(2 * block(group.1.len()) + RESULT_BYTES)?;
        p.labs
            .loose
            .entry((day, group.0, group.1))
            .or_insert_with(|| (org, Vec::new()))
            .1
            .push(hit);
    }
    loose_items(p, b)
}

fn source_of<'s>(p: &Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
    let org = p.org_of(hit, b)?;
    Ok(if is_true(&org) { org } else { text(SOURCE) })
}

fn skip(p: &mut Parse, said: String, b: &mut Budget) -> Result<(), Stop> {
    if !p.skipped.contains_key(&said) {
        b.hold(2 * block(said.len()) + RESULT_BYTES)?;
    }
    *p.skipped.entry(said).or_insert(0) += 1;
    Ok(())
}

/// The labitem of each day's loose results, one for each organization
fn loose_items<'s>(p: &mut Parse<'s>, b: &mut Budget) -> Result<(), Stop> {
    let mut groups: Vec<_> = std::mem::take(&mut p.labs.loose).into_iter().collect();
    // by day, then organization: Python can't put a text and a number in order
    groups.sort_by(|a, b| a.0.cmp(&b.0));
    if groups
        .windows(2)
        .any(|two| matches!(two, [a, b] if a.0.0 == b.0.0 && a.0.1 != b.0.1))
    {
        return Err(shape());
    }
    let mut on: BTreeMap<String, usize> = BTreeMap::new();
    for ((day, ..), _) in &groups {
        *on.entry(day.clone()).or_insert(0) += 1;
    }
    for ((day, _, _), (org, members)) in groups {
        let mut sorted = Vec::with_capacity(members.len());
        for hit in members {
            let t = time_of(p, hit, b)?.unwrap_or_default();
            let key = p.key(hit, b)?;
            sorted.push((t, key, hit));
        }
        sorted.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
        let members: Vec<Hit> = sorted.iter().map(|(_, _, hit)| *hit).collect();
        let Some(&head) = members.first() else {
            continue;
        };
        // several Observations share it, so its key names the day, and the organization where a day has several
        let several = on.get(&day).is_some_and(|&n| n > 1);
        let key = if several {
            format!("fhir:labitem:{day}|{}", py_str(&org))
        } else {
            format!("fhir:labitem:{day}")
        };
        let t = time_of(p, head, b)?.unwrap_or_default();
        let provider = p.who_of(head, b)?;
        let o = p.object(head)?;
        let status = cap(&str_or_empty(field(o, "status")));
        let mut specimen = text("");
        if let Some(found) = p.get(field(o, "specimen"), head)? {
            let of = text_of(field(p.object(found)?, "type")).map_err(|_| shape())?;
            b.cells(weight(of))?;
            specimen = of.clone();
        }
        let item = Labitem {
            key,
            t: &t,
            order: &text("Lab results"),
            report: Value::Array(Vec::new()),
            provider: &provider,
            status: &status,
            lab: &org,
            specimen,
            // "Lab results" names no panel: the records put the lab in its own
            panel: Some(""),
        };
        labitem(p, item, &members, b)?;
    }
    Ok(())
}

/// One visible lab event for each day, linking that day's results
pub(super) fn days(p: &mut Parse, b: &mut Budget) -> Result<(), Stop> {
    for (date, day) in std::mem::take(&mut p.labs.days) {
        let orders: Vec<&str> = day
            .orders
            .iter()
            .map(String::as_str)
            .filter(|o| !o.is_empty())
            .collect();
        let ids = day.ids.iter().map(|&id| count(id)).collect();
        p.add(
            Event {
                t: &day.t,
                kind: "lab",
                title: &text(&clinical::lab_day_title(day.results, "")),
                sub: day_sub(&orders),
                detail: object([("type", text("labday")), ("ids", Value::Array(ids))]),
                end: None,
                extra: vec![("abn", count(day.abnormal))],
                key: format!("fhir:labday:{date}"),
            },
            b,
        )?;
    }
    Ok(())
}

/// The weights by time, pounds and source
pub(super) fn sort_weights(weights: &mut [(String, Value, Value)]) -> Result<(), Stop> {
    let pounds = |x: &Value| num(x).map_or(0.0, |n| n.value);
    let order = |a: &(String, Value, Value), b: &(String, Value, Value)| {
        a.0.cmp(&b.0)
            .then_with(|| pounds(&a.1).total_cmp(&pounds(&b.1)))
    };
    weights.sort_by(|a, b| order(a, b).then_with(|| py_str(&a.2).cmp(&py_str(&b.2))));
    // Python can't put a text and a number in order
    let unordered = weights.windows(2).any(|two| {
        matches!(two, [a, b] if order(a, b).is_eq()
            && matches!(a.2, Value::Str(_)) != matches!(b.2, Value::Str(_)))
    });
    if unordered { Err(shape()) } else { Ok(()) }
}
