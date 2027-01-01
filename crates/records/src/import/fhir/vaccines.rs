//! Immunizations: each an `immunization` event

use pycompat::json::{Object, Value};

use super::load::Hit;
use super::medicines::num_value;
use super::parse::{
    Event, Joined, Parse, Working, code_of, field, items, objects, part, shape, str_or_empty, text,
    words,
};
use super::value::{at, cap, fmt, is_true};
use crate::import::clinical::{Immunization, dose_text, immunization as entry, line};
use crate::import::{Budget, Stop};

/// A vaccine that only its CVX code says, by its plain name
fn named(code: &str) -> Option<&'static str> {
    Some(match code {
        "207" | "208" | "210" | "211" | "212" | "213" => "COVID-19 vaccine",
        "88" | "140" | "141" | "150" | "158" | "161" | "171" | "185" | "186" | "197" => {
            "Influenza vaccine"
        }
        "115" => "Tdap vaccine",
        "187" => "Shingles vaccine (recombinant)",
        "33" => "Pneumococcal vaccine (PPSV23)",
        "133" => "Pneumococcal conjugate vaccine (PCV13)",
        "215" => "Pneumococcal conjugate vaccine (PCV15)",
        "216" => "Pneumococcal conjugate vaccine (PCV20)",
        "43" | "08" => "Hepatitis B vaccine",
        "52" | "83" => "Hepatitis A vaccine",
        "03" => "MMR vaccine",
        "21" => "Varicella vaccine",
        "165" => "HPV vaccine",
        _ => return None,
    })
}

/// The kind of record an actor is: the found record's, else what the reference starts with
pub(super) fn kind_of_actor<'a, 's: 'a>(
    p: &Parse<'s>,
    actor: Option<&'a Value>,
    owner: Hit<'s>,
) -> Result<&'a str, Stop> {
    let Some(actor) = actor else {
        return Ok("");
    };
    let found = p.get(actor, owner)?;
    let found = found.map(|hit| p.object(hit)).transpose()?;
    if let Some(kind) = found.and_then(|o| at(o, "resourceType")) {
        return Ok(match kind {
            Value::Str(kind) => kind,
            _ => "",
        });
    }
    let Value::Object(actor) = actor else {
        return Err(shape());
    };
    let reference = match field(actor, "reference") {
        Value::Str(reference) => reference,
        _ => "",
    };
    Ok(reference.split('/').next().unwrap_or_default())
}

/// The first of these that counts as true
fn first_of<'a>(o: Option<&'a Object>, keys: &[&str]) -> &'a Value {
    let found = o.and_then(|o| keys.iter().find_map(|key| at(o, key)));
    found.unwrap_or(&super::parse::NULL)
}

/// Who gave it and the organization it was given by
fn performers<'s>(
    p: &Parse<'s>,
    o: &Object,
    hit: Hit<'s>,
    working: &mut Working,
    b: &mut Budget,
) -> Result<(Value, Value), Stop> {
    let (mut who, mut org) = (text(""), text(""));
    let given = match field(o, "performer") {
        Value::Array(all) => all.as_slice(),
        one => std::slice::from_ref(one),
    };
    for performer in given {
        b.cells(1)?;
        // R4 gives {function, actor}; DSTU2 the actor itself
        let actor = match performer {
            Value::Object(given) => {
                at(given, "actor").or_else(|| is_true(performer).then_some(performer))
            }
            _ => None,
        };
        let kind = kind_of_actor(p, actor, hit)?;
        let Some(actor) = actor else {
            continue;
        };
        let name = p.name(actor, hit, b)?;
        if kind == "Organization" {
            if !is_true(&org) {
                working.name(&name, b)?;
                org = name;
            }
        } else if is_true(&name) && !is_true(&who) {
            working.name(&name, b)?;
            who = name;
        }
    }
    Ok((who, org))
}

/// The dose's number and the series' number of doses, as the protocol gives them
fn dose(o: &Object) -> Result<String, Stop> {
    let key = if at(o, "protocolApplied").is_some() {
        "protocolApplied"
    } else {
        "vaccinationProtocol"
    };
    let protocol = objects(o, key)?.next();
    let number = ["doseNumberPositiveInt", "doseNumberString", "doseSequence"];
    let series = ["seriesDosesPositiveInt", "seriesDosesString", "seriesDoses"];
    Ok(dose_text(
        &line(first_of(protocol, &number)),
        &line(first_of(protocol, &series)),
    ))
}

