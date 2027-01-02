//! A read of an upload in a child process with limits of its own, on a server
//!
//! `run` starts the reader, hands it the job, and takes what it says as frames (`frame`). `serve_child` is the reader
//! itself. Nothing the reader says is taken as it is. The upload's files are the parent's: the reader is handed a sealed
//! copy of a small one, and asks for a part of any other at a time.
//!
//! Without the `server` feature only the plain types are here: what a read is given, says and refuses, for an app that
//! reads in its own way.
//!
//! What stays the caller's: an answer's `scan`, `choices`, `choice` and `signs` are held to be objects where the
//! importer has them, and no more (`_scan_ok` and `_scan_covers` of `importers` check a scan); a refusal's words are
//! bounded in length, and showing less of them, without their controls, is the caller's.

use std::fmt;
use std::time::Duration;

use pycompat::json::Value;

use crate::Edition;
use crate::import::registry::Given;
use crate::import::{Ask, Limits, Rel};
use crate::watch::ecg::MAX_UPLOAD_PACKED;

#[cfg(feature = "server")]
mod answer;
#[cfg(all(feature = "server", target_os = "linux"))]
pub mod child;
#[cfg(feature = "server")]
pub mod frame;
#[cfg(feature = "server")]
mod job;
mod jobs;
#[cfg(all(feature = "server", target_os = "linux"))]
mod parent;

#[cfg(all(feature = "server", target_os = "linux"))]
pub use child::serve_child;
pub use jobs::{
    Look, Looked, MAX_PICTURE, Piece, Rewritten, Sent, Unpack, Work, WorkDone, look, only_me, told,
    unpack, without_cycle,
};
#[cfg(all(feature = "server", target_os = "linux"))]
pub use parent::{run, run_job};

const MIB: u64 = 1024 * 1024;

/// What one reader may take
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WallLimits {
    /// Of its address space
    pub memory: u64,
    /// From its start to its last word, and of processor time
    pub time: Duration,
    /// To say that it is up
    pub start: Duration,
    /// Of the answer's text, and of a refusal's
    pub answer_bytes: usize,
    /// Of the memory the parent takes to make values of the answer
    pub parsed_bytes: usize,
    /// Of all the recordings, packed
    pub wave_bytes: usize,
    /// The largest file the reader is handed as a copy in memory; of a larger one it asks for parts
    pub copy_file: u64,
    /// The most bytes of all such copies together; past it the reader asks for parts of the rest
    pub copy_all: u64,
}

/// A read of one upload. The files are handed to `run` beside it, in the order of `names`.
///
/// The job's text holds what it is given, so the caller leaves out what the reader has no use for, as 0.4.2's does:
/// the account key and the care words (`ask.account_key`, `ask.hints`) where the chosen importer can't bring payments,
/// and the saved layouts (`ask.saved`) where an importer is chosen.
#[derive(Clone)]
pub struct Job {
    /// The importer chosen; none picks it
    pub chosen: Option<String>,
    pub given: Given,
    /// But for its `names` and `parts`, which the reader makes itself
    pub ask: Ask,
    /// The list of lab names to read with, as `lab-aliases.json` is written; none reads with the built-in one
    pub lab_list: Option<String>,
    pub limits: Limits,
    /// Each file's path inside the upload
    pub names: Vec<Rel>,
}

/// Counts, no text
impl fmt::Debug for Job {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Job")
            .field("files", &self.names.len())
            .finish_non_exhaustive()
    }
}

/// What the reader says while it reads
#[derive(PartialEq, Eq)]
pub enum Message {
    /// The importer that reads the upload
    Found(&'static str),
    /// One recording's key and its waveform, packed (`watch::ecg::pack`)
    Wave { key: String, packed: Vec<u8> },
}

/// The kind alone
impl fmt::Debug for Message {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Message::Found(name) => write!(f, "Found({name})"),
            Message::Wave { .. } => f.write_str("Wave"),
        }
    }
}

/// The registry's answer as 0.4.2's dict, null where no importer recognises the files. Its recordings came before it,
/// each as a [`Message::Wave`].
#[derive(PartialEq)]
pub struct Answer {
    pub value: Value,
}

impl fmt::Debug for Answer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Answer")
    }
}

/// Why a read gave no answer
#[derive(Clone, PartialEq, Eq)]
pub enum WallError {
    /// It needed more time or memory than it may take, or the reader was killed, or said what it never would
    Refused,
    /// The read itself refused, in words for a person
    Said(String),
    /// A refusal in words too, of something larger than is taken
    TooBig(String),
    /// It ran out of its time
    Late,
    /// No turn came in time: an import is being read, or only a page is drawn
    Busy { imports: bool },
    /// The person ended it
    Stopped,
    /// What was read in the background made way
    GaveWay,
    /// The reader failed; `at` is where, as a file and a line, or "" where that isn't known
    Crashed { at: String },
}

impl WallError {
    /// The sentence 0.4.2 gives
    pub fn said(&self, e: Edition) -> String {
        let words = match self {
            WallError::Refused | WallError::Late => {
                return crate::import::Refusal::OverLimit.said(e);
            }
            WallError::Said(words) | WallError::TooBig(words) => words,
            WallError::Busy { imports: true } => "A file is being read. Try again when it's done.",
            WallError::Busy { imports: false } => "Another page is being drawn. Try again.",
            WallError::Stopped => "You stopped it.",
            WallError::GaveWay => "something else is being read",
            WallError::Crashed { .. } => {
                "The importer stopped with an error while reading these files."
            }
        };
        words.to_owned()
    }
}

/// Without the words, which may quote the file
impl fmt::Debug for WallError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            WallError::Refused => f.write_str("Refused"),
            WallError::Said(_) => f.write_str("Said"),
            WallError::TooBig(_) => f.write_str("TooBig"),
            WallError::Late => f.write_str("Late"),
            WallError::Busy { .. } => f.write_str("Busy"),
            WallError::Stopped => f.write_str("Stopped"),
            WallError::GaveWay => f.write_str("GaveWay"),
            WallError::Crashed { at } => write!(f, "Crashed({at})"),
        }
    }
}

impl WallLimits {
    /// For unpacking a zip into `most_bytes` at the most: the default's, with ten minutes and a second for each 10 MiB,
    /// the time the caller takes over what it is given included
    pub fn unpacking(most_bytes: u64) -> WallLimits {
        let time = Duration::from_secs(600_u64.saturating_add(most_bytes / (10 * MIB)));
        WallLimits {
            time,
            ..WallLimits::default()
        }
    }
}

/// 0.4.2's child: 1,536 MB, ten minutes, 30 seconds to start, and its recordings; an answer's text has twice what it may
/// send back at once there, JSON being the longer form. A file of 16 MiB at the most is handed over as a copy, 64 MiB of
/// copies in all
impl Default for WallLimits {
    fn default() -> WallLimits {
        WallLimits {
            memory: 1536 * MIB,
            time: Duration::from_secs(600),
            start: Duration::from_secs(30),
            answer_bytes: 128 << 20,
            parsed_bytes: 1024 << 20,
            wave_bytes: MAX_UPLOAD_PACKED,
            copy_file: 16 * MIB,
            copy_all: 64 * MIB,
        }
    }
}
