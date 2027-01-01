//! Medicines and allergies

use std::collections::HashMap;
use std::rc::Rc;

use indexmap::IndexSet;
use pycompat::json::{Object, Value};
use pycompat::text::{first as start, join_words, lower};

use super::doc::{
    first, has_template, hash_key, id_key, kids, named, nullified, said, system_name, words,
    written,
};
use super::out::{keep, new_to, object, some, text};
use super::problems::{Concern, concerns, status_said};
use super::{Out, Page, Record, Section};
use crate::import::clinical::{
    Allergy, allergy, says_more, says_none_known, second_code, with_note,
};
use crate::import::{Ask, Budget, Stop};
use crate::keys::source::Field;
use crate::labs::row::block;
use crate::read::xml::Element;

const RXNORM: &str = "2.16.840.1.113883.6.88";
/// A medicine's instructions, as an act of its own
const INSTRUCTIONS: &str = "2.16.840.1.113883.10.20.22.4.20";
/// A comment on an entry
const COMMENT: &str = "2.16.840.1.113883.10.20.22.4.64";
const REACTION: &str = "2.16.840.1.113883.10.20.22.4.9";
const SEVERITY: &str = "2.16.840.1.113883.10.20.22.4.8";
const CRITICALITY: &str = "2.16.840.1.113883.10.20.22.4.145";
const ALLERGY_STATUS: &str = "2.16.840.1.113883.10.20.22.4.28";

/// A "no known allergies" statement as its kind of allergy says it, by SNOMED CT's codes
const NO_KNOWN: &[(&str, &str)] = &[
    ("416098002", "No known drug allergies"),
    ("59037007", "No known drug allergies"),
    ("414285001", "No known food allergies"),
    ("235719002", "No known food allergies"),
];

/// How much of the narrative a note takes of one element: its first characters, of at most this many elements, and of
/// so many children of each
const WORDS: usize = 600;
const ELEMENTS: usize = 200;
const CHILDREN: usize = 50;

/// A medicine's name: its code's, else its material's
pub fn med_name<'a>(page: &Page<'a>, sa: Element<'a>, b: &mut Budget) -> Result<String, Stop> {
    let material = first(
        sa,
        &["consumable", "manufacturedProduct", "manufacturedMaterial"],
    );
    let Some(material) = material else {
        return Ok(String::new());
    };
    let name = page.name(first(material, &["code"]), b)?;
    match first(material, &["name"]) {
        Some(named) if name.is_empty() => words(named, b),
        _ => Ok(name),
    }
}

/// What a medicine's status code says, "" for none that is known
pub fn med_status(sa: Element) -> &'static str {
    match first(sa, &["statusCode"]).and_then(|s| s.attr("code")) {
        Some("active") => "Active",
        Some("completed") => "Completed",
        Some("aborted") => "Discontinued",
        Some("suspended") => "On hold",
        _ => "",
    }
}

/// A medicine's instructions: its text, else that of the first act that gives them
fn instructions<'a>(page: &Page<'a>, sa: Element<'a>, b: &mut Budget) -> Result<String, Stop> {
    let own = page.text(first(sa, &["text"]), b)?;
    if !own.is_empty() {
        return Ok(own);
    }
    let act = kids(sa, "entryRelationship")
        .flat_map(|r| kids(r, "act"))
        .find(|act| act.attr("moodCode") == Some("INT") || has_template(*act, INSTRUCTIONS));
    page.text(act.and_then(|act| first(act, &["text"])), b)
}

/// Instructions without the medicine's name that some portals start them with
fn unnamed(said: String, name: &str) -> String {
    if !lower(&said).starts_with(&lower(name)) {
        return said;
    }
    let after = said
        .char_indices()
        .nth(name.chars().count())
        .and_then(|(at, _)| said.get(at..))
        .unwrap_or_default()
        .trim_start_matches([' ', ',', ';', ':', '-']);
    if after.is_empty() {
        said
    } else {
        after.to_owned()
    }
}

