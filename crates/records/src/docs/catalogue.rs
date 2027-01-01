//! Each document's catalogue entry, as `server/doccat.py` and `server/keydocs.py` have it: its Kind, From, tags, note,
//! where the paper is kept and whether it's filed, given to the records that hold the file

use super::held::Work;
use super::links::Filed;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::Rows;
use pycompat::json::Value;
use std::collections::{BTreeSet, HashMap, HashSet};

pub const MAX_TAGS: usize = 200;

/// The most tags on a document
pub const TAGS_MOST: usize = 50;

pub const FROM_MOST: usize = 200;

pub const NOTE_MOST: usize = 2000;

pub const NAME_MOST: usize = 60;

pub const COLOURS: i64 = 12;

/// The longest title suggested for a document
pub const TITLE_MOST: usize = 80;

/// A row's key in an export
pub const KEY_MAX: usize = 4000;

// ---------------------------------------------------------------- key documents

/// The legal kinds of a key document
pub const KEY_KINDS: [(&str, &str); 6] = [
    ("advance_directive", "Advance directive or living will"),
    ("poa", "Healthcare power of attorney"),
    ("polst", "POLST or MOLST"),
    ("dnr", "DNR order"),
    ("organ", "Organ donation"),
    ("other", "Other key document"),
];

/// The most key documents of a profile
pub const KEY_DOCS_MOST: usize = 100;

pub const KEPT_MOST: usize = 200;

/// The marks of the old setting `keyDocs`, cleaned
pub fn check_key_docs(_value: &Value) -> Result<Map, LogicError> {
    Ok(Default::default())
}

/// The emergency card's key documents: a line for each legal kind on file
pub fn on_card(_records: &Records) -> Vec<Map> {
    Default::default()
}

// ---------------------------------------------------------------- a catalogue's text

/// One line of text, whitespace folded
pub fn folded(_text: &str) -> String {
    Default::default()
}

/// A note: its line breaks kept as `\n`, each line's trailing spaces and the trailing blank lines trimmed
pub fn note(_text: &str) -> String {
    Default::default()
}

/// The body `was` with `change`'s fields made, checked: a field given as null or "" (or an empty list of tags) is taken
/// out
pub fn clean(_change: &Value, _tags: &HashSet<i64>, _was: Option<&Map>) -> Result<Map, LogicError> {
    Ok(Default::default())
}

// ---------------------------------------------------------------- the profile's tags

/// A tag of the profile
#[derive(Clone)]
pub struct Tag {
    pub id: i64,
    pub name: Box<str>,
    pub colour: i64,
}

impl Tag {
    pub fn write(&self) -> Map {
        Default::default()
    }
}

/// The profile's tags, by name, capitals ignored
pub fn tags(_rows: &Rows) -> Vec<Tag> {
    Default::default()
}

/// How many of the catalogue's rows hold each tag
pub fn tag_counts(_rows: &Rows) -> HashMap<i64, usize> {
    Default::default()
}

// ---------------------------------------------------------------- given to the records

/// What the corrections leave for the catalogue
#[derive(Clone, Copy)]
pub struct Left<'a> {
    /// The records holding a file as imported, with its address, where one of them is hidden or merged away
    pub files: &'a [(Event, String)],
    /// The keys of the events hidden by hand
    pub hidden_keys: &'a BTreeSet<String>,
}

/// Each record holding a file gets its document's "doc" (and "keyDoc" where it is a key document), the records get the
/// profile's tags and rules, and what comes back is each document's key and links
pub fn annotate(
    _records: &mut Records,
    _rows: &Rows,
    _left: Left<'_>,
    _ctx: &Ctx<'_>,
    _work: &mut Work,
) -> Result<Filed, LogicError> {
    Ok(Default::default())
}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docCatalog and docTags. `places`: each rule's place in the export's docRules.
pub fn for_export(_rows: &Rows, _places: &HashMap<i64, usize>) -> (Vec<Map>, Vec<Map>) {
    Default::default()
}

/// An export's row's "suggest", checked: false, or a date, a title and who it's from
pub fn suggest_from_export(_value: &Value) -> Result<Value, LogicError> {
    Ok(Value::Null)
}

/// One entry of an export's docCatalog, checked
pub fn from_export(_entry: &Value) -> Result<Map, LogicError> {
    Ok(Default::default())
}

/// One entry of an export's docTags, checked
pub fn tag_from_export(_entry: &Value) -> Result<Map, LogicError> {
    Ok(Default::default())
}
