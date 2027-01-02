//! The text of a PDF's pages, held to what pypdf 7.4.1 gave for the recorded made-up PDFs (tests/fixtures/pages/,
//! written by tools/recorder/pages.py): the same text on every page, in layout mode and in plain.

mod common;

#[path = "common/pdf_counted.rs"]
mod pdf_counted;

use pycompat::text::strip;
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::io;
use std::process::Command;
use std::sync::Arc;

use common::recorded::{parsed, repository};
use pycompat::json::{Int, Value};
use records::import::{Budget, Limits, Open, OpenError};
use records::read::pdf::{Pdf, PdfError};

use pdf_counted::counted;

struct Held(Arc<Vec<u8>>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(io::Cursor::new(self.0.as_slice())))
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

fn field<'a>(v: &'a Value, name: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(name).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn string(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

/// The lines of the packs `<set>.<n>.jsonl.xz`
fn pack(set: &str) -> Vec<Value> {
    let folder = repository().join("tests/fixtures/pages");
    let listed = fs::read_dir(&folder);
    assert!(listed.is_ok(), "{}", folder.display());
    let mut parts: Vec<_> = listed
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            name.strip_prefix(set)
                .and_then(|n| n.strip_prefix('.'))
                .is_some_and(|n| n.ends_with(".jsonl.xz"))
        })
        .collect();
    parts.sort();
    let mut out = Vec::new();
    for part in parts {
        let read = Command::new("xz").arg("-dc").arg(&part).output();
        let read = read.ok().filter(|read| read.status.success());
        assert!(read.is_some(), "{}", part.display());
        let text = read.and_then(|read| String::from_utf8(read.stdout).ok());
        for line in text.unwrap_or_default().lines() {
            let value = parsed(line).ok();
            assert!(value.is_some(), "{}: a line isn't JSON", part.display());
            out.extend(value);
        }
    }
    out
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

/// The string a recorded line has under `key`
fn named<'a>(line: &'a Value, key: &str) -> &'a str {
    let value = string(field(line, key));
    assert!(value.is_some(), "no {key}");
    value.unwrap_or_default()
}

fn blobs() -> HashMap<String, Vec<u8>> {
    ["blobs", "feature-blobs"]
        .iter()
        .flat_map(|set| pack(set))
        .map(|b| {
            let bytes = match string(field(&b, "text")) {
                Some(text) => text.as_bytes().to_vec(),
                None => from_base64(named(&b, "base64")),
            };
            (named(&b, "blob").to_owned(), bytes)
        })
        .collect()
}

/// A line's cells, split where two spaces or more are, as the lab report reader splits columns
fn cells(text: &str) -> Vec<Vec<&str>> {
    text.lines()
        .map(|line| {
            line.split("  ")
                .map(strip)
                .filter(|c| !c.is_empty())
                .collect()
        })
        .collect()
}

#[derive(Default, Debug)]
struct Grade {
    pages: usize,
    same: usize,
    same_cells: usize,
    differ: Vec<String>,
}

