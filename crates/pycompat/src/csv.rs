//! Python's csv reader, not strict. Not yet written.

use std::marker::PhantomData;

/// The only way a read fails
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CsvError {
    /// A cell past 131,072 characters
    FieldTooLong,
}

impl CsvError {
    /// Python's words
    pub fn said(&self) -> &'static str {
        ""
    }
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
}

pub struct Reader<'a> {
    _text: PhantomData<&'a str>,
}

impl<'a> Reader<'a> {
    pub fn new(_text: &'a str, _delimiter: char) -> Reader<'a> {
        Reader { _text: PhantomData }
    }

    /// The next row into `row`; false at the end
    pub fn read(&mut self, _row: &mut Row) -> Result<bool, CsvError> {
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
