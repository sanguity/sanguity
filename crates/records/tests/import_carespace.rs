//! CareSpace exports: which uploads are one, what is read of it and what is left out, held to what 0.4.2 gives for the
//! same files

use std::io::Cursor;
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Options, Style, Value};
use records::Edition;
use records::import::carespace::IMPORTER;
use records::import::people;
use records::import::{
    Ask, Budget, Files, Limits, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};

const TABLE: &str = include_str!("data/carespace.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(&self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// A file that is there and can't be read
struct Locked;

/// A file that went after it was listed
struct Gone;

impl Open for Gone {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Missing)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Missing)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Missing)
    }
}

impl Open for Locked {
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

fn files(of: &[(&str, &[u8])]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| {
                let open: Arc<dyn Open> = Arc::new(Bytes(raw.to_vec()));
                ((*rel).to_owned(), open)
            })
            .collect(),
    )
}

fn ask(edition: Edition) -> Ask {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 1,
            day: 1,
        },
        hour: 12,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(edition, now)
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn parse(of: &[(&str, &[u8])], edition: Edition) -> Result<Read, Stop> {
    (IMPORTER.parse)(&files(of), &ask(edition), &mut budget())
}

fn detect(of: &[(&str, &[u8])], edition: Edition) -> Result<f64, Stop> {
    (IMPORTER.detect)(&files(of), &ask(edition), &mut budget())
}

/// The words of a refusal, as that edition says them
fn words(stop: Stop, edition: Edition) -> String {
    match stop {
        Stop::Refused(refusal) => refusal.said(edition),
        Stop::Unreadable => "unreadable".to_owned(),
    }
}

fn refusal<T>(got: Result<T, Stop>) -> String {
    refusal_in(got, Edition::Server)
}

fn refusal_in<T>(got: Result<T, Stop>, edition: Edition) -> String {
    got.err()
        .map(|stop| words(stop, edition))
        .unwrap_or_default()
}

fn fixture(path: &str) -> Vec<u8> {
    let root = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/fixtures/");
    std::fs::read(format!("{root}{path}")).unwrap_or_default()
}

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 128,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn item(v: &Value, i: usize) -> &Value {
    match v {
        Value::Array(items) => items.get(i).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(o) => o.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn strings<'a>(of: impl IntoIterator<Item = &'a str>) -> Value {
    Value::Array(of.into_iter().map(|s| Value::Str(s.to_owned())).collect())
}

fn object(of: Vec<(&str, Value)>) -> Value {
    Value::Object(
        of.into_iter()
            .map(|(k, v)| (Key::from(k.to_owned()), v))
            .collect(),
    )
}

fn data_of(read: &Read) -> Value {
    read.data.node().into_value()
}

fn warnings_of(read: &Read) -> Vec<(&'static str, &str)> {
    read.warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(text) => ("str", text.as_str()),
            Warning::Check(text) => ("Check", text.as_str()),
            Warning::NotRead { text, .. } => ("NotRead", text.as_str()),
            // 0.4.2 says these as plain text
            Warning::LeftOut { text, .. } => ("str", text.as_str()),
        })
        .collect()
}

/// A parse as the table writes it
fn answer(read: &Read) -> Value {
    let warnings = warnings_of(read);
    let warnings = warnings
        .iter()
        .map(|(kind, text)| strings([*kind, *text]))
        .collect();
    let mut took: Vec<&str> = read.took.iter().map(String::as_str).collect();
    took.sort_unstable();
    let passed = read.notes.passed_over.iter().map(String::as_str);
    let whose = read
        .notes
        .whose
        .iter()
        .map(|p| strings([p.name.as_str(), p.born.as_str()]))
        .collect();
    object(vec![
        ("data", data_of(read)),
        ("warnings", Value::Array(warnings)),
        ("took", strings(took)),
        ("passed_over", strings(passed)),
        ("whose", Value::Array(whose)),
    ])
}

/// What the server gave, with the people it noted put in the form the crate keeps them in
fn expected(given: &Value) -> Value {
    let Value::Object(given) = given else {
        return Value::Null;
    };
    let mut out = given.clone();
    if let Some(whose) = out.get_mut("whose") {
        let people = list(whose)
            .iter()
            .filter_map(|pair| people::person(text(item(pair, 0)), text(item(pair, 1))))
            .map(|p| strings([p.name.as_str(), p.born.as_str()]))
            .collect();
        *whose = Value::Array(people);
    }
    Value::Object(out)
}

fn owned(given: &Value) -> Vec<(String, Vec<u8>)> {
    list(given)
        .iter()
        .map(|file| {
            let raw = text(item(file, 1)).as_bytes().to_vec();
            (text(item(file, 0)).to_owned(), raw)
        })
        .collect()
}

fn borrowed(of: &[(String, Vec<u8>)]) -> Vec<(&str, &[u8])> {
    of.iter()
        .map(|(rel, raw)| (rel.as_str(), raw.as_slice()))
        .collect()
}

