//! Why a JSON file is refused

use crate::Edition;
use crate::import::Rel;

/// Bytes in a MiB
const MIB: u64 = 1024 * 1024;

/// An importer that words a refusal in its own way takes [`JsonRefusal::python_class`], [`JsonRefusal::said`] and the
/// file's place
#[derive(Clone, PartialEq, Eq)]
pub enum JsonRefusal {
    /// Reading it would take more memory than a health record does, with the JSON of the upload read before it
    TooLarge {
        rel: Rel,
        most_bytes: u64,
    },
    TooDeep {
        rel: Rel,
        levels: u32,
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
    /// The sentence a person reads: where 0.4.2 passes on what Python says, that
    pub fn said(&self, e: Edition) -> String {
        match self {
            JsonRefusal::TooLarge { rel, most_bytes } => {
                let memory = match e {
                    Edition::Server => "more of the server's memory",
                    Edition::Phone => "more memory",
                };
                let most = most_bytes / MIB;
                format!(
                    "{rel} would take {memory} to read than a health record does (with the JSON before it, over \
                     {most} MB), so the upload was not read."
                )
            }
            JsonRefusal::TooDeep { rel, levels } => {
                format!("{rel} is nested more than {levels} levels deep, so it wasn't read.")
            }
            JsonRefusal::NotText { words, .. }
            | JsonRefusal::Invalid { words, .. }
            | JsonRefusal::Digits { words, .. } => words.clone(),
            JsonRefusal::LongNumber { rel } => format!(
                "{rel} holds a number written with more than 10,000 characters, so it wasn't read."
            ),
        }
    }

    /// `type(e).__name__` of the exception 0.4.2 raises
    pub fn python_class(&self) -> &'static str {
        match self {
            JsonRefusal::TooLarge { .. } => "TooLarge",
            JsonRefusal::TooDeep { .. } => "TooDeep",
            JsonRefusal::NotText { .. } => "UnicodeDecodeError",
            JsonRefusal::Invalid { .. } => "JSONDecodeError",
            JsonRefusal::Digits { .. } | JsonRefusal::LongNumber { .. } => "ValueError",
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            JsonRefusal::TooLarge { .. } => "JsonTooLarge",
            JsonRefusal::TooDeep { .. } => "JsonTooDeep",
            JsonRefusal::NotText { .. } => "JsonNotText",
            JsonRefusal::Invalid { .. } => "JsonInvalid",
            JsonRefusal::Digits { .. } => "JsonDigits",
            JsonRefusal::LongNumber { .. } => "JsonLongNumber",
        }
    }
}
