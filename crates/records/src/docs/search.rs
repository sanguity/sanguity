//! Searching documents' text, as `server/ocr.py` does: a document has a query where its text does, letters compared
//! without their case and accents, and any stretch of spaces and line breaks taken as one space

use super::held::Work;
use super::list::{Doc, Reads};
use crate::error::LogicError;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use indexmap::IndexMap;

/// The letters typed before documents are searched
pub const MIN_QUERY: usize = 3;

/// The width of a snippet
pub const WIDTH: usize = 120;

/// A document's text, as it was read
#[derive(Clone, Copy)]
pub struct Text<'a> {
    pub doc: &'a str,
    pub text: &'a str,
}

/// Each document of the profile whose text was found
pub fn texts(_rows: &Rows) -> Vec<Text<'_>> {
    Default::default()
}

/// A text as it is searched
pub fn flat(_text: &str) -> String {
    Default::default()
}

/// The documents whose text has `q`, all of it
pub fn found<'a>(
    _texts: &[Text<'a>],
    _q: &str,
    _work: &mut Work,
) -> Result<Vec<&'a str>, LogicError> {
    Ok(Default::default())
}

/// The words around `q`'s first match in `text`, `width` characters of them, "…" where it is cut
pub fn snippet(_text: &str, _q: &str, _width: usize) -> String {
    Default::default()
}

/// A document with some of a query's words
pub struct Hit {
    pub doc: Box<str>,
    /// Those of the query's words its text has
    pub words: Vec<String>,
    /// Around the query, or where its words aren't side by side around the longest of them
    pub snippet: String,
}

/// What the Documents page's search of the texts answers
#[derive(Default)]
pub struct Found {
    /// The records of the documents whose text has the whole query
    pub events: Vec<i64>,
    pub documents: Vec<Hit>,
}

/// Each of `q`'s words looked for on its own, in the documents a record on the page links to
pub fn words_found(
    _texts: &[Text<'_>],
    _listed: &IndexMap<Box<str>, Doc>,
    _q: &str,
    _work: &mut Work,
) -> Result<Found, LogicError> {
    Ok(Default::default())
}

/// Whether the text of one of the profile's documents is still to be read, so that a search may find more later
pub fn still_reading(_rows: &Rows, _reads: Reads) -> bool {
    Default::default()
}

/// What one document's text is, for its page; None when it isn't one of the profile's
pub fn text_of(_rows: &Rows, _doc: &str, _reads: Reads) -> Option<Map> {
    Default::default()
}
