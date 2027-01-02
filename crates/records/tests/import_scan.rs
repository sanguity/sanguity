//! Scanned lab reports: what is read from a scan's pages, what is built of it and what is refused, held to what 0.4.2
//! gives (the table scan_labs and the recorded calls), and the limits of what is read. Made-up data only.

mod common;

use std::collections::{BTreeSet, HashMap};
use std::fs;
use std::io::{self, Cursor};
use std::process::Command;
use std::sync::Arc;

use common::canon::dumps;
use common::recorded::{parsed, repository};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Key, Value};
use records::Edition;
use records::import::registry::{Answer, Given, read as registry_read};
use records::import::scan::lines::{Word, lines};
use records::import::scan::{IMPORTER, PICTURES_BYTES, Pictures, records};
use records::import::{
    Ask, Budget, Data, Files, Limits, Open, OpenError, Read, Refusal, Scan, Stop, Warning,
};
use records::labs::names::LabNames;
use records::read::picture::Kind;
use records::read::png::shown;

const TABLE: &str = include_str!("data/scan_labs.tsv");
const DOC: &str = "0a1b2c3d4e.png";
/// The cells it takes to read the page of `each_pass_over_the_lines_is_counted`
const READ_CELLS: u64 = 168;
const QUEST_HEAD: &str = "Test Name                                 In Range        Out Of Range      Reference Range              Lab";

// ---------------------------------------------------------------- files and asking

struct Bytes(Arc<Vec<u8>>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(self.0.as_slice())))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.0.len() as u64)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).map_or(self.0.len(), |at| at.min(self.0.len()));
        let mut rest = self.0.get(from..).unwrap_or_default();
        io::Read::read(&mut rest, buf).map_err(|_| OpenError::Unreadable)
    }
}

fn files(of: &[(&str, &[u8])]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| {
                let file: Arc<dyn Open> = Arc::new(Bytes(Arc::new(raw.to_vec())));
                ((*rel).to_owned(), file)
            })
            .collect(),
    )
}

fn ask(scan: Option<&Value>) -> Ask {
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
    let mut a = Ask::new(Edition::Server, now);
    a.scan = scan.and_then(Scan::words);
    assert_eq!(a.scan.is_some(), scan.is_some(), "a scan that isn't one");
    a
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn parse_within(files: &Files, scan: Option<&Value>, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, &ask(scan), &mut Budget::new(limits))
}

fn parse(scan: &Value) -> Result<Read, Stop> {
    parse_within(&files(&[(DOC, b"")]), Some(scan), Limits::default())
}

fn words_of(stop: Stop) -> String {
    match stop {
        Stop::Refused(refusal) => refusal.said(Edition::Server),
        Stop::Unreadable => "unreadable".to_owned(),
    }
}

fn refusal<T>(got: Result<T, Stop>) -> String {
    got.err().map(words_of).unwrap_or_default()
}

// ---------------------------------------------------------------- values

