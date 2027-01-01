//! The resources of an upload, and what refers to what: 0.4.2's `detect`, `_load`, `_latest` and `Index`

use std::borrow::Cow;
use std::hash::{Hash, Hasher};
use std::io::Read as _;
use std::sync::Arc;

use pycompat::json::{Object, Value};
use pycompat::number::round_to;
use pycompat::text::strip;

use super::FhirRefusal;
use super::keys::{key_of, resource_key};
use super::value::{at, human, is_true, object, said, text_of};
use crate::Edition;
use crate::import::shared::not_finite_left_out;
use crate::import::{Ask, Budget, Files, Open, OpenError, Refusal, Rel, Stop, Warning};
use crate::read::json::{self, Counted, Floats, JsonRefusal, NonFinite};

mod index;
mod latest;

use index::Index;
pub(super) use index::referred_tail;
pub use latest::latest;

/// How much of a file says what it is
const HEAD: u64 = 64 * 1024;
/// As many files as are looked at
const SAMPLED: usize = 25;

/// Resource types looked up through references and never imported on their own
const SUPPORTING: [&str; 11] = [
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
];
/// Those that become records
const IMPORTED: [&str; 17] = [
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
/// The rest of those that are FHIR's
const OTHERS: [&str; 11] = [
    "Bundle",
    "CarePlan",
    "CareTeam",
    "Goal",
    "Claim",
    "MedicationAdministration",
    "ServiceRequest",
    "QuestionnaireResponse",
    "Composition",
    "List",
    "Binary",
];

/// A resource, with what the Bundle it came in says of it
pub struct Resource {
    pub value: Object,
    /// The file it came from
    pub file: Arc<Rel>,
    /// Its entry's `fullUrl`
    pub full_url: Option<Value>,
    /// The date its Bundle says it was made
    pub bundled: Option<Arc<str>>,
}

/// What stands before "/Type/id" at the end of an absolute URL
fn server_base(url: &str) -> Option<&str> {
    let before = |body: &str| -> Option<usize> {
        let (rest, id) = body.rsplit_once('/')?;
        let (base, kind) = rest.rsplit_once('/')?;
        let host = base
            .strip_prefix("https://")
            .or_else(|| base.strip_prefix("http://"))?;
        let named = !kind.is_empty() && kind.bytes().all(|c| c.is_ascii_alphabetic());
        (!id.is_empty() && named && !host.is_empty() && !host.contains('\n')).then_some(base.len())
    };
    // one "/" may end it, also before a last newline, which may then be the id itself
    let end = match url.strip_suffix("/\n") {
        Some(body) => before(body).or_else(|| before(url)),
        None => before(url.strip_suffix('/').unwrap_or(url)),
    };
    url.get(..end?)
}

fn meta(o: &Object) -> Result<Option<&Object>, FhirRefusal> {
    at(o, "meta").map(object).transpose()
}

/// [`Resource::server`] of a record and its full URL
fn server_of(o: &Object, full_url: Option<&Value>) -> Result<String, FhirRefusal> {
    // what stands before a "#", which a server may stamp on each write
    if let Some(Value::Str(source)) = meta(o)?.and_then(|meta| meta.get("source")) {
        let stable = strip(source.split('#').next().unwrap_or_default());
        if !stable.is_empty() {
            return Ok(stable.to_owned());
        }
    }
    match full_url {
        Some(Value::Str(url)) => Ok(server_base(url).unwrap_or_default().to_owned()),
        Some(_) => Err(FhirRefusal::Shape),
        None => Ok(String::new()),
    }
}

impl Resource {
    /// A resource of its own, in no Bundle
    pub fn new(value: Object, file: Arc<Rel>) -> Resource {
        Resource {
            value,
            file,
            full_url: None,
            bundled: None,
        }
    }

    fn full_url(&self) -> Option<&Value> {
        let own = || self.value.get("_fullUrl").filter(|v| is_true(v));
        self.full_url.as_ref().or_else(own)
    }

    /// The server it came from: `meta.source`, else the base of an absolute `fullUrl`; "" when unknown
    pub fn server(&self) -> Result<String, FhirRefusal> {
        server_of(&self.value, self.full_url())
    }

    /// Which version of its record it is: "server", "at" and "of", each where given
    pub fn version(&self) -> Result<Object, FhirRefusal> {
        let server = self.server()?;
        let at = match meta(&self.value)?.and_then(|meta| meta.get("lastUpdated")) {
            Some(Value::Str(at)) => at.as_str(),
            _ => "",
        };
        let of = match self.value.get("_bundled") {
            Some(Value::Str(of)) => of.as_str(),
            Some(_) => "",
            None => self.bundled.as_deref().unwrap_or_default(),
        };
        let mut out = Object::new();
        for (key, said) in [("server", server.as_str()), ("at", at), ("of", of)] {
            if !said.is_empty() {
                out.insert(key, Value::Str(said.to_owned()));
            }
        }
        Ok(out)
    }
}

/// A record a reference names: 0.4.2's `Index.get` gives the very dict it holds, and parse tells records apart by
/// which dict that is (`id(o)`), keys them (`rkey(o)`) and looks "#id" up inside them.
///
/// Two hits are equal where they are the same record: a listed one by its place, a contained one by the object it is.
/// A record held twice over, in two resources or twice in one, is two records, however alike.
#[derive(Clone, Copy)]
pub enum Hit<'a> {
    /// `Set::resources` at this place
    Listed(usize),
    /// One held in the `contained` of a listed record, or of another held one. It is a record of its own with nothing
    /// of its holder's: it has no full URL, Bundle date or file of the holder's. Its key is [`Set::key`]'s, made from
    /// this object alone: "fhir:<type>/<id>" by its own id (so held records of one id share a key, whoever holds
    /// them), else by an identifier or the hash; in an upload from more than one server the server in that key is its
    /// own `meta.source`, else that of a "_fullUrl" the file writes in it, and none otherwise.
    Contained(&'a Object),
}

impl PartialEq for Hit<'_> {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Hit::Listed(a), Hit::Listed(b)) => a == b,
            (Hit::Contained(a), Hit::Contained(b)) => std::ptr::eq(*a, *b),
            _ => false,
        }
    }
}

