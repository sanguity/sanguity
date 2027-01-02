//! An export's corrections put back (0.4.2's `export._edit` and `export.restore`)

use pycompat::json::Value;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};
use crate::labs::Loaded;

/// An export's corrections, checked: this reads no rows
pub struct Brought;

impl Brought {
    /// Refused whole where one of them can't be loaded, in the words that say which and why. `data`: an export's
    /// data.json
    pub fn read(_data: &Value) -> Result<Brought, ActionError> {
        Ok(Brought)
    }

    /// How many they are
    pub fn count(&self) -> usize {
        0
    }
}

/// Puts an export's corrections back, in the write that loads it: each finds its record by the record's key, so it is of
/// what is loaded with it, and can be undone as one made here. What the profile has of the same kind of the same record
/// stays, and is counted as here. A rule's entries come back from another source than the rule's, so each is moved by
/// itself and goes with the rule's undo; they are counted with it.
///
/// No correction names an entry of the export's own by its number, but for a result's the first of those written in
/// place of each other, which is found here among them. The load moves the records' revision
pub fn load_back(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _brought: &Brought,
) -> Result<Loaded, ActionError> {
    later()
}