fn value(json: &str) -> Value {
    let read = parsed(json);
    assert!(read.is_ok(), "{json}");
    read.unwrap_or(Value::Null)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn item(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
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

fn object(of: Vec<(&str, Value)>) -> Value {
    Value::Object(
        of.into_iter()
            .map(|(k, v)| (Key::from(k.to_owned()), v))
            .collect(),
    )
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn strings<'a>(of: impl IntoIterator<Item = &'a str>) -> Value {
    Value::Array(of.into_iter().map(string).collect())
}

fn data_of(data: &Data) -> Value {
    data.node().into_value()
}

fn warned(warnings: &[Warning]) -> Value {
    strings(warnings.iter().map(|w| match w {
        Warning::Plain(text)
        | Warning::Check(text)
        | Warning::NotRead { text, .. }
        | Warning::LeftOut { text, .. } => text.as_str(),
    }))
}

/// A scan of recognised pages, without marks
fn scan_of(pages: &[Vec<String>]) -> Value {
    marked(
        pages,
        &pages.iter().map(|_| Value::Null).collect::<Vec<_>>(),
    )
}

fn marked(pages: &[Vec<String>], marks: &[Value]) -> Value {
    let pages = pages
        .iter()
        .zip(marks)
        .map(|(lines, marks)| {
            object(vec![
                ("source", string("ocr")),
                ("lines", strings(lines.iter().map(String::as_str))),
                ("marks", marks.clone()),
                ("none", Value::Null),
            ])
        })
        .collect();
    object(vec![
        ("pages", Value::Array(pages)),
        ("count", Value::Null),
        ("capped", Value::Null),
        ("minutes", int(5)),
    ])
}

/// A Quest page of these table lines
fn quest(lines: &[&str]) -> Vec<String> {
    let mut page = vec![
        "Quest Diagnostics".to_owned(),
        "Specimen: ZX918273A".to_owned(),
        "Collected: 03/14/2026".to_owned(),
        QUEST_HEAD.to_owned(),
    ];
    page.extend(lines.iter().map(|l| (*l).to_owned()));
    page
}

fn row_of(name: &str, value: &str) -> String {
    format!("  {name}      {value}      65-99 mg/dL      AMD")
}

/// What was read of the scan
fn read_of(read: &Read) -> &Value {
    read.scan.as_ref().map_or(&Value::Null, Scan::value)
}

fn rows(read: &Read) -> Vec<Value> {
    list(get(read_of(read), "rows")).to_vec()
}

fn unread(read: &Read) -> Vec<Value> {
    list(get(read_of(read), "unread")).to_vec()
}

fn codes(row: &Value) -> Vec<&str> {
    list(get(row, "checks"))
        .iter()
        .map(|c| text(get(c, "code")))
        .collect()
}

// ---------------------------------------------------------------- the table

/// Runs each line of the table that has this name, and says which differ
fn table(wanted: &str, at_least: usize, mut answer: impl FnMut(&Value) -> Value) {
    let mut seen = 0;
    let mut differ = Vec::new();
    for (n, line) in TABLE.lines().enumerate() {
        let cells: Vec<&str> = line.split('\t').collect();
        assert_eq!(cells.len(), 3, "{line}");
        let (name, given, said) = match cells.as_slice() {
            &[name, given, said] => (name, given, said),
            _ => continue,
        };
        assert!(["parse", "rebuild", "ok"].contains(&name), "{line}");
        if name != wanted {
            continue;
        }
        seen += 1;
        let got = dumps(&answer(&value(given)));
        let expected = dumps(&value(said));
        if got != expected {
            differ.push(format!("line {}:\n{got}\n{expected}", n + 1));
        }
    }
    assert!(seen >= at_least, "{seen}");
    let first: Vec<String> = differ
        .iter()
        .take(3)
        .map(|d| d.chars().take(4000).collect())
        .collect();
    assert!(
        differ.is_empty(),
        "{} differ\n{}",
        differ.len(),
        first.join("\n")
    );
}

fn refused(said: String) -> Value {
    object(vec![("refused", Value::Str(said))])
}

#[test]
fn the_reading_of_made_up_pages_is_0_4_2_s() {
    table("parse", 110, |scan| match parse(scan) {
        Ok(read) => object(vec![
            ("data", data_of(&read.data)),
            ("warnings", warned(&read.warnings)),
            ("scan", read.scan.unwrap().value().clone()),
        ]),
        Err(stop) => refused(words_of(stop)),
    });
}

#[test]
fn the_records_of_what_was_decided_are_0_4_2_s() {
    table("rebuild", 130, |held| {
        match records(held, &LabNames::built_in(), &mut budget()) {
            Ok((data, warnings)) => Value::Array(vec![data_of(&data), warned(&warnings)]),
            Err(stop) => refused(words_of(stop)),
        }
    });
}

#[test]
fn the_shape_of_what_was_read_is_0_4_2_s() {
    table("ok", 200, |given| {
        Value::Bool(Scan::rows(given).is_some_and(|scan| scan.listed()))
    });
}

#[test]
fn a_scan_handed_over_has_the_shape_of_words_or_of_rows() {
    let taken = |json: &str| Scan::words(&value(json)).is_some();
    assert!(taken(r#"{"pages": []}"#));
    assert!(taken(
        r#"{"pages": [{"source": null, "lines": ["a"], "marks": 1, "none": "off"}], "count": 2, "capped": "pages",
            "minutes": 5}"#
    ));
    for wrong in [
        "null",
        "[]",
        "{}",
        r#"{"pages": 1}"#,
        r#"{"pages": [1]}"#,
        r#"{"pages": [{}]}"#,
        r#"{"pages": [{"lines": [1]}]}"#,
        r#"{"pages": [{"lines": "a"}]}"#,
        r#"{"pages": [{"lines": [], "source": 1}]}"#,
        r#"{"pages": [{"lines": [], "none": 1}]}"#,
        r#"{"pages": [], "count": "2"}"#,
        r#"{"pages": [], "capped": 2}"#,
        r#"{"pages": [], "minutes": "5"}"#,
        // a key that no scan has
        r#"{"pages": [], "rows": [{"value": 1}], "unread": "x", "report": 5}"#,
        r#"{"pages": [{"lines": [], "box": 1}]}"#,
    ] {
        assert!(!taken(wrong), "{wrong}");
    }
    // the words going in and what was read are never taken for each other
    let words = value(r#"{"pages": []}"#);
    let rows = value(
        r#"{"rows": [], "unread": [], "report": {"layout": "quest", "provider": "", "specimen": ""}}"#,
    );
    assert!(Scan::rows(&words).is_none() && Scan::words(&rows).is_none());
    assert!(!Scan::words(&words).unwrap().listed());
    assert!(Scan::rows(&rows).unwrap().listed());
}

// ---------------------------------------------------------------- the recorded calls

fn lines_of(path: &std::path::Path) -> Vec<Value> {
    let out = Command::new("xz").arg("-dc").arg(path).output();
    let text = match out {
        Ok(out) if out.status.success() => String::from_utf8(out.stdout).unwrap_or_default(),
        _ => String::new(),
    };
    assert!(!text.is_empty(), "{}", path.display());
    text.lines().map(value).collect()
}

fn pack(set: &str) -> Vec<Value> {
    let folder = repository().join("tests/fixtures/calls");
    (0..)
        .map(|n| folder.join(format!("{set}.{n}.jsonl.xz")))
        .take_while(|path| path.is_file())
        .flat_map(|path| lines_of(&path))
        .collect()
}

fn from_base64(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut held, mut bits) = (0u32, 0);
    for c in text.bytes() {
        let six = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => continue,
        };
        held = (held << 6) | u32::from(six);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.extend(u8::try_from((held >> bits) & 255));
        }
    }
    out
}

/// A fixture as a case changes it: cut short, or with one byte another
fn changed(mut raw: Vec<u8>, given: &Value) -> Vec<u8> {
    let number = |v: &Value| match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(), // weakened: no case has one below 0
        _ => None,
    };
    if let Some(cut) = number(get(given, "cut")) {
        raw.truncate(cut);
    }
    let byte = get(given, "byte");
    if let (Some(at), Some(value)) = (number(item(byte, 0)), number(item(byte, 1)))
        && let Some(held) = raw.get_mut(at)
    {
        *held = u8::try_from(value).unwrap_or_default();
    }
    raw
}

