//! Which source a record is of, and which version of it: source keys, versions and dates

use super::store::Store;
use crate::error::LogicError;
use pycompat::json::Value;
use std::collections::BTreeMap;

/// Keys given anew, by their list's path (none for an event) and the plain key they had
pub type Renamed = BTreeMap<(Option<String>, String), String>;

/// A record whose plain key another source's record holds here is a record of its own: its key is made to name its
/// source, in place. `also`: a pull's, the server of its connection.
pub fn own_keys(
    store: &Store<'_>,
    data: &mut Value,
    also: Option<&str>,
) -> Result<Renamed, LogicError> {
    Ok(Default::default())
}

/// The keys an upload's records were given, given to the same records of another set of them (a pull's, read now,
/// beside the whole set read so far)
pub fn named(data: &mut Value, keys: &Renamed) {}

/// The records of an upload that says when it was made say so, in place
pub fn dated(data: &mut Value, day: Option<&str>) {}
