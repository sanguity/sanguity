//! FHIR insurance claims (ExplanationOfBenefit): what each gives of events, details and Costs rows. Held to 0.4.2's
//! by the table fhir_claims, and by hand where a case is best read.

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

const TABLE: &str = include_str!("data/fhir_claims.tsv");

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
    held_to_the_table("recorded", 1, 9);
}

#[test]
fn made_uploads_parse_as_the_server_parses_them() {
    held_to_the_table("parse", 0, 647);
}

const EXPLANATIONS: &str =
    include_str!("../../../tests/fixtures/importers/fhir/blue-button/ExplanationOfBenefit.ndjson");
const COVERAGE: &str =
    include_str!("../../../tests/fixtures/importers/fhir/blue-button/Coverage.ndjson");
const PATIENT: &str =
    include_str!("../../../tests/fixtures/importers/fhir/blue-button/Patient.ndjson");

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

fn read_of(resources: &[String]) -> Option<Read> {
    parse(&[("a.json", &bundle(resources))]).ok()
}

fn data_of(read: Option<Read>) -> Value {
    match read.map(|read| read.data) {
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

fn shown(v: &Value, path: &[&str]) -> String {
    json::write(field(v, path), PYTHON)
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

/// The event of the claim with this id, its detail and its Costs row
fn claim<'a>(data: &'a Value, id: &str) -> (&'a Value, &'a Value, &'a Value) {
    let key = text(format!("fhir:ExplanationOfBenefit/{id}"));
    let event = items(field(data, &["events"]))
        .iter()
        .find(|e| field(e, &["key"]) == &key)
        .unwrap_or(&Value::Null);
    let number = field(event, &["id"]);
    let detail = field(data, &["details", &json::write(number, PYTHON)]);
    let cost = items(field(data, &["costs"]))
        .iter()
        .find(|c| field(c, &["id"]) == number)
        .unwrap_or(&Value::Null);
    (event, detail, cost)
}

/// A Costs row's billed, paid, owed and status
fn amounts(cost: &Value) -> String {
    ["billed", "paid", "owe", "status"]
        .map(|key| shown(cost, &[key]))
        .join(" ")
}

fn warnings(read: &Option<Read>) -> Vec<&str> {
    read.iter()
        .flat_map(|read| read.warnings.iter().map(warned))
        .collect()
}

/// An adjudication of `amount` under the category `code`
fn amount(code: &str, amount: &str) -> String {
    format!(
        "{{\"category\": {{\"coding\": [{{\"code\": \"{code}\"}}]}}, \"amount\": {{\"value\": {amount}}}}}"
    )
}

/// A line billed 100, of which the plan paid 70 and the member owes 20
fn line() -> String {
    format!(
        "{{\"productOrService\": {{\"text\": \"Office visit\"}}, \"adjudication\": [{}, {}, {}]}}",
        amount("submitted", "100"),
        amount("benefit", "70"),
        amount("copay", "20")
    )
}

/// A claim of 2026-03-02 with these items and `more` fields
fn eob_of(id: &str, items: &[String], more: &str) -> String {
    format!(
        "{{\"resourceType\": \"ExplanationOfBenefit\", \"id\": \"{id}\", \
         \"billablePeriod\": {{\"start\": \"2026-03-02\"}}, \"item\": [{}]{more}}}",
        items.join(", ")
    )
}

fn eob(id: &str, more: &str) -> String {
    eob_of(id, &[line()], more)
}

fn denial(reason: &str) -> String {
    format!(
        "{{\"category\": {{\"coding\": [{{\"code\": \"denialreason\"}}]}}, \"reason\": {{\"text\": \"{reason}\"}}}}"
    )
}

#[test]
fn recorded_blue_button() {
    let read = parse(&[
        ("Coverage.ndjson", COVERAGE),
        ("ExplanationOfBenefit.ndjson", EXPLANATIONS),
        ("Patient.ndjson", PATIENT),
    ])
    .ok(); // weakened: a refusal leaves nothing read, and every assertion below fails
    let said = warnings(&read).join("\n");
    assert!(said.contains("cancelled or entered in error"), "{said}");
    assert!(said.contains("replaced by an adjusted claim"), "{said}");
    assert!(!said.contains("ExplanationOfBenefit"), "{said}");
    let data = data_of(read);
    assert_eq!(items(field(&data, &["costs"])).len(), 6);
    for (id, expected) in [
        ("carrier-fict-1001", "255.0 126.5 28.0 \"Paid\""),
        ("carrier-fict-1002", "1250.0 0.0 0.0 \"Denied\""),
        ("carrier-fict-1003", "0.0 0.0 0.0 \"Replaced\""),
        ("carrier-fict-1003a", "160.0 104.0 16.0 \"Paid\""),
        ("outpatient-fict-2001", "540.0 175.0 65.0 \"Paid\""),
        ("pde-fict-3001", "32.4 27.4 5.0 \"Paid\""),
    ] {
        assert_eq!(amounts(claim(&data, id).2), expected, "{id}");
    }
    let (event, detail, cost) = claim(&data, "pde-fict-3001");
    assert_eq!(shown(event, &["k"]), "\"rx\"");
    assert_eq!(
        shown(event, &["title"]),
        "\"Atorvastatin Calcium 20mg tablet\""
    );
    assert_eq!(
        shown(detail, &["drug"]),
        "\"ATORVASTATIN CALCIUM TAB 20MG\""
    );
    assert_eq!(shown(cost, &["kind"]), "\"pharmacy\"");
    assert_eq!(claim(&data, "carrier-fict-1004").0, &Value::Null);
}

#[test]
fn cancelled_is_left_out() {
    let read = read_of(&[
        eob("1", ", \"status\": \"cancelled\""),
        eob("2", ", \"status\": \"entered-in-error\""),
        eob("3", ""),
    ]);
    assert!(
        warnings(&read)
            .contains(&"Skipped 2 claims the insurer marked cancelled or entered in error.")
    );
    let data = data_of(read);
    assert_eq!(items(field(&data, &["costs"])).len(), 1);
    assert_eq!(items(field(&data, &["events"])).len(), 1);
    assert_eq!(amounts(claim(&data, "3").2), "100.0 70.0 20.0 \"Paid\"");
}

#[test]
fn estimates_and_prior_authorizations_are_not_claims() {
    let read = read_of(&[
        eob("1", ", \"use\": \"preauthorization\""),
        eob("2", ", \"use\": \"predetermination\""),
        eob("3", ", \"use\": \"claim\""),
    ]);
    let said = "Skipped 2 estimates or prior authorizations: they aren't claims, so their amounts aren't counted.";
    assert!(warnings(&read).contains(&said));
    assert_eq!(items(field(&data_of(read), &["costs"])).len(), 1);
}

#[test]
fn denied_line_on_a_facility_bill() {
    let line = |code: &str, more: &str| {
        format!(
            "{{\"revenue\": {{\"coding\": [{{\"code\": \"{code}\"}}]}}, \"adjudication\": [{}, {}{more}]}}",
            amount("submitted", "200"),
            amount("benefit", if more.is_empty() { "150" } else { "0" })
        )
    };
    let denied = format!(", {}", denial("Not needed"));
    let bill = eob_of(
        "1",
        &[line("0450", ""), line("0636", &denied)],
        ", \"type\": {\"coding\": [{\"code\": \"institutional\"}]}",
    );
    let data = data_of(read_of(&[bill]));
    let (event, detail, cost) = claim(&data, "1");
    assert_eq!(amounts(cost), "400.0 150.0 0.0 \"Paid\"");
    assert_eq!(field(event, &["abn"]), &Value::Null);
    assert_eq!(shown(cost, &["cat"]), "\"Hospital outpatient (facility)\"");
    assert_eq!(shown(detail, &["lines", "0", "denied"]), "[]");
    assert_eq!(shown(detail, &["lines", "1", "denied"]), "[\"Not needed\"]");
    assert_eq!(shown(detail, &["lines", "1", "code"]), "\"00636\"");
    assert_eq!(shown(detail, &["visit", "facility"]), "true");
}

#[test]
fn a_denied_claim_says_so_and_is_marked() {
    let items_of = [format!(
        "{{\"adjudication\": [{}]}}",
        amount("submitted", "80")
    )];
    let more = format!(", \"adjudication\": [{}]", denial("Made up"));
    let data = data_of(read_of(&[eob_of("1", &items_of, &more)]));
    let (event, detail, cost) = claim(&data, "1");
    assert_eq!(amounts(cost), "80.0 0.0 0.0 \"Denied\"");
    assert_eq!(shown(event, &["abn"]), "1");
    assert_eq!(shown(event, &["sub"]), "\"Insurance \\u00b7 denied\"");
    assert_eq!(shown(detail, &["denied"]), "[\"Made up\"]");
}

#[test]
fn pending_then_processed_is_one() {
    let waiting = format!("{{\"adjudication\": [{}]}}", amount("submitted", "100"));
    let sent = |outcome: &str, on: &str| {
        format!(
            ", \"outcome\": \"{outcome}\", \"type\": {{\"coding\": [{{\"code\": \"professional\"}}]}}, \
             \"meta\": {{\"lastUpdated\": \"{on}T00:00:00Z\"}}"
        )
    };
    let (queued, done) = (sent("queued", "2026-03-03"), sent("complete", "2026-03-09"));
    // the same record sent again once it is processed
    let read = read_of(&[
        eob_of("1", std::slice::from_ref(&waiting), &queued),
        eob("1", &done),
    ]);
    let data = data_of(read);
    assert_eq!(items(field(&data, &["costs"])).len(), 1);
    assert_eq!(amounts(claim(&data, "1").2), "100.0 70.0 20.0 \"Paid\"");

    // another record that names the pending one as the claim before it
    let first = ", \"outcome\": \"queued\", \"identifier\": [{\"value\": \"A\"}]";
    let then = ", \"identifier\": [{\"value\": \"B\"}], \"related\": [{\"relationship\": \
        {\"coding\": [{\"code\": \"prior\"}]}, \"claim\": {\"identifier\": {\"value\": \"A\"}}}]";
    let data = data_of(read_of(&[eob_of("1", &[waiting], first), eob("2", then)]));
    let (event, detail, cost) = claim(&data, "1");
    assert_eq!(amounts(cost), "0.0 0.0 0.0 \"Replaced\"");
    assert_eq!(shown(event, &["hidden"]), "1");
    assert_eq!(shown(detail, &["replacedBy"]), "\"B\"");
    assert_eq!(shown(detail, &["original", "billed"]), "100.0");
    assert_eq!(amounts(claim(&data, "2").2), "100.0 70.0 20.0 \"Paid\"");
}

#[test]
fn an_amount_too_large_to_be_one_is_left_out_and_said() {
    let total = format!(
        ", \"total\": [{}, {}]",
        amount("submitted", "1e308"),
        amount("benefit", "70")
    );
    let read = read_of(&[eob("1", &total)]);
    assert!(
        warnings(&read)
            .iter()
            .any(|w| w.starts_with("Left out 1 amount too large"))
    );
    // what was billed is taken from the lines
    assert_eq!(
        amounts(claim(&data_of(read), "1").2),
        "100.0 70.0 20.0 \"Paid\""
    );
}

#[test]
fn a_facility_bill_is_filed_under_the_stay_it_falls_in() {
    let stay = "{\"resourceType\": \"Encounter\", \"id\": \"s\", \"class\": {\"code\": \"IMP\"}, \
        \"period\": {\"start\": \"2026-03-01\", \"end\": \"2026-03-04\"}}";
    let bill = eob_of(
        "1",
        &["{\"revenue\": {\"coding\": [{\"code\": \"0450\"}]}}".to_owned()],
        "",
    );
    let data = data_of(read_of(&[stay.to_owned(), bill]));
    assert_eq!(
        shown(claim(&data, "1").2, &["cat"]),
        "\"Hospital stay (facility)\""
    );
}

#[test]
fn an_impossible_day_of_a_claim_is_said() {
    let bad = "{\"resourceType\": \"ExplanationOfBenefit\", \"id\": \"1\", \
        \"billablePeriod\": {\"start\": \"2026-02-30\"}}";
    let read = read_of(&[bad.to_owned(), eob("2", "")]);
    let said = warnings(&read).join("\n");
    assert!(
        said.contains("1 claim had no service date and was left out."),
        "{said}"
    );
    assert!(said.contains("2026-02-30"), "{said}");
    assert_eq!(items(field(&data_of(read), &["costs"])).len(), 1);
}

/// Whether an upload of these resources is read within `limits`
fn read_within(resources: &[String], limits: Limits) -> bool {
    let given = bundle(resources);
    let mut budget = Budget::new(limits);
    match parse_with(&[("a.json", given.as_bytes())], &mut budget) {
        Ok(_) => true,
        Err(Stop::Refused(Refusal::OverLimit)) => false,
        Err(_) => {
            assert_eq!("another refusal", "read, or refused as too much");
            false
        }
    }
}

fn a_million_cells() -> Limits {
    Limits {
        cells: 1_000_000,
        ..Limits::default()
    }
}

fn eight_megabytes() -> Limits {
    Limits {
        held_bytes: 8 * 1024 * 1024,
        ..Limits::default()
    }
}

/// `count` claims, each with `more` fields
fn claims(count: usize, more: &str) -> Vec<String> {
    (0..count).map(|i| eob(&format!("{i}"), more)).collect()
}

#[test]
fn a_coverage_is_counted_for_each_claim_that_reads_it() {
    let classes = vec!["{\"type\": {\"coding\": [{\"code\": \"x\"}]}, \"value\": \"y\"}"; 2000];
    let coverage = format!(
        "{{\"resourceType\": \"Coverage\", \"id\": \"c\", \"class\": [{}]}}",
        classes.join(", ")
    );
    let insured = ", \"insurance\": [{\"coverage\": {\"reference\": \"Coverage/c\"}}]";
    let of = |count| {
        let mut resources = claims(count, insured);
        resources.push(coverage.clone());
        resources
    };
    assert!(read_within(&of(2), a_million_cells()));
    assert!(!read_within(&of(300), a_million_cells()));
}

#[test]
fn a_long_name_is_held_for_each_claim_that_says_it() {
    let named = |kind: &str| {
        format!(
            "{{\"resourceType\": \"Organization\", \"id\": \"{kind}\", \"name\": \"{}\"}}",
            "word ".repeat(20_000)
        )
    };
    for key in ["insurer", "provider"] {
        let more = format!(", \"{key}\": {{\"reference\": \"Organization/o\"}}");
        let mut resources = claims(100, &more);
        resources.push(named("o"));
        assert!(!read_within(&resources, eight_megabytes()), "{key}");
        assert!(read_within(&resources, Limits::default()), "{key}");
    }
}

#[test]
fn a_long_claim_number_is_held_for_each_claim_that_says_it() {
    // one claim that a hundred others were before
    let before: Vec<String> = (0..100)
        .map(|i| {
            format!(
                "{{\"relationship\": {{\"coding\": [{{\"code\": \"prior\"}}]}}, \
                 \"reference\": {{\"value\": \"id:{i}\"}}}}"
            )
        })
        .collect();
    let more = format!(
        ", \"identifier\": [{{\"value\": \"{}\"}}], \"related\": [{}]",
        "9".repeat(100_000),
        before.join(", ")
    );
    let mut resources = claims(100, "");
    resources.push(eob("new", &more));
    assert!(!read_within(&resources, eight_megabytes()));
    assert!(read_within(&resources, Limits::default()));
}

#[test]
fn claims_with_very_many_names_are_read_in_time() {
    let numbers: Vec<String> = (0..3000)
        .map(|i| format!("{{\"value\": \"n{i}\"}}"))
        .collect();
    let after: Vec<String> = (0..3000)
        .map(|i| {
            format!(
                "{{\"relationship\": {{\"coding\": [{{\"code\": \"replacedby\"}}]}}, \
                 \"reference\": {{\"value\": \"n{i}\"}}}}"
            )
        })
        .collect();
    let more = format!(", \"identifier\": [{}]", numbers.join(", "));
    let replaced = format!(
        ", \"identifier\": [{}], \"related\": [{}]",
        numbers.join(", ").replace("\"n", "\"m"),
        after.join(", ")
    );
    let data = data_of(read_of(&[eob("new", &more), eob("old", &replaced)]));
    assert_eq!(amounts(claim(&data, "old").2), "0.0 0.0 0.0 \"Replaced\"");
}

#[test]
fn very_many_bills_are_filed_among_very_many_stays() {
    let stay = |i| {
        format!(
            "{{\"resourceType\": \"Encounter\", \"id\": \"s{i}\", \"class\": {{\"code\": \"IMP\"}}, \
             \"period\": {{\"start\": \"2025-01-01\", \"end\": \"2025-01-02\"}}}}"
        )
    };
    let line = "{\"revenue\": {\"coding\": [{\"code\": \"0450\"}]}}".to_owned();
    let mut resources: Vec<String> = (0..2000)
        .map(|i| {
            eob_of(
                &format!("{i}"),
                std::slice::from_ref(&line),
                ", \"type\": {\"coding\": [{\"code\": \"institutional\"}]}",
            )
        })
        .collect();
    resources.extend((0..5000).map(stay));
    assert!(read_within(&resources, a_million_cells()));
}

#[test]
fn many_lines_are_held_as_they_are_made() {
    let items = vec!["{}".to_owned(); 60_000];
    let resources = [eob_of("1", &items, "")];
    assert!(!read_within(&resources, eight_megabytes()));
    assert!(read_within(&resources, Limits::default()));
}

#[test]
fn what_a_fill_says_of_its_lines_is_not_kept() {
    let items = vec!["{}".to_owned(); 1000];
    let pharmacy = ", \"type\": {\"coding\": [{\"code\": \"pharmacy\"}]}";
    let fills: Vec<String> = (0..200)
        .map(|i| eob_of(&format!("{i}"), &items, pharmacy))
        .collect();
    let held = Limits {
        held_bytes: 48 * 1024 * 1024,
        ..Limits::default()
    };
    assert!(read_within(&fills, held));
}

#[test]
fn a_long_id_is_counted_each_time_it_is_referred_to() {
    let long = "9".repeat(160_000);
    let refer = "{\"relationship\": {\"coding\": [{\"code\": \"prior\"}]}, \
        \"claim\": {\"reference\": \"#none\", \"identifier\": {\"value\": \"A\"}}}"
        .replace("#none", "Basic/b");
    let target =
        format!("{{\"resourceType\": \"Basic\", \"id\": \"{long}\", \"_fullUrl\": \"Basic/b\"}}");
    let of = |count| {
        let related = vec![refer.as_str(); count].join(", ");
        [
            eob("1", &format!(", \"related\": [{related}]")),
            target.clone(),
        ]
    };
    assert!(read_within(&of(2), a_million_cells()));
    assert!(!read_within(&of(200), a_million_cells()));
}

/// A file of a claim or two whose copies of one long name are more than this
fn twenty_megabytes() -> Limits {
    Limits {
        held_bytes: 20 * 1024 * 1024,
        ..Limits::default()
    }
}

#[test]
fn the_copies_made_of_a_long_name_are_held() {
    let long = "A".repeat(2 * 1024 * 1024);
    let billed_by = eob("1", &format!(", \"provider\": {{\"display\": \"{long}\"}}"));
    assert!(!read_within(
        std::slice::from_ref(&billed_by),
        Limits {
            held_bytes: 30 * 1024 * 1024,
            ..Limits::default()
        }
    ));
    assert!(read_within(&[billed_by], Limits::default()));

    let fill = eob_of(
        "1",
        &[format!(
            "{{\"productOrService\": {{\"text\": \"{long}\"}}}}"
        )],
        ", \"type\": {\"coding\": [{\"code\": \"pharmacy\"}]}",
    );
    assert!(!read_within(
        std::slice::from_ref(&fill),
        twenty_megabytes()
    ));
    assert!(read_within(&[fill], Limits::default()));
}

#[test]
fn of_two_claims_known_by_one_name_the_later_one_replaces() {
    let old = ", \"identifier\": [{\"value\": \"A\"}], \"related\": [{\"relationship\": \
        {\"coding\": [{\"code\": \"replacedby\"}]}, \"claim\": {\"identifier\": {\"value\": \"B\"}}}]";
    let numbered = |number: &str| {
        format!(
            ", \"identifier\": [{{\"value\": \"B\"}}, \
             {{\"type\": {{\"coding\": [{{\"code\": \"uc\"}}]}}, \"value\": \"{number}\"}}]"
        )
    };
    let data = data_of(read_of(&[
        eob("old", old),
        eob("1", &numbered("first")),
        eob("2", &numbered("second")),
    ]));
    assert_eq!(shown(claim(&data, "old").1, &["replacedBy"]), "\"second\"");
}

#[test]
fn a_quantity_of_no_value_says_nothing_of_a_fill() {
    let none = |category: &str| {
        format!(
            "{{\"category\": {{\"coding\": [{{\"code\": \"{category}\"}}]}}, \"valueQuantity\": {{\"value\": null}}}}"
        )
    };
    let more = format!(
        ", \"type\": {{\"coding\": [{{\"code\": \"pharmacy\"}}]}}, \"supportingInfo\": [{}, {}]",
        none("dayssupply"),
        none("rxnumber")
    );
    let data = data_of(read_of(&[eob("1", &more)]));
    let detail = claim(&data, "1").1;
    assert_eq!(shown(detail, &["kind"]), "\"Pharmacy\"");
    assert!(matches!(detail, Value::Object(detail)
        if detail.get("daysSupply").is_none() && detail.get("rxNumber").is_none()));
}

#[test]
fn only_the_note_on_currencies_is_one_to_check() {
    let euros = ", \"total\": [{\"category\": {\"coding\": [{\"code\": \"submitted\"}]}, \
        \"amount\": {\"value\": 1e308, \"currency\": \"EUR\"}}]";
    let before = ", \"identifier\": [{\"value\": \"A\"}]";
    let after = ", \"related\": [{\"relationship\": {\"coding\": [{\"code\": \"prior\"}]}, \
        \"reference\": {\"value\": \"A\"}}]";
    let undated = "{\"resourceType\": \"ExplanationOfBenefit\", \"id\": \"u\"}";
    let read = read_of(&[
        eob("1", ", \"status\": \"cancelled\""),
        eob("2", ", \"use\": \"preauthorization\""),
        eob("3", before),
        eob("4", after),
        eob("5", euros),
        undated.to_owned(),
    ]);
    let kinds: Vec<(bool, &str)> = read
        .iter()
        .flat_map(|read| &read.warnings)
        .map(|w| (matches!(w, Warning::Check(_)), warned(w)))
        .collect();
    assert_eq!(kinds.len(), 6, "{kinds:?}");
    for (check, said) in kinds {
        assert_eq!(check, said.starts_with("Some amounts are in EUR"), "{said}");
    }
}
