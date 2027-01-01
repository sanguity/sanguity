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
use super::value::{at, is_true, iso};
use super::{FhirRefusal, documents, labs, reports};
use crate::import::ccda::{heap, hold_noted};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Ask, Budget, Files, Read, Refusal, Stop};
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

    /// Every record that isn't a result or a report, in the upload's order
    fn others(&mut self, b: &mut Budget) -> Result<(), Stop> {
        let set = self.set;
        for (place, r) in set.resources.iter().enumerate() {
            let hit = Hit::Listed(place);
            match field(&r.value, "resourceType") {
                Value::Str(k) if k == "DocumentReference" => documents::reference(self, hit, b)?,
                // the clinical records other than results, reports and documents are read here, by their kind
                Value::Str(k) if READ.contains(&k.as_str()) => {}
                Value::Str(k) => {
                    let n = self.skipped.entry(k.clone()).or_insert(0);
                    if *n == 0 {
                        b.hold(2 * block(k.len()) + RESULT_BYTES)?;
                    }
                    *n += 1;
                }
                _ => return Err(shape()),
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
    parse.finish(b)
}
