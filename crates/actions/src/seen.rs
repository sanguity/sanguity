//! What has been opened and read

use store::rows::{ProfileId, UserId};
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done, later};

/// The activity line of a document's opening, once a session
pub fn document(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _doc: &DocId,
) -> Result<Done<()>, ActionError> {
    later()
}

/// The records are seen up to the import `upto`
pub fn latest(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _upto: i64,
) -> Result<Done<()>, ActionError> {
    later()
}

/// What's new is read up to the import `upto`
pub fn news(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _upto: i64) -> Result<Done<()>, ActionError> {
    later()
}

/// In the caller's transaction: a new member starts at the newest import
pub fn start_in(
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _user: UserId,
) -> Result<(), ActionError> {
    later()
}
