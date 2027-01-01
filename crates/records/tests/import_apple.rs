//! Apple Health exports, held to what 0.4.2 gives for the same files, and to the memory and time they take

use std::io::Cursor;
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Options, Style, Value};
use records::Edition;
use records::import::apple::IMPORTER;
use records::import::fhir::FhirRefusal;
use records::import::people;
use records::import::{
    Ask, Budget, Files, Limits, Notes, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};

const TABLE: &str = include_str!("data/apple.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

const EXPORT: &str = "apple_health_export/export.xml";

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

/// A file that gives a byte at each read
struct Trickle(Vec<u8>);

struct ByOne<'a>(&'a [u8]);

impl std::io::Read for ByOne<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match (self.0.split_first(), buf.first_mut()) {
            (Some((&byte, rest)), Some(slot)) => {
                *slot = byte;
                self.0 = rest;
                Ok(1)
            }
            _ => Ok(0),
        }
    }
}

impl Open for Trickle {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(ByOne(&self.0)))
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

fn one(open: impl Open + 'static) -> Files {
    let open: Arc<dyn Open> = Arc::new(open);
    Files::new(vec![(EXPORT.to_owned(), open)])
}

fn now() -> DateTime {
    DateTime {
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
    }
}

fn ask(edition: Edition, cycle: bool) -> Ask {
    let mut ask = Ask::new(edition, now());
    ask.cycle = cycle;
    ask
}

fn parse_with(of: &Files, limits: Limits) -> Result<Read, Stop> {
    let mut budget = Budget::new(limits);
    (IMPORTER.parse)(of, &ask(Edition::Server, false), &mut budget)
}

fn parse_files(of: &Files) -> Result<Read, Stop> {
    parse_with(of, Limits::default())
}

fn parse(xml: &str) -> Result<Read, Stop> {
    parse_files(&files(&[(EXPORT, xml.as_bytes())]))
}

fn document(body: &str) -> String {
    format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<HealthData locale=\"en_US\">\n{body}</HealthData>\n"
    )
}

fn record(kind: &str, start: &str, end: &str, value: &str, unit: &str, source: &str) -> String {
    format!(
        "<Record type=\"{kind}\" sourceName=\"{source}\" unit=\"{unit}\" startDate=\"{start}\" endDate=\"{end}\" \
         value=\"{value}\"/>\n"
    )
}

fn steps(day: &str, n: &str, source: &str) -> String {
    let at = format!("{day} 10:00:00 -0500");
    record(
        "HKQuantityTypeIdentifierStepCount",
        &at,
        &at,
        n,
        "count",
        source,
    )
}

/// The words of a refusal, as that edition says them
fn words(stop: Stop, edition: Edition) -> String {
    match stop {
        Stop::Refused(refusal) => refusal.said(edition),
        Stop::Unreadable => "unreadable".to_owned(),
    }
}

fn refusal<T>(got: Result<T, Stop>) -> String {
    got.err()
        .map(|stop| words(stop, Edition::Server))
        .unwrap_or_default()
}

const ENTITIES: &str = "This export.xml declares XML entities, which Apple Health exports never do; it was refused \
                        rather than expanded.";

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

fn watch_of(read: &Read) -> Value {
    get(&data_of(read), "watch").clone()
}

/// The points of one metric, as JSON
fn points(read: &Read, key: &str) -> String {
    let watch = watch_of(read);
    let found = list(get(&watch, "metrics"))
        .iter()
        .find(|m| text(get(m, "key")) == key);
    found.map_or_else(String::new, |m| json::write(get(m, "pts"), PYTHON))
}

fn said_of(read: &Read) -> Vec<&str> {
    read.warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(text)
            | Warning::Check(text)
            | Warning::NotRead { text, .. }
            | Warning::LeftOut { text, .. } => text.as_str(),
        })
        .collect()
}

fn sorted<'a>(of: impl Iterator<Item = &'a Rel>) -> Value {
    let mut of: Vec<&str> = of.map(String::as_str).collect();
    of.sort_unstable();
    strings(of)
}

