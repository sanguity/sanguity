//! The whole read of a lab spreadsheet: every file's rows, what is said of them and what a read may take. The sentences
//! are what 0.4.2 says of the same files. Everything is made up.

use std::fmt::Write as _;
use std::sync::Arc;

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::Value;
use records::Edition;
use records::import::csv::{IMPORTER, mapper};
use records::import::{
    Ask, Budget, Column, Columns, Field, Files, HeaderRow, Limits, Open, OpenError, Read, Refusal,
    SavedLayout, Stop, Warning, check,
};
use records::labs::row::LabResult;

/// The time the reads here are made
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

fn files<T: AsRef<[u8]>>(of: &[(&str, T)]) -> Files {
    let held = of.iter().map(|(rel, bytes)| {
        let file: Arc<dyn Open> = Arc::new(Held(bytes.as_ref().to_vec()));
        ((*rel).to_owned(), file)
    });
    Files::new(held.collect())
}

fn parse_within(files: &Files, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(
        files,
        &Ask::new(Edition::Server, NOW),
        &mut Budget::new(limits),
    )
}

fn parse<T: AsRef<[u8]>>(of: &[(&str, T)]) -> Result<Read, Stop> {
    parse_within(&files(of), Limits::default())
}

fn texts(read: &Read) -> Vec<&str> {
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

fn refused(read: Result<Read, Stop>) -> String {
    match read {
        Err(Stop::Refused(refusal)) => refusal.said(Edition::Server),
        other => format!("not refused: {other:?}"),
    }
}

/// The hidden events, one for each result; no number a test expects where there are none to count
fn results(read: &Read) -> usize {
    let data = read.data.node().into_value();
    let events = match &data {
        Value::Object(data) => data.get("events"),
        _ => None,
    };
    let Some(Value::Array(events)) = events else {
        return usize::MAX;
    };
    let kind = |e: &&Value| match e {
        Value::Object(e) => e.get("k") == Some(&Value::Str("labitem".to_owned())),
        _ => false,
    };
    events.iter().filter(kind).count()
}

const HEAD: &str = "Date,Test,Value\n";

#[test]
fn a_second_table_isnt_read() {
    let text =
        "Date,Test,Value\n2025-01-01,A,1\nTest,Date,Value\n2025-01-02,B,2\n2025-01-03,C,3\n,,\n";
    let read = parse(&[("a.csv", text)]).unwrap();
    assert_eq!(results(&read), 1);
    assert_eq!(
        texts(&read),
        [
            "a.csv: line 3 names the columns again in another order, so it and the 2 rows after it weren't read. \
             Upload them as a file of their own."
        ]
    );
}

#[test]
fn the_warnings_fold_at_five() {
    let mut text = HEAD.to_owned();
    for i in 0..7 {
        writeln!(text, "2025-01-01,,{i}").unwrap();
    }
    text.push_str("2025-01-02,B,2\n");
    for i in 0..6 {
        writeln!(text, "2025-01-02,T{i},abc").unwrap();
    }
    let read = parse(&[("a.csv", text)]).unwrap();
    assert_eq!(
        texts(&read),
        [
            "Skipped 7 rows with no test name: a.csv line 2, a.csv line 3, a.csv line 4, a.csv line 5, a.csv line 6 \
             and 2 more.",
            "6 values aren't a number, so they were kept as a text result, not charted: a.csv line 10 ('abc'), a.csv \
             line 11 ('abc'), a.csv line 12 ('abc'), a.csv line 13 ('abc'), a.csv line 14 ('abc') and 1 more.",
        ]
    );
}

const NO_COLUMNS: &str = "b.csv has no column for the date and the test name and the result value. Name the columns \
                          with a header such as the date: 'Date', 'Collected', 'Collection Date'; the test name: \
                          'Test', 'Test Name', 'Tests'; the result value: 'Value', 'Result', 'Result Value'. Columns \
                          found: When, What.";

#[test]
fn a_bad_file_beside_a_good_one_is_not_read_and_said() {
    let read = parse(&[
        ("d.csv", b"".to_vec()),
        ("a.csv", b"Date,Test,Value\n2025-01-01,A,1\n".to_vec()),
        ("c.csv", b"\xff\xfe\x00\xd8A\x00,\x00".to_vec()),
        ("b.csv", b"When,What\n1,2\n".to_vec()),
        ("e.pdf", b"%PDF".to_vec()),
    ])
    .unwrap();
    assert_eq!(read.took, ["a.csv"]);
    assert_eq!(results(&read), 1);
    let not_read: Vec<_> = read
        .warnings
        .iter()
        .map(|w| match w {
            Warning::NotRead { text, file, why } => (file.as_str(), text.as_str(), *why),
            other => panic!("{other:?}"),
        })
        .collect();
    let lacks = format!("Not read: {NO_COLUMNS}");
    assert_eq!(
        not_read,
        [
            ("b.csv", lacks.as_str(), true),
            (
                "c.csv",
                "Not read: 'utf-16-le' codec can't decode bytes in position 2-3: illegal UTF-16 surrogate",
                true
            ),
            ("d.csv", "Not read: d.csv is empty.", true),
        ]
    );
}

#[test]
fn nothing_read_says_every_files_reason() {
    let said = refused(parse(&[("d.csv", ""), ("b.csv", "When,What\n1,2\n")]));
    assert_eq!(said, format!("{NO_COLUMNS} d.csv is empty."));
    assert_eq!(refused(parse(&[("d.csv", "")])), "d.csv is empty.");
    assert_eq!(
        refused(parse(&[("n.pdf", "x")])),
        "The upload has no spreadsheet (.csv, .tsv or .txt file) to read lab results from."
    );
    let text = "Date,Test,Value\n,A,1\n2025-01-01,,2\n";
    assert_eq!(
        refused(parse(&[("a.csv", text)])),
        "No lab results could be read from the spreadsheet. Skipped 1 row with no date: a.csv line 2. Skipped 1 row \
         with no test name: a.csv line 3."
    );
}

#[test]
fn a_file_past_the_size_limit_is_said() {
    let limits = Limits {
        file_bytes: 1024 * 1024,
        ..Limits::default()
    };
    let big = files(&[("sub/a.csv", vec![b'x'; 1024 * 1024 + 1])]);
    assert_eq!(
        refused(parse_within(&big, limits)),
        "a.csv is larger than 1 MB."
    );
}

#[test]
fn the_files_read_are_told_and_the_answer_passes_the_check() {
    let text = "Date,Test,Value,Unit,Reference range,Panel,LOINC\n2025-01-01,Hemoglobin,14,g/dL,13 - 17,CBC,718-7\n\
                2025-01-02,Hemoglobin,8,mmol/L,,CBC,718-7\n2025-01-02,Protein,Negative,,,,\n";
    let read = parse(&[
        ("b.csv", text),
        ("a.tsv", "Date\tTest\tValue\n2025-02-01\tA\t<5\n"),
    ])
    .unwrap();
    assert_eq!(read.took, ["a.tsv", "b.csv"]);
    assert_eq!(results(&read), 4);
    assert_eq!(check(&read), []);
}

/// What `n` results take beside their texts
fn of(n: usize) -> u64 {
    u64::try_from(n * size_of::<LabResult>()).unwrap_or(u64::MAX)
}

#[test]
fn a_result_is_held_against_the_budget() {
    let mut text = HEAD.to_owned();
    for i in 0..1000 {
        writeln!(text, "2025-01-01,T{i},1").unwrap();
    }
    let held = |held_bytes| {
        let limits = Limits {
            held_bytes,
            ..Limits::default()
        };
        parse_within(&files(&[("a.csv", &text)]), limits)
    };
    // the text and the table take under 100 kB, and the results their structs
    assert_eq!(held(of(1000)), Err(Stop::Refused(Refusal::OverLimit)));
    assert!(held(4_000_000).is_ok());
}

#[test]
fn a_files_table_and_a_file_that_cant_be_read_leave_the_others_their_room() {
    let mut unread = HEAD.to_owned();
    for _ in 0..2000 {
        unread.push_str("2025-01-01,,1\n");
    }
    let broken = format!("When,What\n{}", "1,2\n".repeat(8000));
    let names: Vec<String> = (0..20).map(|i| format!("{i:02}.csv")).collect();
    let mut of: Vec<(&str, &str)> = names
        .iter()
        .map(|n| (n.as_str(), unread.as_str()))
        .collect();
    let others: Vec<String> = (0..20).map(|i| format!("x{i:02}.csv")).collect();
    of.extend(others.iter().map(|n| (n.as_str(), broken.as_str())));
    let good = format!("{HEAD}2025-01-01,A,1\n");
    of.push(("z.csv", good.as_str()));
    let limits = Limits {
        held_bytes: 400_000,
        ..Limits::default()
    };
    let read = parse_within(&files(&of), limits).unwrap();
    assert_eq!(read.took.len(), 21);
    assert_eq!(results(&read), 1);
}

fn held(of: &[(&str, &str)], held_bytes: u64) -> Result<Read, Stop> {
    let limits = Limits {
        held_bytes,
        ..Limits::default()
    };
    parse_within(&files(of), limits)
}

/// `n` files named apart, each of `text`
fn times(n: usize, text: &str) -> (Vec<String>, String) {
    (
        (0..n).map(|i| format!("{i:02}.csv")).collect(),
        text.to_owned(),
    )
}

fn held_over(n: usize, text: &str, held_bytes: u64) -> Result<Read, Stop> {
    let (names, text) = times(n, text);
    let of: Vec<(&str, &str)> = names.iter().map(|n| (n.as_str(), text.as_str())).collect();
    held(&of, held_bytes)
}

const OVER: Result<Read, Stop> = Err(Stop::Refused(Refusal::OverLimit));

#[test]
fn a_results_texts_are_held() {
    // ten files of a hundred names of 1,000 characters: over 1 MB of names
    let name = "n".repeat(1000);
    let mut text = HEAD.to_owned();
    for i in 0..100 {
        writeln!(text, "2025-01-01,{name}{i},1").unwrap();
    }
    assert_eq!(held_over(10, &text, 900_000), OVER);
    // and a code, as long
    let mut codes = "Date,Test,Value,LOINC\n".to_owned();
    for i in 0..100 {
        writeln!(codes, "2025-01-01,T{i},1,{name}").unwrap();
    }
    assert_eq!(held_over(10, &codes, 900_000), OVER);
    // a range that isn't read is held twice: as the range, and as what is said of it
    let mut ranges = "Date,Test,Value,Range\n".to_owned();
    for i in 0..100 {
        writeln!(ranges, "2025-01-01,T{i},1,see note 2 {name}").unwrap();
    }
    assert_eq!(held_over(10, &ranges, 2_000_000), OVER);
}

#[test]
fn what_dedupe_and_the_sort_take_is_held() {
    // four files of a thousand results of one test: 1.7 MB of results, and 60 bytes a row more while they are sorted
    let names: Vec<String> = (0..4).map(|i| format!("{i}.csv")).collect();
    let texts: Vec<String> = (0..4)
        .map(|f| {
            let mut text = HEAD.to_owned();
            for i in 0..1000 {
                writeln!(text, "2025-01-01,A,{}", f * 1000 + i).unwrap();
            }
            text
        })
        .collect();
    let files: Vec<(&str, &str)> = names
        .iter()
        .zip(&texts)
        .map(|(n, t)| (n.as_str(), t.as_str()))
        .collect();
    let of_results = of(4096);
    // room for 4,096 results with three texts of 32 bytes each
    let results = of_results + 4000 * 96;
    assert_eq!(held(&files, results + 180_000), OVER);
    assert!(held(&files, results + 320_000).is_ok());
}

#[test]
fn each_distinct_name_is_held_while_dedupe_and_the_sort_work() {
    let long = "n".repeat(1000);
    // twenty files of ten rows, so that a file and its table take little beside all the results
    let held_apart = |head: &str, row: &dyn Fn(usize) -> String, held_bytes| {
        let names: Vec<String> = (0..20).map(|i| format!("{i:02}.csv")).collect();
        let texts: Vec<String> = (0..20)
            .map(|f| {
                let rows: String = (0..10).map(|i| row(f * 10 + i)).collect();
                format!("{head}{rows}")
            })
            .collect();
        let of: Vec<(&str, &str)> = names
            .iter()
            .zip(&texts)
            .map(|(n, t)| (n.as_str(), t.as_str()))
            .collect();
        held(&of, held_bytes)
    };
    // names that are tests: dedupe takes each twice over
    let tests = |i| format!("2025-01-01,{long}{i:04},1\n");
    assert_eq!(held_apart(HEAD, &tests, of(256) + 520_000), OVER);
    assert!(held_apart(HEAD, &tests, of(256) + 820_000).is_ok());
    // names that are panels, which the sort alone takes
    let panels = |i| format!("2025-01-01,A,{i},{long}{i:04}\n");
    assert_eq!(
        held_apart("Date,Test,Value,Panel\n", &panels, of(256) + 340_000),
        OVER
    );
    assert!(held_apart("Date,Test,Value,Panel\n", &panels, of(256) + 820_000).is_ok());
}

#[test]
fn a_columns_words_are_given_back_with_the_file() {
    // forty files of 2,000 units, each its own word, and no result
    let mut text = "Date,Test,Value,Unit\n".to_owned();
    for i in 0..2000 {
        writeln!(text, "2025-01-01,,1,u{i}").unwrap();
    }
    let (names, _) = times(40, "");
    let good = format!("{HEAD}2025-01-01,A,1\n");
    let mut of: Vec<(&str, &str)> = names.iter().map(|n| (n.as_str(), text.as_str())).collect();
    of.push(("z.csv", &good));
    // the words of one file are a set of 4,096 places
    let words = u64::try_from(20 * 4096 * (size_of::<&str>() + 1)).unwrap();
    assert!(held(&of, words).is_ok());
}

#[test]
fn a_file_of_the_limits_size_is_read_and_one_file_alone_is_refused_as_itself() {
    let text = format!("{HEAD}2025-01-01,A,1\n");
    let limits = Limits {
        file_bytes: u64::try_from(text.len()).unwrap(),
        ..Limits::default()
    };
    assert!(parse_within(&files(&[("a.csv", &text)]), limits).is_ok());
    let none = parse(&[("a.csv", "")]);
    assert_eq!(
        none,
        Err(Stop::Refused(Refusal::Empty {
            rel: "a.csv".to_owned()
        }))
    );
}

/// There, and can't be read
struct Shut {
    sized: bool,
}

impl Open for Shut {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        if self.sized {
            Ok(1)
        } else {
            Err(OpenError::Unreadable)
        }
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_is_there_and_cant_be_read_stops_the_whole_read() {
    for sized in [true, false] {
        let good: Arc<dyn Open> = Arc::new(Held(format!("{HEAD}2025-01-01,A,1\n").into_bytes()));
        let shut: Arc<dyn Open> = Arc::new(Shut { sized });
        let of = Files::new(vec![("a.csv".to_owned(), good), ("b.csv".to_owned(), shut)]);
        assert_eq!(parse_within(&of, Limits::default()), Err(Stop::Unreadable));
    }
}

#[test]
fn what_is_kept_of_each_column_that_isnt_read_is_held() {
    let text = format!(
        "Date,Test,Value{}\n2025-01-01,A,1{}\n",
        ",mrn".repeat(5000),
        ",7".repeat(5000)
    );
    // the header and the row come to under 700 kB
    let kept = u64::try_from(5000 * (200 + size_of::<String>())).unwrap();
    assert_eq!(held(&[("a.csv", &text)], kept), OVER);
    assert!(held(&[("a.csv", &text)], 4_000_000).is_ok());
}

#[test]
fn a_list_of_the_widest_rows_cells_is_held() {
    let text = format!("{HEAD}2025-01-01,A,1{}\n", ",".repeat(100_000));
    let list = u64::try_from(100_000 * size_of::<&str>()).unwrap();
    // the file and its table come to under 700 kB
    assert_eq!(held(&[("a.csv", &text)], list), OVER);
    assert!(held(&[("a.csv", &text)], 4_000_000).is_ok());
}

#[test]
fn what_is_held_for_a_files_columns_is_given_back() {
    let wide = ",n".repeat(2000);
    let names: Vec<String> = (0..40).map(|i| format!("{i:02}.csv")).collect();
    let texts: Vec<String> = (0..40)
        .map(|i| format!("Date,Test,Value{wide}\n2025-01-01,T{i},1\n"))
        .collect();
    let files: Vec<(&str, &str)> = names
        .iter()
        .zip(&texts)
        .map(|(n, t)| (n.as_str(), t.as_str()))
        .collect();
    // forty files of 2,000 columns, 24 bytes held for each column: 1.9 MB if none were given back
    assert!(held(&files, 1_000_000).is_ok());
}

#[test]
fn a_file_over_a_limit_stops_the_whole_read() {
    let limits = Limits {
        rows: 3,
        ..Limits::default()
    };
    let two = format!("{HEAD}2025-01-01,A,1\n2025-01-01,B,1\n");
    let read = parse_within(&files(&[("a.csv", &two), ("b.csv", &two)]), limits);
    assert_eq!(read, Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn more_layouts_than_are_matched_at_once_are_refused_unless_every_one_is_remembered() {
    let names: Vec<String> = (0..11).map(|i| format!("{i:02}.csv")).collect();
    let of: Vec<(&str, String)> = names
        .iter()
        .map(|n| (n.as_str(), format!("When,What,{n}\n2025-01-01,A,1\n")))
        .collect();
    let sniffed = mapper::sniff(
        &files(&of),
        Edition::Server,
        &mut Budget::new(Limits::default()),
    )
    .unwrap()
    .unwrap();
    let mut saved: Vec<SavedLayout> = sniffed
        .iter()
        .zip(0..)
        .map(|((_, s), id)| SavedLayout {
            id,
            headers: s.lookup_headers.clone(),
            columns: Vec::new(),
        })
        .collect();
    assert_eq!(mapper::match_layouts(&sniffed, &saved).unwrap().len(), 11);
    saved.pop();
    assert_eq!(
        mapper::match_layouts(&sniffed, &saved),
        Err(Refusal::TooManyLayouts { n: 11 })
    );
    let ten = sniffed.get(..10).unwrap();
    assert_eq!(mapper::match_layouts(ten, &[]).unwrap().len(), 0);
}

fn read_with(text: &str, columns: Columns, at: Option<(usize, [&str; 3])>) -> Result<Read, Stop> {
    let mut ask = Ask::new(Edition::Server, NOW);
    ask.columns = columns;
    if let Some((line, headers)) = at {
        let headers = headers.map(str::to_owned).to_vec().into();
        ask.header_rows
            .insert("a.csv".to_owned(), HeaderRow { line, headers });
    }
    let mut budget = Budget::new(Limits::default());
    (IMPORTER.parse)(&files(&[("a.csv", text)]), &ask, &mut budget)
}

#[test]
fn each_rule_about_the_columns_looks_at_the_rows_and_cells_it_should() {
    let note = "a.csv: the column “Note” (column 5) wasn't read.";
    let status = "a.csv: the column “Status” (column 4) wasn't read.";
    let cases: [(&str, usize, &[&str]); 8] = [
        // rows after a second table's names say nothing of the columns
        (
            "Date,Test,Value,Lab,Note\n2025-01-01,B,4,1,Northfield\nTest,Date,Value,Lab,Note\n\
             C,2025-01-01,5,Northfield,n\n",
            1,
            &[
                "a.csv: line 3 names the columns again in another order, so it and the 1 row after it weren't read. \
                 Upload them as a file of their own.",
                note,
            ],
        ),
        // nor do rows that repeat the names
        (
            "Date,Test,Value,Note\n2025-01-01,A,4,1,\nDate,Test,Value,Note\n2025-01-01,B,5,2,\n",
            2,
            &[
                "a.csv: the column “Note” (column 4) wasn't read.",
                "Skipped 1 row repeating the column names: a.csv line 3.",
                "2 values may go on after the comma, but were read as whole numbers: check them: a.csv line 2 ('4,1'), \
                 a.csv line 4 ('5,2').",
            ],
        ),
        // a column that says nothing of a result isn't named
        (
            "Date,Test,Value,Status\n2025-01-01,A,4,\n,B,4,cancelled\n",
            1,
            &["Skipped 1 row with no date: a.csv line 3."],
        ),
        // a name is a status's with its notes too
        (
            "Date,Test,Value,(Status)\n2025-01-01,A,4,cancelled\n",
            1,
            &[
                "a.csv: the column “(Status)” (column 4) wasn't read. 1 row is marked cancelled, withdrawn or entered \
                 in error there, and was read as a result all the same (line 2).",
            ],
        ),
        // whole words alone mark a result
        (
            "Date,Test,Value,Status\n2025-01-01,A,1,uncancelled\n2025-01-01,B,1,cancelledx\n",
            2,
            &[status],
        ),
        // the other spellings
        (
            "Date,Test,Value,Status\n2025-01-01,A,1,Canceled\n2025-01-01,B,1,entered-in-error\n",
            2,
            &[
                "a.csv: the column “Status” (column 4) wasn't read. 2 rows are marked cancelled, withdrawn or entered \
                 in error there, and were read as results all the same (lines 2, 3).",
            ],
        ),
        // the patient's column that differs, not the status's before it
        (
            "Date,Test,Value,Status,Patient\n2025-01-01,A,1,final,Robin\n2025-01-01,B,1,final,Sam\n",
            2,
            &[
                "a.csv: the columns “Status” (column 4), “Patient” (column 5) weren't read. “Patient” (column 5) has \
                 more than one value, so check that all of these results are one person's.",
            ],
        ),
        (
            "Date,Test,Value,Einheit\n2025-01-01,A,1,x\n",
            1,
            &["a.csv: the column “Einheit” (column 4) wasn't read."],
        ),
    ];
    for (text, n, said) in cases {
        let read = read_with(text, Columns::Known, None).unwrap();
        assert_eq!((results(&read), texts(&read).as_slice()), (n, said));
    }
    // an empty choice for a file isn't a choice of every column
    let empty = Columns::PerFile([("a.csv".to_owned(), Vec::new())].into());
    let read = read_with(cases[7].0, empty, None).unwrap();
    assert_eq!(texts(&read), cases[7].2);
}

#[test]
fn a_file_is_read_by_the_row_it_was_matched_in() {
    let text = "Date,Test,Value\n2025-01-01,A,1\nWhen,What,How\n2025-01-02,B,2\n";
    let chosen = || {
        let named = |name: &str| Column::Named(name.to_owned());
        Columns::All(vec![
            (Field::Date, named("When")),
            (Field::Test, named("What")),
            (Field::Value, named("How")),
        ])
    };
    let read = read_with(text, chosen(), Some((2, ["When", "What", "How"]))).unwrap();
    assert_eq!(results(&read), 1);
    assert_eq!(
        texts(&read),
        ["a.csv: 2 lines above the column names weren't read (lines 1, 2)."]
    );
    assert_eq!(
        refused(read_with(
            text,
            chosen(),
            Some((0, ["When", "What", "How"]))
        )),
        "a.csv's column names aren't the ones its columns were matched to."
    );
}

#[test]
fn a_questions_debug_shows_no_date_from_the_file() {
    let read = read_with("Date,Test,Value\n03/04/2025,A,1\n", Columns::Known, None).unwrap();
    let (_, questions) = read.dates.first().unwrap();
    let shown = format!("{questions:?}");
    assert!(shown.contains("n: 1"), "{shown}");
    for part in ["03", "2025", "March", "April"] {
        assert!(!shown.contains(part), "{shown}");
    }
}

#[test]
fn rows_of_empty_cells_are_no_rows_against_the_limit() {
    // a sheet saved with all its rows, twice: over 2,000,000 lines of delimiters
    let rest = ",,\n".repeat(1_048_574);
    let a = format!("{HEAD}2025-01-01,A,1\n{rest}");
    let b = format!("{HEAD}2025-01-01,B,1\n , ,\n,,\n{rest}");
    let read = parse(&[("a.csv", &a), ("b.csv", &b)]).unwrap();
    assert_eq!((results(&read), texts(&read).len()), (2, 0));
    // the same where columns are offered for matching by hand
    let limits = Limits {
        rows: 3,
        ..Limits::default()
    };
    let unmatched = format!("When,What,How\n{}1,2,3\n", ",,\n".repeat(50));
    let sniffed = mapper::sniff(
        &files(&[("a.csv", &unmatched)]),
        Edition::Server,
        &mut Budget::new(limits),
    );
    assert!(sniffed.unwrap().is_some());
    // rows with anything in them still count
    let rows = |n| format!("{HEAD}{}{rest}", "2025-01-01,A,1\n".repeat(n));
    assert!(parse_within(&files(&[("a.csv", &rows(3))]), limits).is_ok());
    assert_eq!(parse_within(&files(&[("a.csv", &rows(4))]), limits), OVER);
    let many = format!("{HEAD}{}", "a\n".repeat(2_000_001));
    assert_eq!(parse(&[("a.csv", many)]), OVER);
}

/// A line under `Date,Test,Value,Unit`: whether it is a row, told by its number where it must differ
fn line(kind: u8, i: usize) -> (String, bool) {
    let row = match kind {
        0 => format!("2025-01-01,Test {i},1,mg"),
        1 => "2025-01-01,Same,1,mg".to_owned(),
        2 => format!("2025-01-01,,{i},mg"),
        3 => format!(",Test {i},1,mg"),
        4 => format!("31/31/2025,Test {i},1,mg"),
        5 => format!("2025-01-01,Test {i},,mg"),
        6 => "Date,Test,Value,Unit".to_owned(),
        // a decimal comma without quote marks
        7 => format!("2025-01-01,Test {i},4,1,mg"),
        8 => format!("2025-01-01,Test {i},Negative,"),
        9 => return (",,,".to_owned(), false),
        _ => return (String::new(), false),
    };
    (row, true)
}

/// The lines a warning says were left out: rows skipped or repeated, lines above the names, and a second table
fn said_left_out(text: &str) -> usize {
    let of = |rest: &str| rest.split(' ').next().and_then(|n| n.parse::<usize>().ok());
    if let Some(rest) = text
        .strip_prefix("Skipped ")
        .or_else(|| text.strip_prefix("Left out "))
    {
        return of(rest).unwrap_or(0);
    }
    // the second table's names and the rows after them
    if let Some((_, rest)) = text.split_once("in another order, so it and the ") {
        return of(rest).map_or(0, |n| n + 1);
    }
    if text.contains(" above the column names ") {
        return text
            .split_once(": ")
            .and_then(|(_, rest)| of(rest))
            .unwrap_or(0);
    }
    0
}

fn left_out(read: &Read) -> usize {
    texts(read).iter().map(|t| said_left_out(t)).sum()
}

/// The made-up spreadsheets of the tests, each with how many lines it has under its column names
#[test]
fn every_row_of_the_fixtures_is_a_result_or_is_said() {
    let folder = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/fixtures/csv/");
    let each = [
        ("ambiguous_dates.csv", 2),
        ("european_semicolon.csv", 5),
        ("excel_utf16.txt", 2),
        ("tab_iso.tsv", 5),
        ("us_comma.csv", 10),
    ];
    let held: Vec<(&str, Vec<u8>)> = each
        .iter()
        .map(|&(name, _)| (name, std::fs::read(format!("{folder}{name}")).unwrap()))
        .collect();
    let mut all = 0;
    for ((name, bytes), (_, rows)) in held.iter().zip(each) {
        let read = parse(&[(name, bytes)]).unwrap();
        assert_eq!(results(&read) + left_out(&read), rows, "{name}");
        all += rows;
    }
    let read = parse(&held).unwrap();
    assert_eq!(results(&read) + left_out(&read), all);
}

/// How a generated file ends: with nothing more, a second table, or a quote mark nothing closes
fn ending(kind: u8, after: usize) -> (String, usize) {
    let mut text = String::new();
    match kind {
        1 => {
            text.push_str("Test,Date,Value,Unit\n");
            for i in 0..after {
                text.push_str(&format!("Later {i},2025-01-02,1,mg\n"));
            }
            (text, after + 1)
        }
        2 => {
            text.push_str("\"2025-01-01,Open,1,mg\n");
            for i in 0..after {
                text.push_str(&format!("2025-01-02,Inside {i},1,mg\n"));
            }
            (text, after + 1)
        }
        _ => (text, 0),
    }
}

proptest! {
    #[test]
    fn every_row_is_a_result_or_is_said(kinds in prop::collection::vec(0_u8..11, 0..60)) {
        let mut text = "Date,Test,Value,Unit\n2025-01-01,First,1,mg\n".to_owned();
        let mut rows = 1;
        for (i, &kind) in kinds.iter().enumerate() {
            let (row, counts) = line(kind, i);
            writeln!(text, "{row}").unwrap();
            rows += usize::from(counts);
        }
        let read = parse(&[("a.csv", text)]).unwrap();
        prop_assert_eq!(results(&read) + left_out(&read), rows);
    }

    #[test]
    fn every_row_of_several_files_is_a_result_or_is_said(
        of in prop::collection::vec(
            (0_usize..3, prop::collection::vec(0_u8..11, 0..20), 0_u8..3, 0_usize..4),
            1..4,
        )
    ) {
        let mut held = Vec::new();
        let mut rows = 0;
        for (f, (above, kinds, end, after)) in of.iter().enumerate() {
            let mut text = "a,b,c\n".repeat(*above);
            // no line twice across the files, but those of one kind that are
            writeln!(text, "Date,Test,Value,Unit\n2025-01-01,First {f},1,mg").unwrap();
            rows += above + 1;
            for (i, &kind) in kinds.iter().enumerate() {
                let (row, counts) = line(kind, f * 100 + i);
                writeln!(text, "{row}").unwrap();
                rows += usize::from(counts);
            }
            let (end, lines) = ending(*end, *after);
            text.push_str(&end);
            rows += lines;
            held.push((format!("{f}.csv"), text));
        }
        let held: Vec<(&str, &String)> = held.iter().map(|(n, t)| (n.as_str(), t)).collect();
        let read = parse(&held).unwrap();
        prop_assert_eq!(results(&read) + left_out(&read), rows);
    }
}

#[test]
fn a_refused_files_sentence_is_held() {
    // the sentence quotes the file's whole row of names
    let name = "n".repeat(100_000);
    let bad = format!("Date,Test,{name}\n2025-01-01,A,1\n");
    let good: String = std::iter::once(HEAD.to_owned())
        .chain((0..2000).map(|i| format!("2025-01-01,A,{i}\n")))
        .collect();
    let least = |of: &[(&str, &str)]| {
        let (mut over, mut enough) = (0, 1 << 30);
        while enough - over > 1 {
            let n = over + (enough - over) / 2;
            if held(of, n).is_ok() {
                enough = n;
            } else {
                over = n;
            }
        }
        enough
    };
    let alone = least(&[("b.csv", &good)]);
    let beside = least(&[("a.csv", &bad), ("b.csv", &good)]);
    // the names kept for the sentence, and the sentence
    assert!(beside - alone >= 190_000, "{alone} {beside}");
}

#[test]
fn each_file_of_an_upload_has_its_own_cells_and_the_upload_has_twenty_files_worth() {
    // ten results and a sheet's empty rows
    let results: String = (0..10).map(|i| format!("2025-01-01,A{i},{i}\n")).collect();
    let sheet = format!("{HEAD}{results}{}", ",,,,,,,,,,\n".repeat(100));
    let one = [("a.csv", sheet.as_str())];
    let read = |of: &[(&str, &str)], cells: u64| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        parse_within(&files(of), limits).is_ok()
    };
    let (mut over, mut enough) = (0, 1_u64 << 20);
    while enough - over > 1 {
        let n = over + (enough - over) / 2;
        if read(&one, n) {
            enough = n;
        } else {
            over = n;
        }
    }
    let names: Vec<String> = (0..21).map(|i| format!("{i}.csv")).collect();
    let many: Vec<(&str, &str)> = names.iter().map(|n| (n.as_str(), sheet.as_str())).collect();
    assert!(read(&many[..2], enough));
    assert!(read(&many[..20], enough));
    assert!(!read(&many, enough));
    // the calls before a parse read each file from its start too
    let limits = Limits {
        cells: enough,
        ..Limits::default()
    };
    let two = files(&many[..2]);
    let ask = Ask::new(Edition::Server, NOW);
    assert!((IMPORTER.detect)(&two, &ask, &mut Budget::new(limits)).is_ok());
    let reads = IMPORTER.reads.unwrap();
    assert_eq!(
        reads(&two, &ask, &mut Budget::new(limits)).map(|r| r.len()),
        Ok(2)
    );
}

/// The budget after `of` is read with the least total that reads it: what is free in it is what the read gave back
fn read_with_the_least_total(of: &Files) -> Budget {
    let with = |total_bytes| {
        let limits = Limits {
            total_bytes,
            ..Limits::default()
        };
        let mut budget = Budget::new(limits);
        let read = (IMPORTER.parse)(of, &Ask::new(Edition::Server, NOW), &mut budget);
        (read.is_ok(), budget)
    };
    let (mut refused, mut read) = (0, Limits::default().total_bytes);
    while read - refused > 1 {
        let mid = refused + (read - refused) / 2;
        if with(mid).0 {
            read = mid;
        } else {
            refused = mid;
        }
    }
    let (ok, budget) = with(read);
    assert!(ok);
    budget
}

/// The most that was held was held while the answer was made, so what was taken for that work is free afterwards: had
/// it been given back before, the least total would be what is left held at the end, and nothing would be free
#[test]
fn the_work_bytes_are_held_while_the_answer_is_made() {
    let mut text = HEAD.to_owned();
    for i in 0..2000 {
        writeln!(text, "2025-01-02,t{i},4").unwrap();
    }
    let mut budget = read_with_the_least_total(&files(&[("a.csv", text)]));
    assert_eq!(budget.hold(2000 * 60), Ok(()));
}

/// As above, for the work of leaving repeats out, where the answer is made of few of the rows read
#[test]
fn the_work_bytes_are_held_while_repeats_are_left_out() {
    let text = format!("{HEAD}{}", "2025-01-02,A,4\n".repeat(300));
    let names: Vec<String> = (0..10).map(|i| format!("{i}.csv")).collect();
    let of: Vec<(&str, &str)> = names.iter().map(|n| (n.as_str(), text.as_str())).collect();
    let mut budget = read_with_the_least_total(&files(&of));
    assert_eq!(budget.hold(3000 * 50), Ok(()));
}

/// A file marked UTF-16 that isn't gives back what was held for it, or three of them would leave the next no room
#[test]
fn a_file_that_cant_be_decoded_holds_nothing_after() {
    let mut bad = b"\xff\xfe\x00\xd8A\x00".to_vec();
    bad.resize(100_000, b'a');
    let good = b"Date,Test,Value\n2025-01-01,A,1\n".to_vec();
    let of = [
        ("a.csv", bad.clone()),
        ("b.csv", bad.clone()),
        ("c.csv", bad),
        ("d.csv", good),
    ];
    let limits = Limits {
        held_bytes: 300_000,
        ..Limits::default()
    };
    let read = parse_within(&files(&of), limits).unwrap();
    assert_eq!(read.took, ["d.csv"]);
    assert_eq!(results(&read), 1);
}
