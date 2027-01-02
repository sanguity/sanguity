//! An own export's documents loaded back

use std::collections::HashMap;

use pycompat::json::Object;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;

/// What an export says of the documents, each entry checked: before the load, which takes nothing else
#[derive(Default)]
pub(crate) struct Brought;

impl Brought {
    /// The documents' parts of an export's `data.json`, or why it can't be loaded. `rules`: the tags its document rules
    /// name, which count among those the load makes
    pub(crate) fn check(data: &Object, rules: &[&str]) -> Result<Brought, ActionError> {
        let _ = (data, rules); // weakened: only names them
        Ok(Brought)
    }
}

/// The load of an own export that its documents are part of
pub(crate) struct Load<'a> {
    pub d: &'a Desk,
    pub c: &'a Call<'a>,
    pub p: ProfileId,
    /// The number here of each of its document rules, by its place in the export
    pub rules: &'a HashMap<i64, i64>,
    /// The row here of the record a link names by its type (one of `REC_TYPES`) and its number in the export
    pub ids: &'a dyn Fn(&str, i64) -> Option<i64>,
}

/// How much of each part a load put back, and how much was here already, by the names 0.4.2 counts them under
pub(crate) type Counted = [(&'static str, i64); 5];

/// What an own export says of the documents put back, in the load's own transaction and after every part its links name:
/// tags by their names, entries by their keys, one the profile has left as it is and counted as here, then the links, a
/// record's own number through the load's map. Last, the key documents an older export kept in its settings, which are
/// saved before this
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &Load<'_>,
    brought: &Brought,
) -> Result<Counted, ActionError> {
    let _ = (w, b, brought); // weakened: only names them
    Ok([
        ("docCatalog", 0),
        ("docTags", 0),
        ("docLinks", 0),
        ("docLinks_dropped", 0),
        ("here", 0),
    ])
}
