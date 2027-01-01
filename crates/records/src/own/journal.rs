//! Notes, symptoms, side effects and moods, as `server/journal.py` lists them

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The most bytes of text that making one list copies again and again: a photo's kind and its spot's name for each
/// entry that names the photo, and the key that says which relative an entry is of
pub const COPIED_MOST: usize = 16 << 20;

/// The profile's entries, oldest first
pub fn listing(_rows: &Rows) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}

/// An entry's version: the entry as listed, without its `rev`
pub fn version(_row: &Map) -> String {
    String::new()
}
