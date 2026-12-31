//! The shape every importer follows: the upload's files and what the server knows go in, records or a refusal come out.
//! Nothing here opens a database or reads the clock.

pub mod check;
pub mod csv;
pub mod data;
pub mod limits;
pub mod said;

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::sync::Arc;

use pycompat::json::Value;

pub use check::{Broken, check};
pub use data::{Data, Entries, Items, Node};
pub use limits::{Budget, Limits, RESULT_BYTES};
pub use said::{Refusal, Unfit};

use crate::Edition;
use crate::labs::dates::DayMonth;
use crate::labs::names::LabNames;

/// A file's path inside the upload, with `/` between folders
pub type Rel = String;

/// Why a file of the upload wasn't opened
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OpenError {
    /// It isn't there. An importer leaves out a file whose size says so; one that says so only when it is opened is
    /// taken as [`OpenError::Unreadable`].
    Missing,
    /// It is there and can't be read. parse stops in both editions. The calls before it, which only look at the start of
    /// a file, stop on the phone; on the server they pass over it, as 0.4.2 does.
    Unreadable,
}

/// One file of an upload: the server has a path, the phone a descriptor
pub trait Open {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError>;
    fn size(&self) -> Result<u64, OpenError>;
    /// Bytes from the offset `at` into `buf`, and how many
    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError>;
}

/// The upload's files, in the order given
#[derive(Clone, Default)]
pub struct Files(Vec<(Rel, Arc<dyn Open>)>);

impl Files {
    /// Each path is to be given once: of one given twice, `get` has the first and `iter` both, so both are read under
    /// one name
    pub fn new(files: Vec<(Rel, Arc<dyn Open>)>) -> Files {
        Files(files)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&Rel, &dyn Open)> {
        self.0.iter().map(|(rel, f)| (rel, f.as_ref()))
    }

    pub fn get(&self, rel: &Rel) -> Option<&dyn Open> {
        self.iter().find(|(name, _)| *name == rel).map(|(_, f)| f)
    }

    /// Those of the files that are named, in the upload's order
    pub fn only(&self, rels: &[Rel]) -> Files {
        let wanted: BTreeSet<&Rel> = rels.iter().collect();
        let named = self.0.iter().filter(|(rel, _)| wanted.contains(rel));
        Files(named.cloned().collect())
    }
}

/// What a column of a lab spreadsheet can hold
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Field {
    Date,
    Time,
    Test,
    Value,
    Unit,
    Range,
    Low,
    High,
    Flag,
    Panel,
    Lab,
    Loinc,
}

impl Field {
    pub const ALL: [Field; 12] = [
        Field::Date,
        Field::Time,
        Field::Test,
        Field::Value,
        Field::Unit,
        Field::Range,
        Field::Low,
        Field::High,
        Field::Flag,
        Field::Panel,
        Field::Lab,
        Field::Loinc,
    ];

    /// The name the field has in a column mapping
    pub fn name(self) -> &'static str {
        match self {
            Field::Date => "date",
            Field::Time => "time",
            Field::Test => "test",
            Field::Value => "value",
            Field::Unit => "unit",
            Field::Range => "range",
            Field::Low => "low",
            Field::High => "high",
            Field::Flag => "flag",
            Field::Panel => "panel",
            Field::Lab => "lab",
            Field::Loinc => "loinc",
        }
    }
}

/// A column chosen for a field: by its place (from 0), or by its header's text. An empty text is a field the person left
/// without a column: it names none, and it still counts as chosen.
#[derive(Clone, PartialEq, Eq)]
pub enum Column {
    At(usize),
    Named(String),
}

/// Columns chosen for fields, in the order chosen
pub type ColumnMap = Vec<(Field, Column)>;

/// Which columns a spreadsheet is read with
#[derive(Clone, Default, PartialEq, Eq)]
pub enum Columns {
    /// Those whose names are known
    #[default]
    Known,
    /// One choice for every file, over the known names
    All(ColumnMap),
    /// A choice for each file named, and no other column of it; the rest by their known names
    PerFile(BTreeMap<Rel, ColumnMap>),
}

/// The row of column names a file's columns were matched in: its line, from 0, and the names as a layout keeps them
#[derive(Clone, PartialEq, Eq)]
pub struct HeaderRow {
    pub line: usize,
    /// One copy for all the files matched by one row
    pub headers: Arc<[String]>,
}