impl Eq for Hit<'_> {}

impl Hash for Hit<'_> {
    fn hash<H: Hasher>(&self, state: &mut H) {
        match self {
            Hit::Listed(at) => (0_u8, at).hash(state),
            Hit::Contained(o) => (1_u8, std::ptr::from_ref(*o)).hash(state),
        }
    }
}

/// An upload's resources, and what their references name
pub struct Set {
    pub resources: Vec<Resource>,
    /// Resources from more than one server
    pub mixed: bool,
    pub warnings: Vec<Warning>,
    /// The files read
    pub took: Vec<Rel>,
    /// Files a warning says weren't read, with its words
    pub told: Vec<(Rel, Option<String>)>,
    by_ref: Index,
}

/// What it costs to go over a value once: its parts, and a sixteenth of its texts' bytes
pub(super) fn weight(v: &Value) -> usize {
    match v {
        Value::Str(text) => 1 + text.len() / 16,
        Value::Array(items) => items.iter().map(weight).fold(1, usize::saturating_add),
        Value::Object(o) => o.values().map(weight).fold(1, usize::saturating_add),
        _ => 1,
    }
}

impl Set {
    /// What a Reference names: "Type/id" or a full URL among the upload's resources, or "#id" among the records that
    /// `owner` itself holds in `contained`
    pub fn get<'a>(
        &'a self,
        reference: &Value,
        owner: Option<Hit<'a>>,
    ) -> Result<Option<Hit<'a>>, FhirRefusal> {
        self.by_ref.get(&self.resources, reference, owner)
    }

    /// The record found
    pub fn object<'a>(&'a self, hit: Hit<'a>) -> Option<&'a Object> {
        match hit {
            Hit::Listed(at) => self.resources.get(at).map(|r| &r.value),
            Hit::Contained(o) => Some(o),
        }
    }

    /// The resource of a listed record, none for a held one
    pub fn resource(&self, hit: Hit<'_>) -> Option<&Resource> {
        match hit {
            Hit::Listed(at) => self.resources.get(at),
            Hit::Contained(_) => None,
        }
    }

    /// 0.4.2's `rkey` of a found record, `mixed` as [`Set::mixed`] says; the dates that making it finds not to be on
    /// the calendar go to `seen`
    pub fn key(
        &self,
        hit: Hit<'_>,
        mixed: bool,
        seen: &mut Vec<String>,
    ) -> Result<String, FhirRefusal> {
        match hit {
            Hit::Listed(at) => {
                let r = self.resources.get(at).ok_or(FhirRefusal::Shape)?;
                resource_key(r, mixed, seen)
            }
            Hit::Contained(o) => {
                let full_url = o.get("_fullUrl").filter(|v| is_true(v));
                key_of(o, || server_of(o, full_url), mixed, seen)
            }
        }
    }

    /// The name a Reference shows
    pub fn name<'a>(
        &'a self,
        reference: &Value,
        owner: Option<Hit<'a>>,
        b: &mut Budget,
    ) -> Result<Cow<'a, Value>, Stop> {
        let empty = || Cow::Owned(Value::Str(String::new()));
        let Value::Object(ref_) = reference else {
            return Ok(empty());
        };
        let shape = |why| Stop::from(Refusal::Fhir(why));
        let hit = self.get(reference, owner).map_err(shape)?;
        let hit = hit.and_then(|hit| self.object(hit));
        if let Some(hit) = hit.filter(|hit| !hit.is_empty()) {
            if matches!(hit.get("resourceType"), Some(Value::Str(k)) if k == "Medication") {
                let Some(code) = hit.get("code") else {
                    return Ok(empty());
                };
                // a concept may be long, and named by many records
                b.cells(weight(code))?;
                return Ok(Cow::Borrowed(text_of(code).map_err(shape)?));
            }
            if let Some(name) = hit.get("name") {
                b.cells(weight(name))?;
                let full = human(name);
                if !full.is_empty() {
                    return Ok(Cow::Owned(Value::Str(full)));
                }
            }
        }
        // ours to give as the file has it; the caller's reference isn't borrowed
        Ok(at(ref_, "display").map_or_else(empty, |display| Cow::Owned(display.clone())))
    }
}

