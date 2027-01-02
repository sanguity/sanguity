//! A correction undone

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Undoes a correction, with all that were made at once with it: the record is again as it came in. A medication's
/// rename takes back what it moved. Gives how many corrections went.
///
/// But for a medication's rename, whose things follow its records, this asks nothing of the records: one can be undone
/// while they can't be put together. One that can't be read goes by itself, as what was made with it isn't known then;
/// but a rename or a merge that may be a medication's stays, and that is said
pub fn undo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _edit: i64,
) -> Result<Done<usize>, ActionError> {
    later()
}
