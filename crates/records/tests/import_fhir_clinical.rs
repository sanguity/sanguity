//! FHIR conditions, allergies, medicines, visits, vaccines, family history and messages. Held to 0.4.2's by the
//! table fhir_clinical, and by hand where a case is best read.

use std::sync::Arc;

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

const TABLE: &str = include_str!("data/fhir_clinical.tsv");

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
fn recorded_fhir() {
    held_to_the_table("recorded", 1, 6);
}

#[test]
fn made_uploads_parse_as_the_server_parses_them() {
    held_to_the_table("parse", 0, 740);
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

/// A resource of `kind` with `more` fields
fn resource(kind: &str, id: &str, more: &str) -> String {
    format!("{{\"resourceType\": \"{kind}\", \"id\": \"{id}\"{more}}}")
}

fn read_of(resources: &[String]) -> Option<Read> {
    parse(&[("a.json", &bundle(resources))]).ok()
}

fn data_of(resources: &[String]) -> Value {
    match read_of(resources).map(|read| read.data) {
        Some(Data::Value(data)) => data,
        _ => Value::Null,
    }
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

fn written(v: &Value, path: &[&str]) -> String {
    json::write(field(v, path), PYTHON)
}

fn length(v: &Value) -> usize {
    match v {
        Value::Array(items) => items.len(),
        _ => 0,
    }
}

fn allergy(id: &str, substance: &str, more: &str) -> String {
    resource(
        "AllergyIntolerance",
        id,
        &format!(", \"code\": {{\"text\": \"{substance}\"}}{more}"),
    )
}

#[test]
fn an_allergy_refuted_or_entered_in_error_is_left_out() {
    let taken_back = [
        ", \"verificationStatus\": {\"coding\": [{\"code\": \"refuted\"}]}",
        ", \"verificationStatus\": {\"coding\": [{\"code\": \"entered-in-error\"}]}",
        ", \"verificationStatus\": \"Refuted\"",
        ", \"status\": \"refuted\"",
        ", \"status\": \"entered-in-error\"",
        ", \"status\": [\"refuted\"]",
    ];
    for more in taken_back {
        let data = data_of(&[allergy("1", "Penicillin", more), allergy("2", "Peanut", "")]);
        assert_eq!(length(field(&data, &["problems"])), 1, "{more}");
        assert_eq!(
            written(&data, &["problems", "0", "substance"]),
            "\"Peanut\""
        );
    }
}

#[test]
fn an_allergy_that_is_over_says_so() {
    for (more, status) in [
        (
            ", \"clinicalStatus\": {\"coding\": [{\"code\": \"inactive\"}]}",
            "\"Inactive\"",
        ),
        (", \"clinicalStatus\": \"resolved\"", "\"Resolved\""),
        (", \"status\": \"inactive\"", "\"Inactive\""),
        (
            ", \"clinicalStatus\": \"resolved\", \"status\": \"active\"",
            "\"Resolved\"",
        ),
    ] {
        let data = data_of(&[allergy("1", "Penicillin", more)]);
        assert_eq!(written(&data, &["problems", "0", "status"]), status);
    }
}

#[test]
fn an_allergy_is_listed_with_what_was_recorded() {
    let more = ", \"criticality\": \"CRITH\", \"onsetDateTime\": \"2020-05-01\", \"reaction\": [\
         {\"severity\": \"mild\", \"manifestation\": [{\"text\": \"Hives\"}]}, \
         {\"severity\": \"severe\", \"manifestation\": [{\"text\": \"Wheezing\"}, {\"text\": \"Hives\"}]}]";
    let data = data_of(&[allergy("1", "Penicillin", more)]);
    let one = field(&data, &["problems", "0"]);
    assert_eq!(
        json::write(one, PYTHON),
        "{\"name\": \"Allergy: Penicillin (Hives, Wheezing)\", \"type\": \"Allergy\", \"date\": \"2020-05-01\", \
         \"status\": \"\", \"src\": \"\", \"substance\": \"Penicillin\", \"reactions\": [\"Hives\", \"Wheezing\"], \
         \"severity\": \"Severe\", \"criticality\": \"High\", \"key\": \"fhir:AllergyIntolerance/1\"}"
    );
}

#[test]
fn a_record_of_no_known_allergies_stays_that_and_says_what_else_it_says() {
    let data = data_of(&[allergy("1", "No known allergies", "")]);
    assert_eq!(
        written(&data, &["problems", "0", "name"]),
        "\"Allergy: No known allergies\""
    );
    assert_eq!(written(&data, &["problems", "0", "note"]), "null");
    let more = ", \"note\": [{\"text\": \"Reacted to amoxicillin.\"}]";
    let data = data_of(&[allergy("1", "No known allergies", more)]);
    assert_eq!(
        written(&data, &["problems", "0", "note"]),
        "\"Reacted to amoxicillin.\""
    );
}

#[test]
fn a_condition_refuted_or_entered_in_error_is_left_out() {
    for status in ["refuted", "entered-in-error"] {
        let more = format!(
            ", \"code\": {{\"text\": \"Made Up Asthma\"}}, \
             \"verificationStatus\": {{\"coding\": [{{\"code\": \"{status}\"}}]}}"
        );
        let data = data_of(&[
            resource("Condition", "1", &more),
            resource("Condition", "2", ", \"code\": {\"text\": \"Made Up Gout\"}"),
        ]);
        assert_eq!(length(field(&data, &["problems"])), 1, "{status}");
        assert_eq!(
            written(&data, &["problems", "0", "name"]),
            "\"Made Up Gout\""
        );
    }
}

#[test]
fn a_condition_that_is_over_says_so() {
    for (more, status) in [
        (", \"abatementDateTime\": \"2025-01-01\"", "\"Resolved\""),
        (", \"clinicalStatus\": \"remission\"", "\"Remission\""),
        (
            ", \"clinicalStatus\": {\"coding\": [{\"code\": \"inactive\"}]}",
            "\"Inactive\"",
        ),
    ] {
        let data = data_of(&[resource("Condition", "1", more)]);
        assert_eq!(written(&data, &["problems", "0", "status"]), status);
    }
}

#[test]
fn a_condition_keeps_its_code() {
    let more = ", \"code\": {\"text\": \"Made Up Asthma\", \"coding\": [\
        {\"system\": \"http://snomed.info/sct\", \"code\": \"195967001\"}, \
        {\"system\": \"http://hl7.org/fhir/sid/icd-10-cm\", \"code\": \"J45.909\"}]}";
    let data = data_of(&[resource("Condition", "1", more)]);
    assert_eq!(written(&data, &["problems", "0", "code"]), "\"J45.909\"");
    assert_eq!(
        written(&data, &["problems", "0", "system"]),
        "\"ICD-10-CM\""
    );
}

#[test]
fn a_medicine_is_said_with_its_dose() {
    let more = ", \"status\": \"active\", \"authoredOn\": \"2026-03-02\", \
        \"medicationCodeableConcept\": {\"text\": \"Made Up Medicine\"}, \"dosageInstruction\": [{\
        \"doseQuantity\": {\"value\": 2.5, \"unit\": \"mg\"}, \"route\": {\"text\": \"by mouth\"}, \
        \"timing\": {\"repeat\": {\"frequency\": 1, \"period\": 1, \"periodUnit\": \"d\"}}}]";
    let data = data_of(&[resource("MedicationRequest", "1", more)]);
    assert_eq!(
        written(&data, &["events", "0", "sub"]),
        "\"2.5 mg, by mouth, once a day \\u00b7 Active\""
    );
}

#[test]
fn a_medicine_with_no_date_is_said() {
    let more = ", \"medicationCodeableConcept\": {\"text\": \"Made Up Medicine\"}";
    let read = read_of(&[
        resource("MedicationRequest", "1", more),
        resource("Condition", "2", ""),
    ]);
    let warnings: Vec<String> = read
        .map(|read| read.warnings.iter().map(|w| warned(w).to_owned()).collect())
        .unwrap_or_default();
    assert_eq!(
        warnings,
        [
            "The medication records: left out Made Up Medicine: it has no start date. Add it under Medications, with \
             the date it was started, to keep it."
        ]
    );
}

#[test]
fn a_fill_is_an_rx_event() {
    let more = ", \"status\": \"completed\", \"whenHandedOver\": \"2026-03-02\", \
        \"medicationCodeableConcept\": {\"text\": \"Made Up Tablet\"}, \"daysSupply\": {\"value\": 30}, \
        \"quantity\": {\"value\": 60, \"unit\": \"tab\"}";
    let data = data_of(&[resource("MedicationDispense", "1", more)]);
    assert_eq!(written(&data, &["events", "0", "k"]), "\"rx\"");
    assert_eq!(
        written(&data, &["events", "0", "sub"]),
        "\"Pharmacy fill \\u00b7 30-day supply\""
    );
    assert_eq!(written(&data, &["details", "1", "quantity"]), "\"60 tab\"");
}

#[test]
fn an_inpatient_encounter_is_a_stay() {
    let more = ", \"class\": {\"code\": \"IMP\"}, \"period\": {\"start\": \"2025-06-10T21:40:00-05:00\", \
        \"end\": \"2025-06-13T14:10:00-05:00\"}";
    let data = data_of(&[resource("Encounter", "1", more)]);
    assert_eq!(written(&data, &["events", "0", "k"]), "\"stay\"");
    assert_eq!(written(&data, &["events", "0", "sub"]), "\"3 nights\"");
}

#[test]
fn a_booked_appointment_is_upcoming_and_a_cancelled_one_is_not() {
    let one = |id: &str, status: &str| {
        let more = format!(", \"status\": \"{status}\", \"start\": \"2026-05-02T09:00:00Z\"");
        resource("Appointment", id, &more)
    };
    let data = data_of(&[one("1", "booked"), one("2", "cancelled")]);
    assert_eq!(length(field(&data, &["upcoming"])), 1);
}

#[test]
fn a_procedure_and_a_study_and_a_vaccine_are_events() {
    let data = data_of(&[
        resource(
            "Procedure",
            "1",
            ", \"code\": {\"text\": \"Made Up Scope\"}, \"performedDateTime\": \"2026-03-01\"",
        ),
        resource(
            "ImagingStudy",
            "2",
            ", \"started\": \"2026-03-02\", \"series\": [{\"modality\": {\"code\": \"MR\"}}]",
        ),
        resource(
            "Immunization",
            "3",
            ", \"occurrenceDateTime\": \"2026-03-03\", \"vaccineCode\": {\"coding\": [\
             {\"system\": \"http://hl7.org/fhir/sid/cvx\", \"code\": \"208\"}]}",
        ),
    ]);
    assert_eq!(written(&data, &["events", "0", "k"]), "\"procedure\"");
    assert_eq!(written(&data, &["events", "1", "title"]), "\"MRI study\"");
    assert_eq!(
        written(&data, &["events", "2", "title"]),
        "\"COVID-19 vaccine\""
    );
}

#[test]
fn a_relative_is_listed_with_their_conditions() {
    let more = ", \"relationship\": {\"coding\": [{\"system\": \
        \"http://terminology.hl7.org/CodeSystem/v3-RoleCode\", \"code\": \"MTH\"}]}, \
        \"condition\": [{\"code\": {\"text\": \"Made Up Syndrome\"}, \"onsetAge\": {\"value\": 52, \"code\": \"a\"}}]";
    let data = data_of(&[resource("FamilyMemberHistory", "1", more)]);
    assert_eq!(
        written(&data, &["familyHistory", "0", "relation"]),
        "\"Mother\""
    );
    assert_eq!(
        written(&data, &["familyHistory", "0", "conditions", "0", "onset"]),
        "\"52\""
    );
}

#[test]
fn communications_become_conversations() {
    let sent = |id: &str, day: &str, up: Option<&str>| {
        let up = up.map_or_else(String::new, |up| {
            format!(", \"inResponseTo\": [{{\"reference\": \"Communication/{up}\"}}]")
        });
        let more =
            format!(", \"sent\": \"{day}\", \"payload\": [{{\"contentString\": \"{id}\"}}]{up}");
        resource("Communication", id, &more)
    };
    let data = data_of(&[
        sent("c", "2026-03-04", Some("b")),
        sent("b", "2026-03-03", Some("a")),
        sent("a", "2026-03-02", None),
        sent("d", "2026-03-05", None),
    ]);
    assert_eq!(length(field(&data, &["events"])), 2);
    assert_eq!(written(&data, &["events", "0", "sub"]), "\"3 messages\"");
    assert_eq!(
        written(&data, &["details", "1", "messages", "0", "body"]),
        "\"a\""
    );
}

#[test]
fn a_long_chain_of_answers_is_read_once() {
    let messages: Vec<String> = (0..20_000)
        .map(|i| {
            let more = format!(
                ", \"sent\": \"2026-03-02\", \"inResponseTo\": [{{\"reference\": \"Communication/{}\"}}]",
                i + 1
            );
            resource("Communication", &format!("{i}"), &more)
        })
        .collect();
    let data = data_of(&messages);
    assert_eq!(length(field(&data, &["events"])), 1);
}

#[test]
fn what_was_skipped_is_said() {
    let read = read_of(&[
        resource("CarePlan", "1", ""),
        resource("CarePlan", "2", ""),
        resource("Goal", "3", ""),
        resource("Condition", "4", ""),
    ]);
    let warnings: Vec<String> = read
        .map(|read| read.warnings.iter().map(|w| warned(w).to_owned()).collect())
        .unwrap_or_default();
    assert_eq!(
        warnings,
        ["Skipped 3 records of kinds Sanguity doesn't import yet: care plans (2), goals (1)."]
    );
}

fn stops_within(resources: &[String], limits: Limits) {
    let given = bundle(resources);
    let mut budget = Budget::new(limits);
    assert!(matches!(
        parse_with(&[("a.json", given.as_bytes())], &mut budget),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
}

fn stops_at_a_million_cells(resources: &[String]) {
    stops_within(
        resources,
        Limits {
            cells: 1_000_000,
            ..Limits::default()
        },
    );
}

/// A text that costs 10,000 cells each time it is read
fn long() -> String {
    "word ".repeat(32_000)
}

fn organization() -> String {
    let name = format!(", \"name\": \"{}\"", long());
    resource("Organization", "o", &name)
}

/// Two hundred records of `kind`, each saying it is of the organization
fn two_hundred_of(kind: &str, more: &str) -> Vec<String> {
    let mut out: Vec<String> = (0..200)
        .map(|i| {
            let more = format!(
                "{more}, \"asserter\": {{\"reference\": \"Organization/o\"}}, \
                 \"performer\": [{{\"actor\": {{\"reference\": \"Organization/o\"}}}}]"
            );
            resource(kind, &format!("{i}"), &more)
        })
        .collect();
    out.push(organization());
    out
}

#[test]
fn a_name_is_counted_for_each_record_that_says_it() {
    stops_at_a_million_cells(&two_hundred_of("Condition", ""));
    stops_at_a_million_cells(&two_hundred_of("AllergyIntolerance", ""));
    stops_at_a_million_cells(&two_hundred_of(
        "Immunization",
        ", \"occurrenceDateTime\": \"2026-03-02\"",
    ));
}

#[test]
fn a_record_named_again_is_counted_each_time() {
    // each fill reads its prescription's prescriber
    let request = resource(
        "MedicationRequest",
        "r",
        &format!(
            ", \"authoredOn\": \"2026-03-02\", \"note\": [{{\"text\": \"{}\"}}]",
            long()
        ),
    );
    let mut resources: Vec<String> = (0..200)
        .map(|i| {
            let more = ", \"whenHandedOver\": \"2026-03-02\", \
                \"authorizingPrescription\": [{\"reference\": \"MedicationRequest/r\"}]";
            resource("MedicationDispense", &format!("{i}"), more)
        })
        .collect();
    resources.push(request);
    stops_at_a_million_cells(&resources);
}

#[test]
fn a_second_record_of_one_key_is_left_out_before_it_is_read() {
    let more = ", \"occurrenceDateTime\": \"2026-03-02\", \
        \"performer\": [{\"actor\": {\"reference\": \"Organization/o\"}}]";
    let mut resources = vec![resource("Immunization", "1", more); 200];
    resources.push(organization());
    let given = bundle(&resources);
    let mut budget = Budget::new(Limits {
        cells: 1_000_000,
        ..Limits::default()
    });
    assert!(parse_with(&[("a.json", given.as_bytes())], &mut budget).is_ok());
}

#[test]
fn what_is_listed_and_said_is_held() {
    let held = Limits {
        held_bytes: 8 * 1024 * 1024,
        ..Limits::default()
    };
    stops_within(&two_hundred_of("Condition", ""), held);
    stops_within(
        &two_hundred_of(
            "Appointment",
            ", \"status\": \"booked\", \"start\": \"2026-03-02\", \
             \"participant\": [{\"actor\": {\"reference\": \"Organization/o\"}}]",
        ),
        held,
    );
    // the messages of one conversation, each with its sender's name
    let sender = resource("Practitioner", "p", &format!(", \"name\": \"{}\"", long()));
    let mut messages: Vec<String> = (0..200)
        .map(|i| {
            let more = ", \"sent\": \"2026-03-02\", \"sender\": {\"reference\": \"Practitioner/p\"}, \
                \"inResponseTo\": [{\"reference\": \"Communication/0\"}]";
            resource("Communication", &format!("{i}"), more)
        })
        .collect();
    messages.push(sender);
    stops_within(&messages, held);
}

#[test]
fn the_steps_of_a_dose_are_counted() {
    // 400,000 cells as the record is loaded and walked, and one more for each step as its dose is read
    let steps = vec!["{\"text\": \"a\"}"; 200_000].join(", ");
    let more = format!(", \"authoredOn\": \"2026-03-02\", \"dosageInstruction\": [{steps}]");
    stops_within(
        &[resource("MedicationRequest", "1", &more)],
        Limits {
            cells: 500_000,
            ..Limits::default()
        },
    );
}

#[test]
fn a_reason_of_many_letters_is_counted() {
    let reason = "a".repeat(1_100_000);
    let more = format!(", \"period\": {{\"start\": \"2026-03-02\"}}, \"reasonCode\": \"{reason}\"");
    stops_at_a_million_cells(&[resource("Encounter", "1", &more)]);
}

#[test]
fn the_phone_keeps_what_a_date_without_a_day_says() {
    for (written, day) in [("2010", "2010-07-01"), ("2010-03", "2010-03-15")] {
        let more = format!(", \"onsetDateTime\": \"{written}\"");
        let given = bundle(&[
            resource("Condition", "1", &more),
            allergy("2", "Penicillin", &more),
        ]);
        let files = files(&[("a.json", given.as_bytes())]);
        let ask = Ask::new(Edition::Phone, NOW);
        let read = (IMPORTER.parse)(&files, &ask, &mut Budget::new(Limits::default()));
        let data = match read.map(|read| read.data) {
            Ok(Data::Value(data)) => data,
            _ => Value::Null,
        };
        assert_eq!(length(field(&data, &["problems"])), 2);
        for at in ["0", "1"] {
            let entry = |key| field(&data, &["problems", at, key]);
            assert_eq!(entry("date"), &text(day), "{written}");
            assert_eq!(entry("dated"), &text(written), "{written}");
        }
    }
}