fn is_json_name(rel: &str) -> bool {
    let rel = rel.to_ascii_lowercase();
    [".json", ".ndjson", ".jsonl", ".fhir"]
        .iter()
        .any(|end| rel.ends_with(end))
}

fn is_lines_name(rel: &str) -> bool {
    let rel = rel.to_ascii_lowercase();
    rel.ends_with(".ndjson") || rel.ends_with(".jsonl")
}

/// The upload's JSON files, by name
fn json_files(files: &Files) -> Vec<(&Rel, &dyn Open)> {
    let mut out: Vec<(&Rel, &dyn Open)> =
        files.iter().filter(|(rel, _)| is_json_name(rel)).collect();
    out.sort_by(|a, b| a.0.cmp(b.0));
    out.dedup_by(|later, first| later.0 == first.0);
    out
}

/// The `resourceType` written here, where this is `"resourceType": "<letters>"`
fn type_here(text: &[u8]) -> Option<&[u8]> {
    let space = |t: &[u8]| {
        t.iter()
            .position(|c| !matches!(c, b' ' | 9..=13))
            .unwrap_or(t.len())
    };
    let after = |t: &'_ [u8], mark: u8| -> Option<usize> {
        let at = space(t);
        (t.get(at) == Some(&mark)).then_some(at + 1)
    };
    let rest = text.strip_prefix(b"\"resourceType\"")?;
    let rest = rest.get(after(rest, b':')?..)?;
    let rest = rest.get(after(rest, b'"')?..)?;
    let end = rest.iter().position(|c| !c.is_ascii_alphabetic())?;
    (end > 0 && rest.get(end) == Some(&b'"')).then(|| rest.get(..end))?
}

/// `resourceType` of the top-level object in the first bytes of a file: only one at depth 1 counts, so a file that
/// merely mentions FHIR somewhere inside isn't taken for a resource
fn top_level_type(head: &[u8]) -> Option<&[u8]> {
    let lead = |c: &u8| !matches!(c, 0xef | 0xbb | 0xbf | b' ' | b'\t' | b'\r' | b'\n');
    let text = head.get(head.iter().position(lead)?..)?;
    if !text.starts_with(b"{") {
        return None;
    }
    let (mut depth, mut quoted) = (0_i32, false);
    let mut bytes = text.iter().enumerate();
    while let Some((i, &c)) = bytes.next() {
        if quoted {
            match c {
                b'\\' => {
                    bytes.next();
                }
                b'"' => quoted = false,
                _ => {}
            }
        } else if c == b'"' {
            if depth == 1
                && let Some(found) = text.get(i..).and_then(type_here)
            {
                return Some(found);
            }
            quoted = true;
        } else if matches!(c, b'{' | b'[') {
            depth += 1;
        } else if matches!(c, b'}' | b']') {
            depth -= 1;
        }
    }
    None
}

fn head(file: &dyn Open) -> Result<Vec<u8>, OpenError> {
    let mut out = Vec::new();
    file.open()?
        .take(HEAD)
        .read_to_end(&mut out)
        .map_err(|_| OpenError::Unreadable)?;
    Ok(out)
}

