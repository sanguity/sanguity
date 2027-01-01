//! 0.4.2's `parse`: what each resource of a set gives, and the data put together of it. Every step takes the one
//! [`Parse`], in the server's order, which the events' ids follow.
//!
//! The records are the server's: what it fails on where a part isn't written as FHIR writes it is
//! [`FhirRefusal::Shape`] here. A record is walked again for each report that lists it and each component it has, so
//! each such walk is charged to the budget.

use std::collections::HashSet;

use indexmap::IndexMap;
use pycompat::json::{Int, Key, Object, Value, py_str};
use pycompat::text::{first, strip};

use super::documents::Documents;
use super::home::Home;
use super::load::{Hit, Set, load, weight};
use super::series::Labs;
use super::value::{at, is_true, iso, status_of, system_of, text_of};
use super::{
    FhirRefusal, claims, conditions, documents, family, labs, medicines, messages, reports,
    vaccines, visits,
};
use crate::import::ccda::{heap, hold_noted};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Ask, Budget, Files, Read, Refusal, Stop, Warning};
use crate::labs::row::block;

/// A result or a report its laboratory took back, or never made
const WITHDRAWN: [&str; 3] = ["entered-in-error", "cancelled", "withdrawn"];
/// Resources that are looked up through references and never imported on their own, and those that become records
const READ: [&str; 28] = [
    "Patient",
    "Practitioner",
    "PractitionerRole",
    "Organization",
    "Location",
    "Medication",
    "Specimen",
    "Provenance",
    "RelatedPerson",
    "Coverage",
    "Device",
    "Observation",
    "DiagnosticReport",
    "Condition",
    "MedicationRequest",
    "MedicationStatement",
    "MedicationOrder",
    "Encounter",
    "DocumentReference",
    "ExplanationOfBenefit",
    "AllergyIntolerance",
    "Immunization",
    "Procedure",
    "MedicationDispense",
    "Appointment",
    "ImagingStudy",
    "Communication",
    "FamilyMemberHistory",
];

pub(super) static NULL: Value = Value::Null;

pub(super) fn shape() -> Stop {
    Stop::Refused(Refusal::Fhir(FhirRefusal::Shape))
}

/// `o.get(key)`
pub(super) fn field<'a>(o: &'a Object, key: &str) -> &'a Value {
    o.get(key).unwrap_or(&NULL)
}

pub(super) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

pub(super) fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

/// A record of these fields, in this order
pub(super) fn object<const N: usize>(fields: [(&'static str, Value); N]) -> Object {
    fields.into_iter().map(|(k, v)| (Key::from(k), v)).collect()
}

/// `str(v or "")`
pub(super) fn str_or_empty(v: &Value) -> String {
    if is_true(v) { py_str(v) } else { String::new() }
}

/// What `(o.get(key) or {})` is looked into: none where that counts as false
pub(super) fn part<'a>(o: &'a Object, key: &str) -> Result<Option<&'a Object>, Stop> {
    match at(o, key) {
        Some(Value::Object(part)) => Ok(Some(part)),
        Some(_) => Err(shape()),
        None => Ok(None),
    }
}

/// What Python goes over in `o.get(key) or []`: a list's members, else how many letters of a text or keys of an
/// object there are, none of which is a record
pub(super) fn looped<'a>(o: &'a Object, key: &str) -> Result<(&'a [Value], usize), Stop> {
    Ok(match at(o, key) {
        Some(Value::Array(items)) => (items, 0),
        Some(Value::Str(s)) => (&[], s.chars().count()),
        Some(Value::Object(other)) => (&[], other.len()),
        Some(_) => return Err(shape()),
        None => (&[], 0),
    })
}

/// [`looped`] where each is looked into as a record, which only a list's members can be
pub(super) fn records<'a>(o: &'a Object, key: &str) -> Result<&'a [Value], Stop> {
    match looped(o, key)? {
        (items, 0) => Ok(items),
        _ => Err(shape()),
    }
}

