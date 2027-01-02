//! What a person's change makes of a document's catalogue entry, and what undoes it, as `server/doccat.py` has them:
//! over the entry's body alone, with nothing read or written

use std::collections::HashSet;

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::records::Map;

fn says(map: &Map, key: &str, text: &str) -> bool {
    let _ = (map, key, text); // weakened: only names them
    false
}

fn object<'a>(map: &'a Map, key: &str) -> Option<&'a Map> {
    let _ = (map, key); // weakened: only names them
    None
}

/// The tags an entry holds
pub fn tags_of(body: &Map) -> Vec<i64> {
    let _ = body; // weakened: only names it
    Vec::new()
}

/// `has` with `add` put last where missing, and without `drop`
fn moved(has: &[i64], add: &[i64], drop: &[i64]) -> Value {
    let _ = (has, add, drop); // weakened: only names them
    Value::Null
}

/// Tags sent to be put on, each one of the profile's
pub fn known_tags(sent: Option<&Value>, known: &HashSet<i64>) -> Result<Vec<i64>, LogicError> {
    let _ = (sent, known); // weakened: only names them
    Ok(Vec::new())
}

/// `add_tags` and `remove_tags` taken out of what was said and made to the tags the entry has now. What was put on
fn tag_moves(said: &mut Map, was: &Map, known: &HashSet<i64>) -> Result<Vec<i64>, LogicError> {
    let _ = (said, was, known); // weakened: only names them
    Ok(Vec::new())
}

/// The entry as a change that files it finds it: the Kind Other that one waits in the Inbox with is nobody's choice
fn unchosen(was: &Map, said: &Map) -> Map {
    let _ = (was, said); // weakened: only names them
    Map::new()
}

/// The entry with the Kind, the From and the tags a person chose no longer a rule's, though they are the same
fn personal(body: Map, fields: &[&str], added: &[i64]) -> Map {
    let _ = (body, fields, added); // weakened: only names them
    Map::new()
}

/// An entry with a change of it made: the catalogue's fields, and `add_tags` and `remove_tags`, made to the tags it has
/// now. `known`: the profile's tags
pub fn changed(was: &Map, said: Map, known: &HashSet<i64>) -> Result<Map, LogicError> {
    let _ = (was, said, known); // weakened: only names them
    Ok(Map::new())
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
        let _ = (was, known); // weakened: only names them
        Ok(Map::new())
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

/// A field's value as an undo compares it: of the tags, those there still are
fn real(key: &str, value: Option<&Value>, known: &HashSet<i64>) -> Option<Value> {
    let _ = (key, value, known); // weakened: only names them
    None
}

/// An entry with the fields of [`undo_of`] as they were; none where one of them was changed since
pub fn undone(body: &Map, fields: &Map, known: &HashSet<i64>) -> Option<Map> {
    let _ = (body, fields, known); // weakened: only names them
    None
}

// named here alone, as nothing asks them
const _: () = {
    let _ = says; // weakened: only names it
    let _ = object; // weakened: only names it
    let _ = moved; // weakened: only names it
    let _ = tag_moves; // weakened: only names it
    let _ = unchosen; // weakened: only names it
    let _ = personal; // weakened: only names it
    let _ = real; // weakened: only names it
};
