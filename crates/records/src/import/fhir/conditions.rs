//! Conditions, and allergies and intolerances: each an entry of `problems`

use std::borrow::Cow;

use indexmap::IndexSet;
use pycompat::json::{Object, Value};
use pycompat::text::{lower, strip};

use super::load::Hit;
use super::parse::{
    Parse, Working, code_of, field, items, keep, object, objects, part, shape, start, status,
    str_or_empty, system_name, text, words,
};
use super::value::{at, cap, codes, is_true, said};
use crate::import::clinical::{Allergy, allergy as entry, dated, line, says_none_known};
use crate::import::clinical::{second_code, with_note};
use crate::import::{Budget, Stop};
use crate::labs::row::block;

/// A record its source says was never so
const NEVER: [&str; 2] = ["entered in error", "refuted"];

/// A Condition's code systems, by their URL and OID, in the order a code is chosen
const SYSTEMS: [([&str; 2], &str); 3] = [
    (
        [
            "http://hl7.org/fhir/sid/icd-10-cm",
            "urn:oid:2.16.840.1.113883.6.90",
        ],
        "ICD-10-CM",
    ),
    (
        [
            "http://hl7.org/fhir/sid/icd-10",
            "urn:oid:2.16.840.1.113883.6.3",
        ],
        "ICD-10",
    ),
    (
        ["http://snomed.info/sct", "urn:oid:2.16.840.1.113883.6.96"],
        "SNOMED CT",
    ),
];

/// A coding's system, without a "/" at its end, and its code, where both are texts and the code says something
fn coded(c: &Value) -> Option<(&str, &str)> {
    let Value::Object(c) = c else {
        return None;
    };
    let (Value::Str(system), Value::Str(code)) = (field(c, "system"), field(c, "code")) else {
        return None;
    };
    let code = strip(code);
    (!code.is_empty()).then(|| (system.trim_end_matches('/'), code))
}

/// The ICD-10-CM coding of a Condition's code, else ICD-10's, else SNOMED CT's
fn condition_code(cc: &Value) -> Option<(&str, &'static str)> {
    let Value::Object(cc) = cc else {
        return None;
    };
    let Value::Array(codings) = field(cc, "coding") else {
        return None;
    };
    SYSTEMS.iter().find_map(|(systems, name)| {
        let mut found = codings.iter().filter_map(coded);
        let found = found.find(|(system, _)| systems.contains(system));
        found.map(|(_, code)| (code, *name))
    })
}

/// When a Condition says it began, else when it was recorded
fn onset(o: &Object) -> Result<&Value, Stop> {
    if let Some(given) = at(o, "onsetDateTime") {
        return Ok(given);
    }
    if let Some(period) = part(o, "onsetPeriod")?
        && let Some(given) = at(period, "start")
    {
        return Ok(given);
    }
    let recorded = ["recordedDate", "dateRecorded"];
    let given = recorded.iter().find_map(|key| at(o, key));
    Ok(given.unwrap_or_else(|| field(o, "assertedDate")))
}

/// Whether a Condition's category says it is a health concern
fn concern(o: &Object, b: &mut Budget) -> Result<bool, Stop> {
    let category = match field(o, "category") {
        Value::Array(all) => all.first(),
        one => Some(one),
    };
    let Some(category) = category else {
        return Ok(false);
    };
    let codes = codes(category, None).map_err(|_| shape())?;
    b.cells(codes.len())?;
    if codes
        .iter()
        .any(|c| matches!(c, Value::Array(_) | Value::Object(_)))
    {
        return Err(shape());
    }
    Ok(codes.contains(&&text("health-concern")))
}

/// The organization a record is of, else who did or said it
pub(super) fn source<'s>(
    p: &Parse<'s>,
    hit: Hit<'s>,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Value, Stop> {
    let mut source = p.org_of(hit, b)?;
    if !is_true(&source) {
        source = p.who_of(hit, b)?;
    }
    working.name(&source, b)?;
    Ok(source)
}

