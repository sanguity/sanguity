//! The `csv` fuzz target's function (`crates/fuzz`) over generated input and the made-up spreadsheets of the tests, on
//! the ordinary toolchain.

use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

use proptest::prelude::*;
use records::Edition;
use records::import::csv::IMPORTER;
use records::import::{Ask, Budget, Files, Limits, Open};

#[path = "../../fuzz/src/csv_import.rs"]
mod target;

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
    assert!(u64::try_from(text.len()).is_ok_and(|n| n <= target::LIMITS.file_bytes));
    let file: Arc<dyn Open> = Arc::new(target::Held(text.into_bytes()));
    let files = Files::new(vec![("a.csv".to_owned(), file)]);
    let ask = Ask::new(Edition::Server);
    (IMPORTER.parse)(&files, &ask, &mut Budget::new(limits)).is_ok()
}

#[test]
fn the_targets_answer_limit_and_total_limit_are_both_reached() {
    let target = target::LIMITS;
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
}