fn known(kind: &[u8]) -> bool {
    let mut all = SUPPORTING.iter().chain(&IMPORTED).chain(&OTHERS);
    all.any(|known| known.as_bytes() == kind)
}

/// How sure it is that the upload is FHIR JSON, from 0 to 1
pub fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let (mut hits, mut tried, mut best) = (0_u32, 0_u32, 0.0_f64);
    for (rel, file) in json_files(files).into_iter().take(SAMPLED) {
        let head = match head(file) {
            Ok(head) => head,
            Err(OpenError::Unreadable) if a.edition == Edition::Phone => {
                return Err(Stop::Unreadable);
            }
            Err(_) => continue,
        };
        b.cells(1 + head.len() / 64)?;
        tried += 1;
        let lines = is_lines_name(rel);
        let first = match head.split(|&c| c == b'\n').next() {
            Some(line) if lines => line,
            _ => head.as_slice(),
        };
        if let Some(kind) = top_level_type(first) {
            hits += 1;
            best = best.max(match kind {
                b"Bundle" => 0.95,
                _ if !known(kind) => 0.6,
                _ if lines => 0.95,
                _ => 0.9,
            });
        }
    }
    if hits == 0 {
        return Ok(0.0);
    }
    let share = f64::from(hits) / f64::from(tried);
    Ok(round_to(best * (0.5 + 0.5 * share), 3))
}

/// What is gathered as the files are read
struct Gathered {
    out: Vec<Resource>,
}

impl Gathered {
    /// A Bundle's resources, each with its entry's `fullUrl` and the date the Bundle says it was made, nested Bundles
    /// too; another resource alone
    fn unbundle(
        &mut self,
        mut r: Object,
        file: &Arc<Rel>,
        full_url: Option<Value>,
        made: Option<Arc<str>>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let shape = |why| Stop::from(Refusal::Fhir(why));
        if !matches!(r.get("resourceType"), Some(Value::Str(k)) if k == "Bundle") {
            b.hold(2 * size_of::<Resource>())?;
            self.out.push(Resource {
                value: r,
                file: Arc::clone(file),
                full_url,
                bundled: made,
            });
            return Ok(());
        }
        let stamped = match at(&r, "timestamp") {
            Some(stamp) => Some(stamp),
            None => at(&r, "meta")
                .map(object)
                .transpose()
                .map_err(shape)?
                .and_then(|meta| at(meta, "lastUpdated")),
        };
        let made = match stamped {
            Some(Value::Str(stamp)) => {
                b.hold(stamp.len())?;
                Some(Arc::from(stamp.as_str()))
            }
            Some(_) => None,
            None => made,
        };
        let entries = match r.remove("entry") {
            Some(Value::Array(entries)) => entries,
            // Python goes over an object's keys: an empty one stands for no entry, any other is no entry
            Some(Value::Object(o)) if o.keys().all(|k| k.as_str().is_empty()) => Vec::new(),
            Some(other) if is_true(&other) => return Err(shape(FhirRefusal::Shape)),
            _ => Vec::new(),
        };
        for entry in entries {
            if !is_true(&entry) {
                continue;
            }
            let Value::Object(mut entry) = entry else {
                return Err(shape(FhirRefusal::Shape));
            };
            if let Some(Value::Object(resource)) = entry.remove("resource")
                && at(&resource, "resourceType").is_some()
            {
                let url = entry.remove("fullUrl").filter(is_true);
                self.unbundle(resource, file, url, made.clone(), b)?;
            }
        }
        Ok(())
    }

    /// The value of a file or of a line, where it is a resource
    fn take(&mut self, v: Value, file: &Arc<Rel>, b: &mut Budget) -> Result<bool, Stop> {
        match v {
            Value::Object(r) if at(&r, "resourceType").is_some() => {
                self.unbundle(r, file, None, None, b)?;
                Ok(true)
            }
            _ => Ok(false),
        }
    }
}

