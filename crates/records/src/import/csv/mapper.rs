//! Columns matched by hand, and remembered layouts. Not yet written.

use std::collections::BTreeMap;

use pycompat::json::Value;

use crate::import::{Budget, ColumnMap, Field, Files, HeaderRow, Rel, SavedLayout, Stop};

/// The column guessed to hold a field
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Guess {
    pub column: usize,
    pub field: Field,
    /// By a spelling close to a known one, not a known one
    pub guessed: bool,
}

/// One header row found, for its columns to be matched: files with the same row share it, under the first one's path
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sniffed {
    /// Each file with this row, and the row's line in it, from 0, in the order found
    pub files: Vec<(Rel, usize)>,
    /// The column names as shown, and as a layout keeps them
    pub headers: Vec<String>,
    pub lookup_headers: Vec<String>,
    pub samples: Vec<Vec<String>>,
    /// In the order guessed
    pub guesses: Vec<Guess>,
}

/// Why matched columns can't be kept
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ColumnsError {
    words: String,
}

impl ColumnsError {
    pub fn said(&self) -> &str {
        &self.words
    }
}

/// The header rows of an upload of unrecognised spreadsheets; `None` where columns can't be matched
pub fn sniff(_f: &Files, _b: &mut Budget) -> Result<Option<Vec<(Rel, Sniffed)>>, Stop> {
    Ok(None)
}

/// Each file's header row, as parse takes it
pub fn header_rows(_s: &[(Rel, Sniffed)]) -> BTreeMap<Rel, HeaderRow> {
    BTreeMap::new()
}

/// More different header rows than are matched at once
pub fn too_many(_s: &[(Rel, Sniffed)]) -> bool {
    false
}

/// The columns matched in a header row, checked
pub fn check_columns(_headers: &Value, _columns: &Value) -> Result<ColumnMap, ColumnsError> {
    Err(ColumnsError {
        words: String::new(),
    })
}

/// The remembered layout's id for each entry whose header row is exactly its own
pub fn match_saved(_s: &[(Rel, Sniffed)], _saved: &[SavedLayout]) -> BTreeMap<Rel, i64> {
    BTreeMap::new()
}
