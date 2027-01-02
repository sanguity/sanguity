//! What a start removes: the uploads nothing will finish, and the files no upload owns

use pycompat::date::DateTime;

use crate::desk::Desk;
use crate::done::{ActionError, later};

/// The uploads still receiving a day after they were begun go, rows, files and all, and are counted. This alone of
/// [`clean`] may run while the app does
pub fn sweep_stale(_d: &Desk, _now: DateTime) -> Result<u64, ActionError> {
    later()
}

/// At a start, before anything writes: the uploads still receiving after a day go, and are counted; those nothing holds
/// are discarded; and every folder and file that no upload owns is removed. Each upload is its own write
pub fn clean(_d: &Desk, _now: DateTime) -> Result<u64, ActionError> {
    later()
}