/// One substanceAdministration of a medicines section
fn medicine<'a>(
    page: &Page<'a>,
    sa: Element<'a>,
    out: &mut Out,
    undated: &mut IndexSet<String>,
    b: &mut Budget,
) -> Result<(), Stop> {
    if sa.attr("negationInd") == Some("true") || nullified(sa) {
        let key = id_key(sa);
        let name = med_name(page, sa, b)?;
        let day = out.when(sa, "low", b)?.unwrap_or_default();
        return out.withdraw("med", key.as_deref(), &name, Some(&day), b);
    }
    let name = med_name(page, sa, b)?;
    if name.is_empty() {
        return Ok(());
    }
    let (t, end) = (out.when(sa, "low", b)?, out.when(sa, "high", b)?);
    let Some(t) = t else {
        if !undated.contains(&name) {
            b.hold(block(name.len()) + 2 * size_of::<String>())?;
            undated.insert(name);
        }
        return Ok(());
    };
    let said_how = unnamed(instructions(page, sa, b)?, &name);
    b.cells((said_how.len() + name.len()) / 64)?;
    let status = med_status(sa);
    // with its instructions: a morning dose and a bedtime one are two schedules
    let (day, lowered, how) = (start(&t, 10), lower(&name), lower(&said_how));
    let bytes = block(day.len()) + block(lowered.len());
    let whole = (day.to_owned(), lowered.clone(), Some(how.clone()));
    let bare = (day.to_owned(), lowered, None);
    if out.seen_meds.contains(&whole) || said_how.is_empty() && out.seen_meds.contains(&bare) {
        return Ok(());
    }
    new_to(&mut out.seen_meds, bare, bytes, b)?;
    new_to(&mut out.seen_meds, whole, bytes + block(how.len()), b)?;
    let mut detail = object(vec![
        ("type", text("med")),
        ("instructions", some(&said_how)),
        ("status", some(status)),
        ("src", text(page.src(b)?)),
    ]);
    if let Some(end) = end.filter(|end| *end > t) {
        detail.insert("end", Value::Str(end));
    }
    // the code of the first material alone, as its name is
    let material = first(
        sa,
        &["consumable", "manufacturedProduct", "manufacturedMaterial"],
    );
    let rxnorm = material
        .and_then(|material| first(material, &["code"]))
        .filter(|code| code.attr("codeSystem") == Some(RXNORM))
        .and_then(|code| said(Some(code), "code"));
    if let Some(rxnorm) = rxnorm {
        detail.insert("rxnorm", text(rxnorm));
    }
    let key = id_key(sa).unwrap_or_else(|| {
        hash_key(&[&t, "med", rxnorm.unwrap_or(&name), &said_how].map(Field::Text))
    });
    let sub: Vec<&str> = [said_how.as_str(), status]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect();
    out.add(
        Record {
            t: &t,
            kind: "med",
            title: &name,
            sub: &sub.join(" \u{b7} "),
            detail: Some(detail),
            key: Some(key),
            ..Record::default()
        },
        b,
    )?;
    Ok(())
}

/// The document's medicines into `out`. Gives the names of those left out for having no start date, each once; what
/// they take stays held in `b`.
pub fn meds(page: &Page, out: &mut Out, b: &mut Budget) -> Result<Vec<String>, Stop> {
    let mut undated = IndexSet::new();
    for section in page.sections(Section::Meds) {
        // a section or an entry inside another is gone over again
        b.cells(section.size())?;
        for sa in section.iter() {
            if named(sa, "substanceAdministration") {
                b.cells(sa.size())?;
                medicine(page, sa, out, &mut undated, b)?;
            }
        }
    }
    Ok(undated.into_iter().collect())
}

