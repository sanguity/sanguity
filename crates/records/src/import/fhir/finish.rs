//! What is said once every resource is read: whose records they are, what the source takes back, which version of
//! each it is, and the data put together

use std::cmp::Ordering;
use std::collections::HashMap;

use indexmap::IndexMap;
use pycompat::json::{Key, Object, Value, py_str};

use super::FhirRefusal;
use super::labs;
use super::load::Hit;
use super::medicines;
use super::parse::{Parse, field, kind, object, shape, size, str_or_empty, text, withdrawn};
use super::value::{at, human, num, said, status_of};
use crate::import::ccda::heap;
use crate::import::limits::RESULT_BYTES;
use crate::import::shared::withdrawn_said;
use crate::import::{
    Budget, Data, Notes, Read, Refusal, Stop, Warning, Withdrawn, clinical, people,
};
use crate::labs::days::impossible_said;
use crate::labs::row::block;

/// A kind of record that isn't imported, in plain words
fn plain_kind(kind: &str) -> String {
    if let Some(inside) = kind
        .strip_prefix("Observation (")
        .and_then(|k| k.strip_suffix(')'))
    {
        let said: Vec<String> = inside
            .split(", ")
            .map(|c| match c {
                "social-history" => "social history notes (such as smoking)".to_owned(),
                "survey" => "questionnaire answers".to_owned(),
                "exam" => "exam findings".to_owned(),
                "imaging" => "imaging measurements".to_owned(),
                "procedure" => "procedure measurements".to_owned(),
                "therapy" => "therapy notes".to_owned(),
                "activity" => "activity notes".to_owned(),
                "uncategorised" => "observations of no stated kind".to_owned(),
                other => format!("{other} observations"),
            })
            .collect();
        return said.join(" and ");
    }
    let plain = match kind {
        "CarePlan" => "care plans",
        "CareTeam" => "care teams",
        "Goal" => "goals",
        "Claim" => "claims",
        "MedicationAdministration" => "medicines given",
        "ServiceRequest" => "orders",
        "Composition" => "summary documents",
        "QuestionnaireResponse" => "questionnaire answers",
        "List" => "lists",
        "Binary" => "loose files",
        other => other,
    };
    plain.to_owned()
}

fn skipped_said(skipped: &IndexMap<String, usize>) -> Option<Warning> {
    let mut kinds: Vec<(&String, &usize)> = skipped.iter().collect();
    kinds.sort_by(|a, b| b.1.cmp(a.1).then_with(|| a.0.cmp(b.0)));
    let parts: Vec<String> = kinds
        .into_iter()
        .map(|(k, n)| format!("{} ({n})", plain_kind(k)))
        .collect();
    let n: usize = skipped.values().sum();
    let s = if n == 1 { "" } else { "s" };
    (n > 0).then(|| {
        Warning::Plain(format!(
            "Skipped {n} record{s} of kinds Sanguity doesn't import yet: {}.",
            parts.join(", ")
        ))
    })
}

/// The text at `key`, "" for none
fn said_at<'a>(o: &'a Object, key: &str) -> &'a str {
    match o.get(key) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// The order of two names that are both texts or both numbers, or that are equal; none for any other two
fn ordered(a: &Value, b: &Value) -> Option<Ordering> {
    match (a, b) {
        (Value::Str(a), Value::Str(b)) => Some(a.cmp(b)),
        _ if a == b => Some(Ordering::Equal),
        _ => {
            let number = |v: &Value| match v {
                Value::Bool(v) => Some(f64::from(u8::from(*v))),
                Value::Int(_) | Value::Float(_) | Value::Decimal(..) => num(v).map(|n| n.value),
                _ => None,
            };
            number(a)?.partial_cmp(&number(b)?)
        }
    }
}

/// Problems by their day, then by their name; names Python can't compare fail the upload
fn by_day_and_name(problems: &mut [Object]) -> Result<(), Stop> {
    let mut failed = false;
    problems.sort_by(|a, b| {
        said_at(a, "date").cmp(said_at(b, "date")).then_with(|| {
            ordered(field(a, "name"), field(b, "name")).unwrap_or_else(|| {
                failed = true;
                Ordering::Equal
            })
        })
    });
    // the names of one day: all texts, all numbers, or all the same
    let mut days = problems.chunk_by(|a, b| said_at(a, "date") == said_at(b, "date"));
    let mixed = days.any(|day| {
        let first = day.first().map_or(&Value::Null, |p| field(p, "name"));
        day.iter()
            .any(|p| ordered(first, field(p, "name")).is_none())
    });
    if failed || mixed {
        return Err(shape());
    }
    Ok(())
}