fn asked(args: &Value) -> Ask {
    let edition = if text(item(args, 1)) == "phone" {
        Edition::Phone
    } else {
        Edition::Server
    };
    let mut a = ask(edition);
    let chosen = |v: &Value| match v {
        Value::Str(s) => Some(s.clone()),
        _ => None,
    };
    a.org = chosen(item(args, 2));
    a.tag = chosen(item(args, 3));
    a
}

/// A parse, a refusal's words, or `stopped` where 0.4.2 stops with an error of its own
fn parsed(args: &Value, given: &Value) -> (Value, Value) {
    let of = owned(item(args, 0));
    let a = asked(args);
    let got = (IMPORTER.parse)(&files(&borrowed(&of)), &a, &mut budget());
    let given = expected(given);
    let got = match got {
        Ok(read) => answer(&read),
        Err(Stop::Refused(refusal)) => {
            let said = refusal.said(a.edition);
            let stopped = !matches!(get(&given, "stopped"), Value::Null);
            if stopped && said.ends_with(UNEXPECTED) {
                return (given.clone(), given);
            }
            object(vec![("refused", Value::Str(said))])
        }
        Err(Stop::Unreadable) => Value::Null,
    };
    (got, given)
}

const UNEXPECTED: &str = " holds a value a CareSpace export doesn't, so the export wasn't read.";

/// How an upload is told apart: detect, the files read and each export's own
fn found(args: &Value) -> Value {
    let of = owned(item(args, 0));
    let files = files(&borrowed(&of));
    let a = ask(Edition::Server);
    let sorted = |mut rels: Vec<Rel>| {
        rels.sort_unstable();
        strings(rels.iter().map(String::as_str))
    };
    let sure = (IMPORTER.detect)(&files, &a, &mut budget());
    let reads = IMPORTER
        .reads
        .and_then(|reads| reads(&files, &a, &mut budget()).ok())
        .unwrap_or_default();
    let mut exports = IMPORTER
        .exports
        .and_then(|exports| exports(&files, &a, &mut budget()).ok())
        .unwrap_or_default();
    exports.sort();
    let exports = exports
        .into_iter()
        .map(|(root, of)| (Key::from(root), sorted(of)))
        .collect();
    object(vec![
        ("detect", sure.map_or(Value::Null, Value::Float)),
        ("reads", sorted(reads)),
        ("exports", Value::Object(exports)),
    ])
}

fn rows() -> impl Iterator<Item = (String, Value, Value)> {
    TABLE.lines().map(|line| {
        let mut parts = line.split('\t');
        let name = parts.next().unwrap_or_default().to_owned();
        let args = read_json(parts.next().unwrap_or_default());
        let given = read_json(parts.next().unwrap_or_default());
        (name, args, given)
    })
}

/// Keys in one order: an export's roots come from a map
fn written(v: &Value) -> String {
    json::write(
        v,
        Style {
            sort_keys: true,
            ..PYTHON
        },
    )
}

#[test]
fn table_matches() {
    let mut seen = 0;
    for (at, (name, args, given)) in rows().enumerate() {
        let (got, wanted) = match name.as_str() {
            "find" => (written(&found(&args)), written(&given)),
            _ => {
                let (got, wanted) = parsed(&args, &given);
                // the order of the keys counts in what is read
                (json::write(&got, PYTHON), json::write(&wanted, PYTHON))
            }
        };
        assert_eq!(got, wanted, "line {}: {name}", at + 1);
        seen += 1;
    }
    assert_eq!(seen, 298);
}

/// Every file of one of the two example exports
fn example(case: &str) -> Vec<(String, Vec<u8>)> {
    let names: &[&str] = match case {
        "full" => &[
            "api/lab_panels.json",
            "api/lab_results.json",
            "carespace_ccd_full.xml",
            "documents/2026-03-02_Pathology_Core biopsy report.pdf",
            "documents/2026-04-10_Discharge_Hospital summary_2.pdf",
            "documents/notes.txt",
        ],
        _ => &[
            "api/lab_panels.json",
            "api/lab_results.json",
            "carespace_ccd.xml",
        ],
    };
    names
        .iter()
        .map(|name| {
            let raw = fixture(&format!("importers/carespace/{case}/{name}"));
            assert!(!raw.is_empty(), "{name}");
            ((*name).to_owned(), raw)
        })
        .collect()
}

fn read_of(of: &[(String, Vec<u8>)], a: &Ask) -> Read {
    let got = (IMPORTER.parse)(&files(&borrowed(of)), a, &mut budget());
    got.unwrap_or_default()
}

fn said(read: &Read) -> Vec<&str> {
    warnings_of(read)
        .into_iter()
        .map(|(_, text)| text)
        .collect()
}

fn events<'a>(data: &'a Value, kind: &'a str) -> impl Iterator<Item = &'a Value> {
    list(get(data, "events"))
        .iter()
        .filter(move |e| text(get(e, "k")) == kind)
}

/// With every number as a float: the example files are compared by value, as 0.4.2's own test compares them
fn by_value(v: &Value) -> Value {
    match v {
        Value::Int(n) => Value::Float(n.to_f64().unwrap_or(f64::NAN)),
        Value::Array(items) => Value::Array(items.iter().map(by_value).collect()),
        Value::Object(o) => {
            Value::Object(o.iter().map(|(k, v)| (k.clone(), by_value(v))).collect())
        }
        other => other.clone(),
    }
}

