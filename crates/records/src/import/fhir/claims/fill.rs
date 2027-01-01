//! A pharmacy's fill

use super::super::parse::{NULL, Working, field, shape, text, words};
use super::super::value::is_true;
use super::lines::code_of;
use super::{DRUG_COPIES, Says, Shown, all_capitals, sub, support};
use crate::import::claims::shared;
use crate::import::{Budget, Stop};
use pycompat::json::{Object, Value};

/// A fill: named by its drug
pub(super) fn fill(
    o: &Object,
    items: &[&Object],
    (lines, lines_held): (Vec<Value>, usize),
    says: &Says<'_>,
    working: &mut Working,
    detail: &mut Object,
    b: &mut Budget,
) -> Result<Shown, Stop> {
    let product = items.first().map(|item| field(item, "productOrService"));
    let raw = match product {
        Some(product) => words(product)?,
        None => &NULL,
    };
    let raw = match raw {
        Value::Str(raw) if !raw.is_empty() => raw.as_str(),
        other if is_true(other) => return Err(shape()),
        _ => "Prescription",
    };
    // the name, what it is shown as, the copies of each, and the list of its words while that is made
    working.more(raw.len().saturating_mul(DRUG_COPIES), b)?;
    let drug = if all_capitals(raw) {
        shared::nice_drug(raw)
    } else {
        raw.to_owned()
    };
    detail.insert("drug", text(raw));
    let ndc = match product {
        Some(product) => code_of(product)?,
        None => String::new(),
    };
    if !ndc.is_empty() {
        detail.insert("ndc", Value::Str(ndc));
    }
    for (name, category) in [("rxNumber", "rxnumber"), ("daysSupply", "dayssupply")] {
        let value = support(o, category)?;
        if value != Value::Null {
            detail.insert(name, value);
        }
    }
    // its lines aren't kept
    drop(lines);
    b.release(lines_held);
    let parts = [
        "Pharmacy fill",
        &says.parties.provider,
        &says.parties.insurer,
    ];
    Ok(Shown {
        title: Value::Str(drug),
        kind: "rx",
        category: "Pharmacy",
        sub: sub(&parts, says.denied, says.gone),
    })
}