/// "Type/id" at the end of a reference, else the reference or the name it shows
fn whom(o: &Object) -> String {
    let reference = at(o, "subject").unwrap_or_else(|| field(o, "patient"));
    let Value::Object(r) = reference else {
        return String::new();
    };
    if let Value::Str(s) = field(r, "reference")
        && let Some(tail) = super::load::referred_tail(s)
    {
        return tail.to_owned();
    }
    str_or_empty(at(r, "reference").unwrap_or_else(|| field(r, "display")))
}

/// The name someone goes by, of a Patient's several: the official or usual one, not a former one where there is
/// another
fn called(n: &Value) -> String {
    let mut names: Vec<&Value> = match n {
        Value::Array(items) => items
            .iter()
            .filter(|x| matches!(x, Value::Object(_)))
            .collect(),
        _ => Vec::new(),
    };
    names.sort_by_cached_key(|x| match x {
        Value::Object(x) => match py_str(field(x, "use")).as_str() {
            "official" => 0,
            "usual" => 1,
            "old" | "maiden" => 3,
            _ => 2,
        },
        _ => 2,
    });
    let said = names.into_iter().map(human).find(|name| !name.is_empty());
    said.unwrap_or_else(|| human(n))
}

impl<'s> Parse<'s> {
    /// Whose records they are: each Patient, else whom the records name as the patient they are about
    fn people(&self, b: &mut Budget) -> Result<Vec<people::Person>, Stop> {
        let mut out = Vec::new();
        let mut note = |name: &str, born: &str, b: &mut Budget| -> Result<(), Stop> {
            if let Some(person) = people::person(name, born) {
                b.hold(block(person.name.len()) + block(person.born.len()) + RESULT_BYTES)?;
                out.push(person);
            }
            Ok(())
        };
        for p in &self.patients {
            b.cells(size(p))?;
            note(
                &called(field(p, "name")),
                &str_or_empty(field(p, "birthDate")),
                b,
            )?;
        }
        if self.patients.is_empty() {
            for r in &self.set.resources {
                let o = &r.value;
                let reference = at(o, "subject").unwrap_or_else(|| field(o, "patient"));
                let Value::Object(reference) = reference else {
                    continue;
                };
                let Value::Str(display) = field(reference, "display") else {
                    continue;
                };
                let patient = match field(reference, "type") {
                    Value::Null => true,
                    Value::Str(kind) => kind == "Patient",
                    _ => false,
                };
                if patient
                    && (at(reference, "reference").is_none() || whom(o).starts_with("Patient/"))
                {
                    b.cells(display.len() / 16)?;
                    note(display, "", b)?;
                }
            }
        }
        Ok(out)
    }

    /// Whether a resource says its record was entered in error, or, for a kind that isn't imported then, cancelled
    fn taken_back(o: &Object) -> Result<bool, Stop> {
        const ERROR: &str = "entered in error";
        if str_or_empty(field(o, "status")).replace('-', " ") == ERROR {
            return Ok(true);
        }
        let verified = status_of(field(o, "verificationStatus"))
            .map_err(|why| Stop::Refused(Refusal::Fhir(why)))?;
        if pycompat::text::lower(&verified) == ERROR {
            return Ok(true);
        }
        let kinds = [
            "Observation",
            "DiagnosticReport",
            "Appointment",
            "Encounter",
        ];
        Ok(kinds.contains(&kind(o)) && withdrawn(o))
    }

    /// What the records here may call a resource's record: what it is about, or its parts
    fn names(&self, hit: Hit<'s>, b: &mut Budget) -> Result<Vec<String>, Stop> {
        let o = self.object(hit)?;
        b.cells(size(o))?;
        let about = [
            "code",
            "substance",
            "medicationCodeableConcept",
            "vaccineCode",
            "description",
            "serviceType",
            "relationship",
            "appointmentType",
            "type",
        ];
        let parts = match field(o, "component") {
            Value::Array(parts) => parts.as_slice(),
            _ => &[],
        };
        let parts = parts.iter().filter_map(|c| match c {
            Value::Object(c) => Some(field(c, "code")),
            _ => None,
        });
        let mut out: Vec<String> = about
            .iter()
            .map(|key| field(o, key))
            .chain(parts)
            .map(said)
            .filter(|name| !name.is_empty())
            .collect();
        let medication = field(o, "medicationReference");
        if matches!(medication, Value::Object(_)) {
            let name = str_or_empty(&self.name(medication, hit, b)?);
            out.extend((!name.is_empty()).then_some(name));
        }
        Ok(out)
    }

