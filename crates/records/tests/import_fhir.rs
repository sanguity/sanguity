//! FHIR: what an upload is, its resources loaded and each once, their source keys, their values and what their
//! references name. Held to 0.4.2's by the table fhir_ground, and by hand where a case is best read.

use std::sync::Arc;
use std::time::{Duration, Instant};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::float_repr;
use pycompat::json::{self, More, NonFinite, Object, Options, Style, Value, py_str};
use pycompat::number::format_fixed;
use records::Edition;
use records::import::fhir::keys::resource_key;
use records::import::fhir::load::{Hit, Resource, Set, detect, load};
use records::import::fhir::value::{cap, codes, iso, status_of, value};
use records::import::fhir::{FhirRefusal, IMPORTER};
use records::import::{Ask, Budget, Files, Limits, Open, OpenError, Refusal, Stop, Warning};
use records::labs::number::Number;

const NOW: DateTime = DateTime {
    date: Date {
        year: 2026,
        month: 3,
        day: 1,
    },
    hour: 8,
    minute: 30,
    second: 0,
    micro: 0,
    offset: Some(Offset(3600, 0)),
};

const TABLE: &str = include_str!("data/fhir_ground.tsv");

struct Held(Vec<u8>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files(given: &[(&str, &[u8])]) -> Files {
    Files::new(
        given
            .iter()
            .map(|(name, bytes)| {
                let held: Arc<dyn Open> = Arc::new(Held(bytes.to_vec()));
                ((*name).to_owned(), held)
            })
            .collect(),
    )
}

fn ask() -> Ask {
    Ask::new(Edition::Server, NOW)
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn loaded(given: &[(&str, &str)]) -> Result<Set, Stop> {
    let given: Vec<(&str, &[u8])> = given.iter().map(|(n, t)| (*n, t.as_bytes())).collect();
    load(&files(&given), &ask(), &mut budget())
}

fn json_value(text: &str) -> Value {
    let options = Options {
        max_depth: 200,
        keep_decimals: true,
    };
    // numbers no browser reads are left out, as the files are read
    let more = More {
        non_finite: NonFinite::LeaveOut,
        charge: None,
    };
    json::read_with(text, &options, more).map_or(Value::Null, |read| read.value)
}

fn object(text: &str) -> Object {
    match json_value(text) {
        Value::Object(object) => object,
        _ => Object::new(),
    }
}

fn resource(text: &str) -> Resource {
    Resource::new(object(text), Arc::new("a.json".to_owned()))
}

fn key(text: &str) -> String {
    resource_key(&resource(text), false, &mut Vec::new())
        .ok()
        .unwrap_or_default()
}

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn list(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

fn map(entries: Vec<(&str, Value)>) -> Value {
    let mut object = Object::new();
    for (k, v) in entries {
        object.insert(k.to_owned(), v);
    }
    Value::Object(object)
}

fn written(v: &Value) -> String {
    json::write(
        v,
        Style {
            ascii: true,
            sort_keys: true,
            compact: false,
        },
    )
}

fn strings(v: &[String]) -> Value {
    list(v.iter().map(text))
}

fn shape() -> Value {
    text("shape")
}

/// A result's number as the table writes it
fn number(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(Number { value, whole: true }) if value.abs() >= 9_007_199_254_740_992.0 => {
            text("past 2^53")
        }
        Some(Number { value, whole: true }) => text(format!("i{}", format_fixed(value, 0))),
        Some(Number { value, .. }) => text(format!("f{}", float_repr(value))),
    }
}

fn value_said(o: &Object) -> Value {
    let Ok(amount) = value(o) else {
        return shape();
    };
    let x = match amount.other {
        Some(Value::Bool(b)) => list([text("bool"), Value::Bool(*b)]),
        Some(other) => list([text("other"), text(py_str(other))]),
        None => number(amount.number),
    };
    list([x, text(py_str(&amount.reported)), text(py_str(amount.unit))])
}

/// Every object with a "reference" in a value, by its keys' order
fn referred<'a>(v: &'a Value, found: &mut Vec<&'a Value>) {
    match v {
        Value::Object(o) => {
            if o.contains_key("reference") {
                found.push(v);
            }
            let mut keys: Vec<&str> = o.keys().map(|k| k.as_str()).collect();
            keys.sort_unstable();
            for k in keys {
                if let Some(inside) = o.get(k) {
                    referred(inside, found);
                }
            }
        }
        Value::Array(items) => items.iter().for_each(|x| referred(x, found)),
        _ => {}
    }
}

/// [resourceType, id] of what is found, and the name shown
fn found_said(
    set: &Set,
    reference: &Value,
    owner: Hit<'_>,
    b: &mut Budget,
) -> Result<(Value, Value), ()> {
    let hit = set.get(reference, Some(owner)).map_err(|_| ())?;
    let hit = hit
        .and_then(|hit| set.object(hit))
        .map_or(Value::Null, |hit| {
            let said = |k| text(py_str(hit.get(k).unwrap_or(&Value::Null)));
            list([said("resourceType"), said("id")])
        });
    let name = set.name(reference, Some(owner), b).map_err(|_| ())?;
    Ok((hit, text(py_str(&name))))
}

/// Every reference inside an object, by its keys' order
fn references(o: &Object) -> Vec<&Value> {
    let mut keys: Vec<&str> = o.keys().map(|k| k.as_str()).collect();
    keys.sort_unstable();
    let mut found = Vec::new();
    for k in keys {
        if let Some(inside) = o.get(k) {
            referred(inside, &mut found);
        }
    }
    found
}

fn probes(set: &Set, at: usize, r: &Resource, seen: &mut Vec<String>, b: &mut Budget) -> Value {
    if r.value.contains_key("reference") {
        return text("a resource that is a reference isn't made");
    }
    let found = references(&r.value).into_iter().map(|reference| {
        let owner = Hit::Listed(at);
        let Ok((hit, name)) = found_said(set, reference, owner, b) else {
            return shape();
        };
        let Ok(Some(found)) = set.get(reference, Some(owner)) else {
            return list([hit, name]);
        };
        let key = set.key(found, set.mixed, seen).map_or_else(|_| shape(), text);
        let inside = set.object(found).map(references).unwrap_or_default();
        let local = inside.into_iter().filter(|x| {
            matches!(x, Value::Object(o) if matches!(o.get("reference"), Some(Value::Str(s)) if s.starts_with('#')))
        });
        let local = local.map(|x| {
            found_said(set, x, found, b).map_or_else(|()| shape(), |(hit, name)| list([hit, name]))
        });
        list([hit, name, key, list(local)])
    });
    list(found)
}

fn upload_said(given: &[(&str, &[u8])]) -> Value {
    let mut b = budget();
    let set = match load(&files(given), &ask(), &mut b) {
        Ok(set) => set,
        Err(Stop::Refused(Refusal::Fhir(FhirRefusal::Shape))) => return shape(),
        Err(Stop::Refused(Refusal::Fhir(FhirRefusal::NoRecords))) => {
            return map(vec![("error", text("none"))]);
        }
        Err(Stop::Refused(refusal)) => {
            return map(vec![("error", text(refusal.said(Edition::Server)))]);
        }
        Err(Stop::Unreadable) => return text("unreadable"),
    };
    // the dates noted as the keys are made
    let mut impossible = Vec::new();
    let resources: Vec<Value> = set
        .resources
        .iter()
        .enumerate()
        .map(|(at, r)| {
            let key = resource_key(r, set.mixed, &mut impossible).map_or_else(|_| shape(), text);
            list([
                text(r.file.as_str()),
                key,
                r.server().map_or_else(|_| shape(), text),
                r.version().map_or_else(|_| shape(), Value::Object),
                text(py_str(r.value.get("status").unwrap_or(&Value::Null))),
                value_said(&r.value),
                probes(&set, at, r, &mut impossible, &mut b),
            ])
        })
        .collect();
    let warnings = list(set.warnings.iter().map(|w| match w {
        Warning::Plain(said) => text(said),
        _ => text("another kind of warning"),
    }));
    let mut took = set.took.clone();
    took.sort();
    let mut told = set.told.clone();
    told.sort();
    impossible.sort();
    impossible.dedup();
    map(vec![
        ("resources", list(resources)),
        ("mixed", Value::Bool(set.mixed)),
        ("warnings", warnings),
        ("took", strings(&took)),
        (
            "told",
            list(
                told.into_iter()
                    .map(|(rel, said)| list([text(rel), said.map_or(Value::Null, text)])),
            ),
        ),
        ("impossible", strings(&impossible)),
    ])
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn str_of(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

/// [name, text] pairs as files; the text's characters as bytes where `latin` is set
fn given(v: &Value, latin: bool) -> Vec<(String, Vec<u8>)> {
    items(v)
        .iter()
        .map(|file| {
            let name = items(file).first().map_or("", str_of).to_owned();
            let text = items(file).get(1).map_or("", str_of);
            let bytes = if latin {
                text.chars()
                    .map(|c| u8::try_from(c).unwrap_or(b'?'))
                    .collect()
            } else {
                text.as_bytes().to_vec()
            };
            (name, bytes)
        })
        .collect()
}

fn borrowed(given: &[(String, Vec<u8>)]) -> Vec<(&str, &[u8])> {
    given
        .iter()
        .map(|(n, b)| (n.as_str(), b.as_slice()))
        .collect()
}

fn item(v: &Value, at: usize) -> &Value {
    items(v).get(at).unwrap_or(&Value::Null)
}

fn rows(name: &str) -> impl Iterator<Item = (Value, Value)> {
    TABLE.lines().filter_map(move |line| {
        let mut parts = line.split('\t');
        let (function, args, said) = (parts.next()?, parts.next()?, parts.next()?);
        (function == name).then(|| (json_value(args), json_value(said)))
    })
}

fn the_same(name: &str, answer: impl Fn(&Value) -> Value) {
    let mut wrong = Vec::new();
    let mut n = 0;
    for (args, expected) in rows(name) {
        n += 1;
        let (got, expected) = (written(&answer(&args)), written(&expected));
        if got != expected {
            wrong.push(format!("{}\n   is {got}\n  for {expected}", written(&args)));
        }
    }
    assert!(n > 12, "{name}: {n} rows");
    let first: Vec<&String> = wrong.iter().take(5).collect();
    assert!(
        wrong.is_empty(),
        "{name}: {} of {n}: {first:#?}",
        wrong.len()
    );
}

#[test]
fn dates_match() {
    the_same("iso", |args| {
        let mut seen = Vec::new();
        let said = iso(&items(args)[0], &mut seen).map_or(Value::Null, text);
        list([said, strings(&seen)])
    });
}

#[test]
fn capitals_codes_and_statuses_match() {
    the_same("cap", |args| text(cap(str_of(item(args, 0)))));
    the_same("codes", |args| {
        let concept = json_value(str_of(item(args, 0)));
        let system = match item(args, 1) {
            Value::Str(system) => Some(system.as_str()),
            _ => None,
        };
        codes(&concept, system).map_or_else(
            |_| shape(),
            |codes| list(codes.into_iter().map(|c| text(py_str(c)))),
        )
    });
    the_same("status_of", |args| {
        status_of(&json_value(str_of(item(args, 0)))).map_or_else(|_| shape(), text)
    });
}

#[test]
fn values_match() {
    the_same("value", |args| value_said(&object(str_of(&items(args)[0]))));
}

#[test]
fn keys_match() {
    the_same("key", |args| {
        let r = resource(str_of(&items(args)[0]));
        let mixed = items(args)[1] == Value::Bool(true);
        let mut seen = Vec::new();
        let said = resource_key(&r, mixed, &mut seen).map_or_else(|_| shape(), text);
        list([said, strings(&seen)])
    });
}

#[test]
fn detection_matches() {
    the_same("detect", |args| {
        let given = given(&items(args)[0], true);
        Value::Float(detect(&files(&borrowed(&given)), &ask(), &mut budget()).unwrap())
    });
}

#[test]
fn uploads_load_the_same() {
    the_same("upload", |args| {
        upload_said(&borrowed(&given(&items(args)[0], false)))
    });
}

#[test]
fn shapes_and_versions_are_told() {
    let score = |given: &[(&str, &[u8])]| (IMPORTER.detect)(&files(given), &ask(), &mut budget());
    let bundle: &[u8] = br#"{"resourceType": "Bundle", "type": "collection"}"#;
    assert_eq!(score(&[("a.json", bundle)]), Ok(0.95));
    // DSTU2's, STU3's and R4's resources alike
    for kind in ["MedicationOrder", "Observation", "FamilyMemberHistory"] {
        let one = format!(r#"{{"resourceType": "{kind}"}}"#);
        assert_eq!(score(&[("a.json", one.as_bytes())]), Ok(0.9), "{kind}");
        assert_eq!(score(&[("a.ndjson", one.as_bytes())]), Ok(0.95), "{kind}");
    }
    assert_eq!(
        score(&[("a.json", br#"{"resourceType": "Made"}"#)]),
        Ok(0.6)
    );
    assert_eq!(score(&[("a.json", br#"{"events": []}"#)]), Ok(0.0));
    assert_eq!(score(&[("a.txt", bundle)]), Ok(0.0));

    // the first 64 KB of a file alone
    let far = |at: usize| format!("{{{}\"resourceType\": \"Bundle\"}}", " ".repeat(at));
    assert_eq!(score(&[("a.json", far(65_000).as_bytes())]), Ok(0.95));
    assert_eq!(score(&[("a.json", far(66_000).as_bytes())]), Ok(0.0));

    // the first 25 files by name alone
    let names: Vec<String> = (0..26).map(|i| format!("{i:02}.json")).collect();
    let many = |at: usize| -> Vec<(&str, &[u8])> {
        let file = |(i, n)| (String::as_str(n), if i == at { bundle } else { b"{}" });
        names.iter().enumerate().map(file).collect()
    };
    assert_eq!(score(&many(24)), Ok(0.494));
    assert_eq!(score(&many(25)), Ok(0.0));
}

/// A file that is there and can't be read
struct Shut;

impl Open for Shut {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn an_unreadable_file_stops_the_phone_and_is_passed_over_by_the_server() {
    let shut: Arc<dyn Open> = Arc::new(Shut);
    let bundle: Arc<dyn Open> = Arc::new(Held(br#"{"resourceType": "Bundle"}"#.to_vec()));
    let given = Files::new(vec![
        ("a.json".to_owned(), shut),
        ("b.json".to_owned(), bundle),
    ]);
    assert_eq!(detect(&given, &ask(), &mut budget()), Ok(0.95));
    let phone = Ask::new(Edition::Phone, NOW);
    assert_eq!(detect(&given, &phone, &mut budget()), Err(Stop::Unreadable));
    let read = load(&given, &ask(), &mut budget()).err();
    assert_eq!(read, Some(Stop::Unreadable));
}

#[test]
fn the_files_own_digits() {
    let observation = |value: &str| {
        format!(
            r#"{{"resourceType": "Observation", "effectiveDateTime": "2026-03-01", "code": {{"text": "Made up"}},
                "valueQuantity": {{"value": {value}, "unit": "mg/dL"}}}}"#
        )
    };
    for (written_as, expected) in [
        ("7.10", "fhir:h:f6293ce0f4497076"),
        ("7.1", "fhir:h:77a64d63f5ceb7c4"),
        ("7", "fhir:h:ab857e8d8cad0d4e"),
    ] {
        let o = object(&observation(written_as));
        let amount = value(&o).ok().unwrap();
        assert_eq!(py_str(&amount.reported), written_as);
        assert_eq!(key(&observation(written_as)), expected);
    }
    // an id is keyed as the number it is
    assert_eq!(
        key(r#"{"resourceType": "Observation", "id": 7.10}"#),
        "fhir:Observation/7.1"
    );
    // a number no float holds is left out, and said
    let past = observation("1e99999999999999999999");
    let set = loaded(&[("a.json", &past)]).ok().unwrap();
    assert_eq!(
        set.warnings,
        [Warning::Plain(
            "Left out 1 number too large to keep or not a number at all (such as Infinity or NaN)."
                .to_owned()
        )]
    );
    let amount = value(&set.resources[0].value).ok().unwrap();
    assert_eq!(py_str(&amount.reported), "");
}

#[test]
fn broken_ndjson_line_is_named() {
    let lines = "{\"resourceType\": \"Patient\", \"id\": \"1\"}\n{oops\nmore\n";
    let set = loaded(&[("p.ndjson", lines), ("q.jsonl", "{oops\n")])
        .ok()
        .unwrap();
    let two = "p.ndjson: skipped 2 lines that weren't valid JSON.";
    let one = "q.jsonl: skipped 1 line that weren't valid JSON.";
    assert_eq!(
        set.warnings,
        [two, one].map(|w| Warning::Plain(w.to_owned()))
    );
    assert_eq!(set.took, ["p.ndjson"]);
    assert_eq!(set.told, [("q.jsonl".to_owned(), Some(one.to_owned()))]);
}

#[test]
fn a_refusal_names_the_file_and_the_place() {
    let stop = loaded(&[("a.json", "{\n\"x\" 1}")]).err().unwrap();
    let Stop::Refused(refusal) = stop else {
        panic!("not a refusal")
    };
    assert_eq!(
        refusal.said(Edition::Server),
        "a.json couldn't be read: it isn't valid JSON (line 2, column 5). The file may be cut off or damaged; try \
         downloading the export again."
    );
    // neither says what the file holds
    let odd = r#"{"resourceType": "Observation", "meta": "Made Up Name"}"#;
    let stop = loaded(&[("a.json", odd)]).err().unwrap();
    assert!(!format!("{stop:?}").contains("Made Up"));
    assert_eq!(stop, Stop::Refused(Refusal::Fhir(FhirRefusal::Shape)));
}

fn to(reference: &str) -> Value {
    map(vec![("reference", text(reference))])
}

fn named(set: &Set, reference: &str, owner: usize) -> String {
    let reference = to(reference);
    set.name(&reference, Some(Hit::Listed(owner)), &mut budget())
        .map(|name| py_str(&name))
        .unwrap_or_default()
}

#[test]
fn references_across_files() {
    let bundle = r#"{"resourceType": "Bundle", "entry": [
        {"fullUrl": "urn:uuid:made-up", "resource": {"resourceType": "Practitioner", "name": [{"family": "Example",
            "given": ["Ada"], "prefix": ["Dr"]}]}},
        {"fullUrl": "http://one.example/fhir/Organization/9", "resource": {"resourceType": "Organization",
            "name": "Made-up Clinic"}}]}"#;
    let lines = r#"{"resourceType": "Medication", "id": "m", "code": {"text": "Made-up tablets"}}
{"resourceType": "Observation", "id": "o"}"#;
    let set = loaded(&[("b.ndjson", lines), ("a.json", bundle)])
        .ok()
        .unwrap();
    // files by name, resources as they come
    let from: Vec<&str> = set.resources.iter().map(|r| r.file.as_str()).collect();
    assert_eq!(from, ["a.json", "a.json", "b.ndjson", "b.ndjson"]);
    assert_eq!(named(&set, "urn:uuid:made-up", 3), "Dr Ada Example");
    assert_eq!(named(&set, "Organization/9", 3), "Made-up Clinic");
    assert_eq!(
        named(&set, "http://two.example/Medication/m/_history/2", 3),
        "Made-up tablets"
    );
    assert_eq!(named(&set, "Medication/none", 3), "");
}

#[test]
fn contained_resources() {
    let with = r##"{"resourceType": "MedicationRequest", "contained": [
        {"resourceType": "Medication", "id": "a", "code": {"text": "Made-up drops"}}, 5]}"##;
    let set = loaded(&[("a.json", with)]).ok().unwrap();
    assert_eq!(named(&set, "#a", 0), "Made-up drops");
    // what stands after one found isn't looked at, and one looked for past it can't be
    let lost = to("#b");
    assert!(set.get(&lost, Some(Hit::Listed(0))).err() == Some(FhirRefusal::Shape));
    let none = set.get(&lost, None).map(|hit| hit.is_some());
    assert!(none == Ok(false));
}

/// A report from one server holding an observation that holds a medication, and a member from another, the two known
/// from their full URLs alone
const TWO_SERVERS: &str = r##"{"resourceType": "Bundle", "entry": [
    {"fullUrl": "http://one.example/fhir/DiagnosticReport/r", "resource": {"resourceType": "DiagnosticReport",
        "id": "r", "result": [{"reference": "#o"}, {"reference": "Observation/9"}], "contained": [
            {"resourceType": "Observation", "id": "o", "contained": [
                {"resourceType": "Medication", "id": "inner", "code": {"text": "Made-up drops"}}]},
            {"resourceType": "Medication", "id": "outer", "code": {"text": "Made-up tablets"}}]}},
    {"fullUrl": "http://two.example/fhir/Observation/9", "resource": {"resourceType": "Observation", "id": "9"}}]}"##;

#[test]
fn a_found_record_is_told_and_keyed() {
    let set = loaded(&[("a.json", TWO_SERVERS)]).ok().unwrap();
    assert!(set.mixed);
    let report = Hit::Listed(0);
    let get = |reference: &str, owner| set.get(&to(reference), owner).ok().flatten();
    let key = |hit: Option<Hit<'_>>| {
        set.key(hit.unwrap(), set.mixed, &mut Vec::new())
            .ok()
            .unwrap()
    };

    // a member of the upload is the listed record itself, and its server is its full URL's
    let member = get("Observation/9", Some(report));
    assert!(member == Some(Hit::Listed(1)));
    assert_eq!(key(member), "fhir:http://two.example/fhir|Observation/9");
    let listed = set.resource(member.unwrap()).unwrap();
    assert_eq!(listed.server().ok().unwrap(), "http://two.example/fhir");

    // a contained one is keyed as it stands alone: nothing of its holder's server
    let held = get("#o", Some(report));
    assert!(matches!(held, Some(Hit::Contained(_))));
    assert_eq!(key(held), "fhir:Observation/o");
    assert!(set.resource(held.unwrap()).is_none());
    // it is one record however often it is found, and no other
    assert!(get("#o", Some(report)) == held);
    assert!(held != member && held != Some(report) && held != get("#outer", Some(report)));

    // from a listed record and from a contained one, "#id" is looked up in that record's own contained
    assert!(get("#inner", Some(report)).is_none());
    assert!(get("#outer", held).is_none());
    assert_eq!(key(get("#inner", held)), "fhir:Medication/inner");
    let name = |reference: &str, owner| {
        let name = set.name(&to(reference), owner, &mut budget()).ok();
        name.map(|name| py_str(&name))
    };
    assert_eq!(name("#inner", held).as_deref(), Some("Made-up drops"));
    assert_eq!(
        name("#outer", Some(report)).as_deref(),
        Some("Made-up tablets")
    );
    // any other reference is looked up in the upload, whoever holds it
    assert!(get("Observation/9", held) == member);
}

#[test]
fn a_million_references_are_linear() {
    let began = Instant::now();
    let contained: Vec<String> = (0..20_000)
        .map(|i| format!(r#"{{"resourceType": "Organization", "id": "c{i}"}}"#))
        .collect();
    // a run of letters a megabyte long, and a reference that is nearly a history's
    let letters = "a".repeat(1 << 20);
    let history = "A/b/_history/".repeat(8_000);
    let owner = format!(
        r#"{{"resourceType": "Encounter", "id": "1", "contained": [{}]}}"#,
        contained.join(",")
    );
    let long = format!(
        r#"{{"resourceType": "Bundle", "entry": [{{"fullUrl": "{letters}", "resource": {owner}}}]}}"#
    );
    let set = loaded(&[("a.json", &long)]).ok().unwrap();
    let hit = |reference: &str| {
        set.get(&to(reference), Some(Hit::Listed(0)))
            .ok()
            .flatten()
            .is_some()
    };
    for i in 0..1_000_000_u32 {
        assert!(hit(if i % 2 == 0 {
            "#c19999"
        } else {
            "x/Encounter/1"
        }));
    }
    assert!(!hit(&letters.replace('a', "b")));
    assert!(!hit(&format!("{history}\n/")));
    assert!(began.elapsed() < Duration::from_secs(60));
}

#[test]
fn many_records_of_one_id_stop_at_the_limit() {
    // each unlike the others, so each is held against all before it
    let entries: Vec<String> = (0..2_000)
        .map(|i| format!(r#"{{"resource": {{"resourceType": "Condition", "id": "1", "code": {{"text": "{i}"}}}}}}"#))
        .collect();
    let bundle = format!(
        r#"{{"resourceType": "Bundle", "entry": [{}]}}"#,
        entries.join(",")
    );
    let given: &[(&str, &[u8])] = &[("a.json", bundle.as_bytes())];
    let few = Limits {
        cells: 100_000,
        ..Limits::default()
    };
    let stop = load(&files(given), &ask(), &mut Budget::new(few)).err();
    assert_eq!(stop, Some(Stop::Refused(Refusal::OverLimit)));
    assert_eq!(
        loaded(&[("a.json", &bundle)]).ok().unwrap().resources.len(),
        2_000
    );
}

#[test]
fn long_codes_are_counted_as_they_are_compared() {
    // 300 records of one text, each with a code of 64 KB of its own: 45,000 pairs of about 1,000 cells
    let long = "x".repeat(64 * 1024);
    let entries: Vec<String> = (0..300)
        .map(|i| {
            format!(
                r#"{{"resource": {{"resourceType": "Condition", "id": "1",
                    "code": {{"text": "a", "coding": [{{"code": "{long}{i}"}}]}}}}}}"#
            )
        })
        .collect();
    let bundle = format!(
        r#"{{"resourceType": "Bundle", "entry": [{}]}}"#,
        entries.join(",")
    );
    let given: &[(&str, &[u8])] = &[("a.json", bundle.as_bytes())];
    let limits = Limits {
        cells: 10_000_000,
        ..Limits::default()
    };
    let stop = load(&files(given), &ask(), &mut Budget::new(limits)).err();
    assert_eq!(stop, Some(Stop::Refused(Refusal::OverLimit)));
}
