//! The word `setup`: the folders made and the setup's records built

pub mod build;
pub mod folders;
pub mod recover;

use std::ffi::OsString;
use std::process::ExitCode;

/// The environment the setup is run in
pub struct Env;

/// `sanguity setup`
pub fn main(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