#[test]
fn recorded_carespace() {
    for case in ["full", "unnamed"] {
        let read = read_of(&example(case), &ask(Edition::Server));
        let wanted = fixture(&format!("importers/carespace/{case}.expected.json"));
        let wanted = read_json(&String::from_utf8_lossy(&wanted));
        let got = object(vec![
            ("data", data_of(&read)),
            ("warnings", strings(said(&read))),
        ]);
        assert_eq!(
            written(&by_value(&got)),
            written(&by_value(&wanted)),
            "{case}"
        );
    }
}

#[test]
fn without_the_ccda() {
    let mut of = example("full");
    of.retain(|(rel, _)| !rel.ends_with(".xml"));
    assert_eq!(detect(&borrowed(&of), Edition::Server), Ok(0.97));
    let read = read_of(&of, &ask(Edition::Server));
    assert_eq!(
        said(&read),
        [
            "The export doesn't name the clinic, so its records are labelled \"CareSpace clinic\". Rename the \
             source to the clinic's name.",
            "The export has no carespace_ccd.xml, so only its lab results and documents were read (no visits, \
             medications, problems or vitals).",
        ]
    );
    let data = data_of(&read);
    let mut kinds: Vec<&str> = list(get(&data, "events"))
        .iter()
        .map(|e| text(get(e, "k")))
        .collect();
    kinds.sort_unstable();
    kinds.dedup();
    assert_eq!(kinds, ["document", "lab", "labitem"]);
    assert_eq!(read.took, ["api/lab_results.json", "api/lab_panels.json"]);
}

fn export(results: &str, panels: &str) -> Vec<(String, Vec<u8>)> {
    let wrapped = |rows: &str| format!("{{\"data\": [{rows}]}}").into_bytes();
    vec![
        ("api/lab_results.json".to_owned(), wrapped(results)),
        ("api/lab_panels.json".to_owned(), wrapped(panels)),
    ]
}

fn result(more: &str) -> String {
    format!(
        "{{\"name\": \"HGB\", \"value\": {{\"value\": \"9\", \"unit\": \"g/dL\"}}, \
         \"observationDateTz\": \"2026-03-02T08:30:00\", \"labPanelRecordId\": 1{more}}}"
    )
}

/// A limit is a number to compare with; where there is none, and no flag of the report's own, none is made up
#[test]
fn rule_b_hash() {
    let flag = |results: String| {
        let read = read_of(&export(&results, ""), &ask(Edition::Server));
        let data = data_of(&read);
        let point = item(get(item(get(&data, "labs"), 0), "pts"), 0).clone();
        (
            json::write(item(&point, 1), PYTHON),
            text(item(&point, 4)).to_owned(),
        )
    };
    let limits = |of: &str| result(&format!(", \"referenceRange\": {{{of}}}"));
    assert_eq!(
        flag(limits("\"lowerLimit\": 10")),
        ("9".to_owned(), "L".to_owned())
    );
    // 0 is a limit, and an empty object none
    assert_eq!(
        flag(limits("\"upperLimit\": 0")),
        ("9".to_owned(), "H".to_owned())
    );
    assert_eq!(flag(limits("")), ("9".to_owned(), String::new()));
    // what tells one visit from another is hashed as rule B has it: trimmed and lower-cased, and empty for 0
    let keys = |performer: &str| {
        let of = chart(&table(
            "ENCOUNTERS",
            &["Encounter", "Performer", "Encounter date"],
            &[&["99214", performer, "2026-03-02"]],
        ));
        let data = data_of(&read_of(&of, &ask(Edition::Server)));
        events(&data, "visit")
            .map(|e| text(get(e, "key")).to_owned())
            .collect::<Vec<_>>()
    };
    assert_eq!(keys("Dr. Avery"), keys("  dr. avery "));
    assert_ne!(keys("Dr. Avery"), keys("Dr. Blair"));
    assert_eq!(keys("").len(), 1);
}

fn table(title: &str, headers: &[&str], rows: &[&[&str]]) -> String {
    let cells = |tag: &str, of: &[&str]| -> String {
        of.iter().map(|c| format!("<{tag}>{c}</{tag}>")).collect()
    };
    let body: String = rows
        .iter()
        .map(|row| format!("<tr>{}</tr>", cells("td", row)))
        .collect();
    format!(
        "<component><section><title>{title}</title><text><table><tr>{}</tr>{body}</table></text></section></component>",
        cells("th", headers)
    )
}

fn document(org: &str, sections: &str) -> Vec<u8> {
    format!(
        "<ClinicalDocument xmlns=\"urn:hl7-org:v3\"><effectiveTime value=\"20261101\"/><custodian><assignedCustodian>\
         <representedCustodianOrganization><name>{org}</name></representedCustodianOrganization></assignedCustodian>\
         </custodian><component><structuredBody>{sections}</structuredBody></component></ClinicalDocument>"
    )
    .into_bytes()
}

fn chart(sections: &str) -> Vec<(String, Vec<u8>)> {
    let mut of = export("", "");
    of.push((
        "carespace_ccd.xml".to_owned(),
        document("Maple Grove Clinic", sections),
    ));
    of
}