/// A parse as the table writes it
fn answer(read: &Read) -> Value {
    // a file a note says wasn't read counts as not read, whatever else says it was looked at
    let told: Vec<&Rel> = read.notes.told.iter().map(|(rel, _)| rel).collect();
    let whose = read
        .notes
        .whose
        .iter()
        .map(|p| strings([p.name.as_str(), p.born.as_str()]))
        .collect();
    let waves = read.waves.iter().map(|w| w.to_value()).collect();
    object(vec![
        ("data", data_of(read)),
        ("warnings", strings(said_of(read))),
        ("waves", Value::Array(waves)),
        (
            "took",
            sorted(read.took.iter().filter(|rel| !told.contains(rel))),
        ),
        ("told", sorted(read.notes.told.iter().map(|(rel, _)| rel))),
        ("passed_over", sorted(read.notes.passed_over.iter())),
        ("unsure", sorted(read.notes.unsure.iter())),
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
    let told = out
        .get("told")
        .map(|v| list(v).to_vec())
        .unwrap_or_default();
    if let Some(took) = out.get_mut("took") {
        let left = list(took).iter().filter(|rel| !told.contains(rel));
        *took = Value::Array(left.cloned().collect());
    }
    Value::Object(out)
}

fn upload(of: &Value) -> Files {
    let named: Vec<(&str, &[u8])> = list(of)
        .iter()
        .map(|file| (text(item(file, 0)), text(item(file, 1)).as_bytes()))
        .collect();
    files(&named)
}

/// What the importer gives for a row of the table, and what the row says it does
fn row(name: &str, args: &Value, given: &Value) -> (String, String) {
    let of = upload(item(args, 0));
    if name == "find" {
        let a = ask(Edition::Server, false);
        let mut b = Budget::new(Limits::default());
        let detect = (IMPORTER.detect)(&of, &a, &mut b).unwrap_or(-1.0);
        let reads = IMPORTER
            .reads
            .and_then(|reads| reads(&of, &a, &mut b).ok())
            .unwrap_or_default();
        let exports = IMPORTER
            .exports
            .and_then(|exports| exports(&of, &a, &mut b).ok())
            .unwrap_or_default();
        let exports: Vec<(Rel, Value)> = exports
            .into_iter()
            .map(|(root, its)| (root, sorted(its.iter())))
            .collect();
        let got = object(vec![
            ("detect", Value::Float(detect)),
            ("reads", sorted(reads.iter())),
            (
                "exports",
                object(
                    exports
                        .iter()
                        .map(|(k, v)| (k.as_str(), v.clone()))
                        .collect(),
                ),
            ),
        ]);
        let sorted_keys = Style {
            sort_keys: true,
            ..PYTHON
        };
        return (
            json::write(&got, sorted_keys),
            json::write(given, sorted_keys),
        );
    }
    let cycle = matches!(item(args, 1), Value::Bool(true));
    let edition = match item(args, 2) {
        Value::Bool(true) => Edition::Phone,
        _ => Edition::Server,
    };
    let mut budget = Budget::new(Limits::default());
    let got = match (IMPORTER.parse)(&of, &ask(edition, cycle), &mut budget) {
        Ok(read) => answer(&read),
        Err(stop) => object(vec![("error", Value::Str(words(stop, edition)))]),
    };
    (
        json::write(&got, PYTHON),
        json::write(&expected(given), PYTHON),
    )
}

/// The rows of these names that differ, and how many there were
fn differing(names: &[&str]) -> (Vec<String>, usize) {
    let mut differ = Vec::new();
    let mut seen = 0;
    for (at, line) in TABLE.lines().enumerate() {
        let mut fields = line.split('\t');
        let name = fields.next().unwrap_or_default();
        if !names.contains(&name) {
            continue;
        }
        seen += 1;
        let args = read_json(fields.next().unwrap_or_default());
        let given = read_json(fields.next().unwrap_or_default());
        let (got, want) = row(name, &args, &given);
        if got != want {
            let same = got.bytes().zip(want.bytes()).take_while(|(a, b)| a == b);
            let from = same.count().saturating_sub(100);
            let cut = |s: &str| {
                String::from_utf8_lossy(s.as_bytes().get(from..).unwrap_or_default())
                    .chars()
                    .take(300)
                    .collect::<String>()
            };
            differ.push(format!(
                "row {}\n  got  {}\n  want {}",
                at + 1,
                cut(&got),
                cut(&want)
            ));
        }
    }
    (differ, seen)
}

fn held_to(names: &[&str], rows: usize) {
    let (differ, seen) = differing(names);
    assert!(seen >= rows, "{seen} rows");
    let first: Vec<&str> = differ.iter().take(6).map(String::as_str).collect();
    assert!(
        differ.is_empty(),
        "{} of {seen} differ\n{}",
        differ.len(),
        first.join("\n")
    );
}

#[test]
fn recorded_apple() {
    held_to(&["recorded"], 6);
}

#[test]
fn made_uploads_give_what_the_server_gives() {
    held_to(&["parse"], 250);
}

#[test]
fn the_exports_files_are_found_as_the_server_finds_them() {
    held_to(&["find"], 28);
}

#[test]
fn an_uploads_files_are_counted_as_they_are_put_with_their_export() {
    let xml = document("");
    let of = files(&[(EXPORT, xml.as_bytes())]);
    let none = Limits {
        cells: 0,
        ..Limits::default()
    };
    let got = IMPORTER
        .exports
        .map(|exports| exports(&of, &ask(Edition::Server, false), &mut Budget::new(none)).err());
    assert_eq!(got, Some(Some(Stop::Refused(Refusal::OverLimit))));
}

#[test]
fn the_accepted_doctype() {
    let xml = format!(
        "<?xml version=\"1.0\"?>\n<!DOCTYPE HealthData [\n<!ELEMENT HealthData (Record*)>\n\
         <!ATTLIST Record type CDATA #REQUIRED sourceName CDATA \"declared\">\n]>\n<HealthData>{}</HealthData>",
        steps("2026-03-02", "7", "Watch")
    );
    let read = parse(&xml);
    assert_eq!(
        read.as_ref().map(|r| points(r, "steps")),
        Ok("[[\"2026-03-02\", 7]]".to_owned())
    );
}

#[test]
fn an_entity_in_it_is_refused() {
    let declared = "<?xml version=\"1.0\"?>\n<!DOCTYPE HealthData [\n<!ENTITY a \"aaaaaaaa\">\n<!ENTITY b \"&a;&a;\">\n]>\n\
                    <HealthData>&b;</HealthData>";
    assert_eq!(refusal(parse(declared)), ENTITIES);
    let external = "<!DOCTYPE HealthData [<!ENTITY x SYSTEM \"file:///etc/passwd\">]><HealthData>&x;</HealthData>";
    assert_eq!(refusal(parse(external)), ENTITIES);
    // wherever the bytes stand, and however the reads cut them
    for xml in [
        document("<!-- <!ENTITY -->"),
        document("<![CDATA[<!ENTITY]]>"),
    ] {
        assert_eq!(refusal(parse(&xml)), ENTITIES);
        assert_eq!(
            refusal(parse_files(&one(Trickle(xml.into_bytes())))),
            ENTITIES
        );
    }
    // a parameter entity the reader refuses itself
    let reference = "<!DOCTYPE HealthData [ %p; ]><HealthData/>";
    assert_eq!(refusal(parse(reference)), ENTITIES);
    let clean = document("<!-- <!ENTIT -->");
    assert!(parse_files(&one(Trickle(clean.into_bytes()))).is_ok());
}

#[test]
fn per_day_sums_dont_count_two_devices_twice() {
    let xml = document(
        &[
            steps("2026-03-02", "100", "Phone"),
            steps("2026-03-02", "50", "Phone"),
            steps("2026-03-02", "120", "Watch"),
        ]
        .concat(),
    );
    let read = parse(&xml);
    assert_eq!(
        read.as_ref().map(|r| points(r, "steps")),
        Ok("[[\"2026-03-02\", 150]]".to_owned())
    );
}

#[test]
fn sleep_stages() {
    let sleep = |from: &str, to: &str, stage: &str| {
        record(
            "HKCategoryTypeIdentifierSleepAnalysis",
            &format!("{from} -0500"),
            &format!("{to} -0500"),
            &format!("HKCategoryValueSleepAnalysis{stage}"),
            "",
            "Watch",
        )
    };
    let xml = document(
        &[
            sleep("2026-03-02 23:00:00", "2026-03-03 07:00:00", "InBed"),
            sleep("2026-03-02 23:00:00", "2026-03-03 01:00:00", "AsleepCore"),
            // half of it inside the one before
            sleep("2026-03-03 00:30:00", "2026-03-03 01:30:00", "AsleepDeep"),
            sleep("2026-03-03 01:30:00", "2026-03-03 02:00:00", "Awake"),
            sleep("2026-03-03 02:00:00", "2026-03-03 03:00:00", "AsleepREM"),
        ]
        .concat(),
    );
    let read = parse(&xml);
    let read = read.as_ref();
    let day = |v: &str| format!("[[\"2026-03-03\", {v}]]");
    assert_eq!(read.map(|r| points(r, "sleep_h")), Ok(day("3.5")));
    assert_eq!(read.map(|r| points(r, "sleep_light_min")), Ok(day("120.0")));
    assert_eq!(read.map(|r| points(r, "sleep_deep_min")), Ok(day("30.0")));
    assert_eq!(read.map(|r| points(r, "sleep_rem_min")), Ok(day("60.0")));
    assert_eq!(read.map(|r| points(r, "sleep_awake_min")), Ok(day("30.0")));
}

#[test]
fn a_span_of_nine_days_is_no_total() {
    let span = |to: &str| {
        record(
            "HKQuantityTypeIdentifierStepCount",
            "2026-03-01 10:00:00 -0500",
            to,
            "80",
            "count",
            "Watch",
        )
    };
    let read = parse(&document(&span("2026-03-10 10:00:00 -0500")));
    assert_eq!(read.as_ref().map(|r| points(r, "steps")), Ok(String::new()));
    assert!(read.is_ok_and(|r| said_of(&r).iter().any(|w| w.starts_with(
        "Skipped 1 step, distance or active energy record spanning more than 8 days"
    ))));
    let read = parse(&document(&span("2026-03-09 10:00:00 -0500")));
    assert!(read.is_ok_and(|r| points(&r, "steps").starts_with("[[\"2026-03-01\", 6]")));
}

/// Python's `sum` keeps what each addition loses: adding one at a time gives another average here
#[test]
fn a_days_average_pressure_is_of_the_whole_sum() {
    let pressure = |minute: u32, sys: &str| {
        let at = format!("2026-03-02 10:{minute:02}:00 +0000");
        let part = |kind: &str, value: &str| {
            record(
                &format!("HKQuantityTypeIdentifierBloodPressure{kind}"),
                &at,
                &at,
                value,
                "mmHg",
                "Cuff",
            )
        };
        part("Systolic", sys) + &part("Diastolic", "80")
    };
    let body = [pressure(1, "1e16"), pressure(2, "3"), pressure(3, "-1e16")].concat();
    let read = parse(&document(&body));
    assert_eq!(
        read.as_ref().map(|r| points(r, "bp_sys")),
        Ok("[[\"2026-03-02\", 1.0]]".to_owned())
    );
}

#[test]
fn updated_is_the_clock_given() {
    let mut a = ask(Edition::Server, false);
    a.now = DateTime {
        hour: 1,
        minute: 30,
        second: 5,
        micro: 250,
        offset: Some(Offset(7200, 0)),
        ..now()
    };
    let of = files(&[(EXPORT, document("").as_bytes())]);
    let read = (IMPORTER.parse)(&of, &a, &mut Budget::new(Limits::default()));
    assert_eq!(
        read.map(|r| json::write(get(&watch_of(&r), "updated"), PYTHON)),
        Ok("\"2026-12-31T23:30:05+00:00\"".to_owned())
    );
}

#[test]
fn a_file_that_cant_be_read_stops_the_parse() {
    let mut b = Budget::new(Limits::default());
    for edition in [Edition::Server, Edition::Phone] {
        let got = (IMPORTER.parse)(&one(Locked), &ask(edition, false), &mut b);
        assert_eq!(got.err(), Some(Stop::Unreadable));
    }
    let server = (IMPORTER.detect)(&one(Locked), &ask(Edition::Server, false), &mut b);
    assert_eq!(server, Ok(0.0));
    let phone = (IMPORTER.detect)(&one(Locked), &ask(Edition::Phone, false), &mut b);
    assert_eq!(phone, Err(Stop::Unreadable));
}

#[test]
fn a_document_past_the_readers_limits_is_refused_in_words() {
    let deep = document(&"<a>".repeat(1001));
    assert_eq!(
        refusal(parse(&deep)),
        "This export.xml is nested more than 1000 levels deep, so it wasn't read."
    );
    let mut limits = Limits::default();
    limits.xml.attributes = 2;
    let got = parse_with(
        &files(&[(EXPORT, document("<a b=\"1\" c=\"2\" d=\"3\"/>").as_bytes())]),
        limits,
    );
    assert_eq!(
        refusal(got),
        "This export.xml holds a tag or a line far longer than Apple Health writes, so it wasn't read."
    );
}

fn over(xml: &str, held: u64) -> Option<Stop> {
    let limits = Limits {
        held_bytes: held,
        ..Limits::default()
    };
    parse_with(&files(&[(EXPORT, xml.as_bytes())]), limits).err()
}

fn day_of(i: usize) -> String {
    format!(
        "{}-{:02}-{:02}",
        2000 + i / 336,
        1 + i / 28 % 12,
        1 + i % 28
    )
}

/// Bodies whose every part is something kept until the end
fn kept() -> Vec<(&'static str, String)> {
    let many = |f: &dyn Fn(usize) -> String| (0..4000).map(f).collect::<String>();
    let at = |i: usize| format!("{} {:02}:{:02}:00 +0000", day_of(i), i / 60 % 24, i % 60);
    let typed = |i: usize, kind: &str, value: &str, unit: &str| {
        record(kind, &at(i), &at(i), value, unit, "Watch")
    };
    let long = "n".repeat(2000);
    // a second apart, all of one day, each ending an hour after it starts
    let one_day = |i: usize, kind: &str, value: &str, unit: &str| {
        let time = format!("{:02}:{:02}", i / 60 % 60, i % 60);
        let (from, to) = (
            format!("2026-03-02 01:{time} +0000"),
            format!("2026-03-02 02:{time} +0000"),
        );
        record(kind, &from, &to, value, unit, "Watch")
    };
    // of a source of its own, with a long name
    let from = |i: usize, kind: &str, value: &str, unit: &str| {
        record(kind, &at(i), &at(i), value, unit, &format!("{long}{i}"))
    };
    vec![
        (
            "days",
            many(&|i| typed(i, "HKQuantityTypeIdentifierHeartRate", "60", "count/min")),
        ),
        (
            "sources",
            many(&|i| steps("2026-03-02", "1", &format!("{long}{i}"))),
        ),
        (
            "sleep",
            many(&|i| {
                typed(
                    i,
                    "HKCategoryTypeIdentifierSleepAnalysis",
                    "HKCategoryValueSleepAnalysisAsleep",
                    "",
                )
                .replace(
                    &format!("endDate=\"{}", at(i)),
                    &format!("endDate=\"{}", at(i + 1)),
                )
            }),
        ),
        (
            "workouts",
            many(&|i| {
                format!(
                    "<Workout workoutActivityType=\"Running\" startDate=\"{}\" endDate=\"{}\"/>\n",
                    at(i),
                    at(i)
                )
            }),
        ),
        (
            "pressure",
            many(&|i| {
                typed(
                    i,
                    "HKQuantityTypeIdentifierBloodPressureSystolic",
                    "120",
                    "mmHg",
                )
            }),
        ),
        (
            "temperature",
            many(&|i| typed(i, "HKQuantityTypeIdentifierBodyTemperature", "37", "degC")),
        ),
        (
            "glucose",
            many(&|i| typed(i, "HKQuantityTypeIdentifierBloodGlucose", "100", "mg/dL")),
        ),
        (
            "heights",
            many(&|i| typed(i, "HKQuantityTypeIdentifierHeight", "180", "cm")),
        ),
        (
            "rhythm",
            many(&|i| {
                typed(
                    i,
                    "HKCategoryTypeIdentifierIrregularHeartRhythmEvent",
                    "x",
                    "",
                )
            }),
        ),
        (
            "units",
            many(&|i| typed(i, "HKQuantityTypeIdentifierBodyMass", "1", &format!("u{i}"))),
        ),
        (
            "correlations",
            many(&|i| {
                let part = |k: &str| {
                    typed(
                        i,
                        &format!("HKQuantityTypeIdentifierBloodPressure{k}"),
                        "90",
                        "mmHg",
                    )
                };
                format!(
                    "<Correlation type=\"HKCorrelationTypeIdentifierBloodPressure\" startDate=\"{}\">{}{}</Correlation>\n",
                    at(i),
                    part("Systolic"),
                    part("Diastolic")
                )
            }),
        ),
        (
            "glucose of one day",
            many(&|i| one_day(i, "HKQuantityTypeIdentifierBloodGlucose", "100", "mg/dL")),
        ),
        (
            "glucose far apart",
            many(&|i| {
                let value = if i % 2 == 0 { "5" } else { "1500" };
                typed(
                    i / 2 * 2,
                    "HKQuantityTypeIdentifierBloodGlucose",
                    value,
                    "mg/dL",
                )
                .replace(":00 +0000", &format!(":{:02} +0000", i % 2))
            }),
        ),
        (
            "sleep of one day",
            many(&|i| {
                one_day(
                    i,
                    "HKCategoryTypeIdentifierSleepAnalysis",
                    "HKCategoryValueSleepAnalysisAsleep",
                    "",
                )
            }),
        ),
        (
            "temperature sources",
            many(&|i| from(i, "HKQuantityTypeIdentifierBodyTemperature", "37", "degC")),
        ),
        (
            "pressure record sources",
            many(&|i| {
                from(
                    i,
                    "HKQuantityTypeIdentifierBloodPressureSystolic",
                    "120",
                    "mmHg",
                )
            }),
        ),
        (
            "correlation sources",
            many(&|i| {
                let part = |k: &str| {
                    typed(
                        i,
                        &format!("HKQuantityTypeIdentifierBloodPressure{k}"),
                        "90",
                        "mmHg",
                    )
                };
                format!(
                    "<Correlation type=\"HKCorrelationTypeIdentifierBloodPressure\" sourceName=\"{long}{i}\" \
                     startDate=\"{}\">{}{}</Correlation>\n",
                    at(i),
                    part("Systolic"),
                    part("Diastolic")
                )
            }),
        ),
        (
            "glucose sources",
            many(&|i| from(i, "HKQuantityTypeIdentifierBloodGlucose", "100", "mg/dL")),
        ),
        (
            "height sources",
            many(&|i| from(i, "HKQuantityTypeIdentifierHeight", "180", "cm")),
        ),
        (
            "sleep sources",
            many(&|i| {
                from(
                    i,
                    "HKCategoryTypeIdentifierSleepAnalysis",
                    "HKCategoryValueSleepAnalysisAsleep",
                    "",
                )
                .replace(
                    &format!("endDate=\"{}", at(i)),
                    &format!("endDate=\"{}", at(i + 1)),
                )
            }),
        ),
        (
            "cycle sources",
            many(&|i| {
                from(
                    i,
                    "HKCategoryTypeIdentifierMenstrualFlow",
                    "HKCategoryValueMenstrualFlowMedium",
                    "",
                )
            }),
        ),
        (
            "cycle metadata",
            many(&|i| {
                typed(i, "HKCategoryTypeIdentifierMenstrualFlow", "1", "").replace(
                    "/>",
                    &format!("><MetadataEntry key=\"k\" value=\"{long}\"/></Record>"),
                )
            }),
        ),
        (
            "workout activities",
            many(&|i| {
                format!(
                    "<Workout workoutActivityType=\"{long}\" startDate=\"{}\" endDate=\"{}\"/>\n",
                    at(i),
                    at(i)
                )
            }),
        ),
        (
            "zone names",
            many(&|i| {
                let zone = "z".repeat(1 + i / 2);
                typed(i, "HKCategoryTypeIdentifierSleepAnalysis", "x", "").replace(
                    "/>",
                    &format!("><MetadataEntry key=\"HKTimeZone\" value=\"{zone}\"/></Record>"),
                )
            }),
        ),
        (
            "cycle",
            many(&|i| typed(i, "HKCategoryTypeIdentifierMenstrualFlow", "1", "")),
        ),
    ]
}

/// Four fifths of what the shapes of [`kept`] count as held, so that a part left uncounted lets one through. The
/// counts by value are of values half as large on a 32-bit build, so theirs is far under.
fn just_under(name: &str) -> u64 {
    match name {
        "days" => 2_900_000,
        "sources" => 8_500_000,
        "sleep" => 5_900_000,
        "workouts" => 6_000_000,
        "pressure" => 7_300_000,
        "temperature" => 4_000_000,
        "glucose" => 11_300_000,
        "heights" => 2_400_000,
        "rhythm" => 8_000_000,
        "units" => 3_000_000,
        "correlations" => 7_000_000,
        "glucose of one day" => 2_900_000,
        "glucose far apart" => 20_000_000,
        "sleep of one day" => 500_000,
        "cycle" => 9_300_000,
        "temperature sources" => 18_000_000,
        "pressure record sources" => 28_000_000,
        "correlation sources" => 21_000_000,
        "glucose sources" => 39_000_000,
        "height sources" => 16_000_000,
        "sleep sources" => 13_000_000,
        "cycle sources" => 30_000_000,
        "cycle metadata" => 24_000_000,
        "workout activities" => 60_000_000,
        "zone names" => 3_600_000,
        _ => 0,
    }
}

#[test]
fn what_is_kept_is_counted() {
    for (name, body) in kept() {
        let held = just_under(name);
        let xml = document(&body);
        let a = ask(Edition::Server, true);
        let limits = Limits {
            held_bytes: held,
            ..Limits::default()
        };
        let of = files(&[(EXPORT, xml.as_bytes())]);
        let got = (IMPORTER.parse)(&of, &a, &mut Budget::new(limits));
        assert_eq!(got.err(), Some(Stop::Refused(Refusal::OverLimit)), "{name}");
    }
    // the same record over and over is kept once
    let again = document(&steps("2026-03-02", "1", "Watch").repeat(20_000));
    assert_eq!(over(&again, 300_000), None);
    let reading = record(
        "HKQuantityTypeIdentifierBloodGlucose",
        "2026-03-02 10:00:00 +0000",
        "2026-03-02 10:00:00 +0000",
        "100",
        "mg/dL",
        "Watch",
    );
    assert_eq!(over(&document(&reading.repeat(20_000)), 300_000), None);
}

/// Health Records that can't be read within the limits stop the whole read: they aren't a warning
#[test]
fn health_records_past_the_budget_stop_the_read() {
    let observation = format!(
        "{{\"resourceType\":\"Observation\",\"id\":\"a\",\"status\":\"final\",\"effectiveDateTime\":\"2026-03-04\",\
         \"code\":{{\"text\":\"{}\"}},\"valueQuantity\":{{\"value\":90,\"unit\":\"mg/dL\"}}}}",
        "a".repeat(1 << 20)
    );
    let of = files(&[
        (EXPORT, document("").as_bytes()),
        (
            "apple_health_export/clinical-records/a.json",
            observation.as_bytes(),
        ),
    ]);
    let limits = Limits {
        held_bytes: 500_000,
        ..Limits::default()
    };
    assert_eq!(
        parse_with(&of, limits).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
}

/// A record not shaped as FHIR's fails the whole read on the server, and so here: it isn't a note
#[test]
fn a_health_record_of_another_shape_fails_the_read() {
    let bundle = br#"{"resourceType":"Bundle","entry":[{"fullUrl":5,"resource":{"resourceType":"Observation",
        "id":"a"}}]}"#;
    let of = files(&[
        (EXPORT, document("").as_bytes()),
        ("apple_health_export/clinical-records/a.json", bundle),
    ]);
    assert_eq!(
        parse_files(&of).err(),
        Some(Stop::Refused(Refusal::Fhir(FhirRefusal::Shape)))
    );
}

