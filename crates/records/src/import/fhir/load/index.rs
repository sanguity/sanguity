//! 0.4.2's `Index`: references resolved to "Type/id", full URLs and contained resources, each in one lookup

use std::collections::HashMap;

use pycompat::json::{Object, Value, py_str};

use super::{Hit, Resource};
use crate::import::fhir::FhirRefusal;
use crate::import::fhir::value::{at, is_true};
use crate::import::{Budget, Stop};

/// What an entry of a map takes beside its key's bytes
const ENTRY: usize = 96;

/// The contained records of one record, by id: those before the first that is no object
#[derive(Default)]
struct Contained {
    ids: HashMap<String, usize>,
    /// Looking past `ids` is something 0.4.2 fails on
    odd: bool,
}

/// The object that holds contained records, as a key: its place in memory, which nothing moves while a set is read
type Holder = *const Object;

#[derive(Default)]
pub(super) struct Index {
    by: HashMap<String, usize>,
    /// Of the listed records that hold any, by place
    listed: HashMap<usize, Contained>,
    /// Of the held records that hold any
    held: HashMap<Holder, Contained>,
}

/// Where the run of ASCII letters that ends `s` starts, none where it doesn't end in one
fn letters_end(s: &str) -> Option<usize> {
    let before = s.trim_end_matches(|c: char| c.is_ascii_alphabetic());
    (before.len() < s.len()).then_some(before.len())
}

/// "Type/id" at the end of a full URL
fn tail(url: &str) -> Option<&str> {
    let (head, id) = url.rsplit_once('/')?;
    let start = letters_end(head)?;
    (!id.is_empty()).then(|| url.get(start..))?
}

/// "Type/id" at the end of a reference, or before a "/_history/"
pub(in crate::import::fhir) fn referred_tail(s: &str) -> Option<&str> {
    for (slash, _) in s.match_indices('/') {
        let Some(start) = s.get(..slash).and_then(letters_end) else {
            continue;
        };
        let rest = s.get(slash + 1..).unwrap_or_default();
        let id = rest.find('/').unwrap_or(rest.len());
        let after = rest.get(id..).unwrap_or_default();
        if id > 0 && (after.is_empty() || after.starts_with("/_history/")) {
            return s.get(start..slash + 1 + id);
        }
    }
    None
}

fn contained_of(given: &Value, b: &mut Budget) -> Result<Contained, Stop> {
    let mut out = Contained::default();
    let Value::Array(items) = given else {
        out.odd = true;
        b.hold(ENTRY)?;
        return Ok(out);
    };
    for (i, inside) in items.iter().enumerate() {
        let Value::Object(inside) = inside else {
            out.odd = true;
            break;
        };
        if let Some(Value::Str(id)) = inside.get("id") {
            b.hold(ENTRY + id.len())?;
            out.ids.entry(id.clone()).or_insert(i);
        }
    }
    b.hold(ENTRY)?;
    Ok(out)
}

/// The record of that id that `holder` holds
fn inside<'a>(
    holder: &'a Object,
    found: Option<&Contained>,
    id: &str,
) -> Result<Option<Hit<'a>>, FhirRefusal> {
    let Some(found) = found else {
        return Ok(None);
    };
    let Some(&i) = found.ids.get(id) else {
        return if found.odd {
            Err(FhirRefusal::Shape)
        } else {
            Ok(None)
        };
    };
    Ok(match holder.get("contained") {
        Some(Value::Array(items)) => match items.get(i) {
            Some(Value::Object(held)) => Some(Hit::Contained(held)),
            _ => None,
        },
        _ => None,
    })
}

impl Index {
    /// What the records held in `given` hold themselves; no deeper than the JSON they were read from
    fn hold(&mut self, given: &Value, b: &mut Budget) -> Result<(), Stop> {
        let Value::Array(items) = given else {
            return Ok(());
        };
        for item in items {
            if let Value::Object(held) = item
                && let Some(given) = at(held, "contained")
            {
                let found = contained_of(given, b)?;
                self.held.insert(std::ptr::from_ref(held), found);
                self.hold(given, b)?;
            }
        }
        Ok(())
    }

    pub(super) fn new(resources: &[Resource], b: &mut Budget) -> Result<Index, Stop> {
        let mut out = Index::default();
        for (i, r) in resources.iter().enumerate() {
            if let Some(id) = at(&r.value, "id") {
                let kind = r.value.get("resourceType").map_or_else(String::new, py_str);
                let key = format!("{kind}/{}", py_str(id));
                b.hold(ENTRY + key.len())?;
                out.by.insert(key, i);
            }
            match r.full_url() {
                Some(Value::Str(url)) => {
                    b.hold(2 * (ENTRY + url.len()))?;
                    out.by.insert(url.clone(), i);
                    if let Some(tail) = tail(url) {
                        out.by.entry(tail.to_owned()).or_insert(i);
                    }
                }
                Some(_) => return Err(crate::import::Refusal::Fhir(FhirRefusal::Shape).into()),
                None => {}
            }
            if let Some(given) = at(&r.value, "contained") {
                out.listed.insert(i, contained_of(given, b)?);
                out.hold(given, b)?;
            }
        }
        Ok(out)
    }

    pub(super) fn get<'a>(
        &self,
        resources: &'a [Resource],
        reference: &Value,
        owner: Option<Hit<'a>>,
    ) -> Result<Option<Hit<'a>>, FhirRefusal> {
        let Value::Object(reference) = reference else {
            return Ok(None);
        };
        let s = match reference.get("reference") {
            Some(Value::Str(s)) => s.as_str(),
            Some(other) if is_true(other) => return Err(FhirRefusal::Shape),
            _ => "",
        };
        if let (Some(id), Some(owner)) = (s.strip_prefix('#'), owner) {
            return match owner {
                Hit::Listed(at) => match resources.get(at) {
                    Some(r) => inside(&r.value, self.listed.get(&at), id),
                    None => Ok(None),
                },
                Hit::Contained(held) => inside(held, self.held.get(&std::ptr::from_ref(held)), id),
            };
        }
        let hit = self.by.get(s);
        let hit = hit.or_else(|| referred_tail(s).and_then(|tail| self.by.get(tail)));
        Ok(hit.map(|&i| Hit::Listed(i)))
    }
}
