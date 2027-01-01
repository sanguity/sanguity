//! A document loaded: its tree, whose it is and what is not read

use std::collections::HashMap;

use indexmap::IndexMap;

use crate::import::people::Person;
use crate::import::{Ask, Budget, Rel, Stop};
use crate::read::xml::{Element, Tree};

/// A kind of section this importer reads
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Section {
    Results,
    Vitals,
    Meds,
    Problems,
    Allergies,
    Encounters,
    Immunizations,
    Family,
}

impl Section {
    pub const ALL: [Section; 8] = [
        Section::Results,
        Section::Vitals,
        Section::Meds,
        Section::Problems,
        Section::Allergies,
        Section::Encounters,
        Section::Immunizations,
        Section::Family,
    ];
}

/// Whether an element is HL7's of that name
pub(in crate::import) fn named(_el: Element, _name: &str) -> bool {
    false
}

/// Its children of that name
pub(in crate::import) fn kids<'a>(
    _el: Element<'a>,
    _name: &'static str,
) -> impl Iterator<Item = Element<'a>> {
    std::iter::empty()
}

/// The first element the path of names leads to, in the document's order
pub(in crate::import) fn first<'a>(_el: Element<'a>, _path: &[&str]) -> Option<Element<'a>> {
    None
}

/// [`first`] of an element there may not be
pub(in crate::import) fn under<'a>(
    _el: Option<Element<'a>>,
    _path: &[&str],
) -> Option<Element<'a>> {
    None
}

/// All the words inside an element, its spaces collapsed. An element inside another is read again for each that is
/// put into words, so what is looked at is counted in `b` every time.
pub(in crate::import) fn words(_el: Element, _b: &mut Budget) -> Result<String, Stop> {
    Ok(String::new())
}

/// The value of an attribute that says something
pub(in crate::import) fn said<'a>(_el: Option<Element<'a>>, _name: &str) -> Option<&'a str> {
    None
}

/// [`super::time`], noting a day that isn't on the calendar
pub(super) fn time_noted(_value: &str, _seen: &mut Vec<String>) -> Option<String> {
    None
}

/// The time of an element's effectiveTime
pub(in crate::import) fn when(
    _el: Element,
    _which: &'static str,
    _seen: &mut Vec<String>,
) -> Option<String> {
    None
}

/// The source key of an entry, from its first id that names something
pub(in crate::import) fn id_key(_el: Element) -> Option<String> {
    None
}

/// One document loaded
pub struct Doc {
    pub tree: Tree,
    pub rel: Rel,
    /// The organisation it is from, "" where it names none
    pub org: String,
    /// Whose records it says it holds
    pub whose: Option<Person>,
}

impl Doc {
    /// What its records say they are from
    pub fn src(&self) -> &str {
        ""
    }

    pub fn page(&self) -> Option<Page<'_>> {
        None
    }
}

/// A document as it is read: its element, and the narrative its entries refer to
pub struct Page<'a> {
    pub doc: &'a Doc,
    pub root: Element<'a>,
    /// The elements with an ID, by it
    pub ids: HashMap<&'a str, Element<'a>>,
}

impl<'a> Page<'a> {
    /// The words of an element, following its reference into the narrative where it has one
    pub fn text(&self, _el: Option<Element<'a>>, _b: &mut Budget) -> Result<String, Stop> {
        Ok(String::new())
    }

    /// The name of a coded element: its displayName, original text, or a translation's displayName
    pub fn name(&self, _code: Option<Element<'a>>, _b: &mut Budget) -> Result<String, Stop> {
        Ok(String::new())
    }

    /// The document's sections of that kind
    pub fn sections(&self, _kind: Section) -> impl Iterator<Item = Element<'a>> {
        std::iter::empty()
    }
}

/// How much of a file is looked at to tell what it is
pub(in crate::import) const HEAD_BYTES: u64 = 8192;

/// How sure the start of a file makes it a C-CDA
pub(in crate::import) fn score(_head: &[u8]) -> f64 {
    0.0
}

/// One document of at most 25 MB, or why it isn't read. Its tree stays held in `b`: [`Tree::held`] is to be released
/// when the document is done with.
pub fn load(_rel: &Rel, _raw: &[u8], _a: &Ask, _b: &mut Budget) -> Result<Doc, Stop> {
    Err(Stop::Unreadable)
}

/// The organisation a document says it is from, read from its header alone: as far as its body's first component and
/// no more than a header's elements, in a budget of its own. "" where it names none or can't be read.
pub fn header_org(_raw: &[u8]) -> String {
    String::new()
}

/// The rows of a section's table, its heading's aside
pub(in crate::import) fn rows(_section: Element, _b: &mut Budget) -> Result<usize, Stop> {
    Ok(0)
}

/// The titles of the sections of other kinds than `read`, each with how many entries it has. One with nothing in it, or
/// that says it has no information, isn't listed, nor one with neither a title nor a name for its code.
pub fn unread_sections(
    _page: &Page,
    _read: &[Section],
    _b: &mut Budget,
) -> Result<IndexMap<String, usize>, Stop> {
    Ok(IndexMap::new())
}

/// Those sections in words: "Notes, Procedures (2 entries)"
pub fn sections_said(_unread: &IndexMap<String, usize>) -> String {
    String::new()
}
