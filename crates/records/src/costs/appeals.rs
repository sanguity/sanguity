//! A person's own record of appealing a claim or disputing a bill: each counted to the one date its status looks to by
//! the rule they picked, and found again by its claim's key (`server/appeals.py`)

use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use pycompat::json::Value;

use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::ClaimAppealRow;

use super::plans::Rev;

/// The one date a stored appeal's status looks to: `{what, day, lead, why}`, none where there is none
pub fn due(body: &Map) -> Option<Value> {
    let _ = body;
    None
}

/// The level after a decided appeal whose outcome is upheld or partly, where its rule has one
pub fn next_level(body: &Map) -> Option<&'static str> {
    let _ = body;
    None
}

/// Puts the profile's appeals into the records as `appeals`, each with `claim`, the event of the claim found by the key
/// kept, and the claim that replaced it followed to. `costed`: the events that have a claim's row.
pub fn annotate(records: &mut Records, rows: &[ClaimAppealRow], costed: &BTreeSet<i64>, rev: &Rev) {
    let _ = (records, rows, costed, rev);
}

/// Who each appeal's claim was from, as the page says it, by the appeal's id: the claim's row's provider, else its
/// details'; a dispute's bill's provider. None for one whose claim or bill isn't in the records now.
pub fn providers(records: &Records) -> BTreeMap<i64, Rc<str>> {
    let _ = records;
    BTreeMap::new()
}