/// The day of a date the record gives, null where it is none
pub(super) fn day<'s>(p: &mut Parse<'s>, given: &Value, b: &mut Budget) -> Result<Value, Stop> {
    let read = p.iso(given, b)?;
    Ok(match read.as_deref().map(|t| start(t, 10)) {
        Some(day) if !day.is_empty() => text(day),
        _ => Value::Null,
    })
}

/// A Condition
pub(super) fn condition<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let mut working = Working::of(o, b)?;
    let verified = lower(&status(field(o, "verificationStatus"))?);
    if !NEVER.contains(&verified.as_str()) {
        let onset = onset(o)?;
        let concern = concern(o, b)?;
        let coded = words(field(o, "code"))?;
        let name = if is_true(coded) {
            coded.clone()
        } else {
            text("Condition")
        };
        let kind = if concern {
            "Health concern"
        } else {
            "Diagnosis"
        };
        let date = day(p, onset, b)?;
        let mut said = status(field(o, "clinicalStatus"))?;
        if said.is_empty() && at(o, "abatementDateTime").is_some() {
            "Resolved".clone_into(&mut said);
        }
        let source = source(p, hit, &mut working, b)?;
        let mut entry = object([
            ("name", name),
            ("type", text(kind)),
            ("date", date),
            ("status", Value::Str(said)),
            ("src", source),
            ("key", Value::Str(p.key(hit, b)?)),
        ]);
        let written = match onset {
            Value::Str(s) => s.as_str(),
            _ => "",
        };
        let day = match entry.get("date") {
            Some(Value::Str(day)) => Some(day.as_str()),
            _ => None,
        };
        if let Some(part) = dated(day, written, p.a.edition) {
            entry.insert("dated", Value::Str(part));
        }
        if let Some((code, system)) = condition_code(field(o, "code")) {
            entry.insert("code", text(code));
            entry.insert("system", text(system));
        }
        keep(&mut p.clinical.problems, entry, b)?;
    }
    working.done(b);
    Ok(())
}

/// A list's members, or the value alone
fn one_or_more(v: &Value) -> &[Value] {
    match v {
        Value::Array(all) => all,
        one => std::slice::from_ref(one),
    }
}

/// The text at `key`, where it is one
fn written<'a>(o: &'a Object, key: &str) -> Option<Cow<'a, str>> {
    match o.get(key) {
        Some(Value::Str(s)) => Some(Cow::Borrowed(s)),
        _ => None,
    }
}

/// The words an AllergyIntolerance holds beside its own: its notes, its reactions', the other texts and codings of
/// its code and substance
fn beside<'a>(
    o: &'a Object,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Vec<Cow<'a, str>>, Stop> {
    let mut out = Vec::new();
    let mut put = |words: Option<Cow<'a, str>>, b: &mut Budget| -> Result<(), Stop> {
        b.cells(1)?;
        if let Some(words) = words {
            working.more(size_of::<Cow<str>>(), b)?;
            out.push(words);
        }
        Ok(())
    };
    let note = |n: &'a Value| match n {
        Value::Object(n) => written(n, "text"),
        Value::Str(s) => Some(Cow::Borrowed(s.as_str())),
        _ => None,
    };
    for key in ["note", "comment"] {
        for n in one_or_more(field(o, key)) {
            put(note(n), b)?;
        }
    }
    for reaction in one_or_more(field(o, "reaction")) {
        let Value::Object(reaction) = reaction else {
            continue;
        };
        for n in one_or_more(field(reaction, "note")) {
            put(note(n), b)?;
        }
        put(written(reaction, "description"), b)?;
        put(Some(said(field(reaction, "substance")).into()), b)?;
        for shown in one_or_more(field(reaction, "manifestation")) {
            let concept = match shown {
                Value::Object(m) => m.get("concept").unwrap_or(shown),
                _ => shown,
            };
            put(Some(said(concept).into()), b)?;
        }
    }
    put(written(o, "onsetString"), b)?;
    for key in ["code", "substance"] {
        let Value::Object(cc) = field(o, key) else {
            continue;
        };
        put(written(cc, "text"), b)?;
        for coding in one_or_more(field(cc, "coding")) {
            let Value::Object(c) = coding else {
                continue;
            };
            let system = str_or_empty(field(c, "system"));
            let system = system_name(system.trim_end_matches('/'));
            let shown = field(c, "display");
            // a display that is no text says nothing, and stands in the code's way all the same
            if !matches!(shown, Value::Str(_)) && is_true(shown) {
                continue;
            }
            let code = str_or_empty(field(c, "code"));
            let beside = second_code(&str_or_empty(shown), &code, system);
            put(Some(beside.into()), b)?;
        }
    }
    Ok(out)
}

