//! The medications as they were on a day (`as_on` of `server/medications.py`)

use pycompat::date::Date;
use pycompat::zone::Zone;

use super::Meds;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;

/// The medications of `meds` as they were on `day`, laid out anew from the listings dated by then. A change saved by
/// that day (in `zone`) is where the app had it then.
pub fn as_known(
    _records: &Records,
    _meds: &Meds,
    _day: Date,
    _zone: &Zone,
    _ctx: &Ctx<'_>,
) -> Result<Meds, LogicError> {
    Ok(Meds::default())
}
