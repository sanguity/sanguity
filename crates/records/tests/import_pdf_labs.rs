//! Lab report PDFs: which uploads are reports, what is read from their pages and what is refused, held to what 0.4.2
//! gives for the same files and the same page text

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
use records::import::pdf_labs::{IMPORTER, Reports, Why, alone, any_known, cells, layouts, status};
use records::import::registry::{Answer, Given, read as registry_read};
use records::import::unread::{Around, unread};
use records::import::{
    Ask, Budget, Files, IMPORTERS, Limits, Open, OpenError, Read, Refusal, Stop, Warning, check,
    people,
};
use records::labs::names::LabNames;

const TABLE: &str = include_str!("data/pdf_labs.tsv");

// ---------------------------------------------------------------- files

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

/// A file that says one thing of itself and gives another
struct Odd {
    size: Result<u64, OpenError>,
    open: Result<Vec<u8>, OpenError>,
}

impl Open for Odd {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        match &self.open {
            Ok(raw) => Ok(Box::new(Cursor::new(raw.as_slice()))),
            Err(e) => Err(*e),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.size
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn held(raw: Vec<u8>) -> Arc<dyn Open> {
    Arc::new(Bytes(Arc::new(raw)))
}

fn files(of: &[(&str, &[u8])]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| ((*rel).to_owned(), held(raw.to_vec())))
            .collect(),
    )
}

fn one(rel: &str, file: Odd) -> Files {
    let file: Arc<dyn Open> = Arc::new(file);
    Files::new(vec![(rel.to_owned(), file)])
}

fn fixture(path: &str) -> Vec<u8> {
    fs::read(
        repository()
            .join("tests/fixtures/importers/pdf-labs")
            .join(path),
    )
    .unwrap_or_default()
}

fn quest() -> Vec<u8> {
    fixture("quest/quest-report.pdf")
}

fn labcorp() -> Vec<u8> {
    fixture("labcorp/labcorp-report.pdf")
}

/// A PDF of `pages` pages with no text
fn blank(pages: usize) -> Vec<u8> {
    pdf(&vec![String::new(); pages])
}

/// A PDF of one page that prints these lines, each letter in its place
fn saying(lines: &[&str]) -> Vec<u8> {
    let shown: String = lines
        .iter()
        .enumerate()
        .map(|(i, line)| {
            let line = line.replace('(', "\\(").replace(')', "\\)");
            format!("BT /F1 8 Tf 20 {} Td ({line}) Tj ET\n", 760 - 14 * i)
        })
        .collect();
    pdf(&[shown])
}

fn pdf(pages: &[String]) -> Vec<u8> {
    let count = pages.len();
    let kids: String = (0..count).map(|i| format!("{} 0 R ", 2 * i + 4)).collect();
    let mut objects = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".to_owned(),
        format!("<< /Type /Pages /Kids [{kids}] /Count {count} >>"),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>".to_owned(),
    ];
    for (i, shown) in pages.iter().enumerate() {
        objects.push(format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> \
             /Contents {} 0 R >>",
            2 * i + 5
        ));
        objects.push(format!(
            "<< /Length {} >>\nstream\n{shown}\nendstream",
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

// ---------------------------------------------------------------- asking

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

fn parse(files: &Files, edition: Edition) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, &ask(edition), &mut budget())
}

fn detect(files: &Files, edition: Edition) -> Result<f64, Stop> {
    (IMPORTER.detect)(files, &ask(edition), &mut budget())
}

fn words(stop: Stop, edition: Edition) -> String {
    match stop {
        Stop::Refused(refusal) => refusal.said(edition),
        Stop::Unreadable => "unreadable".to_owned(),
    }
}

fn refusal<T>(got: Result<T, Stop>, edition: Edition) -> String {
    got.err()
        .map(|stop| words(stop, edition))
        .unwrap_or_default()
}

// ---------------------------------------------------------------- values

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
            Warning::LeftOut { text, .. } => ("str", text.as_str()),
        })
        .collect()
}

fn plain_warnings(read: &Read) -> Vec<&str> {
    warnings_of(read)
        .into_iter()
        .map(|(_, text)| text)
        .collect()
}

fn whose_of(read: &Read) -> Value {
    let whose = read.notes.whose.iter();
    Value::Array(
        whose
            .map(|p| strings([p.name.as_str(), p.born.as_str()]))
            .collect(),
    )
}

/// The people 0.4.2 noted, in the form the crate keeps them in
fn noted(whose: &Value) -> Value {
    Value::Array(
        list(whose)
            .iter()
            .filter_map(|pair| people::person(text(item(pair, 0)), text(item(pair, 1))))
            .map(|p| strings([p.name.as_str(), p.born.as_str()]))
            .collect(),
    )
}

fn took_of(read: &Read) -> Value {
    let mut took: Vec<&str> = read.took.iter().map(String::as_str).collect();
    took.sort_unstable();
    strings(took)
}

/// The rows of every labitem: its title and the row
fn rows(data: &Value) -> Vec<(String, Vec<String>)> {
    let mut out = Vec::new();
    for event in list(get(data, "events")) {
        if text(get(event, "k")) != "labitem" {
            continue;
        }
        let detail = match (get(event, "id"), get(data, "details")) {
            (id, Value::Object(details)) => details
                .get(pycompat::text::strip(&dumps(id)))
                .cloned()
                .unwrap_or(Value::Null),
            _ => Value::Null,
        };
        for row in list(get(&detail, "rows")) {
            let cells = list(row).iter().map(|c| text(c).to_owned()).collect();
            out.push((text(get(event, "title")).to_owned(), cells));
        }
    }
    out
}

fn count_of(data: &Value, kind: &str) -> usize {
    let events = list(get(data, "events")).iter();
    events.filter(|e| text(get(e, "k")) == kind).count()
}

// ---------------------------------------------------------------- what 0.4.2 was recorded to answer

fn lines_of(path: &std::path::Path) -> Vec<Value> {
    let read = Command::new("xz").arg("-dc").arg(path).output();
    let read = read.ok().filter(|read| read.status.success());
    assert!(read.is_some(), "{}", path.display());
    let read = read.and_then(|read| String::from_utf8(read.stdout).ok());
    let mut out = Vec::new();
    for line in read.unwrap_or_default().lines() {
        let value = parsed(line);
        assert!(value.is_ok(), "{}: a line isn't JSON", path.display());
        out.extend(value);
    }
    out
}

