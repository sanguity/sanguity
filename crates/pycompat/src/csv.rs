//! Python's csv reader, not strict. Not yet written.

use std::marker::PhantomData;

/// The ways Python's reading fails
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CsvError {
    /// A cell past 131,072 characters
    FieldTooLong,
    /// A carriage return outside quotes with more of its line after it
    NewlineInField,
}

impl CsvError {
    /// Python's words
    pub fn said(&self) -> &'static str {
        ""
    }
}

/// Why a row wasn't read. Only [`ReadError::Csv`] is Python's `csv.Error`: a caller that passes over one of those must
/// not pass over the others.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReadError {
    Csv(CsvError),
    /// The row has more cells than the caller allows
    TooManyCells,
    /// The row's cells are over 4 GiB of text
    RowTooLong,
}

/// One row's cells
#[derive(Clone, Default)]
pub struct Row {
    _cells: Vec<String>,
}

impl Row {
    pub fn len(&self) -> usize {
        0
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn get(&self, _i: usize) -> Option<&str> {
        None
    }

    pub fn iter(&self) -> impl Iterator<Item = &str> {
        std::iter::empty()
    }

    /// The bytes this row holds room for
    pub fn room(&self) -> usize {
        0
    }
}

pub struct Reader<'a> {
    _text: PhantomData<&'a str>,
}

impl<'a> Reader<'a> {
    pub fn new(_text: &'a str, _delimiter: char) -> Reader<'a> {
        Reader { _text: PhantomData }
    }

    /// The next row, of `most` cells at most, into `row`; false at the end
    pub fn read(&mut self, _row: &mut Row, _most: usize) -> Result<bool, ReadError> {
        Ok(false)
    }

    /// Lines read, those inside quotes too
    pub fn line(&self) -> usize {
        0
    }

    pub fn ended_in_quote(&self) -> bool {
        false
    }
}
