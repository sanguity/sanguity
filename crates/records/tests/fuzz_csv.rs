//! The `csv` fuzz target's function (`crates/fuzz`) over generated input and the made-up spreadsheets of the tests, on
//! the ordinary toolchain.

use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use records::Edition;
use records::import::csv::IMPORTER;
use records::import::{Ask, Budget, Files, Limits, Open};
use records::labs::number::{DecimalComma, number_text};

#[path = "../../fuzz/src/csv_import.rs"]
mod target;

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

const PIECES: [&str; 24] = [
    "Date",
    "Test",
    "Value",
    "Unit",
    "Low",
    "When",
    ",",
    ";",
    "\t",
    "\n",
    "\r",
    "\"",
    "sep=",
    " ",
    "2025-01-02",
    "03/04/2025",
    "4",
    "1,250",
    "<5",
    "mg/dL",
    "Negative",
    "H",
    "\u{fe}",
    "\0",
];

/// Whether a spreadsheet of `rows` tests is read within `limits`
fn read_within(rows: usize, limits: Limits) -> bool {
    let text: String = std::iter::once("Date,Test,Value\n".to_owned())
        .chain((0..rows).map(|i| format!("2025-01-02,t{i},4\n")))
        .collect();
    assert!(u64::try_from(text.len()).is_ok_and(|n| n <= target::limits().file_bytes));
    let file: Arc<dyn Open> = Arc::new(target::Held(text.into_bytes()));
    let files = Files::new(vec![("a.csv".to_owned(), file)]);
    let ask = Ask::new(Edition::Server, NOW);
    (IMPORTER.parse)(&files, &ask, &mut Budget::new(limits)).is_ok()
}

#[test]
fn the_targets_answer_limit_and_total_limit_are_both_reached() {
    let target = target::limits();
    let rows = 1..=usize::try_from(target.rows).unwrap();
    let answer_alone = Limits {
        total_bytes: u64::MAX,
        ..target
    };
    let total_alone = Limits {
        answer_bytes: u64::MAX,
        ..target
    };
    assert!(read_within(1, target));
    assert!(rows.clone().any(|n| !read_within(n, answer_alone)));
    assert!(rows.clone().any(|n| !read_within(n, total_alone)));
    // the total stops what each of the others lets through
    assert!(
        rows.clone()
            .any(|n| read_within(n, answer_alone) && !read_within(n, target))
    );
}

#[test]
fn the_made_up_spreadsheets_are_read() {
    let folder = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/csv");
    let mut read = 0;
    for entry in fs::read_dir(folder).unwrap() {
        let mut bytes = fs::read(entry.unwrap().path()).unwrap();
        // the choices are taken from the end
        bytes.extend([0; 8]);
        read += usize::from(target::csv(&bytes));
    }
    assert!(read > 3, "{read}");
}

/// Written numbers and what each is with the comma's use unknown, with no decimal commas and with them: by hand from the
/// rule in `number_text`'s comments. A point or a comma alone with three digits after it isn't here.
#[rustfmt::skip]
const NUMBERS: [(&str, [Option<f64>; 3]); 46] = {
    const fn all(x: f64) -> [Option<f64>; 3] { [Some(x), Some(x), Some(x)] }
    const NONE: [Option<f64>; 3] = [None, None, None];
    [
        ("4", all(4.0)), ("120", all(120.0)), ("4.5", all(4.5)), ("4,5", all(4.5)),
        ("12.50", all(12.5)), ("12,75", all(12.75)), ("0.05", all(0.05)), ("0,05", all(0.05)),
        (".5", all(0.5)), (" 7 ", all(7.0)), ("-4.5", all(-4.5)), ("+4,5", all(4.5)), ("-0", all(0.0)),
        // the last mark is the decimal one, the other stands between threes
        ("1,234.5", all(1234.5)), ("1.234,5", all(1234.5)), ("12,345.67", all(12345.67)),
        ("12.345,67", all(12345.67)), ("1,234,567.8", all(1_234_567.8)), ("1.234.567,8", all(1_234_567.8)),
        // one mark more than once: groups of three, where the file's commas say which mark that is
        ("1,250,000", [None, Some(1_250_000.0), None]), ("1.250.000", [None, None, Some(1_250_000.0)]),
        // other group marks
        ("1'234", all(1234.0)), ("1'234'567.5", all(1_234_567.5)), ("1\u{a0}234,5", all(1234.5)),
        ("1\u{202f}000", all(1000.0)),
        ("1.2E-3", all(0.0012)), ("1.2e3", all(1200.0)), ("2E+2", all(200.0)),
        // not one number
        ("1.2.3", NONE), ("1,2,3", NONE), ("1,23,456.7", NONE), ("0,234.5", NONE), ("1234,567.8", NONE),
        ("1 234", NONE), ("4.", NONE), ("<5", NONE), ("5 mg", NONE), ("4-5", NONE), ("12:30", NONE), ("1e", NONE),
        ("--4", NONE), ("", NONE), ("abc", NONE), ("Infinity", NONE), ("nan", NONE), ("1e999", NONE),
    ]
};

