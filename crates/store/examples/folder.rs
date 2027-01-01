//! The store over a data folder, for `tests/test_rust_store.py`, which passes one between the Python server and this.
//! Made-up data only; never shipped.
//!
//!   folder look|rows|touch|backup|put-back|reseal|hold DIR
//!   folder check DIR ARCHIVE
//!   folder restore DIR ARCHIVE [swapped|finishing]

use std::process::ExitCode;

fn main() -> ExitCode {
    println!("{{\"error\": \"not written yet\"}}");
    ExitCode::FAILURE
}
