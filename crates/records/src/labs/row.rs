//! One row read as a result. It knows nothing of files. Not yet written.

use super::dates::Order;
use super::names::LabNames;
use super::number::{Comparator, DecimalComma, Number};
use super::ranges::Edge;
use crate::import::Field;
use crate::import::csv::warnings::Kept;

/// A row's cells by field, each trimmed, "" for none
#[derive(Clone, Copy, Default)]
pub struct RowIn<'a> {
    pub date: &'a str,
    pub time: &'a str,
    pub test: &'a str,
    pub value: &'a str,
    pub unit: &'a str,
    pub range: &'a str,
    pub low: &'a str,
    pub high: &'a str,
    pub flag: &'a str,
    pub panel: &'a str,
    pub lab: &'a str,
    pub loinc: &'a str,
}

impl<'a> RowIn<'a> {
    pub fn get(&self, f: Field) -> &'a str {
        match f {
            Field::Date => self.date,
            Field::Time => self.time,
            Field::Test => self.test,
            Field::Value => self.value,
            Field::Unit => self.unit,
            Field::Range => self.range,
            Field::Low => self.low,
            Field::High => self.high,
            Field::Flag => self.flag,
            Field::Panel => self.panel,
            Field::Lab => self.lab,
            Field::Loinc => self.loinc,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct LabResult {
    /// When, as stored
    pub t: String,
    pub test: String,
    /// The number, where the value is one
    pub x: Option<Number>,
    pub cmp: Comparator,
    pub reported: String,
    pub unit: String,
    /// The range as printed
    pub range: String,
    pub lo: Option<Number>,
    pub hi: Option<Number>,
    pub edge: Edge,
    pub flag: String,
    pub kept: String,
    pub panel: String,
    pub lab: String,
    pub loinc: String,
    /// What was kept as written, to be said
    pub unread: Vec<(Kept, String)>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SkipWhy {
    NoTest,
    NoDate,
    DateUnread,
    NoValue,
}

#[derive(Clone, PartialEq, Eq)]
pub struct Skipped {
    pub why: SkipWhy,
    /// What the warning adds after the row's place; it may quote the row
    pub note: String,
}

/// A cell as a warning quotes it, cut where long (0.4.2's `_said`)
pub fn cell_said(_text: &str) -> String {
    String::new()
}

/// Whether a text is shaped as a unit after a number (0.4.2's `_UNIT_RE`); public for its test
#[doc(hidden)]
pub fn unit_shaped(_s: &str) -> bool {
    false
}

/// The flag a text ends in (0.4.2's `_TRAILING_FLAG`); public for its test
#[doc(hidden)]
pub fn trailing_flag(_rest: &str) -> Option<&str> {
    None
}

/// `bounds`: the file has a low or a high column
pub fn read_row(
    _r: &RowIn,
    _c: DecimalComma,
    _o: &Order,
    _bounds: bool,
    _n: &LabNames,
) -> Result<LabResult, Skipped> {
    Err(Skipped {
        why: SkipWhy::NoTest,
        note: String::new(),
    })
}

/// The numbers of a row as printed: its cells' (value and limits) and its range's (0.4.2's `_printed_numbers`)
pub fn printed_numbers(
    _cells: &[&str],
    _printed: &str,
    _unit: &str,
    _test: &str,
    _n: &LabNames,
) -> Vec<String> {
    Vec::new()
}

/// What a comma is in a file of tabs or semicolons, from all its numbers
pub fn writes_decimal_commas<'a>(
    _rows: impl Iterator<Item = RowIn<'a>>,
    _n: &LabNames,
) -> DecimalComma {
    DecimalComma::Unknown
}

/// What a comma is in a file of commas, from its quoted values
pub fn quoted_decimal_commas<'a>(_values: impl Iterator<Item = &'a str>) -> DecimalComma {
    DecimalComma::Unknown
}
