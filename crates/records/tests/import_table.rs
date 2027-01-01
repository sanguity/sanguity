//! A lab spreadsheet's text, header and rows, whether an upload is one, and what is said where it isn't. Made-up files.

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::re::{Flags, Regex};
use records::Edition;
use records::import::csv::detect::{detect, kept, only_spreadsheets, reads};
use records::import::csv::header::{
    self, Again, Header, Named, Table, bare_header, candidates, delimiter, field, names_again,
    norm, same_headers,
};
use records::import::csv::refusal::refusal;
use records::import::csv::text::{head_text, read_text};
use records::import::{
    Ask, Budget, Column, ColumnMap, Field, Files, HeaderRow, Limits, Open, OpenError, Refusal,
    Stop, Unfit,
};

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

struct Held {
    bytes: Vec<u8>,
    opens: Arc<AtomicUsize>,
}

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        self.opens.fetch_add(1, Ordering::Relaxed);
        Ok(Box::new(self.bytes.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.bytes.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn counted(files: &[(&str, &[u8])]) -> (Files, Arc<AtomicUsize>) {
    let opens = Arc::new(AtomicUsize::new(0));
    let held = files.iter().map(|(rel, bytes)| {
        let file: Arc<dyn Open> = Arc::new(Held {
            bytes: bytes.to_vec(),
            opens: Arc::clone(&opens),
        });
        ((*rel).to_owned(), file)
    });
    (Files::new(held.collect()), opens)
}

fn files(of: &[(&str, &[u8])]) -> Files {
    counted(of).0
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn ask() -> Ask {
    Ask::new(Edition::Server, NOW)
}

fn table_of(text: &str) -> Result<Table, Stop> {
    header::table(&"l.csv".to_owned(), text, None, false, None, &mut budget())
}

/// The table read with the first three columns chosen as the date, the test and the value
fn matched(text: &str) -> Result<Table, Stop> {
    matched_at(text, None)
}

fn matched_at(text: &str, at: Option<&HeaderRow>) -> Result<Table, Stop> {
    let map: ColumnMap = vec![
        (Field::Date, Column::At(0)),
        (Field::Test, Column::At(1)),
        (Field::Value, Column::At(2)),
    ];
    header::table(
        &"l.csv".to_owned(),
        text,
        Some(&map),
        true,
        at,
        &mut budget(),
    )
}

/// Each row's line and cells
fn rows(t: &Table) -> Vec<(usize, Vec<String>)> {
    (0..t.rows.len())
        .map(|r| {
            let cells = (0..t.rows.cells(r))
                .filter_map(|i| t.rows.cell(r, i).map(str::to_owned))
                .collect();
            (t.rows.line(r).unwrap_or_default(), cells)
        })
        .collect()
}

fn head(text: &str) -> Option<Header> {
    header::header(text, &mut budget()).ok().flatten()
}

type Reads = fn(&dyn Open, &mut Budget) -> Result<String, Stop>;

fn text_of(read: Reads, bytes: &[u8]) -> Result<String, Stop> {
    let held = Held {
        bytes: bytes.to_vec(),
        opens: Arc::default(),
    };
    read(&held, &mut budget())
}

fn read(bytes: &[u8]) -> Result<String, Stop> {
    text_of(read_text, bytes)
}

fn cut(bytes: &[u8]) -> Result<String, Stop> {
    text_of(head_text, bytes)
}

#[test]
fn text_is_decoded_and_its_lines_end_in_a_line_feed() {
    assert_eq!(read(b"a\r\nb\rc\r\r\n"), Ok("a\nb\nc\n\n".to_owned()));
    assert_eq!(read(b"\xef\xbb\xbfa"), Ok("a".to_owned()));
    // not UTF-8: every byte as Windows-1252, the mark too
    assert_eq!(read(b"\xef\xbb\xbf\xe4"), Ok("ï»¿ä".to_owned()));
    assert_eq!(read(b"\xff\xfea\x00"), Ok("a".to_owned()));
    let bad = read(b"\xff\xfe\x00\xd8A\x00,\x00");
    assert!(matches!(bad, Err(Stop::Refused(Refusal::NotText { .. }))));
}

#[test]
fn a_cut_read_leaves_out_the_half_line_and_the_half_character() {
    // a short file is whole
    assert_eq!(cut(b"a\r\nb"), Ok("a\nb".to_owned()));
    let mut long = b"Datum,Wert\r\n".to_vec();
    long.resize(16_383, b'x');
    long.extend("ü\n".as_bytes());
    assert_eq!(cut(&long), Ok("Datum,Wert\n".to_owned()));
    // exactly the limit counts as cut
    let mut exact = b"a\nb".to_vec();
    exact.resize(16_384, b'b');
    assert_eq!(cut(&exact), Ok("a".to_owned()));
}

#[test]
fn the_header_is_compared_as_python_compares_it() {
    assert_eq!(norm("  Ref.  Range (µmol) "), "ref range umol");
    assert_eq!(bare_header("Value (numeric) [x]"), "value");
    assert_eq!(bare_header("a ( [b] c"), "a c");
    assert_eq!(bare_header(&format!("date{}", " ".repeat(197))), "");
    assert_eq!(
        field(&format!("date{}", " ".repeat(197))),
        Some(Field::Date)
    );
    assert_eq!(field("Result [mg/dL]"), Some(Field::Value));
    assert_eq!(field("lab name"), Some(Field::Test));
    assert_eq!(field("Kalium"), None);
    assert_eq!(delimiter("a;b;c,d,e"), ';');
    assert_eq!(delimiter("a\tb;c;d\te"), '\t');
    assert_eq!(delimiter("\"a;b;c\",d"), ',');
    assert_eq!(delimiter("abc"), ',');
}

#[test]
fn a_sep_line_names_the_delimiter() {
    let pattern = Regex::new(
        r#"\s*+"?sep=([;,\t|])"?[;,\t| ]*+$"#,
        Flags {
            ignore_case: true,
            ..Flags::default()
        },
    )
    .unwrap();
    proptest!(|(first in "[ \u{a0}\"]{0,2}[sSſx][eE][pP]=[;,\t|:][\";,\t| x]{0,4}")| {
        let text = format!("{first}\nDate|Test;Value\n");
        let found = head(&text).unwrap();
        match pattern.match_start(&first).unwrap() {
            Some(m) => {
                prop_assert_eq!(found.line, 1);
                let delimiter = found.delimiter.to_string();
                prop_assert_eq!(Some(delimiter.as_str()), m.group(1));
            }
            None => prop_assert_ne!(found.delimiter, '|'),
        }
    });
}

#[test]
fn titles_blank_lines_and_sep() {
    let body = "Datum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n";
    let blank = "\n".repeat(30);
    for (above, line, said) in [
        ("Lab export for Robin (fictional)\n", 1, vec![1]),
        ("Lab export for Robin (fictional);;\n\n;;\n", 3, vec![1]),
        (
            "Robin Example (fictional), 12 Main St, Springfield\n",
            1,
            vec![1],
        ),
        (
            "Patient;Robin (fictional);DOB;01.01.1990\n\nPrinted;16.03.2025\n",
            3,
            vec![1, 3],
        ),
        ("sep=;\n", 1, vec![]),
        ("\"sep=;\"\n\n", 2, vec![]),
        (blank.as_str(), 30, vec![]),
    ] {
        let row = HeaderRow {
            line,
            headers: ["Datum", "Analyse", "Ergebnis"].map(str::to_owned).into(),
        };
        let t = matched_at(&format!("{above}{body}"), Some(&row)).unwrap();
        assert_eq!(t.header.line, line, "{above:?}");
        assert_eq!(t.header.cells, ["Datum", "Analyse", "Ergebnis"]);
        assert_eq!(t.above, said, "{above:?}");
        let lines: Vec<usize> = rows(&t).iter().map(|r| r.0).collect();
        assert_eq!(lines, [line + 2, line + 3], "{above:?}");
        assert!(t.inside.is_empty());
    }
    // under names that are known, a title of one cell isn't said, and a row of three is
    let t = table_of("Lab export\na,b,c\nDate,Test,Value\n").unwrap();
    assert_eq!(t.above, [2]);
    let t =
        matched("sep=|\nDatum|Analyse, Probe|Ergebnis\n2025-03-14|Kalium, Serum|4,1\n").unwrap();
    assert_eq!(t.header.delimiter, '|');
    assert_eq!(t.header.cells, ["Datum", "Analyse, Probe", "Ergebnis"]);
    assert_eq!(rows(&t).len(), 1);
}

#[test]
fn of_rows_lacking_a_column_the_one_naming_most_is_the_header() {
    // two required columns each: then the one with more columns that are known, not more cells
    assert_eq!(
        head("Date,Value,a,b,c\nDate,Test,Unit\n").map(|h| h.line),
        Some(1)
    );
    // the first of equals
    assert_eq!(head("Date,Value,a\nDate,Test,b\n").map(|h| h.line), Some(0));
}

#[test]
fn line_breaks_in_quotes() {
    let t = matched(
        "\"Datum\nder Probe\",Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,\"nüchtern,\nmorgens\"\n\
         2025-03-15,Kalium,4.2,\n",
    ).unwrap();
    assert_eq!(
        header::lookup_headers(&t.header.cells),
        ["Datum der Probe", "Analyse", "Ergebnis", "Notiz"]
    );
    assert_eq!((t.header.line, t.header.end), (0, 2));
    let lines: Vec<usize> = rows(&t).iter().map(|r| r.0).collect();
    assert_eq!(lines, [4, 5]);
    assert!(t.inside.is_empty() && t.above.is_empty());
}

#[test]
fn a_quote_mark_left_open_is_said() {
    let open = "Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,\"offen\n2025-03-15,Kalium,4.2,\n\
                2025-03-16,Kalium,4.3,";
    let t = matched(&format!("{open}\n")).unwrap();
    assert_eq!(t.inside, [3, 4]);
    assert_eq!(rows(&t).len(), 1);
    assert_eq!(rows(&t)[0].0, 5);
    assert_eq!(
        rows(&t)[0].1[3],
        "offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,"
    );
    // closed by a later quote mark: the lines in it that are results of their own
    let t = matched(&format!(
        "{open}\n2025-03-17,Kalium,4.4,zu\"\nx,y\n2025-03-18,Kalium,4.5,"
    ))
    .unwrap();
    assert_eq!(t.inside, [3, 4, 5]);
    assert_eq!(rows(&t).len(), 3);
}

#[test]
fn an_open_quote_over_a_long_rest_is_a_broken_row() {
    let text = format!("Date,Test,Value\n2025-01-01,A,\"{}", "x".repeat(131_060));
    assert_eq!(
        table_of(&text).err(),
        Some(Stop::Refused(Refusal::BrokenRow {
            rel: "l.csv".to_owned(),
            line: 3,
            words: "field larger than field limit (131072)".to_owned(),
        }))
    );
}

#[test]
fn blank_lines_and_rows_of_empty_cells_are_no_rows() {
    let t = table_of("Date,Test,Value\n\n,,\n\n2025-01-01,A,1\n , ,\n\n").unwrap();
    assert_eq!(
        rows(&t),
        [(5, vec!["2025-01-01".into(), "A".into(), "1".into()])]
    );
}

fn columns(map: &ColumnMap, exact: bool, at: Option<&HeaderRow>) -> Result<Table, Stop> {
    let text = "When,What,How much,Date\n2025-01-01,A,1,x\n";
    header::table(
        &"l.csv".to_owned(),
        text,
        Some(map),
        exact,
        at,
        &mut budget(),
    )
}

#[test]
fn chosen_columns_are_laid_over_the_known_or_read_alone() {
    let map: ColumnMap = vec![
        (Field::Test, Column::At(1)),
        (Field::Value, Column::Named(" how MUCH ".to_owned())),
        (Field::Unit, Column::Named(String::new())),
    ];
    let t = columns(&map, false, None).unwrap();
    let fields: Vec<_> = t.columns.iter().map(|(f, k)| (*f, *k)).collect();
    assert_eq!(
        fields,
        [(Field::Date, 3), (Field::Test, 1), (Field::Value, 2)]
    );
    assert!(matches!(
        columns(&map, true, None),
        Err(Stop::Refused(Refusal::NoColumn { missing, .. })) if missing == [Field::Date]
    ));
    let gone: ColumnMap = vec![(Field::Date, Column::At(4))];
    assert_eq!(
        columns(&gone, false, None).err(),
        Some(Stop::Refused(Refusal::ColumnNotInFile {
            at: 4,
            field: Field::Date
        }))
    );
    let gone: ColumnMap = vec![(Field::Date, Column::Named("Wann".to_owned()))];
    assert_eq!(
        columns(&gone, false, None).err(),
        Some(Stop::Refused(Refusal::NoSuchColumn {
            name: "Wann".to_owned()
        }))
    );
    let row = HeaderRow {
        line: 99,
        headers: vec!["When".to_owned()].into(),
    };
    assert_eq!(
        columns(&map, true, Some(&row)).err(),
        Some(Stop::Refused(Refusal::OtherHeaderRow {
            rel: "l.csv".to_owned()
        }))
    );
    assert_eq!(
        table_of("").err(),
        Some(Stop::Refused(Refusal::Empty {
            rel: "l.csv".to_owned()
        }))
    );
}

#[test]
fn a_header_row_matched_for_another_file_isnt_read() {
    let text = "Date,Test,Value\n2025-01-01,A,1\n";
    let at = |headers| matched_at(text, Some(&HeaderRow { line: 0, headers }));
    assert!(at(["Date", "Test", "Value"].map(str::to_owned).into()).is_ok());
    let other = Some(Stop::Refused(Refusal::OtherHeaderRow {
        rel: "l.csv".to_owned(),
    }));
    // a name of another, and one fewer
    let named = ["Date", "Analyte", "Value"].map(str::to_owned);
    assert_eq!(at(named.into()).err(), other);
    assert_eq!(at(["Date", "Test"].map(str::to_owned).into()).err(), other);
}

#[test]
fn a_row_that_names_the_columns_again() {
    let t = table_of("Date,Test,Value,Note\n").unwrap();
    let again = |cells: &[&str]| names_again(cells, &t.header.cells, &t.columns);
    assert_eq!(again(&["Date", "Test", "Value"]), Again::Yes);
    assert_eq!(again(&["DATE", "test.", "value", ""]), Again::Yes);
    assert_eq!(again(&["Test", "Date", "Value"]), Again::Moved);
    assert_eq!(again(&["2025-01-01", "Test", "Value"]), Again::No);
    assert_eq!(again(&["", "Test", ""]), Again::No);
    assert_eq!(again(&[]), Again::No);
}

#[test]
fn which_files_are_looked_at() {
    let f = files(&[
        ("b.TXT", b""),
        ("a.csv", b""),
        ("c.pdf", b""),
        (".d.tsv", b""),
    ]);
    assert_eq!(candidates(&f), [".d.tsv", "a.csv", "b.TXT"]);
    assert!(!only_spreadsheets(&f));
    assert!(only_spreadsheets(&files(&[
        ("a.csv", b""),
        ("x/Thumbs.DB", b""),
        ("._a", b"")
    ])));
    assert!(!only_spreadsheets(&files(&[("x/.DS_Store", b"")])));
    assert!(kept("x/a.csv") && !kept("x/.a") && !kept("desktop.INI"));
}

#[test]
fn two_of_three_scores_a_tenth() {
    let score =
        |text: &str| detect(&files(&[("a.csv", text.as_bytes())]), &ask(), &mut budget()).unwrap();
    assert_eq!(score("When,Test,Value\n"), 0.1);
    assert_eq!(score("When,What,Value\n"), 0.0);
    assert_eq!(score("Date,Test,Value\n"), 0.5);
    assert_eq!(score("Date,Test,Value,Unit,Low,Flag\n"), 0.75);
}

#[test]
fn one_bad_utf16_file_scores_the_upload_nought() {
    let f = files(&[
        ("a.csv", b"Date,Test,Value\n"),
        ("b.csv", b"\xff\xfe\x00\xd8A\x00,\x00"),
    ]);
    // the error stops detect, so the caller has no score of the upload
    assert!(matches!(
        detect(&f, &ask(), &mut budget()),
        Err(Stop::Refused(Refusal::NotText { .. }))
    ));
    assert_eq!(reads(&f, &ask(), &mut budget()).unwrap(), ["a.csv"]);
}

#[test]
fn the_refusal_reads_three_files_of_fifty() {
    let names: Vec<String> = (0..50).map(|i| format!("s{i:02}.csv")).collect();
    let held: Vec<(&str, &[u8])> = names
        .iter()
        .map(|n| (n.as_str(), b"When,What\n1,2\n".as_slice()))
        .collect();
    let (f, opens) = counted(&held);
    let said = refusal(&f, &ask(), &mut budget()).unwrap().unwrap();
    assert_eq!(opens.load(Ordering::Relaxed), 3);
    assert!(
        said.said(Edition::Server)
            .contains("47 more spreadsheets can't be read either.")
    );
}

#[test]
fn the_phone_quotes_column_names() {
    let f = files(&[("a.csv", b"When,What\n1,2\n")]);
    let said = refusal(&f, &ask(), &mut budget()).unwrap().unwrap();
    assert!(
        said.said(Edition::Phone)
            .contains("Columns found: “When”, “What”.")
    );
}

#[test]
fn what_isnt_seen_is_left_out() {
    let f = files(&[(
        "a\u{202e}gpj.csv",
        "When,\u{202e}What\u{1b}\n1,2\n".as_bytes(),
    )]);
    let said = refusal(&f, &ask(), &mut budget())
        .unwrap()
        .unwrap()
        .said(Edition::Server);
    assert!(said.starts_with("agpj.csv has no column for"), "{said}");
    assert!(said.contains("Columns found: When, What."), "{said}");
}

#[test]
fn a_refusal_says_nothing_of_a_file_that_lacks_nothing() {
    let f = files(&[("a.csv", b"Date,Test,Value\n")]);
    assert_eq!(refusal(&f, &ask(), &mut budget()), Ok(None));
    let f = files(&[("a.csv", b"\n,,\n"), ("b.csv", b"2025-01-01,A,1\n")]);
    let Ok(Some(Refusal::NotLabSpreadsheet { files, more: 0 })) =
        refusal(&f, &ask(), &mut budget())
    else {
        panic!("no refusal")
    };
    let expected = [
        ("a.csv".to_owned(), Unfit::NoColumnNames),
        ("b.csv".to_owned(), Unfit::Unnamed),
    ];
    assert!(files == expected);
}

#[test]
fn every_loop_counts() {
    let small = Limits {
        cells: 100,
        rows: 50,
        ..Limits::default()
    };
    let over = Some(Stop::Refused(Refusal::OverLimit));
    let stops = |text: &str| {
        header::table(
            &"l.csv".to_owned(),
            text,
            None,
            false,
            None,
            &mut Budget::new(small),
        )
        .err()
    };
    let head = "Date,Test,Value\n";
    // a wide row, in the header, above it and under it
    let wide = ",".repeat(200);
    assert_eq!(stops(&format!("Date,Test,Value{wide}\n")), over);
    assert_eq!(stops(&format!("a,b,c{wide}\n{head}")), over);
    assert_eq!(stops(&format!("{head}{wide}\n")), over);
    // a long file
    assert_eq!(stops(&format!("{head}{}", "a,b,c\n".repeat(40))), over);
    // more rows than may be
    assert_eq!(stops(&format!("{head}{}", "a\n".repeat(51))), over);
    // blank lines are neither
    assert_eq!(stops(&format!("{head}{}", "\n".repeat(500))), None);
    // the same for recognising: each file has its own cells, and those of all of them add up to twenty files' worth
    let many = "a,b,c\n".repeat(5);
    let recognised = |n: usize| {
        let held: Vec<(String, &[u8])> = (0..n)
            .map(|i| (format!("{i}.csv"), many.as_bytes()))
            .collect();
        let held: Vec<(&str, &[u8])> = held.iter().map(|(n, b)| (n.as_str(), *b)).collect();
        detect(&files(&held), &ask(), &mut Budget::new(small))
    };
    assert_eq!(recognised(10).err(), None);
    assert_eq!(recognised(200).err(), over);
}

#[test]
fn the_cells_limit_takes_the_widest_file() {
    let limits = Limits::default();
    // a file of nothing but delimiters has a cell more than it has bytes
    assert!(limits.cells > limits.file_bytes);
}

#[test]
fn what_was_held_for_recognising_is_given_back() {
    let small = Limits {
        held_bytes: 200,
        ..Limits::default()
    };
    let held: Vec<(String, &[u8])> = (0..20)
        .map(|i| (format!("{i}.csv"), b"Date,Test,Value\n".as_slice()))
        .collect();
    let held: Vec<(&str, &[u8])> = held.iter().map(|(n, b)| (n.as_str(), *b)).collect();
    let mut b = Budget::new(small);
    assert_eq!(detect(&files(&held), &ask(), &mut b), Ok(0.5));
    assert_eq!(reads(&files(&held), &ask(), &mut b).unwrap().len(), 20);
}

#[test]
fn a_file_past_the_size_limit_is_not_read_as_a_shorter_one() {
    let small = Limits {
        file_bytes: 4,
        ..Limits::default()
    };
    let f = files(&[("a.csv", b"abcde")]);
    let got = read_text(f.get(&"a.csv".to_owned()).unwrap(), &mut Budget::new(small));
    assert_eq!(got, Err(Stop::Refused(Refusal::OverLimit)));
}

// The rules of the header's choice, each with an input that reads otherwise without it. The answers are 0.4.2's.

fn chosen_line(text: &str) -> Option<(usize, usize, bool)> {
    head(text).map(|h| (h.line, h.end, h.unnamed))
}

#[test]
fn a_date_or_a_number_past_80_characters_is_no_result() {
    let under = |cell: String| chosen_line(&format!("Date,Value,x\nDate,Test,Unit,{cell}\n"));
    for (n, line) in [(80, 0), (81, 1)] {
        let date = format!("{:<n$}", "2025-01-01");
        assert_eq!(under(date).map(|h| h.0), Some(line), "a date of {n}");
        assert_eq!(
            under("1".repeat(n)).map(|h| h.0),
            Some(line),
            "a number of {n}"
        );
    }
}

#[test]
fn the_results_column_is_that_of_the_last_row_with_a_date() {
    // a title with a date in another column than the results'
    let text = "Born,1990-01-01,x\nDate,Value,Note\n2025-01-01,Kalium,4\n";
    assert_eq!(chosen_line(text), Some((1, 2, false)));
}

#[test]
fn names_with_a_column_that_has_none_are_a_header() {
    let text = "a note\n,Analyse,Ergebnis\n2025-03-14,Kalium,4\n";
    assert_eq!(chosen_line(text), Some((1, 2, false)));
}

#[test]
fn a_quote_is_closed_within_ten_lines_or_is_a_stray_one() {
    let text = |breaks: usize| {
        format!(
            "\"Date{}\",Test,Value\n2025-01-01,A,1\n",
            "\n".repeat(breaks)
        )
    };
    assert_eq!(chosen_line(&text(9)), Some((0, 10, false)));
    // the first line alone, and names are looked for under it
    assert_eq!(chosen_line(&text(10)), Some((0, 1, false)));
}

#[test]
fn a_row_of_control_characters_is_none_of_the_ten() {
    let text = format!("{}Date,Test,Value\n", "\u{1},\u{2}\n".repeat(10));
    assert_eq!(chosen_line(&text), Some((10, 11, false)));
}

#[test]
fn what_a_row_needs_to_name_the_columns_again() {
    let map: ColumnMap = vec![
        (Field::Date, Column::At(0)),
        (Field::Test, Column::At(1)),
        (Field::Value, Column::At(2)),
    ];
    let again = |header_row: &str, row: &[&str]| {
        let t = header::table(
            &"l.csv".to_owned(),
            &format!("{header_row}\n"),
            Some(&map),
            true,
            None,
            &mut budget(),
        )
        .unwrap();
        names_again(row, &t.header.cells, &t.columns)
    };
    // a cell past 200 characters is no name
    for (n, is) in [(200, Again::Yes), (201, Again::No)] {
        let long = format!("{:.<n$}", "Was");
        assert_eq!(again("Wann,Was,Wieviel", &["Wann", &long, "Wieviel"]), is);
    }
    // one name alone is not enough
    assert_eq!(again("Datum,,", &["Datum", "x", "y"]), Again::No);
    // another spelling of the same field is not another column
    let t = table_of("Date,Test,Value,Unit\n").unwrap();
    let row = ["Date", "Test", "Value", "Units"];
    assert_eq!(names_again(&row, &t.header.cells, &t.columns), Again::Yes);
}

#[test]
fn a_tables_own_rows_are_asked_in_place() {
    let t =
        table_of("Date,Test,Value\n2025-01-01,A,1\nDate,Test,Value\nTest,Date,Value\n").unwrap();
    let named = Named::new(&t.header.cells, &t.columns);
    let asked: Vec<Again> = (0..t.rows.len())
        .map(|r| named.again((0..t.rows.cells(r)).filter_map(|i| t.rows.cell(r, i))))
        .collect();
    assert_eq!(asked, [Again::No, Again::Yes, Again::Moved]);
}

#[test]
fn a_line_above_is_said_where_three_cells_are_filled() {
    let above = |first: &str| table_of(&format!("{first}\nDate,Test,Value\n")).map(|t| t.above);
    assert_eq!(above("a,b,"), Ok(vec![]));
    assert_eq!(above("a,b,c"), Ok(vec![1]));
}

#[test]
fn a_line_inside_quotes_needs_a_date_a_test_and_a_value() {
    let t = table_of(
        "Date,Test,Value,Note\n2025-01-01,A,1,\"x\n2025-01-02,,5\n2025-01-02,A,\n2025-01-03,A,5\ny\"\n",
    )
    .unwrap();
    assert_eq!(t.inside, [5]);
}

#[test]
fn a_chosen_name_is_the_header_as_written_before_one_that_compares_alike() {
    let map: ColumnMap = vec![(Field::Value, Column::Named("Result %".to_owned()))];
    let t = header::table(
        &"l.csv".to_owned(),
        "Date,Test,Result #,Result %\n",
        Some(&map),
        false,
        None,
        &mut budget(),
    )
    .unwrap();
    assert_eq!(t.columns.get(&Field::Value), Some(&3));
}

#[test]
fn a_layouts_header_row_is_the_same_name_by_name() {
    let of = |names: &[&str]| names.iter().map(|n| (*n).to_owned()).collect::<Vec<_>>();
    assert!(same_headers(&of(&["a", "b"]), &of(&["a", "b"])));
    assert!(!same_headers(&of(&["a", "b"]), &of(&["a", "B"])));
    assert!(!same_headers(&of(&["a", "b"]), &of(&["a"])));
    // a name of 200 characters may be cut, and what followed isn't known
    for (n, same) in [(199, true), (200, false)] {
        let long = of(&[&"ü".repeat(n)]);
        assert_eq!(same_headers(&long, &long), same, "{n}");
    }
}

#[test]
fn a_header_shows_no_cell() {
    let found = head("Date,Test,Value,Kalium\n").unwrap();
    assert_eq!(
        format!("{found:?}"),
        "Header { line: 0, end: 1, cells: 4, .. }"
    );
}

/// What is held in `b`: what is left of the limit is found by halving
fn held_in(b: &mut Budget) -> usize {
    let limit = usize::try_from(b.limits().held_bytes).unwrap_or(usize::MAX);
    let (mut free, mut over) = (0, limit + 1);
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

fn holding(bytes: u64) -> Budget {
    Budget::new(Limits {
        held_bytes: bytes,
        ..Limits::default()
    })
}

fn table_in(text: &str, b: &mut Budget) -> Result<Table, Stop> {
    header::table(&"l.csv".to_owned(), text, None, false, None, b)
}

/// Three names of 4 and 5 bytes: a String each, and a block of 32 bytes for its text
const NAMES: usize = 3 * (size_of::<String>() + 32);

#[test]
fn a_cells_own_block_is_held_with_it() {
    let stops = |row: String| header::header(&row, &mut holding(4_000)).err();
    assert_eq!(stops(format!("x{}\n", ",".repeat(99))), None);
    assert_eq!(
        stops(format!("{}a\n", "a,".repeat(99))),
        Some(Stop::Refused(Refusal::OverLimit))
    );
    // 25 bytes and the allocator's 8 take 48
    let mut b = holding(10_000);
    assert!(header::header(&format!("{}\n", "n".repeat(25)), &mut b).is_ok());
    assert_eq!(held_in(&mut b), size_of::<String>() + 48);
}

#[test]
fn what_is_kept_is_held_and_nothing_else() {
    let mut b = holding(1 << 20);
    let f = files(&[("a.csv", b"Date,Test,Value\r\n")]);
    let file = f.get(&"a.csv".to_owned()).unwrap();
    assert!(read_text(file, &mut b).is_ok());
    assert_eq!(held_in(&mut b), 16);

    // the header's cells, a line above, a line inside quotes, and two rows of their text, 4 bytes a cell and 8
    let text = "a,b,c\nDate,Test,Value\nx,y,\"z\n2025-01-01,A,1\n\"\np,q\n";
    let mut b = holding(1 << 20);
    let t = table_in(text, &mut b).unwrap();
    assert_eq!((t.above.len(), t.inside.len(), t.rows.len()), (1, 1, 2));
    // the room of the rows' three lists as they grow: their text 38 bytes, eight cell ends and four rows
    let rows = 38 + 2 * size_of::<[u32; 4]>() + 4 * size_of::<(u32, u32)>();
    assert_eq!(held_in(&mut b), NAMES + 2 * size_of::<usize>() + rows);

    // the text under the header is held while it is read
    let text = format!("Date,Test,Value\n{}", "\n".repeat(10_000));
    assert_eq!(
        table_in(&text, &mut holding(5_000)).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
}

#[test]
fn a_refused_file_gives_back_what_it_held() {
    let mut b = holding(400_000);
    let broken = format!("Date,Test,Value\n2025-01-01,A,\"{}", "x".repeat(131_060));
    let other = HeaderRow {
        line: 0,
        headers: ["When".to_owned()].into(),
    };
    let gone: ColumnMap = vec![(Field::Date, Column::At(9))];
    for _ in 0..5 {
        assert!(matches!(
            table_in(&broken, &mut b),
            Err(Stop::Refused(Refusal::BrokenRow { .. }))
        ));
        let rel = "l.csv".to_owned();
        let got = header::table(&rel, &broken, None, false, Some(&other), &mut b);
        assert!(matches!(
            got,
            Err(Stop::Refused(Refusal::OtherHeaderRow { .. }))
        ));
        let got = header::table(&rel, &broken, Some(&gone), false, None, &mut b);
        assert!(matches!(
            got,
            Err(Stop::Refused(Refusal::ColumnNotInFile { .. }))
        ));
    }
    assert_eq!(held_in(&mut b), 0);
    let rows = format!("Date,Test,Value\n{}", "2025-01-01,A,1\n".repeat(100));
    assert_eq!(table_in(&rows, &mut b).map(|t| t.rows.len()), Ok(100));

    // the refusal of a missing column keeps the header's cells, which it names
    let mut b = holding(400_000);
    assert!(matches!(
        table_in("Date,Test,Other\n", &mut b),
        Err(Stop::Refused(Refusal::NoColumn { .. }))
    ));
    assert_eq!(held_in(&mut b), NAMES);
}

#[test]
fn a_file_that_lacks_nothing_is_given_back_by_the_refusal() {
    let mut b = holding(400_000);
    let f = files(&[
        ("a.csv", b"Date,Test,Value\n"),
        ("b.csv", b"Date,Test,Value\n"),
    ]);
    assert_eq!(refusal(&f, &ask(), &mut b), Ok(None));
    assert_eq!(held_in(&mut b), 0);
}

#[test]
fn the_lines_above_the_header_are_counted() {
    let text = format!("{}Date,Test,Value\n", "a,b,c\n".repeat(5));
    let read = |cells: u64| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        table_in(&text, &mut Budget::new(limits)).map(|t| t.above.len())
    };
    assert_eq!(read(18), Ok(5));
    assert_eq!(read(17), Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn a_line_inside_quotes_over_the_cells_limit_stops_the_file() {
    let limits = Limits {
        cells: 100,
        ..Limits::default()
    };
    let text = format!(
        "Date,Test,Value\n2025-01-01,A,\"x\n{}\n\"\n",
        ",".repeat(200)
    );
    assert_eq!(
        table_in(&text, &mut Budget::new(limits)).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
}

/// A file that is there or not, and whose size can't be told
struct NoSize(OpenError);

impl Open for NoSize {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(self.0)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(self.0)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(self.0)
    }
}

#[test]
fn a_file_that_cant_be_read_is_named_and_a_missing_one_isnt() {
    let file = |rel: &str, why: OpenError| {
        let file: Arc<dyn Open> = Arc::new(NoSize(why));
        (rel.to_owned(), file)
    };
    let f = Files::new(vec![
        file("gone.csv", OpenError::Missing),
        file("shut.csv", OpenError::Unreadable),
    ]);
    assert_eq!(candidates(&f), ["shut.csv"]);
    assert_eq!(detect(&f, &ask(), &mut budget()), Ok(0.0));
    assert_eq!(reads(&f, &ask(), &mut budget()), Ok(vec![]));
    let said = refusal(&f, &ask(), &mut budget())
        .unwrap()
        .unwrap()
        .said(Edition::Server);
    assert!(
        said.starts_with("shut.csv has nothing Sanguity could read as column names. A lab"),
        "{said}"
    );
}

/// Nine short rows of names no one knows, each of another width, then `last`: the search for the column names reads
/// the rows under each row it tries again
fn searched(last: &str) -> String {
    let mut text: String = (3..12)
        .map(|w| format!("{}\n", vec!["n"; w].join(",")))
        .collect();
    text.push_str(last);
    text
}

fn searched_within(text: &str, cells: u64) -> Option<Stop> {
    let limits = Limits {
        cells,
        ..Limits::default()
    };
    header::header(text, &mut Budget::new(limits)).err()
}

const OVER_LIMIT: Option<Stop> = Some(Stop::Refused(Refusal::OverLimit));

#[test]
fn a_rows_cells_count_each_time_the_search_reads_it_again() {
    // one reading of the last row is inside the limit, the search's nine aren't
    let text = searched(&format!("{}\n", "x,".repeat(20_000)));
    assert_eq!(searched_within(&text, 60_000), OVER_LIMIT);
    assert_eq!(searched_within(&text, 1_000_000), None);
}

#[test]
fn a_long_line_read_again_counts_by_its_length() {
    // one cell, and 100,000 bytes to look through each time
    let text = searched(&format!("\"{}\"\n", "x".repeat(100_000)));
    assert_eq!(searched_within(&text, 20_000), OVER_LIMIT);
    assert_eq!(searched_within(&text, 1_000_000), None);
}

#[test]
fn a_long_row_above_the_table_counts_where_the_rows_arent_read_again() {
    // the table's own search: its cells with something in them count before anything is made of them
    let text = format!("{}\nDate,Test,Value\n", "x,".repeat(20_000));
    let within = |cells| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        table_in(&text, &mut Budget::new(limits)).err()
    };
    assert_eq!(within(30_000), OVER_LIMIT);
    assert_eq!(within(1_000_000), None);
    // empty cells cost the search nothing to speak of, and are counted once
    let empty = format!("{}\nDate,Test,Value\n", ",".repeat(20_000));
    let limits = Limits {
        cells: 30_000,
        ..Limits::default()
    };
    assert_eq!(table_in(&empty, &mut Budget::new(limits)).err(), None);
}

#[test]
fn the_files_bytes_and_each_copy_of_its_text_are_held() {
    let read = |line_end: &str, most| {
        let text = format!("{}{line_end}", "x".repeat(99_000)).repeat(1);
        let f = files(&[("a.csv", text.as_bytes())]);
        let file = f.get(&"a.csv".to_owned()).unwrap();
        read_text(file, &mut holding(most)).err()
    };
    // the bytes and their text: two
    assert_eq!(read("\n", 150_000), OVER_LIMIT);
    assert_eq!(read("\n", 250_000), None);
    // and the text with the other line end is made while the first is there
    assert_eq!(read("\r", 150_000), OVER_LIMIT);
    assert_eq!(read("\r", 250_000), None);
    // Windows-1252's three bytes for one, so that the two texts are most of it: 33,000 bytes and two texts of 99,000
    let mut bytes = vec![0x80; 33_000];
    bytes.push(b'\r');
    let f = files(&[("a.csv", &bytes)]);
    let file = f.get(&"a.csv".to_owned()).unwrap();
    let read = |most| read_text(file, &mut holding(most)).err();
    assert_eq!(read(215_000), OVER_LIMIT);
    assert_eq!(read(250_000), None);
}

#[test]
fn a_rows_own_buffer_is_held_while_the_rows_are_read() {
    // a row of empty cells is no row, and its buffer still grew to hold them
    let text = format!("Date,Test,Value\n{}\n", ",".repeat(100_000));
    assert_eq!(table_in(&text, &mut holding(400_000)).err(), OVER_LIMIT);
    let mut b = holding(2_000_000);
    assert!(table_in(&text, &mut b).is_ok());
    assert!(held_in(&mut b) < 1_000);
}

#[test]
fn line_ends_are_one_line_feed_however_they_are_written() {
    let f = files(&[("a.csv", b"\r\na\rb\r\r\nc\n\rd\r")]);
    let file = f.get(&"a.csv".to_owned()).unwrap();
    let text = read_text(file, &mut budget()).unwrap();
    assert_eq!(text, "\na\nb\n\nc\n\nd\n");
}
