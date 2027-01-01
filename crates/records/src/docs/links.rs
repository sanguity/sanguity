//! Links between documents and records, as `server/doccat.py` has them: those Sanguity makes are worked out, and a
//! person's are rows, each found by a keyed hash of the record's reference

use super::list::Links;
use crate::error::LogicError;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;
use indexmap::IndexMap;
use pycompat::json::Value;
use vault::lookup::SourceKeys;

/// The kinds of record Sanguity keeps itself that a document links to
pub const REC_TYPES: [&str; 7] = [
    "bill", "plan", "followup", "request", "med", "journal", "appeal",
];

pub const LINKS_MOST: usize = 200;

pub const PROFILE_LINKS_MOST: usize = 20_000;

/// A reference's canonical JSON: keys sorted, no spaces, letters as they are. A stored link is found by its hash, so
/// another text would lose it.
pub fn canon(_reference: &Value) -> String {
    Default::default()
}

/// The keyed hash a link's record is found by
pub fn rec_hash(_keys: &SourceKeys, _reference: &Value) -> String {
    Default::default()
}

/// The reference of the event with this key
pub fn event_reference(_key: &str) -> Value {
    Value::Null
}

/// The reference of a record Sanguity keeps itself
pub fn own_reference(_kind: &str, _id: &Value) -> Value {
    Value::Null
}

/// What the catalogue leaves besides the records
#[derive(Default)]
pub struct Filed {
    /// The key each stored document's row and links are kept under
    pub keys: IndexMap<Box<str>, String>,
    /// The hashes of the links Sanguity makes to each document, those a person hid included
    pub made: IndexMap<Box<str>, Vec<Box<str>>>,
    pub links: Links,
    /// The records whose "doc" is without the note, which was left off where it is repeated past what may be copied
    pub left_off: Vec<i64>,
}

/// Marks each link to a record Sanguity keeps itself "gone" where the records put together no longer hold it
pub fn settle(_records: &Records, _links: &mut Links) {}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docLinks
pub fn for_export(_rows: &Rows) -> Vec<Map> {
    Default::default()
}

/// One entry of an export's docLinks, checked
pub fn from_export(_entry: &Value) -> Result<Map, LogicError> {
    Ok(Default::default())
}
