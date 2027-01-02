//! Tesseract, run with limits of its own, and the word `limit`

use std::ffi::OsString;
use std::process::ExitCode;

/// The program as it was found
pub struct Tesseract;

/// `sanguity limit`
pub fn limit(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
