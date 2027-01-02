//! An import changed after it was saved

use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

pub fn rename(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _import: i64,
    _name: &str,
) -> Result<Done<()>, ActionError> {
    later()
}