#[test]
fn a_medicine_without_a_date_is_said() {
    let of = chart(&table(
        "MEDICATIONS",
        &["Medications", "Date", "Status"],
        &[
            &["Placebex", "", "Active"],
            &["Fictorin", "Unknown", "Active"],
            &["Examplo", "", "Entered in error"],
        ],
    ));
    let read = read_of(&of, &ask(Edition::Server));
    let note = |name: &str, what: &str| {
        format!(
            "carespace_ccd.xml: left out {name}: it has no start date{what}. Add it under Medications, with the date \
             it was started, to keep it."
        )
    };
    assert_eq!(
        said(&read),
        [note("Placebex", ""), note("Fictorin", " Sanguity can read")]
    );
    assert_eq!(events(&data_of(&read), "med").count(), 0);
}

/// The source and the tag a caller names are on the records in place of the export's own
#[test]
fn org_and_tag_as_build_py_calls_it() {
    let mut a = ask(Edition::Server);
    a.org = Some("Lakeshore Oncology".to_owned());
    a.tag = Some("onc".to_owned());
    let read = read_of(&example("full"), &a);
    let data = data_of(&read);
    assert_eq!(
        text(get(&data, "source")),
        "CareSpace export · Lakeshore Oncology"
    );
    let days: Vec<&str> = events(&data, "lab").map(|e| text(get(e, "src"))).collect();
    assert_eq!(days, ["onc"; 3]);
    assert!(events(&data, "labitem").all(|e| text(get(e, "sub")) == "Lakeshore Oncology"));
    let points = list(get(&data, "labs"))
        .iter()
        .flat_map(|s| list(get(s, "pts")));
    let mut tags: Vec<&str> = points.map(|p| text(item(p, 6))).collect();
    tags.dedup();
    assert_eq!(tags, ["onc"]);
}

#[test]
fn an_upload_without_the_two_files_is_none() {
    let not = "This isn't a CareSpace export: there's no api/lab_results.json with api/lab_panels.json beside it.";
    for of in [
        &[][..],
        &[("api/lab_results.json", &b"{}"[..])][..],
        &[("api/lab_panels.json", &b"{}"[..])][..],
    ] {
        assert_eq!(detect(of, Edition::Server), Ok(0.0));
        assert_eq!(refusal(parse(of, Edition::Server)), not);
    }
}

#[test]
fn a_file_over_25_mb() {
    let mut of = export("", "");
    let cap = 25 * 1024 * 1024;
    for (len, said) in [
        (cap, String::new()),
        (
            cap + 1,
            "api/lab_results.json is larger than 25 MB, too large for a portal export.".to_owned(),
        ),
    ] {
        if let Some((_, raw)) = of.first_mut() {
            raw.resize(len, b' ');
        }
        assert_eq!(refusal(parse(&borrowed(&of), Edition::Server)), said);
    }
}

#[test]
fn a_file_that_cant_be_read() {
    let locked: Arc<dyn Open> = Arc::new(Locked);
    let panels: Arc<dyn Open> = Arc::new(Bytes(b"{}".to_vec()));
    let of = Files::new(vec![
        ("api/lab_results.json".to_owned(), locked),
        ("api/lab_panels.json".to_owned(), panels),
    ]);
    let sure = |edition| (IMPORTER.detect)(&of, &ask(edition), &mut budget());
    assert_eq!(sure(Edition::Server), Ok(0.0));
    assert_eq!(sure(Edition::Phone), Err(Stop::Unreadable));
    let got = (IMPORTER.parse)(&of, &ask(Edition::Server), &mut budget());
    assert_eq!(got.err(), Some(Stop::Unreadable));
    // one that is gone starts with nothing
    let gone: Arc<dyn Open> = Arc::new(Gone);
    let of = Files::new(vec![
        ("api/lab_results.json".to_owned(), Arc::clone(&gone)),
        ("api/lab_panels.json".to_owned(), gone),
    ]);
    for edition in [Edition::Server, Edition::Phone] {
        let got = (IMPORTER.detect)(&of, &ask(edition), &mut budget());
        assert_eq!(got, Ok(0.0));
    }
}

/// Documents are read by their paths' order, in whatever order the upload lists them
#[test]
fn documents_are_in_the_order_of_their_names() {
    let mut of = export("", "");
    for title in ["b", "a"] {
        let name = format!("documents/2026-03-01_T_{title}.pdf");
        of.push((name, Vec::new()));
    }
    let data = data_of(&read_of(&of, &ask(Edition::Server)));
    let ids: Vec<&str> = events(&data, "document")
        .map(|e| text(get(e, "key")))
        .collect();
    assert_eq!(
        ids,
        [
            "carespace:document/2026-03-01_T_a.pdf",
            "carespace:document/2026-03-01_T_b.pdf"
        ]
    );
}

