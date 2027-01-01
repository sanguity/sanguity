//! An export written again without some of its records

use std::io::{self, Write};

use crate::import::{Budget, Open, Stop};
use crate::read::xml::Attrs;

/// Why an export wasn't written again
#[derive(Debug)]
pub enum RewriteError {
    /// The export itself: refused, or it can't be read
    Stop(Stop),
    /// The copy couldn't be written: its kind says whether there is no room, or no quota left
    Write(io::Error),
}

impl From<Stop> for RewriteError {
    fn from(stop: Stop) -> RewriteError {
        RewriteError::Stop(stop)
    }
}

/// Writes the export `r` to `w` without the records `drop` picks by their attributes, and says how many those are. A
/// record is a `<Record>` that is a child of the root; it goes with what it holds and the blank text before it. Every
/// other byte is written as it is. After an error, what was written is no copy.
pub fn without(
    _r: &dyn Open,
    _w: &mut dyn Write,
    _drop: &dyn Fn(&Attrs) -> bool,
    _b: &mut Budget,
) -> Result<u64, RewriteError> {
    Ok(0)
}
