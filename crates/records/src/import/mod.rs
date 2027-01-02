//! The shape every importer follows: the upload's files and what the server knows go in, records or a refusal come out.
//! Nothing here opens a database or reads the clock.

pub mod apple;
pub mod carespace;
pub mod ccda;
pub mod check;
pub mod claims;
pub mod clinical;
pub mod csv;
pub mod data;
pub mod epic;
pub mod fhir;
pub mod kinds;
pub mod limits;
pub mod own;
pub mod payments;
pub mod pdf_labs;
pub mod people;
pub mod registry;
pub mod said;
pub mod scan;
pub mod shared;
pub mod typed;
pub mod unread;

use std::cell::OnceCell;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::sync::Arc;

use pycompat::date::DateTime;
use pycompat::json::Value;
use zeroize::Zeroizing;

pub use check::{Broken, beyond, check, check_data};
pub use data::{Data, Entries, Items, Node};
pub use limits::{Budget, Limits, OverEstimate, PdfLimits, RESULT_BYTES, XmlLimits, ZipLimits};
pub use payments::choice::{Applied, Choice, MoneyOut, Offered, Signs};
pub use said::{Refusal, Unfit};
pub use scan::read::Scan;

use crate::Edition;
use crate::labs::dates::DayMonth;
use crate::labs::names::LabNames;
use crate::watch::ecg::Wave;
use people::Person;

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

/// The upload's files, in the order given. Their paths are shared by every selection of them, never copied.
#[derive(Clone, Default)]
pub struct Files {
    files: Vec<(Arc<Rel>, Arc<dyn Open>)>,
    /// The places of the files in the order of their paths, made when one is first asked for by name
    by_name: OnceCell<Vec<usize>>,
}

impl Files {
    /// Each path is to be given once: of one given twice, `get` has the first and `iter` both, so both are read under
    /// one name
    pub fn new(files: Vec<(Rel, Arc<dyn Open>)>) -> Files {
        let files = files.into_iter().map(|(rel, f)| (Arc::new(rel), f));
        Files::of(files.collect())
    }

    fn of(files: Vec<(Arc<Rel>, Arc<dyn Open>)>) -> Files {
        Files {
            files,
            by_name: OnceCell::new(),
        }
    }

    pub fn iter(&self) -> impl Iterator<Item = (&Rel, &dyn Open)> {
        self.files.iter().map(|(rel, f)| (rel.as_ref(), f.as_ref()))
    }

    pub fn get(&self, rel: &Rel) -> Option<&dyn Open> {
        let name = |at: usize| self.files.get(at).map(|(name, _)| name.as_ref());
        let order = self.by_name.get_or_init(|| {
            let mut order: Vec<usize> = (0..self.files.len()).collect();
            // in the order given where two share a path
            order.sort_by(|&a, &b| name(a).cmp(&name(b)));
            order
        });
        let first = order.partition_point(|&at| name(at) < Some(rel));
        let (found, file) = self.files.get(*order.get(first)?)?;
        (found.as_ref() == rel).then_some(file.as_ref())
    }

    /// The paths, to keep one without a copy of it
    pub(in crate::import) fn paths(&self) -> impl Iterator<Item = &Arc<Rel>> {
        self.files.iter().map(|(rel, _)| rel)
    }

    /// The same files in the same order, each under the name `to` gives it or, where that gives none, its own; and the
    /// bytes of the names made
    pub(in crate::import) fn renamed(&self, to: impl Fn(&Rel) -> Option<Rel>) -> (Files, usize) {
        let mut made = 0;
        let files = self.files.iter().map(|(rel, f)| {
            let rel = match to(rel) {
                Some(new) => {
                    made += new.len();
                    Arc::new(new)
                }
                None => rel.clone(),
            };
            (rel, f.clone())
        });
        let files = files.collect();
        (Files::of(files), made)
    }

    /// Those of the files that `keep` takes, in the upload's order
    pub(in crate::import) fn that(&self, keep: impl Fn(&Rel, &dyn Open) -> bool) -> Files {
        let kept = self.files.iter().filter(|(rel, f)| keep(rel, f.as_ref()));
        Files::of(kept.cloned().collect())
    }

    /// Each file by itself, in the upload's order
    pub(in crate::import) fn each(&self) -> impl Iterator<Item = (&Rel, Files)> {
        let one = |file: &(Arc<Rel>, Arc<dyn Open>)| Files::of(vec![file.clone()]);
        self.files
            .iter()
            .map(move |file| (file.0.as_ref(), one(file)))
    }

    /// `more`'s files after these
    pub(in crate::import) fn append(&mut self, mut more: Files) {
        self.files.append(&mut more.files);
        self.by_name = OnceCell::new();
    }