/// An AllergyIntolerance
pub(super) fn allergy<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let mut working = Working::of(o, b)?;
    let verified = lower(&status(field(o, "verificationStatus"))?);
    let stated = str_or_empty(field(o, "status"));
    if NEVER.contains(&verified.as_str()) || ["entered-in-error", "refuted"].contains(&&*stated) {
        working.done(b);
        return Ok(());
    }
    let cc = at(o, "code").unwrap_or_else(|| field(o, "substance"));
    let reactions: Vec<&Object> = objects(o, "reaction")?.collect();
    // the worst, the first of those alike
    let mut worst = (0, String::new());
    for (at_reaction, reaction) in reactions.iter().enumerate() {
        let severity = str_or_empty(field(reaction, "severity"));
        let rank = match lower(&severity).as_str() {
            "mild" => 1,
            "moderate" => 2,
            "severe" => 3,
            _ => 0,
        };
        if at_reaction == 0 || rank > worst.0 {
            worst = (rank, severity);
        }
    }
    let substance = line(words(cc)?);
    let mut shown: IndexSet<String> = IndexSet::new();
    for reaction in &reactions {
        items(field(reaction, "manifestation"), b, |m, b| {
            let words = line(words(m)?);
            if !words.is_empty() && !shown.contains(&words) {
                working.more(2 * (block(words.len()) + size_of::<String>()), b)?;
                shown.insert(words);
            }
            Ok(true)
        })?;
    }
    let shown: Vec<String> = shown.into_iter().collect();
    let criticality = match str_or_empty(field(o, "criticality")).as_str() {
        "CRITL" => "Low".to_owned(),
        "CRITH" => "High".to_owned(),
        "CRITU" => "Unable to assess".to_owned(),
        _ => at(o, "criticality").map_or_else(String::new, line),
    };
    let mut said_status = status(field(o, "clinicalStatus"))?;
    if said_status.is_empty() {
        said_status = cap(&stated);
    }
    let onset = ["onsetDateTime", "onset", "recordedDate"]
        .iter()
        .find_map(|key| at(o, key))
        .unwrap_or_else(|| field(o, "assertedDate"));
    let date = day(p, onset, b)?;
    let source = line(&source(p, hit, &mut working, b)?);
    let (code, system) = match code_of(cc, None)? {
        Some((code, system)) => (line(code), system),
        None => (String::new(), ""),
    };
    let read = Allergy {
        substance: &substance,
        reactions: &shown,
        severity: &worst.1,
        criticality: &criticality,
        status: &said_status,
        date: match &date {
            Value::Str(day) => Some(day),
            _ => None,
        },
        src: &source,
        code: &code,
        system,
        written: match onset {
            Value::Str(s) => s,
            _ => "",
        },
    };
    // whether it says none is known is read from a copy of its words, taken apart
    working.more(substance.len().saturating_mul(4), b)?;
    let mut made = entry(&read, p.a.edition);
    if says_none_known(&made) {
        made = with_note(made, beside(o, &mut working, b)?);
    }
    made.insert("key", Value::Str(p.key(hit, b)?));
    keep(&mut p.clinical.problems, made, b)?;
    working.done(b);
    Ok(())
}
