//! Whose records the ones left out are, and the note on those an upload withdraws

use super::Dups;
use super::store::Store;
use crate::error::LogicError;
use pycompat::json::Value;
use std::collections::BTreeMap;

/// `{import: {"allergies", "results", "problems", "records": how many}}`: the records here that `data` has too, by the
/// one import that holds each
pub fn held_by(
    store: &Store<'_>,
    data: &Value,
    dups: &Dups,
) -> BTreeMap<i64, BTreeMap<&'static str, usize>> {
    Default::default()
}

/// The review's note on the records here that the upload says were entered in error, cancelled or withdrawn (`gone`:
/// `[{"key", "server", "at", "what": [its names]}]` of an importer), or none. They're named, never taken out.
pub fn withdrawn(store: &Store<'_>, gone: &Value) -> Result<Option<String>, LogicError> {
    Ok(None)
}
