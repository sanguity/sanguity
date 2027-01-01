//! Why a JSON file is refused

use crate::Edition;
use crate::import::Rel;

/// Bytes in a MiB
const MIB: u64 = 1024 * 1024;

/// An importer that words a refusal in its own way takes [`JsonRefusal::python_words`] and the file's place
#[derive(Clone, PartialEq, Eq)]
pub enum JsonRefusal {
    /// Reading it would take more memory than a health record does, with the JSON of the upload read before it
    TooLarge {
        rel: Rel,
        most_bytes: u64,
    },
    TooDeep {
        rel: Rel,
    },
    /// It isn't UTF-8
    NotText {
        rel: Rel,
        words: String,
    },
    /// It isn't JSON
    Invalid {
        rel: Rel,
        words: String,
        line: u32,
        column: u32,
    },
    /// A whole number of over 4,300 digits, where numbers too large aren't left out
    Digits {
        rel: Rel,
        words: String,
    },
    /// A float written with over 10,000 characters
    LongNumber {
        rel: Rel,
    },
}

impl JsonRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    /// `type(e).__name__` of the exception 0.4.2 raises
    pub fn python_class(&self) -> &'static str {
        ""
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}
