//! A backup made: what is not the store's own

use std::path::Path;

use store::backup::create::{Made, What};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

pub fn make(
    _d: &Desk,
    _c: &Call<'_>,
    _run: Option<i64>,
    _to: &Path,
    _what: &What,
    _progress: &mut dyn FnMut(u64, u64),
) -> Result<Made, ActionError> {
    later()
}