    /// Those of the files that are named, in the upload's order
    pub fn only(&self, rels: &[Rel]) -> Files {
        let wanted: BTreeSet<&Rel> = rels.iter().collect();
        self.that(|rel, _| wanted.contains(rel))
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

/// The key a profile's bank accounts are looked up by. It shows as its name alone and is cleared when dropped.
#[derive(Clone, PartialEq, Eq)]
pub struct AccountKey(Zeroizing<String>);

impl AccountKey {
    pub fn new(key: String) -> AccountKey {
        AccountKey(Zeroizing::new(key))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for AccountKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("AccountKey")
    }
}

/// Holds what an export of Sanguity's own brings beside its records to the rules of each part: once, on the whole data
/// object, as some rules are over several parts. It makes the data, in place, what is to be kept, or refuses the export
/// whole.
///
/// It stands for two of 0.4.2's functions, neither of which needs a database. `export.check_parts` is given the data
/// object and gives, for each part it knows (edits, journal, doses and the rest), a list of what that part's table keeps,
/// with `prepLeft` counting what is left out; it refuses in words. The read only checks with it. `one_import.join` is
/// given the same object and changes it in place: where lab days of one date came from more than one import they are made
/// one, and what named the others (details, looks, links) names that one.
pub type PartsCheck = fn(data: &mut Value, a: &Ask, b: &mut Budget) -> Result<(), Stop>;

/// What an importer is told beside the files. The registry makes the picked importer's from the caller's.
#[derive(Clone)]
pub struct Ask {
    pub edition: Edition,
    pub columns: Columns,
    pub header_rows: BTreeMap<Rel, HeaderRow>,
    pub dates: BTreeMap<Rel, Answers>,
    /// How the person writes dates, where set
    pub prefer: Option<DayMonth>,
    pub saved: Vec<SavedLayout>,
    pub names: LabNames,
    /// The time the read is made, as the person's clock has it, with their offset: no importer reads a clock
    pub now: DateTime,
    /// Cycle records are read too
    pub cycle: bool,
    /// The payments chosen, where a choice was made
    pub choose: Option<Choice>,
    /// The profile's own payee words, offered after the care words
    pub hints: Vec<String>,
    pub money_out: Option<MoneyOut>,
    pub account_key: Option<AccountKey>,
    /// A scanned document's words, page by page, for the importer that reads a scan
    pub scan: Option<Scan>,
    /// Columns chosen for a claims or payments spreadsheet, by the field's name there
    pub named: Vec<(String, Column)>,
    /// What a source is called by: a portal's organisation or a claims file's insurer. None: the importer's own, which
    /// for MyChart is the name its visit records give. "": no name, to MyChart; the other importers take it as None.
    pub org: Option<String>,
    /// The tag a portal's records are marked with. None: the organisation's name; "" as for `org`.
    pub tag: Option<String>,
    /// Without one, the parts of an export of Sanguity's own are named as not checked
    pub parts: Option<PartsCheck>,
}

impl Ask {
    /// Nothing chosen, nothing remembered, and the built-in lab names, at the time `now`
    pub fn new(edition: Edition, now: DateTime) -> Ask {
        Ask {
            edition,
            columns: Columns::Known,
            header_rows: BTreeMap::new(),
            dates: BTreeMap::new(),
            prefer: None,
            saved: Vec::new(),
            names: LabNames::built_in(),
            now,
            cycle: false,
            choose: None,
            hints: Vec::new(),
            money_out: None,
            account_key: None,
            scan: None,
            named: Vec::new(),
            org: None,
            tag: None,
            parts: None,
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
    /// What of a file is left out, said once for each kind on a phone; `what` is what each is called in the file
    LeftOut {
        text: String,
        what: Vec<String>,
    },
}

/// The kind alone: the text may quote a file
impl fmt::Debug for Warning {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Warning::Plain(_) => "Plain",
            Warning::Check(_) => "Check",
            Warning::NotRead { .. } => "NotRead",
            Warning::LeftOut { .. } => "LeftOut",
        })
    }
}

/// What an importer noted of an upload as it read it
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Notes {
    /// Dates a file gives that aren't on the calendar
    pub impossible: Vec<String>,
    /// Whose records the files say they are
    pub whose: Vec<Person>,
    /// Files a warning says weren't read, with its words, None where one warning says it of several
    pub told: Vec<(Rel, Option<String>)>,
    /// Files around those read that hold nothing the importer reads
    pub passed_over: BTreeSet<Rel>,
    /// Files that may be one a record names
    pub unsure: BTreeSet<Rel>,
}

/// Counts, no text
impl fmt::Debug for Notes {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Notes")
            .field("impossible", &self.impossible.len())
            .field("whose", &self.whose.len())
            .field("told", &self.told.len())
            .field("passed_over", &self.passed_over.len())
            .field("unsure", &self.unsure.len())
            .finish()
    }
}

