//! Matching a lab spreadsheet's columns by hand, and saved layouts. Made-up files.

use std::sync::Arc;

use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::csv::mapper::{
    Guess, Sniffed, check_columns, header_rows, match_saved, sniff, too_many,
};
use records::import::{
    Budget, Column, ColumnMap, Field, Files, Limits, Open, OpenError, Refusal, Rel, SavedLayout,
    Stop,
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

fn files(of: &[(&str, &[u8])]) -> Files {
    let held = of.iter().map(|(rel, bytes)| {
        let file: Arc<dyn Open> = Arc::new(Held(bytes.to_vec()));
        ((*rel).to_owned(), file)
    });
    Files::new(held.collect())
}

fn read(of: &[(&str, &[u8])]) -> Result<Option<Vec<(Rel, Sniffed)>>, Stop> {
    sniff(
        &files(of),
        Edition::Server,
        &mut Budget::new(Limits::default()),
    )
}

// macros, so that each unwrap is a test's own

/// The entries of an upload, or `None` where it isn't offered
macro_rules! sniffed_of {
    ($of:expr $(,)?) => {
        read($of).unwrap()
    };
}

/// The one entry of a file alone
macro_rules! one {
    ($text:expr $(,)?) => {
        sniffed_of!(&[("l.csv", $text.as_bytes())]).map(|s| {
            assert_eq!(s.len(), 1);
            s.into_iter().next().unwrap().1
        })
    };
}

fn guess(column: usize, field: Field, guessed: bool) -> Guess {
    Guess {
        column,
        field,
        guessed,
    }
}

fn texts(of: &[&str]) -> Vec<String> {
    of.iter().map(|&s| s.to_owned()).collect()
}

fn wide(columns: usize) -> String {
    let names: Vec<String> = (0..columns).map(|i| format!("c{i}")).collect();
    format!("{}\n2025-03-14,A,1\n", names.join(","))
}

#[test]
fn sniff_bounds() {
    assert!(one!(&wide(2)).is_none());
    assert_eq!(one!(&wide(3)).unwrap().headers.len(), 3);
    let most = one!(&wide(500)).unwrap();
    assert_eq!(most.headers.len(), 500);
    // a row shorter than the names is filled out
    assert_eq!(most.samples[0].len(), 500);
    assert!(one!(&wide(501)).is_none());

    let long = "n".repeat(201);
    let cell = "c".repeat(61);
    let row = format!("{cell},A,1,past the names\n");
    let s = one!(&format!("{long},What,How much\n{}", row.repeat(7))).unwrap();
    assert_eq!(s.headers[0].len(), 80);
    assert_eq!(s.lookup_headers[0].len(), 200);
    assert_eq!(s.samples.len(), 5);
    assert_eq!(s.samples[0], texts(&[&"c".repeat(60), "A", "1"]));
}

#[test]
fn a_file_that_cant_be_matched() {
    let good: &[u8] = b"When,What,How much\n2025-03-14,A,1\n";
    // no data row, and a row of nothing that can be seen
    assert!(one!("When,What,How much\n").is_none());
    assert!(one!("When,What,How much\n\n,,\n\x07, ,\t\n").is_none());
    assert!(one!("").is_none());
    // no row of names above the results
    assert!(one!("2025-03-14,Kalium,4.1\n2025-03-15,Kalium,low\n").is_none());
    // one file that can't be, or isn't a spreadsheet, and none is matched
    for other in [
        ("b.csv", b"Notes\nHello\n".as_slice()),
        ("b.csv", b"\xff\xfe\x00\xd8A\x00,\x00".as_slice()),
        ("b.pdf", b"%PDF-1.4".as_slice()),
    ] {
        assert!(sniffed_of!(&[("a.csv", good), other]).is_none());
    }
    assert!(sniffed_of!(&[]).is_none());
    // what a computer leaves beside files is passed over
    let s = sniffed_of!(&[
        ("a.csv", good),
        ("._a.csv", b"\x00\x05"),
        ("x/Thumbs.db", b"x"),
    ]);
    assert_eq!(s.unwrap().len(), 1);
    // a cell too long for the reader, in a sample row
    let broken = format!("When,What,How much\n2025-03-14,A,{}\n", "9".repeat(131_073));
    // the first 16 KB alone are read, and the line they cut is dropped whole, so there is no data row
    assert!(one!(&broken).is_none());
}

#[test]
fn guesses_come_known_names_first_then_close_ones() {
    let s = one!(
        "Colection date,Test namee,Resullt,Unit,Unit,Referance range,Ref. Lo [x],Value (numeric),Flag\n\
         2025-03-14,A,1,a,b,c,d,e,f\n",
    )
    .unwrap();
    assert_eq!(
        s.guesses,
        [
            guess(3, Field::Unit, false),
            guess(7, Field::Value, false),
            guess(8, Field::Flag, false),
            guess(0, Field::Date, true),
            guess(1, Field::Test, true),
            guess(5, Field::Range, true),
            guess(6, Field::Low, true),
        ]
    );
    // a close spelling of the name without its notes
    let s = one!("When,What,Resullt (as printed by the machine)\n2025-03-14,A,1\n").unwrap();
    assert_eq!(s.guesses, [guess(2, Field::Value, true)]);
}

#[test]
fn files_with_the_same_row_are_one_entry() {
    let s = sniffed_of!(&[
        ("c.csv", b"Other,names,here\n1,2,3\n"),
        (
            "b.csv",
            b"a title\nWhen,What,How much\nd,B,2\ne,C,3\nf,D,4\ng,E,5\n",
        ),
        ("a.csv", b"When,What,How much\na,A,1\nb,A,2\n"),
    ])
    .unwrap();
    let rels: Vec<&str> = s.iter().map(|(rel, _)| rel.as_str()).collect();
    assert_eq!(rels, ["a.csv", "c.csv"]);
    let first = &s[0].1;
    assert_eq!(
        first.files,
        [("a.csv".to_owned(), 0), ("b.csv".to_owned(), 1)]
    );
    let dates: Vec<&str> = first.samples.iter().map(|r| r[0].as_str()).collect();
    assert_eq!(dates, ["a", "b", "d", "e", "f"]);

    let rows = header_rows(&s);
    assert_eq!(rows.len(), 3);
    assert_eq!(rows["b.csv"].line, 1);
    assert_eq!(
        rows["b.csv"].headers[..],
        texts(&["When", "What", "How much"])
    );
    // one copy of the names for all the files of an entry
    assert!(Arc::ptr_eq(&rows["a.csv"].headers, &rows["b.csv"].headers));

    // rows that agree in what is shown of a name, and differ past it, are two
    let long = "N".repeat(80);
    let row = |unit: &str| format!("When,What,{long} (100) {unit}\nx,A,1\n");
    let (mg, percent) = (row("mg"), row("%"));
    let s = sniffed_of!(&[("a.csv", mg.as_bytes()), ("b.csv", percent.as_bytes())]).unwrap();
    assert_eq!(s.len(), 2);
    assert_eq!(s[0].1.headers, s[1].1.headers);
    let names = |at: usize| SavedLayout {
        id: 7,
        headers: s[at].1.lookup_headers.clone(),
        columns: ColumnMap::new(),
    };
    let found: Vec<_> = match_saved(&s, &[names(0)]).into_iter().collect();
    assert_eq!(found, [("a.csv".to_owned(), 7)]);
}

/// Each expected value is what 0.4.2 gives
#[test]
fn a_close_spelling_is_looked_for_as_today() {
    let guessed = |head: &str| {
        let s = one!(format!("{head}\n2025-03-14,A,1\n")).unwrap();
        s.guesses
    };
    // a name of more than 200 characters is close to none, and its length is in characters, not bytes
    assert_eq!(
        guessed(&format!("When,What,Resullt{}", ".".repeat(200))),
        []
    );
    assert_eq!(
        guessed(&format!("When,What,Resullt{}", "é".repeat(150))),
        [guess(2, Field::Value, true)]
    );
    // 0.84 alike, under the 0.85 asked
    assert_eq!(guessed("When,What,Reportedxyz"), []);
    // the three closest are all of fields taken: a fourth isn't tried
    assert_eq!(
        guessed("High,Range,reference rangeh"),
        [guess(0, Field::High, false), guess(1, Field::Range, false)]
    );
    // the name without its notes is looked up only where the whole name is close to nothing
    assert_eq!(
        guessed("Test,Low,refehrence range low (mg)"),
        [guess(0, Field::Test, false), guess(1, Field::Low, false)]
    );
}

#[test]
fn an_entry_shows_counts_alone() {
    let s = one!("Test,Geheim,Dritte\nKalium,4.1,x\n").unwrap();
    assert_eq!(
        format!("{s:?}"),
        "Sniffed { files: 1, headers: 3, samples: 1, guesses: 1 }"
    );
}

#[test]
fn a_file_not_offered_holds_nothing() {
    for text in [
        "When,What\n1,2\n",
        "When,What,How much\n",
        "2025-03-14,Kalium,4.1\n",
    ] {
        let limits = Limits {
            held_bytes: 1_000,
            ..Limits::default()
        };
        let mut b = Budget::new(limits);
        let found = sniff(
            &files(&[("l.csv", text.as_bytes())]),
            Edition::Server,
            &mut b,
        );
        assert!(found.unwrap().is_none(), "{text}");
        assert!(b.hold(1_000).is_ok(), "{text}");
    }
}

#[test]
fn more_than_ten_layouts_are_too_many() {
    let layouts = |n: usize| {
        let each: Vec<(String, String)> = (0..n)
            .map(|i| {
                (
                    format!("{i:02}.csv"),
                    format!("When,What,Note {i}\n1,2,3\n"),
                )
            })
            .collect();
        let of: Vec<(&str, &[u8])> = each
            .iter()
            .map(|(rel, text)| (rel.as_str(), text.as_bytes()))
            .collect();
        sniffed_of!(&of).unwrap()
    };
    assert!(!too_many(&layouts(10)));
    assert!(too_many(&layouts(11)));
}

fn layout(id: i64, headers: &[&str]) -> SavedLayout {
    SavedLayout {
        id,
        headers: texts(headers),
        columns: vec![(Field::Date, Column::At(0))],
    }
}

#[test]
fn a_saved_layout_needs_the_same_row() {
    let was = ["Datum", "Analyse", "Ergebnis #", "Ergebnis %"];
    let file = format!("{}\n2025-03-14,Kalium,4.1,x\n", was.join(","));
    let s = sniffed_of!(&[("l.csv", file.as_bytes())]).unwrap();
    let found = |saved: &[SavedLayout]| match_saved(&s, saved).get("l.csv").copied();
    assert_eq!(found(&[layout(7, &was)]), Some(7));
    assert_eq!(found(&[layout(1, &was), layout(2, &was)]), Some(2));
    assert_eq!(found(&[layout(7, &[was[0], was[1], was[3], was[2]])]), None);
    assert_eq!(found(&[layout(7, &was[..3])]), None);
    assert_eq!(found(&[]), None);
    // a name cut at 200 characters says nothing of what followed
    for (length, id) in [(199, Some(7)), (200, None)] {
        let long = "E".repeat(length);
        let names = ["Datum", "Analyse", long.as_str()];
        let file = format!("{}\n2025-03-14,Kalium,4.1\n", names.join(","));
        let s = sniffed_of!(&[("l.csv", file.as_bytes())]).unwrap();
        assert_eq!(
            match_saved(&s, &[layout(7, &names)]).get("l.csv").copied(),
            id
        );
    }
}

fn value(text: &str) -> Result<Value, json::JsonError> {
    let options = Options {
        max_depth: 4,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

/// Each field and its column's place
fn places(map: ColumnMap) -> Vec<(Field, usize)> {
    map.into_iter()
        .map(|(field, column)| match column {
            Column::At(at) => (field, at),
            Column::Named(_) => (field, usize::MAX),
        })
        .collect()
}

macro_rules! checked {
    ($headers:expr, $columns:expr $(,)?) => {
        check_columns(&value($headers).unwrap(), &value($columns).unwrap())
            .map(places)
            .map_err(|e| e.said().to_owned())
    };
}

#[test]
fn check_columns_says_todays_words() {
    let three = r#"["a","b","c"]"#;
    let good = r#"{"2":"value","00":"date","1":"test"}"#;
    assert_eq!(
        checked!(three, good),
        Ok(vec![(Field::Date, 0), (Field::Test, 1), (Field::Value, 2)])
    );
    // the later of two keys for one column wins
    assert!(checked!(three, r#"{"0":"unit","00":"date","1":"test","2":"value"}"#).is_ok());
    let said = |headers: &str, columns: &str| checked!(headers, columns).unwrap_err();
    for headers in ["[]", "null", r#"{"a":1}"#, r#""abc""#] {
        assert_eq!(said(headers, good), "it has no columns");
    }
    let many = format!("[{}]", vec![r#""a""#; 501].join(","));
    assert_eq!(said(&many, good), "it has more than 500 columns");
    let long = format!(r#"["a","b","{}"]"#, "é".repeat(201));
    for headers in [long.as_str(), r#"["a","b",3]"#] {
        assert_eq!(
            said(headers, good),
            "a column's name isn't text of at most 200 characters"
        );
    }
    assert!(checked!(&format!(r#"["a","b","{}"]"#, "é".repeat(200)), good).is_ok());
    for key in [
        "3",
        "-1",
        "+1",
        "1.0",
        " 1",
        "",
        "a",
        "²",
        "99999999999999999999999",
    ] {
        assert_eq!(
            said(three, &format!(r#"{{"{key}":"date"}}"#)),
            "it matches a column the file doesn't have",
            "{key}"
        );
    }
    for field in [r#""other""#, r#""Date""#, "1", "null", "[]"] {
        assert_eq!(
            said(three, &format!(r#"{{"0":{field}}}"#)),
            "it matches a column to something Sanguity doesn't read"
        );
    }
    assert_eq!(
        said(three, r#"{"0":"date","1":"date"}"#),
        "it matches two columns to one field"
    );
    for columns in ["{}", "null", "[1]"] {
        assert_eq!(
            said(three, columns),
            "it doesn't match a column to the date, the test name and the result value"
        );
    }
    assert_eq!(
        said(three, r#"{"0":"date"}"#),
        "it doesn't match a column to the test name and the result value"
    );
    assert_eq!(
        said(three, r#"{"0":"date","1":"test"}"#),
        "it doesn't match a column to the result value"
    );
    // the place is looked at before the field
    assert_eq!(
        said(three, r#"{"9":"other"}"#),
        "it matches a column the file doesn't have"
    );
    // Python's own words, for a number too long to read
    let key = "0".repeat(4301);
    assert_eq!(
        said(three, &format!(r#"{{"{key}":"date"}}"#)),
        "Exceeds the limit (4300 digits) for integer string conversion: value has 4301 digits; use \
         sys.set_int_max_str_digits() to increase the limit"
    );
}

#[test]
fn a_result_is_never_the_header_row() {
    let cases: [(&str, &[&str]); 6] = [
        (
            "Datum;Analyse;Ergebnis;Bewertung",
            &[
                "14.03.2025;Kalium;4,1;",
                "14.03.2025;Ferritin;12;low",
                "15.03.2025;Kalium;5,9;high",
            ],
        ),
        (
            "Datum,Analyse,Ergebnis,Urteil",
            &["2025-03-14,Kalium,4.1,ok", "2025-03-15,Kalium,4.4,Normal"],
        ),
        (
            "Drawn on,Investigation,Outcome,Unit,Notes",
            &[
                "2025-03-14,Kalium,4.1,mmol/L,",
                "2025-03-15,Kalium,5.9,High,Abnormal",
            ],
        ),
        (
            "Datum,Analyse,Ergebnis,Low,Hinweis",
            &[
                "2025-03-14,Kalium,negativ,,low",
                "2025-03-15,Kalium,4.4,3.5,normal",
            ],
        ),
        (
            "Datum;Analyse;Ergebnis;Urteil",
            &[
                "2025-03-14;Kalium;4,1;",
                ";Ferritin;negativ;low",
                "2025-03-15;Kalium;4,2;",
            ],
        ),
        (
            ";Analyse;Ergebnis;",
            &["2025-03-14;Kalium;4,1;", ";Ferritin;negativ;low"],
        ),
    ];
    for (head, rows) in cases {
        let s = one!(&format!("{head}\n{}\n", rows.join("\n"))).unwrap();
        let by = if head.contains(';') { ';' } else { ',' };
        assert_eq!(s.headers, head.split(by).collect::<Vec<_>>());
        assert_eq!(s.files, [("l.csv".to_owned(), 0)]);
        assert_eq!(s.samples.len(), rows.len());
    }
}

fn within(cells: u64, text: &str) -> Result<Option<Vec<(Rel, Sniffed)>>, Stop> {
    let limits = Limits {
        cells,
        ..Limits::default()
    };
    sniff(
        &files(&[("l.csv", text.as_bytes())]),
        Edition::Server,
        &mut Budget::new(limits),
    )
}

#[test]
fn the_limits_hold_in_the_samples_and_in_the_close_matches() {
    let over = Err(Stop::Refused(Refusal::OverLimit));
    // the header is the first row, so only it is counted before the samples
    let known = format!("Date,Test,Value\n{}", "a,b,c\n".repeat(4));
    assert!(within(15, &known).unwrap().is_some());
    assert_eq!(within(14, &known).map(|s| s.is_some()), over.clone());
    // one row with more cells than may be read
    let wide = format!("Date,Test,Value\n{}\n", ",".repeat(40));
    assert_eq!(within(30, &wide).map(|s| s.is_some()), over.clone());
    // three names no spelling is close to, each looked up against every spelling
    let unknown = "qqq,www,eee\n1,2,3\n";
    assert_eq!(within(400, unknown).map(|s| s.is_some()), over);
    assert!(within(2_000, unknown).unwrap().is_some());
}

#[test]
fn rows_and_memory_have_their_limits() {
    let over = Some(Stop::Refused(Refusal::OverLimit));
    let read = |limits: Limits, text: &str| {
        let found = sniff(
            &files(&[("l.csv", text.as_bytes())]),
            Edition::Server,
            &mut Budget::new(limits),
        );
        found.map(|s| s.is_some()).err()
    };
    let rows = |rows| Limits {
        rows,
        ..Limits::default()
    };
    let held = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let three = format!("Date,Test,Value\n{}", "a,b,c\n".repeat(3));
    assert_eq!(read(rows(2), &three), over);
    assert_eq!(read(rows(3), &three), None);
    // the sample rows are held
    let cell = "c".repeat(60);
    let cells = format!(
        "Date,Test,Value\n{}",
        format!("{cell},{cell},{cell}\n").repeat(5)
    );
    assert_eq!(read(held(600), &cells), over);
    assert_eq!(read(held(2_000), &cells), None);
    // and so are an entry's names
    let names = ["a", "b", "c"].map(|c| c.repeat(200)).join(",");
    let long = format!("{names}\n1,2,3\n");
    assert_eq!(read(held(1_500), &long), over);
    assert_eq!(read(held(4_000), &long), None);
}
