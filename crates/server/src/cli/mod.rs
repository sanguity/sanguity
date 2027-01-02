//! The word `manage`: the command line

pub mod accounts;
pub mod backups;
pub mod records;
pub mod settings;

use std::ffi::OsString;
use std::process::ExitCode;

/// `sanguity manage`
pub fn main(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