/// A phone says each kind of thing left out once, with the names the file gives them
#[test]
fn what_a_phone_keeps_of_a_note() {
    let undated = |name: &str| format!("{{\"name\": \"{name}\"}}");
    let of = export(&[undated("HGB"), undated("WBC")].join(","), "");
    let read = read_of(&of, &ask(Edition::Phone));
    let what: Vec<&Vec<String>> = read
        .warnings
        .iter()
        .filter_map(|w| match w {
            Warning::LeftOut { what, .. } => Some(what),
            _ => None,
        })
        .collect();
    assert_eq!(what, [&vec!["HGB".to_owned(), "WBC".to_owned()]]);
}

/// An export whose clinic's name is long, and is written into each of `n` records of one kind
fn long_name(n: usize, kind: &str) -> Vec<(String, Vec<u8>)> {
    let org = "n".repeat(20_000);
    let numbered: Vec<String> = (0..n).map(|i| format!("p{i}")).collect();
    let day = |i: usize| {
        format!(
            "{}-{:02}-{:02}",
            2000 + i / 336,
            1 + i / 28 % 12,
            1 + i % 28
        )
    };
    let days: Vec<String> = (0..n).map(day).collect();
    let (title, headers) = match kind {
        "problems" => ("PROBLEMS", ["Problem", "Date Observed"]),
        "meds" => ("MEDICATIONS", ["Medications", "Date"]),
        "visits" => ("ENCOUNTERS", ["Encounter", "Encounter date"]),
        _ => ("VITAL SIGNS", ["Value", "Date Recorded"]),
    };
    let first = |i: usize| match kind {
        "vitals" => "1",
        _ => numbered.get(i).map_or("", String::as_str),
    };
    let sections = if kind == "vitals" {
        let rows: Vec<[&str; 3]> = (0..n)
            .map(|i| {
                [
                    "Heart rate",
                    first(i),
                    days.get(i).map_or("", String::as_str),
                ]
            })
            .collect();
        let rows: Vec<&[&str]> = rows.iter().map(|r| &r[..]).collect();
        table(title, &["Observation", "Value", "Date Recorded"], &rows)
    } else {
        let rows: Vec<[&str; 2]> = (0..n)
            .map(|i| [first(i), days.get(i).map_or("", String::as_str)])
            .collect();
        let rows: Vec<&[&str]> = rows.iter().map(|r| &r[..]).collect();
        table(title, &headers, &rows)
    };
    let mut of = export("", "");
    // weights the C-CDA's entries give, and documents named by their day: each holds the name once more
    let sections = match kind {
        "weights" => {
            let entry = |day: &String| {
                format!(
                    "<entry><observation><code code=\"29463-7\"/><effectiveTime value=\"{}\"/>\
                     <value value=\"80\" unit=\"kg\"/></observation></entry>",
                    day.replace('-', "")
                )
            };
            let entries: String = days.iter().map(entry).collect();
            format!("<component><section>{entries}</section></component>")
        }
        "documents" => {
            let named =
                |(i, day): (usize, &String)| (format!("documents/{day}_T_{i}x.pdf"), Vec::new());
            of.extend(days.iter().enumerate().map(named));
            String::new()
        }
        _ => sections,
    };
    of.push(("carespace_ccd.xml".to_owned(), document(&org, &sections)));
    of
}

fn within(of: &[(String, Vec<u8>)], limits: Limits) -> Result<(), Stop> {
    let files = files(&borrowed(of));
    (IMPORTER.parse)(&files, &ask(Edition::Server), &mut Budget::new(limits)).map(|_| ())
}

/// A clinic's name of 20,000 characters goes into each record: 300 of them hold 6 MB of it, over 3 MB and under 40 MB.
/// The files themselves are far smaller, and a string's size is the same on 32 bits.
#[test]
fn what_is_written_into_each_record_is_held() {
    let holding = |bytes: u64| Limits {
        held_bytes: bytes,
        ..Limits::default()
    };
    for kind in [
        "problems",
        "meds",
        "visits",
        "vitals",
        "weights",
        "documents",
    ] {
        let of = long_name(300, kind);
        assert_eq!(
            within(&of, holding(3_000_000)),
            Err(Stop::Refused(Refusal::OverLimit)),
            "{kind}"
        );
        assert_eq!(within(&of, holding(40_000_000)), Ok(()), "{kind}");
    }
    // the same of a tag the caller names, which each point of a series holds
    let results: Vec<String> = (0..300)
        .map(|i| result(&format!(", \"id\": {i}")).replace("\"9\"", &format!("\"{i}\"")))
        .collect();
    let of = export(&results.join(","), "");
    let mut a = ask(Edition::Server);
    a.tag = Some("t".repeat(20_000));
    let got = (IMPORTER.parse)(
        &files(&borrowed(&of)),
        &a,
        &mut Budget::new(holding(3_000_000)),
    );
    assert_eq!(got.err(), Some(Stop::Refused(Refusal::OverLimit)));
}

