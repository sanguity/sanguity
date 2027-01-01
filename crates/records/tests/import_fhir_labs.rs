//! FHIR lab results, reports, documents, weights and home readings. Held to 0.4.2's by the table fhir_labs, and by
//! hand where a case is best read.

use std::sync::Arc;
use std::time::{Duration, Instant};

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Object, Options, Style, Value};
use records::Edition;
use records::import::fhir::{FhirRefusal, IMPORTER};
use records::import::{
    Ask, Budget, Data, Files, Limits, Open, OpenError, Read, Refusal, Stop, Warning,
};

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

const TABLE: &str = include_str!("data/fhir_labs.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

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

fn parse_with(given: &[(&str, &[u8])], b: &mut Budget) -> Result<Read, Stop> {
    (IMPORTER.parse)(&files(given), &Ask::new(Edition::Server, NOW), b)
}

fn parse(given: &[(&str, &str)]) -> Result<Read, Stop> {
    let given: Vec<(&str, &[u8])> = given.iter().map(|(n, t)| (*n, t.as_bytes())).collect();
    parse_with(&given, &mut Budget::new(Limits::default()))
}

fn json_value(text: &str) -> Value {
    let options = Options {
        max_depth: 200,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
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

fn warned(w: &Warning) -> &str {
    match w {
        Warning::Plain(s) | Warning::Check(s) => s,
        Warning::NotRead { text, .. } | Warning::LeftOut { text, .. } => text,
    }
}

/// What a parse gives, as the table writes it
fn said(read: Result<Read, Stop>) -> Value {
    let read = match read {
        Ok(read) => read,
        Err(Stop::Refused(Refusal::Fhir(FhirRefusal::Shape))) => return text("shape"),
        Err(Stop::Refused(refusal)) => {
            return map(vec![("error", text(refusal.said(Edition::Server)))]);
        }
        Err(Stop::Unreadable) => return text("unreadable"),
    };
    let Data::Value(data) = read.data else {
        return text("not a value");
    };
    let withdrawn = read.withdrawn.into_iter().map(|w| {
        let mut fields = vec![
            ("key", text(w.key)),
            ("what", list(w.what.into_iter().map(text))),
        ];
        fields.extend(w.server.map(|s| ("server", text(s))));
        fields.extend(w.at.map(|s| ("at", text(s))));
        map(fields)
    });
    let mut took = read.took;
    took.sort();
    let whose = read
        .notes
        .whose
        .into_iter()
        .map(|p| list([text(p.name), text(p.born)]));
    map(vec![
        ("data", data),
        (
            "warnings",
            list(read.warnings.iter().map(|w| text(warned(w)))),
        ),
        ("withdrawn", list(withdrawn)),
        (
            "waves",
            list(read.waves.iter().map(records::watch::ecg::Wave::to_value)),
        ),
        ("took", list(took.into_iter().map(text))),
        ("unsure", list(read.notes.unsure.into_iter().map(text))),
        ("whose", list(whose)),
    ])
}

/// The files of a row's upload
fn upload(given: &Value) -> Vec<(String, String)> {
    let Value::Array(files) = given else {
        return Vec::new();
    };
    files
        .iter()
        .filter_map(|file| match file {
            Value::Array(pair) => match pair.as_slice() {
                [Value::Str(name), Value::Str(text)] => Some((name.clone(), text.clone())),
                _ => None,
            },
            _ => None,
        })
        .collect()
}

/// The rows of a name whose upload parses otherwise than the table says, and how many rows there are
fn unlike(wanted: &str, at: usize) -> (usize, Vec<String>) {
    let mut rows = 0;
    let mut unlike = Vec::new();
    for line in TABLE.lines() {
        let mut parts = line.splitn(3, '\t');
        let (Some(name), Some(args), Some(expected)) = (parts.next(), parts.next(), parts.next())
        else {
            continue;
        };
        if name != wanted {
            continue;
        }
        rows += 1;
        let Value::Array(args) = json_value(args) else {
            continue;
        };
        let given = upload(args.get(at).unwrap_or(&Value::Null));
        let given: Vec<(&str, &str)> = given
            .iter()
            .map(|(n, t)| (n.as_str(), t.as_str()))
            .collect();
        let got = json::write(&said(parse(&given)), PYTHON);
        let expected = json::write(&json_value(expected), PYTHON);
        if got != expected {
            let from = got
                .bytes()
                .zip(expected.bytes())
                .take_while(|(a, b)| a == b)
                .count()
                .saturating_sub(120);
            let cut = |s: &str| {
                String::from_utf8_lossy(s.as_bytes().get(from..).unwrap_or_default())
                    .chars()
                    .take(400)
                    .collect::<String>()
            };
            unlike.push(format!(
                "row {rows}\n  got      {}\n  expected {}",
                cut(&got),
                cut(&expected)
            ));
        }
    }
    (rows, unlike)
}

fn held_to_the_table(name: &str, at: usize, least: usize) {
    let (rows, unlike) = unlike(name, at);
    assert!(rows >= least, "{rows} rows");
    assert!(
        unlike.is_empty(),
        "{} of {rows} unlike:\n{}",
        unlike.len(),
        unlike
            .iter()
            .take(5)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

#[test]
fn recorded_lab_parts() {
    held_to_the_table("recorded", 1, 6);
}

#[test]
fn made_uploads_parse_as_the_server_parses_them() {
    held_to_the_table("parse", 0, 490);
}

/// A Bundle of these resources
fn bundle(resources: &[String]) -> String {
    let entries: Vec<String> = resources
        .iter()
        .map(|r| format!("{{\"resource\": {r}}}"))
        .collect();
    format!(
        "{{\"resourceType\": \"Bundle\", \"entry\": [{}]}}",
        entries.join(", ")
    )
}

/// A laboratory's Observation of `code` with `more` fields
fn lab(id: &str, more: &str) -> String {
    format!(
        "{{\"resourceType\": \"Observation\", \"id\": \"{id}\", \"code\": {{\"text\": \"Made Up Marker\"}}, \
         \"category\": [{{\"coding\": [{{\"code\": \"laboratory\"}}]}}], \
         \"effectiveDateTime\": \"2026-03-02T08:00:00Z\"{more}}}"
    )
}

fn read_of(resources: &[String]) -> Option<Read> {
    parse(&[("a.json", &bundle(resources))]).ok()
}

fn field<'a>(v: &'a Value, path: &[&str]) -> &'a Value {
    path.iter().fold(v, |v, key| match v {
        Value::Object(o) => o.get(key).unwrap_or(&Value::Null),
        Value::Array(items) => key
            .parse::<usize>()
            .ok()
            .and_then(|at| items.get(at))
            .unwrap_or(&Value::Null),
        _ => &Value::Null,
    })
}

fn data_of(resources: &[String]) -> Value {
    match read_of(resources).map(|read| read.data) {
        Some(Data::Value(data)) => data,
        _ => Value::Null,
    }
}

fn length(v: &Value) -> usize {
    match v {
        Value::Array(items) => items.len(),
        _ => 0,
    }
}

fn written(v: &Value) -> String {
    json::write(v, PYTHON)
}

#[test]
fn sixty_text_results_are_all_kept() {
    let results: Vec<String> = (0..60)
        .map(|i| lab(&format!("{i}"), &format!(", \"valueString\": \"text {i}\"")))
        .collect();
    let data = data_of(&results);
    assert_eq!(length(field(&data, &["labs", "0", "txt"])), 60);
}

#[test]
fn a_corrected_result_replaces() {
    let value = |v: &str, status: &str| {
        lab(
            "1",
            &format!(
                ", \"status\": \"{status}\", \"valueQuantity\": {{\"value\": {v}, \"unit\": \"mg/dL\"}}"
            ),
        )
    };
    let data = data_of(&[value("5", "preliminary"), value("6", "corrected")]);
    let points = field(&data, &["labs", "0", "pts"]);
    assert_eq!(length(points), 1);
    assert_eq!(written(field(points, &["0", "1"])), "6");
}

#[test]
fn entered_in_error_is_withdrawn() {
    let one = |id: &str, status: &str| {
        lab(
            id,
            &format!(
                ", \"status\": \"{status}\", \"valueQuantity\": {{\"value\": 5, \"unit\": \"mg/dL\"}}"
            ),
        )
    };
    let Some(read) = read_of(&[one("1", "entered-in-error"), one("2", "final")]) else {
        panic!("not read");
    };
    let Data::Value(data) = &read.data else {
        panic!("no data");
    };
    assert_eq!(length(field(data, &["labs", "0", "pts"])), 1);
    assert_eq!(
        read.warnings.iter().map(warned).collect::<Vec<_>>(),
        ["Left out 1 result marked as cancelled, withdrawn or entered in error by the source."]
    );
    let back: Vec<(&str, &[String])> = read
        .withdrawn
        .iter()
        .map(|w| (w.key.as_str(), w.what.as_slice()))
        .collect();
    assert_eq!(
        back,
        [("fhir:Observation/1", &["Made Up Marker".to_owned()][..])]
    );
}

#[test]
fn two_units_are_two_series() {
    let of = |id: &str, unit: &str| {
        lab(
            id,
            &format!(", \"valueQuantity\": {{\"value\": 5, \"unit\": \"{unit}\"}}"),
        )
    };
    let data = data_of(&[of("1", "mg/dL"), of("2", "mmol/L")]);
    let labs = field(&data, &["labs"]);
    assert_eq!(length(labs), 2);
    let names: Vec<String> = ["0", "1"]
        .iter()
        .map(|at| written(field(labs, &[at, "name"])))
        .collect();
    assert_eq!(names, ["\"Made Up Marker\"", "\"Made Up Marker (mmol/L)\""]);
}

#[test]
fn home_readings() {
    let of = |id: &str, code: &str, more: &str| {
        format!(
            "{{\"resourceType\": \"Observation\", \"id\": \"{id}\", \
             \"code\": {{\"coding\": [{{\"system\": \"http://loinc.org\", \"code\": \"{code}\"}}]}}, \
             \"performer\": [{{\"reference\": \"Patient/0\"}}], \"effectiveDateTime\": \"2026-03-02T08:00:00Z\", \
             {more}}}"
        )
    };
    let pressure = |code: &str, value: u32| {
        format!(
            "{{\"code\": {{\"coding\": [{{\"system\": \"http://loinc.org\", \"code\": \"{code}\"}}]}}, \
             \"valueQuantity\": {{\"value\": {value}}}}}"
        )
    };
    let data = data_of(&[
        of(
            "1",
            "85354-9",
            &format!(
                "\"component\": [{}, {}]",
                pressure("8480-6", 120),
                pressure("8462-4", 80)
            ),
        ),
        of(
            "2",
            "8310-5",
            "\"valueQuantity\": {\"value\": 98.6, \"code\": \"[degF]\"}",
        ),
        of(
            "3",
            "2339-0",
            "\"valueQuantity\": {\"value\": 5.5, \"unit\": \"mmol/L\"}",
        ),
    ]);
    let watch = field(&data, &["watch"]);
    let row = |list: &str| written(field(watch, &[list, "0"]));
    assert_eq!(
        row("bp_readings"),
        "[\"2026-03-02T08:00:00+00:00\", 120, 80, null, null, \"Typed in\"]"
    );
    assert_eq!(
        row("temp_readings"),
        "[\"2026-03-02T08:00:00+00:00\", 37.0, null, \"Typed in\"]"
    );
    assert_eq!(
        row("glucose_readings"),
        "[\"2026-03-02T08:00:00+00:00\", 99.1, null, \"Typed in\", null]"
    );
    assert_eq!(length(field(&data, &["labs"])), 0);
}

/// A Bundle of one Observation of `parts` components and `reports` reports that each list it
fn listed_often(reports: usize, parts: usize) -> String {
    let component = "{\"code\": {\"text\": \"part\"}, \"valueString\": \"x\"}";
    let mut resources = vec![lab(
        "1",
        &format!(", \"component\": [{}]", vec![component; parts].join(", ")),
    )];
    resources.extend((0..reports).map(|i| {
        format!(
            "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"r{i}\", \
             \"result\": [{{\"reference\": \"Observation/1\"}}]}}"
        )
    }));
    bundle(&resources)
}

#[test]
fn one_result_listed_by_thousands_of_reports_stops_at_the_limit() {
    let given = listed_often(20_000, 2_000);
    let started = Instant::now();
    assert!(matches!(
        parse(&[("a.json", &given)]),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
    assert!(started.elapsed() < Duration::from_secs(120));
}

#[test]
fn what_is_kept_is_held() {
    // each result is a point, a row and the row's key
    let given = listed_often(200, 100);
    let mut budget = Budget::new(Limits {
        held_bytes: 4 * 1024 * 1024,
        ..Limits::default()
    });
    assert!(matches!(
        parse_with(&[("a.json", given.as_bytes())], &mut budget),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
}

#[test]
fn a_name_read_again_for_each_result_is_counted_each_time() {
    let long = "word ".repeat(40_000);
    let mut resources: Vec<String> = (0..500)
        .map(|i| {
            lab(
                &i.to_string(),
                ", \"valueQuantity\": {\"value\": 5, \"unit\": \"mg/dL\"}",
            )
        })
        .collect();
    let results: Vec<String> = (0..500)
        .map(|i| format!("{{\"reference\": \"Observation/{i}\"}}"))
        .collect();
    resources.push(format!(
        "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"r\", \"code\": {{\"text\": \"{long}\"}}, \
         \"result\": [{}]}}",
        results.join(", ")
    ));
    let given = bundle(&resources);
    let mut budget = Budget::new(Limits {
        cells: 3_000_000,
        ..Limits::default()
    });
    assert!(matches!(
        parse_with(&[("a.json", given.as_bytes())], &mut budget),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
}

/// A text that costs 10,000 cells each time it is read
fn long() -> String {
    "word ".repeat(32_000)
}

/// Two hundred of it
fn two_hundred(item: &str) -> String {
    vec![item; 200].join(", ")
}

fn stops_at_a_million_cells(resources: &[String]) {
    let given = bundle(resources);
    let mut budget = Budget::new(Limits {
        cells: 1_000_000,
        ..Limits::default()
    });
    assert!(matches!(
        parse_with(&[("a.json", given.as_bytes())], &mut budget),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
}

fn listing_it(more: &str) -> String {
    format!(
        "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"r\"{more}, \"result\": [{}]}}",
        two_hundred("{\"reference\": \"Observation/1\"}")
    )
}

#[test]
fn a_status_is_counted_each_time_its_result_is_listed() {
    let result = format!(
        "{{\"resourceType\": \"Observation\", \"id\": \"1\", \"status\": \"{}\"}}",
        long()
    );
    stops_at_a_million_cells(&[result, listing_it("")]);
}

#[test]
fn a_date_is_counted_each_time_it_is_read() {
    let result = format!(
        "{{\"resourceType\": \"Observation\", \"id\": \"1\", \"effectiveDateTime\": \"2026-02-30T{}\"}}",
        long()
    );
    stops_at_a_million_cells(&[result, listing_it("")]);
}

#[test]
fn a_documents_key_is_counted_for_each_of_its_contents() {
    stops_at_a_million_cells(&[format!(
        "{{\"resourceType\": \"DocumentReference\", \"id\": \"{}\", \"content\": [{}]}}",
        long(),
        two_hundred("{}")
    )]);
}

#[test]
fn a_reports_key_is_counted_for_each_of_its_forms() {
    stops_at_a_million_cells(&[format!(
        "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"{}\", \"issued\": \"2026-03-02\", \
         \"presentedForm\": [{}]}}",
        long(),
        two_hundred("{}")
    )]);
}

#[test]
fn an_organizations_name_is_counted_for_each_file_it_is_written_beside() {
    let organization = format!(
        "{{\"resourceType\": \"Organization\", \"id\": \"o\", \"name\": \"{}\"}}",
        long()
    );
    let document = format!(
        "{{\"resourceType\": \"DocumentReference\", \"id\": \"d\", \"date\": \"2026-03-02\", \
         \"custodian\": {{\"reference\": \"Organization/o\"}}, \"content\": [{}]}}",
        two_hundred("{\"attachment\": {\"url\": \"a.pdf\"}}")
    );
    stops_at_a_million_cells(&[organization, document]);
}

#[test]
fn a_reports_name_is_counted_for_each_vital_sign_under_it() {
    let component = "{\"code\": {\"coding\": [{\"system\": \"http://loinc.org\", \"code\": \"8480-6\"}]}, \
                     \"valueQuantity\": {\"value\": 120, \"unit\": \"mm[Hg]\"}}";
    let result = format!(
        "{{\"resourceType\": \"Observation\", \"id\": \"1\", \"effectiveDateTime\": \"2026-03-02\", \
         \"component\": [{}]}}",
        two_hundred(component)
    );
    let report = format!(
        "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"r\", \"code\": {{\"text\": \"{}\"}}, \
         \"result\": [{{\"reference\": \"Observation/1\"}}]}}",
        long()
    );
    stops_at_a_million_cells(&[result, report]);
}

#[test]
fn a_reports_date_is_counted_for_each_result_that_takes_it() {
    let results: Vec<String> = (0..200)
        .map(|i| format!("{{\"resourceType\": \"Observation\", \"id\": \"{i}\"}}"))
        .collect();
    let listed: Vec<String> = (0..200)
        .map(|i| format!("{{\"reference\": \"Observation/{i}\"}}"))
        .collect();
    let mut resources = results;
    resources.push(format!(
        "{{\"resourceType\": \"DiagnosticReport\", \"id\": \"r\", \"effectiveDateTime\": \"2026-03-02T08:00:00 {}\", \"result\": [{}]}}",
        long(),
        listed.join(", ")
    ));
    stops_at_a_million_cells(&resources);
}

#[test]
fn a_specimens_name_is_counted_for_each_result_of_it() {
    let mut resources: Vec<String> = (0..200)
        .map(|i| {
            lab(
                &i.to_string(),
                ", \"valueQuantity\": {\"value\": 5}, \"specimen\": {\"reference\": \"Specimen/s\"}",
            )
        })
        .collect();
    resources.push(format!(
        "{{\"resourceType\": \"Specimen\", \"id\": \"s\", \"type\": {{\"text\": \"{}\"}}}}",
        long()
    ));
    stops_at_a_million_cells(&resources);
}

fn over_when_held(given: &str, held_bytes: u64) -> bool {
    let mut budget = Budget::new(Limits {
        held_bytes,
        ..Limits::default()
    });
    matches!(
        parse_with(&[("a.json", given.as_bytes())], &mut budget),
        Err(Stop::Refused(Refusal::OverLimit))
    )
}

#[test]
fn a_recordings_samples_are_held_as_they_are_kept() {
    let data = vec!["1.0"; 17_000].join(" ");
    let recordings: Vec<String> = (0..200)
        .map(|i| {
            format!(
                "{{\"resourceType\": \"Observation\", \"code\": {{\"coding\": [{{\"system\": \
                 \"https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md#measures\", \"code\": \
                 \"ecg\"}}]}}, \"effectiveDateTime\": \"2026-03-02T{:02}:{:02}:00Z\", \"component\": \
                 [{{\"valueSampledData\": {{\"data\": \"{data}\", \"period\": 2}}}}]}}",
                i / 60,
                i % 60
            )
        })
        .collect();
    // a sample written with a ".0" is kept as its number and as its place: about 55 MB of them where an address is
    // 32 bits and 69 MB where it is 64, against 42 MB for the numbers alone
    assert!(over_when_held(&bundle(&recordings), 48_000_000));
}

#[test]
fn an_attachments_address_is_held_for_the_copies_made_of_it() {
    let document = format!(
        "{{\"resourceType\": \"DocumentReference\", \"id\": \"d\", \"date\": \"2026-03-02\", \
         \"content\": [{{\"attachment\": {{\"url\": \"{}\"}}}}]}}",
        "a/".repeat(500_000)
    );
    assert!(over_when_held(&bundle(&[document]), 5_000_000));
}

#[test]
fn a_refusal_shows_nothing_of_the_file_in_debug() {
    let refused = parse(&[(
        "private.json",
        "{\"resourceType\": \"PrivateKind\", \"id\": \"private\"}",
    )]);
    let shown = format!("{:?}", refused.err());
    assert!(
        !shown.contains("Private") && !shown.contains("private"),
        "{shown}"
    );
}

proptest! {
    #![proptest_config(ProptestConfig { failure_persistence: None, ..ProptestConfig::with_cases(400) })]

    #[test]
    fn a_changed_upload_no_panic(row in 0usize..500, at in 0usize..20_000, cut in 0usize..40, put in ".{0,12}") {
        let line = TABLE.lines().filter(|line| line.starts_with("parse\t")).nth(row).unwrap_or_default();
        let args = line.split('\t').nth(1).unwrap_or_default();
        let Value::Array(args) = json_value(args) else {
            return Ok(());
        };
        let mut given = upload(args.first().unwrap_or(&Value::Null));
        if let Some((_, text)) = given.first_mut() {
            let mut raw = std::mem::take(text).into_bytes();
            let at = at.min(raw.len());
            let end = (at + cut).min(raw.len());
            raw.splice(at..end, put.bytes());
            *text = String::from_utf8_lossy(&raw).into_owned();
        }
        let given: Vec<(&str, &str)> = given.iter().map(|(n, t)| (n.as_str(), t.as_str())).collect();
        parse(&given).ok();   // weakened: any answer will do, what is tried is that there is one
    }
}
