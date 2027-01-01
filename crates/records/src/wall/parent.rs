//! How the reader is started, given its job, heard and stopped

use std::fs::File;
use std::path::Path;

use super::{Answer, Job, Message, WallError, WallLimits};

/// The job read by a child process of `exe`, started as `exe read`. `files` are the upload's, open for reading only, in
/// the order of the job's names. `on` is told what the child says while it reads: what it has told is to be dropped
/// where no answer comes. The child ends with the thread that calls this.
pub fn run(
    _exe: &Path,
    _job: &Job,
    _files: &[File],
    _limits: &WallLimits,
    _on: &mut dyn FnMut(Message),
) -> Result<Answer, WallError> {
    Err(WallError::Stopped)
}
