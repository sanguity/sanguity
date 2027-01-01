//! Which column each header names, as the server reads it (the `field` rows of tests/data/payments_csv.tsv), and what
//! a read still holds when it ends

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};

use super::{Col, IMPORTER, field};
use crate::Edition;
use crate::import::payments::PaymentsRefusal;
use crate::import::{Ask, Budget, Column, Files, Limits, Open, OpenError};

const TABLE: &str = include_str!("../data/payments_csv.tsv");

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

#[test]
fn headers_name_the_columns_the_server_reads_them_as() {
    let mut found = 0;
    let mut differ = Vec::new();
    for line in TABLE.lines() {
        let mut parts = line.split('\t');
        if parts.next() != Some("field") {
            continue;
        }
        found += 1;
        let args = parts.next().map_or(Value::Null, read);
        let header = match &args {
            Value::Array(args) => match args.first() {
                Some(Value::Str(header)) => header.clone(),
                _ => String::new(),
            },
            _ => String::new(),
        };
        let expected = match parts.next().map(read) {
            Some(Value::Str(name)) => Some(name),
            _ => None,
        };
        let got = field(&header).map(|col| col.name().to_owned());
        if got != expected {
            differ.push((header, got, expected));
        }
    }
    assert!(found > 110, "{found} rows");
    assert_eq!(differ, Vec::new());
}

#[test]
fn every_column_has_a_name_and_spellings_that_name_it() {
    for col in Col::ALL {
        assert!(!col.name().is_empty());
        assert!(!col.spellings().is_empty());
        for spelling in col.spellings() {
            assert_eq!(field(spelling), Some(col), "{spelling}");
        }
    }
}

struct Bytes(String);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_bytes()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn ask() -> Ask {
    let now = DateTime {
        date: Date {
            year: 2026,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(Edition::Server, now)
}

/// What is held once the files are read
fn held(files: &[(&str, String)]) -> u64 {
    held_of(files, &ask())
}

fn held_of(files: &[(&str, String)], a: &Ask) -> u64 {
    let each = files.iter().map(|(rel, text)| {
        let file: Arc<dyn Open> = Arc::new(Bytes(text.clone()));
        ((*rel).to_owned(), file)
    });
    let mut b = Budget::new(Limits::default());
    let out = (IMPORTER.parse)(&Files::new(each.collect()), a, &mut b);
    assert!(out.is_ok());
    b.held()
}

/// Rows of $0, of which nothing is kept
fn zeroes(rows: usize) -> String {
    format!(
        "Date,Payee,Amount,Memo\n{}",
        "2026-01-02,Clinic 123456789,0,copay\n".repeat(rows)
    )
}

#[test]
fn a_file_s_rows_are_given_back() {
    assert!(held(&[("a.csv", zeroes(20_000))]) < 4_000);
    let two = [("a.csv", zeroes(20_000)), ("b.csv", zeroes(20_000))];
    assert!(held(&two) < 8_000);
}

#[test]
fn what_a_broken_file_held_is_given_back() {
    let broken = format!("{}2026-01-02,{},1,x\n", zeroes(5_000), "a".repeat(131_073));
    let alone = held(&[("a.csv", zeroes(1))]);
    let with = held(&[("a.csv", zeroes(1)), ("b.csv", broken)]);
    // the sentence that says why it wasn't read
    assert!(with < alone + 2_000, "{with} and {alone}");
}

#[test]
fn a_file_refused_for_its_columns_gives_back_its_header_row() {
    let other = format!(
        "Date,Payee,Amount,{}\n2026-01-02,A,1,2\n",
        "n".repeat(100_000)
    );
    let mut a = ask();
    a.named = vec![("memo".to_owned(), Column::Named("Memo".to_owned()))];
    let good = "Date,Payee,Amount,Memo\n2026-01-02,Clinic,0,x\n".to_owned();
    let alone = held_of(&[("a.csv", good.clone())], &a);
    let with = held_of(&[("a.csv", good), ("b.csv", other)], &a);
    assert!(with < alone + 2_000, "{with} and {alone}");
}

#[test]
fn a_refusal_s_sentence_has_room_before_it_is_made() {
    let missing = PaymentsRefusal::MissingColumns {
        rel: "pay.csv".to_owned(),
        missing: Col::ALL.to_vec(),
        cells: (0..1_000).map(|n| format!("a column \"{n}\"")).collect(),
    };
    let none = PaymentsRefusal::NoneRead {
        said: vec!["a sentence".repeat(1_000)],
    };
    for refusal in [missing, none] {
        for edition in [Edition::Server, Edition::Phone] {
            let most = refusal.said_most(edition);
            assert!(most >= refusal.said(edition).len(), "{}", refusal.name());
        }
    }
}
