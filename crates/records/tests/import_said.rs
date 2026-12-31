//! The refusals' sentences, which are 0.4.2's, and that `Debug` never shows a file's text.

use records::Edition;
use records::import::said::{describe, named, part, shown};
use records::import::{Field, Refusal, Stop, Unfit, Warning};

fn strings(of: &[&str]) -> Vec<String> {
    of.iter().map(|s| (*s).to_owned()).collect()
}

/// Each variant, with "Kalium" wherever a file's text can go
fn each() -> Vec<Refusal> {
    let k = || "Kalium".to_owned();
    vec![
        Refusal::TooLarge {
            rel: k(),
            most: 50 * 1024 * 1024,
        },
        Refusal::NotText { words: k() },
        Refusal::Empty { rel: k() },
        Refusal::NoColumn {
            rel: k(),
            missing: vec![Field::Date],
            cells: vec![k()],
            unnamed: false,
        },
        Refusal::NoSuchColumn { name: k() },
        Refusal::ColumnNotInFile {
            at: 2,
            field: Field::Unit,
        },
        Refusal::OtherHeaderRow { rel: k() },
        Refusal::BrokenRow {
            rel: k(),
            line: 4,
            words: k(),
        },
        Refusal::NoSpreadsheet,
        Refusal::NoResults { said: vec![k()] },
        Refusal::TooManyLayouts { n: 11 },
        Refusal::NotLabSpreadsheet {
            files: vec![(
                k(),
                Unfit::Lacks {
                    lacks: vec![Field::Date],
                    cells: vec![k()],
                },
            )],
            more: 0,
        },
        Refusal::EveryFile(vec![Refusal::Empty { rel: k() }]),
        Refusal::OverLimit,
    ]
}

#[test]
fn every_refusal_has_a_name_and_words() {
    let all = each();
    let names: std::collections::BTreeSet<&str> = all.iter().map(Refusal::name).collect();
    assert_eq!(names.len(), all.len());
    for r in &all {
        assert!(!r.name().is_empty());
        assert!(!r.said(Edition::Server).is_empty(), "{}", r.name());
        assert!(!r.said(Edition::Phone).is_empty(), "{}", r.name());
    }
}

#[test]
fn debug_never_shows_the_file() {
    for r in each() {
        assert_eq!(format!("{r:?}"), r.name());
        let stop = format!("{:?}", Stop::from(r));
        assert!(!stop.contains("Kalium"), "{stop}");
    }
}

#[test]
fn the_sentences_about_one_file() {
    let said = |r: Refusal| r.said(Edition::Server);
    assert_eq!(
        said(Refusal::TooLarge {
            rel: "in/a.csv".to_owned(),
            most: 50 * 1024 * 1024
        }),
        "a.csv is larger than 50 MB."
    );
    assert_eq!(
        said(Refusal::NotText {
            words: "codec words".to_owned()
        }),
        "codec words"
    );
    assert_eq!(
        said(Refusal::Empty {
            rel: "a.csv".to_owned()
        }),
        "a.csv is empty."
    );
    assert_eq!(
        said(Refusal::ColumnNotInFile {
            at: 2,
            field: Field::Value
        }),
        "Column 3 for the result value isn't in the file."
    );
    assert_eq!(
        said(Refusal::ColumnNotInFile {
            at: 0,
            field: Field::Unit
        }),
        "Column 1 for unit isn't in the file."
    );
    assert_eq!(
        said(Refusal::OtherHeaderRow {
            rel: "a.csv".to_owned()
        }),
        "a.csv's column names aren't the ones its columns were matched to."
    );
    assert_eq!(
        said(Refusal::BrokenRow {
            rel: "a.csv".to_owned(),
            line: 7,
            words: "field larger than field limit (131072)".to_owned()
        }),
        "a.csv couldn't be read as a spreadsheet near line 7: field larger than field limit (131072)."
    );
    // the name as Python's repr writes it
    for (name, quoted) in [
        ("x", "'x'"),
        ("Bob's", "\"Bob's\""),
        ("a\tb\u{200b}", "'a\\tb\\u200b'"),
    ] {
        assert_eq!(
            said(Refusal::NoSuchColumn {
                name: name.to_owned()
            }),
            format!("There's no column called {quoted} in the file.")
        );
    }
}

#[test]
fn the_sentences_about_the_upload() {
    let said = |r: Refusal| r.said(Edition::Server);
    assert_eq!(
        said(Refusal::NoSpreadsheet),
        "The upload has no spreadsheet (.csv, .tsv or .txt file) to read lab results from."
    );
    assert_eq!(
        said(Refusal::NoResults { said: Vec::new() }),
        "No lab results could be read from the spreadsheet."
    );
    assert_eq!(
        said(Refusal::NoResults {
            said: strings(&["One.", "Two."])
        }),
        "No lab results could be read from the spreadsheet. One. Two."
    );
    assert_eq!(
        said(Refusal::TooManyLayouts { n: 11 }),
        "These spreadsheets have 11 different rows of column names, and at most 10 can be matched at a time. \
         Upload fewer of them together: spreadsheets with the same column names are matched once."
    );
    let one = |rel: &str| Refusal::Empty {
        rel: rel.to_owned(),
    };
    assert_eq!(
        said(Refusal::EveryFile(vec![one("a.csv"), one("b.csv")])),
        "a.csv is empty. b.csv is empty."
    );
}

