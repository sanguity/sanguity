//! What the documents' rules share: how much they may look through and copy, and a stored value compared as Python
//! compares it

use crate::error::LogicError;

/// The most text, in bytes, that one search or one run of the rules looks through
pub const LOOKED_MOST: u64 = 8 << 30;

/// The most that is copied for one answer, in bytes
pub const COPIED_MOST: u64 = 64 << 20;

/// What is left of the work of one answer
pub struct Work {}

impl Default for Work {
    fn default() -> Work {
        Work::within(LOOKED_MOST, COPIED_MOST)
    }
}

impl Work {
    pub fn within(_looked: u64, _copied: u64) -> Work {
        Work {}
    }

    /// `bytes` of text are about to be looked through
    pub fn look(&mut self, _bytes: usize) -> Result<(), LogicError> {
        Ok(Default::default())
    }

    /// `bytes` are about to be copied
    pub fn copy(&mut self, _bytes: usize) -> Result<(), LogicError> {
        Ok(Default::default())
    }
}