/// A parse as 0.4.2 was recorded to answer it, and as the crate gives it, with the lab names `request` keeps as reported
fn compared(files: &Files, request: &Value, wanted: &Value) -> (String, String) {
    let scan = get(request, "scan");
    let mut a = ask((*scan != Value::Null).then_some(scan));
    let reported = list(get(request, "reported")).iter().map(text);
    a.names = a.names.as_reported(reported.map(str::to_owned).collect());
    match (IMPORTER.parse)(files, &a, &mut budget()) {
        Ok(read) => {
            let got = object(vec![
                ("data", data_of(&read.data)),
                ("warnings", warned(&read.warnings)),
                ("scan", read_of(&read).clone()),
                ("took", strings(read.took.iter().map(String::as_str))),
            ]);
            let wanted = object(vec![
                ("data", get(wanted, "data").clone()),
                ("warnings", get(wanted, "warnings").clone()),
                ("scan", get(wanted, "scan").clone()),
                ("took", get(wanted, "took").clone()),
            ]);
            (dumps(&got), dumps(&wanted))
        }
        Err(stop) => (
            words_of(stop),
            text(item(get(wanted, "~refused"), 1)).to_owned(),
        ),
    }
}

#[test]
fn calls_match() {
    let blobs: HashMap<String, Vec<u8>> = pack("blobs")
        .iter()
        .map(|b| {
            let bytes = match get(b, "text") {
                Value::Str(text) => text.as_bytes().to_vec(),
                _ => from_base64(text(get(b, "base64"))),
            };
            (text(get(b, "blob")).to_owned(), bytes)
        })
        .collect();
    let mut seen = BTreeSet::new();
    let mut differ = Vec::new();
    for case in pack("scan-labs") {
        let id = text(get(&case, "case")).to_owned();
        let request = get(&case, "request");
        let call = text(get(request, "call")).to_owned();
        let held: Vec<(String, Vec<u8>)> = list(get(request, "files"))
            .iter()
            .map(|rel| {
                let given = get(get(&case, "files"), text(rel));
                let bytes = match get(given, "fixture") {
                    Value::Str(path) => {
                        let read = fs::read(repository().join("tests/fixtures").join(path));
                        changed(read.unwrap(), given)
                    }
                    // a file recorded as not there: a look at it reads nothing of it
                    _ if *given == Value::Null => Vec::new(),
                    _ => blobs.get(text(get(given, "blob"))).unwrap().clone(),
                };
                (text(rel).to_owned(), bytes)
            })
            .collect();
        let held: Vec<(&str, &[u8])> = held
            .iter()
            .map(|(rel, raw)| (rel.as_str(), raw.as_slice()))
            .collect();
        let files = files(&held);
        let answer = match get(&case, "answer") {
            Value::Str(written) => parsed(written).unwrap(),
            held => held.clone(),
        };
        let detect = || (IMPORTER.detect)(&files, &ask(None), &mut budget()).unwrap();
        let (got, wanted) = match call.as_str() {
            "detect" => (dumps(&Value::Float(detect())), dumps(&answer)),
            "parse" => compared(&files, request, &answer),
            "scored-parse" => {
                assert_eq!(Value::Float(detect()), *get(&answer, "detect"), "{id}");
                compared(&files, request, get(&answer, "parse"))
            }
            other => panic!("{id}: a call {other}"),
        };
        seen.insert(id.clone());
        if got != wanted {
            differ.push(format!("{id}:\n{got}\n{wanted}"));
        }
    }
    assert_eq!(seen.len(), 187);
    let first: Vec<String> = differ
        .iter()
        .take(4)
        .map(|d| d.chars().take(3000).collect())
        .collect();
    assert!(
        differ.is_empty(),
        "{} differ\n{}",
        differ.len(),
        first.join("\n")
    );
}

