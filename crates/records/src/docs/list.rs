//! The documents list, as `server/documents.py` makes it of the records: each stored file a record's details link to,
//! with the title, date and Kind it is shown with, and a download's name

use crate::Edition;
use crate::snapshot::ctx::Attached;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::{EventBody, Rows};
use indexmap::IndexMap;
use pycompat::json::Value;
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// A document's Kind and what it is called
pub const KINDS: [(&str, &str); 12] = [
    ("letter", "Letter"),
    ("report", "Report"),
    ("imaging", "Imaging"),
    ("lab", "Lab report"),
    ("referral", "Referral"),
    ("rx", "Prescription"),
    ("bill", "Bill or statement"),
    ("insurance", "Insurance"),
    ("appeal", "Appeal"),
    ("form", "Form or consent"),
    ("key", "Key document"),
    ("other", "Other"),
];

/// `KINDS` names this one
pub fn kind_named(_kind: &str) -> Option<&'static str> {
    Default::default()
}

/// The types of file whose text is read
pub const TYPES: [&str; 9] = [
    "pdf", "png", "jpg", "jpeg", "gif", "tif", "tiff", "webp", "bmp",
];

/// A document of the records
#[derive(Clone)]
pub struct Doc {
    /// The records linking to it, ascending
    pub events: Vec<i64>,
    pub title: Option<Box<str>>,
    /// `YYYY-MM-DD`
    pub t: Option<Box<str>>,
    pub kind: &'static str,
}

/// A link between a document and a record, as the list shows it
#[derive(Clone)]
pub struct Link {
    /// What the record's reference is found by
    pub hash: Box<str>,
    /// "event", or the kind of a record Sanguity keeps itself
    pub kind: Box<str>,
    /// The event as the page knows it, or the record's own id
    pub id: Option<Value>,
    /// Sanguity made it
    pub import: bool,
    pub gone: bool,
    /// An event hidden on the Timeline
    pub hidden: bool,
}

impl Link {
    pub fn write(&self) -> Map {
        Default::default()
    }
}

/// Each document's links, by its id
pub type Links = IndexMap<Box<str>, Vec<Link>>;

/// The Kind a document takes from the record that names it. `bills`: the records a bill or a payment's receipt points
/// at. `doc_type`: the type its source gave it.
pub fn default_kind(
    _event: &Event,
    _bills: &BTreeSet<i64>,
    _doc_type: Option<&str>,
) -> &'static str {
    Default::default()
}

/// The records a bill or a payment's receipt on Costs points at
pub fn bills(_records: &Records) -> BTreeSet<i64> {
    Default::default()
}

/// The documents of the records put together, by their ids, in the order the details first name them
pub fn listed(_records: &Records) -> IndexMap<Box<str>, Doc> {
    Default::default()
}

/// The records linking to any of `docs`, in order
pub fn events_of<'a>(
    _listed: &IndexMap<Box<str>, Doc>,
    _docs: impl IntoIterator<Item = &'a str>,
) -> Vec<i64> {
    Default::default()
}

// ---------------------------------------------------------------- what can be deleted on its own

/// The imports typed in whose first record is a document or a letter, and which brought none of the lists a typed save
/// may: that record, by its import. Worked out while the events' bodies are here.
pub fn typed_alone(_rows: &Rows, _bodies: &[EventBody]) -> BTreeMap<i64, i64> {
    Default::default()
}

/// Of each listed document, "ok" where it can be deleted on its own, else why not: "bill", "linked" (a record of
/// another import links it too) or "import". `typed`: [`typed_alone`]'s.
pub fn why_not<'a>(
    _rows: &Rows,
    _listed: &'a IndexMap<Box<str>, Doc>,
    _bills: &BTreeSet<i64>,
    _typed: &BTreeMap<i64, i64>,
    _files: &dyn Attached,
) -> HashMap<&'a str, &'static str> {
    Default::default()
}

// ---------------------------------------------------------------- the list as it is served

/// What reads documents' text here
#[derive(Clone, Copy)]
pub struct Reads {
    pub edition: Edition,
    /// There is something to read text with
    pub available: bool,
}

impl Reads {
    /// What a document's text is, from its file's type and the state and starts of its reading: "not_read",
    /// "waiting", "off", or the state kept
    pub fn text_state<'a>(
        self,
        _ext: &str,
        _state: Option<&'a str>,
        _tries: Option<i64>,
    ) -> &'a str {
        Default::default()
    }
}

/// What the list needs besides the documents themselves
pub struct Listing<'a> {
    pub records: &'a Records,
    pub listed: &'a IndexMap<Box<str>, Doc>,
    pub links: &'a Links,
    /// [`why_not`]'s
    pub why: &'a HashMap<&'a str, &'static str>,
    pub reads: Reads,
    /// The size of the file at a stored path, unsealed; None where it can't be read
    pub size: &'a dyn Fn(&str) -> Option<u64>,
}

/// The documents list of `GET …/documents`: newest first, then by id
pub fn listing(_rows: &Rows, _of: &Listing<'_>) -> Vec<Map> {
    Default::default()
}

// ---------------------------------------------------------------- words and names

/// `text` with its letters' accents off, however they are stored, as `documents.unaccented`
pub fn unaccented(_text: &str) -> Cow<'_, str> {
    Cow::Borrowed("")
}

/// A download's file name: `YYYY-MM-DD <title>.<ext>`, safe in any file system and in a header
pub fn file_name(_title: Option<&str>, _day: Option<&str>, _ext: Option<&str>) -> String {
    Default::default()
}

/// The Content-Disposition header downloading a file as `name`
pub fn disposition(_name: &str) -> String {
    Default::default()
}
