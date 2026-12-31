//! Why an upload is refused, and the sentences a person reads for it, which are 0.4.2's. A sentence may quote the file;
//! `Debug` never does.

use std::fmt;

use super::{Field, Rel};
use crate::Edition;

/// Why one spreadsheet of an upload no importer recognises can't be a lab spreadsheet
#[derive(Clone, PartialEq, Eq)]
pub enum Unfit {
    /// Nothing could be read as column names
    NoColumnNames,
    /// No row above the results holds column names
    Unnamed,
    /// The required fields without a column, and the header row's cells
    Lacks {
        lacks: Vec<Field>,
        cells: Vec<String>,
    },
}

/// Each holds the parts of its sentence
#[derive(Clone, PartialEq, Eq)]
pub enum Refusal {
    /// A file past the limit of `most` bytes
    TooLarge {
        rel: Rel,
        most: u64,
    },
    /// Bytes that aren't the text they are marked as, in the decoder's words
    NotText {
        words: String,
    },
    Empty {
        rel: Rel,
    },
    /// The header row's cells; `unnamed` where no row above the results holds column names
    NoColumn {
        rel: Rel,
        missing: Vec<Field>,
        cells: Vec<String>,
        unnamed: bool,
    },
    /// A column chosen by a name the file doesn't have
    NoSuchColumn {
        name: String,
    },
    /// A column chosen by a place, from 0, the file doesn't have
    ColumnNotInFile {
        at: usize,
        field: Field,
    },
    OtherHeaderRow {
        rel: Rel,
    },
    BrokenRow {
        rel: Rel,
        line: usize,
        words: String,
    },
    NoSpreadsheet,
    /// Nothing was read: the warnings say why
    NoResults {
        said: Vec<String>,
    },
    TooManyLayouts {
        n: usize,
    },
    /// The spreadsheets named, and how many more there are
    NotLabSpreadsheet {
        files: Vec<(Rel, Unfit)>,
        more: usize,
    },
    /// Several files of one upload, none of which could be read
    EveryFile(Vec<Refusal>),
    OverLimit,
}

impl Refusal {
    pub fn said(&self, _e: Edition) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}

/// The name alone
impl fmt::Debug for Refusal {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// A file's or a column's name as a sentence says it: no control, line separator or direction characters, and its spaces
/// collapsed
pub fn shown(_text: &str) -> String {
    String::new()
}

/// The columns of a header row as a sentence lists them
pub fn named(_cells: &[String], _e: Edition) -> String {
    String::new()
}

/// A required field as a sentence names it, and any other by its own name (0.4.2's `DESCRIBE.get(f, f)`)
pub fn describe(_f: Field) -> &'static str {
    ""
}

/// Any field as a sentence names it (0.4.2's `PARTS`)
pub fn part(_f: Field) -> &'static str {
    ""
}
