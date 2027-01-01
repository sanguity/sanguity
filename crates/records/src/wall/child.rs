//! The reader: the process that reads an upload, under limits it puts on itself before it reads a byte of a file

use std::process::ExitCode;

/// From here a panic sends where it happened to the parent, without its message, and ends the process
pub fn quiet_panics() {}

/// Puts the limits on this process: its address space, its processor time in seconds, and `files` open files beside
/// its own three; no new process, file or core dump, and no rights it doesn't have now. False where one couldn't be set.
pub fn confine(_memory: u64, _seconds: u64, _files: usize) -> bool {
    false
}

/// Reads the job its standard input gives, a socket to its parent, and answers over it. What `sanguity read` calls.
/// Nothing may be open in the process but its first three descriptors.
pub fn serve_child() -> ExitCode {
    ExitCode::FAILURE
}