/// A limit on the work is reached by rows, whatever they hold
#[test]
fn rows_are_counted_as_work() {
    let of = long_name(300, "problems");
    let limits = Limits {
        cells: 1_000,
        ..Limits::default()
    };
    assert_eq!(within(&of, limits), Err(Stop::Refused(Refusal::OverLimit)));
    assert_eq!(within(&of, Limits::default()), Ok(()));
    // 1,000 files of no document's name are one cell each as the export's files are found, and one more as documents
    let mut of = export("", "");
    of.extend((0..1_000).map(|i| (format!("documents/{i}.txt"), Vec::new())));
    let limits = |cells| Limits {
        cells,
        ..Limits::default()
    };
    assert_eq!(
        within(&of, limits(1_600)),
        Err(Stop::Refused(Refusal::OverLimit))
    );
    assert_eq!(within(&of, limits(3_000)), Ok(()));
}

/// The least of a limit that lets an export be read, to `near`, as `a` asks for it
fn least(of: &[(String, Vec<u8>)], a: &Ask, near: u64, limit: fn(u64) -> Limits) -> u64 {
    let files = files(&borrowed(of));
    let (mut short, mut enough) = (0, 1 << 30);
    while enough - short > near {
        let mid = (short + enough) / 2;
        let mut b = Budget::new(limit(mid));
        if (IMPORTER.parse)(&files, a, &mut b).is_ok() {
            enough = mid;
        } else {
            short = mid;
        }
    }
    enough
}

/// The least memory a limit can allow, to 10 KB
fn least_held(of: &[(String, Vec<u8>)]) -> u64 {
    least(of, &ask(Edition::Server), 10_000, |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    })
}

/// The least work a limit can allow
fn least_work(of: &[(String, Vec<u8>)], a: &Ask) -> u64 {
    least(of, a, 100, |cells| Limits {
        cells,
        ..Limits::default()
    })
}

/// 5,000 results make a row each in their report: over twice what the same results take where their day is none, so
/// that they make no rows. What a row holds of its own is counted on both widths.
#[test]
fn the_rows_of_a_report_are_held() {
    let results = |day: &str| {
        let one = format!("{{\"name\": \"n\", \"observationDate\": \"{day}\"}}");
        export(&vec![one; 5_000].join(","), "")
    };
    let (rows, none) = (
        least_held(&results("2026-03-02")),
        least_held(&results("2026")),
    );
    assert!(rows > 2 * none, "{rows} {none}");
}

/// Lab results numbered from 0, each made by `one`
fn results(n: usize, one: impl Fn(usize) -> String) -> String {
    (0..n).map(one).collect::<Vec<_>>().join(",")
}

/// A result of the test `name` with `value`, on the day numbered `i`
fn numbered(i: usize, name: &str, value: &str) -> String {
    let day = format!(
        "{}-{:02}-{:02}",
        2000 + i / 336,
        1 + i / 28 % 12,
        1 + i % 28
    );
    format!(
        "{{\"name\": \"{name}\", \"value\": {{\"value\": {value}}}, \"observationDate\": \"{day}\", \
         \"labPanelRecordId\": 1}}"
    )
}

/// A panel's name is written into every series whose results it gave
#[test]
fn a_panels_name_is_held_for_each_series() {
    let long = format!("{{\"id\": 1, \"testName\": \"{}\"}}", "p".repeat(20_000));
    let of = export(&results(300, |i| numbered(0, &format!("t{i}"), "1")), &long);
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    // 300 series of a name of 20,000 characters are 6 MB, and the one report of them takes far less
    assert_eq!(
        within(&of, limits(3_000_000)),
        Err(Stop::Refused(Refusal::OverLimit))
    );
    assert_eq!(within(&of, limits(40_000_000)), Ok(()));
}

/// The files of an upload, each by its path
type Upload = Vec<(String, Vec<u8>)>;

