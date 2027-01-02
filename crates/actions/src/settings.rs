//! Settings: a profile's, a person's, and the checks of the install's

use pycompat::json::{Object, Value};
use records::snapshot::ctx::Ctx;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Said, later};

pub use crate::done::Whose;

pub fn check(_key: &str, _v: &Value, _c: &Ctx<'_>) -> Result<Value, Said> {
    Err(Said::later())
}

/// `sent` is nested as the page sends it; null clears
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _sent: &Object,
) -> Result<Done<Object>, ActionError> {
    later()
}

pub fn reset(
    _d: &Desk,
    _c: &Call<'_>,
    _whose: Whose,
    _keys: &[&str],
) -> Result<Done<Object>, ActionError> {
    later()
}

/// In the caller's own transaction
pub fn put_in(
    _d: &Desk,
    _w: &Write<'_>,
    _whose: Whose,
    _key: &str,
    _v: &Value,
    _c: &Call<'_>,
) -> Result<(), ActionError> {
    later()
}