/// The least `held_bytes` the export is read within
fn least(xml: &str) -> u64 {
    let (mut low, mut high) = (0_u64, 64 << 20);
    while high - low > 1024 {
        let mid = low.midpoint(high);
        if over(xml, mid).is_some() {
            low = mid;
        } else {
            high = mid;
        }
    }
    high
}

/// The reader's own buffers are counted, and the copy kept of an attribute that is read
#[test]
fn what_is_being_read_is_counted() {
    let long = |name: &str| document(&format!("<Other {name}=\"{}\"/>", "a".repeat(1 << 20)));
    let unread = least(&long("other"));
    assert!(unread >= 1 << 20, "{unread}");
    let copied = least(&long("sourceName"));
    assert!(copied >= unread + (1 << 20), "{unread} and {copied}");
}

#[test]
fn a_birth_date_is_counted_once_and_where_it_grows() {
    let long = "1".repeat(1 << 20);
    let said = least(&document(&format!("<ExportDate value=\"{long}\"/>")));
    let me = format!("<Me HKCharacteristicTypeIdentifierDateOfBirth=\"{long}\"/>");
    let kept = least(&document(&me));
    assert!(kept >= said + (3 << 19), "{said} and {kept}");
    let short = "1".repeat(1000);
    let me = format!("<Me HKCharacteristicTypeIdentifierDateOfBirth=\"{short}\"/>\n");
    assert_eq!(over(&document(&me.repeat(10_000)), 300_000), None);
}

