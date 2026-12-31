#![no_main]
//! Any bytes as a spreadsheet upload and what is asked of it

#[path = "../src/csv_import.rs"]
mod csv_import;

libfuzzer_sys::fuzz_target!(|data: &[u8]| {
    csv_import::csv(data);
});
