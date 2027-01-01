//! A zip written as 0.4.2 writes one with Python's `zipfile` to a stream it can't go back in: each file's sizes after
//! its data, mode 0600, the time given, and zip64 where `zipfile` uses it. A file is written a piece at a time.

use std::fmt;
use std::io::{self, Read, Write};

use pycompat::date::DateTime;

/// Why a zip isn't written. None holds a file's name.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WriteError {
    /// A file to be packed couldn't be read
    Read(io::ErrorKind),
    /// The zip couldn't be written
    Write(io::ErrorKind),
    /// A name longer than a zip holds
    Name,
    /// A time before 1980 or after 2107, which a zip can't hold
    Time,
    /// An earlier file was written only in part, so there is no zip to finish
    Broken,
}

impl fmt::Display for WriteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            WriteError::Read(kind) => write!(f, "a file for the zip can't be read: {kind}"),
            WriteError::Write(kind) => write!(f, "the zip can't be written: {kind}"),
            WriteError::Name => f.write_str("a name is too long for a zip"),
            WriteError::Time => f.write_str("a zip can't hold this time"),
            WriteError::Broken => f.write_str("the zip was left unfinished"),
        }
    }
}

impl std::error::Error for WriteError {}

/// Past this a size or a place is written in zip64's fields: `zipfile.ZIP64_LIMIT`
const LIMIT: u64 = (1 << 31) - 1;

/// A zip being written into `W`
pub struct ZipOut<W: Write> {
    out: Counted<W>,
    stamp: DateTime,
    files: Vec<Listed>,
    broken: bool,
}

/// What is written, and how much of it there has been
struct Counted<W> {
    to: W,
    at: u64,
}

/// What the list at the end says of one file
struct Listed {
    name: Box<[u8]>,
    flags: u16,
    method: u16,
    time: u16,
    date: u16,
    crc: u32,
    size: u64,
    packed: u64,
    /// Where its header is
    at: u64,
    version: u8,
}

/// Whether a file of `len` bytes in memory may be past [`LIMIT`] once packed: `zipfile` allows for packing to make it
/// longer, by a twentieth
fn may_pack_past_limit(_len: u64) -> bool {
    false
}

impl<W: Write> ZipOut<W> {
    /// `stamp` is the time, as the clock on the wall has it, that every file in the zip is given
    pub fn new(w: W, stamp: DateTime) -> ZipOut<W> {
        ZipOut {
            out: Counted { to: w, at: 0 },
            stamp,
            files: Vec::new(),
            broken: false,
        }
    }

    /// A file held in memory, deflated: `ZipFile.writestr`
    pub fn bytes(&mut self, _name: &str, _data: &[u8]) -> Result<(), WriteError> {
        Ok(())
    }

    /// A file held in memory, stored as it is: `writestr` of an entry that isn't deflated
    pub fn stored(&mut self, _name: &str, _data: &[u8]) -> Result<(), WriteError> {
        Ok(())
    }

    /// A file read a piece at a time, deflated where `packed`, else stored: `ZipFile.open` with `force_zip64`
    pub fn file(
        &mut self,
        _name: &str,
        _packed: bool,
        _from: &mut dyn Read,
    ) -> Result<(), WriteError> {
        Ok(())
    }

    /// Writes the list of files and gives back what the zip was written into
    pub fn finish(self) -> Result<W, WriteError> {
        Ok(self.out.to)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/zip.rs"]
mod tests;
