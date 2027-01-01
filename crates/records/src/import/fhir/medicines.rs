//! Medicines: requests and statements as `med` events, pharmacy fills as `rx` events, and what is said of those
//! left out or whose dose isn't read

use std::borrow::Cow;
use std::cmp::Ordering;
use std::collections::HashSet;

use indexmap::IndexMap;
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::text::strip;

use super::load::Hit;
use super::parse::{
    Event, NULL, Parse, Working, field, joined, looped, object, part, shape, size, start,
    str_or_empty, text, words,
};
use super::value::{at, cap, codes, fmt, is_true, num, starts_as, text_of};
use crate::import::ccda::heap;
use crate::import::clinical::last_listed;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop, Warning};
use crate::labs::number::whole;
use crate::labs::row::block;

const RXNORM: &str = "http://www.nlm.nih.gov/research/umls/rxnorm";

/// A number as the file gives it, or as the one written as text reads
pub(super) fn num_value(v: &Value) -> Option<Value> {
    let read = num(v)?;
    Some(match v {
        Value::Str(_) if read.whole => whole(read.value),
        Value::Str(_) => Value::Float(read.value),
        other => other.clone(),
    })
}

/// A Quantity as a dose says it, "2.5 mg"; none for one that isn't a number with a unit
fn amount(q: &Value) -> Option<String> {
    let Value::Object(q) = q else {
        return None;
    };
    let number = num_value(field(q, "value"))?;
    let unit = at(q, "unit").or_else(|| at(q, "code"));
    let Some(Value::Str(unit)) = unit else {
        return None;
    };
    if strip(unit).is_empty() {
        return None;
    }
    let sign = str_or_empty(field(q, "comparator"));
    Some(format!("{sign}{} {unit}", fmt(&number)))
}

const UNITS_OF_TIME: [(&str, &str); 7] = [
    ("s", "second"),
    ("min", "minute"),
    ("h", "hour"),
    ("d", "day"),
    ("wk", "week"),
    ("mo", "month"),
    ("a", "year"),
];

fn unit_of_time(code: &Value) -> Option<&'static str> {
    let Value::Str(code) = code else {
        return None;
    };
    let found = UNITS_OF_TIME.iter().find(|(c, _)| c == code);
    found.map(|(_, unit)| *unit)
}

/// Whether an object has keys beyond these
fn beyond(o: &Object, known: &[&str]) -> bool {
    o.iter().any(|(key, _)| !known.contains(&&**key))
}

/// A Timing in words, "2 times a day", "every 8 hours, for 10 days"; none for one with a part this doesn't read
fn often(timing: &Value) -> Option<String> {
    let Value::Object(timing) = timing else {
        return None;
    };
    if beyond(timing, &["id", "code", "repeat"]) {
        return None;
    }
    let Some(repeat) = at(timing, "repeat") else {
        let coded = field(timing, "code");
        let code = codes(coded, None).ok()?.first().map(|c| py_str(c));
        let often = match code.as_deref() {
            Some("QD") => "once a day",
            Some("BID") => "2 times a day",
            Some("TID") => "3 times a day",
            Some("QID") => "4 times a day",
            _ => {
                return match text_of(coded).ok()? {
                    Value::Str(said) if !said.is_empty() => Some(said.clone()),
                    _ => None,
                };
            }
        };
        return Some(often.to_owned());
    };
    let Value::Object(r) = repeat else {
        return None;
    };
    let known = [
        "frequency",
        "period",
        "periodUnit",
        "periodUnits",
        "boundsDuration",
        "boundsPeriod",
    ];
    if beyond(r, &known) {
        return None;
    }
    if let Value::Object(bounds) = field(r, "boundsPeriod")
        && at(bounds, "end").is_some()
    {
        return None;
    }
    let one = Value::Int(Int::Small(1));
    let n = r.get("frequency").unwrap_or(&one);
    let (n, per) = (num_value(n)?, num_value(field(r, "period"))?);
    let (count, length) = (num(&n)?.value, num(&per)?.value);
    let unit = at(r, "periodUnit").unwrap_or_else(|| field(r, "periodUnits"));
    let unit = unit_of_time(unit)?;
    if count < 1.0 || length <= 0.0 {
        return None;
    }
    let every = || format!("every {} {unit}s", fmt(&per));
    let mut said = if count == 1.0 && length != 1.0 {
        every()
    } else {
        let times = if count == 1.0 {
            "once".to_owned()
        } else {
            format!("{} times", fmt(&n))
        };
        let each = if length == 1.0 {
            let an = if unit == "hour" { "n" } else { "" };
            format!("a{an} {unit}")
        } else {
            every()
        };
        format!("{times} {each}")
    };
    if let Some(bounds) = r.get("boundsDuration") {
        let Value::Object(q) = bounds else {
            return None;
        };
        let long = num_value(field(q, "value"))?;
        let length = num(&long)?.value;
        let of = at(q, "code").unwrap_or_else(|| field(q, "unit"));
        let of = unit_of_time(of)?;
        if length == 0.0 || at(q, "comparator").is_some() {
            return None;
        }
        let s = if length == 1.0 { "" } else { "s" };
        said = format!("{said}, for {} {of}{s}", fmt(&long));
    }
    Some(said)
}