#[test]
fn a_missing_column_names_what_was_found() {
    let long = "A".repeat(90);
    let cells = strings(&["When", "  ", "What \u{201c}x\u{201d}", &long]);
    let all = Refusal::NoColumn {
        rel: "a.csv".to_owned(),
        missing: vec![Field::Date, Field::Test, Field::Value],
        cells,
        unnamed: false,
    };
    let start = "a.csv has no column for the date and the test name and the result value. Name the columns with a \
         header such as the date: 'Date', 'Collected', 'Collection Date'; the test name: 'Test', 'Test Name', 'Tests'; \
         the result value: 'Value', 'Result', 'Result Value', or upload it on its own to choose its columns by hand. \
         Columns found: ";
    assert_eq!(
        all.said(Edition::Server),
        format!("{start}When, What \u{201c}x\u{201d}, {long}.")
    );
    assert_eq!(
        all.said(Edition::Phone),
        format!(
            "{start}\u{201c}When\u{201d}, \u{201c}What x\u{201d}, \u{201c}{}\u{2026}\u{201d}.",
            "A".repeat(79)
        )
    );
    let unnamed = Refusal::NoColumn {
        rel: "a.csv".to_owned(),
        missing: vec![Field::Test, Field::Value],
        cells: strings(&["1", "", "2"]),
        unnamed: true,
    };
    assert_eq!(
        unnamed.said(Edition::Server),
        "a.csv has no column for the test name and the result value. Name the columns with a header such as the test \
         name: 'Test', 'Test Name', 'Tests'; the result value: 'Value', 'Result', 'Result Value'. Columns found: 1, 2."
    );
    let nothing = Refusal::NoColumn {
        rel: "a.csv".to_owned(),
        missing: vec![Field::Value],
        cells: strings(&[" "]),
        unnamed: false,
    };
    assert_eq!(
        nothing.said(Edition::Server),
        "a.csv has no column for the result value. Name the column with a header such as the result value: 'Value', \
         'Result', 'Result Value'. Columns found: nothing."
    );
}

#[test]
fn an_upload_no_importer_recognises() {
    let required = vec![Field::Date, Field::Test, Field::Value];
    let refusal = Refusal::NotLabSpreadsheet {
        files: vec![
            ("a.csv".to_owned(), Unfit::NoColumnNames),
            (
                "b.csv".to_owned(),
                Unfit::Lacks {
                    lacks: required,
                    cells: strings(&["When", "What"]),
                },
            ),
            ("c.csv".to_owned(), Unfit::Unnamed),
        ],
        more: 2,
    };
    let expected = |when: &str, what: &str| {
        format!(
            "a.csv has nothing Sanguity could read as column names. b.csv has no column for the date, the test name or \
             the result value, so it can't be read as a lab spreadsheet. Columns found: {when}, {what}. c.csv has no \
             row of column names above its results, so it can't be read as a lab spreadsheet. 2 more spreadsheets \
             can't be read either. A lab spreadsheet needs a column for the date, the test name and the result value \
             (headers such as \u{201c}Date\u{201d}, \u{201c}Test\u{201d} and \u{201c}Value\u{201d}), and can have the \
             unit and the reference range too."
        )
    };
    assert_eq!(refusal.said(Edition::Server), expected("When", "What"));
    assert_eq!(
        refusal.said(Edition::Phone),
        expected("\u{201c}When\u{201d}", "\u{201c}What\u{201d}")
    );
    let one = Refusal::NotLabSpreadsheet {
        files: vec![(
            format!("d/{}.csv", "\u{e9}".repeat(100)),
            Unfit::NoColumnNames,
        )],
        more: 1,
    };
    let said = one.said(Edition::Server);
    assert!(
        said.starts_with(&format!("\u{2026}{}.csv has nothing", "\u{e9}".repeat(76))),
        "{said}"
    );
    assert!(
        said.contains(" 1 more spreadsheet can't be read either. "),
        "{said}"
    );
}

#[test]
fn names_are_said_on_one_line_and_cut() {
    assert_eq!(shown("a\u{202e}gpj.csv"), "agpj.csv");
    assert_eq!(
        shown(" two\nlines\tand\u{2028}\u{7} more "),
        "two lines and more"
    );
    assert_eq!(shown("a\u{200d}b"), "a\u{200d}b");
    let mut cells = strings(&["When", "What\u{202e}", "", &"x".repeat(50)]);
    cells.extend((0..12).map(|i| format!("c{i}")));
    assert_eq!(
        named(&cells, Edition::Server),
        format!(
            "When, What, {}\u{2026}, c0, c1, c2, c3, c4, c5, c6, c7, c8, and 3 more",
            "x".repeat(39)
        )
    );
}

#[test]
fn a_field_is_described_as_sentences_name_it() {
    assert_eq!(describe(Field::Date), "the date");
    assert_eq!(describe(Field::Unit), "unit");
    assert_eq!(part(Field::Test), "the test name");
    let parts: Vec<&str> = Field::ALL.into_iter().map(part).collect();
    assert_eq!(
        parts,
        [
            "the date",
            "the time",
            "the test name",
            "the result value",
            "the unit",
            "the reference range",
            "the low limit",
            "the high limit",
            "the flag",
            "the panel",
            "the lab",
            "the LOINC code"
        ]
    );
}

#[test]
fn a_warning_shows_its_kind_alone() {
    let k = || "Kalium".to_owned();
    for (warning, kind) in [
        (Warning::Plain(k()), "Plain"),
        (Warning::Check(k()), "Check"),
        (
            Warning::NotRead {
                text: k(),
                file: k(),
                why: true,
            },
            "NotRead",
        ),
    ] {
        assert_eq!(format!("{warning:?}"), kind);
    }
}
