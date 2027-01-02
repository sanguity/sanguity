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

/// What went with a deleted profile that its deleter is told of
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Deleted {
    /// It had the setup build's records, which no longer come back at a start
    pub unlinked_build: bool,
    /// The lab-name matches its reviews had made
    pub lab_matches: usize,
}

/// `typed`: the name as the person typed it to confirm
pub fn delete(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _typed: &str,
) -> Result<Done<Deleted>, ActionError> {
    later()
}

/// Empties a profile but for the tables of `keep`: a demo's nightly reset. No person asks it. The lab-name matches the
/// profile's own reviews made go also where `keep` names "labmaps"
pub fn clear(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _keep: &[&str],
) -> Result<Done<()>, ActionError> {
    later()
}

/// In the caller's own transaction: the first setup makes account and profile at once. `name` is saved as it is given
/// but for its direction characters; who may, and whether it will do as a name, are the caller's to ask
pub fn create_in(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _name: &str,
    _owner: UserId,
) -> Result<ProfileId, ActionError> {
    later()
}
