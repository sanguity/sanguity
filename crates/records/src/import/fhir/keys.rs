//! A resource's source key: what a record is known by from one import to the next

use std::borrow::Cow;

use pycompat::json::{Object, Value, py_str};

use super::FhirRefusal;
use super::load::Resource;
use super::value::{at, each, is_true, iso, object, text_of, value};
use crate::keys::source::{Field, fhir_id, fhir_identifier_id, hash_a};

/// The times a resource is told apart by, the first it gives as a text; the order is part of the keys
pub(super) const HASH_TIME: [&str; 18] = [
    "effectiveDateTime",
    "effectiveInstant",
    "issued",
    "authoredOn",
    "dateWritten",
    "dateAsserted",
    "onsetDateTime",
    "recordedDate",
    "dateRecorded",
    "date",
    "created",
    "indexed",
    "occurrenceDateTime",
    "performedDateTime",
    "whenHandedOver",
    "whenPrepared",
    "start",
    "started",
];
/// The periods whose start stands for a time that no field above gives
pub(super) const PERIODS: [&str; 3] = ["effectivePeriod", "period", "onsetPeriod"];
const HASH_CODE: [&str; 5] = [
    "code",
    "medicationCodeableConcept",
    "type",
    "vaccineCode",
    "procedureCode",
];

/// Each coding of a concept that has a code, as "system|code", in order
pub(super) fn coding_keys(cc: &Value) -> Result<Vec<String>, FhirRefusal> {
    let Value::Object(o) = cc else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for coding in each(o.get("coding"))? {
        let coding = object(coding)?;
        if let Some(code) = at(coding, "code") {
            let system = at(coding, "system").map_or_else(String::new, py_str);
            out.push(format!("{system}|{}", py_str(code)));
        }
    }
    out.sort_unstable();
    Ok(out)
}

/// The key of the first identifier that has a value
fn identifier(o: &Object, kind: &str) -> Result<Option<String>, FhirRefusal> {
    let given = match at(o, "identifier") {
        Some(Value::Array(items)) => items.as_slice(),
        // Python goes over a text's letters or an object's keys, none of which is an identifier, and over no number
        Some(Value::Str(_) | Value::Object(_)) | None => &[],
        Some(_) => return Err(FhirRefusal::Shape),
    };
    Ok(given.iter().find_map(|ident| {
        let Value::Object(ident) = ident else {
            return None;
        };
        let part = |name| ident.get(name).unwrap_or(&Value::Null);
        fhir_identifier_id(kind, part("system"), part("value"))
    }))
}

fn when(o: &Object, seen: &mut Vec<String>) -> String {
    let own = HASH_TIME.iter().find_map(|key| match o.get(key) {
        Some(v @ Value::Str(_)) => Some(v),
        _ => None,
    });
    let given = own.filter(|v| is_true(v)).or_else(|| {
        let period = PERIODS.iter().find_map(|key| match o.get(key) {
            Some(Value::Object(period)) => Some(period),
            _ => None,
        });
        period.and_then(|period| period.get("start"))
    });
    let Some(given) = given else {
        return String::new();
    };
    match iso(given, seen) {
        Some(at) => at,
        None if is_true(given) => py_str(given),
        None => String::new(),
    }
}

/// What the resource is about: its codings, else its text, which 0.4.2 fails on where it is no text
fn code(o: &Object) -> Result<Option<Cow<'_, Value>>, FhirRefusal> {
    let Some(concept) = HASH_CODE.iter().find_map(|key| at(o, key)) else {
        return Ok(None);
    };
    let keys = coding_keys(concept)?;
    if !keys.is_empty() {
        return Ok(Some(Cow::Owned(Value::Str(keys.join(",")))));
    }
    Ok(Some(Cow::Borrowed(text_of(concept)?)))
}

/// "fhir:<type>/<id>", then an identifier, then a hash of the fields that tell one resource from another. With `mixed`,
/// resources from more than one server, the server is part of a key made from an id.
pub fn resource_key(
    r: &Resource,
    mixed: bool,
    seen: &mut Vec<String>,
) -> Result<String, FhirRefusal> {
    key_of(&r.value, || r.server(), mixed, seen)
}

/// [`resource_key`] of a record and what gives its server
pub(super) fn key_of(
    o: &Object,
    server: impl FnOnce() -> Result<String, FhirRefusal>,
    mixed: bool,
    seen: &mut Vec<String>,
) -> Result<String, FhirRefusal> {
    // "" for none, which the key rules take as `Resource`
    let kind = at(o, "resourceType").map_or_else(String::new, py_str);
    if let Some(id) = at(o, "id") {
        let server = if mixed { server()? } else { String::new() };
        if let Some(key) = fhir_id(&server, &kind, id) {
            return Ok(key);
        }
    }
    if let Some(key) = identifier(o, &kind)? {
        return Ok(key);
    }
    // what 0.4.2 fails on before a date is read, then the date, then the rest
    let code = code(o)?;
    let when = when(o, seen);
    let code = match code.as_deref() {
        Some(Value::Str(code)) => code.clone(),
        Some(_) => return Err(FhirRefusal::Shape),
        None => String::new(),
    };
    let observed = matches!(o.get("resourceType"), Some(Value::Str(k)) if k == "Observation");
    let reported = if observed {
        py_str(&value(o)?.reported)
    } else {
        String::new()
    };
    let kind = if kind.is_empty() { "Resource" } else { &kind };
    let fields = [kind, &when, &code, &reported].map(Field::Text);
    Ok(hash_a("fhir", &fields))
}
