//! A test that runs its own test binary once more, under a limit a shell sets.

use std::io;
use std::process::Command;

/// This test binary as a shell command under `limit`, which ends in `exec`, `--` and the like; the rest is the caller's.
/// In an emulator (the 32-bit ARM tests, `check.yml`) the binary is started by the program that started this one: the
/// machine itself can't run it
pub fn own_binary_under(limit: &str) -> io::Result<Command> {
    let mut command = Command::new("sh");
    command.args(["-c", &format!("trap '' XFSZ; {limit} \"$0\" \"$@\"")]);
    if cfg!(target_arch = "arm") {
        command.args(std::env::var_os(
            "CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_RUNNER",
        ));
    }
    command.arg(std::env::current_exe()?);
    Ok(command)
}