// ---------------------------------------------------------------- guesses and marks

#[test]
fn a_guess_is_marked_unsure() {
    // a letter read for a digit is never a plain value
    for value in ["3l", "O.5", "1O.4", "l", "SS", "1,2.3"] {
        let read = parse(&scan_of(&[quest(&[&row_of("GLUCOSE", value)])])).unwrap();
        assert!(rows(&read).is_empty(), "{value}");
        let listed = unread(&read);
        assert_eq!(listed.len(), 1, "{value}");
        assert_eq!(*get(&listed[0], "line"), int(5), "{value}");
        assert!(text(get(&listed[0], "text")).contains(value), "{value}");
        assert!(
            list(get(&data_of(&read.data), "events")).is_empty(),
            "{value}"
        );
    }
}

/// The words of a page's lines, placed so that they make the same lines again
fn placed(page: &[String], low: &str) -> Vec<Word> {
    let mut out = Vec::new();
    for (row, line) in page.iter().enumerate() {
        let mut at = 0;
        for word in line.split(' ') {
            let chars = word.chars().count();
            if chars > 0 {
                out.push(Word {
                    text: word.to_owned(),
                    left: u32::try_from(at * 10).unwrap_or(u32::MAX),
                    top: u32::try_from(row * 30).unwrap_or(u32::MAX),
                    width: u32::try_from(chars * 10).unwrap_or(u32::MAX),
                    height: 12,
                    conf: if word == low { 41 } else { 96 },
                });
            }
            at += chars + 1;
        }
    }
    out
}

