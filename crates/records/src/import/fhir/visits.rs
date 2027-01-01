//! Encounters, appointments, procedures and imaging studies

use indexmap::IndexSet;
use pycompat::date::Date;
use pycompat::json::{Object, Value, py_str};
use pycompat::text::{lower, strip};

use super::load::Hit;
use super::parse::{
    Event, Joined, NULL, Parse, Working, count, field, items, joined, keep, listed, object,
    objects, part, records, shape, start, str_or_empty, text, words,
};
use super::vaccines::kind_of_actor;
use super::value::{at, cap, is_true};
use crate::import::{Budget, Stop};
use crate::labs::row::block;
use crate::read::html;

/// The name a reference at `key` shows, "" where there is none
fn named<'s>(
    p: &Parse<'s>,
    o: &Object,
    key: &str,
    hit: Hit<'s>,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Value, Stop> {
    if at(o, key).is_none() {
        return Ok(text(""));
    }
    let name = p.name(field(o, key), hit, b)?;
    working.name(&name, b)?;
    Ok(name)
}

/// The first of these concepts that says something, else `otherwise`
fn titled(o: &Object, keys: &[&str], otherwise: &str) -> Result<Value, Stop> {
    for key in keys {
        let said = words(field(o, key))?;
        if is_true(said) {
            return Ok(said.clone());
        }
    }
    Ok(text(otherwise))
}

/// The reasons a record gives, joined
fn reasons(o: &Object, b: &mut Budget) -> Result<String, Stop> {
    let given = at(o, "reasonCode").unwrap_or_else(|| field(o, "reason"));
    listed(given, "; ", false, b, words)
}

/// A value or null where it counts as false
fn or_null(v: Value) -> Value {
    if is_true(&v) { v } else { Value::Null }
}

/// What a procedure or a study says, as the parts of a report: each part that has something
fn report<const N: usize>(parts: [(&str, Value); N]) -> Value {
    let said = parts.into_iter().filter(|(_, v)| is_true(v));
    let said = said.map(|(k, v)| Value::Array(vec![text(k), v, count(0)]));
    Value::Array(said.collect())
}

/// The detail of a procedure or a study
struct Told<'a> {
    title: &'a Value,
    t: &'a str,
    who: Value,
    status: String,
    org: Value,
    report: Value,
}

impl Told<'_> {
    fn detail(self) -> Object {
        object([
            ("type", text("result")),
            ("order", self.title.clone()),
            ("name", self.title.clone()),
            ("collected", text(&start(self.t, 16).replace('T', " "))),
            ("resulted", text(start(self.t, 10))),
            ("provider", or_null(self.who)),
            ("status", Value::Str(self.status)),
            ("lab", or_null(self.org)),
            ("dx", Value::Array(Vec::new())),
            ("rows", Value::Array(Vec::new())),
            ("report", self.report),
            ("comments", Value::Array(Vec::new())),
        ])
    }
}

/// The name a DSTU2 performer only shows, of the first that shows one and refers to nothing
fn shown_performer(o: &Object, b: &mut Budget) -> Result<Value, Stop> {
    let given = match field(o, "performer") {
        Value::Array(all) => all.as_slice(),
        one => std::slice::from_ref(one),
    };
    for performer in given {
        b.cells(1)?;
        let actor = match performer {
            Value::Object(given) => at(given, "actor").unwrap_or(performer),
            other if is_true(other) => return Err(shape()),
            other => other,
        };
        if let Value::Object(actor) = actor
            && let Some(display) = at(actor, "display")
            && at(actor, "reference").is_none()
        {
            return Ok(display.clone());
        }
    }
    Ok(text(""))
}

