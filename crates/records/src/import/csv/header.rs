//! The row of column names, and the table under it. Not yet written.

use std::marker::PhantomData;

use indexmap::IndexMap;

use crate::import::{Budget, ColumnMap, Field, Files, HeaderRow, Rel, Stop};

/// How many rows are looked through for the header
pub const HEADER_SCAN: usize = 10;

/// The column each field was found in, from 0, in the order found: the header's columns from the left, then what a choice
/// adds. Where two fields have one column, the first is the one it is read as.
pub type Fields = IndexMap<Field, usize>;

/// The known spellings of each field's header, in order (0.4.2's `_LOOKUP`)
pub const SPELLINGS: &[(&str, Field)] = &[];

/// The field a header names (0.4.2's `_field`)
pub fn field(_header: &str) -> Option<Field> {
    None
}

/// Whether a row names the columns again
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Again {
    No,
    Yes,
    /// In another order: a second table
    Moved,
}

/// The header of one table, evened out once for all its rows
pub struct Named<'a>(PhantomData<&'a Fields>);

impl<'a> Named<'a> {
    pub fn new(_header: &[String], _columns: &'a Fields) -> Named<'a> {
        Named(PhantomData)
    }

    /// What a row is, from its cells
    pub fn again<'c>(&self, _cells: impl Iterator<Item = &'c str> + Clone) -> Again {
        Again::No
    }
}

/// What a row is, beside the header (0.4.2's `_names_again`)
pub fn names_again(_cells: &[&str], _header: &[String], _columns: &Fields) -> Again {
    Again::No
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Header {
    /// Its line, from 0, and the line after it
    pub line: usize,
    pub end: usize,
    pub delimiter: char,
    pub cells: Vec<String>,
    pub columns: Fields,
    /// Only the file's first row, as no row above the results holds column names
    pub unnamed: bool,
}

/// The rows under the header: one text, cell ends, and each row's line
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Rows {
    _text: String,
}

impl Rows {
    pub fn len(&self) -> usize {
        0
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// A row's line number, from 1
    pub fn line(&self, _row: usize) -> Option<usize> {
        None
    }

    /// How many cells a row has
    pub fn cells(&self, _row: usize) -> usize {
        0
    }

    pub fn cell(&self, _row: usize, _i: usize) -> Option<&str> {
        None
    }
}

#[derive(Clone, PartialEq, Eq)]
pub struct Table {
    pub header: Header,
    /// The columns read: the header's, and those chosen
    pub columns: Fields,
    /// Lines above the header that are said to be unread, from 1
    pub above: Vec<usize>,
    /// Lines read inside a quote mark left open
    pub inside: Vec<usize>,
    pub rows: Rows,
}

/// The upload's spreadsheets, by path
pub fn candidates(_f: &Files) -> Vec<Rel> {
    Vec::new()
}

/// The delimiter of a header line
pub fn delimiter(_line: &str) -> char {
    ','
}

/// A header as it is compared with the known spellings
pub fn norm(_header: &str) -> String {
    String::new()
}

/// A header without its notes in brackets
pub fn bare_header(_header: &str) -> String {
    String::new()
}

pub fn header(_text: &str, _b: &mut Budget) -> Result<Option<Header>, Stop> {
    Ok(None)
}

/// A header row's cells as a matched layout keeps them
pub fn lookup_headers(_cells: &[String]) -> Vec<String> {
    Vec::new()
}

/// Whether a remembered layout's header row is exactly this one
pub fn same_headers(_a: &[String], _b: &[String]) -> bool {
    false
}

/// The table under the header. `columns`: those chosen for this file. `exact`: the choice was made for this file by
/// name, so no other column of it is read; else it is laid over the known names.
pub fn table(
    _rel: &Rel,
    _text: &str,
    _columns: Option<&ColumnMap>,
    _exact: bool,
    _at: Option<&HeaderRow>,
    _b: &mut Budget,
) -> Result<Table, Stop> {
    Err(Stop::Unreadable)
}