#[test]
fn every_mark_reaches_the_review() {
    let page = quest(&[
        "  ALPHA      43      3.5-5.3 mmol/L      AMD",
        "  BRAVO      4.3      3.5-5.3 mmol/L      AMD",
        "  CHARLIE      4      3.5-5.3 mmol/L      AMD",
        "  DELTA      9.9 L      3.5-5.3 mmol/L      AMD",
        "  ECHO      4.3      mmol/L      AMD",
        "  FOXTROT      9.9H      3.5-5.3 mmol/L      AMD",
        "  GOLF  .    4.3      3.5-5.3 mmol/L      AMD",
        "  HOTEL      4.4      3.5-5.3 mmol/L      AMD",
    ]);
    let made = lines(&placed(&page, "4.4"));
    let marks = Value::Array(
        made.iter()
            .map(|line| {
                Value::Array(
                    line.words
                        .iter()
                        .map(|w| {
                            let conf = int(usize::from(w.conf));
                            Value::Array(vec![int(w.at.0), int(w.at.1), conf])
                        })
                        .collect(),
                )
            })
            .collect(),
    );
    let texts: Vec<String> = made.into_iter().map(|line| line.text).collect();
    let read = parse(&marked(&[texts], &[marks])).unwrap();
    let rows = rows(&read);
    let got: Vec<(&str, Vec<&str>)> = rows
        .iter()
        .map(|r| (text(get(r, "name")), codes(r)))
        .collect();
    assert_eq!(
        got,
        [
            ("ALPHA", vec!["tenfold", "decimals", "flag"]),
            ("BRAVO", vec![]),
            ("CHARLIE", vec!["decimals"]),
            ("DELTA", vec!["flag"]),
            ("ECHO", vec!["norange"]),
            ("FOXTROT", vec!["glued"]),
            ("GOLF", vec!["stray"]),
            ("HOTEL", vec!["unsure"]),
        ]
    );
}

// ---------------------------------------------------------------- the limits of what is read

fn many(found: usize, missed: usize) -> Value {
    let mut table: Vec<String> = (0..found).map(|i| row_of(&format!("T{i}"), "88")).collect();
    table.extend((0..missed).map(|i| format!("  see note {i} below")));
    let table: Vec<&str> = table.iter().map(String::as_str).collect();
    scan_of(&[quest(&table)])
}

fn answered(scan: &Value) -> Result<usize, String> {
    let named = Some("scan-labs");
    let files = files(&[(DOC, b"")]);
    match registry_read(
        &files,
        named,
        &Given::default(),
        &ask(Some(scan)),
        &mut budget(),
        &mut |_| {},
    ) {
        Ok(Answer::Read(done)) => {
            let scan = done.scan.as_ref().map_or(&Value::Null, Scan::value);
            Ok(list(get(scan, "rows")).len() + list(get(scan, "unread")).len())
        }
        Ok(Answer::Problems { problems, .. }) => Err(problems.iter().map(|p| p.said()).collect()),
        Ok(_) => Err("another answer".to_owned()),
        Err(stop) => Err(words_of(stop)),
    }
}

#[test]
fn five_thousand_items_and_one_more() {
    let wrong = "The scan's rows weren't in the expected shape.".to_owned();
    assert_eq!(answered(&many(5_000, 0)), Ok(5_000));
    assert_eq!(answered(&many(5_001, 0)), Err(wrong.clone()));
    assert_eq!(answered(&many(1, 5_000)), Ok(5_001));
    assert_eq!(answered(&many(1, 5_001)), Err(wrong));
}

#[test]
fn twenty_thousand_words_on_a_page() {
    // long runs of marks and of spaces, many cells and many headings: none is gone over once for each again
    let page = quest(&[
        &format!(
            "  GLUCOSE{}{}88      AMD",
            " ".repeat(200_000),
            " .".repeat(20_000)
        ),
        &format!("  GLUCOSE{}", "  9H".repeat(20_000)),
        &format!("  GLUCOSE  {}88      AMD", ". ".repeat(20_000)),
        &"9-".repeat(40_000),
        &"a.".repeat(40_000),
    ]);
    let mut heads = quest(&[]);
    heads.extend((0..20_000).map(|_| "LIPID PANEL".to_owned()));
    let mut above = vec!["Quest Diagnostics".to_owned()];
    above.extend((0..20_000).map(|i| format!("line {i}")));
    above.push(QUEST_HEAD.to_owned());
    let read = parse(&scan_of(&[page, heads, above])).unwrap();
    assert_eq!(rows(&read).len(), 2);
    assert!(unread(&read).len() > 20_000);
}

