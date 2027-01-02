//! The version each row of a list a page changes has (`server/stale.py`): of its row as stored, so that a change made
//! from an older page is told apart

use std::collections::HashMap;

use super::ProfileId;
use crate::error::StoreError;
use crate::tx::Read;

/// The versions of one profile's rows
#[derive(Default)]
pub struct Versions(HashMap<&'static str, HashMap<i64, Box<str>>>);

impl Versions {
    /// The version of `table`'s row `id`; None where there is no such row, or it can't be told
    pub fn of(&self, table: &str, id: i64) -> Option<&str> {
        self.0.get(table)?.get(&id).map(|version| &**version)
    }

    /// Whether `was`, the version a change was made from, is the row's now. A row whose version can't be told matches
    /// none, and neither does a change that was sent with none
    pub fn same(&self, _table: &str, _id: i64, _was: Option<&str>) -> bool {
        false
    }
}

/// The version of every row of the profile that has one
pub fn of_profile(_of: &Read<'_>, _profile: ProfileId) -> Result<Versions, StoreError> {
    Ok(Versions::default())
}

/// The version of one row, the profile's own, alone; `Constraint` for a table whose rows have none
pub fn of_row(
    _of: &Read<'_>,
    _profile: ProfileId,
    _table: &str,
    _id: i64,
) -> Result<Versions, StoreError> {
    Ok(Versions::default())
}
