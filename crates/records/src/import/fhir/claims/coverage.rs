//! The Coverage a claim names: the insurer's and plan's names, and what its card would say

use super::super::load::Hit;
use super::super::parse::{Parse, Working, field, kind, looped, objects, size, str_or_empty, text};
use super::super::value::{at, is_true};
use super::codes;
use crate::import::{Budget, Stop};
use pycompat::json::{Object, Value, py_str};
use pycompat::text::first;

/// What a claim's Coverage says
pub(super) struct Covered {
    pub(super) payor: Value,
    pub(super) plan: Value,
    /// What its card would say
    pub(super) card: Object,
}

/// The claim's Coverage, the focal one first
pub(super) fn coverage<'s>(
    parse: &Parse<'s>,
    hit: Hit<'s>,
    o: &Object,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Covered, Stop> {
    let (insurance, _) = looped(o, "insurance")?;
    let focal = |i: &Value| matches!(i, Value::Object(i) if at(i, "focal").is_some());
    let first_ones = insurance.iter().filter(|i| focal(i));
    for entry in first_ones.chain(insurance.iter().filter(|i| !focal(i))) {
        let Value::Object(entry) = entry else {
            continue;
        };
        let Some(found) = parse.get(field(entry, "coverage"), hit)? else {
            continue;
        };
        let cov = parse.object(found)?;
        if kind(cov) != "Coverage" {
            continue;
        }
        // read again for each claim it covers
        b.cells(size(cov))?;
        return card(parse, found, cov, working, b);
    }
    Ok(Covered {
        payor: text(""),
        plan: text(""),
        card: Object::new(),
    })
}

/// [`coverage`] of the Coverage found
fn card<'s>(
    parse: &Parse<'s>,
    found: Hit<'s>,
    cov: &Object,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Covered, Stop> {
    let mut payor = text("");
    for one in looped(cov, "payor")?.0 {
        let name = parse.name(one, found, b)?;
        if is_true(&name) {
            payor = name;
            break;
        }
    }
    let classes: Vec<&Object> = objects(cov, "class")?.collect();
    let mut plan = text("");
    for class in &classes {
        let of = codes(field(class, "type"))?;
        if (of.contains("plan") || of.contains("group"))
            && let Some(named) = at(class, "name").or_else(|| at(class, "value"))
        {
            plan = named.clone();
            break;
        }
    }
    let mut member = at(cov, "subscriberId").cloned();
    if member.is_none() {
        for identifier in objects(cov, "identifier")? {
            if codes(field(identifier, "type"))?.contains("mb")
                && let Some(value) = at(identifier, "value")
            {
                member = Some(value.clone());
                break;
            }
        }
    }
    let mut said = vec![("payor", payor.clone()), ("plan", plan.clone())];
    said.extend(member.map(|m| ("member", m)));
    for key in ["group", "rxbin", "rxpcn", "rxgroup"] {
        for class in &classes {
            if codes(field(class, "type"))?.contains(key)
                && let Some(value) = at(class, "value")
            {
                said.push((key, value.clone()));
                break;
            }
        }
    }
    let period = match field(cov, "period") {
        Value::Object(period) => Some(period),
        _ => None,
    };
    for key in ["start", "end"] {
        let on = period.map_or_else(String::new, |p| str_or_empty(field(p, key)));
        said.push((key, text(first(&on, 10))));
    }
    let relationship = codes(field(cov, "relationship"))?.into_iter().next();
    said.extend(relationship.map(|r| ("relationship", Value::Str(r))));

    let mut card = Object::new();
    for (key, value) in said {
        if is_true(&value) && matches!(value, Value::Str(_) | Value::Int(_) | Value::Bool(_)) {
            working.name(&value, b)?;
            card.insert(key, Value::Str(py_str(&value)));
        }
    }
    working.name(&payor, b)?;
    working.name(&plan, b)?;
    Ok(Covered { payor, plan, card })
}
