//! A test that runs its own test binary once more.

use std::ffi::OsString;
use std::io;
use std::process::Command;

/// This test binary as a command, after the words of `first` (a shell and what it is to run, or none). In an emulator
/// (the 32-bit ARM tests, `check.yml`) the binary is started by the program that started this one: the machine itself
/// can't run it
pub fn own_binary(first: &[&str]) -> io::Result<Command> {
    let mut words: Vec<OsString> = first.iter().map(OsString::from).collect();
    if cfg!(target_arch = "arm") {
        words.extend(std::env::var_os(
            "CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_RUNNER",
        ));
    }
    words.push(std::env::current_exe()?.into());
    let mut words = words.into_iter();
    let mut command = Command::new(words.next().unwrap_or_default());
    command.args(words);
    Ok(command)
}