/// The note on the medicines left out for having no start date, `unread` where there is one that can't be read
pub fn undated_said(from: &str, names: &[String], unread: bool) -> String {
    let names: IndexSet<&str> = names.iter().map(String::as_str).collect();
    let listed: Vec<String> = names
        .iter()
        .take(20)
        .map(|name| {
            if name.chars().nth(150).is_none() {
                (*name).to_owned()
            } else {
                format!("{}\u{2026}", start(name, 149))
            }
        })
        .collect();
    let mut all = listed.join(", ");
    if names.len() > 20 {
        all.push_str(&format!(" and {} more", names.len() - 20));
    }
    let one = names.len() == 1;
    let (has, it, date) = if one {
        ("it has", "it", "it was")
    } else {
        ("they have", "them", "each was")
    };
    let readable = if unread { " Sanguity can read" } else { "" };
    format!(
        "{from}: left out {all}: {has} no start date{readable}. Add {it} under Medications, with the date {date} \
         started, to keep {it}."
    )
}

/// The first characters of an element's words, reading only so many elements: a row of the narrative may be any size
fn opening(el: Option<Element>, b: &mut Budget) -> Result<String, Stop> {
    let mut out: Vec<&str> = Vec::new();
    let (mut size, mut left) = (0, ELEMENTS);
    // each element still to read, its text or what follows it
    let mut todo: Vec<(Element, bool)> = el.map(|el| (el, false)).into_iter().collect();
    while left > 0 && size <= WORDS {
        let Some((x, after)) = todo.pop() else { break };
        let piece = if after { x.tail() } else { x.text() };
        b.cells(1 + piece.len() / 64)?;
        out.push(start(piece, WORDS));
        size += piece.chars().count();
        if !after {
            left -= 1;
            let children: Vec<Element> = x.children().take(CHILDREN).collect();
            for child in children.into_iter().rev() {
                todo.push((child, true));
                todo.push((child, false));
            }
        }
    }
    Ok(start(&join_words(&out.join(" ")), WORDS).to_owned())
}

/// The words a note takes from the narrative, each element referred to read once
struct Narrative<'p, 'a> {
    page: &'p Page<'a>,
    read: HashMap<&'a str, Rc<str>>,
    held: usize,
}

impl<'a> Narrative<'_, 'a> {
    /// The words of a text or originalText element: of the element it refers to, else its own. Not of a whole table
    /// row, whose other cells aren't what the entry says.
    fn words_at(&mut self, el: Option<Element<'a>>, b: &mut Budget) -> Result<Rc<str>, Stop> {
        let target = el
            .and_then(|el| first(el, &["reference"]))
            .and_then(|r| r.attr("value"))
            .and_then(|value| value.strip_prefix('#'))
            .and_then(|id| self.page.ids.get_key_value(id))
            .filter(|(_, target)| !named(**target, "tr"));
        let Some((id, target)) = target else {
            return Ok(opening(el, b)?.into());
        };
        if let Some(words) = self.read.get(id) {
            return Ok(Rc::clone(words));
        }
        let words: Rc<str> = opening(Some(*target), b)?.into();
        let bytes = block(words.len()) + 2 * size_of::<(&str, Rc<str>)>();
        b.hold(bytes)?;
        self.held += bytes;
        self.read.insert(id, Rc::clone(&words));
        Ok(words)
    }
}

fn is_comment(act: Element) -> bool {
    has_template(act, COMMENT) || kids(act, "code").any(|c| c.attr("code") == Some("48767-8"))
}