/// A Dosage in words: its text, else what its structured parts say ("2.5 mg, by mouth, once a day"). None for one
/// with a part this doesn't read: a dose is said whole or not at all.
fn dose(d: &Object) -> Option<String> {
    if let Value::Str(said) = field(d, "text")
        && !strip(said).is_empty()
    {
        return Some(said.clone());
    }
    let known = [
        "id",
        "sequence",
        "text",
        "doseAndRate",
        "doseQuantity",
        "doseRange",
        "route",
        "timing",
        "asNeededBoolean",
        "asNeededCodeableConcept",
    ];
    if beyond(d, &known) {
        return None;
    }
    let given = match at(d, "doseAndRate") {
        Some(Value::Array(given)) => match given.as_slice() {
            [Value::Object(given)]
                if !beyond(given, &["id", "type", "doseQuantity", "doseRange"]) =>
            {
                given
            }
            _ => return None,
        },
        Some(_) => return None,
        None => d,
    };
    let mut out: Vec<String> = Vec::new();
    if let Some(range) = given.get("doseRange") {
        let Value::Object(range) = range else {
            return None;
        };
        let (low, high) = (amount(field(range, "low"))?, amount(field(range, "high"))?);
        out.push(format!("{low} to {high}"));
    } else if let Some(quantity) = given.get("doseQuantity") {
        out.push(amount(quantity)?);
    }
    let said = |v: &Value| -> Option<String> {
        let words = text_of(v).ok()?;
        is_true(words).then(|| py_str(words))
    };
    if let Some(route) = d.get("route") {
        out.push(said(route)?);
    }
    if let Some(timing) = d.get("timing") {
        out.push(often(timing)?);
    }
    if let Some(why) = at(d, "asNeededCodeableConcept") {
        out.push(format!("as needed for {}", said(why)?));
    } else if at(d, "asNeededBoolean").is_some() {
        out.push("as needed".to_owned());
    }
    (!out.is_empty() && out.iter().all(|part| !part.is_empty())).then(|| out.join(", "))
}