    /// The records the source takes back, for the review to name those here already
    fn taken(&mut self, b: &mut Budget) -> Result<Vec<Withdrawn>, Stop> {
        let mut out = Vec::new();
        for (place, r) in self.set.resources.iter().enumerate() {
            let hit = Hit::Listed(place);
            let gone = self.withdrawn.contains(&hit) && !self.kept.contains(&hit);
            if !gone && !Self::taken_back(&r.value)? {
                continue;
            }
            let key = self.key(hit, b)?;
            let what = self.names(hit, b)?;
            let version = r
                .version()
                .map_err(|why| Stop::Refused(Refusal::Fhir(why)))?;
            let part = |name| match version.get(name) {
                Some(Value::Str(s)) => Some(s.clone()),
                _ => None,
            };
            let one = Withdrawn {
                key,
                server: part("server"),
                at: part("at"),
                what,
            };
            let texts = one.what.iter().chain(&one.server).chain(&one.at);
            let bytes: usize = texts.map(|s| block(s.len()) + size_of::<String>()).sum();
            b.hold(block(one.key.len()) + bytes + RESULT_BYTES)?;
            out.push(one);
        }
        Ok(out)
    }

    /// Each record of one resource is told which version of it it is: its server, its `lastUpdated`, its Bundle's date
    fn versions(&mut self, lists: [&mut Vec<Object>; 3], b: &mut Budget) -> Result<(), Stop> {
        let mut versions: HashMap<String, Object> = HashMap::new();
        for (place, r) in self.set.resources.iter().enumerate() {
            let version = r
                .version()
                .map_err(|why| Stop::Refused(Refusal::Fhir(why)))?;
            if version.is_empty() {
                continue;
            }
            let key = self.key(Hit::Listed(place), b)?;
            let version = Value::Object(version);
            b.hold(block(key.len()) + heap(&version) + RESULT_BYTES)?;
            if let Value::Object(version) = version {
                versions.insert(key, version);
            }
        }
        if versions.is_empty() {
            return Ok(());
        }
        let of = |key: &str| versions.get(key.split('#').next().unwrap_or_default());
        for entry in lists.into_iter().flatten() {
            if let Some(Value::Str(key)) = entry.get("key")
                && let Some(version) = of(key)
            {
                let version = Value::Object(version.clone());
                b.hold(size_of::<(Key, Value)>() + heap(&version) + RESULT_BYTES)?;
                entry.insert("ver", version);
            }
        }
        let mut details = self.details.iter();
        let mut detail = details.next();
        for (at_event, event) in self.events.iter_mut().enumerate() {
            while detail.is_some_and(|(id, _)| *id <= at_event) {
                detail = details.next();
            }
            let ver = match event.get("k") {
                Some(Value::Str(k)) if k == "lab" => continue,
                Some(Value::Str(k)) if k == "labitem" => {
                    let detail = detail.filter(|(id, _)| *id == at_event + 1);
                    let keys = match detail.and_then(|(_, d)| d.get("keys")) {
                        Some(Value::Array(keys)) => keys.as_slice(),
                        _ => &[],
                    };
                    let own = match event.get("key") {
                        Some(Value::Str(key)) => Some(key.as_str()),
                        _ => None,
                    };
                    let keys = keys.iter().filter_map(|key| match key {
                        Value::Str(key) => Some(key.as_str()),
                        _ => None,
                    });
                    let mut server = own.and_then(of).and_then(|v| v.get("server"));
                    let mut rows = Object::new();
                    let mut made: Option<&str> = None;
                    let mut bytes = 0;
                    for key in keys {
                        b.cells(1 + key.len() / 64)?;
                        let Some(version) = of(key) else {
                            continue;
                        };
                        server = server.or_else(|| version.get("server"));
                        if let Some(at) = version.get("at")
                            && !rows.contains_key(key)
                        {
                            let row = Value::Object(object([("at", at.clone())]));
                            b.hold(block(key.len()) + heap(&row) + RESULT_BYTES)?;
                            rows.insert(key.to_owned(), row);
                            bytes += 1;
                        }
                        if let Some(Value::Str(of)) = version.get("of") {
                            made = made.max(Some(of));
                        }
                    }
                    let mut ver = Object::new();
                    if let Some(server) = server {
                        ver.insert("server", server.clone());
                    }
                    if let Some(made) = made {
                        ver.insert("of", text(made));
                    }
                    if bytes > 0 {
                        ver.insert("rows", Value::Object(rows));
                    }
                    ver
                }
                _ => match event.get("key") {
                    Some(Value::Str(key)) => of(key).cloned().unwrap_or_default(),
                    _ => continue,
                },
            };
            if !ver.is_empty() {
                let ver = Value::Object(ver);
                b.hold(size_of::<(Key, Value)>() + RESULT_BYTES)?;
                if event.get("k") != Some(&text("labitem")) {
                    b.hold(heap(&ver))?;
                }
                event.insert("ver", ver);
            }
        }
        Ok(())
    }