/// A Procedure: a `procedure` event
pub(super) fn procedure<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let stated = field(o, "status");
    if *stated == text("entered-in-error")
        || *stated == text("not-done")
        || at(o, "notPerformed").is_some()
    {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let period = |key| -> Result<&Value, Stop> {
        Ok(part(o, "performedPeriod")?.map_or(&NULL, |period| field(period, key)))
    };
    let given = match at(o, "performedDateTime") {
        Some(given) => given,
        None => period("start")?,
    };
    let Some(t) = p.iso(given, b)? else {
        working.done(b);
        return Ok(());
    };
    let title = titled(o, &["code"], "Procedure")?;
    let mut who = p.who_of(hit, b)?;
    if !is_true(&who) {
        who = shown_performer(o, b)?;
    }
    working.name(&who, b)?;
    let mut org = p.org_of(hit, b)?;
    if !is_true(&org) {
        org = named(p, o, "location", hit, &mut working, b)?;
    } else {
        working.name(&org, b)?;
    }
    let reason = reasons(o, b)?;
    let body = words(field(o, "bodySite"))?.clone();
    let outcome = words(field(o, "outcome"))?.clone();
    let mut notes = Joined::default();
    let given = at(o, "note").unwrap_or_else(|| field(o, "notes"));
    items(given, b, |n, b| {
        if let Value::Object(n) = n {
            notes.push(field(n, "text"), false, b)?;
        }
        Ok(true)
    })?;
    let report = report([
        ("Reason", Value::Str(reason)),
        ("Body site", body),
        ("Outcome", outcome),
        ("Notes", Value::Str(notes.join("; ", b))),
    ]);
    let end = p.iso(period("end")?, b)?;
    let sub = joined(&[&who, &org])?;
    let detail = Told {
        title: &title,
        t: &t,
        who,
        status: cap(&str_or_empty(field(o, "status"))),
        org,
        report,
    }
    .detail();
    let key = p.key(hit, b)?;
    p.add(
        Event {
            t: &t,
            kind: "procedure",
            title: &title,
            sub,
            detail,
            end: end.as_deref().filter(|end| *end > t.as_str()),
            extra: Vec::new(),
            key,
        },
        b,
    )?;
    working.done(b);
    Ok(())
}

/// An Appointment that is booked or pending: an entry of `upcoming`
pub(super) fn appointment<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let stated = field(o, "status");
    if *stated != text("booked") && *stated != text("pending") {
        return Ok(());
    }
    let Some(t) = p.iso(field(o, "start"), b)? else {
        return Ok(());
    };
    let key = p.key(hit, b)?;
    if !p.fresh(&key, b)? {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let (mut who, mut place) = (text(""), text(""));
    items(field(o, "participant"), b, |participant, b| {
        let actor = match participant {
            Value::Object(participant) => at(participant, "actor"),
            _ => None,
        };
        let kind = kind_of_actor(p, actor, hit)?;
        let Some(actor) = actor else {
            return Ok(true);
        };
        let slot = match kind {
            "Practitioner" | "PractitionerRole" => &mut who,
            "Location" | "HealthcareService" | "Organization" => &mut place,
            _ => return Ok(true),
        };
        if !is_true(slot) {
            *slot = p.name(actor, hit, b)?;
            working.name(slot, b)?;
        }
        Ok(true)
    })?;
    let title = match at(o, "description") {
        Some(description) => description.clone(),
        None => titled(
            o,
            &["serviceType", "appointmentType", "type"],
            "Appointment",
        )?,
    };
    let reason = reasons(o, b)?;
    // the key is read again here
    let key = p.key(hit, b)?;
    let entry = object([
        ("t", Value::Str(t)),
        ("title", title),
        ("who", who),
        ("where", place),
        ("dx", Value::Str(reason)),
        ("procs", Value::Array(Vec::new())),
        ("key", Value::Str(key)),
    ]);
    keep(&mut p.clinical.upcoming, entry, b)?;
    working.done(b);
    Ok(())
}

/// A DICOM modality in plain words
fn modality(code: &str) -> &str {
    match code {
        "CT" => "CT",
        "MR" => "MRI",
        "DX" | "CR" => "X-ray",
        "US" => "Ultrasound",
        "MG" => "Mammogram",
        "NM" => "Nuclear medicine",
        "PT" => "PET",
        "XA" => "Angiography",
        "RF" => "Fluoroscopy",
        "BMD" => "Bone density",
        other => other,
    }
}

