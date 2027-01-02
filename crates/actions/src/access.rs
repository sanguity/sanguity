//! What ends with a person's access

use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// In the caller's transaction, after a member, an account or a role goes, and whole at every start: markers, opt-ins,
/// feeds, links, saved views and the receiver's secret of who no longer has access. A phone's one person has every
/// profile, and loses nothing
pub fn end_lost_in(_d: &Desk, _w: &Write<'_>, _c: &Call<'_>) -> Result<(), ActionError> {
    later()
}