/// A medication's instructions, each dose in words, in the order of its steps. Where one can't be, it is counted for
/// the notes, and only the source's own words are given: one step said alone would read as the whole dose.
fn instructions(p: &mut Parse, given: &Value, b: &mut Budget) -> Result<String, Stop> {
    let mut doses: Vec<&Object> = match given {
        Value::Array(given) => given
            .iter()
            .filter_map(|d| match d {
                Value::Object(d) if beyond(d, &["id", "sequence"]) => Some(d),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    b.cells(doses.len())?;
    let steps: Option<Vec<f64>> = doses
        .iter()
        .map(|d| num(field(d, "sequence")).map(|n| n.value))
        .collect();
    if let Some(steps) = steps {
        let mut ordered: Vec<(f64, &Object)> = steps.into_iter().zip(doses).collect();
        // -0 and 0 are one step, left as the file has them; no step is a NaN, which no number is read as
        ordered.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(Ordering::Equal));
        doses = ordered.into_iter().map(|(_, d)| d).collect();
    }
    let said: Vec<Option<String>> = doses.iter().map(|d| dose(d)).collect();
    let unread = said.iter().any(Option::is_none);
    p.clinical.unread_doses += usize::from(unread);
    let said: Vec<String> = said
        .into_iter()
        .zip(doses)
        .filter_map(|(said, d)| {
            let said = said?;
            let own = matches!(field(d, "text"), Value::Str(own) if *own == said);
            (!unread || (!said.is_empty() && own)).then_some(said)
        })
        .collect();
    Ok(said.join("; "))
}

/// A medicine's name: its concept, else the record its reference names
fn called<'s>(p: &Parse<'s>, o: &Object, hit: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
    let coded = words(field(o, "medicationCodeableConcept"))?;
    if is_true(coded) {
        return Ok(coded.clone());
    }
    let named = p.name(field(o, "medicationReference"), hit, b)?;
    Ok(if is_true(&named) {
        named
    } else {
        text("Medication")
    })
}

/// The first RxNorm code of a medicine, its own or that of the Medication it names
fn rxnorm<'s>(
    p: &Parse<'s>,
    o: &'s Object,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<Option<Value>, Stop> {
    let mut medication = None;
    if let Some(reference) = at(o, "medicationReference") {
        medication = p.get(reference, hit)?.map(|h| p.object(h)).transpose()?;
    }
    let own = codes(field(o, "medicationCodeableConcept"), Some(RXNORM)).map_err(|_| shape())?;
    if let Some(code) = own.first() {
        return Ok(Some((*code).clone()));
    }
    let coded = medication.map_or(&NULL, |m| field(m, "code"));
    // a Medication may be long, and named by many records
    b.cells(super::load::weight(coded))?;
    let codes = codes(coded, Some(RXNORM)).map_err(|_| shape())?;
    Ok(codes.first().map(|code| (*code).clone()))
}

/// Who prescribed what another record orders, that record read again for each that names it
fn prescriber<'s>(p: &Parse<'s>, other: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
    b.cells(size(p.object(other)?))?;
    p.who_of(other, b)
}

/// Whether a date is written as a date, on the calendar or not
fn date_form(s: &str) -> bool {
    let whole = |pattern: &str| s.len() == pattern.len() && starts_as(s, pattern);
    whole("0000-00") || whole("0000-00-00") || starts_as(s, "0000-00-00T00:00")
}

/// When a request or a statement says it was made or begins
fn when(o: &Object) -> Result<&Value, Stop> {
    if let Some(given) = ["authoredOn", "dateWritten"]
        .iter()
        .find_map(|key| at(o, key))
    {
        return Ok(given);
    }
    if let Some(period) = part(o, "effectivePeriod")?
        && let Some(given) = at(period, "start")
    {
        return Ok(given);
    }
    if let Some(given) = ["effectiveDateTime", "dateAsserted"]
        .iter()
        .find_map(|key| at(o, key))
    {
        return Ok(given);
    }
    let period = match part(o, "dispenseRequest")? {
        Some(request) => part(request, "validityPeriod")?,
        None => None,
    };
    Ok(period.map_or(&NULL, |period| field(period, "start")))
}

/// What a name kept for its note takes
fn held_name(key: &str, name: &Value) -> usize {
    block(key.len()) + heap(name) + RESULT_BYTES
}

/// The name of a medicine left out for its date, kept once
fn left_out(names: &mut IndexMap<String, Value>, name: Value, b: &mut Budget) -> Result<(), Stop> {
    if matches!(name, Value::Array(_) | Value::Object(_)) {
        return Err(shape());
    }
    let key = match &name {
        Value::Str(name) => format!("s{name}"),
        other => format!("o{}", py_str(other)),
    };
    if !names.contains_key(&key) {
        b.hold(held_name(&key, &name))?;
        names.insert(key, name);
    }
    Ok(())
}