/// A place an allergy entry holds words beside its own
enum Beside<'a> {
    /// The words of a text or originalText element
    At(Option<Element<'a>>),
    /// A name as given
    Said(&'a str),
    /// The first words inside an element
    Opening(Option<Element<'a>>),
    /// A coding of the substance, by its words or its code
    Coding(Element<'a>),
}

/// Where a portal puts such words: comments, the reactions' names and text, a further participant's name, and the
/// substance's translations
fn places<'a>(obs: Element<'a>) -> Vec<Beside<'a>> {
    let mut out = Vec::new();
    for act in obs.iter().filter(|el| named(*el, "act")) {
        if is_comment(act) {
            out.push(Beside::At(first(act, &["text"])));
        }
    }
    for relation in obs.iter().filter(|el| named(*el, "entryRelationship")) {
        let of_reaction = relation.attr("typeCode") == Some("MFST");
        for r in kids(relation, "observation") {
            if !of_reaction && !has_template(r, REACTION) {
                continue;
            }
            if let Some(v) = first(r, &["value"]) {
                out.extend(v.attr("displayName").map(Beside::Said));
                out.push(Beside::At(first(v, &["originalText"])));
            }
            out.push(Beside::At(first(r, &["text"])));
        }
    }
    let mut agent = None;
    for (n, participant) in kids(obs, "participant").enumerate() {
        let entity = first(participant, &["participantRole", "playingEntity"]);
        let code = entity.and_then(|entity| first(entity, &["code"]));
        if n == 0 {
            agent = code;
            continue;
        }
        out.push(Beside::Opening(
            entity.and_then(|entity| first(entity, &["name"])),
        ));
        if let Some(code) = code {
            out.extend(code.attr("displayName").map(Beside::Said));
            out.push(Beside::At(first(code, &["originalText"])));
        }
    }
    // its translations, and its own code where that has no name
    if let Some(agent) = agent {
        if said(Some(agent), "displayName").is_none() {
            out.push(Beside::Coding(agent));
        }
        let translations = agent.iter().filter(|el| named(*el, "translation"));
        out.extend(translations.take(50).map(Beside::Coding));
    }
    out
}

impl<'a> Narrative<'_, 'a> {
    /// The words at one place
    fn at(&mut self, place: Beside<'a>, b: &mut Budget) -> Result<Rc<str>, Stop> {
        Ok(match place {
            Beside::At(el) => self.words_at(el, b)?,
            Beside::Said(words) => words.into(),
            Beside::Opening(el) => opening(el, b)?.into(),
            Beside::Coding(coding) => {
                let shown = coding.attr("displayName").unwrap_or_default();
                let code = coding.attr("code").unwrap_or_default();
                let system = coding.attr("codeSystem").map(system_name);
                b.cells(1 + (shown.len() + code.len()) / 64)?;
                second_code(shown, code, system.unwrap_or_default()).into()
            }
        })
    }

    /// The comments on a concern that say more than that none is known: the first of them
    fn comments(&mut self, act: Element<'a>, b: &mut Budget) -> Result<Vec<Rc<str>>, Stop> {
        let mut out = Vec::new();
        let acts = kids(act, "entryRelationship").flat_map(|r| kids(r, "act"));
        for comment in acts.take(ELEMENTS).filter(|act| is_comment(*act)) {
            let words = self.words_at(first(comment, &["text"]), b)?;
            if says_more(&words) {
                out.push(words);
                if out.len() == 20 {
                    break;
                }
            }
        }
        Ok(out)
    }

    /// A record of none known with the words beside it that say more as its note, read only as far as the note needs
    fn noted(
        &mut self,
        record: Object,
        obs: Element<'a>,
        concern: &mut Concern<'a>,
        b: &mut Budget,
    ) -> Result<Object, Stop> {
        if !says_none_known(&record) {
            return Ok(record);
        }
        let comments = match &concern.comments {
            Some(comments) => comments.clone(),
            None => concern
                .comments
                .insert(self.comments(concern.el, b)?)
                .clone(),
        };
        let places = places(obs);
        let bytes = places.len() * size_of::<Beside>();
        b.hold(bytes)?;
        let mut places = places.into_iter();
        let mut stopped = None;
        let mut comments = comments.into_iter();
        // what the note reads is read again for each record, and counted each time
        let beside = std::iter::from_fn(|| {
            let words = match comments.next() {
                Some(words) => Ok(words),
                None => self.at(places.next()?, b),
            };
            match words.and_then(|words| b.cells(1 + words.len() / 64).map(|()| words)) {
                Ok(words) => Some(words),
                Err(stop) => {
                    stopped = Some(stop);
                    None
                }
            }
        });
        let record = with_note(record, beside);
        b.release(bytes);
        stopped.map_or(Ok(record), Err)
    }
}

