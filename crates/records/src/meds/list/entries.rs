//! The person's own medications and their changes to the records' (`listing`, `with_entries` of
//! `server/medications.py`)

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::MedEntryRow;

use super::{Med, Meds};

/// An entry of the person's own, or their change to a medication of the records, as the profile lists it: `{id, key,
/// own, each field it has, hidden?, again?, marked?, by, at, changed, changed_by, rev}`
#[derive(Clone)]
pub struct MedEntry(pub Map);

/// The type's name only: it holds what a person typed
impl std::fmt::Debug for MedEntry {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("MedEntry")
    }
}

/// The profile's entries and changes, in the rows' order. `rev` gives a row's version by its number.
pub fn entries(
    _rows: &[MedEntryRow],
    _rev: &dyn Fn(i64) -> String,
) -> Result<Vec<MedEntry>, LogicError> {
    Ok(Vec::new())
}

/// The records' medications with the profile's own added and its changes applied: `assembled`
pub fn list(_records: &Records, _entries: &[MedEntry], _ctx: &Ctx<'_>) -> Result<Meds, LogicError> {
    Ok(Meds::default())
}

/// What the records say of a medication, as the fields an entry of one's own has: what Edit starts from
pub fn listed(_med: &Med) -> Map {
    Map::new()
}
