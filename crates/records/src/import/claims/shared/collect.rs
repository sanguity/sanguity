//! The claims of a read: rows found in several files counted once, source keys, and the events, details and costs made
//! of them

use std::collections::BTreeSet;

use pycompat::json::Value;

use crate::import::{Budget, Stop, Warning};

/// What a claim's row says, as far as counting it once goes
pub struct Row {
    /// The day, or the instant
    pub t: String,
    pub status: Value,
    pub billed: Option<f64>,
    pub paid: Option<f64>,
    pub owe: Option<f64>,
    /// What tells the lines of one claim apart, "" where the file says nothing
    pub desc: String,
    pub code: String,
    /// The file says apart that the claim was denied
    pub denied: bool,
    /// The row's values written as Python writes a list of them: of files that tie, the greater is kept. Of a CSV
    /// export's row this is the whole row, with what it `was`.
    pub written: String,
}

/// A Costs row
pub struct Cost<'a> {
    pub id: i64,
    pub date: &'a str,
    pub insurer: &'a str,
    pub billed: Option<f64>,
    pub paid: Option<f64>,
    pub owe: Option<f64>,
    pub status: &'a Value,
    pub kind: &'a str,
    pub category: &'a str,
    pub provider: &'a str,
    pub title: &'a Value,
    /// The part toward the deductible, where the file gives one
    pub ded: Option<f64>,
}

/// An event and its detail
pub struct Entry<'a> {
    pub t: String,
    pub kind: &'a str,
    pub title: Value,
    pub sub: String,
    pub detail: Vec<(&'static str, Value)>,
    pub key: String,
    /// When it ends, where later than `t`
    pub end: Option<String>,
    /// More of the event; a null, an empty text and an empty list are left out
    pub extra: Vec<(&'static str, Value)>,
}

/// The note that voided claims are counted as $0
pub fn voided_as_zero(_n: u64) -> Warning {
    Warning::Plain(String::new())
}

/// The note on amounts too large to be one
pub fn too_large_left_out(_n: u64) -> Warning {
    Warning::Plain(String::new())
}

/// The warning for currencies that aren't dollars
pub fn currency_said(_codes: &BTreeSet<String>) -> Option<Warning> {
    None
}

/// Collects the events, details and costs of a read's claims
#[derive(Default)]
pub struct Claims {
    /// Claims and rows left out as listed twice, claims counted as $0, and amounts that couldn't be read
    pub repeated: u64,
    pub voided: u64,
    pub unread: u64,
    pub warnings: Vec<Warning>,
    name: &'static str,
}

impl Claims {
    /// `unit`: what one row of a claim number's is called, and several
    pub fn new(_name: &'static str, _unit: (&'static str, &'static str)) -> Claims {
        Claims::default()
    }

    /// The importer whose claims these are
    pub fn name(&self) -> &'static str {
        self.name
    }

    /// Every (file, row) of the upload, before [`Claims::settled`] is asked of one claim number's
    pub fn over(&mut self, _rows: &[(&str, &Row)]) {}

    /// Whether a row counts as $0
    pub fn dead(
        &self,
        _status: &Value,
        _day: &str,
        _billed: Option<f64>,
        _owe: Option<f64>,
    ) -> bool {
        false
    }

    /// Which rows of one claim number count, of those of every file of an upload, in the order given. `whole`: a row is a
    /// whole claim, told by its day; else a line is a day, words, code and amount billed. No file's name nor the order
    /// of the rows matters, but between files that say the same:
    ///
    /// 1. A line several files give at one stage counts once: the rows of one file, first one that has it voided and live
    ///    again, then by how often it has the line, how late its claims go, and the higher share.
    /// 2. A voided row takes out the one another file has it as before, and a pending row gives way to its line's decided
    ///    or voided one.
    /// 3. A voided row beside others that count is left out; alone it is kept, for the caller to count as $0.
    pub fn settled(
        &mut self,
        _came: &[(&str, &Row)],
        _whole: bool,
        _b: &mut Budget,
    ) -> Result<Vec<usize>, Stop> {
        Ok(Vec::new())
    }

    /// Which of an insurer's own claims count, by (file, claim number, row) of each, in the order given
    pub fn latest(
        &mut self,
        _came: &[(&str, String, Row)],
        _b: &mut Budget,
    ) -> Result<Vec<usize>, Stop> {
        Ok(Vec::new())
    }

    /// The first candidate key not used yet; none, and counted, where every one is taken
    pub fn key(&mut self, _candidates: &[Option<String>]) -> Option<String> {
        None
    }

    /// An event with its detail, and its id. The detail is given the day, provider and facility a visit would be found
    /// by.
    pub fn add(&mut self, _entry: Entry<'_>, _b: &mut Budget) -> Result<i64, Stop> {
        Ok(0)
    }

    /// A Costs row
    pub fn cost(&mut self, _cost: Cost<'_>, _b: &mut Budget) -> Result<(), Stop> {
        Ok(())
    }

    /// Whether no claim was added
    pub fn is_empty(&self) -> bool {
        true
    }

    /// What was left out or couldn't be settled, and the claims counted as $0, as warnings
    pub fn left_out(&self) -> Vec<Warning> {
        Vec::new()
    }

    /// The data, its events by time, and every warning. `no_date` claims had no service date.
    pub fn result(self, _no_date: u64) -> (Value, Vec<Warning>) {
        (Value::Null, self.warnings)
    }
}
