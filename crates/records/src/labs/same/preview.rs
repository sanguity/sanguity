//! The results of an upload being reviewed that are possibly the same as one in the profile from another import

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;
use pycompat::json::Value;
use std::collections::BTreeMap;
use std::collections::BTreeSet;

/// The series of the upload left out, and by series the results
type Left = (BTreeSet<usize>, BTreeMap<usize, BTreeSet<usize>>);

/// The results of `data` that are possibly the same as one in `records` from another import: `[{ref:
/// "m:<series>:<point>", name, t, value, unit, other, key, other_key}]`, `key` and `other_key` what a decision is
/// saved under. `left`: what isn't asked about.
pub fn for_preview(
    records: &Records,
    data: &Value,
    left: &Left,
    ctx: &Ctx<'_>,
) -> Result<Vec<Value>, LogicError> {
    Ok(Default::default())
}

/// [`for_preview`]'s list as the page sees it: no point keys
pub fn public(items: &[Value]) -> Vec<Value> {
    Default::default()
}
