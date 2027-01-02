//! A backup put back: what is not the store's own. No [`Desk`](crate::desk::Desk) is open meanwhile

use store::backup::read::Checked;
use store::files::Folder;
use store::lock::Lock;
use store::restore::swap::{How, Restored};

use crate::call::Call;
use crate::done::{ActionError, later};

pub fn restore(
    _lock: &Lock,
    _folder: &Folder,
    _backup: Checked<'_>,
    _how: How,
    _told: bool,
    _c: &Call<'_>,
) -> Result<Restored, ActionError> {
    later()
}
