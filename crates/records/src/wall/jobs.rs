//! The other work a reader is given: a zip unpacked, and a file looked at

use std::fmt;

/// The rules a zip is unpacked by
#[derive(Clone)]
pub struct Unpack {
    pub most_files: u64,
    /// Of all the files together, and of one
    pub most_bytes: u64,
    pub most_file: u64,
    /// How many times its packed size one file may be
    pub most_ratio: u64,
    /// The names the zips it is inside already have
    pub names: Vec<String>,
}

/// A piece of one unpacked file
pub struct Piece {
    pub name: String,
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
pub enum Looked {
    Pages(u64),
    Picture(Vec<u8>),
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
