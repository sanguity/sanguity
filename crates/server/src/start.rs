//! The start of the server, in its order, and the words `serve` and `healthz`

use std::ffi::OsString;
use std::process::ExitCode;

/// Why the server did not start
pub struct CannotStart;

/// `sanguity serve`
pub fn serve(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}

/// `sanguity healthz`
pub fn healthz(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
