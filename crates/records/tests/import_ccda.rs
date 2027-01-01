//! C-CDA health summaries: loading, sections, lab results and vital signs, held to what 0.4.2 gives for the same files

use std::io::Cursor;
use std::sync::Arc;

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Options, Style, Value};
use records::Edition;
use records::import::ccda::{IMPORTER, Out, Record, header_org, load, time};
use records::import::people;
use records::import::{
    Ask, Budget, Files, Limits, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};

const TABLE: &str = include_str!("data/ccda.tsv");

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

fn detect(of: &[(&str, &[u8])]) -> Result<f64, Stop> {
    (IMPORTER.detect)(&files(of), &ask(Edition::Server), &mut budget())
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
        max_depth: 32,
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
            Warning::LeftOut { text, .. } => ("LeftOut", text.as_str()),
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
    let mut told: Vec<&Rel> = read.notes.told.iter().map(|(rel, _)| rel).collect();
    told.sort_unstable();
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
        ("told", strings(told.iter().map(|s| s.as_str()))),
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

fn row(name: &str, args: &Value, given: &Value) -> (String, String) {
    let first = item(args, 0);
    match name {
        "time" => {
            let got = time(text(first)).map_or(Value::Null, Value::Str);
            (json::write(&got, PYTHON), json::write(given, PYTHON))
        }
        "score" => {
            let head = text(first);
            let raw = if text(item(args, 1)) == "utf-16" {
                let units = std::iter::once(0xfeff).chain(head.encode_utf16());
                units.flat_map(u16::to_le_bytes).collect()
            } else {
                head.as_bytes().to_vec()
            };
            let got = detect(&[("a.xml", &raw)]).map_or(Value::Null, Value::Float);
            (json::write(&got, PYTHON), json::write(given, PYTHON))
        }
        "org" => {
            let got = Value::Str(header_org(text(first).as_bytes()));
            (json::write(&got, PYTHON), json::write(given, PYTHON))
        }
        _ => {
            let of: Vec<(&str, &[u8])> = list(first)
                .iter()
                .map(|file| (text(item(file, 0)), text(item(file, 1)).as_bytes()))
                .collect();
            let edition = if text(item(args, 1)) == "phone" {
                Edition::Phone
            } else {
                Edition::Server
            };
            let got = match parse(&of, edition) {
                Ok(read) => answer(&read),
                Err(Stop::Refused(refusal)) => {
                    object(vec![("refused", Value::Str(refusal.said(edition)))])
                }
                Err(Stop::Unreadable) => Value::Null,
            };
            (
                json::write(&got, PYTHON),
                json::write(&expected(given), PYTHON),
            )
        }
    }
}

#[test]
fn table_matches() {
    let mut rows = 0;
    for (at, line) in TABLE.lines().enumerate() {
        let mut parts = line.split('\t');
        let name = parts.next().unwrap_or_default();
        let args = read_json(parts.next().unwrap_or_default());
        let given = read_json(parts.next().unwrap_or_default());
        let (got, wanted) = row(name, &args, &given);
        assert_eq!(got, wanted, "line {}: {name}", at + 1);
        rows += 1;
    }
    assert_eq!(rows, 356);
}

const DECLARED: &str = " contains a DOCTYPE or ENTITY declaration. Health summaries never need one, and it can be used \
                        to attack the server, so the file was not read.";
const NO_DOCUMENT: &str = "No C-CDA document was found. Upload the XML health summary from your patient portal (often \
                           called \"Download my record\" or a CCD).";

#[test]
fn refused_ccdas_in_the_same_words() {
    let truncated = "truncated.xml is not well-formed XML (no element found: line 12, column 0). The file may be cut \
                     short or damaged; try downloading it from the portal again.";
    let cases = [
        (
            "billion-laughs.xml",
            format!("billion-laughs.xml{DECLARED}"),
        ),
        (
            "external-entity.xml",
            format!("external-entity.xml{DECLARED}"),
        ),
        ("not-ccda.xml", NO_DOCUMENT.to_owned()),
        ("notes.xml", NO_DOCUMENT.to_owned()),
        ("truncated.xml", truncated.to_owned()),
    ];
    for (name, said) in cases {
        let raw = fixture(&format!("ccda/{name}"));
        assert!(!raw.is_empty(), "{name}");
        let got = refusal(parse(&[(name, &raw)], Edition::Server));
        assert_eq!(got, said, "{name}");
    }
}

#[test]
fn times() {
    assert_eq!(time("20260314").as_deref(), Some("2026-03-14T12:00:00"));
    assert_eq!(
        time("202603141530-0500").as_deref(),
        Some("2026-03-14T15:30:00-05:00")
    );
    assert_eq!(time("20260230"), None);
    assert_eq!(time("2026031"), None);
    assert_eq!(time(""), None);
}

#[test]
fn scores() {
    let ccd = b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\"><templateId root=\"2.16.840.1.113883.10.20.22.1.2\"/>";
    let cda = b"<x:ClinicalDocument xmlns:x=\"urn:hl7-org:v3\">";
    let other = b"<ClinicalDocument>";
    assert_eq!(detect(&[("a.xml", ccd)]), Ok(0.95));
    assert_eq!(detect(&[("a.XML", cda)]), Ok(0.6));
    assert_eq!(detect(&[("folder.d/noextension", other)]), Ok(0.3));
    assert_eq!(detect(&[("a.pdf", ccd)]), Ok(0.0));
    assert_eq!(detect(&[("a.xml", b"<ClinicalDocuments/>")]), Ok(0.0));
    assert_eq!(detect(&[("a.xml", other), ("b.cda", ccd)]), Ok(0.95));
    let mut far = vec![b' '; 8192];
    far.extend_from_slice(ccd);
    assert_eq!(detect(&[("a.xml", &far)]), Ok(0.0));
}

/// On a server a file that can't be opened is passed over while the upload is only being looked at
#[test]
fn a_file_that_cant_be_read() {
    let locked = || {
        let open: Arc<dyn Open> = Arc::new(Locked);
        Files::new(vec![("a.xml".to_owned(), open)])
    };
    let detect = |edition| (IMPORTER.detect)(&locked(), &ask(edition), &mut budget());
    assert_eq!(detect(Edition::Server), Ok(0.0));
    assert_eq!(detect(Edition::Phone), Err(Stop::Unreadable));
    for edition in [Edition::Server, Edition::Phone] {
        let got = (IMPORTER.parse)(&locked(), &ask(edition), &mut budget());
        assert!(matches!(got, Err(Stop::Unreadable)));
    }
}

/// A file there is or is not, as its size and its opening say
struct Gone {
    size: Result<u64, OpenError>,
    raw: Option<Vec<u8>>,
}

impl Open for Gone {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        match &self.raw {
            Some(raw) => Ok(Box::new(Cursor::new(raw))),
            None => Err(OpenError::Missing),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.size
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn only_a_file_whose_size_says_it_is_missing_is_passed_over() {
    let raw = fixture("ccda/maple-grove-ccd.xml");
    let took = |gone: Gone| {
        let there: Arc<dyn Open> = Arc::new(Bytes(raw.clone()));
        let gone: Arc<dyn Open> = Arc::new(gone);
        let files = Files::new(vec![
            ("a.xml".to_owned(), there),
            ("b.xml".to_owned(), gone),
        ]);
        (IMPORTER.parse)(&files, &ask(Edition::Server), &mut budget()).map(|read| read.took)
    };
    let missing = Gone {
        size: Err(OpenError::Missing),
        raw: Some(raw.clone()),
    };
    assert_eq!(took(missing), Ok(vec!["a.xml".to_owned()]));
    let not_opened = Gone {
        size: Ok(1),
        raw: None,
    };
    assert_eq!(took(not_opened), Err(Stop::Unreadable));
    // while the upload is only being looked at, a missing file is passed over on a phone too
    let open: Arc<dyn Open> = Arc::new(Gone {
        size: Err(OpenError::Missing),
        raw: None,
    });
    let files = Files::new(vec![("a.xml".to_owned(), open)]);
    let seen = (IMPORTER.detect)(&files, &ask(Edition::Phone), &mut budget());
    assert_eq!(seen, Ok(0.0));
}

const HEADER: &str = "<ClinicalDocument xmlns=\"urn:hl7-org:v3\"><custodian><assignedCustodian>\
    <representedCustodianOrganization><name> Maple  Grove </name></representedCustodianOrganization>\
    </assignedCustodian></custodian>";

#[test]
fn header_org_reads_no_body() {
    let broken = format!("{HEADER}<component><oops></component></ClinicalDocument>");
    assert_eq!(header_org(broken.as_bytes()), "Maple Grove");
    assert_eq!(
        header_org(format!("{HEADER}<oops></x>").as_bytes()),
        "",
        "broken before the body"
    );
    let many = format!("{HEADER}{}</ClinicalDocument>", "<a/>".repeat(25_000));
    assert_eq!(header_org(many.as_bytes()), "Maple Grove");
    let names: String = (0..30).map(|n| format!(" n{n}=\"\"")).collect();
    let many = format!("<a{names}/>").repeat(19_000);
    let heavy = HEADER.replace("<custodian>", &format!("{many}<custodian>")) + "<component>";
    assert_eq!(
        header_org(heavy.as_bytes()),
        "",
        "a header of over 32 MiB of tree"
    );
    assert_eq!(header_org(b"<a><custodian/></a>"), "");
}

fn document(body: &str) -> Vec<u8> {
    format!("<ClinicalDocument xmlns=\"urn:hl7-org:v3\">{body}</ClinicalDocument>").into_bytes()
}

fn loaded(raw: &[u8], edition: Edition) -> Result<String, Stop> {
    let mut b = budget();
    load(&"a.xml".to_owned(), raw, &ask(edition), &mut b).map(|doc| doc.org)
}

#[test]
fn a_tree_over_320_mib_is_refused() {
    let said = |on: &str| {
        format!(
            "a.xml would take {on} to read than a health summary does (over 320 MB), so it was not read."
        )
    };
    let raw = document(&"<a b=\"\"/>".repeat(730_000));
    assert_eq!(
        refusal(loaded(&raw, Edition::Server)),
        said("more of the server's memory")
    );
    let phone = refusal_in(loaded(&raw, Edition::Phone), Edition::Phone);
    assert_eq!(phone, said("more memory"));
    let raw = document(&"<a b=\"\"/>".repeat(600_000));
    assert_eq!(loaded(&raw, Edition::Server), Ok(String::new()));
}

#[test]
fn the_size_and_the_tags_are_counted() {
    let mut raw = document("");
    raw.resize(25 * 1024 * 1024, b' ');
    assert_eq!(loaded(&raw, Edition::Server), Ok(String::new()));
    raw.push(b' ');
    let large = "a.xml is larger than 25 MB, too large for a health summary.";
    assert_eq!(refusal(loaded(&raw, Edition::Server)), large);
    assert_eq!(refusal(parse(&[("a.xml", &raw)], Edition::Server)), large);
    // the two tags round them are the other four
    let raw = document(&format!("<!--{}-->", "<".repeat(2_999_997)));
    assert_eq!(loaded(&raw, Edition::Server), Ok(String::new()));
    let raw = document(&format!("<!--{}-->", "<".repeat(2_999_998)));
    assert_eq!(
        refusal(loaded(&raw, Edition::Server)),
        "a.xml holds more than 3,000,000 tags, far more than a health summary does, so it was not read."
    );
}

#[test]
fn what_else_is_refused() {
    let cases: [(Vec<u8>, &str); 5] = [
        (
            b"<?xml version=\"1.0\" encoding=\"utf-32\"?><a/>".to_vec(),
            "multi-byte encodings are not supported",
        ),
        (
            b"<?xml version=\"1.0\" encoding=\"no-such\"?><a/>".to_vec(),
            "a.xml can't be read: it says it's written in a text encoding Sanguity doesn't know.",
        ),
        (
            b"<a/>".to_vec(),
            "a.xml is XML but not an HL7 C-CDA ClinicalDocument.",
        ),
        (
            document(&"<a>".repeat(1001)),
            "a.xml is nested deeper than a health summary is, so it was not read.",
        ),
        (
            document(&format!("<{}/>", "n".repeat(70_000))),
            "a.xml has a tag or a line far longer than a health summary does, so it was not read.",
        ),
    ];
    for (raw, said) in cases {
        assert_eq!(refusal(loaded(&raw, Edition::Server)), said);
    }
    let bad = b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\">";
    let got = refusal(parse(
        &[("a.xml", bad), ("b.xml", b"<ClinicalDocument/>")],
        Edition::Server,
    ));
    assert_eq!(
        got,
        "None of the C-CDA documents could be read. a.xml is not well-formed XML (no element found: line 1, column \
         41). The file may be cut short or damaged; try downloading it from the portal again. b.xml is XML but not \
         an HL7 C-CDA ClinicalDocument."
    );
}

fn events(data: &Value) -> impl Iterator<Item = &Value> {
    list(get(data, "events")).iter()
}

#[test]
fn three_lab_days_in_maple_grove() {
    let maple = fixture("ccda/maple-grove-ccd.xml");
    let river = fixture("ccda/riverbend-visit.xml");
    let got = parse(
        &[
            ("maple-grove-ccd.xml", &maple),
            ("riverbend-visit.xml", &river),
        ],
        Edition::Server,
    );
    assert!(got.is_ok());
    let data = got.as_ref().map(data_of).unwrap_or(Value::Null);
    let days: Vec<(&str, &str, &str)> = events(&data)
        .filter(|e| text(get(e, "k")) == "lab")
        .map(|e| {
            (
                text(get(e, "t")),
                text(get(e, "title")),
                text(get(e, "key")),
            )
        })
        .collect();
    assert_eq!(
        days,
        [
            (
                "2026-03-02T08:10:00-05:00",
                "5 lab results · Maple Grove Clinic",
                "ccda:h:64b9f108e2de4371"
            ),
            (
                "2026-06-10T07:45:00-05:00",
                "1 lab result · Maple Grove Clinic",
                "ccda:h:5fdc5dcc9a739046"
            ),
            (
                "2026-08-14T22:35:00",
                "2 lab results · Riverbend Health",
                "ccda:h:a177210fb925a04b"
            ),
        ]
    );
    let series: Vec<(&str, &str)> = list(get(&data, "labs"))
        .iter()
        .take(2)
        .map(|s| (text(get(s, "name")), text(get(s, "key"))))
        .collect();
    assert_eq!(
        series,
        [
            ("Hemoglobin", "loinc:718-7"),
            ("Blood pressure, diastolic", "loinc:8462-4")
        ]
    );
}

/// A name in the narrative is put together once and counted each time it is used
#[test]
fn one_narrative_named_by_every_panel_stops() {
    let organizer = "<organizer><code><originalText><reference value=\"#n\"/></originalText></code></organizer>";
    let body = format!(
        "<component><section><code code=\"30954-2\"/><text><td ID=\"n\">{}</td></text><entry>{}</entry></section>\
         </component>",
        "x".repeat(1 << 20),
        organizer.repeat(4_000)
    );
    let got = parse(&[("a.xml", &document(&body))], Edition::Server);
    assert_eq!(got.err(), Some(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn an_organizers_day_off_the_calendar_is_noted_for_each_reading() {
    let obs = "<component><observation/></component>";
    let body = format!(
        "<component><section><code code=\"8716-3\"/><entry><organizer><effectiveTime value=\"20260230\"/>{}\
         </organizer></entry></section></component>",
        obs.repeat(3)
    );
    let got = parse(&[("a.xml", &document(&body))], Edition::Server);
    assert_eq!(got.map(|read| read.notes.impossible.len()), Ok(3));
}

#[test]
fn a_headers_elements_are_counted() {
    let many = "<a/>".repeat(20_000);
    let late = HEADER.replace("<custodian>", &format!("{many}<custodian>")) + "<component>";
    assert_eq!(header_org(late.as_bytes()), "");
}

/// A document of one Results section holding these organizers
fn results_of(organizers: &str) -> Vec<u8> {
    document(&format!(
        "<component><section><code code=\"30954-2\"/><entry>{organizers}</entry></section></component>"
    ))
}

/// An organizer of one observation
fn one_result(time: &str, code: &str, value: &str, more: &str) -> String {
    format!(
        "<organizer><component><observation>{code}<effectiveTime value=\"{time}\"/>{value}{more}</observation>\
         </component></organizer>"
    )
}

const SODIUM: &str = "<code displayName=\"Marker X\" code=\"L1\" codeSystem=\"1.2\"/>";

fn pq(value: &str, unit: &str) -> String {
    format!("<value value=\"{value}\" unit=\"{unit}\"/>")
}

/// Each series' name with its unit and how many points it has
fn series_of(raw: &[u8]) -> Vec<(String, String, usize)> {
    let read = parse(&[("a.xml", raw)], Edition::Server);
    let data = read.as_ref().map(data_of).unwrap_or(Value::Null);
    list(get(&data, "labs"))
        .iter()
        .map(|s| {
            (
                text(get(s, "name")).to_owned(),
                text(get(s, "unit")).to_owned(),
                list(get(s, "pts")).len(),
            )
        })
        .collect()
}

fn one_series(unit: &str, points: usize) -> Vec<(String, String, usize)> {
    vec![("Marker X".to_owned(), unit.to_owned(), points)]
}

#[test]
fn a_result_read_twice_is_one() {
    let at = |time: &str, code: &str, unit: &str| one_result(time, code, &pq("140", unit), "");
    let twice = |a: String, b: String| series_of(&results_of(&format!("{a}{b}")));
    let minute = "202603020810";
    // to the minute
    assert_eq!(
        twice(
            at("20260302081001", SODIUM, "mmol/L"),
            at("20260302081059", SODIUM, "mmol/L")
        ),
        one_series("mmol/L", 1)
    );
    // one of the two gives no unit, or no code
    let plain = "<code displayName=\"Marker X\"/>";
    for (a, b) in [
        (at(minute, SODIUM, "mmol/L"), at(minute, SODIUM, "")),
        (at(minute, SODIUM, ""), at(minute, SODIUM, "mmol/L")),
        (at(minute, SODIUM, "mmol/L"), at(minute, plain, "mmol/L")),
        (at(minute, plain, ""), at(minute, SODIUM, "")),
        (at(minute, SODIUM, ""), at(minute, plain, "mmol/L")),
    ] {
        assert_eq!(twice(a, b).iter().map(|s| s.2).sum::<usize>(), 1);
    }
    // another code is another test, in the same series
    let other = "<code displayName=\"Marker X\" code=\"L2\" codeSystem=\"1.2\"/>";
    assert_eq!(
        twice(at(minute, SODIUM, "mmol/L"), at(minute, other, "mmol/L")),
        one_series("mmol/L", 2)
    );
    // a unit written another way is the same unit's series
    assert_eq!(
        twice(
            at(minute, SODIUM, "mg/dL"),
            at("202603030810", SODIUM, "MG / DL")
        ),
        one_series("mg/dL", 2)
    );
}

#[test]
fn a_unit_in_a_range_is_one_word() {
    let value =
        "<value xmlns:x=\"http://www.w3.org/2001/XMLSchema-instance\" x:type=\"ST\">4</value>";
    let range = |text: &str| {
        format!(
            "<referenceRange><observationRange><text>{text}</text></observationRange></referenceRange>"
        )
    };
    let of = |text: &str| {
        series_of(&results_of(&one_result(
            "2026",
            SODIUM,
            value,
            &range(text),
        )))
    };
    assert_eq!(of("3.5-5.1 mmol/L"), one_series("mmol/L", 1));
    assert_eq!(of("3.5-5.1 mmol per L"), one_series("", 1));
}

#[test]
fn the_listed_translation_tells_a_name_apart() {
    let loinc = "codeSystem=\"2.16.840.1.113883.6.1\"";
    let code = format!(
        "<code displayName=\"Creatinine\" code=\"L1\" codeSystem=\"1.2\"><translation code=\"1-1\" {loinc}/>\
         <translation code=\"2345-7\" {loinc}/></code>"
    );
    let raw = results_of(&one_result("2026", &code, &pq("1", "mg/dL"), ""));
    let names: Vec<String> = series_of(&raw).into_iter().map(|s| s.0).collect();
    assert_eq!(names, ["Glucose, Blood"]);
}

#[test]
fn the_first_weight_of_a_minute_stands() {
    let weight = |kg: &str| {
        format!(
            "<observation><code code=\"29463-7\"/><effectiveTime value=\"202603020810\"/>\
             <value value=\"{kg}\" unit=\"[lb_av]\"/></observation>"
        )
    };
    let raw = document(&format!(
        "<component><section><code code=\"8716-3\"/><entry>{}</entry><entry>{}</entry></section></component>",
        weight("150"),
        weight("160")
    ));
    let read = parse(&[("a.xml", &raw)], Edition::Server);
    let data = read.as_ref().map(data_of).unwrap_or(Value::Null);
    let weights = list(get(&data, "clinicWeights"));
    assert_eq!(weights.len(), 1);
    assert_eq!(
        item(item(&data_of_weights(&data), 0), 1),
        &Value::Float(150.0)
    );
}

fn data_of_weights(data: &Value) -> Value {
    get(data, "clinicWeights").clone()
}

#[test]
fn files_are_read_by_name() {
    let raw = results_of("");
    let got = parse(&[("b.ccd", &raw), ("a.xml", &raw)], Edition::Server);
    assert_eq!(
        got.map(|read| read.took),
        Ok(vec!["a.xml".to_owned(), "b.ccd".to_owned()])
    );
    assert_eq!(detect(&[("b.ccd", &raw)]), Ok(0.6));
}

#[test]
fn twenty_sections_are_named_and_the_rest_counted() {
    let sections: String = (10..31)
        .map(|n| format!("<component><section><title>S{n}</title><entry/></section></component>"))
        .collect();
    let read = parse(&[("a.xml", &document(&sections))], Edition::Server);
    let said = read.as_ref().map(warnings_of).unwrap_or_default();
    let skipped = said.first().map(|(_, text)| *text).unwrap_or_default();
    assert!(skipped.contains("S29 (1 entry) and 1 more."), "{skipped}");
    assert!(!skipped.contains("S30"), "{skipped}");
}

#[test]
fn a_key_asked_for_twice_is_noted() {
    let mut out = Out::default();
    assert_eq!(out.unique("ccda:1".to_owned(), &[]), "ccda:1");
    assert!(out.shared.is_empty());
    assert!(out.unique("ccda:1".to_owned(), &[]).starts_with("ccda:h:"));
    assert!(out.shared.contains("ccda:1"));
}

#[test]
fn what_is_kept_is_held() {
    let limits = Limits {
        held_bytes: 1000,
        ..Limits::default()
    };
    let title = "x".repeat(2000);
    let record = Record {
        t: "2026",
        title: &title,
        ..Record::default()
    };
    let got = Out::default().add(record, &mut Budget::new(limits));
    assert_eq!(got, Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn nothing_of_the_file_is_shown() {
    let raw = b"<ClinicalDocument xmlns=\"urn:hl7-org:v3\"><Zebediah></ClinicalDocument>";
    let got = parse(&[("Zebediah.xml", raw)], Edition::Server);
    assert!(got.is_err());
    let shown = format!("{:?}", got.err());
    assert!(!shown.contains("Zebediah"), "{shown}");
    let read = parse(
        &[("a.xml", &fixture("ccda/maple-grove-ccd.xml"))],
        Edition::Server,
    );
    let shown = format!("{:?}", read.ok());
    assert!(!shown.contains("Maple"), "{shown}");
    let refused = Refusal::OverLimit;
    assert_eq!(format!("{refused:?}"), "OverLimit");
}

proptest! {
    #![proptest_config(ProptestConfig { failure_persistence: None, ..ProptestConfig::with_cases(400) })]

    #[test]
    fn any_bytes_no_panic(raw in proptest::collection::vec(any::<u8>(), 0..600)) {
        header_org(&raw);
        prop_assert!(parse(&[("a.xml", &raw)], Edition::Server).is_err());
    }

    #[test]
    fn a_changed_document_no_panic(at in 0usize..8000, cut in 0usize..40, put in ".{0,12}") {
        let mut raw = fixture("ccda/maple-grove-ccd.xml");
        let at = at.min(raw.len());
        let end = (at + cut).min(raw.len());
        raw.splice(at..end, put.bytes());
        header_org(&raw);
        let got = parse(&[("a.xml", &raw)], Edition::Server);
        prop_assert!(got.is_ok() || matches!(got, Err(Stop::Refused(_))));
    }
}

/// The tree and the text of a document, which its reading holds beside its records
fn held_to_read(raw: &[u8]) -> usize {
    let mut b = budget();
    let tree =
        load(&"a.xml".to_owned(), raw, &ask(Edition::Server), &mut b).map(|doc| doc.tree.held());
    tree.unwrap_or_default() + raw.len()
}

fn within(raw: &[u8], limits: Limits) -> Result<(), Stop> {
    let files = files(&[("a.xml", raw)]);
    (IMPORTER.parse)(&files, &ask(Edition::Server), &mut Budget::new(limits)).map(|_| ())
}

/// A time to the minute that no other number under 40,000 has
fn minute(i: usize) -> String {
    format!(
        "2026{:02}{:02}{:02}{:02}",
        1 + i / 40_320,
        1 + i / 1440 % 28,
        i / 60 % 24,
        i % 60
    )
}

/// Room for a document's tree and text and `least` bytes for each of its records is not enough; for three times that
/// it is. (A record is smaller where a pointer is.)
#[test]
fn what_each_record_takes_is_held() {
    let organizers: String = (0..5_000)
        .map(|i| one_result(&minute(i), "", &pq("1", ""), ""))
        .collect();
    let observations: String = (0..5_000)
        .map(|i| {
            format!(
                "<component><observation><code displayName=\"n{i}\"/><effectiveTime value=\"2026\"/>\
                 <value value=\"1\"/></observation></component>"
            )
        })
        .collect();
    let series = format!("<organizer>{observations}</organizer>");
    let undated = format!(
        "<organizer><component>{}</component></organizer>",
        "<observation/>".repeat(50_000)
    );
    let (dated, empty) = if cfg!(target_pointer_width = "32") {
        (1_800, 110)
    } else {
        (2_300, 150)
    };
    for (organizers, least, records) in [
        (organizers, dated, 5_000),
        (series, 1_400, 5_000),
        (undated, empty, 50_000),
    ] {
        let raw = results_of(&organizers);
        let limits = |each: usize| Limits {
            held_bytes: u64::try_from(held_to_read(&raw) + each * records).unwrap_or(u64::MAX),
            ..Limits::default()
        };
        assert_eq!(
            within(&raw, limits(least)),
            Err(Stop::Refused(Refusal::OverLimit))
        );
        assert_eq!(within(&raw, limits(3 * least)), Ok(()));
    }
}

/// An element inside others is read once for each of them that is put into words, and counted each time
#[test]
fn nested_elements_are_counted_each_time_they_are_read() {
    let mut organizers = String::new();
    for i in 0..200 {
        organizers = format!(
            "<organizer><component><observation><effectiveTime value=\"2026\"/><value value=\"{i}\"/>\
             </observation></component><performer>{organizers}</performer></organizer>"
        );
    }
    let nested = |tag: &str| {
        let mut sections = String::new();
        for _ in 0..300 {
            sections = format!("<section><entry/><{tag}>{sections}</{tag}></section>");
        }
        document(&format!("<component>{sections}</component>"))
    };
    let limits = Limits {
        cells: 20_000,
        ..Limits::default()
    };
    // result sections one inside another, each gone over for its organizers
    let mut results = String::new();
    for _ in 0..300 {
        results = format!("<section><code code=\"30954-2\"/>{results}</section>");
    }
    let results = document(&format!("<component>{results}</component>"));
    // few elements with much text among them
    let mut wordy = String::new();
    for _ in 0..50 {
        wordy = format!(
            "<section><entry/><title>{}{wordy}</title></section>",
            "x ".repeat(5_000)
        );
    }
    let wordy = document(&format!("<component>{wordy}</component>"));
    // one narrative named by every section
    let section =
        "<section><code><originalText><reference value=\"#n\"/></originalText></code></section>";
    let named = document(&format!(
        "<component><section><text><td ID=\"n\">{}</td></text></section>{}</component>",
        "x".repeat(1 << 16),
        section.repeat(100)
    ));
    for raw in [
        results_of(&organizers),
        nested("title"),
        nested("text"),
        results,
        wordy,
        named,
    ] {
        assert_eq!(within(&raw, Limits::default()), Ok(()));
        assert_eq!(within(&raw, limits), Err(Stop::Refused(Refusal::OverLimit)));
    }
}
