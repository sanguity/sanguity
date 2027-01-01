//! Payments from QIF files (0.4.2's `payments_qif`): a field a line, its letter first, records ended by "^", and
//! sections started by header lines.
//!
//! An upload is read twice. A first read gives what rows can be chosen by and no payment; a read with a choice gives the
//! chosen rows' payments and nothing of the others. The files are gone over once, a line at a time, into records; then
//! each file's dates and decimal mark are settled and its records read.

use std::collections::{HashMap, HashSet};

use pycompat::json::Value;

use crate::import::csv::rows::Skipped;
use crate::import::csv::warnings::Warnings;
use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};
use crate::labs::dates::DayMonth;

use super::Keys;

// what the unit tests reach
#[cfg(test)]
use super::{ACCOUNT_MAX, Suggestions};
#[cfg(test)]
use crate::{import::Open, labs::row::block};

const NAME: &str = "payments-qif";

/// What a set or map takes for one key beside the key's own block
const SEEN_BYTES: usize = 64;

/// Why a QIF upload is refused
#[derive(Clone, PartialEq, Eq)]
pub enum QifRefusal {
    /// No file of the upload is a QIF file
    NoQif,
    /// The QIF files hold no record of a section that is read
    NoTransactions,
    /// The upload's records pass [`MAX_ROWS`] in this file
    TooManyTransactions {
        rel: Rel,
    },
    /// The upload's split lines pass their number in this file
    TooManySplitLines {
        rel: Rel,
    },
    TooManyCategories,
    /// A QIF file past the limit of a file's size
    TooBig {
        rel: Rel,
    },
    /// UTF-16 that can't be decoded
    NotText {
        rel: Rel,
    },
}

impl QifRefusal {
    /// The sentence a person reads
    pub fn said(&self) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        ""
    }
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "QIF",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("qif"),
        remembers: Some(&["categories", "words"]),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

/// 0.98 when any file of the upload is QIF, whatever its name
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// A category as QIF writes it, read
#[derive(Default)]
struct Category {
    /// Its levels between ":", "" for none
    name: String,
    /// "[Account]": money moved between one's own accounts
    transfer: bool,
}

/// A split record's part: its category, memo and amount
#[derive(Default)]
struct Part {
    category: Category,
    memo: String,
    amount: String,
}

#[derive(Default)]
struct Record {
    /// Its account's place among the upload's
    account: usize,
    date: String,
    total: String,
    other_total: String,
    payee: String,
    memo: String,
    number: String,
    category: Category,
    parts: Vec<Part>,
    /// It has more split lines than are kept
    over: bool,
}

/// What the upload's files have given so far
struct Upload {
    /// The names of the accounts named, the first for a section with none
    accounts: Vec<String>,
    /// How many records, and split lines
    records: usize,
    parts: usize,
}

impl Upload {
    fn new(_b: &mut Budget) -> Result<Upload, Stop> {
        Ok(Upload {
            accounts: Vec::new(),
            records: 0,
            parts: 0,
        })
    }
}

/// A record or split line past what an upload may hold
enum Full {
    Records,
    Parts,
}

/// The records of one file's text, in file order
fn records(
    _text: &str,
    _all: &mut Upload,
    _b: &mut Budget,
) -> Result<Result<Vec<Record>, Full>, Stop> {
    Ok(Ok(Vec::new()))
}

/// Every QIF file's records, by path, with the others said
fn load<'a>(
    _files: &'a Files,
    _all: &mut Upload,
    _warn: &mut Warnings,
    _b: &mut Budget,
) -> Result<Vec<(&'a Rel, Vec<Record>)>, Stop> {
    Ok(Vec::new())
}

/// A date that could be read either way: as written, its two numbers, year and separator
#[derive(Clone, Copy)]
struct Sample {
    a: u32,
    b: u32,
    year: u32,
    sep: char,
}

/// How an account is shown and kept
struct Label {
    /// Without what tells it from another of the same label
    base: String,
    shown: String,
    /// As the account is offered whole: a cut label may end in a space
    whole: String,
}

/// The labels given so far, one an account name, in the order the records name them
#[derive(Default)]
struct Labels {
    of: Vec<Label>,
    /// By the account's place among the upload's
    at: HashMap<usize, usize>,
    by_name: HashMap<String, usize>,
    used: HashMap<String, usize>,
}

impl Labels {
    /// The label of the upload's account at `account`, whose name is gone over the first time only
    fn label(&mut self, _account: usize, _name: &str, _b: &mut Budget) -> Result<usize, Stop> {
        Ok(0)
    }
}

/// A part of a split record, as read
struct Split {
    category: Category,
    memo: String,
    amount: Option<i128>,
}

/// A record read
struct Row {
    /// Its file's place among those read
    file: usize,
    /// Its place in its file, from 1
    n: usize,
    day: Option<String>,
    either: Option<Sample>,
    /// No transfer, and nothing of it warned of
    ok: bool,
    transfer: bool,
    /// An earlier file of the upload has it
    twice: bool,
    key: Option<String>,
    payee: String,
    memo: String,
    label: usize,
    /// The record's own total, money out below zero
    total: i128,
    category: String,
    parts: Vec<Split>,
}

/// What the reading of the records keeps from one file to the next
#[derive(Default)]
struct Reading<'a> {
    /// The upload's accounts
    accounts: &'a [String],
    /// How the dates question was answered
    answer: Option<DayMonth>,
    rows: Vec<Row>,
    labels: Labels,
    impossible: Vec<String>,
    /// The keys of the files read so far
    earlier: HashSet<String>,
    skipped: Skipped,
}

impl Reading<'_> {
    /// The records of the file at `file`, read and given back
    fn file(
        &mut self,
        _file: usize,
        _rel: &str,
        _records: Vec<Record>,
        _warn: &mut Warnings,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }
}

/// What a first read offers, whatever was chosen
fn offered(
    _rows: &[Row],
    _rels: &[&Rel],
    _labels: &Labels,
    _with_categories: bool,
    _hints: &[String],
    _b: &mut Budget,
) -> Result<Value, Stop> {
    Ok(Value::Null)
}

/// What the caller chose
struct Chosen<'a> {
    categories: HashSet<&'a str>,
    whole: HashSet<&'a str>,
    words: Vec<String>,
}

/// What a chosen row is paid as
struct Found<'a> {
    cents: i128,
    memo: String,
    category: &'a str,
}

impl Chosen<'_> {
    /// A row with a category: chosen by it, or with parts, the sum of those under a chosen category; a sum of nothing is
    /// no payment
    fn by_category<'r>(&self, _row: &'r Row, _b: &mut Budget) -> Result<Option<Found<'r>>, Stop> {
        Ok(None)
    }
}

/// A payment kept, with what it is put in order by
struct Paid {
    d: String,
    payee: String,
    amount: f64,
    row: Value,
}

/// A chosen row's payment, paid with its account as labelled; none where its amount is none
fn paid(
    _row: &Row,
    _d: &str,
    _account: &str,
    _found: Found,
    _keys: &mut Keys,
    _b: &mut Budget,
) -> Result<Option<Paid>, Stop> {
    Ok(None)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

#[cfg(test)]
#[path = "../../../tests/unit/payments_qif.rs"]
mod tests;