/// What an observation inside an allergy's says for that template: the first that names something
fn stated<'a>(
    page: &Page<'a>,
    obs: Element<'a>,
    root: &str,
    b: &mut Budget,
) -> Result<String, Stop> {
    let inner = obs
        .iter()
        .skip(1)
        .filter(|r| named(*r, "observation") && r.attr("classCode").unwrap_or("OBS") == "OBS");
    for r in inner {
        if has_template(r, root) {
            let name = page.name(first(r, &["value"]), b)?;
            if !name.is_empty() {
                return Ok(name);
            }
        }
    }
    Ok(String::new())
}

/// The names of the reactions, and what they are counted as while the record is made
fn reactions<'a>(
    page: &Page<'a>,
    obs: Element<'a>,
    b: &mut Budget,
) -> Result<(Vec<String>, usize), Stop> {
    let (mut out, mut held) = (Vec::new(), 0);
    for r in kids(obs, "entryRelationship").flat_map(|r| kids(r, "observation")) {
        let value = first(r, &["value"]);
        if r.attr("classCode") == Some("OBS") && value.is_some() && has_template(r, REACTION) {
            let name = page.name(value, b)?;
            let bytes = block(name.len()) + size_of::<String>();
            b.hold(bytes)?;
            held += bytes;
            out.push(name);
        }
    }
    Ok((out, held))
}

/// A record of none known, from a negated observation that names no substance
fn none_known<'a>(
    narrative: &mut Narrative<'_, 'a>,
    obs: Element<'a>,
    concern: &mut Concern<'a>,
    out: &mut Out,
    a: &Ask,
    b: &mut Budget,
) -> Result<(), Stop> {
    let page = narrative.page;
    let kind = first(obs, &["value"]).and_then(|v| v.attr("code"));
    let words = NO_KNOWN
        .iter()
        .find(|(code, _)| Some(*code) == kind)
        .map_or("No known allergies", |(_, words)| words);
    let time = concern.time_of(obs, out, b)?;
    let date = time.map(|t| start(&t, 10).to_owned());
    let record = allergy(
        &Allergy {
            substance: words,
            status: "Active",
            date: date.as_deref(),
            src: page.src(b)?,
            ..Allergy::default()
        },
        a.edition,
    );
    let record = narrative.noted(record, obs, concern, b)?;
    let told = Told {
        lowered: lower(words),
        date,
        code: words,
        name: words,
    };
    kept(record, told, concern, out, b)
}

/// What an allergy's record is told from others by
struct Told<'a> {
    lowered: String,
    date: Option<String>,
    /// With `name`, what its key is a hash of, where its concern has no id
    code: &'a str,
    name: &'a str,
}

/// An allergy's record into `out`, unless one of its words, date and note is there
fn kept(
    mut record: Object,
    told: Told,
    concern: &Concern,
    out: &mut Out,
    b: &mut Budget,
) -> Result<(), Stop> {
    let Told {
        lowered,
        date,
        code,
        name,
    } = told;
    let note = match record.get("note") {
        Some(Value::Str(note)) => Some(note.clone()),
        _ => None,
    };
    let bytes = block(lowered.len()) + block(note.as_ref().map_or(0, String::len)) + block(10);
    if !new_to(
        &mut out.seen_problems,
        (lowered, date.clone(), note),
        bytes,
        b,
    )? {
        return Ok(());
    }
    let date = date.unwrap_or_default();
    let fields = [&date, "allergy", code].map(Field::Text);
    let key = concern.key.clone().unwrap_or_else(|| hash_key(&fields));
    let key = out.unique(key, &[&date, "allergy", code, name].map(Field::Text));
    record.insert("key", Value::Str(key));
    keep(&mut out.problems, record, b)
}