    /// The data as the app loads it, and what is said of it
    pub(super) fn finish(mut self, b: &mut Budget) -> Result<Read, Stop> {
        let mut warnings = self.set.warnings.clone();
        warnings.append(&mut self.clinical.claim_warnings);
        let only = self.withdrawn.difference(&self.kept).count();
        let gone = withdrawn_said(only, self.reports_withdrawn);
        warnings.extend(gone.clone());
        warnings.extend(medicines::said(&mut self, b)?);
        if !self.labs.odd_units.is_empty() {
            let odd: Vec<(&str, &str)> = self
                .labs
                .odd_units
                .iter()
                .map(|unit| ("weight", unit.as_str()))
                .collect();
            warnings.push(clinical::units_not_known(&odd));
        }
        warnings.extend(skipped_said(&self.skipped));
        warnings.extend(self.documents.said());
        warnings.extend(self.home.said());
        let series = self.labs.series(b)?;
        let mut weights = std::mem::take(&mut self.labs.weights);
        labs::sort_weights(&mut weights)?;
        let (watch, waves) = self.home.summary(b)?;
        let mut problems = std::mem::take(&mut self.clinical.problems);
        let mut upcoming = std::mem::take(&mut self.clinical.upcoming);
        let mut family = std::mem::take(&mut self.clinical.family);
        // before the refusal: a key made of a date notes one that isn't on the calendar
        self.versions([&mut problems, &mut upcoming, &mut family], b)?;
        let listed = [&problems, &upcoming, &family]
            .iter()
            .any(|list| !list.is_empty());
        if self.events.is_empty()
            && series.is_empty()
            && weights.is_empty()
            && watch.is_none()
            && !listed
        {
            return Err(self.nothing(gone));
        }
        let whose = self.people(b)?;
        let withdrawn = self.taken(b)?;
        let impossible = std::mem::take(&mut self.seen);
        warnings.extend(impossible_said(&impossible));

        let mut events = std::mem::take(&mut self.events);
        events.sort_by(|a, b| match (a.get("t"), b.get("t")) {
            (Some(Value::Str(a)), Some(Value::Str(b))) => a.cmp(b),
            _ => Ordering::Equal,
        });
        by_day_and_name(&mut problems)?;
        upcoming.sort_by(|a, b| said_at(a, "t").cmp(said_at(b, "t")));
        let list =
            |records: Vec<Object>| Value::Array(records.into_iter().map(Value::Object).collect());
        let details: Object = std::mem::take(&mut self.details)
            .into_iter()
            .map(|(id, detail)| (Key::from(id.to_string()), Value::Object(detail)))
            .collect();
        let weights = weights
            .into_iter()
            .map(|(t, pounds, src)| Value::Array(vec![Value::Str(t), pounds, src]))
            .collect();
        let mut data = object([
            ("source", text("FHIR import")),
            ("events", list(events)),
            ("details", Value::Object(details)),
            ("labs", Value::Array(series)),
            ("upcoming", list(upcoming)),
            ("problems", list(problems)),
            ("costs", list(std::mem::take(&mut self.clinical.costs))),
            (
                "outOfPocket",
                Value::Object(object([("payments", Value::Array(Vec::new()))])),
            ),
            ("milestones", Value::Array(Vec::new())),
            ("clinicWeights", Value::Array(weights)),
        ]);
        if !family.is_empty() {
            data.insert("familyHistory", list(family));
        }
        if let Some(watch) = watch {
            data.insert("watch", watch);
        }
        Ok(Read {
            data: Data::Value(Value::Object(data)),
            warnings,
            took: self.set.took.clone(),
            notes: Notes {
                impossible,
                whose,
                told: self.set.told.clone(),
                unsure: std::mem::take(&mut self.documents.unsure),
                ..Notes::default()
            },
            waves,
            withdrawn,
            ..Read::default()
        })
    }

    /// The refusal of an upload that gives no record
    fn nothing(&self, gone: Option<Warning>) -> Stop {
        let mut kinds: IndexMap<String, usize> = IndexMap::new();
        for r in &self.set.resources {
            *kinds
                .entry(py_str(field(&r.value, "resourceType")))
                .or_insert(0) += 1;
        }
        let mut kinds: Vec<(String, usize)> = kinds.into_iter().collect();
        kinds.sort_by_key(|(_, n)| std::cmp::Reverse(*n));
        let gone = gone.into_iter().chain(impossible_said(&self.seen));
        let also = gone
            .filter_map(|warning| match warning {
                Warning::Plain(said) | Warning::Check(said) => Some(said),
                _ => None,
            })
            .collect();
        Stop::Refused(Refusal::Fhir(FhirRefusal::NothingShown { kinds, also }))
    }
}