/// A MedicationRequest, MedicationStatement or MedicationOrder
pub(super) fn request<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    if *field(o, "status") == text("entered-in-error") {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let when = when(o)?;
    let t = p.iso(when, b)?;
    let name = called(p, o, hit, b)?;
    working.name(&name, b)?;
    if t.is_none() && !matches!(when, Value::Str(s) if date_form(strip(s))) {
        let unread = !strip(&str_or_empty(when)).is_empty();
        let names = if unread {
            &mut p.clinical.unread_dates
        } else {
            &mut p.clinical.undated
        };
        left_out(names, name, b)?;
        working.done(b);
        return Ok(());
    }
    let doses = at(o, "dosageInstruction").unwrap_or_else(|| field(o, "dosage"));
    let instructions = instructions(p, doses, b)?;
    let mut status = cap(&str_or_empty(field(o, "status")));
    if status == "Unknown" {
        // Sanguity's own export's
        if let Value::Str(reason) = words(field(o, "statusReason"))?
            && last_listed(reason).is_some()
        {
            status.clone_from(reason);
        }
    }
    let org = p.org_of(hit, b)?;
    let who = p.who_of(hit, b)?;
    working.name(&org, b)?;
    working.name(&who, b)?;
    let source = if is_true(&org) {
        org.clone()
    } else {
        who.clone()
    };
    let mut detail = object([
        ("type", text("med")),
        ("instructions", text(&instructions)),
        ("status", text(&status)),
        ("src", source),
    ]);
    let prescribed = if *field(o, "resourceType") == text("MedicationStatement") {
        // a statement's prescriber is its request's
        let mut found = text("");
        for reference in looped(o, "basedOn")?.0 {
            b.cells(1)?;
            let Some(other) = p.get_of(reference, hit, &["MedicationRequest"])? else {
                continue;
            };
            let who = prescriber(p, other, b)?;
            if is_true(&who) {
                working.name(&who, b)?;
                found = who;
                break;
            }
        }
        found
    } else {
        who
    };
    if is_true(&prescribed) {
        detail.insert("prescriber", prescribed);
    }
    let end = match part(o, "effectivePeriod")? {
        Some(period) => p.iso(field(period, "end"), b)?,
        None => None,
    };
    if let (Some(end), Some(t)) = (end, &t)
        && end > *t
    {
        detail.insert("end", Value::Str(end));
    }
    if let Some(code) = rxnorm(p, o, hit, b)? {
        detail.insert("rxnorm", code);
    }
    let sub = joined(&[&text(&instructions), &text(&status)])?;
    let key = p.key(hit, b)?;
    if let Some(t) = &t {
        p.add(
            Event {
                t,
                kind: "med",
                title: &name,
                sub,
                detail,
                end: None,
                extra: Vec::new(),
                key,
            },
            b,
        )?;
    }
    working.done(b);
    Ok(())
}