/// [`looped`] where only those that are objects are looked at
pub(super) fn objects<'a>(
    o: &'a Object,
    key: &str,
) -> Result<impl Iterator<Item = &'a Object>, Stop> {
    let (items, _) = looped(o, key)?;
    Ok(items.iter().filter_map(|item| match item {
        Value::Object(item) => Some(item),
        _ => None,
    }))
}

/// `" · ".join(x for x in parts if x)`
pub(super) fn joined(parts: &[&Value]) -> Result<String, Stop> {
    let mut out = Vec::new();
    for part in parts {
        match part {
            Value::Str(s) if !s.is_empty() => out.push(s.as_str()),
            other if is_true(other) => return Err(shape()),
            _ => {}
        }
    }
    Ok(out.join(" \u{b7} "))
}

/// `for x in v or []`, as Python goes over it: a list's members, a text's characters or an object's keys, each
/// counted. `each` stops it by giving false.
pub(super) fn items(
    v: &Value,
    b: &mut Budget,
    mut each: impl FnMut(&Value, &mut Budget) -> Result<bool, Stop>,
) -> Result<(), Stop> {
    if !is_true(v) {
        return Ok(());
    }
    let mut one = |item: &Value, b: &mut Budget| -> Result<bool, Stop> {
        b.cells(1)?;
        each(item, b)
    };
    match v {
        Value::Array(given) => {
            for item in given {
                if !one(item, b)? {
                    break;
                }
            }
        }
        Value::Str(s) => {
            for c in s.chars() {
                if !one(&Value::Str(c.to_string()), b)? {
                    break;
                }
            }
        }
        Value::Object(o) => {
            for (key, _) in o.iter() {
                if !one(&text(key), b)? {
                    break;
                }
            }
        }
        _ => return Err(shape()),
    }
    Ok(())
}

/// [`text_of`], a refusal where it isn't shaped as FHIR's concepts are
pub(super) fn words(v: &Value) -> Result<&Value, Stop> {
    text_of(v).map_err(|_| shape())
}

/// [`status_of`] of a status
pub(super) fn status(v: &Value) -> Result<String, Stop> {
    status_of(v).map_err(|_| shape())
}

/// The texts put together so far, each once where `once`, with `between` them: `between.join(x for x in .. if x)`,
/// which fails on anything but a text. What it takes is held.
#[derive(Default)]
pub(super) struct Joined {
    said: Vec<String>,
    had: HashSet<String>,
    bytes: usize,
}

impl Joined {
    pub(super) fn push(&mut self, v: &Value, once: bool, b: &mut Budget) -> Result<(), Stop> {
        match v {
            Value::Str(s) if !s.is_empty() => {
                if once && self.had.contains(s) {
                    return Ok(());
                }
                // the text, where it is looked for, and where it is put together
                let bytes = 3 * (block(s.len()) + size_of::<String>());
                b.hold(bytes)?;
                self.bytes += bytes;
                if once {
                    self.had.insert(s.clone());
                }
                self.said.push(s.clone());
            }
            other if is_true(other) => return Err(shape()),
            _ => {}
        }
        Ok(())
    }

    /// The whole text, nothing held for it any more
    pub(super) fn join(self, between: &str, b: &mut Budget) -> String {
        b.release(self.bytes);
        self.said.join(between)
    }
}

/// The texts of `for c in v or []`, by `said`, joined
pub(super) fn listed(
    v: &Value,
    between: &str,
    once: bool,
    b: &mut Budget,
    said: impl Fn(&Value) -> Result<&Value, Stop>,
) -> Result<String, Stop> {
    let mut out = Joined::default();
    items(v, b, |item, b| {
        out.push(said(item)?, once, b)?;
        Ok(true)
    })?;
    Ok(out.join(between, b))
}

/// The copies made of a record's texts and names while it is read, held until it is done with
pub(super) struct Working(usize);

impl Working {
    /// More of them than the record's own size tells
    pub(super) fn more(&mut self, bytes: usize, b: &mut Budget) -> Result<(), Stop> {
        b.hold(bytes)?;
        self.0 = self.0.saturating_add(bytes);
        Ok(())
    }