/// What the Health Records' own read notes is the export's read's too
#[test]
fn the_health_records_notes_are_carried_over() {
    let patient = br#"{"resourceType":"Patient","id":"p","name":[{"text":"Made Up"}],"birthDate":"1980-05-06"}"#;
    let observation = br#"{"resourceType":"Observation","id":"a","status":"final","effectiveDateTime":"2026-02-30",
        "subject":{"reference":"Patient/p"},"code":{"text":"Glucose"},"valueQuantity":{"value":90,"unit":"mg/dL"}}"#;
    let document_of =
        br#"{"resourceType":"DocumentReference","id":"d","status":"current","date":"2026-03-04",
        "subject":{"reference":"Patient/p"},"content":[{"attachment":{"url":"made.pdf"}}]}"#;
    let folder = "apple_health_export/clinical-records/";
    let named: Vec<(String, &[u8])> = [
        ("p.json", &patient[..]),
        ("a.json", observation),
        ("d.json", document_of),
        ("x/made.pdf", b"x"),
        ("y/made.pdf", b"y"),
        ("bad.json", b"{"),
    ]
    .map(|(name, raw)| (format!("{folder}{name}"), raw))
    .to_vec();
    let mut of: Vec<(&str, &[u8])> = named
        .iter()
        .map(|(rel, raw)| (rel.as_str(), *raw))
        .collect();
    let mut b = Budget::new(Limits::default());
    let alone =
        (records::import::fhir::IMPORTER.parse)(&files(&of), &ask(Edition::Server, false), &mut b);
    let xml = document("");
    of.push((EXPORT, xml.as_bytes()));
    let theirs = alone.ok().map(|read| read.notes);
    let ours = parse_files(&files(&of)).ok().map(|read| read.notes);
    assert!(theirs.as_ref().is_some_and(|n| !n.whose.is_empty()
        && !n.unsure.is_empty()
        && !n.impossible.is_empty()
        && !n.told.is_empty()));
    let carried = |n: Option<Notes>| n.map(|n| (n.whose, n.unsure, n.impossible, n.told));
    assert!(carried(ours) == carried(theirs));
}