fn compare(set: &str, least_cases: usize) {
    let blobs = blobs();
    let mut grades: BTreeMap<&str, Grade> = BTreeMap::new();
    let mut wrong = Vec::new();
    let cases = pack(set);
    assert!(cases.len() >= least_cases, "{set}: {} cases", cases.len());
    for case in cases {
        let id = named(&case, "case").to_owned();
        let pdf = field(&case, "pdf");
        let data = match (string(field(pdf, "blob")), string(field(pdf, "fixture"))) {
            (Some(blob), _) => {
                assert!(blobs.contains_key(blob), "{id}: no blob {blob}");
                blobs.get(blob).cloned().unwrap_or_default()
            }
            (None, Some(path)) => {
                let read = fs::read(repository().join("tests/fixtures").join(path)).ok();
                assert!(read.is_some(), "{id}: {path}");
                read.unwrap_or_default()
            }
            // named by its size and digest alone
            _ => continue,
        };
        let answer = field(field(&case, "answer"), "text");
        let limits = Limits::default();
        let mut budget = Budget::new(limits);
        let opened = Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget);
        let mut pdf = match (opened, string(field(answer, "error"))) {
            (Err(PdfError::Password), Some("encrypted"))
            | (Err(PdfError::NotPdf | PdfError::Damaged), Some("unreadable")) => continue,
            (Ok(pdf), None) => pdf,
            (got, then) => {
                let got = got.map(|p| p.pages());
                wrong.push(format!("{id}: {got:?} for {then:?}"));
                continue;
            }
        };
        let count = match field(answer, "count") {
            Value::Int(Int::Small(n)) => usize::try_from(*n).unwrap_or(usize::MAX),
            _ => usize::MAX,
        };
        if pdf.pages() != count {
            wrong.push(format!("{id}: {} pages for {count}", pdf.pages()));
            continue;
        }
        for mode in ["layout", "plain"] {
            let grade = grades.entry(mode).or_default();
            for (page, then) in list(field(answer, mode)).iter().enumerate() {
                budget.next_file();
                let got = match mode {
                    "layout" => pdf.layout_text(page, &mut budget).map(|t| t.text),
                    _ => pdf.plain_text(page, &mut budget).map(|t| t.text),
                };
                grade.pages += 1;
                match (&got, string(then)) {
                    (Ok(got), Some(then)) if got == then => grade.same += 1,
                    (Err(_), None) => grade.same += 1,
                    (Ok(got), Some(then)) if cells(got) == cells(then) => {
                        grade.same_cells += 1;
                    }
                    _ => {
                        let then = string(then);
                        grade
                            .differ
                            .push(format!("{id} p{page}: {got:?}\n      for {then:?}"));
                    }
                }
            }
        }
    }
    for (mode, g) in &grades {
        println!(
            "{set} {mode}: {} pages, {} the same, {} the same cells, {} different",
            g.pages,
            g.same,
            g.same_cells,
            g.differ.len()
        );
        for d in g.differ.iter().take(8) {
            println!("  {d:.600}");
        }
    }
    for w in wrong.iter().take(20) {
        println!("  {w}");
    }
    assert!(wrong.is_empty(), "{set}: {} files differ", wrong.len());
    for (mode, g) in grades {
        assert_eq!(g.same, g.pages, "{set} {mode}");
    }
}

#[test]
fn text_matches_pypdf_7_4_1_on_the_lab_fixtures() {
    compare("fixtures", 12);
}

#[test]
fn text_matches_pypdf_7_4_1_on_the_report_variants() {
    compare("variants", 40);
}

#[test]
fn text_matches_pypdf_7_4_1_on_the_prints() {
    compare("prints", 20);
}

#[test]
fn text_matches_pypdf_7_4_1_on_the_features() {
    compare("features", 10);
}

#[test]
fn text_matches_pypdf_7_4_1_on_the_tests_pdfs() {
    compare("tests", 1146);
}

/// The work and the memory counted for each recorded file, added up: a count left out or made twice changes them
#[test]
fn the_work_and_memory_of_the_recorded_files_are_counted() {
    let blobs = blobs();
    let (mut cells, mut held) = (0, 0);
    for set in ["features", "fixtures"] {
        for case in pack(set) {
            let pdf = field(&case, "pdf");
            let data = match (string(field(pdf, "blob")), string(field(pdf, "fixture"))) {
                (Some(blob), _) => blobs.get(blob).cloned(),
                (None, Some(path)) => fs::read(repository().join("tests/fixtures").join(path)).ok(),
                _ => None,
            };
            if let Some(data) = data {
                let (work, memory) = counted(&Held(Arc::new(data)));
                cells += work;
                held += memory;
            }
        }
    }
    assert_eq!((cells, held), (841_832, 1_174_644));
}
