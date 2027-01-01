//! Vaccines

use pycompat::text::{first as start, lower};

use super::doc::{
    capitalize, first, hash_key, id_key, kids, named, nullified, person_name, said, system_name,
    words,
};
use super::medicines::med_name;
use super::out::new_to;
use super::{Out, Page, Record, Section};
use crate::import::clinical::{Immunization, immunization};
use crate::import::{Budget, Stop};
use crate::keys::source::Field;
use crate::labs::row::block;
use crate::read::xml::Element;

const CVX: &str = "2.16.840.1.113883.12.292";

/// Whether the entry is of a vaccine not given: refused, only planned, or taken back
fn not_given(sa: Element) -> bool {
    let status = first(sa, &["statusCode"]).and_then(|s| s.attr("code"));
    sa.attr("negationInd") == Some("true")
        || sa.attr("moodCode").unwrap_or("EVN") != "EVN"
        || matches!(status, Some("nullified" | "cancelled" | "aborted"))
}

/// The words of an element there may not be
fn words_of(el: Option<Element>, b: &mut Budget) -> Result<String, Stop> {
    el.map_or_else(|| Ok(String::new()), |el| words(el, b))
}

/// The names of the reasons given, and what they are counted as while the event is made
fn reasons<'a>(page: &Page<'a>, sa: Element<'a>, b: &mut Budget) -> Result<(String, usize), Stop> {
    let (mut out, mut held) = (Vec::new(), 0);
    let given = kids(sa, "entryRelationship").filter(|r| r.attr("typeCode") == Some("RSON"));
    for observation in given.flat_map(|r| kids(r, "observation")) {
        let name = page.name(first(observation, &["value"]), b)?;
        if !name.is_empty() {
            let bytes = block(name.len()) + size_of::<String>();
            b.hold(bytes)?;
            held += bytes;
            out.push(name);
        }
    }
    Ok((out.join("; "), held))
}

/// One substanceAdministration of an immunizations section
fn vaccine<'a>(
    page: &Page<'a>,
    sa: Element<'a>,
    out: &mut Out,
    b: &mut Budget,
) -> Result<(), Stop> {
    b.cells(sa.size())?;
    if not_given(sa) {
        if nullified(sa) || sa.attr("negationInd") == Some("true") {
            let key = id_key(sa);
            let name = med_name(page, sa, b)?;
            let day = out.when(sa, "low", b)?.unwrap_or_default();
            out.withdraw("immunization", key.as_deref(), &name, Some(&day), b)?;
        }
        return Ok(());
    }
    let t = out.when(sa, "low", b)?;
    let product = first(sa, &["consumable", "manufacturedProduct"]);
    let material = product.and_then(|p| first(p, &["manufacturedMaterial"]));
    let coded = material.and_then(|m| first(m, &["code"]));
    let mut name = page.name(coded, b)?;
    if name.is_empty() {
        name = words_of(material.and_then(|m| first(m, &["name"])), b)?;
    }
    let (Some(t), false) = (t, name.is_empty()) else {
        return Ok(());
    };
    let codes = || {
        let translations = coded.into_iter().flat_map(|c| kids(c, "translation"));
        coded
            .into_iter()
            .chain(translations)
            .filter(|c| said(Some(*c), "code").is_some())
    };
    let cvx = codes()
        .find(|c| c.attr("codeSystem") == Some(CVX))
        .or_else(|| codes().next());
    let (day, lowered) = (start(&t, 10), lower(&name));
    let bytes = block(day.len()) + block(lowered.len());
    // the same history in two documents
    if !new_to(
        &mut out.seen_immunizations,
        (day.to_owned(), lowered),
        bytes,
        b,
    )? {
        return Ok(());
    }
    let performer = first(sa, &["performer"]);
    let dose = first(sa, &["doseQuantity"]);
    let (reason, held) = reasons(page, sa, b)?;
    let repeat = first(sa, &["repeatNumber"]).and_then(|r| r.attr("value"));
    let amount: Vec<&str> = [
        said(dose, "value"),
        said(dose, "unit").filter(|&unit| unit != "1"),
    ]
    .into_iter()
    .flatten()
    .collect();
    let route = page.name(first(sa, &["routeCode"]), b)?;
    let site = page.name(first(sa, &["approachSiteCode"]), b)?;
    let lot = words_of(material.and_then(|m| first(m, &["lotNumberText"])), b)?;
    let maker = product.and_then(|p| first(p, &["manufacturerOrganization", "name"]));
    let manufacturer = words_of(maker, b)?;
    let who = match performer {
        Some(performer) => {
            b.cells(performer.size())?;
            let mut inside = performer.iter().skip(1);
            if inside.any(|el| named(el, "assignedPerson")) {
                person_name(performer, b)?
            } else {
                String::new()
            }
        }
        None => String::new(),
    };
    let organization = ["assignedEntity", "representedOrganization", "name"];
    let place = words_of(performer.and_then(|p| first(p, &organization)), b)?;
    let status = first(sa, &["statusCode"]).and_then(|s| s.attr("code"));
    let system = cvx.and_then(|c| c.attr("codeSystem")).map(system_name);
    let code = cvx.and_then(|c| c.attr("code"));
    let (title, sub, detail) = immunization(&Immunization {
        vaccine: &name,
        src: page.src(b)?,
        code: code.unwrap_or_default(),
        system: system.unwrap_or_default(),
        dose: repeat.unwrap_or_default(),
        amount: &amount.join(" "),
        route: &route,
        site: &site,
        lot: &lot,
        manufacturer: &manufacturer,
        performer: &who,
        place: &place,
        status: &capitalize(status.unwrap_or_default()),
        reason: &reason,
        note: "",
    });
    let key = id_key(sa).unwrap_or_else(|| {
        hash_key(&[start(&t, 10), "immunization", code.unwrap_or(&name)].map(Field::Text))
    });
    out.add(
        Record {
            t: &t,
            kind: "immunization",
            title: &title,
            sub: &sub,
            detail: Some(detail),
            key: Some(key),
            ..Record::default()
        },
        b,
    )?;
    b.release(held);
    Ok(())
}

/// The document's immunizations into `out`: those given, not the refused or the planned
pub fn immunizations(page: &Page, out: &mut Out, b: &mut Budget) -> Result<(), Stop> {
    for section in page.sections(Section::Immunizations) {
        for sa in kids(section, "entry").flat_map(|e| kids(e, "substanceAdministration")) {
            vaccine(page, sa, out, b)?;
        }
    }
    Ok(())
}