    pub(super) fn of(o: &Object, b: &mut Budget) -> Result<Working, Stop> {
        let parts = size(o);
        b.cells(parts)?;
        let bytes = parts.saturating_mul(32);
        b.hold(bytes)?;
        Ok(Working(bytes))
    }

    /// A name from another record, which is copied into what is made of this one
    pub(super) fn name(&mut self, name: &Value, b: &mut Budget) -> Result<(), Stop> {
        self.more(heap(name).saturating_mul(3), b)
    }

    pub(super) fn done(self, b: &mut Budget) {
        b.release(self.0);
    }
}

/// An entry of one of the lists, held
pub(super) fn keep(list: &mut Vec<Object>, entry: Object, b: &mut Budget) -> Result<(), Stop> {
    let entry = Value::Object(entry);
    b.hold(heap(&entry) + RESULT_BYTES)?;
    if let Value::Object(entry) = entry {
        list.push(entry);
    }
    Ok(())
}

/// The system of a code, by the name it is said by
pub(super) fn system_name(system: &str) -> &str {
    match system {
        "http://hl7.org/fhir/sid/cvx" | "urn:oid:2.16.840.1.113883.12.292" => "CVX",
        "http://snomed.info/sct" => "SNOMED CT",
        "http://www.nlm.nih.gov/research/umls/rxnorm" => "RxNorm",
        "http://hl7.org/fhir/sid/ndc" => "NDC",
        "http://www.whocc.no/atc" => "ATC",
        "urn:oid:1.2.36.1.2001.1005.17" => "AIR",
        other => other,
    }
}

/// The code of a concept's coding in the preferred system, else of its first coding that gives one, and the name of
/// its system ("" for none)
pub(super) fn code_of<'a>(
    cc: &'a Value,
    prefer: Option<&str>,
) -> Result<Option<(&'a Value, &'a str)>, Stop> {
    let Value::Object(cc) = cc else {
        return Ok(None);
    };
    let coded: Vec<&Object> = objects(cc, "coding")?
        .filter(|c| at(c, "code").is_some())
        .collect();
    let mut found = None;
    if let Some(prefer) = prefer {
        for &coding in &coded {
            if system_of(coding).map_err(|_| shape())? == prefer {
                found = Some(coding);
                break;
            }
        }
    }
    let Some(coding) = found.or_else(|| coded.first().copied()) else {
        return Ok(None);
    };
    let system = system_of(coding).map_err(|_| shape())?;
    Ok(Some((field(coding, "code"), system_name(system))))
}

/// The first `n` characters
pub(super) fn start(s: &str, n: usize) -> &str {
    first(s, n)
}

pub(super) fn withdrawn(o: &Object) -> bool {
    let status = str_or_empty(field(o, "status"));
    let status = pycompat::text::lower(strip(&status));
    WITHDRAWN.contains(&status.as_str())
}

/// One event to add
pub(super) struct Event<'a> {
    pub t: &'a str,
    pub kind: &'a str,
    pub title: &'a Value,
    pub sub: String,
    pub detail: Object,
    pub end: Option<&'a str>,
    /// What else it says, before its key
    pub extra: Vec<(&'static str, Value)>,
    pub key: String,
}

/// What is gathered of the clinical records as they are read
#[derive(Default)]
pub(super) struct Clinical<'s> {
    pub problems: Vec<Object>,
    pub upcoming: Vec<Object>,
    pub family: Vec<Object>,
    /// The Costs rows of the insurance claims, and what is said of the claims
    pub costs: Vec<Object>,
    pub claim_warnings: Vec<Warning>,
    /// The Communications to put together into conversations
    pub messages: Vec<Hit<'s>>,
    /// Medicines whose dose isn't read, or not all of it
    pub unread_doses: usize,
    /// The names of medicines left out for having no date, each once, by their Python text
    pub undated: IndexMap<String, Value>,
    /// The names of those whose date can't be read
    pub unread_dates: IndexMap<String, Value>,
    /// The keys of the records of which a second with the same key is left out
    pub keys: HashSet<String>,
}

