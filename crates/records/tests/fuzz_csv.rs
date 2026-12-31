//! The `csv` fuzz target's function (`crates/fuzz`) over generated input and the made-up spreadsheets of the tests, on
//! the ordinary toolchain.

use std::fs;
use std::path::PathBuf;

use proptest::prelude::*;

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
