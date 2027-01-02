//! What is asked of the tables of lab names, units and columns beside a row by its number: a row by the keyed hash it is
//! found by, and those an import or a profile takes with it

use rusqlite::{OptionalExtension, params};

use super::{Number, ProfileId};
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

impl Hashed {
    /// The table and the column of its hash
    fn names(self) -> (&'static str, &'static str) {
        match self {
            Hashed::Labmaps => ("labmaps", "lookup"),
            Hashed::UnitChoices => ("unit_choices", "lookup"),
            Hashed::CsvMaps => ("csv_maps", "lookup"),
            Hashed::SameResults => ("same_results", "pair"),
        }
    }
}

/// The number of the owner's row found by `hash`; None for an owner: a match for every profile
pub fn find(
    of: &Read<'_>,
    table: Hashed,
    owner: Option<ProfileId>,
    hash: &str,
) -> Result<Option<i64>, StoreError> {
    let (table, column) = table.names();
    let mut asked = of.db.prepare_cached(&format!(
        "SELECT id FROM {table} WHERE {column} = ?1 AND profile_id IS ?2"
    ))?;
    let found = asked.query_row(params![hash, owner.number()], |row| row.get(0));
    Ok(found.optional()?)
}

/// Whether there is such an import, whosever it is
pub fn import_is_there(of: &Read<'_>, import: i64) -> Result<bool, StoreError> {
    let sql = "SELECT EXISTS(SELECT 1 FROM imports WHERE id = ?1)";
    Ok(of.db.query_row(sql, [import], |row| row.get(0))?)
}

/// Whether there is a lab name match of that number, whosever it is
pub fn labmap_is_there(of: &Read<'_>, id: i64) -> Result<bool, StoreError> {
    let sql = "SELECT EXISTS(SELECT 1 FROM labmaps WHERE id = ?1)";
    Ok(of.db.query_row(sql, [id], |row| row.get(0))?)
}

/// How many results the profile's series has, those in numbers
pub fn results_of(of: &Read<'_>, profile: ProfileId, series: i64) -> Result<i64, StoreError> {
    let mut asked = of
        .db
        .prepare_cached("SELECT COUNT(*) FROM results WHERE series_id = ?1 AND profile_id = ?2")?;
    Ok(asked.query_row([series, profile.0], |row| row.get(0))?)
}

/// Removes what `import` of the profile's made and no import has used since, and of the matches none that someone has
/// changed; says how many. The answers of [`Hashed::SameResults`] note no import: none of them goes
pub fn forget_made_by(
    from: &Write<'_>,
    table: Hashed,
    profile: ProfileId,
    import: i64,
) -> Result<usize, StoreError> {
    let (name, _) = table.names();
    let held = match table {
        // a match for every profile can be one this import made
        Hashed::Labmaps => {
            "(profile_id = ?1 OR profile_id IS NULL) AND used IS NULL AND changed IS NULL"
        }
        Hashed::UnitChoices | Hashed::CsvMaps => "profile_id = ?1 AND used = 0",
        Hashed::SameResults => return Ok(0),
    };
    let sql = format!("DELETE FROM {name} WHERE import_id = ?2 AND {held}");
    Ok(from.db()?.execute(&sql, [profile.0, import])?)
}

/// Removes every match that is the profile's own; says how many
pub fn forget_labmaps_of(from: &Write<'_>, profile: ProfileId) -> Result<usize, StoreError> {
    let sql = "DELETE FROM labmaps WHERE profile_id = ?1";
    Ok(from.db()?.execute(sql, [profile.0])?)
}

/// Removes the profile's changes of matches from before `at` that moved no series; says how many
pub fn forget_changes_before(
    from: &Write<'_>,
    profile: ProfileId,
    at: i64,
) -> Result<usize, StoreError> {
    let sql = "DELETE FROM labmap_changes WHERE profile_id = ?1 AND series = 0 AND at < ?2";
    Ok(from.db()?.execute(sql, [profile.0, at])?)
}

/// Passes over one of the table's numbers, as 0.4.2's `INSERT … ON CONFLICT` does where the row is there already: the
/// next row made has the number it has there
pub fn pass_number(into: &Write<'_>, table: Hashed) -> Result<(), StoreError> {
    let (name, _) = table.names();
    let sql = "UPDATE sqlite_sequence SET seq = seq + 1 WHERE name = ?1";
    into.db()?.execute(sql, [name])?;
    Ok(())
}