#[test]
fn what_a_read_holds_is_counted() {
    let within = |scan: &Value, mib: u64| {
        let limits = Limits {
            held_bytes: mib * 1024 * 1024,
            ..Limits::default()
        };
        refusal(parse_within(&files(&[(DOC, b"")]), Some(scan), limits))
    };
    let over = words_of(Stop::from(Refusal::OverLimit));
    // one long line, held as it is cleaned, as it is read and as it is listed
    let long = scan_of(&[quest(&[&"word ".repeat(400_000)])]);
    assert_eq!(within(&long, 4), over);
    assert_eq!(within(&long, 256), "");
    // taking the stray marks out of a line holds many times its length: as a page is read
    let specks = ". ".repeat(50_000);
    let page = scan_of(&[quest(&[&row_of("GLUCOSE", "88"), &specks])]);
    assert_eq!(within(&page, 4), over);
    assert_eq!(within(&page, 16), "");
    // and as a recognised page that no layout knows is shown to each again
    let unknown = scan_of(&[vec!["A letter".to_owned(), specks]]);
    assert_eq!(within(&unknown, 4), over);
    assert_ne!(within(&unknown, 16), over);
    // many lines not read, each listed with its words
    let listed = many(1, 4_000);
    assert_eq!(within(&listed, 2), over);
    assert_eq!(within(&listed, 64), "");
    // the work of going over the lines is counted too
    let limits = Limits {
        cells: 20_000,
        ..Limits::default()
    };
    let got = parse_within(&files(&[(DOC, b"")]), Some(&long), limits);
    assert_eq!(refusal(got), over);
}

/// The work of each pass over a page's lines, its marks and what is held of it: the least that reads them
#[test]
fn each_pass_over_the_lines_is_counted() {
    let least = |run: &dyn Fn(Limits) -> bool| {
        let (mut low, mut high) = (0, 1 << 22);
        while low < high {
            let cells = (low + high) / 2;
            let limits = Limits {
                cells,
                ..Limits::default()
            };
            if run(limits) {
                high = cells;
            } else {
                low = cells + 1;
            }
        }
        low
    };
    // headings with specks, which are shown to the layouts again; lines above them and past the table; marks
    let page = [
        "Quest Diagnostics",
        "Specimen: ZX918273A",
        "Collected: 03/14/2026",
        "note 4.5 above",
        &format!("; {QUEST_HEAD} :"),
        "  GLUCOSE      88      65-99 mg/dL      AMD",
        "Performing Sites:",
        "note 4.5 below",
    ]
    .map(str::to_owned);
    let marks = value("[[], [], [], [], [], [[2, 9, 50], [15, 17, 90], [23, 28, 90]]]");
    let scan = marked(&[page.to_vec()], &[marks]);
    let read = least(&|limits| parse_within(&files(&[(DOC, b"")]), Some(&scan), limits).is_ok());
    assert_eq!(read, READ_CELLS);
    // pages of no words are refused for that, and gone over first
    let blank = scan_of(&[vec![String::new(); 1_000]]);
    let gone = least(&|limits| {
        let got = parse_within(&files(&[(DOC, b"")]), Some(&blank), limits);
        refusal(got) != words_of(Stop::from(Refusal::OverLimit))
    });
    assert_eq!(gone, 1_001);
    // what was left out or not added is gone over too
    let left = object(vec![("state", string("left out"))]);
    let held = object(vec![
        ("rows", Value::Array(Vec::new())),
        ("unread", Value::Array(vec![left; 1_000])),
        ("report", object(vec![("layout", string("quest"))])),
        ("doc", string("d")),
    ]);
    let built =
        least(&|limits| records(&held, &LabNames::built_in(), &mut Budget::new(limits)).is_ok());
    assert_eq!(built, 1_000);
}

