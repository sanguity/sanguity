//! Family history

use pycompat::json::Value;
use pycompat::text::join_words;

use super::doc::{
    first, has_template, hash_key, id_key, kids, nullified, person_name, said, system_name,
};
use super::out::{keep, new_to};
use super::{Out, Page, Section};
use crate::import::clinical::{
    Condition, ROLE_OID, Relative, age_text_of, family_member, relation_word,
};
use crate::import::{Budget, Stop};
use crate::keys::source::Field;
use crate::labs::row::block;
use crate::read::xml::Element;

const DEATH: &str = "2.16.840.1.113883.10.20.22.4.47";
const AGE: &str = "2.16.840.1.113883.10.20.22.4.31";
/// HL7's namespace for what it added to CDA
const SDTC: &str = "urn:hl7-org:sdtc";

/// One observation of a relative
struct Had<'a> {
    name: String,
    onset: String,
    death: bool,
    code: &'a str,
    system: &'a str,
}

/// What a relative's observation says, none for a negated one or one that names nothing
fn had<'a>(page: &Page<'a>, obs: Element<'a>, b: &mut Budget) -> Result<Option<Had<'a>>, Stop> {
    if obs.attr("negationInd") == Some("true") {
        return Ok(None);
    }
    let Some(v) = first(obs, &["value"]) else {
        return Ok(None);
    };
    let mut name = page.name(Some(v), b)?;
    if name.is_empty() {
        v.attr("code").unwrap_or_default().clone_into(&mut name);
    }
    if name.is_empty() {
        return Ok(None);
    }
    let inner = || kids(obs, "entryRelationship").flat_map(|r| kids(r, "observation"));
    let age = inner()
        .filter(|o| has_template(*o, AGE))
        .filter_map(|o| first(o, &["value"]))
        .find(|a| said(Some(*a), "value").is_some());
    let onset = age.map_or_else(String::new, |age| {
        let of = |name| age.attr(name).unwrap_or_default();
        age_text_of(of("value"), of("unit"))
    });
    Ok(Some(Had {
        name,
        onset,
        death: inner().any(|o| has_template(o, DEATH)),
        code: v.attr("code").unwrap_or_default(),
        system: v.attr("codeSystem").map_or("", system_name),
    }))
}

/// The codes and names of a relative's conditions, sorted: of those its record lists, each by its code, else its name,
/// both as the record writes them
fn told_by(conditions: &[Had]) -> Vec<String> {
    let mut out: Vec<String> = conditions
        .iter()
        .filter_map(|condition| {
            let name = join_words(&condition.name);
            let code = join_words(condition.code);
            let told = if code.is_empty() { &name } else { &code };
            (!name.is_empty()).then(|| told.clone())
        })
        .collect();
    out.sort_unstable();
    out
}

/// One Family History Organizer: one relative
fn relative<'a>(
    page: &Page<'a>,
    organizer: Element<'a>,
    out: &mut Out,
    b: &mut Budget,
) -> Result<(), Stop> {
    b.cells(organizer.size())?;
    if nullified(organizer) {
        let key = id_key(organizer);
        return out.withdraw("family", key.as_deref(), "", Some(""), b);
    }
    let subject = first(organizer, &["subject", "relatedSubject"]);
    let role = subject.and_then(|s| first(s, &["code"]));
    let code = role
        .filter(|role| role.attr("codeSystem").is_none_or(|s| s == ROLE_OID))
        .and_then(|role| role.attr("code"))
        .unwrap_or_default();
    let person = subject.and_then(|s| first(s, &["subject"]));
    let dead = person.and_then(|p| {
        p.children()
            .find(|el| el.name().ns() == Some(SDTC) && el.name().local() == "deceasedInd")
    });
    let mut deceased = match dead.and_then(|d| d.attr("value")) {
        Some("true") => Some(true),
        Some("false") => Some(false),
        _ => None,
    };
    let (mut conditions, mut held) = (Vec::new(), 0);
    for obs in kids(organizer, "component").flat_map(|c| kids(c, "observation")) {
        let Some(condition) = had(page, obs, b)? else {
            continue;
        };
        if condition.death {
            deceased = Some(true);
        }
        let texts = block(condition.name.len()) + block(condition.onset.len());
        let bytes = texts + size_of::<Had>() + size_of::<Condition>();
        b.hold(bytes)?;
        held += bytes;
        conditions.push(condition);
    }
    if conditions.is_empty() && deceased.is_none() {
        return Ok(());
    }
    let relation = relation_word(code, &page.name(role, b)?);
    let name = match person {
        Some(person) if first(person, &["name"]).is_some() => person_name(person, b)?,
        _ => String::new(),
    };
    let of = if code.is_empty() { &relation } else { code };
    let key = id_key(organizer).unwrap_or_else(|| {
        let mut fields = vec![Field::Text("family"), Field::Text(of)];
        let told = told_by(&conditions);
        fields.extend(told.iter().map(|told| Field::Text(told)));
        hash_key(&fields)
    });
    // the same relative's history in two documents
    let bytes = block(key.len());
    if new_to(&mut out.seen_family, key.clone(), bytes, b)? {
        let listed: Vec<Condition> = conditions
            .iter()
            .map(|c| Condition {
                name: &c.name,
                code: c.code,
                system: c.system,
                onset: &c.onset,
                note: "",
                death: c.death,
            })
            .collect();
        let mut record = family_member(&Relative {
            relation: &relation,
            conditions: &listed,
            name: &name,
            deceased,
            src: page.src(b)?,
            code,
            ..Relative::default()
        });
        let key = out.unique(key, &[Field::Text("family"), Field::Text(of)]);
        record.insert("key", Value::Str(key));
        keep(&mut out.family, record, b)?;
    }
    // the conditions are counted until the record that copies them is
    b.release(held);
    Ok(())
}

/// The document's family history into `out`: one entry for each relative
pub fn family(page: &Page, out: &mut Out, b: &mut Budget) -> Result<(), Stop> {
    for section in page.sections(Section::Family) {
        for organizer in kids(section, "entry").flat_map(|e| kids(e, "organizer")) {
            relative(page, organizer, out, b)?;
        }
    }
    Ok(())
}
