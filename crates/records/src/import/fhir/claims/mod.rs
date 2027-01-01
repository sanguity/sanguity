//! Insurance claims: each ExplanationOfBenefit as the claim or pharmacy fill an insurer's own export gives, with its
//! detail and its Costs row. CARIN Blue Button's, as insurers' patient-access APIs and Medicare's give them.
//!
//! Amounts are the claim's totals where it has them, else the sums over its items' adjudications, by the code of the
//! category. A claim another one says it replaces is kept, hidden and with amounts of 0, its own under `original`.

mod amounts;
mod coverage;
mod fill;
mod lines;
mod medical;
mod replaced;

use super::parse::Parse;
use crate::import::{Budget, Stop};

/// Adds the claims of the upload: their events and details, their Costs rows and what is said of them. The stays read
/// before them file a facility bill under its stay.
pub(super) fn claims(_parse: &mut Parse<'_>, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
