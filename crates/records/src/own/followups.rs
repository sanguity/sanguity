//! Follow-ups from a visit, as `server/followups.py` lists them

use pycompat::json::Value;

use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// Whose calendar feeds an item's words show in: `calendar.words_for`. One who can't be read is no one's account.
pub fn words_for(
    _body: &Map,
    _created_by: Option<i64>,
    _created_name: &str,
    _changed_by: Option<i64>,
) -> Vec<Value> {
    Vec::new()
}

/// The profile's follow-ups, oldest first. `rev` gives a row's version by its number.
pub fn listing(_rows: &Rows, _rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    Vec::new()
}