/// A name of 64,000 characters is 1,000 cells each time it is gone through: with 200 records of it, over 150,000 more
/// than with a short one
#[test]
fn long_names_are_counted_as_work_for_each_record() {
    let (long, short) = ("n".repeat(64_000), "n".to_owned());
    let plain = ask(Edition::Server);
    let more = |of: &dyn Fn(&str) -> Upload, a: &Ask| {
        least_work(&of(&long), a) - least_work(&of(&short), a)
    };
    let panel = |name: &str, days: bool| {
        let panel = format!("{{\"id\": 1, \"testName\": \"{name}\"}}");
        let day = |i| if days { i } else { 0 };
        export(&results(200, |i| numbered(day(i), "n", "1")), &panel)
    };
    // once for each result, and once more for each day's report, which writes it out four times over
    let work = more(&|name| panel(name, false), &plain);
    assert!(work > 150_000, "panel: {work}");
    let work = more(&|name| panel(name, true), &plain);
    assert!(work > 900_000, "panel by day: {work}");
    // the clinic's name, as each kind of record has it
    for (title, headers, first) in [
        ("PROBLEMS", ["Problem", "Date Observed"], None),
        ("MEDICATIONS", ["Medications", "Date"], None),
        ("ENCOUNTERS", ["Encounter", "Encounter date"], None),
        (
            "VITAL SIGNS",
            ["Observation", "Date Recorded"],
            Some("Body weight"),
        ),
    ] {
        let of = |org: &str| {
            let cells: Vec<[String; 3]> = (0..200)
                .map(|i| {
                    let day = format!("{}-{:02}-{:02}", 2000 + i / 28, 1, 1 + i % 28);
                    let name = first.map_or_else(|| format!("p{i}"), str::to_owned);
                    [name, day, "1".to_owned()]
                })
                .collect();
            let cells: Vec<[&str; 3]> = cells
                .iter()
                .map(|[a, b, c]| [a.as_str(), b.as_str(), c.as_str()])
                .collect();
            let rows: Vec<&[&str]> = cells.iter().map(|row| &row[..]).collect();
            let headers = [headers[0], headers[1], "Value"];
            let mut of = export("", "");
            let document = document(org, &table(title, &headers, &rows));
            of.push(("carespace_ccd.xml".to_owned(), document));
            of
        };
        let work = more(&of, &plain);
        // a weight is not gone through for its source
        if first.is_none() {
            assert!(work > 150_000, "{title}: {work}");
        }
    }
    let documents = |org: &str| {
        let mut of = long_name(0, "problems");
        of.retain(|(rel, _)| !rel.ends_with(".xml"));
        of.push(("carespace_ccd.xml".to_owned(), document(org, "")));
        let named = |i| (format!("documents/2026-03-02_T_{i}x.pdf"), Vec::new());
        of.extend((0..200).map(named));
        of
    };
    let work = more(&documents, &plain);
    assert!(work > 150_000, "documents: {work}");
    // a lab series apart by its unit takes the clinic's name, for each of its results
    let apart = |org: &str| {
        let unit = |i| if i == 0 { "g" } else { "mol" };
        let mut of = export(
            &results(200, |i| {
                numbered(0, "n", &format!("1, \"unit\": \"{}\"", unit(i)))
            }),
            "",
        );
        of.push(("carespace_ccd.xml".to_owned(), document(org, "")));
        of
    };
    // as the point's tag and again in the series' name
    let work = more(&apart, &plain);
    assert!(work > 390_000, "apart: {work}");
    // the tag the caller names, on each point
    let mut tagged = ask(Edition::Server);
    tagged.tag = Some(long.clone());
    let of = export(&results(200, |i| numbered(i, "n", "1")), "");
    let work = least_work(&of, &tagged) - least_work(&of, &plain);
    assert!(work > 150_000, "tag: {work}");
    let readings: Vec<[String; 2]> = (0..200)
        .map(|i| {
            [
                format!("2026-{:02}-{:02}", 1 + i / 28, 1 + i % 28),
                "60".to_owned(),
            ]
        })
        .collect();
    let rows: Vec<[&str; 3]> = readings
        .iter()
        .map(|[day, value]| ["Heart rate", day.as_str(), value.as_str()])
        .collect();
    let rows: Vec<&[&str]> = rows.iter().map(|row| &row[..]).collect();
    let of = chart(&table(
        "VITAL SIGNS",
        &["Observation", "Date Recorded", "Value"],
        &rows,
    ));
    let work = least_work(&of, &tagged) - least_work(&of, &plain);
    assert!(work > 150_000, "tag of vital signs: {work}");
}

/// 200 encounters of one day each have the day's 200 procedures: 40,000 cells more than over 200 days
#[test]
fn a_days_procedures_are_counted_for_each_of_its_encounters() {
    let of = |same: bool| {
        let day = |i: usize| {
            let i = if same { 0 } else { i };
            format!("{}-01-{:02}", 2000 + i / 28, 1 + i % 28)
        };
        let named: Vec<[String; 2]> = (0..200).map(|i| [format!("p{i}"), day(i)]).collect();
        let rows: Vec<[&str; 2]> = named
            .iter()
            .map(|[a, b]| [a.as_str(), b.as_str()])
            .collect();
        let rows: Vec<&[&str]> = rows.iter().map(|row| &row[..]).collect();
        chart(&format!(
            "{}{}",
            table(
                "PROCEDURES",
                &["Description", "Date and Time (Range)"],
                &rows
            ),
            table("ENCOUNTERS", &["Encounter", "Encounter date"], &rows),
        ))
    };
    let plain = ask(Edition::Server);
    let (same, apart) = (
        least_work(&of(true), &plain),
        least_work(&of(false), &plain),
    );
    assert!(same > apart + 30_000, "{same} {apart}");
}

/// What was read of the lab results is let go of before the chart's records are made, and the chart's tree before the
/// documents are: the largest of each alone is nearly what the two together take
#[test]
fn what_has_been_read_is_let_go_of() {
    // 300 records of a name of 20,000 characters: 6 MB, over what anything before them takes
    let chart_only = long_name(300, "problems");
    let mut both = chart_only.clone();
    let filler = results(3_000, |_| {
        format!("{{\"more\": \"{}\"}}", "f".repeat(1_000))
    });
    if let Some((_, raw)) = both.first_mut() {
        *raw = format!("{{\"data\": [{filler}]}}").into_bytes();
    }
    let (alone, together) = (least_held(&chart_only), least_held(&both));
    assert!(together < alone + 1_500_000, "{together} {alone}");

    let documents = long_name(300, "documents");
    let mut both = documents.clone();
    if let Some((_, raw)) = both.last_mut() {
        let filled = String::from_utf8_lossy(raw).replace(
            "<structuredBody>",
            &format!("<structuredBody><x>{}</x>", "f".repeat(3_000_000)),
        );
        *raw = filled.into_bytes();
    }
    let (alone, together) = (least_held(&documents), least_held(&both));
    assert!(together < alone + 1_500_000, "{together} {alone}");
}