/// Where the start of a file is looked at, and how far
#[test]
fn only_the_start_of_a_file_says_what_it_is() {
    let detect = |pad: usize| {
        let mut xml = " ".repeat(pad);
        xml.push_str("<HealthData></HealthData>");
        let of = files(&[("renamed.xml", xml.as_bytes())]);
        let mut b = Budget::new(Limits::default());
        (IMPORTER.detect)(&of, &ask(Edition::Server, false), &mut b)
    };
    let last = 256 * 1024 - "<HealthData".len();
    assert_eq!(detect(last), Ok(0.9));
    assert_eq!(detect(last + 1), Ok(0.0));
    // a declaration of the encoding within the first 4,096 bytes is looked at
    let declared = |pad: usize| {
        let spaces = " ".repeat(pad);
        let xml = format!("<?xml version=\"1.0\"{spaces} encoding=\"ISO-8859-1\"?><HealthData/>");
        refusal(parse(&xml))
    };
    let last = 4096 - "<?xml version=\"1.0\" encoding=\"I".len();
    assert_eq!(
        declared(last),
        "This export.xml declares a text encoding other than UTF-8, which Apple Health never writes."
    );
    assert_eq!(declared(last + 1), "");
}

/// An export of `n` records over one year, made as it is read
#[cfg(all(target_os = "linux", target_pointer_width = "64"))]
mod large {
    use super::*;
    use std::process::Command;

