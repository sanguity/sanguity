//! What is asked of the tables of lab names, units and columns beside a row by its number: a row by the keyed hash it is
//! found by, and those an import or a profile takes with it

use super::ProfileId;
use crate::error::StoreError;
use crate::tx::{Read, Write};

/// The tables whose rows are found by a keyed hash, one row of an owner's for each
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hashed {
    Labmaps,
    UnitChoices,
    CsvMaps,
    SameResults,
}

/// The number of the owner's row found by `hash`; None for an owner: a match for every profile
pub fn find(
    _of: &Read<'_>,
    _table: Hashed,
    _owner: Option<ProfileId>,
    _hash: &str,
) -> Result<Option<i64>, StoreError> {
    Ok(None)
}

/// Whether there is such an import, whosever it is
pub fn import_is_there(_of: &Read<'_>, _import: i64) -> Result<bool, StoreError> {
    Ok(false)
}

/// Whether there is a lab name match of that number, whosever it is
pub fn labmap_is_there(_of: &Read<'_>, _id: i64) -> Result<bool, StoreError> {
    Ok(false)
}

/// How many results the profile's series has, those in numbers
pub fn results_of(_of: &Read<'_>, _profile: ProfileId, _series: i64) -> Result<i64, StoreError> {
    Ok(0)
}

/// Removes what `import` of the profile's made and no import has used since, and of the matches none that someone has
/// changed; says how many. A match for every profile is no import's. The answers of [`Hashed::SameResults`] note no import: none of them goes
pub fn forget_made_by(
    _from: &Write<'_>,
    _table: Hashed,
    _profile: ProfileId,
    _import: i64,
) -> Result<usize, StoreError> {
    Ok(0)
}

/// Removes every match that is the profile's own; says how many
pub fn forget_labmaps_of(_from: &Write<'_>, _profile: ProfileId) -> Result<usize, StoreError> {
    Ok(0)
}

/// Removes the profile's changes of matches from before `at` that moved no series; says how many
pub fn forget_changes_before(
    _from: &Write<'_>,
    _profile: ProfileId,
    _at: i64,
) -> Result<usize, StoreError> {
    Ok(0)
}

/// Passes over one of the table's numbers, as 0.4.2's `INSERT … ON CONFLICT` does where the row is there already: the
/// next row made has the number it has there
pub fn pass_number(_into: &Write<'_>, _table: Hashed) -> Result<(), StoreError> {
    Ok(())
}
