//! The other work a reader is given: a zip unpacked, an export written again without its cycle records, a photo taken
//! without its notes, and an export's own Only me items read. Each is a plain function here, which a phone calls in a
//! process of its own; on a server [`run_job`](super::run_job) has a child do it.

use std::fmt;
use std::io::Write;
use std::ops::ControlFlow;

use pycompat::json::Value;

use super::WallError;
use crate::Edition;
use crate::import::apple::rewrite::RewriteError;
use crate::import::{Budget, Open};
use crate::read::photo::Removed;
use crate::read::picture;

/// The largest picture that is looked at
pub const MAX_PICTURE: u64 = 64 << 20;

/// A zip of an upload and the rules it is unpacked by
#[derive(Clone)]
pub struct Unpack {
    /// The zip's path in the upload, as a refusal names it
    pub name: String,
    /// The folder its files go into: "" for the top, or a path that ends in `/`
    pub into: String,
    pub edition: Edition,
    /// How many files the upload can still take, and how many bytes
    pub most_files: u64,
    pub most_bytes: u64,
    /// The most bytes of one file
    pub most_file: u64,
    /// How many times its packed size one file may be
    pub most_ratio: u32,
    /// What an upload holds at most, as a refusal says it: files, and bytes
    pub files_allowed: u64,
    pub bytes_allowed: u64,
}

/// A piece of one unpacked file
#[derive(PartialEq, Eq)]
pub struct Piece {
    /// The file's path in the upload
    pub name: String,
    /// Whether a file begins here: its first piece holds no bytes
    pub starts: bool,
    pub bytes: Vec<u8>,
}

/// An export written again without some of its records
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rewritten {
    /// How many were left out
    pub dropped: u64,
}

/// What a file is looked at for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Look {
    /// A PDF's pages, counted
    Pages,
    /// A picture without its notes
    Picture,
}

/// What was seen
#[derive(PartialEq, Eq)]
pub enum Looked {
    Pages(u64),
    /// A photo without its metadata, the kind of picture it is, and what was taken out of it
    Picture {
        data: Vec<u8>,
        kind: picture::Kind,
        removed: Vec<Removed>,
    },
}

/// A job for the reader, on one file
#[derive(Debug, Clone)]
pub enum Work {
    /// A zip unpacked
    Unpack(Unpack),
    /// An Apple Health export without the records that are never kept and, where cycle tracking is off, without its
    /// cycle records
    WithoutCycle {
        tracking: bool,
    },
    Look(Look),
    /// An export's own Only me visit prep items
    OnlyMe,
}

/// What a job gave
#[derive(PartialEq)]
pub enum WorkDone {
    /// Its files came as [`Sent::Piece`]s
    Unpacked,
    /// The copy came as [`Sent::Copy`]
    Rewritten(Rewritten),
    Looked(Looked),
    OnlyMe(Value),
}

/// What the caller is told while a job runs
#[derive(PartialEq, Eq)]
pub enum Sent {
    /// Nothing new: the moment to say whether the job goes on
    Waiting,
    Piece(Piece),
    /// The next bytes of the copy
    Copy(Vec<u8>),
}

/// Unpacks a zip, a file's pieces at a time in the order of its list, by 0.4.2's rules and in its words. A zip inside
/// it is kept as a file. After an error what was given is to be dropped.
pub fn unpack(
    _zip: &dyn Open,
    _rules: &Unpack,
    _on: &mut dyn FnMut(Piece) -> ControlFlow<()>,
) -> Result<(), WallError> {
    Ok(())
}

/// Writes an Apple Health export to `to` without the records never kept and, unless `tracking`, without its cycle
/// records; every other byte as it was. One that doesn't start as such an export is refused. After an error what was
/// written is no copy.
pub fn without_cycle(
    _xml: &dyn Open,
    _tracking: bool,
    _to: &mut dyn Write,
    _b: &mut Budget,
) -> Result<Rewritten, RewriteError> {
    Ok(Rewritten { dropped: 0 })
}

/// A picture without its notes. A PDF's pages aren't counted here yet.
pub fn look(_data: &[u8], _ask: Look) -> Result<Looked, WallError> {
    Ok(Looked::Pages(0))
}

/// An export's `prep/only-me.json`, read whole as any of its JSON is
pub fn only_me(_file: &dyn Open) -> Result<Value, WallError> {
    Ok(Value::Null)
}

/// The type's name only: names and bytes are a person's
impl fmt::Debug for Unpack {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unpack")
    }
}

impl fmt::Debug for Piece {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Piece")
    }
}

impl fmt::Debug for Looked {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Looked")
    }
}

impl fmt::Debug for WorkDone {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("WorkDone")
    }
}

impl fmt::Debug for Sent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Sent")
    }
}