    struct Made(usize);

    struct Making {
        left: usize,
        piece: Vec<u8>,
        at: usize,
        ended: bool,
    }

    fn made(i: usize) -> String {
        let day = format!("2026-{:02}-{:02}", 1 + i / 28 % 12, 1 + i % 28);
        let at = format!("{day} {:02}:{:02}:00 -0500", i / 7 % 24, i % 60);
        let (kind, value, unit) = match i / 336 % 3 {
            0 => ("HKQuantityTypeIdentifierStepCount", "12", "count"),
            1 => ("HKQuantityTypeIdentifierHeartRate", "61", "count/min"),
            _ => ("HKQuantityTypeIdentifierActiveEnergyBurned", "3.5", "kcal"),
        };
        record(kind, &at, &at, value, unit, "Made Up Watch")
    }

    impl std::io::Read for Making {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            if self.at == self.piece.len() {
                self.at = 0;
                self.piece.clear();
                if self.left > 0 {
                    self.left -= 1;
                    self.piece.extend(made(self.left).into_bytes());
                } else if !self.ended {
                    self.ended = true;
                    self.piece.extend(b"</HealthData>");
                }
            }
            let rest = self.piece.get(self.at..).unwrap_or_default();
            let n = rest.len().min(buf.len());
            if let (Some(to), Some(from)) = (buf.get_mut(..n), rest.get(..n)) {
                to.copy_from_slice(from);
            }
            self.at += n;
            Ok(n)
        }
    }

    impl Open for Made {
        fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
            Ok(Box::new(Making {
                left: self.0,
                piece: b"<HealthData>\n".to_vec(),
                at: 0,
                ended: false,
            }))
        }

        fn size(&self) -> Result<u64, OpenError> {
            Ok(0)
        }

        fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
            Err(OpenError::Unreadable)
        }
    }

    /// A size of this process in bytes, by its name in /proc/self/status
    fn status(name: &str) -> usize {
        let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
        status
            .lines()
            .find_map(|line| line.strip_prefix(name))
            .and_then(|rest| rest.split_ascii_whitespace().next())
            .and_then(|kb| kb.parse::<usize>().ok())
            .map_or(0, |kb| kb * 1024)
    }

    const RECORDS: &str = "APPLE_RECORDS";

    /// Reads as many records as the environment says, in a process of its own, and says the most it held
    #[test]
    fn measured() {
        let Ok(n) = std::env::var(RECORDS) else {
            return;
        };
        let n: usize = n.parse().unwrap_or_default();
        assert!(std::fs::write("/proc/self/clear_refs", "5").is_ok());
        let before = status("VmRSS:");
        let read = parse_files(&one(Made(n)));
        let peak = status("VmHWM:").saturating_sub(before);
        let days = read.map(|r| points(&r, "steps").matches("2026-").count());
        assert_eq!(days, Ok(336));
        println!("MEASURED {peak}");
    }

    fn peak(test: &str, name: &str, n: usize) -> usize {
        let exe = std::env::current_exe().unwrap_or_default();
        let out = Command::new(exe)
            .args([test, "--exact", "--nocapture", "--test-threads=1"])
            .env(name, n.to_string())
            .output();
        let text = out.map_or_else(
            |_| String::new(),
            |o| String::from_utf8_lossy(&o.stdout).into_owned(),
        );
        text.split_once("MEASURED ")
            .and_then(|(_, rest)| rest.split_ascii_whitespace().next())
            .and_then(|n| n.parse().ok())
            .unwrap_or(usize::MAX)
    }

    /// Records that each have a very long text in another of the attributes read
    struct Long;

    const NAMES: [&str; 8] = [
        "type",
        "value",
        "unit",
        "startDate",
        "endDate",
        "sourceName",
        "duration",
        "durationUnit",
    ];

    impl Open for Long {
        fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
            let long = |name: &str| {
                let head = std::io::Cursor::new(format!("<Other {name}=\"").into_bytes());
                let text = std::io::Read::take(std::io::repeat(b'a'), 6 << 20);
                std::io::Read::chain(std::io::Read::chain(head, text), &b"\"/>\n"[..])
            };
            let mut all: Box<dyn std::io::Read> = Box::new(&b"<HealthData>\n"[..]);
            for name in NAMES {
                all = Box::new(std::io::Read::chain(all, long(name)));
            }
            Ok(Box::new(std::io::Read::chain(all, &b"</HealthData>"[..])))
        }

        fn size(&self) -> Result<u64, OpenError> {
            Ok(0)
        }

        fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
            Err(OpenError::Unreadable)
        }
    }

    const LONG: &str = "APPLE_LONG";

    #[test]
    fn measured_long() {
        if std::env::var(LONG).is_err() {
            return;
        }
        assert!(std::fs::write("/proc/self/clear_refs", "5").is_ok());
        let before = status("VmRSS:");
        let read = parse_files(&one(Long));
        let peak = status("VmHWM:").saturating_sub(before);
        assert!(read.is_ok());
        println!("MEASURED {peak}");
    }

    /// A long text is let go of with the record that had it
    #[test]
    fn long_texts_are_not_kept_from_one_record_to_the_next() {
        let held = peak("large::measured_long", LONG, 1);
        assert!(held < 40 << 20, "{held}");
    }

    /// Cycle records, each of a source with a long name
    struct Cycles;

    const CYCLES: usize = 600;
    const NAMED: usize = 64 << 10;

    impl Open for Cycles {
        fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
            let mut all: Box<dyn std::io::Read> = Box::new(&b"<HealthData>\n"[..]);
            for i in 0..CYCLES {
                let head = format!(
                    "<Record type=\"HKCategoryTypeIdentifierMenstrualFlow\" value=\"HKCategoryValueMenstrualFlowMedium\" \
                     startDate=\"2026-03-02 {:02}:{:02}:00 +0000\" sourceName=\"{i}",
                    i / 60,
                    i % 60
                );
                let name = std::io::Read::take(std::io::repeat(b'a'), NAMED as u64);
                let head = std::io::Read::chain(std::io::Cursor::new(head.into_bytes()), name);
                all = Box::new(std::io::Read::chain(
                    all,
                    std::io::Read::chain(head, &b"\"/>\n"[..]),
                ));
            }
            Ok(Box::new(std::io::Read::chain(all, &b"</HealthData>"[..])))
        }

        fn size(&self) -> Result<u64, OpenError> {
            Ok(0)
        }

        fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
            Err(OpenError::Unreadable)
        }
    }

    const CYCLE: &str = "APPLE_CYCLE";

    #[test]
    fn measured_cycle() {
        if std::env::var(CYCLE).is_err() {
            return;
        }
        assert!(std::fs::write("/proc/self/clear_refs", "5").is_ok());
        let before = status("VmRSS:");
        let mut b = Budget::new(Limits::default());
        let read = (IMPORTER.parse)(&one(Cycles), &ask(Edition::Server, true), &mut b);
        let peak = status("VmHWM:").saturating_sub(before);
        assert!(read.is_ok());
        println!("MEASURED {peak}");
    }

    /// A source's name is held no more times than it is counted
    #[test]
    fn long_cycle_sources_take_what_is_counted() {
        let peak = peak("large::measured_cycle", CYCLE, 1);
        assert!(peak < 7 * CYCLES * NAMED / 2, "{peak}");
    }

    #[test]
    fn one_million_records() {
        // a year of days is reached by both: what is held grows with the days, not with the records
        let (first, all) = (
            peak("large::measured", RECORDS, 100_000),
            peak("large::measured", RECORDS, 1_000_000),
        );
        assert!(first < 16 << 20, "{first}");
        assert!(all < first + (2 << 20), "{first} then {all}");
    }
}