fn pack(folder: &str, set: &str) -> Vec<Value> {
    let folder = repository().join("tests/fixtures").join(folder);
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

fn blobs() -> HashMap<String, Arc<Vec<u8>>> {
    pack("calls", "blobs")
        .iter()
        .map(|b| {
            let bytes = match get(b, "text") {
                Value::Str(text) => text.as_bytes().to_vec(),
                _ => from_base64(text(get(b, "base64"))),
            };
            (text(get(b, "blob")).to_owned(), Arc::new(bytes))
        })
        .collect()
}

/// A fixture as a case changes it: cut short, or with one byte another
fn changed(mut raw: Vec<u8>, given: &Value) -> Vec<u8> {
    let number = |v: &Value| match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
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

/// A recorded warning's words: one that is more than text is marked with its kind
fn warned(warning: &Value) -> &str {
    match (get(warning, "~check"), get(warning, "~notread")) {
        (Value::Str(said), _) => said,
        (_, Value::Null) => text(warning),
        (_, not_read) => text(item(not_read, 0)),
    }
}

/// A parse as 0.4.2 was recorded to answer it, and as the crate gives it
fn compared(files: &Files, edition: Edition, wanted: &Value) -> (String, String) {
    match parse(files, edition) {
        Ok(got) => {
            assert_eq!(check(&got), Vec::new());
            let warnings = strings(plain_warnings(&got));
            let got = object(vec![
                ("data", data_of(&got)),
                ("warnings", warnings),
                ("took", took_of(&got)),
                ("whose", whose_of(&got)),
            ]);
            let wanted = object(vec![
                ("data", get(wanted, "data").clone()),
                (
                    "warnings",
                    strings(list(get(wanted, "warnings")).iter().map(warned)),
                ),
                ("took", get(wanted, "took").clone()),
                ("whose", noted(get(wanted, "whose"))),
            ]);
            (dumps(&got), dumps(&wanted))
        }
        Err(stop) => (
            words(stop, edition),
            text(item(get(wanted, "~refused"), 1)).to_owned(),
        ),
    }
}

#[test]
fn recorded_calls() {
    let blobs = blobs();
    let mut seen = 0;
    let mut differ = Vec::new();
    for case in pack("calls", "pdf-labs") {
        seen += 1;
        let id = text(get(&case, "case"));
        let request = get(&case, "request");
        let call = text(get(request, "call"));
        let edition = if text(get(request, "edition")) == "phone" {
            Edition::Phone
        } else {
            Edition::Server
        };
        let names = list(get(request, "files"));
        let held = names
            .iter()
            .map(|rel| {
                let given = get(get(&case, "files"), text(rel));
                let bytes = match get(given, "fixture") {
                    Value::Str(path) => {
                        let read = fs::read(repository().join("tests/fixtures").join(path));
                        read.ok().map(|raw| Arc::new(changed(raw, given)))
                    }
                    _ => blobs.get(text(get(given, "blob"))).cloned(),
                };
                let file: Arc<dyn Open> = match bytes {
                    Some(bytes) => Arc::new(Bytes(bytes)),
                    // recorded as a file that isn't there
                    None => {
                        assert_eq!(*given, Value::Null, "{id}: a file is missing");
                        Arc::new(Odd {
                            size: Err(OpenError::Missing),
                            open: Err(OpenError::Missing),
                        })
                    }
                };
                (text(rel).to_owned(), file)
            })
            .collect();
        let files = Files::new(held);
        let answer = parsed(text(get(&case, "answer"))).unwrap_or(Value::Null);
        let score = |wanted: &Value| {
            let got = detect(&files, edition).map(Value::Float);
            (got == Ok(wanted.clone()), format!("{got:?} for {wanted:?}"))
        };
        match call {
            "detect" => {
                let (same, said) = score(&answer);
                if !same {
                    differ.push(format!("{id}: {said}"));
                }
            }
            "parse" => {
                let (got, wanted) = compared(&files, edition, &answer);
                if got != wanted {
                    differ.push(format!("{id}:\n{got}\n{wanted}"));
                }
            }
            "scored-parse" => {
                let (same, said) = score(get(&answer, "detect"));
                if !same {
                    differ.push(format!("{id}: {said}"));
                }
                let (got, wanted) = compared(&files, edition, get(&answer, "parse"));
                if got != wanted {
                    differ.push(format!("{id}:\n{got}\n{wanted}"));
                }
            }
            _ => differ.push(format!("{id}: a call {call}")),
        }
    }
    assert_eq!(seen, 704);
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

// ---------------------------------------------------------------- the two fixtures

#[test]
fn recorded_quest() {
    let raw = quest();
    let read = parse(&files(&[("quest-report.pdf", &raw)]), Edition::Server);
    let read = read.ok().unwrap_or_default();
    assert_eq!(plain_warnings(&read), Vec::<&str>::new());
    let data = data_of(&read);
    assert_eq!(rows(&data).len(), 27);
    assert_eq!(
        (count_of(&data, "lab"), count_of(&data, "document")),
        (1, 1)
    );
    let said = dumps(&data);
    for part in [
        "2026-03-14T08:32:00-04:00",
        "pdf-labs:quest:ZX918273A|comprehensive metabolic panel",
        "27 lab results",
        "pdf-labs:labday:2026-03-14",
        "loinc:2160-0",
        "NON-REACTIVE",
    ] {
        assert!(said.contains(part), "{part}");
    }
}

#[test]
fn recorded_labcorp() {
    let raw = labcorp();
    let read = parse(&files(&[("labcorp-report.pdf", &raw)]), Edition::Server);
    let read = read.ok().unwrap_or_default();
    assert_eq!(plain_warnings(&read), Vec::<&str>::new());
    let data = data_of(&read);
    assert_eq!(rows(&data).len(), 21);
    let said = dumps(&data);
    for part in [
        "2026-05-02T07:45:00-05:00",
        "pdf-labs:labcorp:126-418-2290-0|lipid panel",
        "Not Estab.",
        "loinc:777-3",
    ] {
        assert!(said.contains(part), "{part}");
    }
}

#[test]
fn both_together() {
    let (q, l) = (quest(), labcorp());
    let upload = files(&[("q.pdf", &q), ("l.pdf", &l), ("copy/q.pdf", &q)]);
    assert_eq!(detect(&upload, Edition::Server), Ok(0.9));
    let read = parse(&upload, Edition::Server).ok().unwrap_or_default();
    assert_eq!(
        plain_warnings(&read),
        ["q.pdf is the same file as copy/q.pdf and was read once."]
    );
    let data = data_of(&read);
    assert_eq!((rows(&data).len(), count_of(&data, "lab")), (48, 2));
    let mut took = read.took.clone();
    took.sort();
    assert_eq!(took, ["copy/q.pdf", "l.pdf", "q.pdf"]);
}

#[test]
fn refused_scanned_and_unrecognised() {
    let (scan, other) = (fixture("scanned.pdf"), fixture("unrecognised.pdf"));
    let scanned = "s.pdf has no text in it: it looks like a scan or a photo of a report. Upload files can't read \
                   scanned reports yet: add it as a document and choose “Read lab results from this…” in it, \
                   download the report from the lab's patient portal as a PDF, or type the results in.";
    let unknown = "o.pdf isn't a lab report layout Sanguity knows. It can read reports from Labcorp, Quest \
                   Diagnostics. If yours is from one of those labs, its layout may have changed: please open an \
                   issue with an anonymised sample.";
    for (rel, raw, said) in [("s.pdf", &scan, scanned), ("o.pdf", &other, unknown)] {
        let upload = files(&[(rel, raw)]);
        assert_eq!(detect(&upload, Edition::Server), Ok(0.3));
        assert_eq!(
            refusal(parse(&upload, Edition::Server), Edition::Server),
            said
        );
    }
    // beside one that is read, each is named and not read
    let q = quest();
    let upload = files(&[("q.pdf", &q), ("s.pdf", &scan)]);
    for (edition, kind) in [(Edition::Server, "str"), (Edition::Phone, "NotRead")] {
        let read = parse(&upload, edition).ok().unwrap_or_default();
        let first = warnings_of(&read).first().copied();
        assert_eq!(first.map(|w| w.0), Some(kind));
        assert!(first.is_some_and(|w| w.1.starts_with("Not read: s.pdf has no text in it")));
        // a scan lacks no column a person could name
        let why = read
            .warnings
            .iter()
            .any(|w| matches!(w, Warning::NotRead { why: true, .. }));
        assert!(!why);
        assert_eq!(read.took, ["q.pdf"]);
    }
}

// ---------------------------------------------------------------- the shape of an upload

#[test]
fn which_uploads_are_lab_reports() {
    let q = quest();
    let upload = files(&[
        ("__MACOSX/q.pdf", b"x"),
        (".hidden", b"x"),
        ("d/.DS_Store", b"x"),
        ("d/Thumbs.DB", b"x"),
        ("desktop.ini", b"x"),
        ("d/q.PDF", &q),
    ]);
    assert_eq!(detect(&upload, Edition::Server), Ok(0.9));
    let reads = IMPORTER
        .reads
        .map(|f| f(&upload, &ask(Edition::Server), &mut budget()));
    assert_eq!(reads, Some(Ok(vec!["d/q.PDF".to_owned()])));
    assert!(parse(&upload, Edition::Server).is_ok());

    let mixed = files(&[("q.pdf", &q), ("notes.txt", b"x")]);
    assert_eq!(detect(&mixed, Edition::Server), Ok(0.0));
    assert_eq!(
        refusal(parse(&mixed, Edition::Server), Edition::Server),
        "Lab report PDFs are read on their own: upload the PDFs without the other files."
    );
    let reads = IMPORTER
        .reads
        .map(|f| f(&mixed, &ask(Edition::Server), &mut budget()));
    assert_eq!(reads, Some(Ok(Vec::new())));

    let none = files(&[(".hidden", b"x")]);
    assert_eq!(detect(&none, Edition::Server), Ok(0.0));
    assert_eq!(
        refusal(parse(&none, Edition::Server), Edition::Server),
        "The upload has no PDF in it."
    );
    // one that isn't a PDF, whatever its name says
    let named = files(&[("q.pdf", &q), ("t.pdf", b"a made-up note")]);
    assert_eq!(detect(&named, Edition::Server), Ok(0.0));
    let read = parse(&named, Edition::Server).ok().unwrap_or_default();
    assert_eq!(
        plain_warnings(&read),
        ["Not read: t.pdf isn't a PDF, whatever its name says."]
    );
}

#[test]
fn a_report_is_the_first_three_pdfs_to_detect() {
    let (q, other) = (quest(), fixture("unrecognised.pdf"));
    let upload = files(&[("a.pdf", &other), ("b.pdf", &other), ("c.pdf", &q)]);
    assert_eq!(detect(&upload, Edition::Server), Ok(0.9));
    let upload = files(&[
        ("a.pdf", &other),
        ("b.pdf", &other),
        ("c.pdf", &other),
        ("d.pdf", &q),
    ]);
    assert_eq!(detect(&upload, Edition::Server), Ok(0.3));
}

#[test]
fn a_file_that_cannot_be_read_as_a_report() {
    let said = |file: Odd| {
        let upload = one("a.pdf", file);
        refusal(parse(&upload, Edition::Server), Edition::Server)
    };
    let pdf = || Ok(blank(1));
    assert_eq!(
        said(Odd {
            size: Ok(20 * 1024 * 1024 + 1),
            open: pdf()
        }),
        "a.pdf is larger than 20 MB, which is too big for a lab report."
    );
    assert_eq!(
        said(Odd {
            size: Err(OpenError::Missing),
            open: pdf()
        }),
        "a.pdf couldn't be opened."
    );
    assert_eq!(
        said(Odd {
            size: Ok(10),
            open: Err(OpenError::Missing)
        }),
        "a.pdf isn't a PDF, whatever its name says."
    );
    assert_eq!(
        said(Odd {
            size: Err(OpenError::Unreadable),
            open: pdf()
        }),
        "unreadable"
    );
    assert_eq!(
        said(Odd {
            size: Ok(10),
            open: Err(OpenError::Unreadable)
        }),
        "unreadable"
    );
    // a look passes over it on the server, and stops on the phone
    let locked = || {
        one(
            "a.pdf",
            Odd {
                size: Ok(10),
                open: Err(OpenError::Unreadable),
            },
        )
    };
    assert_eq!(detect(&locked(), Edition::Server), Ok(0.0));
    assert_eq!(detect(&locked(), Edition::Phone), Err(Stop::Unreadable));
    // a file over the size that says less is held to what it gives
    let mut large = blank(1);
    large.resize(20 * 1024 * 1024 + 1, b' ');
    assert_eq!(
        said(Odd {
            size: Ok(10),
            open: Ok(large)
        }),
        "a.pdf is larger than 20 MB, which is too big for a lab report."
    );
}

#[test]
fn pages_and_damage() {
    let said = |raw: Vec<u8>| {
        let upload = files(&[("a.pdf", &raw)]);
        refusal(parse(&upload, Edition::Server), Edition::Server)
    };
    assert_eq!(
        said(blank(41)),
        "a.pdf has 41 pages; lab reports of more than 40 pages aren't read."
    );
    assert!(said(blank(40)).starts_with("a.pdf has no text in it"));
    assert_eq!(
        said(b"%PDF-1.4\nnothing more".to_vec()),
        "a.pdf isn't a PDF that can be read (it may be damaged)."
    );
}

#[test]
fn what_takes_too_much_is_left_out_of_a_parse_and_of_a_look() {
    let q = quest();
    let upload = files(&[("q.pdf", &q)]);
    // a file that takes more cells than one may: said of the file, as a read past its time is
    let mut limits = Limits {
        cells: 40,
        ..Limits::default()
    };
    let got = (IMPORTER.parse)(&upload, &ask(Edition::Server), &mut Budget::new(limits));
    assert_eq!(
        refusal(got, Edition::Server),
        "q.pdf took more than 30 seconds to read, so it was left out."
    );
    let got = (IMPORTER.detect)(&upload, &ask(Edition::Server), &mut Budget::new(limits));
    assert_eq!(got, Ok(0.3));
    // the upload's own count is what ends the whole read
    limits.cells = 1;
    let many: Vec<(String, Vec<u8>)> = (0..30).map(|i| (format!("{i:02}.pdf"), blank(1))).collect();
    let many: Vec<(&str, &[u8])> = many
        .iter()
        .map(|(r, f)| (r.as_str(), f.as_slice()))
        .collect();
    let got = (IMPORTER.parse)(
        &files(&many),
        &ask(Edition::Server),
        &mut Budget::new(limits),
    );
    assert_eq!(got.err(), Some(Refusal::OverLimit.into()));
    let got = (IMPORTER.detect)(
        &files(&many),
        &ask(Edition::Server),
        &mut Budget::new(limits),
    );
    assert_eq!(got, Err(Refusal::OverLimit.into()));
}

#[test]
fn a_file_says_it_is_a_pdf_within_its_first_thousand_bytes() {
    let late = |by: usize| [vec![b' '; by], quest()].concat();
    let score = |raw: &[u8]| detect(&files(&[("q.pdf", raw)]), Edition::Server);
    assert_eq!(score(&late(1000)).map(|s| s > 0.0), Ok(true));
    assert_eq!(score(&late(1100)), Ok(0.0));
}

#[test]
fn a_report_of_just_the_largest_size_is_read() {
    let q = quest();
    let within = |report_bytes: u64| {
        let mut limits = Limits::default();
        limits.pdf.report_bytes = report_bytes;
        let upload = files(&[("q.pdf", &q)]);
        (IMPORTER.parse)(&upload, &ask(Edition::Server), &mut Budget::new(limits))
    };
    assert_eq!(within(q.len() as u64).err(), None);
    assert!(refusal(within(q.len() as u64 - 1), Edition::Server).contains("q.pdf"));
}

/// A page that takes too much refuses the file as one that does to open; it is never a page left out.
#[test]
fn a_page_that_takes_too_much_leaves_its_file_out() {
    let q = quest();
    let upload = files(&[("q.pdf", &q)]);
    let mut left_out = 0;
    for cells in (0..4000).step_by(20) {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let got = (IMPORTER.parse)(&upload, &ask(Edition::Server), &mut Budget::new(limits));
        match got {
            Ok(read) => assert_eq!(plain_warnings(&read), [""; 0], "{cells}"),
            Err(stop) => {
                let said = words(stop, Edition::Server);
                assert!(!said.contains("couldn't be read"), "{cells}: {said}");
                left_out += 1;
            }
        }
    }
    assert!(left_out > 0);
}

#[test]
fn a_page_two_labs_know_is_neither_s() {
    let both = saying(&[
        "Quest Diagnostics    Labcorp",
        "Test Name    In Range    Out Of Range    Reference Range    Lab",
        "Tests    Result    Flag    Units    Reference Interval    Lab",
    ]);
    let upload = files(&[("q.pdf", &both)]);
    assert_eq!(detect(&upload, Edition::Server).ok(), Some(0.3));
    let got = parse(&upload, Edition::Server);
    assert!(refusal(got, Edition::Server).contains("Quest Diagnostics"));
}

#[test]
fn the_server_s_look_passes_over_a_file_it_cannot_read_through() {
    let odd = || {
        one(
            "q.pdf",
            Odd {
                size: Err(OpenError::Unreadable),
                open: Ok(quest()),
            },
        )
    };
    assert_eq!(detect(&odd(), Edition::Server).ok(), Some(0.3));
    assert_eq!(detect(&odd(), Edition::Phone).err(), Some(Stop::Unreadable));
}

#[test]
fn a_phone_upload_says_why_only_of_a_file_that_may_hold_results() {
    let (q, other) = (quest(), fixture("unrecognised.pdf"));
    let upload = files(&[("q.pdf", &q), ("z.pdf", &other)]);
    let read = parse(&upload, Edition::Phone).ok().unwrap_or_default();
    let why: Vec<bool> = read
        .warnings
        .iter()
        .filter_map(|w| match w {
            Warning::NotRead { why, .. } => Some(*why),
            _ => None,
        })
        .collect();
    assert_eq!(why, [false]);
}

// ---------------------------------------------------------------- the phone

#[test]
fn a_phone_upload_s_report_is_found_after_any_number_of_other_pdfs() {
    let (q, other) = (quest(), fixture("unrecognised.pdf"));
    let upload = files(&[
        ("a.pdf", &other),
        ("b.pdf", &other),
        ("c.pdf", &other),
        ("d.pdf", &q),
        ("notes.bin", b"x"),
    ]);
    let got = registry_read(
        &upload,
        None,
        &Given::default(),
        &ask(Edition::Phone),
        &mut budget(),
        &mut |_| {},
    );
    assert!(matches!(got, Ok(Answer::Read(done)) if done.importer == "pdf-labs"));
}

/// A PDF a lab knows, with nothing under its headings
fn headings_alone() -> Vec<u8> {
    saying(&[
        "Quest Diagnostics",
        "Test Name    In Range    Out Of Range    Reference Range    Lab",
    ])
}

#[test]
fn a_phone_s_failed_read_does_not_offer_the_reports_it_read() {
    let empty = headings_alone();
    let upload = files(&[
        ("q.pdf", &empty),
        (
            "claims.json",
            br#"{"list": [{"claimKey": "K", "healthPlanPays": 1}]}"#,
        ),
    ]);
    let got = registry_read(
        &upload,
        Some("pdf-labs"),
        &Given::default(),
        &ask(Edition::Phone),
        &mut budget(),
        &mut |_| {},
    );
    let said = got
        .err()
        .map(|stop| words(stop, Edition::Phone))
        .unwrap_or_default();
    assert!(said.contains("claims.json"), "{said}");
    assert_eq!(said.matches("q.pdf").count(), 1, "{said}");
}

#[test]
fn the_server_offers_no_folder_that_holds_a_report_and_more() {
    let q = quest();
    let upload = files(&[
        (
            "claims.json",
            br#"{"list": [{"claimKey": "K", "healthPlanPays": 1}]}"#,
        ),
        ("x/notes.txt", b"made up"),
        ("x/q.pdf", &q),
    ]);
    let around = Around {
        zips: &["x/notes.txt", "x/q.pdf"]
            .map(|rel| (rel.to_owned(), "x.zip".to_owned()))
            .into(),
        done: &BTreeSet::new(),
        offered: &BTreeSet::new(),
        refused: &BTreeSet::new(),
    };
    let uhc = IMPORTERS.iter().find(|i| i.name == "uhc");
    let got = uhc
        .and_then(|uhc| unread(&upload, uhc, &around, &ask(Edition::Server), &mut budget()).ok());
    let named = got.map(|(things, _)| things.into_iter().map(|t| t.name).collect::<Vec<_>>());
    assert_eq!(named, Some(Vec::new()));
}

#[test]
fn a_phone_upload_s_folder_of_pdfs_is_looked_through_for_a_report() {
    let (q, other) = (quest(), fixture("unrecognised.pdf"));
    let upload = files(&[
        (
            "claims.json",
            br#"{"list": [{"claimKey": "K", "healthPlanPays": 1}]}"#,
        ),
        ("p/a.pdf", &other),
        ("p/b.pdf", &q),
    ]);
    let got = registry_read(
        &upload,
        Some("uhc"),
        &Given {
            zips: ["p/a.pdf", "p/b.pdf"]
                .map(|rel| (rel.to_owned(), "p.zip".to_owned()))
                .into(),
            ..Given::default()
        },
        &ask(Edition::Phone),
        &mut budget(),
        &mut |_| {},
    );
    let left = match got {
        Ok(Answer::Read(done)) => done.phone.map(|phone| phone.left),
        _ => None,
    };
    assert_eq!(left, Some(Vec::new()));
}

#[test]
fn a_phone_upload_with_other_files_has_its_reports_read() {
    let (q, other) = (quest(), fixture("unrecognised.pdf"));
    let upload = files(&[("notes.bin", b"x"), ("q.pdf", &q), ("z.pdf", &other)]);
    let a = ask(Edition::Phone);
    assert_eq!(any_known(&upload, &a, usize::MAX, &mut budget()), Ok(true));
    let before = files(&[("notes.bin", b"x"), ("a.pdf", &other), ("q.pdf", &q)]);
    assert_eq!(any_known(&before, &a, 1, &mut budget()), Ok(false));
    let only: Vec<String> = alone(&upload).iter().map(|(r, _)| r.clone()).collect();
    assert_eq!(only, ["q.pdf", "z.pdf"]);
    // an upload of PDFs alone is itself, with what a computer leaves beside them
    let pdfs = files(&[(".x", b"x"), ("q.pdf", &q)]);
    assert_eq!(alone(&pdfs).iter().count(), 2);

    let mut found = Vec::new();
    let got = registry_read(
        &upload,
        None,
        &Given::default(),
        &a,
        &mut budget(),
        &mut |name| found.push(name),
    );
    let done = match got {
        Ok(Answer::Read(done)) => Some(done),
        _ => None,
    };
    assert_eq!(done.as_ref().map(|d| d.importer), Some("pdf-labs"));
    assert_eq!(found, ["pdf-labs"]);
    assert_eq!(
        done.map(|d| rows(&d.data.node().into_value()).len()),
        Some(27)
    );
    // the server reads no such upload as reports
    let server = registry_read(
        &upload,
        None,
        &Given::default(),
        &ask(Edition::Server),
        &mut budget(),
        &mut |_| {},
    );
    assert_eq!(
        server.ok().map(|a| matches!(a, Answer::Unknown)),
        Some(true)
    );
}

// ---------------------------------------------------------------- pages as text

/// The records of files given as pages of text
fn read_text(of: &[(&str, &str, Vec<Option<String>>)], edition: Edition) -> Result<Read, Stop> {
    let names = LabNames::built_in();
    let mut b = budget();
    let mut reports = Reports::new(edition);
    for (rel, key, pages) in of {
        reports.add(rel, pages, &format!("pdf-labs:file:{key}"), &names, &mut b)?;
    }
    reports.finish(&names, &mut b)
}

const HEAD: &str = "Quest Diagnostics\n   Specimen: ZX918273A\n   Collected: 03/14/2026\n\
                    Test Name      In Range    Out Of Range    Reference Range      Lab\n";

fn page(lines: &str) -> Vec<Option<String>> {
    vec![Some(format!("{HEAD}{lines}"))]
}

fn read_lines(lines: &str) -> Read {
    let of = [("a.pdf", "00000000000000aa", page(lines))];
    read_text(&of, Edition::Server).ok().unwrap_or_default()
}

/// A report of one specimen, read within `limits`
fn read_within(head: &str, lines: &str, limits: Limits) -> Result<Read, Stop> {
    let names = LabNames::built_in();
    let mut b = Budget::new(limits);
    let mut reports = Reports::new(Edition::Server);
    let pages = vec![Some(format!(
        "Quest Diagnostics\n{head}   Collected: 03/14/2026\n\
         Test Name      In Range    Out Of Range    Reference Range      Lab\n{lines}"
    ))];
    reports.add("a.pdf", &pages, "pdf-labs:file:00aa", &names, &mut b)?;
    reports.finish(&names, &mut b)
}

fn tests_named(count: usize, indent: &str) -> String {
    (0..count)
        .map(|i| format!("{indent}MARKER {i}   88   65-99 mg/dL   AMD\n"))
        .collect()
}

#[test]
fn what_the_heading_says_is_kept_once_for_all_its_results() {
    let head = format!("   Ordering Physician: {}\n", "A".repeat(200_000));
    let lines = format!("CHEMISTRY PANEL\n{}", tests_named(500, "    "));
    let limits = Limits {
        held_bytes: 20_000_000,
        ..Limits::default()
    };
    let got = read_within(&head, &lines, limits).map(|read| rows(&data_of(&read)).len());
    assert_eq!(got, Ok(500));
}

#[test]
fn a_long_specimen_number_is_counted_each_time_it_is_gone_through() {
    let specimen = format!("   Specimen: {}\n", "9".repeat(16_000));
    let limits = Limits {
        cells: 100_000,
        ..Limits::default()
    };
    // set against another report of the same specimen, result by result
    let head = format!("{specimen}   Reported: 03/15/2026\n");
    let lines = format!("CHEMISTRY PANEL\n{}", tests_named(200, "    "));
    let got = read_within(&head, &lines, limits).map(|_| ());
    assert_eq!(got, Err(Refusal::OverLimit.into()));
    // written into each panel's key
    let got = read_within(&specimen, &tests_named(200, ""), limits).map(|_| ());
    assert_eq!(got, Err(Refusal::OverLimit.into()));
}

#[test]
fn a_name_on_two_lines() {
    let read = read_lines(
        "    NON HDL\n  CHOLESTEROL   134   <200 mg/dL   AMD\n  GLUCOSE   88   65-99 mg/dL   AMD\n",
    );
    assert_eq!(rows(&data_of(&read)).len(), 1);
    assert_eq!(
        plain_warnings(&read),
        [
            "a.pdf: 2 lines in the results table didn't match the Quest Diagnostics layout and were left out: page 1 \
             line 5 (\"NON HDL\"), page 1 line 6 (\"CHOLESTEROL 134 <200 mg/dL AMD\"). Check them in the PDF."
        ]
    );
    // a comment over a result is no part of its name
    let read = read_lines("VERIFIED BY REPEAT\n  GLUCOSE   88   65-99 mg/dL   AMD\n");
    assert_eq!(rows(&data_of(&read)).len(), 1);
}

#[test]
fn a_series_takes_the_panel_of_the_result_printed_first() {
    let read = read_lines(
        "FIRST PANEL\n    Hemoglobin   13.1   11-15 g/dL   AMD\n\
         SECOND PANEL\n    HEMOGLOBIN   13.1   11-15 g/dL   AMD\n",
    );
    let data = data_of(&read);
    let series = list(get(&data, "labs"));
    assert_eq!(series.len(), 1);
    assert_eq!(text(get(&series[0], "panel")), "FIRST PANEL");
}

#[test]
fn a_name_begun_over_a_line_may_be_as_long_as_the_longest() {
    let begun = format!("{}/", "A".repeat(59));
    let read = read_lines(&format!("    {begun}\n  RATIO   12   6-22 mg/dL   AMD\n"));
    assert_eq!(rows(&data_of(&read)).len(), 0);
    // a line of more than one cell begins no name
    let read = read_lines("    SEE   NOTE/\n  RATIO   12   6-22 mg/dL   AMD\n");
    assert_eq!(rows(&data_of(&read)).len(), 1);
}

#[test]
fn another_report_s_rows_never_take_the_time_of_the_one_before() {
    let read = read_lines(
        "  GLUCOSE   88   65-99 mg/dL   AMD\n  Performing Sites:\n   Specimen: QQ100001\n   \
         Collected: 13/40/2026\nTest Name      In Range    Out Of Range    Reference Range      Lab\n  \
         CREATININE   1.1   0.5-1.3 mg/dL   AMD\n",
    );
    assert_eq!(rows(&data_of(&read)).len(), 1);
}

#[test]
fn a_time_past_the_day_s_end_is_no_time() {
    let head = "   Collected: 03/14/2026 / 24:00\n";
    let names = LabNames::built_in();
    let mut b = budget();
    let mut reports = Reports::new(Edition::Server);
    let pages = vec![Some(format!(
        "Quest Diagnostics\n{head}Test Name      In Range    Out Of Range    Reference Range      Lab\n  \
         GLUCOSE   88   65-99 mg/dL   AMD\n"
    ))];
    let got = reports
        .add("a.pdf", &pages, "pdf-labs:file:00aa", &names, &mut b)
        .and_then(|()| reports.finish(&names, &mut b));
    assert!(got.is_err());
}

#[test]
fn a_line_s_carriage_returns_are_no_part_of_it() {
    let read = read_lines("  GLU\rCOSE   88   65-99 mg/dL   AMD\r\n");
    assert_eq!(rows(&data_of(&read))[0].0, "GLUCOSE");
}

#[test]
fn a_row_ends_in_its_lab_s_code() {
    let read = read_lines("  GLUCOSE   88   65-99 mg/dL   AMD\n  SODIUM   140   see note\n");
    assert_eq!(rows(&data_of(&read)).len(), 1);
}

#[test]
fn units_are_one_however_the_sign_for_micro_is_written() {
    let read = read_lines(
        "  IRON   88   50-180 \u{b5}g/dL   AMD\n  \
         LIPID PANEL\n    IRON   90   50-180 \u{3bc}g/dL   AMD\n",
    );
    assert_eq!(list(get(&data_of(&read), "labs")).len(), 1);
}

#[test]
fn the_same_result_in_another_unit_is_not_the_same() {
    let read = read_lines("  IRON   88   mg/dL   AMD\n  IRON   88   g/dL   AMD\n");
    assert_eq!(rows(&data_of(&read)).len(), 2);
}

/// One specimen's reports, each with when it was reported and its line
fn reported(of: &[(&str, &str)]) -> Read {
    let reports: Vec<(String, String, Vec<Option<String>>)> = of
        .iter()
        .enumerate()
        .map(|(i, (on, line))| {
            let text = format!(
                "Quest Diagnostics\n   Specimen: ZX918273A\n   Collected: 03/14/2026\n   Reported: {on}\n\
                 Test Name      In Range    Out Of Range    Reference Range      Lab\n{line}\n"
            );
            (format!("{i}.pdf"), format!("{i:016x}"), vec![Some(text)])
        })
        .collect();
    let of: Vec<(&str, &str, Vec<Option<String>>)> = reports
        .iter()
        .map(|(rel, key, pages)| (rel.as_str(), key.as_str(), pages.clone()))
        .collect();
    read_text(&of, Edition::Server).ok().unwrap_or_default()
}

#[test]
fn a_later_report_replaces_what_it_gives_anew() {
    // a test's name in other letters, and another unit with the same figure
    let read = reported(&[
        ("03/14/2026", "  Glucose   88   mg/dL   AMD"),
        ("03/15/2026", "  GLUCOSE   88   mmol/L   AMD"),
    ]);
    assert_eq!(rows(&data_of(&read)).len(), 1);
    // of two reports of one time, the first is the one told of
    let read = reported(&[
        ("03/14/2026", "  GLUCOSE   88   mg/dL   AMD"),
        ("03/15/2026", "  GLUCOSE   89   mg/dL   AMD"),
        ("03/15/2026", "  GLUCOSE   90   mg/dL   AMD"),
    ]);
    let said = warnings_of(&read);
    assert!(
        said.iter().any(|w| w.1.contains("(89 in the report of")),
        "{said:?}"
    );
}

#[test]
fn lines_not_read_are_said() {
    let unread: String = (0..7)
        .map(|i| format!("  line {i} not read   x\n"))
        .collect();
    let read = read_lines(&format!("  GLUCOSE   88   65-99 mg/dL   AMD\n{unread}"));
    let said = plain_warnings(&read)
        .first()
        .map(|s| (*s).to_owned())
        .unwrap_or_default();
    assert!(
        said.starts_with("a.pdf: 7 lines in the results table didn't match"),
        "{said}"
    );
    assert!(
        said.contains(" and 2 more. Check them in the PDF."),
        "{said}"
    );
    // results before any collection date, and a page that couldn't be read
    let pages = vec![
        Some(HEAD.replace("   Collected: 03/14/2026\n", "") + "  GLUCOSE   88   65-99   AMD\n"),
        None,
        page("  GLUCOSE   88   65-99   AMD\n").pop().flatten(),
    ];
    let of = [("a.pdf", "00000000000000aa", pages)];
    let read = read_text(&of, Edition::Server).ok().unwrap_or_default();
    assert_eq!(
        plain_warnings(&read),
        [
            "a.pdf: 1 result came before any collection date and was left out.",
            "a.pdf: page 2 couldn't be read and was left out.",
        ]
    );
}

#[test]
fn no_result_words() {
    for value in ["SEE NOTE", "pending", "TNP", "Not Performed", "DUPLICATE"] {
        let read = read_lines(&format!(
            "  GLUCOSE   {value}   65-99 mg/dL   AMD\n  TSH   2.0   AMD\n"
        ));
        let found = rows(&data_of(&read));
        assert_eq!(found.len(), 1, "{value}");
        assert!(
            plain_warnings(&read)[0].contains("1 line in the results table"),
            "{value}"
        );
    }
}

/// The text of each page of a fixture report, as pypdf 7.4.1 laid it out
fn recorded_pages(fixture: &str) -> Vec<Option<String>> {
    let cases = pack("pages", "fixtures");
    let case = cases
        .iter()
        .find(|c| text(get(get(c, "pdf"), "fixture")) == fixture);
    let layout = case.map(|c| get(get(get(c, "answer"), "text"), "layout"));
    layout.map_or_else(Vec::new, |pages| {
        list(pages)
            .iter()
            .map(|p| Some(text(p).to_owned()))
            .collect()
    })
}

#[test]
fn rows_from_recorded_text() {
    for (path, raw, count) in [
        ("quest/quest-report.pdf", quest(), 27),
        ("labcorp/labcorp-report.pdf", labcorp(), 21),
    ] {
        let pages = recorded_pages(&format!("importers/pdf-labs/{path}"));
        assert_eq!(pages.len(), 2, "{path}");
        let from_text = read_text(&[("r.pdf", "0", pages)], Edition::Server);
        let from_text = from_text.ok().unwrap_or_default();
        let from_file = parse(&files(&[("r.pdf", &raw)]), Edition::Server);
        let from_file = from_file.ok().unwrap_or_default();
        assert_eq!(rows(&data_of(&from_text)).len(), count);
        assert_eq!(rows(&data_of(&from_text)), rows(&data_of(&from_file)));
        assert_eq!(
            dumps(get(&data_of(&from_text), "labs")),
            dumps(get(&data_of(&from_file), "labs"))
        );
    }
}

// ---------------------------------------------------------------- the table

fn why(said: &str) -> Why {
    match said {
        "NotPdf" => Why::NotPdf,
        "CantOpen" => Why::CantOpen,
        "TooBig" => Why::TooBig,
        "TooSlow" => Why::TooSlow,
        "Password" => Why::Password,
        "Unreadable" => Why::Unreadable,
        pages => Why::Pages(
            pages
                .strip_prefix("Pages ")
                .and_then(|n| n.parse().ok())
                .unwrap_or_default(),
        ),
    }
}

/// A file a computer leaves beside others, which the table's maker writes with no key
fn left_beside(file: &Value) -> bool {
    text(item(file, 1)).is_empty()
}

fn read_row(args: &Value) -> Value {
    let edition = if text(item(args, 1)) == "phone" {
        Edition::Phone
    } else {
        Edition::Server
    };
    let mut given: Vec<&Value> = list(item(args, 0)).iter().collect();
    given.sort_by_key(|file| text(item(file, 0)));
    // an upload the importer refuses by its files' names alone
    let kept: Vec<&Value> = given.iter().copied().filter(|f| !left_beside(f)).collect();
    if kept.is_empty() || given.iter().any(|f| text(item(f, 0)) == "notes.txt") {
        let named: Vec<(&str, &[u8])> = given
            .iter()
            .map(|f| (text(item(f, 0)), &b"x"[..]))
            .collect();
        let said = refusal(parse(&files(&named), edition), edition);
        return object(vec![("refused", Value::Str(said))]);
    }
    let names = LabNames::built_in();
    let mut b = budget();
    let mut reports = Reports::new(edition);
    for file in kept {
        let rel = text(item(file, 0));
        let added = match item(file, 2) {
            Value::Str(said) => reports.refuse(rel, why(said), &mut b),
            pages => {
                let pages: Vec<Option<String>> = list(pages)
                    .iter()
                    .map(|p| match p {
                        Value::Str(page) => Some(page.clone()),
                        _ => None,
                    })
                    .collect();
                let key = format!("pdf-labs:file:{}", text(item(file, 1)));
                reports.add(rel, &pages, &key, &names, &mut b)
            }
        };
        assert_eq!(added, Ok(()));
    }
    match reports.finish(&names, &mut b) {
        Ok(read) => {
            assert_eq!(check(&read), Vec::new());
            let warnings = warnings_of(&read)
                .iter()
                .map(|(kind, text)| strings([*kind, *text]))
                .collect();
            object(vec![
                ("data", data_of(&read)),
                ("warnings", Value::Array(warnings)),
                ("took", took_of(&read)),
                ("whose", whose_of(&read)),
            ])
        }
        Err(stop) => object(vec![("refused", Value::Str(words(stop, edition)))]),
    }
}

/// Each row of the table named `of`: what it is given, and what 0.4.2 answers
fn table(of: &str) -> Vec<(Value, Value)> {
    TABLE
        .lines()
        .filter_map(|line| {
            let mut parts = line.split('\t');
            let (name, args, said) = (parts.next()?, parts.next()?, parts.next()?);
            (name == of).then_some(())?;
            Some((parsed(args).ok()?, parsed(said).ok()?))
        })
        .collect()
}

fn held_to(
    of: &str,
    rows: usize,
    answer: impl Fn(&Value) -> Value,
    wanted: impl Fn(&Value) -> Value,
) {
    let table = table(of);
    assert_eq!(table.len(), rows, "{of}");
    let mut differ = Vec::new();
    for (args, said) in &table {
        let (got, said) = (dumps(&answer(args)), dumps(&wanted(said)));
        if got != said {
            differ.push(format!("{}\n{got}\n{said}", dumps(args)));
        }
    }
    let first: Vec<String> = differ
        .iter()
        .take(4)
        .map(|d| d.chars().take(3000).collect())
        .collect();
    assert!(
        differ.is_empty(),
        "{of}: {} differ\n{}",
        differ.len(),
        first.join("\n")
    );
}

#[test]
fn reports_match_as_the_server_reads_their_pages() {
    held_to("read", 281, read_row, |said| {
        let Value::Object(given) = said else {
            return Value::Null;
        };
        let mut given = given.clone();
        if let Some(whose) = given.get_mut("whose") {
            *whose = noted(whose);
        }
        Value::Object(given)
    });
}

#[test]
fn a_table_line_is_read_as_its_layout_reads_it() {
    let answer = |args: &Value| {
        let lay = layouts()
            .into_iter()
            .find(|l| l.name() == text(item(args, 0)));
        let line = pycompat::text::strip(text(item(args, 1)));
        match lay.and_then(|l| l.row(&cells(line)).ok().flatten()) {
            Some(row) => object(
                [
                    ("name", row.name),
                    ("value", row.value),
                    ("flag", row.flag),
                    ("unit", row.unit),
                    ("range", row.range),
                ]
                .map(|(k, v)| (k, Value::Str(v.to_owned())))
                .into(),
            ),
            None => Value::Null,
        }
    };
    held_to("row", 572, answer, Value::clone);
}

#[test]
fn a_first_page_is_known_by_its_layout() {
    let answer = |args: &Value| {
        let lines: Vec<&str> = list(item(args, 0)).iter().map(text).collect();
        let known = layouts().into_iter();
        let known = known.filter(|l| l.known(&lines) == Ok(true));
        strings(known.map(|l| l.name()))
    };
    held_to("known", 75, answer, Value::clone);
}

#[test]
fn a_report_says_its_status() {
    let answer = |args: &Value| match status(text(item(args, 0))) {
        Ok(Some(said)) => Value::Str(said.to_owned()),
        _ => Value::Null,
    };
    held_to("status", 116, answer, Value::clone);
}

// ---------------------------------------------------------------- what is counted

const LONG: usize = 400_000;

/// The least of a limit that `fits`, in quarters of [`LONG`] or whatever `unit` is, to the nearest one
fn least_in(unit: usize, fits: impl Fn(u64) -> bool) -> u64 {
    let unit = unit as u64;
    let (mut no, mut yes) = (0, unit * 1000);
    while yes - no > (unit / 32).max(1) {
        let mid = no + (yes - no) / 2;
        if fits(mid) {
            yes = mid;
        } else {
            no = mid;
        }
    }
    (yes + unit / 2) / unit
}

fn within<T>(got: Result<T, Stop>) -> bool {
    got.err() != Some(Refusal::OverLimit.into())
}

fn held_to_bytes(held_bytes: u64) -> Limits {
    Limits {
        held_bytes,
        total_bytes: held_bytes.saturating_add(1 << 40),
        ..Limits::default()
    }
}

fn held_to_cells(cells: u64) -> Limits {
    Limits {
        cells,
        ..Limits::default()
    }
}

/// How many times over a long text of a page is held, and how many times it is gone through. Any one of the counts
/// left out changes a figure.
#[test]
fn a_long_text_is_counted_each_time_it_is_kept_and_gone_through() {
    let long = "A".repeat(LONG);
    let row =
        |name: &str, value: &str, unit: &str| format!("  {name}   {value}   65-99 {unit}   AMD\n");
    let cases = [
        ("front", vec![Some(long.clone())]),
        ("unmatched", page(&format!("some   {long}\n"))),
        ("name", page(&row(&long, "88", "mg/dL"))),
        ("unit", page(&row("GLUCOSE", "88", &long))),
        ("value", page(&row("GLUCOSE", &long, "mg/dL"))),
        (
            "panel",
            page(&format!("{long}\n    GLUCOSE   88   65-99 mg/dL   AMD\n")),
        ),
        (
            "second page",
            vec![Some(HEAD.to_owned()), Some(long.clone())],
        ),
        ("number", page(&row("GLUCOSE", &"8".repeat(LONG), "mg/dL"))),
    ];
    let names = LabNames::built_in();
    let counted: Vec<(&str, u64, u64)> = cases
        .iter()
        .map(|(what, pages)| {
            let fits = |limits: Limits| {
                let mut b = Budget::new(limits);
                let mut reports = Reports::new(Edition::Server);
                within(
                    reports
                        .add("a.pdf", pages, "pdf-labs:file:00aa", &names, &mut b)
                        .and_then(|()| reports.finish(&names, &mut b)),
                )
            };
            (
                *what,
                least_in(LONG, |n| fits(held_to_bytes(n))),
                least_in(LONG / 16, |n| fits(held_to_cells(n))),
            )
        })
        .collect();
    assert_eq!(
        counted,
        [
            ("front", 1, 1),
            ("unmatched", 2, 2),
            ("name", 21, 4),
            ("unit", 5, 3),
            ("value", 2, 2),
            ("panel", 12, 4),
            ("second page", 1, 3),
            ("number", 5, 3),
        ]
    );
}

#[test]
fn a_long_file_name_is_counted_in_each_look_and_read() {
    let rel = format!("{}.pdf", "a".repeat(LONG));
    let cases = [("blank", blank(1)), ("quest", quest())];
    let a = ask(Edition::Server);
    let mut counted = Vec::new();
    for (what, raw) in &cases {
        let upload = files(&[(rel.as_str(), raw.as_slice())]);
        for look in ["parse", "detect", "any"] {
            let fits = |limits: Limits| {
                let mut b = Budget::new(limits);
                match look {
                    "parse" => within((IMPORTER.parse)(&upload, &a, &mut b)),
                    "detect" => within((IMPORTER.detect)(&upload, &a, &mut b)),
                    _ => within(any_known(&upload, &a, 3, &mut b)),
                }
            };
            counted.push((
                *what,
                look,
                least_in(LONG, |n| fits(held_to_bytes(n))),
                least_in(LONG / 64, |n| fits(held_to_cells(n))),
            ));
        }
    }
    assert_eq!(
        counted,
        [
            ("blank", "parse", 1, 1),
            ("blank", "detect", 0, 1),
            ("blank", "any", 0, 1),
            ("quest", "parse", 4, 1),
            ("quest", "detect", 0, 1),
            ("quest", "any", 0, 1),
        ]
    );
}

/// Five reports, each a large file, are read within what one takes and a little: a file's bytes and pages are let go
/// of before the next, and its cells are counted by themselves.
#[test]
fn each_file_of_an_upload_is_let_go_of_before_the_next() {
    let mut raw = quest();
    raw.extend(std::iter::repeat_n(b' ', 4_000_000));
    let names = ["a.pdf", "b.pdf", "c.pdf", "d.pdf", "e.pdf"];
    let a = ask(Edition::Server);
    for look in ["parse", "detect", "any"] {
        let fits = |count: usize, limits: Limits| {
            let of: Vec<(&str, &[u8])> = names.iter().take(count).map(|n| (*n, &raw[..])).collect();
            let upload = files(&of);
            let mut b = Budget::new(limits);
            match look {
                "parse" => within((IMPORTER.parse)(&upload, &a, &mut b)),
                "detect" => within((IMPORTER.detect)(&upload, &a, &mut b)),
                _ => within(any_known(&upload, &a, 3, &mut b)),
            }
        };
        let one = least_in(100_000, |n| fits(1, held_to_bytes(n)));
        assert!(fits(5, held_to_bytes((one + 10) * 100_000)), "{look} {one}");
        let one = least_in(1_000, |n| fits(1, held_to_cells(n)));
        assert!(fits(5, held_to_cells((one + 2) * 1_000)), "{look} {one}");
    }
}

#[test]
fn a_file_s_cells_are_not_the_next_one_s() {
    let page = blank(1);
    let names: Vec<String> = (0..12).map(|i| format!("{i:03}.pdf")).collect();
    let fits = |count: usize, cells: u64| {
        let of: Vec<(&str, &[u8])> = names
            .iter()
            .take(count)
            .map(|n| (n.as_str(), &page[..]))
            .collect();
        let mut b = Budget::new(held_to_cells(cells));
        within((IMPORTER.parse)(&files(&of), &ask(Edition::Server), &mut b))
    };
    let one = least_in(1, |n| fits(1, n));
    assert!(fits(12, one + 30), "{one}");
}

#[test]
fn results_are_counted_as_rows() {
    let lines = tests_named(3, "  ");
    let fits = |rows: u64| {
        let limits = Limits {
            rows,
            ..Limits::default()
        };
        within(read_within("", &lines, limits))
    };
    assert!(!fits(2));
    assert!(fits(1_000));
}
