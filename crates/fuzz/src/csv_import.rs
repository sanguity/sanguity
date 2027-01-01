//! The `csv` target: any bytes as a spreadsheet upload and what is asked of it, every call of the lab spreadsheet
//! importer under small limits. It panics where a read gives more than a limit allows, or holds more afterwards than its
//! results take, and says whether a parse gave an answer. No message here holds any of the input.
//! `records/tests/fuzz_csv.rs` takes this file in too.
//!
//! The choices are the input's last bytes, one at a time from the end; a byte that isn't there is 0. After the first six
//! comes one whose bits ask for more: 1 one to five files under [`NAMES`], 2 rows of column names nobody sniffed, 4 any
//! field's column by its name, 8 files that don't open or say another size, 16 another table of lab names.

use std::hint::black_box;
use std::io::Read as _;
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::Value;
use records::Edition;
use records::import::csv::mapper;
use records::import::{
    Answers, Ask, Budget, Column, Columns, Data, Field, Files, HeaderRow, IMPORTERS, Importer,
    Limits, Open, OpenError, Read, SavedLayout, Warning, check,
};
use records::labs::dates::DayMonth;
use records::labs::names::LabNames;

/// A file may be twice what is read to recognise it
/// The time every read here is made
const NOW: DateTime = DateTime {
    date: Date {
        year: 2026,
        month: 3,
        day: 1,
    },
    hour: 12,
    minute: 0,
    second: 0,
    micro: 0,
    offset: Some(Offset(3600, 0)),
};

pub fn limits() -> Limits {
    Limits {
        file_bytes: 32_768,
        cells: 4000,
        rows: 200,
        held_bytes: 1 << 20,
        answer_bytes: 256 << 10,
        total_bytes: 272 << 10,
        ..Limits::default()
    }
}

pub struct Held(pub Vec<u8>);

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

/// The names a person's upload can have: repeats, dot files, either case, marks that turn text round, other endings
pub const NAMES: [&str; 16] = [
    "a.csv",
    "b.csv",
    ".a.csv",
    "x/.a.csv",
    "x/a.csv",
    "A.CSV",
    "b.Csv",
    "a\u{202e}vsc.csv",
    "\u{200f}a.csv",
    "a.csv\u{202e}",
    ".csv",
    "__MACOSX/._a.csv",
    "a.tsv",
    "a.TXT",
    "a.dat",
    "",
];

/// Names a row of column names, or a column chosen by its name, may have
const COLUMN_NAMES: [&str; 18] = [
    "Date",
    "Time",
    "Test",
    "Value",
    "Unit",
    "Range",
    "Low",
    "High",
    "Flag",
    "Panel",
    "Lab",
    "Loinc",
    "",
    " value ",
    "VALUE",
    "Value\u{202e}",
    "date",
    "nothing",
];

/// A table of lab names that isn't the built-in one, with other spellings for what the made-up spreadsheets hold
const OTHER_NAMES: &str = r#"{"labs": {
    "Glucose": {"aliases": ["a", "4", "Test"], "loinc": "2345-7", "display": "Sugar"},
    "HGB": {"aliases": ["Value", "Unit", "mg/dL"], "loinc": 718},
    "Date": {"aliases": ["2025-01-02", "H", "Negative"]}
}}"#;

/// A file that opens, or says its size, as `how` has it
struct Odd {
    bytes: Vec<u8>,
    how: u8,
}

/// Fails where it is read
struct Breaks;

impl std::io::Read for Breaks {
    fn read(&mut self, _buf: &mut [u8]) -> std::io::Result<usize> {
        Err(std::io::ErrorKind::Other.into())
    }
}

