//! How the reader is started, given its job, heard and stopped

use std::ops::ControlFlow;
use std::os::fd::OwnedFd;
use std::path::Path;
use std::sync::Arc;

use rustix::fs::MemfdFlags;

use super::{Answer, Job, Message, Sent, WallError, WallLimits, Work, WorkDone};
use crate::import::Open;

/// The job read by a child process of `exe`, started as `exe read`. `files` are the upload's, in the order of the job's
/// names: a small one the child is handed as a sealed copy in memory, and of any other it asks for a part at a time,
/// which is read here as it is asked for. `on` is told what the child says while it reads: what it has told is to be
/// dropped where no answer comes. The child ends with the thread that calls this. Whoever made a file's [`Open`] asks it
/// afterwards whether it found a part damaged, before the answer is taken: a file handed over as a copy is read whole, so
/// any damaged part of it is found, and of one asked for in parts only what is asked for is read.
///
/// The server makes itself non-dumpable before its first job.
pub fn run(
    _exe: &Path,
    _job: &Job,
    _files: &[Arc<dyn Open + Send + Sync>],
    _limits: &WallLimits,
    _on: &mut dyn FnMut(Message),
) -> Result<Answer, WallError> {
    Err(WallError::Crashed { at: String::new() })
}

/// `work` done on the one file of `files`, handed over as [`run`] does, by a child process of `exe`. `on` is given what
/// the work makes, and is called at least every tenth of a second while the child works; where it says to stop, the child
/// is ended. What `on` was given is to be dropped where no [`WorkDone`] comes. The time `on` takes and the time it takes
/// to read the file's parts count toward `limits.time`; [`WallLimits::unpacking`] gives what unpacking may take.
///
/// What the caller has to see to:
///
/// - The output is held to bounds, not to the file's content: a copy or a picture may be the file itself.
/// - Two unpacked files may have one name, or one may be named as another's folder: the caller looks for clashes.
/// - A refusal's words are bounded in length only.
/// - [`Rewritten`](super::Rewritten) with none dropped means that the file is kept as it was.
/// - [`WallError::Stopped`] is also what comes back when `on` says to stop for the caller's own reason, such as a full
///   disk: the caller keeps its own error to tell.
/// - A read of a part that never returns is not interrupted: the time is looked at before and after it.
pub fn run_job(
    _exe: &Path,
    _work: &Work,
    _files: &[Arc<dyn Open + Send + Sync>],
    _limits: &WallLimits,
    _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
) -> Result<WorkDone, WallError> {
    Err(WallError::Crashed { at: String::new() })
}

/// An empty file in memory from `make`, which can be sealed and, where the system knows how, never run; none where
/// the system makes none
fn memory_file(_make: impl FnMut(MemfdFlags) -> rustix::io::Result<OwnedFd>) -> Option<OwnedFd> {
    None
}

#[cfg(test)]
#[path = "../../tests/unit/wall_copy.rs"]
mod tests;
