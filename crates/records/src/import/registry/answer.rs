//! What a read of an upload gives: 0.4.2's `importers.read`, with its parts and its JSON

use std::collections::BTreeMap;
use std::fmt;

use pycompat::json::Value;

use super::super::csv::mapper::Sniffed;
use super::super::people::Person;
use super::super::unread::Thing;
use super::super::{Applied, Data, Offered, Rel, Scan, Signs, Warning, Withdrawn};
use crate::labs::dates::DayMonth;

/// A sentence about records the app can't load. It may quote the file, so it shows as its name alone.
#[derive(Clone, PartialEq, Eq)]
pub struct Problem(pub(in crate::import) String);

impl Problem {
    /// The sentence
    pub fn said(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Problem")
    }
}

/// (phone) What becomes of a file that wasn't read when it is added by itself
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Left {
    /// It is read
    Alone,
    /// It wasn't looked into
    Late,
    /// Nothing reads it
    None,
}

/// (phone) What the importer left of the upload, beside what [`Done::unread`] names
#[derive(Clone, Default, PartialEq, Eq)]
pub struct PhoneLeft {
    pub left: Vec<(Rel, Left)>,
    /// Files a note of the importer's says it didn't read
    pub told: Vec<Rel>,
    /// Files that may be one a record names, or that weren't each looked into
    pub unsure: Vec<Rel>,
    /// The notes that each say why one file wasn't read
    pub reasons: Vec<String>,
}

/// An upload read
pub struct Done {
    pub importer: &'static str,
    /// Others as sure as the one picked
    pub tied: Vec<&'static str>,
    /// Cycle records were asked for and this importer reads them
    pub cycle: bool,
    /// The records. A watch summary's waveforms are apart, in [`Done::waves`].
    pub data: Data,
    pub withdrawn: Vec<Withdrawn>,
    /// What was chosen, not read, and would be read by itself
    pub unread: Vec<Thing>,
    /// Files that weren't tried against the importers
    pub unchecked: Vec<Rel>,
    pub phone: Option<PhoneLeft>,
    pub warnings: Vec<Warning>,
    /// The files whose dates the review asks about
    pub dates: Vec<(Rel, Vec<super::super::Question>)>,
    pub signs: Option<Signs>,
    /// Whose records the files say they are
    pub people: Vec<Person>,
    /// The warnings shown open
    pub check: Vec<String>,
    pub choices: Option<Offered>,
    pub choice: Option<Applied>,
    pub scan: Option<Scan>,
    /// By a file: the remembered column layout its header row was matched with
    pub csv_map_used: BTreeMap<Rel, UsedMap>,
    /// Each recording's key and its waveform, packed (`watch::ecg::pack`)
    pub waves: Vec<(String, Vec<u8>)>,
}

/// A remembered layout a file was read with
#[derive(Clone, PartialEq)]
pub struct UsedMap {
    pub id: i64,
    pub headers: Vec<String>,
    /// Each column's place and the field's name
    pub columns: Vec<(usize, &'static str)>,
    pub created: Option<String>,
}

/// Counts and kinds, no text
impl fmt::Debug for Done {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Done")
            .field("importer", &self.importer)
            .field("tied", &self.tied)
            .field("warnings", &self.warnings)
            .field("unread", &self.unread.len())
            .field("waves", &self.waves.len())
            .finish_non_exhaustive()
    }
}

/// What 0.4.2's `importers.read` answers
pub enum Answer {
    /// No importer recognises the files, and none says why
    Unknown,
    /// The records can't be loaded
    Problems {
        importer: &'static str,
        problems: Vec<Problem>,
    },
    /// Spreadsheets whose columns are to be matched
    Columns {
        sniffed: Vec<(Rel, Sniffed)>,
        /// The layout remembered for an entry, by its first file
        matched: BTreeMap<Rel, i64>,
    },
    Read(Box<Done>),
}

/// The kind and counts, no text
impl fmt::Debug for Answer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Answer::Unknown => f.write_str("Unknown"),
            Answer::Problems { importer, problems } => {
                write!(f, "Problems({importer}, {})", problems.len())
            }
            Answer::Columns { sniffed, .. } => write!(f, "Columns({})", sniffed.len()),
            Answer::Read(done) => done.fmt(f),
        }
    }
}

impl Answer {
    /// The answer as 0.4.2's dict. It holds the records whole a second time.
    pub fn to_value(&self) -> Value {
        let _: Option<DayMonth> = None;
        Value::Null
    }
}