/// Every resource of the upload's files, and what was said of them
fn read(files: &Files, a: &Ask, b: &mut Budget) -> Result<Set, Stop> {
    let mut all = Gathered { out: Vec::new() };
    let mut warnings = Vec::new();
    let (mut took, mut told) = (Vec::new(), Vec::new());
    let mut bad: Vec<(&Rel, JsonRefusal)> = Vec::new();
    let mut left_out = 0_u32;
    let levels = b.limits().json_depth;
    for (rel, file) in json_files(files) {
        let from = Arc::new(rel.clone());
        if is_lines_name(rel) {
            let mut held = false;
            let found = json::lines(
                rel,
                file,
                NonFinite::LeaveOut,
                Floats::AsWritten,
                b,
                &mut |v, b| {
                    let taken = all.take(v, &from, b)?;
                    held |= taken;
                    Ok(taken)
                },
            )?;
            left_out = left_out.saturating_add(found.left_out);
            let s = |n| if n == 1 { "" } else { "s" };
            let mut last = None;
            for (n, why) in [
                (found.skipped, "that weren't valid JSON".to_owned()),
                (found.deep, format!("nested more than {levels} levels deep")),
            ] {
                if n > 0 {
                    let words = format!("{rel}: skipped {n} line{} {why}.", s(n));
                    warnings.push(Warning::Plain(words.clone()));
                    last = Some(words);
                }
            }
            if held {
                took.push(rel.clone());
            } else if last.is_some() {
                told.push((rel.clone(), last));
            }
            continue;
        }
        let read = json::load(
            rel,
            file,
            NonFinite::LeaveOut,
            Floats::AsWritten,
            Counted::WithUpload,
            b,
        );
        match read {
            Ok(loaded) => {
                left_out = left_out.saturating_add(loaded.left_out);
                if all.take(loaded.value, &from, b)? {
                    took.push(rel.clone());
                }
            }
            Err(Stop::Refused(Refusal::Json(
                why @ (JsonRefusal::TooDeep { .. }
                | JsonRefusal::Invalid { .. }
                | JsonRefusal::NotText { .. }),
            ))) => bad.push((rel, why)),
            Err(stop) => return Err(stop),
        }
    }
    if all.out.is_empty()
        && let Some((rel, why)) = bad.first()
    {
        let place = match why {
            JsonRefusal::TooDeep { .. } => return Err(Refusal::Json(why.clone()).into()),
            JsonRefusal::Invalid { line, column, .. } => Some((*line, *column)),
            _ => None,
        };
        let rel = (*rel).clone();
        return Err(Refusal::Fhir(FhirRefusal::NotJson { rel, place }).into());
    }
    for (rel, why) in bad {
        let words = match why {
            JsonRefusal::TooDeep { .. } => why.said(a.edition),
            _ => format!("{rel} isn't valid JSON and was skipped."),
        };
        told.push((rel.clone(), Some(words.clone())));
        warnings.push(Warning::Plain(words));
    }
    if left_out > 0 {
        warnings.push(not_finite_left_out(left_out));
    }
    Ok(Set {
        resources: all.out,
        mixed: false,
        warnings,
        took,
        told,
        by_ref: Index::default(),
    })
}

/// A resource with each status it says as a word or a concept: one given as a list or an object is its first word, one
/// that's neither is left out. Contained resources too.
fn plain_statuses(r: &mut Object) {
    let odd: Vec<(&str, String)> = ["status", "clinicalStatus", "verificationStatus"]
        .into_iter()
        .filter_map(|key| {
            let v = r.get(key)?;
            let plain =
                matches!(v, Value::Str(_)) || (key != "status" && matches!(v, Value::Object(_)));
            (!plain).then(|| (key, said(v)))
        })
        .collect();
    for (key, _) in &odd {
        r.remove(key);
    }
    for (key, word) in odd {
        if !word.is_empty() {
            r.insert(key, Value::Str(word));
        }
    }
    if let Some(Value::Array(contained)) = r.get_mut("contained") {
        for inside in contained {
            if let Value::Object(inside) = inside {
                plain_statuses(inside);
            }
        }
    }
}

/// Every resource of the upload, each record once, ready to be looked up
pub fn load(files: &Files, a: &Ask, b: &mut Budget) -> Result<Set, Stop> {
    let mut set = read(files, a, b)?;
    let shape = |why| Stop::from(Refusal::Fhir(why));
    if set.resources.is_empty() {
        return Err(shape(FhirRefusal::NoRecords));
    }
    let mut servers: Option<String> = None;
    for r in &mut set.resources {
        plain_statuses(&mut r.value);
        let server = r.server().map_err(shape)?;
        if !server.is_empty() {
            set.mixed |= *servers.get_or_insert_with(|| server.clone()) != server;
        }
    }
    let resources = std::mem::take(&mut set.resources);
    set.resources = latest(resources, set.mixed, b)?;
    set.by_ref = Index::new(&set.resources, b)?;
    Ok(set)
}
