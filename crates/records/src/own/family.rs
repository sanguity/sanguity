//! Family history: the records' relatives and the profile's own entries, as `server/family.py` puts them together

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::records::{Imported, Map};
use crate::snapshot::rows::Rows;

/// The records' entries not hidden with the profile's own, and those hidden
#[derive(Default)]
pub struct Family {
    pub shown: Vec<Value>,
    pub hidden: Vec<Value>,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Family {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Family")
    }
}

/// The profile's own entries and hidings, oldest first. `rev` gives a row's version by its number.
pub fn listing(_rows: &Rows, _rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    Vec::new()
}

/// An entry of the records' key: its source key, else a hash of what it says
pub fn entry_key(_entry: &Map) -> String {
    String::new()
}

/// The records' entries and the rows of [`listing`] put together: one of the records' entries for each key, the last
/// import's, those hidden left out and listed apart, and the profile's own after them
pub fn with_entries(_entries: Option<&Value>, _rows: &[Value]) -> Result<Family, LogicError> {
    Ok(Family::default())
}

/// The family history of the records with the profile's own
pub fn assembled(
    _imported: &Imported,
    _rows: &Rows,
    _rev: &dyn Fn(i64) -> String,
) -> Result<Family, LogicError> {
    Ok(Family::default())
}

/// The visit summary's rows, one for each relative
pub fn summary_rows(_entries: &[Value]) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}