impl Open for Odd {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        match self.how % 8 {
            1 => Err(OpenError::Missing),
            2 => Err(OpenError::Unreadable),
            // breaks part of the way
            3 => {
                let half = self
                    .bytes
                    .get(..self.bytes.len() / 2)
                    .unwrap_or(&self.bytes);
                Ok(Box::new(half.chain(Breaks)))
            }
            _ => Ok(Box::new(self.bytes.as_slice())),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        let len = u64::try_from(self.bytes.len()).map_err(|_| OpenError::Unreadable)?;
        match self.how % 8 {
            4 => Err(OpenError::Missing),
            5 => Err(OpenError::Unreadable),
            6 if self.how < 128 => Ok(0),
            6 => Ok(u64::MAX),
            7 => Ok(len / 2),
            _ => Ok(len),
        }
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// The last bytes of the input choose, so that a spreadsheet given as it is stays one: what is left, and the choice
fn take(data: &[u8]) -> (&[u8], u8) {
    data.split_last()
        .map_or((data, 0), |(&last, rest)| (rest, last))
}

/// One of `from`, by the next byte
fn one(data: &mut &[u8], from: &[&'static str]) -> &'static str {
    let (rest, choice) = take(data);
    *data = rest;
    let at = usize::from(choice) % from.len().max(1);
    from.get(at).copied().unwrap_or_default()
}

fn byte(data: &mut &[u8]) -> u8 {
    let (rest, choice) = take(data);
    *data = rest;
    choice
}

/// What is asked, and how the files are made of what is left
struct Asked {
    a: Ask,
    /// Rows of column names nobody sniffed
    rows: std::collections::BTreeMap<String, HeaderRow>,
    files: Vec<(String, Arc<dyn Open>)>,
}

fn header_row(data: &mut &[u8]) -> HeaderRow {
    let line = match byte(data) {
        255 => usize::MAX,
        254 => usize::MAX - 1,
        253 => 16_384,
        n => usize::from(n % 8),
    };
    let most = match byte(data) {
        255 => 600,
        n => usize::from(n % 8),
    };
    let headers: Vec<String> = (0..most)
        .map(|_| one(data, &COLUMN_NAMES).to_owned())
        .collect();
    HeaderRow {
        line,
        headers: headers.into(),
    }
}

/// Columns chosen by name, for any of the fields
fn named(data: &mut &[u8]) -> Columns {
    let bits = u16::from_le_bytes([byte(data), byte(data)]);
    let map: Vec<_> = Field::ALL
        .iter()
        .zip(0_u16..)
        .filter(|&(_, bit)| bits & (1 << bit) != 0)
        .map(|(&field, _)| (field, Column::Named(one(data, &COLUMN_NAMES).to_owned())))
        .collect();
    if byte(data).is_multiple_of(2) {
        Columns::All(map)
    } else {
        Columns::PerFile([(one(data, &NAMES).to_owned(), map)].into())
    }
}

fn ask(data: &[u8]) -> Asked {
    let (data, edition) = take(data);
    let (data, prefer) = take(data);
    let (data, mapped) = take(data);
    let (data, column) = take(data);
    let (data, cut) = take(data);
    let mut a = Ask::new(
        if edition % 2 == 0 {
            Edition::Server
        } else {
            Edition::Phone
        },
        NOW,
    );
    a.prefer = match prefer % 3 {
        0 => None,
        1 => Some(DayMonth::MonthFirst),
        _ => Some(DayMonth::DayFirst),
    };
    // up to three fields from the one chosen, so that a choice may name a column twice
    let fields = Field::ALL.iter().skip(usize::from(mapped % 16));
    let map: Vec<_> = fields
        .take(1 + usize::from(mapped / 16 % 3))
        .zip(0_u8..)
        .map(|(&field, i)| {
            let column = if column % 2 == 0 {
                Column::At(usize::from((column / 2).wrapping_add(i)))
            } else {
                Column::Named("Value".to_owned())
            };
            (field, column)
        })
        .collect();
    if !map.is_empty() {
        a.columns = if mapped < 128 {
            Columns::All(map)
        } else {
            Columns::PerFile([("a.csv".to_owned(), map)].into())
        };
    }
    let (data, answers) = take(data);
    let how = |first: bool| {
        if first {
            DayMonth::MonthFirst
        } else {
            DayMonth::DayFirst
        }
    };
    let chosen: Answers = ['/', '.', '-']
        .into_iter()
        .zip([1_u8, 2, 4])
        .filter(|&(_, bit)| answers & bit != 0)
        .map(|(sep, bit)| (sep, how(answers & (bit << 3) != 0)))
        .collect();
    for rel in NAMES {
        a.dates.insert(rel.to_owned(), chosen.clone());
    }
    if answers >= 128 {
        let names = ["HGB", "Glucose", "a", "4"];
        a.names = a.names.as_reported(names.map(str::to_owned).into());
    }
    let (mut data, more) = take(data);
    let mut names = Vec::new();
    if more & 1 != 0 {
        for _ in 0..=byte(&mut data) % 5 {
            names.push(one(&mut data, &NAMES));
        }
    }
    let mut rows = std::collections::BTreeMap::new();
    if more & 2 != 0 {
        for _ in 0..=byte(&mut data) % 3 {
            let rel = one(&mut data, &NAMES).to_owned();
            rows.insert(rel, header_row(&mut data));
        }
    }
    if more & 4 != 0 {
        a.columns = named(&mut data);
    }
    let mut how = [0_u8; 5];
    if more & 8 != 0 {
        how = how.map(|_| byte(&mut data));
    }
    if more & 16 != 0 {
        let table = if byte(&mut data).is_multiple_of(2) {
            Some(OTHER_NAMES)
        } else {
            // the list is read from the input too
            std::str::from_utf8(data).ok()
        };
        a.names = table
            .and_then(|json| LabNames::read(json).ok())
            .unwrap_or_default();
    }
    let parts: Vec<(&str, &[u8])> = if names.is_empty() {
        // two files, where the input is cut
        let at = data.len().saturating_mul(usize::from(cut)) / 256;
        let (first, second) = data.split_at_checked(at).unwrap_or((data, &[]));
        let two = [("b.csv", first), ("a.csv", second)];
        two.into_iter()
            .filter(|(_, bytes)| !bytes.is_empty())
            .collect()
    } else {
        let each = data.len().div_ceil(names.len()).max(1);
        let cuts = data.chunks(each).chain(std::iter::repeat(&[][..]));
        names.into_iter().zip(cuts).collect()
    };
    let files = parts
        .into_iter()
        .zip(how)
        .map(|((rel, bytes), how)| {
            let bytes = bytes.to_vec();
            let file: Arc<dyn Open> = Arc::new(Odd { bytes, how });
            (rel.to_owned(), file)
        })
        .collect();
    Asked { a, rows, files }
}

/// Every text of an answer, as often as it holds it
fn texts(v: &Value) -> usize {
    match v {
        Value::Str(s) => s.len(),
        Value::Array(items) => items.iter().map(texts).sum(),
        Value::Object(map) => map.iter().map(|(_, v)| texts(v)).sum(),
        _ => 0,
    }
}

/// Holds an answer to the limits it was read within
fn within(read: &Read) {
    // the words of the answer that aren't counted are under as much again
    let most = limits().answer_bytes.saturating_mul(2);
    let data = read.data.node().into_value();
    assert!(u64::try_from(texts(&data)).is_ok_and(|n| n <= most));
    let results = match &data {
        Value::Object(data) => match data.get("events") {
            Some(Value::Array(events)) => events.len(),
            _ => 0,
        },
        _ => 0,
    };
    // a result and a day for each row at most
    assert!(u64::try_from(results).is_ok_and(|n| n <= limits().rows.saturating_mul(2)));
}

/// What `b` holds: what is left of the limit is found by halving
fn held(b: &mut Budget) -> usize {
    let limit = usize::try_from(b.limits().held_bytes).unwrap_or(usize::MAX);
    let (mut free, mut over) = (0, limit.saturating_add(1));
    while over - free > 1 {
        let n = free + (over - free) / 2;
        if b.hold(n).is_ok() {
            b.release(n);
            free = n;
        } else {
            over = n;
        }
    }
    limit - free
}

/// Holds what a read leaves held to what its results take. A file that wasn't read keeps its sentence, and a result left
/// out as a repeat what it took, so that there it is as much at least.
fn holds_the_results(importer: &Importer, files: &Files, a: &Ask) {
    // no total, so that what is left to hold doesn't go by the answer
    let mut b = Budget::new(Limits {
        total_bytes: u64::MAX,
        ..limits()
    });
    let Ok(read) = (importer.parse)(files, a, &mut b) else {
        return;
    };
    let Data::Labs(labs) = &read.data else {
        return;
    };
    let (results, held) = (labs.results_bytes(), held(&mut b));
    let more = read.warnings.iter().any(|w| match w {
        Warning::NotRead { .. } => true,
        Warning::Plain(text) => text.contains("that appeared twice"),
        Warning::Check(_) | Warning::LeftOut { .. } => false,
    });
    assert!(held >= results, "less is held than the results take");
    assert!(
        more || held == results,
        "more is held than the results take"
    );
}

/// Whether a parse gave an answer, which is held to the limits
fn parsed(importer: &Importer, files: &Files, a: &Ask) -> bool {
    holds_the_results(importer, files, a);
    match (importer.parse)(files, a, &mut Budget::new(limits())) {
        Ok(read) => {
            within(&read);
            black_box(check(&read));
            true
        }
        Err(records::import::Stop::Refused(refused)) => {
            black_box(refused.said(a.edition));
            false
        }
        Err(records::import::Stop::Unreadable) => false,
    }
}

pub fn csv(data: &[u8]) -> bool {
    let Asked { mut a, rows, files } = ask(data);
    let files = Files::new(files);
    let budget = || Budget::new(limits());
    a.header_rows = rows.clone();
    for importer in IMPORTERS {
        black_box((importer.detect)(&files, &a, &mut budget()).is_ok());
        if let Some(reads) = importer.reads {
            black_box(reads(&files, &a, &mut budget()).is_ok());
        }
        if let Some(refusal) = importer.refusal
            && let Ok(Some(refused)) = refusal(&files, &a, &mut budget())
        {
            black_box(refused.said(a.edition));
        }
        if let Ok(Some(sniffed)) = mapper::sniff(&files, a.edition, &mut budget()) {
            let saved: Vec<SavedLayout> = sniffed
                .iter()
                .map(|(_, s)| SavedLayout {
                    id: 1,
                    headers: s.lookup_headers.clone(),
                    columns: Vec::new(),
                })
                .collect();
            black_box(mapper::match_layouts(&sniffed, &saved).is_ok());
            a.header_rows = mapper::header_rows(&sniffed);
        }
    }
    let mut answered = false;
    for importer in IMPORTERS {
        answered |= parsed(importer, &files, &a);
    }
    // and with the rows of column names nobody sniffed, which those found above have taken the place of
    if !rows.is_empty() {
        a.header_rows = rows;
        for importer in IMPORTERS {
            answered |= parsed(importer, &files, &a);
        }
    }
    answered
}
