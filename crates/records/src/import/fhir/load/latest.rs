//! 0.4.2's `_latest`: of two versions of one record the newer alone. What two are compared by is taken from each once,
//! so that a comparison costs little however large the two are.

use std::collections::{HashMap, hash_map::RandomState};
use std::hash::{BuildHasher, Hash, Hasher};

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::number::format_fixed;
use pycompat::text::{first, lower, strip};

use super::index::referred_tail;
use super::{Resource, SUPPORTING, weight};
use crate::import::fhir::FhirRefusal;
use crate::import::fhir::keys::{HASH_TIME, PERIODS, resource_key};
use crate::import::fhir::value::{at, is_true, said};
use crate::import::{Budget, Refusal, Stop};
use crate::labs::days::instant;

/// What a resource is compared by
struct Facts {
    /// Of all it says but its "_" keys and "meta"
    hash: u64,
    /// What it is about: its codings and its text
    codes: Vec<String>,
    /// The bytes of `codes`
    coded: usize,
    text: String,
    /// Whom it says it is about
    whom: String,
    day: String,
    served: bool,
    updated: Option<DateTime>,
    version: Option<u64>,
    status: String,
    observed: bool,
}

/// A number's value and whether Python takes it as one
enum Numeric<'a> {
    Whole(Cow<'a>),
    Float(f64),
}

type Cow<'a> = std::borrow::Cow<'a, str>;

fn numeric(v: &Value) -> Option<Numeric<'_>> {
    Some(match v {
        Value::Bool(b) => Numeric::Whole(Cow::Borrowed(if *b { "1" } else { "0" })),
        Value::Int(Int::Small(n)) => Numeric::Whole(Cow::Owned(n.to_string())),
        Value::Int(Int::Big(digits)) => Numeric::Whole(Cow::Borrowed(digits)),
        Value::Float(x) | Value::Decimal(x, _) => Numeric::Float(*x),
        _ => return None,
    })
}

/// Python's `==` of two values as JSON reads them
fn equal(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Null, Value::Null) => true,
        (Value::Str(a), Value::Str(b)) => a == b,
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(a, b)| equal(a, b))
        }
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(k, a)| b.get(k.as_str()).is_some_and(|b| equal(a, b)))
        }
        _ => match (numeric(a), numeric(b)) {
            (Some(Numeric::Whole(a)), Some(Numeric::Whole(b))) => a == b,
            (Some(Numeric::Float(a)), Some(Numeric::Float(b))) => a == b,
            (Some(Numeric::Whole(n)), Some(Numeric::Float(x)))
            | (Some(Numeric::Float(x)), Some(Numeric::Whole(n))) => {
                let x = if x == 0.0 { 0.0 } else { x };
                x.fract() == 0.0 && format_fixed(x, 0) == n
            }
            _ => false,
        },
    }
}

/// A hash that is the same for values [`equal`] takes as equal
fn hash(v: &Value, keys: &RandomState) -> u64 {
    let mut h = keys.build_hasher();
    match v {
        Value::Null => 0_u8.hash(&mut h),
        Value::Str(text) => text.hash(&mut h),
        Value::Array(items) => items.iter().for_each(|x| hash(x, keys).hash(&mut h)),
        Value::Object(o) => hash_object(o, |_| true, keys).hash(&mut h),
        _ => {
            let x = match numeric(v) {
                Some(Numeric::Whole(n)) => n.parse::<f64>().unwrap_or_default(),
                Some(Numeric::Float(x)) => x,
                None => 0.0,
            };
            let x = if x == 0.0 { 0.0 } else { x };
            x.to_bits().hash(&mut h);
        }
    }
    h.finish()
}

fn hash_object(o: &Object, wanted: impl Fn(&str) -> bool, keys: &RandomState) -> u64 {
    // in whatever order the keys stand
    o.iter()
        .filter(|(k, _)| wanted(k.as_str()))
        .map(|(k, v)| keys.hash_one((k.as_str(), hash(v, keys))))
        .fold(0, u64::wrapping_add)
}

fn compared(key: &str) -> bool {
    !key.starts_with('_') && key != "meta"
}

/// Whether two resources say the same
fn same(a: &Object, b: &Object) -> bool {
    let count = |o: &Object| o.keys().filter(|k| compared(k.as_str())).count();
    count(a) == count(b)
        && a.iter()
            .filter(|(k, _)| compared(k.as_str()))
            .all(|(k, v)| b.get(k.as_str()).is_some_and(|w| equal(v, w)))
}