/// A layout remembered from an earlier import
#[derive(Clone, PartialEq, Eq)]
pub struct SavedLayout {
    pub id: i64,
    pub headers: Vec<String>,
    pub columns: ColumnMap,
}

/// How one file's dates were said to read, by separator
pub type Answers = BTreeMap<char, DayMonth>;

/// How the dates of one separator read, for the review to ask about
#[derive(Clone, PartialEq, Eq)]
pub struct Question {
    /// The separator asked about
    pub sep: char,
    /// The file's first such date, as written
    pub sample: String,
    /// Both readings in words, month first then day first
    pub items: Vec<String>,
    /// How many rows have such a date
    pub n: usize,
    pub read_as: DayMonth,
    pub chosen: bool,
}

/// Without the date written and its readings, which are the file's
impl std::fmt::Debug for Question {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Question")
            .field("sep", &self.sep)
            .field("n", &self.n)
            .field("read_as", &self.read_as)
            .field("chosen", &self.chosen)
            .finish_non_exhaustive()
    }
}

/// What an importer is told beside the files
pub struct Ask {
    pub edition: Edition,
    pub columns: Columns,
    pub header_rows: BTreeMap<Rel, HeaderRow>,
    pub dates: BTreeMap<Rel, Answers>,
    /// How the person writes dates, where set
    pub prefer: Option<DayMonth>,
    pub saved: Vec<SavedLayout>,
    pub names: LabNames,
}

impl Ask {
    /// Nothing chosen, nothing remembered, and the built-in lab names
    pub fn new(edition: Edition) -> Ask {
        Ask {
            edition,
            columns: Columns::Known,
            header_rows: BTreeMap::new(),
            dates: BTreeMap::new(),
            prefer: None,
            saved: Vec::new(),
            names: LabNames::built_in(),
        }
    }
}

/// Why an importer gave no answer
#[derive(Clone, Debug, PartialEq)]
pub enum Stop {
    /// In words for a person
    Refused(Refusal),
    /// A file is there and can't be read
    Unreadable,
}

impl From<Refusal> for Stop {
    fn from(refusal: Refusal) -> Stop {
        Stop::Refused(refusal)
    }
}

/// What the review says about an import
#[derive(Clone, PartialEq, Eq)]
pub enum Warning {
    Plain(String),
    /// Shown open, before anything is added
    Check(String),
    /// A file that wasn't read; `why` says the text names what the file lacks
    NotRead {
        text: String,
        file: Rel,
        why: bool,
    },
}

/// The kind alone: the text may quote a file
impl fmt::Debug for Warning {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Warning::Plain(_) => "Plain",
            Warning::Check(_) => "Check",
            Warning::NotRead { .. } => "NotRead",
        })
    }
}

/// What a parse gives
#[derive(PartialEq)]
pub struct Read {
    pub data: Data,
    pub warnings: Vec<Warning>,
    /// The files whose dates the review asks about, with the questions
    pub dates: Vec<(Rel, Vec<Question>)>,
    /// The files read
    pub took: Vec<Rel>,
}

impl Default for Read {
    fn default() -> Read {
        Read {
            data: Data::Value(Value::Null),
            warnings: Vec::new(),
            dates: Vec::new(),
            took: Vec::new(),
        }
    }
}

/// Counts and kinds, no text
impl fmt::Debug for Read {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Read")
            .field("warnings", &self.warnings)
            .field("dates", &self.dates.len())
            .field("took", &self.took.len())
            .finish_non_exhaustive()
    }
}

/// How sure an importer is that the upload is its own, from 0 to 1
pub type Detect = fn(&Files, &Ask, &mut Budget) -> Result<f64, Stop>;
pub type Parse = fn(&Files, &Ask, &mut Budget) -> Result<Read, Stop>;
pub type Reads = fn(&Files, &Ask, &mut Budget) -> Result<Vec<Rel>, Stop>;
pub type Refuses = fn(&Files, &Ask, &mut Budget) -> Result<Option<Refusal>, Stop>;

/// One importer: its functions, and `None` for what it doesn't do
#[derive(Clone, Copy)]
pub struct Importer {
    pub name: &'static str,
    pub label: &'static str,
    pub detect: Detect,
    pub parse: Parse,
    /// The files parse reads
    pub reads: Option<Reads>,
    /// Why an upload no importer recognises can't be read, where the files are its kind
    pub refusal: Option<Refuses>,
}

pub const IMPORTERS: &[Importer] = &[csv::IMPORTER];