#[test]
fn any_value_gets_an_answer() {
    let parts = [
        "null",
        "1",
        "\"ocr\"",
        "\"quest\"",
        "[]",
        "{}",
        "[[1, 2, 3]]",
        "{\"date\": \"03/14/2026\"}",
        "\"added\"",
        "\"changed\"",
    ];
    let part = |i: usize| value(parts[i % parts.len()]);
    // a held read whose parts are not what they are said to be builds nothing
    let report = r#""layout": "quest", "provider": "", "specimen": """#;
    let changed = |typed: &str| {
        format!(
            r#"{{"rows": [], "unread": [], "report": {{{report}, "state": "changed", "typed": {typed}}}}}"#
        )
    };
    let held_words = "Those values couldn't be put together as lab results.";
    for (held, wanted) in [
        (changed(r#"{"dates": ["03/14/2026"]}"#), held_words),
        (changed(r#"{"dates": "03/14/2026"}"#), held_words),
        (changed(r#"{"provider": 7}"#), held_words),
        (changed(r#"{"specimen": 7}"#), held_words),
        (
            format!(r#"{{"rows": {{}}, "unread": [], "report": {{{report}}}}}"#),
            held_words,
        ),
        (
            format!(r#"{{"rows": [], "unread": "added", "report": {{{report}}}}}"#),
            held_words,
        ),
        (
            format!(r#"{{"rows": [], "unread": ["added"], "report": {{{report}}}}}"#),
            held_words,
        ),
        (
            r#"{"rows": [], "unread": [], "report": {"layout": "quest", "provider": 7}}"#
                .to_owned(),
            held_words,
        ),
        (
            r#"{"rows": [], "unread": [], "report": {"layout": "quest", "specimen": []}}"#
                .to_owned(),
            held_words,
        ),
        // what is not there, or null, is nothing
        (
            r#"{"rows": null, "report": {"layout": "quest", "provider": null}}"#.to_owned(),
            "",
        ),
        (changed(r#"{"dates": null}"#), ""),
    ] {
        let got = records(&value(&held), &LabNames::built_in(), &mut budget());
        assert_eq!(refusal(got), wanted, "{held}");
    }
    for seed in 0..2_000 {
        let item = |at: usize| {
            object(vec![
                ("page", part(seed + at)),
                ("line", part(seed / 3)),
                ("state", part(seed / 7 + at)),
                ("typed", part(seed / 11)),
                ("t", part(seed / 5)),
                ("panel", part(seed / 13)),
            ])
        };
        let held = object(vec![
            ("rows", Value::Array(vec![item(0), item(1)])),
            ("unread", Value::Array(vec![item(2)])),
            (
                "report",
                object(vec![("layout", part(seed)), ("state", part(seed / 2))]),
            ),
        ]);
        let got = records(&held, &LabNames::built_in(), &mut budget());
        assert!(got.is_ok() || !refusal(got).is_empty());
    }
    let odd = [
        "\u{1f600}",
        " . ",
        "\u{2018}\u{2019}",
        "9H",
        "  ",
        "88",
        "Quest Diagnostics",
    ];
    for seed in 0..3_000_usize {
        let line: String = (0..seed % 9)
            .map(|k| odd[(seed / (k + 1) + k) % odd.len()])
            .collect();
        let got = parse(&scan_of(&[quest(&[
            &line,
            &format!("{line}  {line}  {line}"),
        ])]));
        assert!(got.is_ok() || !refusal(got).is_empty());
    }
}

// ---------------------------------------------------------------- a PDF read here, and what is refused

fn report() -> Vec<u8> {
    fs::read(repository().join("tests/fixtures/importers/pdf-labs/quest/quest-report.pdf"))
        .unwrap_or_default()
}

/// A PDF with these pages' contents
fn pdf(pages: &[(&str, &str)]) -> Vec<u8> {
    let kids: String = (0..pages.len())
        .map(|i| format!("{} 0 R ", 2 * i + 4))
        .collect();
    let mut objects = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".to_owned(),
        format!("<< /Type /Pages /Kids [{kids}] /Count {} >>", pages.len()),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>".to_owned(),
    ];
    for (i, (filter, shown)) in pages.iter().enumerate() {
        objects.push(format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> \
             /Contents {} 0 R >>",
            2 * i + 5
        ));
        objects.push(format!(
            "<< /Length {} {filter}>>\nstream\n{shown}\nendstream",
            shown.len()
        ));
    }
    let mut out = b"%PDF-1.4\n".to_vec();
    let mut places = Vec::new();
    for (i, object) in objects.iter().enumerate() {
        places.push(out.len());
        out.extend(format!("{} 0 obj\n{object}\nendobj\n", i + 1).bytes());
    }
    let table = out.len();
    out.extend(format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).bytes());
    for place in places {
        out.extend(format!("{place:010} 00000 n \n").bytes());
    }
    let trailer = format!("trailer\n<< /Size {} /Root 1 0 R >>\n", objects.len() + 1);
    out.extend(format!("{trailer}startxref\n{table}\n%%EOF\n").bytes());
    out
}

#[test]
fn a_pdf_without_a_scan_is_read_from_its_own_text() {
    let raw = report();
    let got = parse_within(&files(&[("0a1b.pdf", &raw)]), None, Limits::default()).unwrap();
    assert_eq!(warned(&got.warnings), strings([]));
    assert_eq!(rows(&got).len(), 27);
    assert!(
        rows(&got)
            .iter()
            .all(|r| *get(r, "source") == string("layer"))
    );
    assert!(unread(&got).is_empty());
    let said = dumps(&data_of(&got.data));
    assert!(said.contains("pdf-labs:quest:ZX918273A|comprehensive metabolic panel"));
    assert!(
        said.contains("\"doc\": \"0a1b\"") || said.contains("\"doc\":\"0a1b\""),
        "{said}"
    );
}

#[test]
fn a_page_of_a_pdf_that_cannot_be_read_is_said() {
    let shown: String = quest(&[&row_of("GLUCOSE", "88")])
        .iter()
        .enumerate()
        .map(|(i, line)| format!("BT /F1 4 Tf 10 {} Td ({line}) Tj ET\n", 760 - 14 * i))
        .collect();
    let raw = pdf(&[("", &shown), ("/Filter /NoSuchFilter ", "x")]);
    let got = parse_within(&files(&[("0a1b.pdf", &raw)]), None, Limits::default()).unwrap();
    assert_eq!(
        warned(&got.warnings),
        strings(["Page 2 couldn't be read, so it was left out."])
    );
    assert_eq!(rows(&got).len(), 1);
}

#[test]
fn what_is_refused_without_words_of_a_page() {
    let refused = |name: &str, raw: &[u8]| {
        refusal(parse_within(
            &files(&[(name, raw)]),
            None,
            Limits::default(),
        ))
    };
    assert_eq!(
        refused("a.png", b""),
        "A scanned picture is read by text recognition first."
    );
    assert_eq!(
        refused("a.pdf", b"not one"),
        "a.pdf isn't a PDF that can be read (it may be damaged)."
    );
    let alone = "A document's results are read from that document alone.";
    assert_eq!(refused("a.txt", b""), alone);
    assert_eq!(refused("folder/a.pdf", b""), alone);
    assert_eq!(refused(&format!("{}.pdf", "a".repeat(65)), b""), alone);
    assert_eq!(
        refusal(parse_within(&files(&[]), None, Limits::default())),
        alone
    );
}

// ---------------------------------------------------------------- pictures and what shows

#[test]
fn the_pictures_kept_of_a_document_stop_at_100_mb() {
    let mut png = b"\x89PNG\r\n\x1a\n".to_vec();
    png.resize(25 * 1024 * 1024, 0);
    let small = b"\x89PNG\r\n\x1a\n";
    let mut kept = Pictures::default();
    for _ in 0..3 {
        assert!(kept.keep(shown(Kind::Png, &png)).is_some());
    }
    assert!(kept.keep(shown(Kind::Png, small)).is_some());
    // one that no longer fits takes nothing of the room
    assert!(kept.keep(shown(Kind::Png, &png)).is_none());
    assert!(kept.keep(shown(Kind::Png, &png[..png.len() - 8])).is_some());
    assert!(kept.keep(shown(Kind::Png, small)).is_none());
    assert!(kept.keep(None).is_none());
    assert_eq!(PICTURES_BYTES, 100 * 1024 * 1024);
}

#[test]
fn a_debug_shows_nothing_of_a_scan() {
    let scan = Scan::words(&scan_of(&[vec!["zinnwaldite".to_owned()]])).unwrap();
    assert_eq!(format!("{scan:?}"), "Scan");
    let stop = parse(&scan_of(&[vec!["zinnwaldite".to_owned()]])).err();
    assert!(!format!("{stop:?}").contains("zinn"));
}