/// What a resource is about: (its codings, its text), each where it's said
fn thing(o: &Object) -> (Vec<String>, String) {
    let of = [
        "code",
        "substance",
        "medicationCodeableConcept",
        "medicationReference",
        "vaccineCode",
        "procedureCode",
        "type",
    ];
    let concept = of.iter().find_map(|key| {
        o.get(key)
            .filter(|v| matches!(v, Value::Object(_) | Value::Array(_)) && is_true(v))
    });
    let concept = match concept {
        Some(Value::Array(items)) => items.iter().find(|x| matches!(x, Value::Object(_))),
        other => other,
    };
    let Some(concept @ Value::Object(cc)) = concept else {
        return (Vec::new(), String::new());
    };
    let mut codes = Vec::new();
    if let Some(Value::Array(codings)) = cc.get("coding") {
        for coding in codings {
            let Value::Object(coding) = coding else {
                continue;
            };
            if let Some(code) = at(coding, "code") {
                let system = at(coding, "system").map_or_else(String::new, py_str);
                codes.push(format!("{system}|{}", py_str(code)));
            }
        }
    }
    codes.sort_unstable();
    codes.dedup();
    let mut text = said(concept);
    if text.is_empty() {
        text = at(cc, "reference").map_or_else(String::new, py_str);
    }
    (codes, lower(strip(&text)))
}

/// Whom a resource says it's about, as it refers to them; "" where it doesn't
fn whom(o: &Object) -> String {
    let Some(Value::Object(reference)) = at(o, "subject").or_else(|| at(o, "patient")) else {
        return String::new();
    };
    if let Some(Value::Str(s)) = reference.get("reference")
        && let Some(tail) = referred_tail(s)
    {
        return tail.to_owned();
    }
    at(reference, "reference")
        .or_else(|| at(reference, "display"))
        .map_or_else(String::new, py_str)
}

/// The day a resource says it is of
fn day(o: &Object) -> String {
    let own = HASH_TIME.iter().find_map(|key| match o.get(key) {
        Some(Value::Str(s)) => Some(first(s, 10).to_owned()),
        _ => None,
    });
    if let Some(day) = own.filter(|day| !day.is_empty()) {
        return day;
    }
    let period = PERIODS.iter().find_map(|key| match o.get(key) {
        Some(Value::Object(period)) => Some(period),
        _ => None,
    });
    let start = period.and_then(|period| at(period, "start"));
    start.map_or_else(String::new, |s| first(&py_str(s), 10).to_owned())
}

fn facts(r: &Resource, served: bool, keys: &RandomState) -> Facts {
    let o = &r.value;
    let (codes, text) = thing(o);
    let meta = match o.get("meta") {
        Some(Value::Object(meta)) => Some(meta),
        _ => None,
    };
    let text_in = |key| match meta.and_then(|m| m.get(key)) {
        Some(Value::Str(s)) => Some(s.as_str()),
        _ => None,
    };
    let version = text_in("versionId")
        .filter(|v| (1..=18).contains(&v.len()) && v.bytes().all(|c| c.is_ascii_digit()))
        .and_then(|v| v.parse().ok());
    Facts {
        hash: hash_object(o, compared, keys),
        coded: codes.iter().map(String::len).sum(),
        codes,
        text,
        whom: whom(o),
        day: day(o),
        served,
        updated: text_in("lastUpdated").and_then(instant),
        version,
        status: lower(&at(o, "status").map_or_else(String::new, py_str)),
        observed: matches!(o.get("resourceType"), Some(Value::Str(k))
            if k == "Observation" || k == "DiagnosticReport"),
    }
}

/// How far along a result or report is, by its status
fn standing(status: &str) -> Option<u8> {
    Some(match status {
        "registered" | "preliminary" | "partial" => 0,
        "final" => 1,
        "corrected" | "amended" | "appended" => 2,
        "entered-in-error" | "cancelled" | "withdrawn" => 3,
        _ => return None,
    })
}

/// Of two versions of one resource, whether `b` is the newer: by lastUpdated, else versionId, else by how far along
/// its status says it is; none where nothing tells
fn newer(a: &Facts, b: &Facts) -> Option<bool> {
    let when = |t: &DateTime| (t.date.ordinal(), t.hour, t.minute, t.second, t.micro);
    if let (Some(x), Some(y)) = (&a.updated, &b.updated)
        && when(x) != when(y)
    {
        return Some(when(y) > when(x));
    }
    if let (Some(x), Some(y)) = (a.version, b.version)
        && x != y
    {
        return Some(y > x);
    }
    if a.observed {
        return match (standing(&a.status), standing(&b.status)) {
            (Some(x), Some(y)) if x != y => Some(y > x),
            _ => None,
        };
    }
    let error = |s: &str| s == "entered-in-error";
    let (x, y) = (error(&a.status), error(&b.status));
    (x != y).then_some(y)
}

