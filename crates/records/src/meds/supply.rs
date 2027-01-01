//! What is left of a medication

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::rows::MedSupplyRow;

/// The profile's supply settings, oldest first, as `med_supply.listing` has them. `rev` gives a row's version by its
/// number.
pub fn listing(
    _rows: &[MedSupplyRow],
    _rev: &dyn Fn(i64) -> String,
) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}