/// An export whose C-CDA has these sections and names the clinic `org`
fn charted(org: &str, sections: &str) -> Vec<(String, Vec<u8>)> {
    let mut of = export("", "");
    of.push(("carespace_ccd.xml".to_owned(), document(org, sections)));
    of
}

/// A table of `n` rows under the title, its cells made by `row`
fn rows_of(title: &str, headers: &[&str], n: usize, row: impl Fn(usize) -> Vec<String>) -> String {
    let made: Vec<Vec<String>> = (0..n).map(row).collect();
    let cells: Vec<Vec<&str>> = made
        .iter()
        .map(|row| row.iter().map(String::as_str).collect())
        .collect();
    let rows: Vec<&[&str]> = cells.iter().map(Vec::as_slice).collect();
    table(title, headers, &rows)
}

/// Allergies with ids of their own, which say whose they are
fn allergies(n: usize) -> String {
    let entries: String = (0..n)
        .map(|i| {
            format!(
                "<entry><act><id root=\"1.2.4\" extension=\"a{i}\"/><statusCode code=\"active\"/>\
                 <entryRelationship typeCode=\"SUBJ\"><observation><participant typeCode=\"CSM\"><participantRole>\
                 <playingEntity><code code=\"c{i}\" displayName=\"n{i}\"/></playingEntity></participantRole>\
                 </participant></observation></entryRelationship></act></entry>"
            )
        })
        .collect();
    format!(
        "<component><section><code code=\"48765-2\"/><title>ALLERGIES</title>{entries}</section></component>"
    )
}

/// 200 allergies keyed by their ids name the clinic as their source twice each: in the record and in what says whose
/// it is
#[test]
fn whose_a_record_is_is_held_and_counted() {
    let (long, short) = ("n".repeat(20_000), "n");
    let of = |org: &str| charted(org, &allergies(200));
    let held = least_held(&of(&long)) - least_held(&of(short));
    assert!(held > 7_000_000, "{held}");
    let long = "n".repeat(64_000);
    let plain = ask(Edition::Server);
    let work = least_work(&of(&long), &plain) - least_work(&of(short), &plain);
    assert!(work > 390_000, "{work}");
}

/// Each series takes 1,700 bytes beside what is in it: 2,000 tests of their own names take that much more than 2,000
/// results of one
#[test]
fn each_series_is_held() {
    let of = |own: bool| {
        let name = |i| format!("t{}", if own { i } else { 10_000 });
        export(&results(2_000, |i| numbered(0, &name(i), "\"x\"")), "")
    };
    let held = least_held(&of(true)) - least_held(&of(false));
    assert!(held > 2_000 * 1_700, "{held}");
}

/// A result whose value is a text takes 200 bytes and its words beside its row, and one with no value only its row
#[test]
fn text_results_are_held() {
    let words = "w".repeat(5_000);
    let of = |value: &str| {
        let value = format!("\"{value}\"");
        export(&results(1_000, |i| numbered(i, "n", &value)), "")
    };
    // 5 MB of words as read, in the rows, in the report's detail and in the series
    let held = least_held(&of(&words)) - least_held(&of(""));
    assert!(held > 18_000_000, "{held}");
}

/// A day's procedures are kept by their day, put together once and then written into each visit of the day, coming or
/// past: 2 MB of names is held five times over
#[test]
fn procedures_and_the_visits_of_their_day_are_held() {
    let long = "p".repeat(20_000);
    let procedures = |title: &str| {
        rows_of(title, &["Description", "Date and Time (Range)"], 100, |i| {
            vec![format!("{long}{i}"), "2036-01-01".to_owned()]
        })
    };
    let visit = |title: &str| {
        rows_of(title, &["Encounter date"], 1, |_| {
            vec!["2036-01-01".to_owned()]
        })
    };
    let of = |procedures_title: &str, visit_title: &str| {
        let sections = format!("{}{}", procedures(procedures_title), visit(visit_title));
        charted("Clinic", &sections)
    };
    // read, but none of them kept: a section of another title
    let read = least_held(&of("OTHER", "OTHERS"));
    let kept = least_held(&of("PROCEDURES", "OTHERS"));
    assert!(kept > read + 1_900_000, "{kept} {read}");
    let visited = least_held(&of("PROCEDURES", "ENCOUNTERS"));
    assert!(visited > kept + 5_500_000, "{visited} {kept}");
}

/// The names of medicines with no date are kept for the note that names them, each twice
#[test]
fn undated_medicines_are_held() {
    let long = "m".repeat(20_000);
    let of = |status: &str| {
        let medicines = rows_of("MEDICATIONS", &["Medications", "Status"], 300, |i| {
            vec![format!("{long}{i}"), status.to_owned()]
        });
        charted("Clinic", &medicines)
    };
    // those entered in error are passed over, and the others named: 6 MB of names, twice
    let held = least_held(&of("Active")) - least_held(&of("Entered in error"));
    assert!(held > 11_000_000, "{held}");
}