/// The modalities of a study and its series, each once
fn modalities(
    o: &Object,
    series: &[&Object],
    working: &mut Working,
    b: &mut Budget,
) -> Result<Vec<String>, Stop> {
    let mut out: IndexSet<String> = IndexSet::new();
    for one in series.iter().copied().chain([o]) {
        let given = match field(one, "modality") {
            Value::Array(all) => all.as_slice(),
            one => std::slice::from_ref(one),
        };
        for m in given {
            b.cells(1)?;
            let Value::Object(m) = m else {
                continue;
            };
            let Some(code) = at(m, "display").or_else(|| at(m, "code")) else {
                continue;
            };
            // one that is no text fails where they are joined
            let Value::Str(code) = code else {
                return Err(shape());
            };
            let said = modality(code);
            if !out.contains(said) {
                working.more(2 * (block(said.len()) + size_of::<String>()), b)?;
                out.insert(said.to_owned());
            }
        }
    }
    Ok(out.into_iter().collect())
}

/// An ImagingStudy that no report here describes: an `imaging` event
pub(super) fn imaging<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let Some(t) = p.iso(field(o, "started"), b)? else {
        return Ok(());
    };
    let stated = field(o, "status");
    if p.reported_studies.contains(&hit)
        || *stated == text("entered-in-error")
        || *stated == text("cancelled")
    {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let series: Vec<&Object> = objects(o, "series")?.collect();
    let modalities = modalities(o, &series, &mut working, b)?;
    let title = match at(o, "description") {
        Some(description) => description.clone(),
        None => {
            let otherwise = if modalities.is_empty() {
                "Imaging study".to_owned()
            } else {
                format!("{} study", modalities.join(" / "))
            };
            titled(o, &["procedureCode"], &otherwise)?
        }
    };
    let mut org = named(p, o, "location", hit, &mut working, b)?;
    if !is_true(&org) {
        org = p.org_of(hit, b)?;
        working.name(&org, b)?;
    }
    let who = named(p, o, "referrer", hit, &mut working, b)?;
    let mut sites = Joined::default();
    for one in &series {
        sites.push(words(field(one, "bodySite"))?, true, b)?;
    }
    let shown = |v: &Value| {
        if is_true(v) { py_str(v) } else { String::new() }
    };
    let number = match at(o, "numberOfSeries") {
        Some(number) => py_str(number),
        None if series.is_empty() => String::new(),
        None => series.len().to_string(),
    };
    let reason = listed(field(o, "reasonCode"), "; ", false, b, words)?;
    let report = report([
        ("Modality", Value::Str(modalities.join(", "))),
        ("Body site", Value::Str(sites.join(", ", b))),
        ("Series", Value::Str(number)),
        ("Images", Value::Str(shown(field(o, "numberOfInstances")))),
        ("Reason", Value::Str(reason)),
    ]);
    let sub = joined(&[&who, &org])?;
    let detail = Told {
        title: &title,
        t: &t,
        who,
        status: cap(&str_or_empty(stated)),
        org,
        report,
    }
    .detail();
    let key = p.key(hit, b)?;
    p.add(
        Event {
            t: &t,
            kind: "imaging",
            title: &title,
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

/// The kind of visit a class code says
fn class_title(code: &str) -> Option<&'static str> {
    Some(match code {
        "AMB" | "ambulatory" | "outpatient" => "Outpatient visit",
        "EMER" | "emergency" => "Emergency visit",
        "VR" => "Virtual visit",
        "HH" => "Home visit",
        "OBSENC" => "Observation stay",
        "PRENC" => "Pre-admission visit",
        "SS" => "Day surgery",
        _ => return None,
    })
}

const INPATIENT: [&str; 5] = ["IMP", "ACUTE", "NONAC", "inpatient", "inpatient encounter"];

/// The class of an Encounter and its code, "" for none
fn class(o: &Object) -> (&Value, &Value) {
    static NONE: Value = Value::Str(String::new());
    let class = match field(o, "class") {
        Value::Array(all) => all.first().unwrap_or(&NULL),
        one => one,
    };
    let code = match class {
        Value::Object(class) => field(class, "code"),
        other => other,
    };
    (class, if is_true(code) { code } else { &NONE })
}

/// What an Encounter's reasons and diagnoses name, each once
fn diagnoses<'s>(p: &Parse<'s>, o: &Object, hit: Hit<'s>, b: &mut Budget) -> Result<String, Stop> {
    let mut out = Joined::default();
    let given = at(o, "reasonCode").unwrap_or_else(|| field(o, "reason"));
    items(given, b, |c, b| {
        out.push(words(c)?, true, b)?;
        Ok(true)
    })?;
    items(field(o, "diagnosis"), b, |d, b| {
        let Value::Object(d) = d else {
            return Err(shape());
        };
        let found = p.get(field(d, "condition"), hit)?;
        let code = match found {
            Some(found) => field(p.object(found)?, "code"),
            None => &NULL,
        };
        // a concept may be long, and named by many
        b.cells(super::load::weight(code))?;
        let mut said = words(code)?;
        if !is_true(said) {
            said = part(d, "condition")?.map_or(&NULL, |c| field(c, "display"));
        }
        if is_true(said) {
            out.push(said, true, b)?;
        }
        Ok(true)
    })?;
    Ok(out.join("; ", b))
}

/// The text of each `<p>...</p>` of a narrative
fn paragraphs(div: &str) -> impl Iterator<Item = &str> {
    let mut rest = div;
    std::iter::from_fn(move || {
        let (_, after) = rest.split_once("<p>")?;
        let (inside, after) = after.split_once("</p>")?;
        rest = after;
        Some(inside)
    })
}

/// The visit's note and the procedures done at it, from the narrative a record adds to its Encounter
fn narrative(o: &Object, working: &mut Working, b: &mut Budget) -> Result<(Value, String), Stop> {
    let mut procedures = Vec::new();
    let mut note = Vec::new();
    let said = part(o, "text")?;
    let added = said.filter(|said| *field(said, "status") == text("additional"));
    let div = match added.and_then(|said| at(said, "div")) {
        Some(Value::Str(div)) => div.as_str(),
        Some(_) => return Err(shape()),
        None => "",
    };
    // the copies made as its tags and entities are read, and each paragraph and procedure kept
    let pieces = div.matches("<p>").count() + div.matches("; ").count();
    let bytes = (3 * div.len()).saturating_add(pieces.saturating_mul(PIECE));
    working.more(bytes, b)?;
    for inside in paragraphs(div) {
        let paragraph = html::strip(inside);
        let paragraph = strip(&paragraph);
        match paragraph.strip_prefix("Procedures: ") {
            Some(listed) => {
                let listed = listed.split("; ").filter(|x| !x.is_empty());
                procedures.extend(listed.map(text));
            }
            None if !paragraph.is_empty() => note.push(paragraph.to_owned()),
            None => {}
        }
    }
    Ok((Value::Array(procedures), note.join("\n\n")))
}

/// What a paragraph or a procedure takes beside its letters, as it is kept
const PIECE: usize = 96;

/// The nights between the days of two times
fn nights(from: &str, to: &str) -> Result<i64, Stop> {
    let day = |t| Date::parse(start(t, 10)).ok_or_else(shape);
    Ok(day(to)?.ordinal() - day(from)?.ordinal())
}

/// An Encounter: a visit, a hospital stay, or for a planned one an entry of `upcoming`
pub(super) fn encounter<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    let stated = field(o, "status");
    if *stated == text("entered-in-error") || *stated == text("cancelled") {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let period = part(o, "period")?;
    let at_period = |key| period.map_or(&NULL, |period| field(period, key));
    let t = p.iso(at_period("start"), b)?;
    let end = p.iso(at_period("end"), b)?;
    let (class, code) = class(o);
    let mut title = words(field(o, "type"))?.clone();
    if !is_true(&title) {
        title = match code {
            Value::Array(_) | Value::Object(_) => return Err(shape()),
            Value::Str(code) => class_title(code).map_or(Value::Null, text),
            _ => Value::Null,
        };
    }
    if !is_true(&title) {
        let said = words(class)?;
        title = if is_true(said) {
            said.clone()
        } else {
            text("Visit")
        };
    }
    let mut who = text("");
    for participant in records(o, "participant")? {
        b.cells(1)?;
        let Value::Object(participant) = participant else {
            return Err(shape());
        };
        let reference =
            at(participant, "individual").unwrap_or_else(|| field(participant, "actor"));
        who = p.name(reference, hit, b)?;
        if is_true(&who) {
            working.name(&who, b)?;
            break;
        }
    }
    let mut place = text("");
    for location in records(o, "location")? {
        b.cells(1)?;
        let Value::Object(location) = location else {
            return Err(shape());
        };
        let name = p.name(field(location, "location"), hit, b)?;
        if is_true(&name) {
            working.name(&name, b)?;
            place = name;
            break;
        }
    }
    let org = named(p, o, "serviceProvider", hit, &mut working, b)?;
    let dx = diagnoses(p, o, hit, b)?;
    let there = if is_true(&place) {
        place.clone()
    } else {
        org.clone()
    };
    if *stated == text("planned") {
        if let Some(t) = t {
            let entry = object([
                ("t", Value::Str(t)),
                ("title", title),
                ("who", who),
                ("where", there),
                ("dx", Value::Str(dx)),
                ("procs", Value::Array(Vec::new())),
                ("key", Value::Str(p.key(hit, b)?)),
            ]);
            keep(&mut p.clinical.upcoming, entry, b)?;
        }
        working.done(b);
        return Ok(());
    }
    // one that is no text fails here
    let Value::Str(code) = code else {
        return Err(shape());
    };
    if INPATIENT.contains(&code.as_str()) || INPATIENT.contains(&lower(code).as_str()) {
        let Some(t) = t else {
            working.done(b);
            return Ok(());
        };
        let until = match &end {
            Some(end) if *end > t => end.clone(),
            _ => format!("{}T23:59:00", start(&t, 10)),
        };
        let nights = nights(&t, &until)?;
        let stayed = match nights {
            0 => "same day".to_owned(),
            1 => "1 night".to_owned(),
            n => format!("{n} nights"),
        };
        let heading = if is_true(&org) {
            format!("Hospital stay \u{b7} {}", py_str(&org))
        } else {
            "Hospital stay".to_owned()
        };
        let sub = joined(&[&there, &text(&stayed)])?;
        let detail = object([
            ("type", text("stay")),
            ("admit", text(&t)),
            ("discharge", text(end.as_deref().unwrap_or_default())),
            ("where", there),
            ("how", text("FHIR encounter")),
        ]);
        let key = p.key(hit, b)?;
        p.add(
            Event {
                t: &t,
                kind: "stay",
                title: &Value::Str(heading),
                sub,
                detail,
                end: Some(&until),
                extra: Vec::new(),
                key,
            },
            b,
        )?;
        working.done(b);
        return Ok(());
    }
    let (procedures, note) = narrative(o, &mut working, b)?;
    let sub = joined(&[&who, &place, &org])?;
    let source = if is_true(&org) {
        org.clone()
    } else {
        text("FHIR")
    };
    let detail = object([
        ("type", text("visit")),
        ("who", who),
        ("where", there),
        ("dx", Value::Str(dx)),
        ("procs", procedures),
        ("src", source),
        ("note", Value::Str(note)),
    ]);
    let key = p.key(hit, b)?;
    if let Some(t) = &t {
        p.add(
            Event {
                t,
                kind: "visit",
                title: &title,
                sub,
                detail,
                end: end.as_deref().filter(|end| *end > t.as_str()),
                extra: Vec::new(),
                key,
            },
            b,
        )?;
    }
    working.done(b);
    Ok(())
}
