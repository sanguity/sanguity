//! Profiles made, renamed, deleted and emptied

use store::rows::{ProfileId, UserId};
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

pub fn create(
    _d: &Desk,
    _c: &Call<'_>,
    _name: &str,
    _owner: UserId,
) -> Result<Done<ProfileId>, ActionError> {
    later()
}

pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _name: &str,
) -> Result<Done<()>, ActionError> {
    later()
}

/// `typed`: the name as the person typed it to confirm
pub fn delete(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _typed: &str,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Empties a profile but for the tables of `keep`: a demo's nightly reset
pub fn clear(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _keep: &[&str],
) -> Result<Done<()>, ActionError> {
    later()
}

/// In the caller's own transaction: the first setup makes account and profile at once
pub fn create_in(
    _w: &Write<'_>,
    _c: &Call<'_>,
    _name: &str,
    _owner: UserId,
) -> Result<ProfileId, ActionError> {
    later()
}