/// Whether two resources of one id and server are one record: the same thing, of the same subject where both say one.
/// Without a server to tell their ids apart, of the same day too, and never where neither says what it is.
fn same_record(a: &Facts, b: &Facts) -> bool {
    if !a.whom.is_empty() && !b.whom.is_empty() && a.whom != b.whom {
        return false;
    }
    let said = |f: &Facts| !f.codes.is_empty() || !f.text.is_empty();
    if !said(a) || !said(b) {
        return a.served;
    }
    let thing = if a.codes.is_empty() || b.codes.is_empty() {
        a.text == b.text
    } else {
        let (few, many) = if a.codes.len() <= b.codes.len() {
            (a, b)
        } else {
            (b, a)
        };
        few.codes
            .iter()
            .any(|c| many.codes.binary_search(c).is_ok())
    };
    thing && (a.served || a.day == b.day)
}

/// Of two versions of one record (the same id from the same server, of the same thing) the newer alone, in the first
/// one's place; both where nothing tells which that is, but once where they say the same
pub fn latest(
    resources: Vec<Resource>,
    mixed: bool,
    b: &mut Budget,
) -> Result<Vec<Resource>, Stop> {
    let shape = |why| Stop::from(Refusal::Fhir(why));
    let keys = RandomState::new();
    let mut out: Vec<Resource> = Vec::with_capacity(resources.len());
    // what is known of those in `out` that have been compared
    let mut known: HashMap<usize, Facts> = HashMap::new();
    let mut at_key: HashMap<(String, String), Vec<usize>> = HashMap::new();
    for r in resources {
        let kind = r.value.get("resourceType");
        let mut key = None;
        if at(&r.value, "id").is_some() {
            let supporting = match kind {
                Some(Value::Str(k)) => SUPPORTING.contains(&k.as_str()),
                Some(Value::Array(_) | Value::Object(_)) => {
                    return Err(shape(FhirRefusal::Shape));
                }
                _ => false,
            };
            if !supporting {
                // a resource with an id is keyed by it: no date is read, and so none noted
                let id = resource_key(&r, mixed, &mut Vec::new()).map_err(shape)?;
                let server = r.server().map_err(shape)?;
                b.hold(2 * (id.len() + server.len() + size_of::<Facts>()))?;
                key = Some((id, server));
            }
        }
        let Some(key) = key else {
            out.push(r);
            continue;
        };
        let served = !key.1.is_empty();
        let places = at_key.entry(key).or_default();
        let mut mine = None;
        let mut held = None;
        for &n in places.iter() {
            let Some(other) = out.get(n) else {
                continue;
            };
            let new = match mine.take() {
                Some(new) => new,
                None => {
                    b.cells(weights(&r))?;
                    facts(&r, served, &keys)
                }
            };
            let old = match known.entry(n) {
                std::collections::hash_map::Entry::Occupied(found) => found.into_mut(),
                std::collections::hash_map::Entry::Vacant(free) => {
                    b.cells(weights(other))?;
                    let taken = facts(other, served, &keys);
                    b.hold(taken.coded + taken.text.len() + taken.whom.len())?;
                    free.insert(taken)
                }
            };
            // what telling the two apart goes over: the shorter side's codings and their text, and two long texts that
            // are alike
            let codings = old.codes.len().min(new.codes.len());
            let coded = old.coded.min(new.coded);
            b.cells(1 + codings + coded / 64)?;
            if old.text.len() == new.text.len() {
                b.cells(new.text.len() / 64)?;
            }
            if old.whom.len() == new.whom.len() {
                b.cells(new.whom.len() / 64)?;
            }
            let alike = old.hash == new.hash && {
                b.cells(weights(&r))?;
                same(&other.value, &r.value)
            };
            let which = if alike || same_record(old, &new) {
                newer(old, &new)
            } else {
                None
            };
            if which.is_some() || alike {
                held = Some((n, which == Some(true)));
                mine = Some(new);
                break;
            }
            mine = Some(new);
        }
        match held {
            Some((n, true)) => {
                if let (Some(place), Some(new)) = (out.get_mut(n), mine) {
                    *place = r;
                    known.insert(n, new);
                }
            }
            Some(_) => {}
            None => {
                places.push(out.len());
                if let Some(new) = mine {
                    known.insert(out.len(), new);
                }
                out.push(r);
            }
        }
    }
    Ok(out)
}

fn weights(r: &Resource) -> usize {
    r.value.values().map(weight).fold(1, usize::saturating_add)
}
