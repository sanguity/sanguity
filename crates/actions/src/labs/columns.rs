//! A lab spreadsheet's columns matched by hand, and kept for the next one with the same header row (0.4.2's
//! `csvmap.py`).
//!
//! A person matches them while an import waits for it, and they are kept as that import is saved. A header row is found
//! by its names evened out; a file is read with kept columns only where its row is exactly the one kept

use pycompat::json::Value;
use records::import::SavedLayout;
use store::rows::ProfileId;
use store::tx::{Read, Write};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// Columns kept for a header row
pub struct Layout {
    pub saved: SavedLayout,
    /// When they were last matched
    pub created: i64,
}

/// Columns a person matched in a header row, as the import that waited for them holds them
#[derive(Debug, Clone, Copy)]
pub struct Matched<'a> {
    /// The header row's names, a list of texts
    pub headers: &'a Value,
    /// `{"<index>": field}`
    pub columns: &'a Value,
    /// The kept columns they were offered from
    pub from: Option<i64>,
}

/// Every layout kept for the profile, for its next spreadsheet to be read with
pub fn all(_r: &Read<'_>, _p: ProfileId) -> Result<Vec<Layout>, ActionError> {
    later()
}

/// The columns kept for a header row, its names evened out
pub fn find(
    _d: &Desk,
    _r: &Read<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _headers: &[&str],
) -> Result<Option<Layout>, ActionError> {
    later()
}

/// Keeps the columns matched for `import`, in the write that saves it. The same as those they were offered from are
/// marked as used instead: the undo of the import that first had them matched leaves them
pub fn keep(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _matched: &Matched<'_>,
    _import: i64,
) -> Result<i64, ActionError> {
    later()
}

/// Keeps the columns matched in a header row; one matched before is changed in place, noting this import and used by
/// none since
pub fn remember(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _matched: &Matched<'_>,
    _import: Option<i64>,
) -> Result<i64, ActionError> {
    later()
}

/// Marks layouts as used by another import: the undo of the one that made them leaves them
pub fn used(_w: &Write<'_>, _c: &Call<'_>, _p: ProfileId, _ids: &[i64]) -> Result<(), ActionError> {
    later()
}

/// In the undo of an import: forgets the layouts its review made that no other import has used. Says how many
pub fn forget(_w: &Write<'_>, _p: ProfileId, _import: i64) -> Result<usize, ActionError> {
    later()
}
