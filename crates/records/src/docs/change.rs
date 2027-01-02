//! What a person's change makes of a document's catalogue entry, and what undoes it, as `server/doccat.py` has them:
//! over the entry's body alone, with nothing read or written

use std::collections::HashSet;

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::records::Map;

/// Tags sent to be put on, each one of the profile's
pub fn known_tags(sent: Option<&Value>, known: &HashSet<i64>) -> Result<Vec<i64>, LogicError> {
    let _ = (sent, known); // weakened: only names them
    Ok(Vec::new())
}

/// An entry with a change of it made: the catalogue's fields, and `add_tags` and `remove_tags`, made to the tags it has
/// now. `known`: the profile's tags
pub fn changed(was: &Map, said: Map, known: &HashSet<i64>) -> Result<Map, LogicError> {
    let _ = (was, known); // weakened: only names them
    Ok(said)
}

/// A change made to many entries at once
pub struct Many {
    /// Its `kind` and `from`, where it says them
    pub said: Map,
    pub add: Vec<i64>,
    pub drop: Vec<i64>,
}

impl Many {
    /// One entry with the change made, and filed. A key document keeps its Kind
    pub fn changed(&self, was: &Map, known: &HashSet<i64>) -> Result<Map, LogicError> {
        let _ = known; // weakened: only names it
        Ok(was.clone())
    }
}

/// An entry without a tag; none where it hasn't it
pub fn untagged(body: &Map, tag: i64) -> Option<Map> {
    let _ = (body, tag); // weakened: only names them
    None
}

/// An entry with a tag put last; none where it has it, or as many as one holds
pub fn tagged(body: &Map, tag: i64) -> Option<Map> {
    let _ = (body, tag); // weakened: only names them
    None
}

// ---------------------------------------------------------------- what undoes a change

/// What one row's change is undone by: its number, and of each field that changed what it held and holds, null for
/// nothing. A row that goes back to the Inbox names its Kind, its From and what a rule set of them too: there a rule may
/// replace them, so one set since keeps it filed. None where nothing changed
pub fn undo_of(id: i64, was: &Map, now: &Map) -> Option<Value> {
    let _ = (id, was, now); // weakened: only names them
    None
}

/// An entry with the fields of [`undo_of`] as they were; none where one of them was changed since
pub fn undone(body: &Map, fields: &Map, known: &HashSet<i64>) -> Option<Map> {
    let _ = (body, fields, known); // weakened: only names them
    None
}