#[test]
fn written_numbers_have_the_value_they_say() {
    let modes = [DecimalComma::Unknown, DecimalComma::No, DecimalComma::Yes];
    for (written, expected) in NUMBERS {
        let read = modes.map(|c| number_text(written, c).map(|n| n.value));
        assert_eq!(read, expected, "{written:?}");
    }
}

/// The choices, from the end: the server's words, and nothing else asked
const PLAIN: [u8; 7] = [0; 7];

/// A spreadsheet past what is read to recognise a file, its two-byte characters on either side of the cut
#[test]
fn a_file_longer_than_what_recognises_it_is_read() {
    for shift in 0..4 {
        let mut text = format!("Date,Test,Value,Note\n2025-01-02,a,4,{}", "x".repeat(shift));
        text.push_str(&"\u{e9}".repeat(8_300));
        text.push_str("\n2025-01-03,b,5,y\n");
        let utf16: Vec<u8> = std::iter::once(0xfeff_u16)
            .chain(text.encode_utf16())
            .flat_map(u16::to_le_bytes)
            .collect();
        for mut bytes in [text.into_bytes(), utf16] {
            assert!(bytes.len() > 16_384 && bytes.len() < 40_000);
            bytes.extend(PLAIN);
            assert!(target::csv(&bytes), "{shift}");
        }
    }
}

/// Pieces that make a long file of few cells and rows
fn long_piece() -> impl Strategy<Value = String> {
    let long = prop::sample::select(vec!["x", "\u{e9}", "\u{20ac}", "9", " ", "\u{1f600}"]);
    prop_oneof![
        prop::sample::select(PIECES.to_vec()).prop_map(str::to_owned),
        (long, 1..6000_usize).prop_map(|(c, n)| c.repeat(n)),
    ]
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(24))]

    #[test]
    fn any_long_spreadsheet_and_any_request(
        pieces in prop::collection::vec(long_piece(), 0..40),
        choices in prop::collection::vec(any::<u8>(), 64),
    ) {
        let mut data = pieces.concat().into_bytes();
        data.truncate(40_000);
        data.extend(choices);
        target::csv(&data);
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(400))]

    #[test]
    fn any_bytes_and_any_request(data in prop::collection::vec(any::<u8>(), 0..600)) {
        target::csv(&data);
    }

    #[test]
    fn any_spreadsheet_and_any_request(
        pieces in prop::collection::vec(prop::sample::select(PIECES.to_vec()), 0..300),
        choices in prop::collection::vec(any::<u8>(), 8),
    ) {
        let mut data = pieces.concat().into_bytes();
        data.extend(choices);
        target::csv(&data);
    }

    /// Names, rows of column names, columns by name, files that don't open and tables of lab names
    #[test]
    fn any_upload_and_all_that_can_be_asked(
        pieces in prop::collection::vec(prop::sample::select(PIECES.to_vec()), 0..200),
        choices in prop::collection::vec(any::<u8>(), 64),
    ) {
        let mut data = b"Date,Test,Value,Unit\n".to_vec();
        data.extend(pieces.concat().into_bytes());
        data.extend(choices);
        target::csv(&data);
    }
}
