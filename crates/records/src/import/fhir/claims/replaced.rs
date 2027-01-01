//! Which claims of an upload replace others

use super::super::load::{Hit, weight};
use super::super::parse::{Parse, field, objects, str_or_empty};
use super::super::value::at;
use super::codes;
use crate::import::Refusal;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop};
use crate::labs::row::block;
use pycompat::json::{Object, Value, py_str};
use std::collections::{BTreeSet, HashMap};

/// An ExplanationOfBenefit that is a claim
pub(super) struct Claim<'s> {
    pub(super) hit: Hit<'s>,
    pub(super) o: &'s Object,
    pub(super) names: BTreeSet<String>,
    pub(super) number: String,
}

/// What other claims may call this one by: its identifiers' values, and "id:<its id>"
pub(super) fn names_of(o: &Object, b: &mut Budget) -> Result<BTreeSet<String>, Stop> {
    let mut out = BTreeSet::new();
    let values = objects(o, "identifier")?.filter_map(|i| at(i, "value"));
    let id = format!("id:{}", py_str(field(o, "id")));
    for name in values.map(py_str).chain([id]) {
        let bytes = block(name.len()) + RESULT_BYTES;
        if out.insert(name) {
            b.hold(bytes)?;
        }
    }
    Ok(out)
}

/// The number a claim is known by: its identifier of type "uc", else its first, else its id
pub(super) fn claim_number(o: &Object) -> Result<String, Stop> {
    let given = || objects(o, "identifier").map(|all| all.filter(|i| at(i, "value").is_some()));
    for identifier in given()? {
        if codes(field(identifier, "type"))?.contains("uc") {
            return Ok(py_str(field(identifier, "value")));
        }
    }
    let first = given()?.next().map(|i| field(i, "value"));
    Ok(match first {
        Some(value) => py_str(value),
        None => str_or_empty(field(o, "id")),
    })
}

/// The names of the claims a claim says it replaces, and of those it says replace it
fn related(
    parse: &Parse<'_>,
    o: &Object,
    b: &mut Budget,
) -> Result<(BTreeSet<String>, BTreeSet<String>), Stop> {
    let (mut replaces, mut replaced) = (BTreeSet::new(), BTreeSet::new());
    for entry in objects(o, "related")? {
        let how = codes(field(entry, "relationship"))?;
        let mut names = Vec::new();
        if let claim @ Value::Object(said) = field(entry, "claim") {
            if let Value::Object(identifier) = field(said, "identifier") {
                names.extend(at(identifier, "value").map(py_str));
            }
            if at(said, "reference").is_some() {
                let target = parse
                    .set
                    .get(claim, None)
                    .map_err(|why| Stop::Refused(Refusal::Fhir(why)))?;
                if let Some(target) = target.and_then(|hit| parse.set.object(hit)) {
                    let id = field(target, "id");
                    // one long id may be referred to many times over
                    b.cells(weight(id))?;
                    names.push(format!("id:{}", py_str(id)));
                }
            }
        }
        if let Value::Object(reference) = field(entry, "reference") {
            names.extend(at(reference, "value").map(py_str));
        }
        if how.contains("prior") || how.contains("replaces") {
            replaces.extend(names);
        } else if how.contains("replacedby") {
            replaced.extend(names);
        }
    }
    Ok((replaces, replaced))
}

/// For each replaced claim's name, the place of the claim replacing it
pub(super) fn replacements(
    parse: &Parse<'_>,
    live: &[Claim<'_>],
    b: &mut Budget,
) -> Result<HashMap<String, usize>, Stop> {
    let known: HashMap<&str, usize> = live
        .iter()
        .enumerate()
        .flat_map(|(at, claim)| claim.names.iter().map(move |name| (name.as_str(), at)))
        .collect();
    let mut out: HashMap<String, usize> = HashMap::new();
    let mut replace = |name: &str, by: usize, b: &mut Budget| -> Result<(), Stop> {
        if !out.contains_key(name) {
            b.hold(block(name.len()) + RESULT_BYTES)?;
            out.insert(name.to_owned(), by);
        }
        Ok(())
    };
    for (at, claim) in live.iter().enumerate() {
        let (older, newer) = related(parse, claim.o, b)?;
        for name in &older {
            replace(name, at, b)?;
        }
        // "replacedby" counts only where the newer claim is in this upload too
        let newer = newer
            .iter()
            .filter(|name| !claim.names.contains(*name))
            .find_map(|name| known.get(name.as_str()));
        if let Some(&newer) = newer {
            for own in &claim.names {
                replace(own, newer, b)?;
            }
        }
    }
    Ok(out)
}
