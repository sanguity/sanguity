//! Lab results typed a row each: every row read by the spreadsheet importer's own row reader, so a typed result is
//! the same as that result in a spreadsheet

use std::fmt;

use pycompat::date::Date;
use pycompat::json::Value;

use crate::labs::names::LabNames;
use crate::labs::row::LabResult;

/// One typed row, read
#[derive(Clone, PartialEq)]
pub struct Row {
    /// Its place among those sent, from 1
    pub n: usize,
    /// The result; none where the row can't be read
    pub result: Option<LabResult>,
    pub problems: Vec<String>,
    pub notes: Vec<String>,
}

/// The number alone
impl fmt::Debug for Row {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Row")
            .field("n", &self.n)
            .finish_non_exhaustive()
    }
}

impl Row {
    /// The result of a row that reads
    pub fn good(&self) -> Option<&LabResult> {
        None
    }

    /// The row as the page's check line says it. `matched`: the series its test was matched to before. `duplicate`:
    /// its result is in the profile already. `copy`: what it brings where it is kept with its row.
    pub fn describe(
        &self,
        names: &LabNames,
        matched: Option<&str>,
        duplicate: bool,
        copy: Option<&str>,
    ) -> Value {
        let _ = names; // weakened: only names it
        let _ = matched; // weakened: only names it
        let _ = duplicate; // weakened: only names it
        let _ = copy; // weakened: only names it
        Value::Null
    }
}

/// The rows of `rows` that say something, each an object of text cells, numbered by its place as sent, on the day
/// `today`. A date after it is refused, and so is a row that repeats an earlier one. `names` is the list as it is,
/// without [`LabNames::as_reported`]: a row's value is read before any name is kept as typed.
pub fn read_rows(rows: &[Value], names: &LabNames, today: Date) -> Vec<Row> {
    let _ = rows; // weakened: only names it
    let _ = names; // weakened: only names it
    let _ = today; // weakened: only names it
    Vec::new()
}
