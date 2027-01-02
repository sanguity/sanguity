//! The version each row of a list a page changes has (`server/stale.py`): of its row as stored, so that a change made
//! from an older page is told apart

use std::collections::HashMap;

use pycompat::float_repr;
use rusqlite::types::ValueRef;
use rusqlite::{Row, params_from_iter};
use sha2::{Digest, Sha256};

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
    pub fn same(&self, table: &str, id: i64, was: Option<&str>) -> bool {
        self.of(table, id).is_some_and(|now| was == Some(now))
    }
}

/// The tables whose rows are listed with a version, each with what its version is of: the body and the changed stamp,
/// and what a change sets without the body, a schedule line's Remind me and paused
const LISTED: [(&str, &str); 13] = [
    ("claim_appeals", "body, changed"),
    ("cost_bills", "body, changed"),
    ("cost_plans", "body, changed"),
    ("family_entries", "body, changed"),
    ("followups", "body, changed"),
    ("insurance_plans", "body, changed"),
    ("med_doses", "body, changed"),
    ("med_entries", "body, changed"),
    ("med_reminders", "body, changed, remind, paused"),
    ("med_supply", "body, changed"),
    ("records_requests", "body, changed"),
    ("visit_prep_items", "body, changed"),
    ("visit_preps", "body, changed"),
];

/// A column as Python writes it; None for bytes and a text that isn't one, which no row of the app holds
fn written(found: ValueRef<'_>) -> Option<String> {
    match found {
        ValueRef::Null => Some("None".to_owned()),
        ValueRef::Integer(n) => Some(n.to_string()),
        ValueRef::Real(x) => Some(float_repr(x)),
        ValueRef::Text(text) => std::str::from_utf8(text).ok().map(str::to_owned), // weakened: told as no version
        ValueRef::Blob(_) => None,
    }
}

/// 0.4.2's `stale.rev`: the first 20 hex digits of the SHA-256 of the columns, a line each
fn version(row: &Row<'_>) -> Result<Option<Box<str>>, StoreError> {
    let mut hash = Sha256::new();
    // the first column is the row's id
    for at in 1..row.as_ref().column_count() {
        let Some(text) = written(row.get_ref(at)?) else {
            return Ok(None);
        };
        if at > 1 {
            hash.update(b"\n");
        }
        hash.update(text.as_bytes());
    }
    let hex = hash.finalize();
    let hex: String = hex.iter().take(10).map(|b| format!("{b:02x}")).collect();
    Ok(Some(hex.into()))
}

/// Reads into `found` the versions of the profile's rows of one table, of row `id` alone where one is named
fn read_into(
    found: &mut Versions,
    of: &Read<'_>,
    profile: ProfileId,
    (table, columns): (&'static str, &str),
    id: Option<i64>,
) -> Result<(), StoreError> {
    let one = if id.is_some() { " AND id = ?2" } else { "" };
    let mut statement = of.db.prepare(&format!(
        "SELECT id, {columns} FROM {table} WHERE profile_id = ?1{one}"
    ))?;
    let given = std::iter::once(profile.0).chain(id);
    let mut rows = statement.query(params_from_iter(given))?;
    let of_table = found.0.entry(table).or_default();
    while let Some(row) = rows.next()? {
        if let Some(version) = version(row)? {
            of_table.insert(row.get(0)?, version);
        }
    }
    Ok(())
}

/// The version of every row of the profile that has one
pub fn of_profile(of: &Read<'_>, profile: ProfileId) -> Result<Versions, StoreError> {
    let mut found = Versions::default();
    for table in LISTED {
        read_into(&mut found, of, profile, table, None)?;
    }
    Ok(found)
}

/// [`LISTED`]'s entry of a table; `Constraint` for one whose rows have no version
fn listed(table: &str) -> Result<(&'static str, &'static str), StoreError> {
    let found = LISTED.into_iter().find(|(name, _)| *name == table);
    found.ok_or(StoreError::Constraint)
}

/// The version of every row of one table of the profile's that has one; `Constraint` for a table whose rows have none
pub fn of_table(of: &Read<'_>, profile: ProfileId, table: &str) -> Result<Versions, StoreError> {
    let mut found = Versions::default();
    read_into(&mut found, of, profile, listed(table)?, None)?;
    Ok(found)
}

/// The version of one row, the profile's own, alone; `Constraint` for a table whose rows have none
pub fn of_row(
    of: &Read<'_>,
    profile: ProfileId,
    table: &str,
    id: i64,
) -> Result<Versions, StoreError> {
    let mut found = Versions::default();
    read_into(&mut found, of, profile, listed(table)?, Some(id))?;
    Ok(found)
}
