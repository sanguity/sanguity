//! FamilyMemberHistory: each an entry of `familyHistory`

use pycompat::json::{Object, Value};

use super::conditions::{day, source};
use super::load::Hit;
use super::parse::{
    Parse, Working, code_of, field, keep, looped, objects, str_or_empty, text, words,
};
use super::ranges::{age, age_range};
use super::value::{at, codes, is_true, notes};
use crate::import::clinical::{Condition, ROLE_CODE, Relative, family_member, line, relation_word};
use crate::import::{Budget, Stop};

/// What a relative is recorded to have had
#[derive(Default)]
struct Had {
    name: String,
    code: String,
    system: String,
    onset: String,
    note: String,
    death: bool,
}

/// A record's notes
fn noted(o: &Object) -> Result<String, Stop> {
    Ok(notes(looped(o, "note")?.0))
}

/// An age given as a Quantity, else as a Range
fn aged(o: &Object, quantity: &str, range: &str) -> String {
    let said = age(field(o, quantity));
    if said.is_empty() {
        age_range(field(o, range))
    } else {
        said
    }
}

fn had(o: &Object) -> Result<Had, Stop> {
    let coded = field(o, "code");
    let (code, system) = match code_of(coded, Some("http://snomed.info/sct"))? {
        Some((code, system)) => (line(code), system.to_owned()),
        None => (String::new(), String::new()),
    };
    let mut onset = aged(o, "onsetAge", "onsetRange");
    if onset.is_empty() {
        onset = at(o, "onsetString").map_or_else(String::new, line);
    }
    Ok(Had {
        name: line(words(coded)?),
        code,
        system,
        onset,
        note: noted(o)?,
        death: matches!(field(o, "contributedToDeath"), Value::Bool(true)),
    })
}

/// A relative and what the records say they had
pub(super) fn member<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    if *field(o, "status") == text("entered-in-error") {
        return Ok(());
    }
    let mut working = Working::of(o, b)?;
    let relationship = field(o, "relationship");
    let shape = |_| super::parse::shape();
    let mut found = codes(relationship, Some(ROLE_CODE)).map_err(shape)?;
    if found.is_empty() {
        found = codes(relationship, None).map_err(shape)?;
    }
    let code = found.first().map_or_else(String::new, |code| line(code));
    let mut all = Vec::new();
    for condition in objects(o, "condition")? {
        working.more(2 * size_of::<Had>(), b)?;
        all.push(had(condition)?);
    }
    let mut dead = o.get("deceasedBoolean").filter(|v| **v != Value::Null);
    let yes = Value::Bool(true);
    let at_all = [
        "deceasedAge",
        "deceasedRange",
        "deceasedDate",
        "deceasedString",
    ];
    if dead.is_none() && at_all.iter().any(|key| o.contains_key(key)) {
        dead = Some(&yes);
    }
    let relation = relation_word(&code, &line(words(relationship)?));
    let conditions: Vec<Condition> = all
        .iter()
        .map(|had| Condition {
            name: &had.name,
            code: &had.code,
            system: &had.system,
            onset: &had.onset,
            note: &had.note,
            death: had.death,
        })
        .collect();
    let name = at(o, "name").map_or_else(String::new, line);
    let deceased = match dead {
        Some(Value::Bool(dead)) => Some(*dead),
        _ => None,
    };
    let death_age = aged(o, "deceasedAge", "deceasedRange");
    let note = noted(o)?;
    let date = day(p, field(o, "date"), b)?;
    let source = line(&source(p, hit, &mut working, b)?);
    let mut entry = family_member(&Relative {
        relation: &relation,
        conditions: &conditions,
        name: &name,
        deceased,
        death_age: &death_age,
        note: &note,
        date: match &date {
            Value::Str(day) => Some(day),
            _ => None,
        },
        src: &source,
        code: &code,
    });
    let said = entry.get("conditions").is_some_and(is_true)
        || entry.contains_key("deceased")
        || !str_or_empty(field(&entry, "note")).is_empty();
    if said {
        entry.insert("key", Value::Str(p.key(hit, b)?));
        keep(&mut p.clinical.family, entry, b)?;
    }
    working.done(b);
    Ok(())
}