/// The amount given, "0.5 mL"
fn amount(o: &Object) -> Result<String, Stop> {
    let given = match field(o, "doseQuantity") {
        Value::Object(given) => Some(given),
        _ => None,
    };
    let number = given.and_then(|q| num_value(field(q, "value")));
    let unit = first_of(given, &["unit", "code"]);
    let mut out = number.as_ref().map_or_else(String::new, fmt);
    match unit {
        Value::Str(unit) if !unit.is_empty() => {
            if !out.is_empty() {
                out.push(' ');
            }
            out.push_str(unit);
        }
        other if is_true(other) => return Err(shape()),
        _ => {}
    }
    Ok(out)
}

/// An Immunization
pub(super) fn immunization<'s>(
    p: &mut Parse<'s>,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let stated = field(o, "status");
    if *stated == text("entered-in-error")
        || *stated == text("not-done")
        || at(o, "wasNotGiven").is_some()
    {
        return Ok(());
    }
    let given = at(o, "occurrenceDateTime").unwrap_or_else(|| field(o, "date"));
    let Some(t) = p.iso(given, b)? else {
        return Ok(());
    };
    let key = p.key(hit, b)?;
    if !p.fresh(&key, b)? {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let (who, org) = performers(p, o, hit, &mut working, b)?;
    let coded = field(o, "vaccineCode");
    let (code, system) = match code_of(coded, Some("http://hl7.org/fhir/sid/cvx"))? {
        Some((code, system)) => (Some(code), system),
        None => (None, ""),
    };
    let mut shown = super::parse::NULL.clone();
    if let Value::Object(coded) = coded {
        if let Some(said) = at(coded, "text") {
            shown = said.clone();
        } else if let Some(said) = objects(coded, "coding")?.find_map(|c| at(c, "display")) {
            shown = said.clone();
        }
    }
    if !is_true(&shown) && system == "CVX" {
        let code = code.unwrap_or(&super::parse::NULL);
        let plain = match code {
            Value::Array(_) | Value::Object(_) => return Err(shape()),
            Value::Str(code) => named(code),
            _ => None,
        };
        shown = text(&plain.map_or_else(
            || format!("Vaccine (CVX {})", pycompat::json::py_str(code)),
            str::to_owned,
        ));
    }
    let vaccine = if is_true(&shown) {
        line(&shown)
    } else if matches!(coded, Value::Object(_)) {
        line(words(coded)?)
    } else {
        String::new()
    };
    let source = [&org, &who].into_iter().find(|name| is_true(name));
    let source = source.map_or_else(|| "FHIR".to_owned(), line);
    let code = code.map_or_else(String::new, line);
    let dose = dose(o)?;
    let amount = amount(o)?;
    let route = line(words(field(o, "route"))?);
    let site = line(words(field(o, "site"))?);
    let lot = match field(o, "lotNumber") {
        Value::Str(lot) => lot.as_str(),
        _ => "",
    };
    let manufacturer = p.name(field(o, "manufacturer"), hit, b)?;
    working.name(&manufacturer, b)?;
    let mut place = org.clone();
    if !is_true(&place) && at(o, "location").is_some() {
        place = p.name(field(o, "location"), hit, b)?;
        working.name(&place, b)?;
    }
    let stated = cap(&str_or_empty(field(o, "status")));
    let mut reasons = Joined::default();
    let reason = match at(o, "reasonCode") {
        Some(reason) => Some(reason),
        None => match part(o, "explanation")? {
            Some(explanation) => at(explanation, "reason"),
            None => None,
        },
    };
    items(reason.unwrap_or(&super::parse::NULL), b, |c, b| {
        reasons.push(words(c)?, false, b)?;
        Ok(true)
    })?;
    let reason = reasons.join("; ", b);
    let mut notes = Joined::default();
    items(field(o, "note"), b, |n, b| {
        if let Value::Object(n) = n {
            notes.push(field(n, "text"), false, b)?;
        }
        Ok(true)
    })?;
    let note = notes.join("; ", b);
    let (performer, manufacturer, place) = (line(&who), line(&manufacturer), line(&place));
    let (title, sub, detail) = entry(&Immunization {
        vaccine: &vaccine,
        src: &source,
        code: &code,
        system,
        dose: &dose,
        amount: &amount,
        route: &route,
        site: &site,
        lot,
        manufacturer: &manufacturer,
        performer: &performer,
        place: &place,
        status: &stated,
        reason: &reason,
        note: &note,
    });
    // the key is read again here
    let key = p.key(hit, b)?;
    p.add(
        Event {
            t: &t,
            kind: "immunization",
            title: &Value::Str(title),
            sub,
            detail,
            end: None,
            extra: Vec::new(),
            key,
        },
        b,
    )?;
    working.done(b);
    Ok(())
}