/// A MedicationDispense
pub(super) fn dispense<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let not = [
        "entered-in-error",
        "cancelled",
        "declined",
        "stopped",
        "preparation",
        "in-progress",
    ];
    if matches!(field(o, "status"), Value::Str(s) if not.contains(&s.as_str())) {
        return Ok(());
    }
    let given = at(o, "whenHandedOver").unwrap_or_else(|| field(o, "whenPrepared"));
    let Some(t) = p.iso(given, b)? else {
        return Ok(());
    };
    let key = p.key(hit, b)?;
    if !p.fresh(&key, b)? {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let name = called(p, o, hit, b)?;
    working.name(&name, b)?;
    let mut pharmacy = text("");
    for performer in looped(o, "performer")?.0 {
        b.cells(1)?;
        let Value::Object(performer) = performer else {
            continue;
        };
        let named = p.name(field(performer, "actor"), hit, b)?;
        if is_true(&named) {
            pharmacy = named;
            break;
        }
    }
    if !is_true(&pharmacy) && at(o, "location").is_some() {
        pharmacy = p.name(field(o, "location"), hit, b)?;
    }
    working.name(&pharmacy, b)?;
    let supply = match field(o, "daysSupply") {
        Value::Object(supply) => num_value(field(supply, "value")),
        _ => None,
    };
    let quantity = match field(o, "quantity") {
        Value::Object(q) => {
            let number = num_value(field(q, "value")).map(|n| fmt(&n));
            let mut out = number.unwrap_or_default();
            match field(q, "unit") {
                Value::Str(unit) if !unit.is_empty() => {
                    if !out.is_empty() {
                        out.push(' ');
                    }
                    out.push_str(unit);
                }
                other if is_true(other) => return Err(shape()),
                _ => {}
            }
            out
        }
        _ => String::new(),
    };
    let code = rxnorm(p, o, hit, b)?;
    let mut prescribed = text("");
    for reference in looped(o, "authorizingPrescription")?.0 {
        b.cells(1)?;
        if let Some(other) = p.get(reference, hit)? {
            prescribed = prescriber(p, other, b)?;
            break;
        }
    }
    working.name(&prescribed, b)?;
    let instructions = instructions(p, field(o, "dosageInstruction"), b)?;
    let status = cap(&str_or_empty(field(o, "status")));
    let source = if is_true(&pharmacy) {
        pharmacy.clone()
    } else {
        text("FHIR")
    };
    let days = supply
        .as_ref()
        .filter(|n| is_true(n))
        .map_or_else(String::new, |n| format!("{}-day supply", fmt(n)));
    let sub = joined(&[&text("Pharmacy fill"), &pharmacy, &text(&days)])?;
    let none_if_empty = |v: Value| if is_true(&v) { v } else { Value::Null };
    let mut detail = Object::new();
    for (key, value) in [
        ("type", text("med")),
        ("instructions", none_if_empty(Value::Str(instructions))),
        ("status", none_if_empty(Value::Str(status))),
        ("src", source),
        ("pharmacy", none_if_empty(pharmacy)),
        ("daysSupply", supply.unwrap_or(Value::Null)),
        ("quantity", none_if_empty(Value::Str(quantity))),
        ("prescriber", none_if_empty(prescribed)),
        ("rxnorm", code.unwrap_or(Value::Null)),
    ] {
        if value != Value::Null {
            detail.insert(key, value);
        }
    }
    // the key is read again here
    let key = p.key(hit, b)?;
    p.add(
        Event {
            t: &t,
            kind: "rx",
            title: &name,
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

/// The note of the medicines left out for their dates: each name once, the first 20
fn undated_said(names: &[&Value], unread: bool) -> Result<String, Stop> {
    let mut shown = Vec::new();
    for name in names.iter().take(20) {
        let Value::Str(name) = name else {
            return Err(shape());
        };
        shown.push(if name.chars().nth(150).is_some() {
            format!("{}\u{2026}", start(name, 149))
        } else {
            name.clone()
        });
    }
    let mut shown = shown.join(", ");
    if names.len() > 20 {
        shown = format!("{shown} and {} more", names.len() - 20);
    }
    let one = names.len() == 1;
    let pick = |a: &'static str, many: &'static str| if one { a } else { many };
    Ok(format!(
        "The medication records: left out {shown}: {} no start date{}. Add {} under Medications, with the date {} \
         started, to keep {}.",
        pick("it has", "they have"),
        if unread { " Sanguity can read" } else { "" },
        pick("it", "them"),
        pick("it was", "each was"),
        pick("it", "them"),
    ))
}

/// A name as it is compared with another: a text, else what Python writes it as
fn compared(name: &Value) -> (bool, Cow<'_, str>) {
    match name {
        Value::Str(name) => (true, Cow::Borrowed(name)),
        other => (false, Cow::Owned(py_str(other))),
    }
}

/// The notes on doses not read and on medicines left out for their dates
pub(super) fn said(p: &mut Parse, b: &mut Budget) -> Result<Vec<Warning>, Stop> {
    let mut out = Vec::new();
    let n = p.clinical.unread_doses;
    if n > 0 {
        let s = if n == 1 { "" } else { "s" };
        out.push(Warning::Plain(format!(
            "The dose of {n} medication{s} is in a form Sanguity doesn't read, so it isn't shown, or not all of it: \
             see the original for how to take it."
        )));
    }
    let undated = std::mem::take(&mut p.clinical.undated);
    let unread = std::mem::take(&mut p.clinical.unread_dates);
    if undated.is_empty() && unread.is_empty() {
        return Ok(out);
    }
    // another record of it has its date
    let mut here: HashSet<(bool, Cow<str>)> = HashSet::new();
    for event in &p.events {
        if matches!(event.get("k"), Some(Value::Str(k)) if k == "med") {
            b.cells(1)?;
            match event.get("title") {
                // no set holds a list or an object
                Some(Value::Array(_) | Value::Object(_)) => return Err(shape()),
                Some(title) => here.insert(compared(title)),
                None => false,
            };
        }
    }
    let kept = undated.iter().chain(&unread);
    let kept: usize = kept.map(|(key, name)| held_name(key, name)).sum();
    for (names, unread) in [(undated, false), (unread, true)] {
        let names: Vec<&Value> = names
            .values()
            .filter(|name| !here.contains(&compared(name)))
            .collect();
        if !names.is_empty() {
            let said = undated_said(&names, unread)?;
            b.hold(block(said.len()) + RESULT_BYTES)?;
            out.push(Warning::Plain(said));
        }
    }
    b.release(kept);
    Ok(out)
}