/// One observation of an allergy concern into `out`
fn intolerance<'a>(
    narrative: &mut Narrative<'_, 'a>,
    obs: Element<'a>,
    concern: &mut Concern<'a>,
    out: &mut Out,
    a: &Ask,
    b: &mut Budget,
) -> Result<(), Stop> {
    let page = narrative.page;
    const AGENT: [&str; 3] = ["participant", "participantRole", "playingEntity"];
    let [participant, role, entity] = AGENT;
    let agent = first(obs, &[participant, role, entity, "code"]);
    let mut name = page.name(agent, b)?;
    if name.is_empty()
        && let Some(named) = first(obs, &[participant, role, entity, "name"])
    {
        name = words(named, b)?;
    }
    if nullified(obs) || concern.nullified {
        let day = concern.time_of(obs, out, b)?.unwrap_or_default();
        return out.withdraw("allergy", concern.key.as_deref(), &name, Some(&day), b);
    }
    let code = agent
        .filter(|agent| said(Some(*agent), "nullFlavor").is_none())
        .and_then(|agent| agent.attr("code"));
    if obs.attr("negationInd") == Some("true") {
        // one that names a substance says it isn't an allergy to that: neither an allergy nor none known
        if code.is_some_and(|code| !code.is_empty()) {
            return out.withdraw("allergy", concern.key.as_deref(), &name, None, b);
        }
        return none_known(narrative, obs, concern, out, a, b);
    }
    if name.is_empty() {
        return Ok(());
    }
    let (reactions, held) = reactions(page, obs, b)?;
    let mut status = stated(page, obs, ALLERGY_STATUS, b)?;
    if status.is_empty() {
        status_said(concern.status)
            .unwrap_or("Active")
            .clone_into(&mut status);
    }
    let own = out.when(obs, "low", b)?;
    let severity = stated(page, obs, SEVERITY, b)?;
    let criticality = stated(page, obs, CRITICALITY, b)?;
    let (time, as_written) = match own {
        Some(time) => (Some(time), written(obs, "low").unwrap_or_default()),
        None => (concern.time(out, b)?, concern.written),
    };
    let date = time.map(|t| start(&t, 10).to_owned());
    let system = code
        .filter(|code| !code.is_empty())
        .and_then(|_| agent.and_then(|agent| agent.attr("codeSystem")))
        .map(system_name);
    let record = allergy(
        &Allergy {
            substance: &name,
            reactions: &reactions,
            severity: &severity,
            criticality: &criticality,
            status: &status,
            date: date.as_deref(),
            src: page.src(b)?,
            code: code.unwrap_or_default(),
            system: system.unwrap_or_default(),
            written: as_written,
        },
        a.edition,
    );
    b.release(held);
    let record = narrative.noted(record, obs, concern, b)?;
    let whole = match record.get("name") {
        Some(Value::Str(whole)) => whole.clone(),
        _ => String::new(),
    };
    let what = code.filter(|code| !code.is_empty()).unwrap_or(&name);
    let told = Told {
        lowered: lower(&whole),
        date,
        code: what,
        name: &whole,
    };
    kept(record, told, concern, out, b)
}

/// The document's allergies into `out`
pub fn allergies(page: &Page, out: &mut Out, a: &Ask, b: &mut Budget) -> Result<(), Stop> {
    let mut narrative = Narrative {
        page,
        read: HashMap::new(),
        held: 0,
    };
    concerns(page, Section::Allergies, b, |obs, concern, b| {
        intolerance(&mut narrative, obs, concern, out, a, b)
    })?;
    b.release(narrative.held);
    Ok(())
}
