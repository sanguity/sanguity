//! Visits

use indexmap::IndexSet;
use pycompat::json::Value;
use pycompat::text::first as start;

use super::doc::{first, hash_key, id_key, kids, known_system, named, person_name, said, words};
use super::out::{new_to, object, text};
use super::{Out, Page, Record, Section};
use crate::import::clinical::{self, folded};
use crate::import::{Budget, Stop};
use crate::keys::source::{Field, ccda_stay_id};
use crate::labs::row::block;
use crate::read::xml::Element;

/// Encounter types: HL7's ActCode codes and the names portals use, each with the title it is listed under
const TITLES: &[(&str, &str)] = &[
    ("AMB", "Outpatient visit"),
    ("IMP", "Hospital admission"),
    ("ACUTE", "Hospital admission"),
    ("NONAC", "Hospital admission"),
    ("EMER", "Emergency visit"),
    ("Ambulatory", "Outpatient visit"),
    ("Inpatient Encounter", "Hospital admission"),
    ("Inpatient", "Hospital admission"),
    ("Emergency", "Emergency visit"),
];

fn title(said: &str) -> Option<&'static str> {
    TITLES
        .iter()
        .find(|(known, _)| *known == said)
        .map(|(_, title)| *title)
}

/// Whether what stands where the clinician's name does is no person's
fn not_a_person(who: &str) -> bool {
    let who: String = who.chars().map(folded).collect();
    ["not in system", "lab rm", "unknown"]
        .iter()
        .any(|words| who.contains(words))
        || who.starts_with("him provider")
        || who.starts_with("ach ")
}

/// Where the visit was: the facility's name, else that of the participant at the location
fn place(encounter: Element, b: &mut Budget) -> Result<String, Stop> {
    let mut found = None;
    let facilities = encounter.iter().skip(1);
    for facility in facilities.filter(|el| named(*el, "healthCareFacility")) {
        // one inside another is gone over again
        b.cells(facility.size())?;
        found = facility.iter().skip(1).find(|el| named(*el, "name"));
        if found.is_some() {
            break;
        }
    }
    let found = found.or_else(|| {
        kids(encounter, "participant")
            .filter(|p| p.attr("typeCode") == Some("LOC"))
            .find_map(|p| first(p, &["participantRole", "playingEntity", "name"]))
    });
    found.map_or_else(|| Ok(String::new()), |name| words(name, b))
}

/// The diagnoses coded anywhere inside the visit, each once, and what they are counted as while the event is made
fn diagnoses<'a>(
    page: &Page<'a>,
    encounter: Element<'a>,
    b: &mut Budget,
) -> Result<(String, usize), Stop> {
    let (mut found, mut held) = (IndexSet::new(), 0);
    for observation in encounter.iter().filter(|el| named(*el, "observation")) {
        let value = first(observation, &["value"]);
        let coded = value.and_then(|v| v.attr("codeSystem"));
        if !coded.is_some_and(known_system) {
            continue;
        }
        let name = page.name(value, b)?;
        if !name.is_empty() && !found.contains(&name) {
            let bytes = block(name.len()) + 2 * size_of::<String>();
            b.hold(bytes)?;
            held += bytes;
            found.insert(name);
        }
    }
    let found: Vec<String> = found.into_iter().collect();
    Ok((found.join("; "), held))
}

/// One visit, and a hospital stay for an admission, from an encompassingEncounter or an encounter entry
pub fn visit<'a>(
    page: &Page<'a>,
    encounter: Element<'a>,
    out: &mut Out,
    b: &mut Budget,
) -> Result<(), Stop> {
    b.cells(encounter.size())?;
    let (t, end) = (
        out.when(encounter, "low", b)?,
        out.when(encounter, "high", b)?,
    );
    let Some(t) = t else {
        return Ok(());
    };
    let coded = first(encounter, &["code"]);
    let raw_type = page.name(coded, b)?;
    let code = said(coded, "code");
    let mut kind = code
        .and_then(title)
        .or_else(|| title(&raw_type))
        .map_or_else(|| raw_type.clone(), str::to_owned);
    if kind.is_empty() {
        "Visit".clone_into(&mut kind);
    }
    let at = place(encounter, b)?;
    let provider = encounter
        .iter()
        .skip(1)
        .find(|el| named(*el, "encounterParticipant"))
        .or_else(|| first(encounter, &["performer"]));
    let mut who = match provider {
        Some(provider) => person_name(provider, b)?,
        None => String::new(),
    };
    if not_a_person(&who) {
        who.clear();
    }
    let (dx, held) = diagnoses(page, encounter, b)?;
    let minute = start(&t, 16).to_owned();
    let bytes = block(minute.len()) + block(kind.len());
    if !new_to(&mut out.seen_visits, (minute, kind.clone()), bytes, b)? {
        b.release(held);
        return Ok(());
    }
    let end = end.filter(|end| *end > t);
    let key = id_key(encounter)
        .unwrap_or_else(|| hash_key(&[&t, "visit", code.unwrap_or(&kind), &at].map(Field::Text)));
    // what the record, its line and a stay's each copy
    page.src(b)?;
    let org = page.doc.org.as_str();
    if kind == "Hospital admission" {
        let until = match &end {
            Some(end) => end.clone(),
            None => format!("{}T23:59:00", start(&t, 10)),
        };
        let discharge = end.as_deref().unwrap_or(&t);
        // the times are on the calendar, so the nights can be counted
        if let Ok(stay) = clinical::stay(
            &t,
            discharge,
            &at,
            org,
            "C-CDA encounter",
            Some((&t, &until)),
        ) {
            out.add(
                Record {
                    t: &stay.t,
                    kind: "stay",
                    title: &stay.title,
                    sub: &stay.sub,
                    detail: Some(stay.detail),
                    end: Some(&stay.end),
                    // the stay comes from the same encounter
                    key: Some(ccda_stay_id(&key)),
                    extra: Vec::new(),
                },
                b,
            )?;
        }
    }
    let mut detail = object(vec![
        ("type", text("visit")),
        ("who", text(&who)),
        ("where", text(&at)),
        ("dx", Value::Str(dx)),
        ("src", text(page.src(b)?)),
        ("procs", Value::Array(Vec::new())),
    ]);
    if !raw_type.is_empty() && raw_type != kind && title(&raw_type).is_none() {
        detail.insert("note", Value::Str(format!("Recorded as: {raw_type}")));
    }
    let sub: Vec<&str> = [who.as_str(), &at, org]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect();
    out.add(
        Record {
            t: &t,
            kind: "visit",
            title: &kind,
            sub: &sub.join(" \u{b7} "),
            detail: Some(detail),
            end: end.as_deref(),
            key: Some(key),
            extra: Vec::new(),
        },
        b,
    )?;
    b.release(held);
    Ok(())
}

/// The document's visits into `out`: the one it is of, then those its sections list
pub fn visits(page: &Page, out: &mut Out, b: &mut Budget) -> Result<(), Stop> {
    if let Some(of) = first(page.root, &["componentOf", "encompassingEncounter"]) {
        visit(page, of, out, b)?;
    }
    for section in page.sections(Section::Encounters) {
        for encounter in kids(section, "entry").flat_map(|entry| kids(entry, "encounter")) {
            visit(page, encounter, out, b)?;
        }
    }
    Ok(())
}