/// A record its source takes back: entered in error, cancelled or withdrawn
#[derive(Clone, PartialEq, Eq)]
pub struct Withdrawn {
    pub key: String,
    pub server: Option<String>,
    pub at: Option<String>,
    /// The record's names
    pub what: Vec<String>,
}

impl fmt::Debug for Withdrawn {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Withdrawn")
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
    pub notes: Notes,
    pub choices: Option<Offered>,
    pub choice: Option<Applied>,
    pub signs: Option<Signs>,
    /// ECG recordings' samples, apart from the data
    pub waves: Vec<Wave>,
    pub scan: Option<Scan>,
    pub withdrawn: Vec<Withdrawn>,
}

impl Default for Read {
    fn default() -> Read {
        Read {
            data: Data::Value(Value::Null),
            warnings: Vec::new(),
            dates: Vec::new(),
            took: Vec::new(),
            notes: Notes::default(),
            choices: None,
            choice: None,
            signs: None,
            waves: Vec::new(),
            scan: None,
            withdrawn: Vec::new(),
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
            .field("notes", &self.notes)
            .field("choices", &self.choices)
            .field("choice", &self.choice)
            .field("signs", &self.signs)
            .field("waves", &self.waves.len())
            .field("scan", &self.scan)
            .field("withdrawn", &self.withdrawn.len())
            .finish_non_exhaustive()
    }
}

/// How sure an importer is that the upload is its own, from 0 to 1
pub type Detect = fn(&Files, &Ask, &mut Budget) -> Result<f64, Stop>;
pub type Parse = fn(&Files, &Ask, &mut Budget) -> Result<Read, Stop>;
pub type Reads = fn(&Files, &Ask, &mut Budget) -> Result<Vec<Rel>, Stop>;
pub type Refuses = fn(&Files, &Ask, &mut Budget) -> Result<Option<Refusal>, Stop>;
pub type Own = fn(&Files, &Ask, &mut Budget) -> Result<bool, Stop>;
/// Each export in an upload: its folder ("" or "x/y/") and its files
pub type Exports = Vec<(Rel, Vec<Rel>)>;
pub type Exporting = fn(&Files, &Ask, &mut Budget) -> Result<Exports, Stop>;

/// What an importer is asked for and gives beyond the others
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Flags {
    pub reads_cycle: bool,
    /// Its dates can read two ways, and the review asks
    pub asks_dates: bool,
    /// The review can say which sign is money paid out
    pub money_out: bool,
    /// Its rows are chosen from; the name its remembered choice is kept under
    pub chooses: Option<&'static str>,
    /// A first read with no choice keeps every row
    pub all_first: bool,
    pub account_lookups: bool,
    /// The parts of a choice that are remembered, None for all
    pub remembers: Option<&'static [&'static str]>,
    pub reads_scan: bool,
    /// Its records say which of an export's imports each came from
    pub imports: bool,
}

impl Flags {
    pub const NONE: Flags = Flags {
        reads_cycle: false,
        asks_dates: false,
        money_out: false,
        chooses: None,
        all_first: false,
        account_lookups: false,
        remembers: None,
        reads_scan: false,
        imports: false,
    };
}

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
    /// Whether the upload holds an export of its own, which wins a tie
    /// (0.4.2 answers with the export's files: for the one importer that has this they are what `reads` gives)
    pub own: Option<Own>,
    pub exports: Option<Exporting>,
    pub flags: Flags,
    /// The parts its records may hold beside events, details, labs and costs, None for any
    pub brings: Option<&'static [&'static str]>,
    /// The kinds of its events, None for any
    pub kinds: Option<&'static [&'static str]>,
}

/// In the order of their names, which is how ties go
pub const IMPORTERS: &[Importer] = &[
    apple::IMPORTER,
    claims::bcbs::IMPORTER,
    carespace::IMPORTER,
    ccda::IMPORTER,
    claims::csv::IMPORTER,
    csv::IMPORTER,
    epic::IMPORTER,
    fhir::IMPORTER,
    payments::csv::IMPORTER,
    payments::firefly::IMPORTER,
    payments::ofx::IMPORTER,
    payments::qif::IMPORTER,
    pdf_labs::IMPORTER,
    own::IMPORTER,
    scan::IMPORTER,
    claims::uhc::IMPORTER,
];
