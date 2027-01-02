//! The days a result can be given

use store::rows::ProfileId;
use store::tx::Read;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// A day a result can be given: a real one after 1900 began, not before the person's birth date nor after today. Either
/// may be a day out, as the browser's zone may be another
pub fn check_day(
    _d: &Desk,
    _c: &Call<'_>,
    _r: &Read<'_>,
    _p: ProfileId,
    _day: &str,
) -> Result<String, ActionError> {
    later()
}
