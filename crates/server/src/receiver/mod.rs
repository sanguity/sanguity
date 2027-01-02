//! What takes a phone's uploads: the word `receiver`

pub mod figures;
pub mod fold;
pub mod health_export;
pub mod intake;
pub mod life_dashboard;
pub mod put_back;
pub mod sweeps;

use std::ffi::OsString;
use std::process::ExitCode;

/// `sanguity receiver`
pub fn main(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