/// What is gathered of a set's resources
pub(super) struct Parse<'s> {
    pub set: &'s Set,
    pub a: &'s Ask,
    pub events: Vec<Object>,
    /// By the event's id, in the order added
    pub details: Vec<(usize, Object)>,
    /// The dates that aren't on the calendar, one for each time one is read
    pub seen: Vec<String>,
    /// How many of `seen` are counted as held
    held_seen: usize,
    /// Results and reports taken back
    pub withdrawn: HashSet<Hit<'s>>,
    /// Results that a report which stands also lists
    pub kept: HashSet<Hit<'s>>,
    /// Results that a report lists
    pub used: HashSet<Hit<'s>>,
    pub reports_withdrawn: usize,
    /// Imaging studies that a report here describes
    pub reported_studies: HashSet<Hit<'s>>,
    /// Kinds of records that aren't imported, each with how many
    pub skipped: IndexMap<String, usize>,
    pub patients: Vec<&'s Object>,
    pub labs: Labs<'s>,
    pub documents: Documents<'s>,
    pub home: Home,
    pub clinical: Clinical<'s>,
}

impl<'s> Parse<'s> {
    fn new(set: &'s Set, a: &'s Ask, files: &'s Files, b: &mut Budget) -> Result<Parse<'s>, Stop> {
        let patients: Vec<&Object> = set
            .resources
            .iter()
            .map(|r| &r.value)
            .filter(|o| kind(o) == "Patient")
            .collect();
        // a place in each of the sets of records, for each resource
        b.hold(set.resources.len().saturating_mul(4 * size_of::<Hit>()))?;
        Ok(Parse {
            set,
            a,
            events: Vec::new(),
            details: Vec::new(),
            seen: Vec::new(),
            held_seen: 0,
            withdrawn: HashSet::new(),
            kept: HashSet::new(),
            used: HashSet::new(),
            reports_withdrawn: 0,
            reported_studies: HashSet::new(),
            skipped: IndexMap::new(),
            patients,
            labs: Labs::default(),
            documents: Documents::new(files, b)?,
            home: Home::default(),
            clinical: Clinical::default(),
        })
    }

    pub(super) fn object(&self, hit: Hit<'s>) -> Result<&'s Object, Stop> {
        self.set.object(hit).ok_or_else(shape)
    }

    pub(super) fn get(&self, reference: &Value, owner: Hit<'s>) -> Result<Option<Hit<'s>>, Stop> {
        self.set
            .get(reference, Some(owner))
            .map_err(|why| Stop::Refused(Refusal::Fhir(why)))
    }

    /// The record a reference names, where it is of one of these kinds
    pub(super) fn get_of(
        &self,
        reference: &Value,
        owner: Hit<'s>,
        kinds: &[&str],
    ) -> Result<Option<Hit<'s>>, Stop> {
        let hit = self.get(reference, owner)?;
        Ok(hit.filter(|hit| {
            let found = self.set.object(*hit);
            found.is_some_and(|o| kinds.contains(&kind(o)))
        }))
    }

    /// The name a reference shows
    pub(super) fn name(
        &self,
        reference: &Value,
        owner: Hit<'s>,
        b: &mut Budget,
    ) -> Result<Value, Stop> {
        Ok(self.set.name(reference, Some(owner), b)?.into_owned())
    }

    /// The dates noted since the last call are kept
    pub(super) fn hold_seen(&mut self, b: &mut Budget) -> Result<(), Stop> {
        hold_noted(&self.seen, self.held_seen, b)?;
        self.held_seen = self.seen.len();
        Ok(())
    }

    pub(super) fn iso(&mut self, v: &Value, b: &mut Budget) -> Result<Option<String>, Stop> {
        let out = iso(v, &mut self.seen);
        self.hold_seen(b)?;
        Ok(out)
    }

    /// 0.4.2's `rkey`
    pub(super) fn key(&mut self, hit: Hit<'s>, b: &mut Budget) -> Result<String, Stop> {
        let o = self.object(hit)?;
        // one made from an id costs little; any other reads the record
        if at(o, "id").is_none() {
            b.cells(size(o))?;
        }
        let key = self
            .set
            .key(hit, self.set.mixed, &mut self.seen)
            .map_err(|why| Stop::Refused(Refusal::Fhir(why)))?;
        b.cells(1 + key.len() / 64)?;
        self.hold_seen(b)?;
        Ok(key)
    }

    /// The name of the first of a record's people, under these names, that `is` takes, and of its reference
    fn first_named(
        &self,
        hit: Hit<'s>,
        keys: &[&str],
        parts: &[&str],
        kinds: &[&str],
        start: &str,
        b: &mut Budget,
    ) -> Result<Option<Value>, Stop> {
        let o = self.object(hit)?;
        for key in keys {
            let refs = match at(o, key) {
                Some(Value::Array(items)) => items.as_slice(),
                Some(one) => std::slice::from_ref(one),
                None => &[],
            };
            b.cells(refs.len())?;
            for reference in refs {
                let reference = match reference {
                    Value::Object(r) => parts.iter().find_map(|p| at(r, p)).unwrap_or(reference),
                    _ => reference,
                };
                let written = matches!(reference, Value::Object(r)
                    if str_or_empty(field(r, "reference")).starts_with(start));
                if written || self.get_of(reference, hit, kinds)?.is_some() {
                    return self.name(reference, hit, b).map(Some);
                }
            }
        }
        Ok(None)
    }

    /// The organization a record is of, "" for none
    pub(super) fn org_of(&self, hit: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
        let keys = [
            "performer",
            "serviceProvider",
            "custodian",
            "author",
            "asserter",
            "recorder",
            "informationSource",
            "requester",
        ];
        let parts = ["agent", "onBehalfOf"];
        let name = self.first_named(hit, &keys, &parts, &["Organization"], "Organization", b)?;
        Ok(name.unwrap_or_else(|| text("")))
    }

    /// The person who did or asked for what a record says, "" for none
    pub(super) fn who_of(&self, hit: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
        let keys = [
            "performer",
            "requester",
            "prescriber",
            "asserter",
            "recorder",
            "author",
            "informationSource",
        ];
        let kinds = ["Practitioner", "PractitionerRole"];
        if let Some(name) =
            self.first_named(hit, &keys, &["actor", "agent"], &kinds, "Practitioner", b)?
        {
            return Ok(name);
        }
        // some give only a name to show, which a key that names a person makes theirs
        let o = self.object(hit)?;
        for key in ["prescriber", "requester", "asserter", "recorder"] {
            if let Value::Object(r) = field(o, key)
                && at(r, "reference").is_none()
                && let Some(display) = at(r, "display")
            {
                b.cells(weight(display))?;
                return Ok(display.clone());
            }
        }
        Ok(text(""))
    }

    /// The Patient a record is about: its subject's, else the only one in the upload
    pub(super) fn whose(&self, hit: Hit<'s>) -> Result<Option<&'s Object>, Stop> {
        let o = self.object(hit)?;
        let reference = at(o, "subject").unwrap_or_else(|| field(o, "patient"));
        if let Value::Object(r) = reference
            && at(r, "reference").is_some()
        {
            // one that isn't found, or isn't written as a reference is, is nobody's
            let found = self.set.get(reference, Some(hit)).unwrap_or_default();
            let found = found.and_then(|found| self.set.object(found));
            return Ok(found.filter(|p| kind(p) == "Patient"));
        }
        Ok(match self.patients.as_slice() {
            [only] => Some(only),
            _ => None,
        })
    }

    /// Adds an event and gives its id
    pub(super) fn add(&mut self, event: Event, b: &mut Budget) -> Result<usize, Stop> {
        let id = self.events.len() + 1;
        let title = if is_true(event.title) {
            event.title.clone()
        } else {
            text("")
        };
        let mut out = object([
            ("id", count(id)),
            ("t", text(event.t)),
            ("k", text(event.kind)),
            ("title", title),
            ("sub", Value::Str(event.sub)),
        ]);
        if let Some(end) = event.end.filter(|end| !end.is_empty()) {
            out.insert("end", text(end));
        }
        let extra = event.extra.into_iter();
        for (name, value) in extra.chain([("key", Value::Str(event.key))]) {
            let nothing = match &value {
                Value::Null => true,
                Value::Str(s) => s.is_empty(),
                Value::Int(n) => *n == Int::Small(0),
                _ => false,
            };
            if !nothing {
                out.insert(name, value);
            }
        }
        let out = Value::Object(out);
        b.hold(heap(&out) + RESULT_BYTES)?;
        if let Value::Object(out) = out {
            self.events.push(out);
        }
        if !event.detail.is_empty() {
            let detail = Value::Object(event.detail);
            // and its place under its id, written as text
            b.hold(heap(&detail) + RESULT_BYTES)?;
            if let Value::Object(detail) = detail {
                self.details.push((id, detail));
            }
        }
        Ok(id)
    }

    /// Whether no record with this key has been read
    pub(super) fn fresh(&mut self, key: &str, b: &mut Budget) -> Result<bool, Stop> {
        if self.clinical.keys.contains(key) {
            return Ok(false);
        }
        b.hold(block(key.len()) + RESULT_BYTES)?;
        self.clinical.keys.insert(key.to_owned());
        Ok(true)
    }

    /// Every record that isn't a result or a report, in the upload's order
    fn others(&mut self, b: &mut Budget) -> Result<(), Stop> {
        let set = self.set;
        for (place, r) in set.resources.iter().enumerate() {
            let hit = Hit::Listed(place);
            let Value::Str(k) = field(&r.value, "resourceType") else {
                return Err(shape());
            };
            match k.as_str() {
                "DocumentReference" => documents::reference(self, hit, b)?,
                "Condition" => conditions::condition(self, hit, b)?,
                "AllergyIntolerance" => conditions::allergy(self, hit, b)?,
                "Immunization" => vaccines::immunization(self, hit, b)?,
                "Procedure" => visits::procedure(self, hit, b)?,
                "MedicationDispense" => medicines::dispense(self, hit, b)?,
                "Appointment" => visits::appointment(self, hit, b)?,
                "ImagingStudy" => visits::imaging(self, hit, b)?,
                "MedicationRequest" | "MedicationStatement" | "MedicationOrder" => {
                    medicines::request(self, hit, b)?;
                }
                "Encounter" => visits::encounter(self, hit, b)?,
                "FamilyMemberHistory" => family::member(self, hit, b)?,
                // put together into conversations once all are read
                "Communication" => messages::note(self, hit, b)?,
                k if READ.contains(&k) => {}
                k => {
                    let n = self.skipped.entry(k.to_owned()).or_insert(0);
                    if *n == 0 {
                        b.hold(2 * block(k.len()) + RESULT_BYTES)?;
                    }
                    *n += 1;
                }
            }
        }
        Ok(())
    }
}

/// `resourceType`, "" where it is no text
pub(super) fn kind(o: &Object) -> &str {
    match o.get("resourceType") {
        Some(Value::Str(kind)) => kind,
        _ => "",
    }
}

/// What it costs to go over a record once
pub(super) fn size(o: &Object) -> usize {
    o.values().map(weight).fold(1, usize::saturating_add)
}

/// The resources of an upload as records
pub(super) fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let set = load(files, a, b)?;
    let mut parse = Parse::new(&set, a, files, b)?;
    reports::reports(&mut parse, b)?;
    labs::loose(&mut parse, b)?;
    labs::days(&mut parse, b)?;
    parse.others(b)?;
    messages::conversations(&mut parse, b)?;
    // after the encounters, so that a facility bill can be filed under its hospital stay
    claims::claims(&mut parse, b)?;
    parse.finish(b)
}
